import { api } from '../api.js';
import { toast } from '../app.js';
import { esc, fmtNum } from '../lib/formatar.js';

// Aba "Descarga Clientes" da Operação de Colheita: as notas de CLIENTE
// externo, com o ticket de descarga que a transportadora lança no Portal de
// Campo (aba Tickets de descarga) e a medição da planilha Medição Clientes.
// Com ticket e sem planilha a nota já conta como entregue pelo volume do
// ticket; quando a planilha chega, vale ela e a diferença aparece aqui.
// Backend: core/views/florestal.py::dados_descarga_clientes. Os tickets
// chegam pelo "⇅ Atualizar" da Operação de Colheita (screens/colheita.js).

const _SIT = {
  SEM_TICKET:    ['amber', 'Sem planilha e sem ticket: a nota segue em aberto'],
  TICKET:        ['blue', 'Conta como entregue pelo volume do ticket até a planilha Medição Clientes chegar'],
  TICKET_SEM_M3: ['red', 'Ticket só com peso e o JUR sem fator t → m³: a nota segue em aberto'],
  CONFERIDO:     ['green', 'A planilha chegou: vale ela; a coluna Planilha − ticket mostra a diferença'],
  PLANILHA:      ['gray', 'Medida pela planilha, sem ticket'],
  COMPLEMENTAR:  ['gray', 'Nota complementar de m³: entregue com o próprio volume faturado'],
  SEM_FATOR:     ['red', 'Nota em tonelada sem fator de conversão'],
};
// Ordem dos filtros; "" = todas.
const _ORDEM = ['SEM_TICKET', 'TICKET', 'TICKET_SEM_M3', 'CONFERIDO', 'PLANILHA', 'COMPLEMENTAR', 'SEM_FATOR'];

let _dados = null;
let _filtro = 'SEM_TICKET';
let _busca = '';

export async function montarDescarga(root) {
  root.innerHTML = `
      <div class="card" style="margin-bottom:12px">
        <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
          <select id="dc-jur" data-readonly-ok style="height:28px;font-size:12px;min-width:220px">
            <option value="">Fazenda: Todas</option>
          </select>
          <input type="search" id="dc-busca" data-readonly-ok placeholder="Nota, romaneio, cliente, transportadora, ticket ou placa"
            style="height:28px;font-size:12px;min-width:280px;flex:1">
        </div>
        <div style="font-size:11px;color:var(--text3);margin-top:6px">
          A transportadora lança o ticket no Portal de Campo; ele chega aqui pelo ⇅ Atualizar, no alto da tela.</div>
      </div>
      <div id="dc-corpo"><div class="loading">Carregando...</div></div>`;
  document.getElementById('dc-jur').onchange = () => carregar();
  document.getElementById('dc-busca').oninput = (e) => { _busca = e.target.value.trim().toLowerCase(); desenhar(); };
  await carregar();
}

// Chamado pelo "⇅ Atualizar" da Operação de Colheita depois de sincronizar.
export function recarregarDescarga() {
  if (!document.getElementById('dc-corpo')) return Promise.resolve();
  return carregar();
}

async function carregar() {
  const corpo = document.getElementById('dc-corpo');
  if (!corpo) return;
  const p = {};
  const jur = document.getElementById('dc-jur').value;
  if (jur) p.jur = jur;
  corpo.innerHTML = '<div class="loading">Carregando...</div>';
  try {
    _dados = await api.florestal.descargaClientes(p);
    const sel = document.getElementById('dc-jur');
    const atual = sel.value;
    sel.innerHTML = '<option value="">Fazenda: Todas</option>' + _dados.jurs.map(j =>
      `<option value="${j.id}">${esc(j.fazenda || '—')} (${esc(j.numero_jur)})</option>`).join('');
    sel.value = atual;
    desenhar();
  } catch (e) {
    corpo.innerHTML = `<div class="empty-state">Erro: ${esc(e.message)}</div>`;
    toast(e.message, 'error');
  }
}

function _casa(n) {
  if (!_busca) return true;
  const tk = n.ticket || {};
  return [n.nota, n.romaneio, n.romaneio_sgf, n.cem, n.cliente, n.bp, n.transportadora, n.placa,
    n.fazenda, n.talhao, tk.numero]
    .some(v => String(v || '').toLowerCase().includes(_busca));
}

function desenhar() {
  const corpo = document.getElementById('dc-corpo');
  if (!corpo || !_dados) return;
  const r = _dados.resumo;
  const todas = _dados.notas.filter(_casa);
  const ls = _filtro ? todas.filter(n => n.situacao === _filtro) : todas;
  const cont = {};
  todas.forEach(n => { cont[n.situacao] = (cont[n.situacao] || 0) + 1; });

  const th = 'padding:5px 6px;font-size:11px;font-weight:500;color:var(--text2);border-bottom:2px solid var(--border);text-align:right;white-space:nowrap';
  const td = 'padding:4px 6px;font-size:12px;border-bottom:1px solid var(--border);text-align:right;white-space:nowrap';
  const esq = ';text-align:left';
  const nada = '<span style="color:var(--text3)">—</span>';

  const cards = [
    ['SEM_TICKET', 'Aguardando ticket'], ['TICKET', 'Entregue pelo ticket'], ['CONFERIDO', 'Planilha + ticket'],
  ].map(([k, rot]) => `
    <div class="metric">
      <div class="metric-label">${rot}</div>
      <div class="metric-value" style="font-size:16px">${r[k].notas} NF</div>
      <div class="metric-sub">${fmtNum(r[k].m3, 2)} m³ faturados</div>
    </div>`).join('');

  corpo.innerHTML = `
    <div class="metrics" style="display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:10px;margin-bottom:12px">${cards}</div>
    <div style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:10px">
      <button type="button" class="btn btn-sm dc-filtro ${!_filtro ? 'btn-primary' : ''}" data-sit="" data-readonly-ok>Todas (${todas.length})</button>
      ${_ORDEM.filter(k => cont[k] || k === _filtro).map(k => `
        <button type="button" class="btn btn-sm dc-filtro ${_filtro === k ? 'btn-primary' : ''}" data-sit="${k}" data-readonly-ok
          title="${esc(_SIT[k][1])}">${esc(r[k].rotulo)} (${cont[k] || 0})</button>`).join('')}
    </div>
    ${!ls.length ? '<div class="empty-state" style="padding:24px">Nenhuma nota nesta situação.</div>' : `
    <div class="card" style="padding:0;overflow:auto;max-height:65vh">
      <table style="border-collapse:collapse;width:100%">
        <thead style="position:sticky;top:0;background:var(--bg);z-index:1"><tr>
          <th style="${th}${esq}">NF</th>
          <th style="${th}${esq}">Data NF</th>
          <th style="${th}${esq}" title="Romaneio de saída da FS Florestal: o mesmo nº na ZSD033N e no SGF (coluna Extra 01 do SGF). O CEM do SGF aparece ao passar o mouse">Romaneio (ZSD033N / SGF)</th>
          <th style="${th}${esq}" title="Nome do cadastro de Clientes (pelo BP); sem cadastro, o da ZSD033N">Cliente</th>
          <th style="${th}${esq}">Fazenda · talhão</th>
          <th style="${th}${esq}">Transportadora · placa</th>
          <th style="${th}" title="Volume faturado na nota, em m³">NF (m³)</th>
          <th style="${th}${esq}">Ticket</th>
          <th style="${th}${esq}">Descarga</th>
          <th style="${th}" title="Peso líquido do ticket, em toneladas">Peso (t)</th>
          <th style="${th}" title="m³ do ticket: o volume informado ou, só com peso, o peso × fator do JUR">Ticket (m³)</th>
          <th style="${th}" title="Medição do cliente na planilha Medição Clientes">Planilha (m³)</th>
          <th style="${th}" title="Planilha − ticket">Planilha − ticket</th>
          <th style="${th}" title="Medição final (planilha ou ticket) − NF">Vol. a faturar</th>
          <th style="${th}${esq}">Situação</th>
          <th style="${th}" title="Dias desde a emissão, para as notas ainda em aberto">Dias</th>
        </tr></thead>
        <tbody>${ls.map(n => {
          const tk = n.ticket;
          const [cor, dica] = _SIT[n.situacao] || ['gray', ''];
          return `<tr>
            <td style="${td}${esq};font-weight:600">${esc(n.nota)}</td>
            <td style="${td}${esq}">${data(n.data_nf)}</td>
            <td style="${td}${esq}"${n.cem ? ` title="CEM ${esc(n.cem)} no SGF"` : ''}>${esc(n.romaneio || '—')}${n.romaneio_sgf ? ''
              : ' <span class="badge badge-amber" style="font-size:9px" title="Romaneio só na ZSD033N: não está no SGF">sem SGF</span>'}</td>
            <td style="${td}${esq};max-width:200px;overflow:hidden;text-overflow:ellipsis" title="BP ${esc(n.bp)} · ${esc(n.cliente)}">${esc(n.cliente)}</td>
            <td style="${td}${esq}">${esc(n.fazenda || '—')} · ${esc(n.talhao || '—')}</td>
            <td style="${td}${esq};max-width:200px;overflow:hidden;text-overflow:ellipsis" title="${esc(n.transportadora)}">${esc(n.transportadora || '—')}${n.placa ? ` · ${esc(n.placa)}` : ''}</td>
            <td style="${td}">${num(n.medicao_nf_m3)}</td>
            <td style="${td}${esq}" ${tk ? `title="Lançado por ${esc(tk.lancado_por || '—')}${tk.transportadora ? ` · ${esc(tk.transportadora)}` : ''}"` : ''}>${tk ? `<b>${esc(tk.numero)}</b>` : nada}</td>
            <td style="${td}${esq}">${tk ? dataHora(tk.descarregado_em) : nada}</td>
            <td style="${td}">${tk && tk.peso_liquido_t != null ? fmtNum(tk.peso_liquido_t, 2) : nada}</td>
            <td style="${td}">${tk && tk.m3 != null ? fmtNum(tk.m3, 2) : nada}</td>
            <td style="${td}">${n.medicao_cliente_m3 != null ? fmtNum(n.medicao_cliente_m3, 2) : nada}</td>
            <td style="${td};${Math.abs(n.diferenca_ticket_m3 || 0) >= 1 ? 'color:var(--amber);font-weight:600' : ''}">${n.diferenca_ticket_m3 != null ? sinal(n.diferenca_ticket_m3) : nada}</td>
            <td style="${td};${n.a_faturar_m3 < 0 ? 'color:var(--red)' : ''}">${n.a_faturar_m3 != null ? sinal(n.a_faturar_m3) : nada}</td>
            <td style="${td}${esq}"><span class="badge badge-${cor}" style="font-size:10px" title="${esc(dica)}">${esc(r[n.situacao].rotulo)}</span></td>
            <td style="${td};${n.dias > 30 ? 'color:var(--red);font-weight:600' : ''}">${n.dias != null ? n.dias : nada}</td>
          </tr>`;
        }).join('')}</tbody>
      </table>
    </div>`}`;

  corpo.querySelectorAll('.dc-filtro').forEach(b => {
    b.onclick = () => { _filtro = b.dataset.sit; desenhar(); };
  });
}

function num(v) { return v == null ? '—' : fmtNum(v, 2); }
function sinal(v) { return `${v > 0 ? '+' : ''}${fmtNum(v, 2)}`; }
function data(s) {
  if (!s) return '—';
  const [a, m, d] = String(s).slice(0, 10).split('-');
  return `${d}/${m}/${a}`;
}
function dataHora(s) {
  if (!s) return '—';
  const d = new Date(s);
  return isNaN(d) ? '—' : d.toLocaleString('pt-BR', { day: '2-digit', month: '2-digit', year: '2-digit', hour: '2-digit', minute: '2-digit' });
}
