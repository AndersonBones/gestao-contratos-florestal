// Painel "Atualização das bases" — a suíte SGF → ZSD033N → ZCP015
// (core/services/suite_bases.py). A suíte roda numa máquina só (a "vigia",
// com o SAP e o Edge do SGF); este painel, de QUALQUER PC, só deixa o pedido
// e o agendamento na pasta da suíte na rede, acompanha e mostra o histórico.
import { api } from '../api.js';
import { toast, confirm } from '../app.js';
import { esc, fmtDataHora } from '../lib/formatar.js';
import { nivel, isAnonimo } from '../auth.js';
import { cutucarIndicadorSuite } from '../lib/indicador_suite.js';

let _dados = null;
let _timer = null;

const _SITUACAO = {
  ok:          ['OK', 'green'],
  parcial:     ['Parcial', 'amber'],
  erro:        ['Erro', 'red'],
  rodando:     ['Rodando…', 'blue'],
  aguardando:  ['Na fila', 'gray'],
  interrompida: ['Interrompida', 'red'],
};
const _selo = (s) => {
  const [r, c] = _SITUACAO[s] || [s || '—', 'gray'];
  return `<span class="badge badge-${c}">${esc(r)}</span>`;
};
const _hora = (iso) => (iso && iso !== '—') ? fmtDataHora(iso) : '—';
function _duracao(ini, fim) {
  if (!ini || !fim || fim === '—') return '';
  const s = Math.round((new Date(fim) - new Date(ini)) / 1000);
  return s < 60 ? `${s} s` : `${Math.floor(s / 60)} min ${s % 60} s`;
}
// Tempo desde `ini` pelo relógio da pasta da suíte (`agora` do servidor), não
// o deste PC — outro PC com o relógio adiantado mostraria tempo errado.
const _ateAgora = (ini) => _duracao(ini, _dados?.agora || new Date().toISOString());

// Passos de cada base, na ordem — o painel marca o atual (vem de `fase`,
// gravado pela suíte a cada troca de passo).
const _PASSOS = {
  SGF: ['Baixando do SGF', 'Gravando no banco'],
  ZSD033N: ['Abrindo o SAP', 'Exportando do SAP', 'Tratando a planilha', 'Gravando no banco'],
  ZCP015: ['Abrindo o SAP', 'Exportando do SAP', 'Tratando a planilha', 'Gravando no banco'],
};
function _passos(x) {
  const lista = _PASSOS[x.etapa] || [];
  const fase = x.fase || '';
  // "Banco ocupado…" e "Na fila…" são esperas dentro de "Gravando no banco".
  const espera = fase.startsWith('Banco ocupado') || fase.startsWith('Na fila');
  const idx = espera ? lista.indexOf('Gravando no banco') : lista.indexOf(fase);
  return `<div style="display:flex;gap:4px;flex-wrap:wrap;margin-top:6px">${lista.map((p, i) => {
    const feito = idx > i, atual = idx === i;
    const cor = feito ? 'var(--green)' : atual ? 'var(--blue)' : 'var(--text3)';
    return `<span style="font-size:11px;padding:2px 8px;border-radius:10px;border:1px solid ${cor};color:${cor};
      ${atual ? 'font-weight:600' : ''}">${feito ? '✓ ' : ''}${esc(p)}</span>`;
  }).join('')}</div>
  ${espera ? `<div style="font-size:11px;color:var(--amber);margin-top:4px">${esc(fase)}</div>` : ''}`;
}

export async function renderSuiteBases() {
  const root = document.getElementById('screen-root');
  root.innerHTML = `
    <div class="topbar">
      <h2>Atualização das bases</h2>
      <button class="btn btn-primary btn-sm" id="suite-tudo" style="margin-left:auto"
        title="Roda SGF, ZSD033N, ZCP015 e LogBio agora, em sequência, e importa na produção">⇅ Atualizar tudo agora</button>
    </div>
    <div class="content" id="suite-corpo"><div class="loading">Carregando...</div></div>`;
  document.getElementById('suite-tudo').onclick = () => _executar(['SGF', 'ZSD033N', 'ZCP015', 'VIAGENS']);
  await _carregar();
}

// `acompanhando`: a consulta de 2 em 2 s enquanto roda — leve (sem o
// Agendador) e silenciosa (não cobre a tela com "Carregando dados…").
async function _carregar(acompanhando = false) {
  const corpo = document.getElementById('suite-corpo');
  if (!corpo) { _parar(); return; }          // saiu da tela
  try {
    _dados = acompanhando ? await api.suite.acompanhar() : await api.suite.painel();
  } catch (e) {
    corpo.innerHTML = `<div class="empty-state">Erro: ${esc(e.message)}</div>`;
    _parar();
    return;
  }
  _desenhar();
  // Enquanto roda (ou o pedido espera a vigia), acompanha de 2 em 2 s; parado, não consulta.
  if (_dados.rodando || _dados.pedido) { if (!_timer) _timer = setInterval(() => _carregar(true), 2000); }
  else _parar();
}

function _parar() { if (_timer) { clearInterval(_timer); _timer = null; } }

async function _executar(etapas) {
  const nomes = etapas.join(', ');
  const maq = _dados?.vigia?.maquina || 'a máquina da suíte';
  if (!(await confirm(`Atualizar agora: ${esc(nomes)}?<br><br>Roda em <b>${esc(maq)}</b>: o SGF abre o Edge em segundo plano; `
      + 'a ZSD033N e a ZCP015 abrem uma janela própria do SAP, que fecha sozinha no fim.'))) return;
  try {
    await api.suite.executar(etapas);
    toast(`Pedido enviado a ${maq}: ${nomes}.`);
    cutucarIndicadorSuite();
    setTimeout(() => _carregar(true), 1500);  // dá tempo da suíte marcar "rodando"
    if (!_timer) _timer = setInterval(() => _carregar(true), 2000);
  } catch (e) {
    toast(e.message, 'error');
  }
}
window._suiteExecutar = (etapa) => _executar([etapa]);

function _desenhar() {
  const d = _dados;
  const corpo = document.getElementById('suite-corpo');
  const rodando = d.rodando;
  const v = d.vigia;
  // Só a vigia da máquina da suíte roda: fora do ar, o pedido não seria atendido.
  const podeRodar = v.no_ar && !d.pedido && !v.aviso_banco;
  document.getElementById('suite-tudo').disabled = !!rodando || !podeRodar;

  // Sem edição em Base de Dados o app trava os botões da tela (app.js,
  // _aplicarSomenteLeitura) sem dizer nada: o clique "não faz nada". Avisa.
  const leitura = nivel('dados') !== 'EDICAO' ? `
    <div class="card" style="margin-bottom:12px;border-left:3px solid var(--red)">
      <b>Os botões estão travados: ${isAnonimo() ? 'você entrou sem login (somente leitura)' : 'seu usuário só pode ver a Base de Dados'}.</b>
      <p class="text-muted" style="font-size:12px;margin:6px 0 0">Para atualizar ou agendar, ${isAnonimo()
        ? 'saia e entre com seu e-mail e senha' : 'peça a um administrador edição na seção Base de Dados'}.</p>
    </div>` : '';
  // Qual máquina roda a suíte e se ela está respondendo.
  const maquina = !v.instalada ? `
    <div class="card" style="margin-bottom:12px;border-left:3px solid var(--amber)">
      <b>A suíte ainda não foi instalada em nenhuma máquina.</b>
      <p class="text-muted" style="font-size:12px;margin:6px 0 0">Na máquina que vai rodá-la (com o SAP e o Edge), abra o app
        <b>Suíte de Atualização</b> (SuiteBiomassa.exe) e clique em <b>Instalar nesta máquina</b>; lá também ficam as contas do
        SGF, do LogBio e do SAP. Depois disso, atualizar e agendar é por este painel, de qualquer PC.</p>
    </div>` : !v.no_ar ? `
    <div class="card" style="margin-bottom:12px;border-left:3px solid var(--red)">
      <b>A máquina da suíte (${esc(v.maquina)}) não dá sinal desde ${_hora(v.visto_em)}.</b>
      <p class="text-muted" style="font-size:12px;margin:6px 0 0">Ela precisa estar ligada, com o usuário ${esc(v.usuario || '')}
        logado no Windows (a vigia volta sozinha ao entrar). Enquanto isso, nem o botão nem o horário rodam.</p>
    </div>` : `
    <div style="font-size:12px;color:var(--text2);margin-bottom:10px">
      <span class="badge badge-green">No ar</span> Roda em <b>${esc(v.maquina)}</b>${v.esta_maquina ? ' (esta máquina)' : ''}
      · ${esc(v.usuario || '')} · último sinal ${_hora(v.visto_em)}
    </div>`;
  const banco = (v.no_ar && v.aviso_banco) ? `
    <div class="card" style="margin-bottom:12px;border-left:3px solid var(--red)">
      <b>A suíte está parada: o banco ainda não recebeu a versão nova.</b>
      <p class="text-muted" style="font-size:12px;margin:6px 0 0">${esc(v.aviso_banco)}</p>
    </div>` : '';
  const fila = (d.pedido && !rodando) ? `
    <div class="card" style="margin-bottom:12px;border-left:3px solid var(--blue)">
      <b>${d.pedido.iniciado_em ? 'Iniciando' : 'Na fila'}: ${esc((d.pedido.etapas || []).join(', '))}</b>
      <span class="text-muted" style="font-size:12px"> — pedido às ${_hora(d.pedido.pedido_em)}${d.pedido.pedido_por
        ? ` por ${esc(d.pedido.pedido_por)}` : ''}; ${esc(v.maquina || 'a máquina da suíte')} começa em segundos.</span>
    </div>` : '';

  const cartoes = d.etapas.map(e => {
    const u = e.ultima;
    const agora = rodando && rodando.etapas.find(x => x.etapa === e.etapa);
    return `
      <div class="card" style="flex:1;min-width:240px">
        <div style="display:flex;align-items:center;gap:8px;margin-bottom:6px">
          <b>${esc(e.rotulo)}</b>
          <span style="margin-left:auto">${agora ? _selo(agora.situacao) : (u ? _selo(u.situacao) : _selo(null))}</span>
        </div>
        <div style="font-size:12px;color:var(--text2);min-height:34px">
          ${agora && agora.situacao === 'rodando'
            ? `<span style="color:var(--blue);font-weight:600">Atualizando agora</span> · há ${_ateAgora(agora.inicio)}${_passos(agora)}`
            : agora && agora.situacao === 'aguardando' ? 'Na fila desta execução.'
            : agora && agora.fim ? `Nesta execução, às ${_hora(agora.fim)}<br>${esc(agora.resumo || '')}`
            : u ? `Última: ${_hora(u.fim || u.inicio)} · ${esc(u.origem || '')}<br>${esc(u.resumo || '')}`
              : 'Ainda não rodou pela suíte.'}
        </div>
        <button class="btn btn-sm" style="margin-top:8px" ${rodando || !podeRodar ? 'disabled' : ''}
          onclick="window._suiteExecutar('${e.etapa}')">Atualizar só esta</button>
      </div>`;
  }).join('');

  const andamento = rodando ? `
    <div class="card" style="margin-bottom:12px;border-left:3px solid var(--blue)">
      <div style="display:flex;align-items:center;gap:8px;margin-bottom:8px">
        <span class="status-dot run"></span>
        <b>Atualizando — rodando desde ${_hora(rodando.inicio)} (${_ateAgora(rodando.inicio)})</b>
        <span class="text-muted" style="font-size:12px">${esc(rodando.origem)} · em ${esc(rodando.maquina || '')}</span>
      </div>
      <div class="text-muted" style="font-size:11px;margin-bottom:8px">Pode sair desta tela: o andamento segue no
        rodapé do menu e um aviso aparece quando terminar. Não remova nem importe estas bases pela tela enquanto isso.</div>
      <div style="display:flex;gap:16px;flex-wrap:wrap;font-size:12px;margin-bottom:8px">
        ${rodando.etapas.map(x => `<span>${esc(x.rotulo)} ${_selo(x.situacao)}</span>`).join('')}
      </div>
      <pre id="suite-log" style="max-height:260px;overflow:auto;font-size:11px;background:var(--bg2);padding:8px;border-radius:6px;margin:0;white-space:pre-wrap">${esc(d.log)}</pre>
    </div>` : '';

  // Como terminou a última execução, em destaque logo acima dos cartões —
  // a certeza de que rodou (e do que entrou) sem abrir o histórico.
  const ult = (!rodando && !d.pedido && d.historico[0]) || null;
  const corUlt = ult && (ult.situacao === 'ok' ? 'var(--green)' : ult.situacao === 'parcial' ? 'var(--amber)' : 'var(--red)');
  const resultado = ult ? `
    <div class="card" style="margin-bottom:12px;border-left:3px solid ${corUlt}">
      <div style="display:flex;align-items:center;gap:8px">
        <b>${ult.situacao === 'ok' ? 'Última atualização concluída' : ult.situacao === 'parcial' ? 'Última atualização parcial'
          : ult.situacao === 'interrompida' ? 'Última atualização interrompida' : 'Última atualização com erro'}</b>
        ${_selo(ult.situacao)}
        <span class="text-muted" style="font-size:12px">${_hora(ult.inicio)} → ${_hora(ult.fim)} (${_duracao(ult.inicio, ult.fim)}) · ${esc(ult.origem || '')}</span>
      </div>
      <div style="font-size:12px;margin-top:6px;display:grid;gap:3px">
        ${(ult.etapas || []).map(x => `<div><b>${esc(x.etapa)}</b> ${_selo(x.situacao)}
          <span style="color:${x.situacao === 'ok' ? 'var(--text2)' : 'var(--red)'}">${esc(x.resumo || '')}</span></div>`).join('')}
      </div>
    </div>` : '';

  const a = d.agenda;
  const agenda = `
    <div class="card" style="flex:1;min-width:300px">
      <div class="card-title">Agendamento</div>
      <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;font-size:13px">
        <label style="display:flex;align-items:center;gap:6px"><input type="checkbox" id="suite-ativa" ${a.ativa ? 'checked' : ''}> Rodar todo dia às</label>
        <span id="suite-horas" style="display:flex;gap:6px;flex-wrap:wrap">${(a.horas?.length ? a.horas : ['18:00']).map(_campoHora).join('')}</span>
        <button class="btn btn-sm" id="suite-mais-hora" title="Rodar também em outro horário do dia">+ horário</button>
        <button class="btn btn-sm" id="suite-salvar-agenda">Salvar</button>
      </div>
      <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;font-size:13px;margin-top:8px">
        <label for="suite-logbio">LogBio entre os horários:</label>
        <select id="suite-logbio" title="Só o LogBio (sem o SAP), para o Portal de Campo mostrar o caminhão que está indo para a fazenda">
          ${(a.logbio_opcoes || [0, 15, 30, 60]).map(n => `<option value="${n}" ${n === (a.logbio_min ?? 30) ? 'selected' : ''}>${n ? `a cada ${n} min` : 'não (só junto com as bases)'}</option>`).join('')}
        </select>
      </div>
      <div style="font-size:12px;color:var(--text2);margin-top:8px">
        Próxima: ${a.ativa ? _hora(a.proximo) : 'desativado'}${a.ativa && v.instalada && !v.no_ar
          ? ' · <span style="color:var(--red)">só roda com a máquina da suíte no ar</span>' : ''}
      </div>
      <div style="font-size:11px;color:var(--text3);margin-top:6px">Roda todas as bases em ${esc(v.maquina || 'na máquina da suíte')}.
        Horário que passar com ela desligada roda se ela voltar em até 3 h; um que cair durante outra execução é pulado.</div>
    </div>`;

  const c = d.config;
  const config = `
    <details class="card" style="flex:1;min-width:300px">
      <summary class="card-title" style="cursor:pointer;margin:0">Configuração do SAP</summary>
      <div style="display:grid;grid-template-columns:150px 1fr;gap:8px 10px;align-items:center;font-size:12px;margin-top:10px">
        <label>Período</label>
        <select id="suite-periodo" style="height:28px">${Object.entries(d.periodos).map(([k, r]) =>
          `<option value="${k}" ${c.periodo === k ? 'selected' : ''}>${esc(r)} até 31/12/2099</option>`).join('')}</select>
        <label>Pasta dos arquivos</label><input id="suite-pasta" value="${esc(c.pasta_saida)}" style="height:28px">
        <label>Conexão do SAP</label><input id="suite-conexao" value="${esc(c.sap_conexao)}" style="height:28px">
        <label>Tempo limite (min)</label><input id="suite-timeout" type="number" min="2" max="120" value="${esc(c.sap_timeout_min)}" style="height:28px;width:90px">
        <label title="O login no SAP é pelo usuário do Windows da máquina da suíte. Se esse usuário já estiver no SAP em outro PC, o SAP pergunta o que fazer.">Usuário do SAP já em uso</label>
        <select id="suite-logon" style="height:28px">${Object.entries(d.logon_multiplo || {}).map(([k, r]) =>
          `<option value="${k}" ${c.sap_logon_multiplo === k ? 'selected' : ''}>${esc(r)}</option>`).join('')}</select>
      </div>
      <div style="display:flex;justify-content:flex-end;margin-top:10px">
        <button class="btn btn-sm" id="suite-salvar-config">Salvar configuração</button>
      </div>
      <div style="font-size:11px;color:var(--text3);margin-top:6px">A exportação e o tratamento seguem o seu script gravado e o seu
        tratamento_bases.py, que vivem no projeto. Pedidos, andamento e histórico ficam em ${esc(d.pasta)}.</div>
    </details>`;

  const historico = d.historico.length ? `
    <div class="card">
      <div class="card-title">Histórico</div>
      <div class="table-wrap"><table style="font-size:12px">
        <thead><tr><th>Início</th><th>Como</th><th>Bases</th><th>Resultado</th><th>Duração</th></tr></thead>
        <tbody>${d.historico.map(h => `
          <tr><td>${_hora(h.inicio)}</td><td>${esc(h.origem || '')}</td>
            <td>${(h.etapas || []).map(x => `<span title="${esc(x.resumo || '')}" style="margin-right:6px">${esc(x.etapa)} ${_selo(x.situacao)}</span>`).join('')}</td>
            <td>${_selo(h.situacao)}</td><td>${_duracao(h.inicio, h.fim)}</td></tr>`).join('')}
        </tbody>
      </table></div>
    </div>` : '';

  const ultimoLog = (!rodando && d.log) ? `
    <details class="card" style="margin-top:12px">
      <summary class="card-title" style="cursor:pointer;margin:0">Registro da última execução</summary>
      <pre style="max-height:320px;overflow:auto;font-size:11px;background:var(--bg2);padding:8px;border-radius:6px;margin:8px 0 0;white-space:pre-wrap">${esc(d.log)}</pre>
    </details>` : '';

  corpo.innerHTML = `${leitura}${maquina}${banco}${fila}${andamento}${resultado}
    <div style="display:flex;gap:12px;flex-wrap:wrap;margin-bottom:12px">${cartoes}</div>
    <div style="display:flex;gap:12px;flex-wrap:wrap;margin-bottom:12px;align-items:flex-start">${agenda}${config}</div>
    ${historico}${ultimoLog}`;

  const log = document.getElementById('suite-log');
  if (log) log.scrollTop = log.scrollHeight;
  const btnAgenda = document.getElementById('suite-salvar-agenda');
  if (btnAgenda) btnAgenda.onclick = _salvarAgenda;
  const btnMais = document.getElementById('suite-mais-hora');
  if (btnMais) btnMais.onclick = () => {
    const lista = document.getElementById('suite-horas');
    lista.insertAdjacentHTML('beforeend', _campoHora(''));
    lista.lastElementChild.querySelector('input').focus();
  };
  document.getElementById('suite-salvar-config').onclick = _salvarConfig;
}

// Um horário do agendamento, com × para tirar (a suíte roda em cada um).
function _campoHora(h) {
  return `<span style="display:inline-flex;align-items:center;gap:2px">
    <input type="time" value="${esc(h)}" style="height:28px;width:105px">
    <button class="btn btn-sm" title="Tirar este horário" style="padding:0 6px"
      onclick="this.parentElement.remove()">×</button></span>`;
}

async function _salvarAgenda() {
  const horas = [...new Set([...document.querySelectorAll('#suite-horas input[type=time]')]
    .map(i => i.value).filter(Boolean))].sort();
  if (!horas.length) { toast('Deixe ao menos um horário (ou desmarque "Rodar todo dia").', 'error'); return; }
  try {
    const r = await api.suite.agendamento({ ativa: document.getElementById('suite-ativa').checked, horas,
      logbio_min: Number(document.getElementById('suite-logbio').value) });
    _dados.agenda = r.agenda;
    toast(r.agenda.ativa ? `Agendado para todo dia às ${r.agenda.horas.join(', ')}.` : 'Agendamento desativado.');
    _desenhar();
  } catch (e) { toast(e.message, 'error'); }
}

async function _salvarConfig() {
  const v = (id) => document.getElementById(id).value;
  try {
    const r = await api.suite.configurar({
      periodo: v('suite-periodo'), pasta_saida: v('suite-pasta'),
      sap_conexao: v('suite-conexao'), sap_timeout_min: v('suite-timeout'),
      sap_logon_multiplo: v('suite-logon'),
    });
    _dados.config = r.config;
    toast('Configuração salva.');
  } catch (e) { toast(e.message, 'error'); }
}
