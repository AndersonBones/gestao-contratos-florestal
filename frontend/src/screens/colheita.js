import { api } from '../api.js';
import { toast, showModal, closeModal, salvarComoNativo } from '../app.js';
import { estiloAba } from '../lib/abas.js';
import { esc, fmtDataHora, fmtNum } from '../lib/formatar.js';
import { mostrarFrescor } from '../lib/frescor_bases.js';

// Relatório "Operação de Colheita": o inventário por talhão dos JURs
// (Cadastros → Contratos → Projeto Florestal) com o transportado do SGF.
// Backend: core/views/florestal.py::colheita.

const _STATUS = [
  ['EM_PE', 'Em pé'], ['DERRUBANDO', 'Derrubando'], ['DERRUBADO', 'Derrubado'],
  ['ARRASTANDO', 'Arrastando'], ['ARRASTADO', 'Arrastado'], ['PICANDO', 'Picando'],
  ['TRANSPORTANDO', 'Transportando'], ['FINALIZADO', 'Finalizado'],
];
const _ROTULO = Object.fromEntries(_STATUS);
// Em andamento (-ando) em âmbar, etapa concluída (-ado) em azul, fim em verde.
const _COR_STATUS = {
  EM_PE: 'gray', FINALIZADO: 'green',
  DERRUBANDO: 'amber', ARRASTANDO: 'amber', PICANDO: 'amber', TRANSPORTANDO: 'amber',
  DERRUBADO: 'blue', ARRASTADO: 'blue',
};

let _dados = null;
let _status = '';          // filtro de status ('' = todos)
let _fechadas = new Set(); // jur_id das fazendas recolhidas na tabela

// Abas da Operação de Colheita: os talhões (este arquivo), o carregamento
// (screens/carregamento.js) e a descarga nos clientes
// (screens/descarga_clientes.js) — estas duas carregadas na 1ª vez que abrem.

export async function renderColheita() {
  const root = document.getElementById('screen-root');
  root.innerHTML = `
    <div class="topbar">
      <h2>Operação de Colheita</h2>
      <span id="frescor-col" style="font-size:11px;color:var(--text2);margin-left:12px"></span>
      <button class="btn btn-primary btn-sm" id="btn-col-atualizar" data-readonly-ok style="margin-left:auto"
        title="Busca do Portal de Campo (apontamentos, talhão aprovado, colhido/arrastado/estoque, tickets de descarga), envia a base atualizada e recarrega as abas">
        ⇅ Atualizar</button>
      <button class="btn btn-sm" id="btn-col-online" data-readonly-ok
        title="Abre o Portal de Campo (apontamento, dashboard e carregamento da fazenda) no navegador">
        ↗ Portal de Campo</button>
    </div>
    <div class="content">

      <div style="display:flex;border-bottom:1px solid var(--border);margin-bottom:6px;flex-shrink:0" role="tablist">
        <button id="col-aba-talhoes" class="col-aba" data-aba="talhoes" data-readonly-ok role="tab"
          aria-selected="true" style="${estiloAba(true)}">Dashboard</button>
        <button id="col-aba-carregamento" class="col-aba" data-aba="carregamento" data-readonly-ok role="tab"
          aria-selected="false" style="${estiloAba(false)}">Carregamento</button>
        <button id="col-aba-descarga" class="col-aba" data-aba="descarga" data-readonly-ok role="tab"
          aria-selected="false" style="${estiloAba(false)}"
          title="Notas de cliente com o ticket de descarga lançado pela transportadora no Portal de Campo">Descarga Clientes</button>
      </div>
      <div id="col-sync-info" style="font-size:11px;color:var(--text3);margin-bottom:10px;min-height:14px"></div>

      <div id="col-painel-carregamento" hidden></div>
      <div id="col-painel-descarga" hidden></div>
      <div id="col-painel-talhoes">
      <div class="card" style="margin-bottom:12px">
        <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
          <select id="col-jur" data-readonly-ok style="height:28px;font-size:12px;min-width:220px">
            <option value="">Fazenda: Todas</option>
          </select>
          <select id="col-status" data-readonly-ok style="height:28px;font-size:12px;width:170px">
            <option value="">Status: Todos</option>
            ${_STATUS.map(([k, r]) => `<option value="${k}">${r}</option>`).join('')}
          </select>
          <button class="btn btn-sm" id="btn-col-relatorio" data-readonly-ok style="height:28px;margin-left:auto"
            title="Excel completo da fazenda escolhida: resumo, talhões, todas as notas e o carregamento apontado no Portal de Campo">
            ↓ Relatório da fazenda</button>
        </div>
      </div>

      <div id="col-corpo"><div class="loading">Carregando...</div></div>
      </div>
    </div>`;
  mostrarFrescor('frescor-col', ['SGF', 'ZSD033N', 'ZCP015'], { portal: true });

  _carregamentoMontado = false;
  _descargaMontada = false;
  root.querySelectorAll('.col-aba').forEach(b => {
    b.onclick = async () => {
      const aba = b.dataset.aba;
      root.querySelectorAll('.col-aba').forEach(x => {
        const ativa = x.dataset.aba === aba;
        x.style.cssText = estiloAba(ativa);
        x.setAttribute('aria-selected', ativa ? 'true' : 'false');
      });
      document.getElementById('col-painel-talhoes').hidden = aba !== 'talhoes';
      document.getElementById('col-painel-carregamento').hidden = aba !== 'carregamento';
      document.getElementById('col-painel-descarga').hidden = aba !== 'descarga';
      if (aba === 'carregamento' && !_carregamentoMontado) {
        _carregamentoMontado = true;
        const { montarCarregamento } = await import('./carregamento.js');
        await montarCarregamento(document.getElementById('col-painel-carregamento'));
      }
      if (aba === 'descarga' && !_descargaMontada) {
        _descargaMontada = true;
        const { montarDescarga } = await import('./descarga_clientes.js');
        await montarDescarga(document.getElementById('col-painel-descarga'));
      }
    };
  });

  document.getElementById('btn-col-online').onclick = _abrirOnline;
  document.getElementById('btn-col-atualizar').onclick = _atualizar;
  document.getElementById('col-jur').onchange = () => _carregar();
  document.getElementById('btn-col-relatorio').onclick = _exportarRelatorioFazenda;
  document.getElementById('col-status').onchange = (e) => { _status = e.target.value; _desenhar(); };
  await _carregar();
}

// "↓ Relatório da fazenda": o Excel completo da fazenda escolhida no seletor
// (core/services/relatorio_fazenda.py), salvo onde a pessoa escolher.
async function _exportarRelatorioFazenda() {
  const jur = document.getElementById('col-jur')?.value;
  if (!jur) { toast('Escolha a fazenda no seletor ao lado.', 'error'); return; }
  const btn = document.getElementById('btn-col-relatorio');
  btn.disabled = true;
  btn.textContent = 'Gerando…';
  try {
    const { blob, nome } = await api.florestal.colheitaRelatorioXlsx({ jur });
    if (await salvarComoNativo(blob, nome, 'xlsx', 'Excel')) toast('Relatório da fazenda salvo.');
  } catch (e) {
    toast('Erro ao gerar o relatório: ' + e.message, 'error');
  } finally {
    btn.disabled = false;
    btn.textContent = '↓ Relatório da fazenda';
  }
}

async function _carregar() {
  const corpo = document.getElementById('col-corpo');
  if (!corpo) return;
  const p = {};
  const v = (id) => document.getElementById(id)?.value;
  if (v('col-jur')) p.jur = v('col-jur');
  corpo.innerHTML = '<div class="loading">Carregando...</div>';
  try {
    _dados = await api.florestal.colheita(p);
    // Seletor de fazendas vem do servidor (só as que têm inventário).
    const sel = document.getElementById('col-jur');
    const atual = sel.value;
    sel.innerHTML = '<option value="">Fazenda: Todas</option>' + _dados.jurs.map(j =>
      `<option value="${j.id}">${esc(j.fazenda || '—')} (${esc(j.numero_jur)})</option>`).join('');
    sel.value = atual;
    _desenhar();
  } catch (e) {
    corpo.innerHTML = `<div class="empty-state">Erro: ${esc(e.message)}</div>`;
    toast(e.message, 'error');
  }
}

// ⇅ Atualizar (um só para a tela — todas as abas), nesta ordem:
//   1. BUSCA do Portal de Campo (GET): apontamentos (o talhão aprovado muda
//      onde a carga conta), colhido/arrastado/estoque editados no campo e os
//      tickets de descarga das notas de cliente (fecham a nota até a planilha);
//   2. ENVIA ao Portal (POST): a base já com o que chegou, para o dashboard
//      do Portal mostrar os mesmos números;
//   3. recarrega o Dashboard e as abas que já foram abertas.
// Portal fora do ar: recarrega com o que já está na base e avisa.
let _carregamentoMontado = false;
let _descargaMontada = false;
async function _atualizar() {
  const btn = document.getElementById('btn-col-atualizar');
  const info = document.getElementById('col-sync-info');
  btn.disabled = true;
  const texto = btn.textContent;
  btn.textContent = '⇅ Atualizando...';
  info.textContent = 'Buscando do Portal de Campo e enviando a base atualizada...';
  try {
    const r = await api.florestal.sincronizarOnline();
    info.textContent = `Portal de Campo — recebido: ${r.apontamentos_recebidos} apontamento(s), ` +
      `${r.talhoes_atualizados} talhão(ões) atualizado(s) no campo, ${r.fazendas_atualizadas ?? 0} bloqueio(s) padrão de fazenda` +
      `, ${r.tickets_recebidos ?? 0} ticket(s) de descarga e ${r.complementos_recebidos ?? 0} nota(s) de complemento` +
      ` · enviado: ${r.cargas_publicadas} carga(s).`;
  } catch (e) {
    info.textContent = `Não sincronizou com o Portal de Campo (${e.message}) — recalculado com o que já está na base.`;
    toast(`Portal de Campo: ${e.message}`, 'error');
  } finally {
    const tarefas = [_carregar()];
    if (_carregamentoMontado) {
      tarefas.push(import('./carregamento.js').then(m => m.recarregarCarregamento()));
    }
    if (_descargaMontada) {
      tarefas.push(import('./descarga_clientes.js').then(m => m.recarregarDescarga()));
    }
    await Promise.all(tarefas);
    btn.disabled = false;
    btn.textContent = texto;
  }
}

// "↗ Portal de Campo": abre no NAVEGADOR PADRÃO do Windows — quem abre é o
// backend local (core/views/florestal.py::abrir_portal), só com o endereço
// configurado no ponte_online.json. Se o backend não conseguir abrir (ex.: app
// aberto no navegador em dev), abre uma aba por aqui.
async function _abrirOnline() {
  const btn = document.getElementById('btn-col-online');
  btn.disabled = true;
  try {
    const r = await api.florestal.abrirPortal();
    if (r.aberto) toast('Portal de Campo aberto no navegador.');
    else window.open(r.url, '_blank', 'noopener');
  } catch (e) {
    toast(e.message, 'error');
  } finally {
    btn.disabled = false;
  }
}

// Totais de uma lista de talhões (mesma conta do backend: a conversão usa só
// os talhões que já têm transporte, senão os ainda em pé a distorceriam).
function _somar(linhas) {
  const t = { area_ha: 0, volume_m3: 0, colhido_m3: 0, arrastado_m3: 0, estoque_m3: 0, transportado_m3: 0,
              sgf_m3: 0, faturado_m3: 0, faturado_fs_m3: 0, faturado_externo_m3: 0,
              faturado_fs_recebido_m3: 0, entregue_zcp015_m3: 0, diferenca_medicao_m3: 0,
              faturado_externo_medido_m3: 0, medido_cliente_m3: 0, complementar_m3: 0,
              notas_complementares: 0, faturado_entregue_m3: 0, entregue_m3: 0,
              em_transito_m3: 0, em_transito_fs_m3: 0, em_transito_cliente_m3: 0,
              notas_em_transito: 0, notas_em_transito_fs: 0, notas_em_transito_cliente: 0,
              notas_sem_fator: 0 };
  let volCom = 0, transpCom = 0;
  linhas.forEach(l => {
    Object.keys(t).forEach(k => { t[k] += Number(l[k] || 0); });
    if (l.transportado_m3) { volCom += l.volume_m3; transpCom += l.transportado_m3; }
  });
  t.saldo_m3 = t.volume_m3 - t.transportado_m3;
  t.diferenca_medicao_pct = t.faturado_entregue_m3 ? 100 * t.diferenca_medicao_m3 / t.faturado_entregue_m3 : null;
  t.pct = t.volume_m3 ? 100 * t.transportado_m3 / t.volume_m3 : null;
  t.conversao = transpCom ? volCom / transpCom : null;
  t.talhoes = linhas.length;
  t.bloqueados = linhas.filter(l => l.bloqueado).length;
  // Total liberado: só talhões com limite; o que já passou do limite conta
  // zero (não "devolve" saldo para os outros talhões).
  const comLimite = linhas.filter(l => l.saldo_ate_bloqueio_m3 != null);
  t.saldo_liberado_m3 = comLimite.length
    ? comLimite.reduce((s, l) => s + Math.max(0, l.saldo_ate_bloqueio_m3), 0) : null;
  return t;
}

function _desenhar() {
  const corpo = document.getElementById('col-corpo');
  if (!corpo || !_dados) return;
  if (!_dados.fazendas.length) {
    corpo.innerHTML = `<div class="empty-state" style="padding:40px">
      Nenhuma fazenda com inventário por talhão.<br>
      Cadastre os talhões em <strong>Cadastros → Contratos → Projeto Florestal</strong> (Editar → Inventário da fazenda).
    </div>`;
    return;
  }
  const filtra = (ls) => _status ? ls.filter(l => l.status === _status) : ls;
  const fazendas = _dados.fazendas
    .map(f => ({ ...f, linhas: filtra(f.talhoes) }))
    .filter(f => f.linhas.length);
  const t = _somar(fazendas.flatMap(f => f.linhas));

  corpo.innerHTML = `
    <div class="metric-row" style="grid-template-columns:repeat(5,minmax(0,1fr));margin-bottom:8px">
      ${_metrica('Área', `${fmtNum(t.area_ha, 2)} ha`, `${t.talhoes} talhão(ões)`)}
      ${_metrica('Inventário', fmtNum(t.volume_m3, 2), 'm³')}
      ${_metrica('Colhido', fmtNum(t.colhido_m3, 2), 'm³')}
      ${_metrica('Arrastado', fmtNum(t.arrastado_m3, 2), 'm³')}
      ${_metrica('Estoque', fmtNum(t.estoque_m3, 2), 'm³')}
    </div>
    <div class="metric-row" style="grid-template-columns:repeat(8,minmax(0,1fr));margin-bottom:12px">
      ${_metrica('Carregado (SGF)', fmtNum(t.sgf_m3, 2), 'romaneios de carregamento')}
      ${_metrica('Faturado (ZSD033N)', fmtNum(t.faturado_entregue_m3 + t.em_transito_m3, 2),
                 `<span title="Todas as notas. Entregue: FS ${fmtNum(t.faturado_fs_recebido_m3, 0)} · cliente ${fmtNum(t.faturado_externo_medido_m3 + t.complementar_m3, 0)} (inclui ${t.notas_complementares} nota(s) complementar(es) de m³, ${fmtNum(t.complementar_m3, 2)} m³). Em aberto: nota FS sem entrada na ZCP015 ou de cliente sem medição.">`
                 + `entregue ${fmtNum(t.faturado_entregue_m3, 0)} · `
                 + `<span${t.em_transito_m3 ? ' style="color:var(--amber)"' : ''}>em aberto ${fmtNum(t.em_transito_m3, 0)}</span></span>`)}
      ${_metrica('Entregue', fmtNum(t.entregue_m3, 2),
                 `<span title="FS: medido no chipmeter (ZCP015) · Cliente: Medição Clientes, mais ${t.notas_complementares} nota(s) complementar(es) de m³ (${fmtNum(t.complementar_m3, 2)} m³)">FS ${fmtNum(t.entregue_zcp015_m3, 0)} · cliente ${fmtNum(t.medido_cliente_m3 + t.complementar_m3, 0)}</span>`)}
      ${(() => {
        const sinal = (v) => `${v >= 0 ? '+' : ''}${fmtNum(v, 0)}`;
        const fs = t.entregue_zcp015_m3 - t.faturado_fs_recebido_m3;
        const cli = t.medido_cliente_m3 - t.faturado_externo_medido_m3;
        const pct = t.diferenca_medicao_pct != null ? ` (${t.diferenca_medicao_pct >= 0 ? '+' : ''}${fmtNum(t.diferenca_medicao_pct, 1)}%)` : '';
        return _metrica('Vol. a faturar', `${t.diferenca_medicao_m3 >= 0 ? '+' : ''}${fmtNum(t.diferenca_medicao_m3, 2)}`,
          `<span title="Entregue − faturado, só notas entregues${pct}. FS: chipmeter (ZCP015) − faturado · Cliente: Medição Clientes − faturado">FS ${sinal(fs)} · cliente ${sinal(cli)}</span>`);
      })()}
      ${_metrica('Notas em aberto', fmtNum(t.em_transito_m3, 2),
                 `<span title="FS: nota sem entrada na ZCP015 (${fmtNum(t.em_transito_fs_m3, 2)} m³) · Cliente: nota sem medição (${fmtNum(t.em_transito_cliente_m3, 2)} m³)">`
                 + `${t.notas_em_transito_fs} NF FS · ${t.notas_em_transito_cliente} NF cliente</span>`,
                 t.em_transito_m3 ? 'var(--amber)' : '')}
      ${_metrica('Transportado', fmtNum(t.transportado_m3, 2), t.pct != null ? `${fmtNum(t.pct, 1)}% do inventário` : 'm³', 'var(--blue)')}
      ${_metrica('Saldo a transportar', fmtNum(t.saldo_m3, 2), 'inventário − transportado', t.saldo_m3 < 0 ? 'var(--red)' : '')}
      ${_metrica('Conversão', t.conversao != null ? fmtNum(t.conversao, 3) : '—', 'inventário ÷ transportado')}
    </div>
    ${t.notas_sem_fator ? `<div style="font-size:12px;color:var(--amber);margin:-4px 0 12px">
      ⚠ ${t.notas_sem_fator} nota(s) em tonelada sem fator de conversão TON → m³ para a fazenda — ficaram fora dos volumes.
      Cadastre o fator em Cadastros → Fat. Conversão.</div>` : ''}

    <div class="card" style="margin-bottom:12px">
      <div class="card-title">Talhões por etapa
        ${t.bloqueados ? `<span class="badge badge-red" style="margin-left:8px;font-size:11px">${t.bloqueados} talhão(ões) bloqueado(s) para apontamento</span>` : ''}
      </div>
      <div style="display:grid;grid-template-columns:repeat(8,minmax(0,1fr));gap:6px">
        ${_dados.por_status.map(s => {
          const ativo = _status === s.status;
          return `<button type="button" class="col-etapa" data-status="${s.status}" data-readonly-ok
            title="${ativo ? 'Mostrar todos' : 'Filtrar este status'}"
            style="text-align:left;padding:8px 10px;border-radius:var(--radius);cursor:pointer;
                   border:1px solid ${ativo ? 'var(--blue)' : 'var(--border)'};
                   background:${ativo ? 'var(--blue-light)' : 'var(--bg)'};color:var(--text)">
            <div style="font-size:11px">${_badge(s.status)}</div>
            <div style="font-size:18px;font-weight:600;margin-top:4px">${s.talhoes}</div>
            <div style="font-size:11px;color:var(--text3)">${fmtNum(s.area_ha, 2)} ha</div>
          </button>`;
        }).join('')}
      </div>
    </div>

    <div class="card">
      <div class="card-title">Talhões por fazenda</div>
      <div style="overflow-x:auto">${_tabela(fazendas)}</div>
    </div>`;

  corpo.querySelectorAll('.col-etapa').forEach(b => {
    b.onclick = () => {
      _status = _status === b.dataset.status ? '' : b.dataset.status;
      document.getElementById('col-status').value = _status;
      _desenhar();
    };
  });
  corpo.querySelectorAll('[data-fazenda]').forEach(tr => {
    tr.onclick = () => {
      const id = Number(tr.dataset.fazenda);
      _fechadas.has(id) ? _fechadas.delete(id) : _fechadas.add(id);
      _desenhar();
    };
  });
  corpo.querySelectorAll('.col-talhao').forEach(tr => {
    tr.onclick = () => _abrirNotas(Number(tr.dataset.jur), tr.dataset.talhao);
  });
}

// ── Abertura do talhão por nota fiscal ────────────────────────────────────────
// Backend: florestal.py::_colheita_notas (mesma classificação dos cards).

const _STATUS_NF = {
  ENTREGUE:     ['Entregue', 'green', 'FS: entrada na ZCP015 · Cliente: medida na Medição Clientes'],
  COMPLEMENTAR: ['Complementar', 'blue', 'Nota complementar de m³ (na Medição Clientes sem quantidade): entregue com o próprio volume faturado'],
  TICKET:       ['Entregue (ticket)', 'blue', 'Cliente: ainda não está na Medição Clientes, mas a transportadora lançou o ticket de descarga no Portal de Campo — vale o volume do ticket até a planilha chegar'],
  EM_ABERTO:    ['Em aberto', 'amber', 'FS: sem entrada na ZCP015 · Cliente: ainda não está na Medição Clientes nem tem ticket de descarga'],
  SEM_FATOR:    ['Sem fator', 'red', 'Nota em tonelada sem fator de conversão TON → m³: fica fora dos volumes'],
};
// Viagem do LogBio (12/12/2026): status + desde quando; a dica traz cada etapa.
const _COR_VIAGEM = { 'Finalizada': 'green', 'Cancelada': 'red', 'Em Carregamento': 'amber', 'Pátio Carregamento': 'amber',
  'Viagem Carregamento': 'gray', 'Viagem Descarga': 'blue', 'Pátio Descarga': 'blue', 'Em Descarga': 'blue' };
const _ETAPAS_VIAGEM = [['saida_vazio', 'Saída vazio'], ['chegada_patio_carregamento', 'Pátio carregamento'],
  ['inicio_carregamento', 'Em carregamento'], ['saida_carregado', 'Saída carregado'],
  ['chegada_patio_descarga', 'Pátio descarga'], ['inicio_descarga', 'Em descarga'], ['finalizada_em', 'Finalizada']];

function _celulaViagem(v) {
  if (!v) return '<span style="color:var(--text3)">—</span>';
  const dica = [`Viagem ${v.codigo}${v.placa ? ` · ${v.placa}` : ''}${v.cte ? ` · CT-e ${v.cte}` : ''}`,
    ..._ETAPAS_VIAGEM.filter(([k]) => v.marcos?.[k]).map(([k, r]) => `${r}: ${fmtDataHora(v.marcos[k])}`)].join('\n');
  return `<span class="badge badge-${_COR_VIAGEM[v.status] || 'gray'}" style="font-size:10px" title="${esc(dica)}">${esc(v.status || '?')}</span>`
    + `${v.alerta ? ' <span title="Viagem com alerta no LogBio" style="color:var(--red)">⚠</span>' : ''}`
    + `${v.desde && v.status !== 'Finalizada' ? ` <span style="color:var(--text3);font-size:10.5px">desde ${fmtDataHora(v.desde)}</span>` : ''}`;
}

let _notas = null;        // resposta da abertura aberta no modal
let _filtroNf = '';       // filtro de status no modal ('' = todos)

async function _abrirNotas(jur, talhao) {
  _filtroNf = '';
  showModal(`<div class="loading">Carregando notas do talhão ${esc(talhao)}...</div>`, { width: '1100px' });
  try {
    _notas = await api.florestal.colheita({ jur, talhao });
    _desenharNotas();
  } catch (e) {
    closeModal();
    toast(e.message, 'error');
  }
}

function _desenharNotas() {
  const box = document.getElementById('modal-box');
  if (!box || !_notas) return;
  const todas = _notas.notas;
  const ls = _filtroNf ? todas.filter(n => n.status === _filtroNf) : todas;
  const th = 'padding:5px 6px;font-size:11px;font-weight:500;color:var(--text2);border-bottom:2px solid var(--border);white-space:nowrap;position:sticky;top:0;background:var(--bg)';
  const td = 'padding:4px 6px;font-size:11.5px;border-bottom:1px solid var(--border);white-space:nowrap';
  const data = (d) => d ? d.split('-').reverse().join('/') : '—';
  const num = (v) => v == null ? '—' : fmtNum(v, 2);
  const sinal = (v) => v == null ? '—' : `${v >= 0 ? '+' : ''}${fmtNum(v, 2)}`;
  const dias = (a, b) => (a && b) ? Math.round((new Date(b) - new Date(a)) / 864e5) : null;
  const hoje = new Date().toISOString().slice(0, 10);

  const cont = {};
  todas.forEach(n => { cont[n.status] = (cont[n.status] || 0) + 1; });
  const tot = { nf: 0, final: 0, faturar: 0 };
  ls.forEach(n => {
    tot.nf += n.medicao_nf_m3 || 0;
    tot.final += n.medicao_final_m3 || 0;
    tot.faturar += n.a_faturar_m3 || 0;
  });

  box.innerHTML = `
    <div style="display:flex;align-items:center;gap:8px;margin-bottom:10px">
      <h3 style="margin:0;font-size:15px">Talhão ${esc(_notas.talhao)} · notas fiscais</h3>
      <span class="text-muted" style="font-size:12px">${esc(_notas.fazenda || '')} (${esc(_notas.numero_jur)})${_notas.projeto_sgf ? ` · SGF ${esc(_notas.projeto_sgf)}` : ''}</span>
      <button class="btn btn-sm" id="btn-col-nf-exportar" style="margin-left:auto" data-readonly-ok
        title="Exportar para Excel as notas listadas (respeita o filtro de status)">Exportar Excel</button>
      <button class="btn btn-sm" onclick="closeModal()" data-readonly-ok>Fechar</button>
    </div>
    <div style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:10px">
      <button type="button" class="btn btn-sm col-nf-filtro ${!_filtroNf ? 'btn-primary' : ''}" data-st="" data-readonly-ok>Todas (${todas.length})</button>
      ${Object.entries(_STATUS_NF).filter(([k]) => cont[k]).map(([k, [r]]) => `
        <button type="button" class="btn btn-sm col-nf-filtro ${_filtroNf === k ? 'btn-primary' : ''}" data-st="${k}" data-readonly-ok>${r} (${cont[k]})</button>`).join('')}
    </div>
    ${!ls.length ? '<div class="empty-state" style="padding:24px">Nenhuma nota fiscal neste talhão.</div>' : `
    <div style="max-height:60vh;overflow:auto">
      <table style="border-collapse:collapse;width:100%">
        <thead><tr>
          <th style="${th};text-align:left">NF</th>
          <th style="${th};text-align:left" title="Nº do romaneio de carregamento no SGF (CEM)">Romaneio SGF</th>
          <th style="${th};text-align:left" title="Romaneio de saída da FS Florestal (ZSD033N) — o que liga a nota ao SGF">Romaneio ZSD033N</th>
          <th style="${th};text-align:left" title="Romaneio de entrada na FS Indústria (ZCP015) — só nota FS recebida">Romaneio ZCP015</th>
          <th style="${th};text-align:left" title="Contrato de venda da FS Florestal (ZSD033N)">Contrato venda</th>
          <th style="${th};text-align:left" title="Nota FS: o elo entre a venda e a entrada — o pedido de compra da FS Indústria na ZCP015 e o contrato de compra (projeto florestal) dele. Nota ainda sem entrada: o previsto pelo cadastro do contrato de venda ou pelas outras notas dele">Contrato compra FS</th>
          <th style="${th};text-align:left">Destino</th>
          <th style="${th};text-align:left" title="Nota FS: filial de entrada na ZCP015; sem entrada, a prevista pelo BP">Filial FS</th>
          <th style="${th};text-align:left">Data NF</th>
          <th style="${th};text-align:left">Data recebimento</th>
          <th style="${th}" title="Dias entre a emissão e o recebimento (em aberto: até hoje)">Dias</th>
          <th style="${th}" title="Volume faturado na nota (ZSD033N), em m³">Medição NF (m³)</th>
          <th style="${th}" title="FS: chipmeter (ZCP015) · Cliente: Medição Clientes · Complementar: o próprio faturado">Medição final (m³)</th>
          <th style="${th};text-align:left">Status</th>
          <th style="${th}" title="Medição final − medição NF">Vol. a faturar (m³)</th>
          <th style="${th};text-align:left" title="Status da viagem no LogBio (sistema logístico) e desde quando está nele; passe o mouse para os horários de cada etapa">Logística</th>
          <th style="${th};text-align:left" title="Pesagem na FS (ZCP015): transportadora, placa do caminhão e peso líquido — só nota FS entregue">Pesagem FS (ZCP015)</th>
        </tr></thead>
        <tbody>
          ${ls.map(n => {
            const [rot, cor, dica] = _STATUS_NF[n.status] || [n.status, 'gray', ''];
            const d = n.data_recebimento ? dias(n.data_nf, n.data_recebimento) : (n.status === 'EM_ABERTO' ? dias(n.data_nf, hoje) : null);
            const ton = n.unidade_nf === 'TO' ? ` title="${fmtNum(n.quantidade_nf, 2)} TO na nota"` : '';
            return `<tr>
              <td style="${td};font-weight:600">${esc(n.nota)}</td>
              <td style="${td}">${n.romaneio_sgf ? esc(n.romaneio_sgf) : '<span style="color:var(--text3)">—</span>'}</td>
              <td style="${td}">${esc(n.romaneio)}</td>
              <td style="${td}">${n.romaneio_zcp015 ? esc(n.romaneio_zcp015) : '<span style="color:var(--text3)">—</span>'}</td>
              <td style="${td}">${n.contrato_venda ? esc(n.contrato_venda) : '<span style="color:var(--text3)">—</span>'}</td>
              <td style="${td}">${!n.pedido_compra ? '<span style="color:var(--text3)">—</span>'
                : `<span${n.compra_prevista ? ' style="color:var(--text2);font-style:italic" title="Nota ainda sem entrada: previsto pelo contrato de venda"' : ''}>${esc(n.contrato_compra || '?')} · ped. ${esc(n.pedido_compra)}${n.compra_prevista ? ' (prev.)' : ''}</span>`}</td>
              <td style="${td};max-width:200px;overflow:hidden;text-overflow:ellipsis" title="BP ${esc(n.bp)} · ${esc(n.cliente)}">
                <span class="badge badge-${n.tipo === 'FS' ? 'blue' : 'gray'}" style="font-size:9px">${n.tipo === 'FS' ? 'FS' : 'Cliente'}</span> ${esc(n.cliente)}</td>
              <td style="${td}">${!n.filial_fs ? '<span style="color:var(--text3)">—</span>'
                : n.filial_fs_prevista ? `<span style="color:var(--text2);font-style:italic" title="Nota ainda sem entrada na ZCP015: filial que mais recebe as notas deste BP">${esc(n.filial_fs)} (prev.)</span>`
                : esc(n.filial_fs)}</td>
              <td style="${td}">${data(n.data_nf)}</td>
              <td style="${td}">${data(n.data_recebimento)}${n.hora_pesagem ? ` <span style="color:var(--text3)">${esc(n.hora_pesagem)}</span>` : ''}</td>
              <td style="${td};text-align:right;${n.status === 'EM_ABERTO' && d > 30 ? 'color:var(--red);font-weight:600' : ''}">${d == null ? '—' : d}</td>
              <td style="${td};text-align:right"${ton}>${num(n.medicao_nf_m3)}${n.unidade_nf === 'TO' ? ' <span style="font-size:9px;color:var(--text3)">TO→m³</span>' : ''}</td>
              <td style="${td};text-align:right">${num(n.medicao_final_m3)}</td>
              <td style="${td}"><span class="badge badge-${cor}" style="font-size:10px" title="${esc(dica)}">${rot}</span></td>
              <td style="${td};text-align:right;${n.a_faturar_m3 < 0 ? 'color:var(--red)' : ''}">${sinal(n.a_faturar_m3)}</td>
              <td style="${td}">${_celulaViagem(n.viagem)}</td>
              <td style="${td};max-width:220px;overflow:hidden;text-overflow:ellipsis" title="${esc(n.transportadora_zcp015 || '')}">${!(n.transportadora_zcp015 || n.placa_zcp015) ? '<span style="color:var(--text3)">—</span>'
                : `${esc(n.transportadora_zcp015 || '—')}<br><span style="color:var(--text2)">${esc(n.placa_zcp015 || 'sem placa')}${n.peso_liquido_t ? ` · ${fmtNum(n.peso_liquido_t, 2)} t` : ''}</span>`}</td>
            </tr>`;
          }).join('')}
        </tbody>
        <tfoot><tr style="font-weight:600">
          <td style="${td}" colspan="11">Total · ${ls.length} nota(s)</td>
          <td style="${td};text-align:right">${fmtNum(tot.nf, 2)}</td>
          <td style="${td};text-align:right">${fmtNum(tot.final, 2)}</td>
          <td style="${td}"></td>
          <td style="${td};text-align:right">${sinal(tot.faturar)}</td>
          <td style="${td}"></td><td style="${td}"></td>
        </tr></tfoot>
      </table>
    </div>`}`;

  box.querySelectorAll('.col-nf-filtro').forEach(b => {
    b.onclick = () => { _filtroNf = b.dataset.st; _desenharNotas(); };
  });
  document.getElementById('btn-col-nf-exportar').onclick = async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    try {
      const p = { jur: _notas.jur_id, talhao: _notas.talhao };
      if (_filtroNf) p.status = _filtroNf;
      const { blob, nome } = await api.florestal.colheitaNotasXlsx(p);
      if (await salvarComoNativo(blob, nome, 'xlsx', 'Excel')) toast(`${ls.length} nota(s) exportada(s).`);
    } catch (err) {
      toast('Erro ao exportar: ' + err.message, 'error');
    } finally {
      btn.disabled = false;
    }
  };
}

// Colunas na ordem do caminho da madeira (08/12/2026): inventário → campo →
// transporte → bloqueio do transporte → faturamento. Cada grupo tem um rótulo
// na 1ª linha do cabeçalho e uma linha vertical à esquerda.
const _GRUPOS = [
  ['', ['Talhão', 'left'], ['Status', 'left']],
  ['Inventário', ['Área (ha)'], ['Inv. (m³/ha)'], ['Inv. (m³)']],
  ['Campo', ['Colhido (m³)'], ['Arrastado (m³)'], ['Estoque (m³)']],
  ['Transporte', ['Transportado (m³)'], ['Transp. (m³/ha)'], ['% transp.'], ['Saldo a transp. (m³)'], ['Conversão']],
  ['Bloqueio de transporte', ['Bloq. transp. (%)'], ['Saldo liberado p/ transp. (m³)'], ['Apontamento', 'left']],
  ['Faturamento', ['Faturado (m³)'], ['Notas em aberto (m³)'], ['Vol. a faturar (m³)']],
];

// Bloqueio por tolerância de transporte (cadastro do JUR/talhão).
// % do inventário transportado que bloqueia o talhão: o próprio ou, vazio,
// o padrão do JUR (marcado "JUR").
function _bloqTransp(l) {
  if (l.limite_transporte_efetivo == null) return '<span style="color:var(--text3)">—</span>';
  const proprio = l.limite_transporte_pct != null;
  return `<span title="${proprio ? 'Limite próprio do talhão' : 'Padrão do JUR'}">${fmtNum(l.limite_transporte_efetivo, 1)}%${proprio ? '' : ' <span style="font-size:10px;color:var(--text3)">JUR</span>'}</span>`;
}

function _apontamento(l) {
  if (l.limite_transporte_efetivo == null) return '<span style="color:var(--text3)">sem limite</span>';
  if (l.bloqueado) {
    return `<span class="badge badge-red" style="font-size:10px" title="Chegou a ${fmtNum(l.limite_transporte_efetivo, 1)}% do inventário transportado">Bloqueado</span>`;
  }
  return `<span class="badge badge-green" style="font-size:10px" title="Bloqueia em ${fmtNum(l.limite_transporte_efetivo, 1)}% do inventário">Liberado</span>`;
}

// Quanto ainda pode ser transportado antes do bloqueio (limite de transporte
// × inventário − transportado). Negativo: já passou do limite.
function _saldoLiberado(v, forte) {
  if (v == null) return '<span style="color:var(--text3)">—</span>';
  return `<span style="${forte ? 'font-weight:600;' : ''}${v < 0 ? 'color:var(--red)' : ''}">${fmtNum(v, 2)}</span>`;
}

function _tabela(fazendas) {
  if (!fazendas.length) return '<div class="empty-state" style="padding:18px">Nenhum talhão com esse status.</div>';
  // Colunas estreitas: o cabeçalho quebra em linhas (white-space normal) e
  // as células têm espaçamento e fonte menores.
  const th = 'padding:4px 4px;font-size:10.5px;font-weight:500;color:var(--text2);white-space:normal;line-height:1.15;vertical-align:bottom;border-bottom:2px solid var(--border)';
  const td = 'padding:3px 4px;font-size:11px;white-space:nowrap;border-bottom:1px solid var(--border)';
  const num = (v, c = 2) => v == null ? '—' : fmtNum(v, c);
  const sep = 'border-left:1px solid var(--border)';   // início de grupo
  const celulas = (l, forte) => {
    const w = forte ? ';font-weight:600' : '';
    return `
      <td style="${td};text-align:right${w};${sep}">${num(l.area_ha)}</td>
      <td style="${td};text-align:right${w}">${l.volume_m3_ha != null ? num(l.volume_m3_ha) : (l.area_ha ? num(l.volume_m3 / l.area_ha) : '—')}</td>
      <td style="${td};text-align:right${w}">${num(l.volume_m3)}</td>
      <td style="${td};text-align:right${w};${sep}">${l.colhido_m3 ? num(l.colhido_m3) : '—'}</td>
      <td style="${td};text-align:right${w}">${l.arrastado_m3 ? num(l.arrastado_m3) : '—'}</td>
      <td style="${td};text-align:right${w}">${l.estoque_m3 ? num(l.estoque_m3) : '—'}</td>
      <td style="${td};text-align:right;font-weight:600;color:var(--blue);${sep}" title="Entregue ZCP015 ${fmtNum(l.entregue_zcp015_m3, 2)} + medido clientes ${fmtNum(l.medido_cliente_m3, 2)} + complementares ${fmtNum(l.complementar_m3, 2)}">${l.transportado_m3 ? num(l.transportado_m3) : '—'}</td>
      <td style="${td};text-align:right${w}">${l.transportado_m3 && l.area_ha ? num(l.transportado_m3 / l.area_ha) : '—'}</td>
      <td style="${td}${w}">${_barra(l.pct)}</td>
      <td style="${td};text-align:right${w};${l.saldo_m3 < 0 ? 'color:var(--red)' : ''}">${num(l.saldo_m3)}</td>
      <td style="${td};text-align:right${w}">${l.conversao != null ? num(l.conversao, 3) : '—'}</td>`;
  };
  // Faturamento: o que foi faturado, o que dele ainda não chegou (notas em
  // aberto) e a diferença de medição das notas que já chegaram (a faturar).
  const faturamento = (l, forte) => {
    const w = forte ? ';font-weight:600' : '';
    return `
      <td style="${td};text-align:right${w};${sep}" title="Faturado das notas já entregues (ZSD033N), como o card Faturado: FS ${fmtNum(l.faturado_fs_recebido_m3, 2)} · clientes ${fmtNum(l.faturado_entregue_m3 - l.faturado_fs_recebido_m3, 2)}. Com as notas em aberto, o emitido é ${fmtNum(l.faturado_m3, 2)} m³">${l.faturado_entregue_m3 ? num(l.faturado_entregue_m3) : '—'}</td>
      <td style="${td};text-align:right${w};${l.em_transito_m3 ? 'color:var(--amber)' : ''}" title="FS sem entrada na ZCP015: ${l.notas_em_transito_fs || 0} NF (${fmtNum(l.em_transito_fs_m3, 2)} m³) · Cliente sem medição: ${l.notas_em_transito_cliente || 0} NF (${fmtNum(l.em_transito_cliente_m3, 2)} m³)">${l.em_transito_m3 ? `${num(l.em_transito_m3)} <span style="font-size:10px">(${l.notas_em_transito_fs || 0} FS · ${l.notas_em_transito_cliente || 0} cli.)</span>` : '—'}</td>
      <td style="${td};text-align:right${w}" title="Entregue − faturado das notas entregues: FS ${fmtNum(l.entregue_zcp015_m3 - l.faturado_fs_recebido_m3, 2)} · clientes ${fmtNum(l.medido_cliente_m3 - l.faturado_externo_medido_m3, 2)}">${l.faturado_entregue_m3 ? `${l.diferenca_medicao_m3 >= 0 ? '+' : ''}${num(l.diferenca_medicao_m3)}` : '—'}</td>`;
  };
  return `
    <table style="border-collapse:collapse;width:100%">
      <thead>
        <tr>${_GRUPOS.map(([g, ...cols], i) => `<th colspan="${cols.length}" style="padding:3px 4px;font-size:10.5px;font-weight:600;color:var(--text);text-align:center;${i ? sep + ';' : ''}${g ? 'border-bottom:1px solid var(--border)' : ''}">${g}</th>`).join('')}</tr>
        <tr>${_GRUPOS.map(([, ...cols], i) => cols.map(([r, al], j) => `<th style="${th};text-align:${al || 'right'}${i && !j ? ';' + sep : ''}">${r}</th>`).join('')).join('')}</tr>
      </thead>
      <tbody>
        ${fazendas.map(f => {
          const tot = _somar(f.linhas);
          const aberta = !_fechadas.has(f.jur_id);
          return `
            <tr data-fazenda="${f.jur_id}" style="background:var(--bg2);cursor:pointer" title="${aberta ? 'Recolher' : 'Expandir'} os talhões">
              <td style="${td};font-weight:600" colspan="2">
                ${aberta ? '▾' : '▸'} ${esc(f.fazenda || '—')}
                <span class="badge badge-green" style="font-size:9px;margin-left:2px">${esc(f.numero_jur)}</span>
                <div class="text-muted" style="font-weight:400;font-size:10px">
                  ${f.projeto_sgf ? `SGF ${esc(f.projeto_sgf)}` : 'sem projeto no SGF'} · ${tot.talhoes} talhão(ões)</div>
              </td>
              ${celulas({ ...tot, volume_m3_ha: null, pct: tot.pct }, true)}
              <td style="${td};text-align:right;${sep}" title="Bloqueio de transporte padrão do JUR (vale para os talhões sem limite próprio)">${f.limite_transporte_pct != null ? `${fmtNum(f.limite_transporte_pct, 1)}% <span style="font-size:10px;color:var(--text3)">padrão</span>` : '<span style="color:var(--text3)">—</span>'}</td>
              <td style="${td};text-align:right" title="Soma do que cada talhão ainda pode transportar (talhão bloqueado conta zero)">${_saldoLiberado(tot.saldo_liberado_m3, true)}</td>
              <td style="${td}">${tot.bloqueados ? `<span class="badge badge-red" style="font-size:10px">${tot.bloqueados} bloq.</span>` : ''}</td>
              ${faturamento(tot, true)}
            </tr>
            ${aberta ? f.linhas.map(l => `
              <tr class="col-talhao" data-jur="${f.jur_id}" data-talhao="${esc(l.talhao)}" style="cursor:pointer" title="Ver as notas fiscais do talhão">
                <td style="${td};padding-left:14px;font-weight:600;color:var(--blue)">${esc(l.talhao)}</td>
                <td style="${td}">${_badge(l.status)}</td>
                ${celulas({ ...l, pct: l.pct_transportado })}
                <td style="${td};text-align:right;${sep}">${_bloqTransp(l)}</td>
                <td style="${td};text-align:right">${_saldoLiberado(l.saldo_ate_bloqueio_m3)}</td>
                <td style="${td}">${_apontamento(l)}</td>
                ${faturamento(l)}
              </tr>`).join('') : ''}`;
        }).join('')}
      </tbody>
    </table>`;
}

// ── Helpers ──────────────────────────────────────────────────────────────────

function _metrica(rotulo, valor, sub, cor) {
  return `<div class="metric">
    <div class="metric-label">${rotulo}</div>
    <div class="metric-value" style="font-size:16px${cor ? `;color:${cor}` : ''}">${valor}</div>
    <div class="metric-sub">${sub || ''}</div>
  </div>`;
}

function _badge(status) {
  const cor = _COR_STATUS[status] || 'gray';
  return `<span class="badge badge-${cor}" style="font-size:10px">${esc(_ROTULO[status] || status)}</span>`;
}

function _barra(pct) {
  if (pct == null) return '—';
  const w = Math.max(0, Math.min(100, pct));
  const cor = pct > 100 ? 'var(--red)' : pct >= 95 ? 'var(--green)' : 'var(--blue)';
  return `<div style="display:flex;align-items:center;gap:4px;justify-content:flex-end">
    <div style="width:30px;height:5px;background:var(--bg2);border-radius:3px;overflow:hidden">
      <div style="width:${w}%;height:100%;background:${cor}"></div></div>
    <span>${fmtNum(pct, 1)}%</span></div>`;
}
