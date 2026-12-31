import { api } from '../api.js';
import { toast } from '../app.js';
import { esc, fmtNum, fmtDataHora } from '../lib/formatar.js';

// Aba "Carregamento" da Operação de Colheita: as notas apontadas no campo
// (Portal de Campo), por dia e por mês — o mesmo relatório da aba
// Carregamento do Portal. Backend: core/services/carregamento.py. A
// sincronização com o Portal (GET + POST) é o "⇅ Atualizar" da barra da
// Operação de Colheita (screens/colheita.js), que recarrega esta aba.

let _dados = null;

export async function montarCarregamento(root) {
  const hoje = new Date();
  const mesAtual = `${hoje.getFullYear()}-${String(hoje.getMonth() + 1).padStart(2, '0')}`;
  root.innerHTML = `
      <div class="card" style="margin-bottom:12px">
        <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
          <select id="car-jur" data-readonly-ok style="height:28px;font-size:12px;min-width:220px">
            <option value="">Fazenda: Todas</option>
          </select>
          <label style="font-size:12px;color:var(--text2)" for="car-mes">Mês</label>
          <input type="month" id="car-mes" value="${mesAtual}" data-readonly-ok style="height:28px;font-size:12px" />
        </div>
        <div id="car-sync-info" style="font-size:11px;color:var(--text3);margin-top:6px"></div>
      </div>
      <div id="car-corpo"><div class="loading">Carregando...</div></div>`;

  document.getElementById('car-jur').onchange = () => carregar();
  document.getElementById('car-mes').onchange = () => carregar();
  await carregar();
}

// Chamado pelo "⇅ Atualizar" da Operação de Colheita depois de sincronizar.
export function recarregarCarregamento() {
  if (!document.getElementById('car-corpo')) return Promise.resolve();
  const info = document.getElementById('car-sync-info');
  if (info) info.textContent = '';
  return carregar();
}

async function carregar(dia) {
  const corpo = document.getElementById('car-corpo');
  if (!corpo) return;
  const p = {};
  const jur = document.getElementById('car-jur').value;
  const mes = document.getElementById('car-mes').value;
  if (jur) p.jur = jur;
  if (mes) p.mes = mes;
  if (dia) p.dia = dia;
  if (!dia) corpo.innerHTML = '<div class="loading">Carregando...</div>';
  try {
    _dados = await api.florestal.carregamento(p);
    const sel = document.getElementById('car-jur');
    const atual = sel.value;
    sel.innerHTML = '<option value="">Fazenda: Todas</option>' + _dados.jurs.map(j =>
      `<option value="${j.id}">${esc(j.fazenda || '—')} (${esc(j.numero_jur)})</option>`).join('');
    sel.value = atual;
    const info = document.getElementById('car-sync-info');
    if (info && !info.textContent) {
      info.textContent = _dados.ultima_recebida
        ? `Último apontamento recebido do Portal de Campo em ${fmtDataHora(_dados.ultima_recebida)}.`
        : 'Nenhum apontamento recebido ainda — clique em ⇅ Atualizar, no alto da tela.';
    }
    desenhar();
    if (dia) document.getElementById('car-notas')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
  } catch (e) {
    corpo.innerHTML = `<div class="empty-state">Erro: ${esc(e.message)}</div>`;
    toast(e.message, 'error');
  }
}

function desenhar() {
  const d = _dados;
  const corpo = document.getElementById('car-corpo');
  const [ano, mm] = d.mes.split('-');
  const rotMes = `${mm}/${ano}`;
  const t = d.total;
  const varias = d.por_fazenda.length > 1;
  const th = 'padding:5px 6px;font-size:11px;font-weight:500;color:var(--text2);border-bottom:2px solid var(--border);text-align:right';
  const td = 'padding:4px 6px;font-size:12px;border-bottom:1px solid var(--border);text-align:right';
  const esq = ';text-align:left';
  const linhaTot = (x) => `<td style="${td}">${x.cargas}</td><td style="${td}">${fmtNum(x.m3, 2)}</td>
      <td style="${td}">${fmtNum(x.entregue_m3, 2)}</td><td style="${td}">${fmtNum(x.medido_m3, 2)}</td>
      <td style="${td};${x.transito_m3 ? 'color:var(--amber)' : ''}">${fmtNum(x.transito_m3, 2)}</td>`;
  const cab = (primeira) => `<tr><th style="${th}${esq}">${primeira}</th><th style="${th}">Cargas</th><th style="${th}">m³</th>
      <th style="${th}" title="Volume da nota das cargas já entregues">Entregue · nota (m³)</th>
      <th style="${th}" title="Volume medido na entrega: chipmeter (ZCP015), Medição Clientes, ticket ou complementar">Entregue · medido (m³)</th>
      <th style="${th}">Em trânsito (m³)</th></tr>`;

  corpo.innerHTML = `
    <div class="metric-row" style="grid-template-columns:repeat(6,minmax(0,1fr));margin-bottom:12px">
      ${metrica('Hoje', `${fmtNum(d.hoje.m3, 2)} m³`, `${d.hoje.cargas} carga(s)`)}
      ${metrica(`No mês (${rotMes})`, `${fmtNum(t.m3, 2)} m³`, `${t.cargas} carga(s) em ${d.dias_com_carga} dia(s)`)}
      ${metrica('Média por dia carregado', `${fmtNum(d.media_dia_m3, 2)} m³`, 'no mês')}
      ${metrica('Entregue (medido)', `${fmtNum(t.medido_m3, 2)} m³`, `${t.entregues} NF já recebida(s) · ${fmtNum(t.entregue_m3, 2)} m³ na nota`, 'var(--green)')}
      ${metrica('Em trânsito', `${fmtNum(t.transito_m3, 2)} m³`, `${t.transito} NF ainda não entregue(s)`, t.transito ? 'var(--amber)' : '')}
      ${metrica('Aguardando aprovação', t.pendentes, 'talhão diferente / bloqueado')}
    </div>
    <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(380px,1fr));gap:12px;margin-bottom:12px">
      <div class="card">
        <div class="card-title">Por dia — ${rotMes}</div>
        <table style="width:100%;border-collapse:collapse"><thead>${cab('Dia')}</thead><tbody>
          ${d.por_dia.length ? d.por_dia.map(x => `<tr style="${x.dia === d.dia ? 'background:var(--blue-light)' : ''}">
              <td style="${td}${esq}"><a href="#" class="car-dia" data-dia="${x.dia}">${fmtDia(x.dia)}</a></td>${linhaTot(x)}</tr>`).join('')
            : `<tr><td colspan="6" style="${td}${esq};color:var(--text3)">Nenhuma carga apontada neste mês.</td></tr>`}
        </tbody>
        ${d.por_dia.length ? `<tfoot><tr style="font-weight:600"><td style="${td}${esq}">Total</td>${linhaTot(t)}</tr></tfoot>` : ''}
        </table>
      </div>
      <div class="card">
        <div class="card-title">Por mês — últimos 12</div>
        <table style="width:100%;border-collapse:collapse"><thead>${cab('Mês')}</thead><tbody>
          ${d.por_mes.map(x => `<tr style="${x.mes === d.mes ? 'background:var(--blue-light)' : ''}">
              <td style="${td}${esq}"><a href="#" class="car-mes" data-mes="${x.mes}">${x.mes.slice(5)}/${x.mes.slice(0, 4)}</a></td>${linhaTot(x)}</tr>`).join('')}
        </tbody></table>
      </div>
    </div>
    <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(380px,1fr));gap:12px;margin-bottom:12px">
      <div class="card">
        <div class="card-title">Por talhão — ${rotMes}</div>
        <table style="width:100%;border-collapse:collapse"><thead><tr>
          ${varias ? `<th style="${th}${esq}">Fazenda</th>` : ''}<th style="${th}${esq}">Talhão</th><th style="${th}">Cargas</th>
          <th style="${th}">m³</th><th style="${th}" title="Volume medido na entrega">Entregue · medido (m³)</th><th style="${th}">Em trânsito (m³)</th></tr></thead><tbody>
          ${d.por_talhao.length ? d.por_talhao.map(x => `<tr>${varias ? `<td style="${td}${esq}">${esc(x.fazenda)}</td>` : ''}
              <td style="${td}${esq};font-weight:600">${esc(x.talhao)}</td><td style="${td}">${x.cargas}</td>
              <td style="${td}">${fmtNum(x.m3, 2)}</td><td style="${td}">${fmtNum(x.medido_m3, 2)}</td><td style="${td}">${fmtNum(x.transito_m3, 2)}</td></tr>`).join('')
            : `<tr><td colspan="6" style="${td}${esq};color:var(--text3)">—</td></tr>`}
        </tbody></table>
      </div>
      ${varias ? `<div class="card">
        <div class="card-title">Por fazenda — ${rotMes}</div>
        <table style="width:100%;border-collapse:collapse"><thead>${cab('Fazenda')}</thead><tbody>
          ${d.por_fazenda.map(x => `<tr><td style="${td}${esq}">${esc(x.fazenda)}</td>${linhaTot(x)}</tr>`).join('')}
        </tbody></table></div>` : ''}
    </div>
    ${d.dia ? `<div class="card" id="car-notas">
      <div class="card-title">Notas carregadas em ${fmtDia(d.dia, true)}
        <a href="#" id="car-fechar-dia" style="font-size:11px;font-weight:400;margin-left:8px">fechar</a></div>
      <table style="width:100%;border-collapse:collapse"><thead><tr>
        <th style="${th}${esq}">NF</th><th style="${th}${esq}">Hora</th>${varias ? `<th style="${th}${esq}">Fazenda</th>` : ''}
        <th style="${th}${esq}">Talhão</th><th style="${th}${esq}">Placa</th><th style="${th}${esq}">Destino</th>
        <th style="${th}">m³</th><th style="${th}" title="Volume medido na entrega: chipmeter (ZCP015), Medição Clientes, ticket ou complementar">Entregue (m³)</th><th style="${th}${esq}">Status da NF</th><th style="${th}${esq}">Apontamento</th>
        <th style="${th}${esq}">Operador</th></tr></thead><tbody>
        ${d.notas_do_dia.length ? d.notas_do_dia.map(n => `<tr>
          <td style="${td}${esq};font-weight:600">${esc(n.nf)}</td><td style="${td}${esq}">${esc(n.hora)}</td>
          ${varias ? `<td style="${td}${esq}">${esc(n.fazenda)}</td>` : ''}
          <td style="${td}${esq}">${esc(n.talhao)}</td><td style="${td}${esq}">${esc(n.placa || '—')}${n.placa_fora_logbio
            ? ` <span title="Programado no LogBio: ${esc(n.placa_logbio)}" style="color:var(--amber);font-weight:600">≠ LogBio ${esc(n.placa_logbio)}</span>` : ''}</td>
          <td style="${td}${esq}">${esc(n.cliente || '—')}</td><td style="${td}">${fmtNum(n.m3, 2)}</td>
          <td style="${td}">${n.vol_entregue_m3 == null ? '—' : fmtNum(n.vol_entregue_m3, 2)}</td>
          <td style="${td}${esq}">${n.entregue ? '<span class="badge badge-green">Entregue</span>'
                                               : '<span class="badge badge-amber">Em trânsito</span>'}</td>
          <td style="${td}${esq}">${esc(n.situacao)}</td><td style="${td}${esq}">${esc(n.operador)}</td></tr>`).join('')
          : `<tr><td colspan="11" style="${td}${esq};color:var(--text3)">Nenhuma carga neste dia.</td></tr>`}
      </tbody></table></div>` : ''}`;

  corpo.querySelectorAll('.car-dia').forEach(a => { a.onclick = (e) => { e.preventDefault(); carregar(a.dataset.dia); }; });
  corpo.querySelectorAll('.car-mes').forEach(a => {
    a.onclick = (e) => { e.preventDefault(); document.getElementById('car-mes').value = a.dataset.mes; carregar(); };
  });
  const fechar = document.getElementById('car-fechar-dia');
  if (fechar) fechar.onclick = (e) => { e.preventDefault(); carregar(); };
}

function metrica(rotulo, valor, sub, cor) {
  return `<div class="metric">
    <div class="metric-label">${rotulo}</div>
    <div class="metric-value" style="font-size:16px${cor ? `;color:${cor}` : ''}">${valor}</div>
    <div class="metric-sub">${sub || ''}</div>
  </div>`;
}

const _SEMANA = ['dom', 'seg', 'ter', 'qua', 'qui', 'sex', 'sáb'];
function fmtDia(iso, comAno) {
  const [a, m, d] = iso.split('-');
  const sem = _SEMANA[new Date(Number(a), Number(m) - 1, Number(d)).getDay()];
  return comAno ? `${d}/${m}/${a}` : `${d}/${m} ${sem}`;
}
