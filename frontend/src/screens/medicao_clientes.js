import { api } from '../api.js';
import { toast } from '../app.js';
import { esc, fmtNum, fmtData, fmtDataHora } from '../lib/formatar.js';

// Medição Clientes — volume medido pelos clientes externos em cada nota da FS
// Florestal, cruzado com a ZSD033N por BP do cliente + nº da nota.
// Backend: core/views/medicao_clientes.py + core/services/medicao_clientes.py.

const _SITUACOES = {
  casada:         { r: 'Casada',            cor: 'green', t: 'Nota encontrada na ZSD033N (BP + nº)' },
  ambigua:        { r: 'Ambígua',           cor: 'amber', t: 'Duas notas com o mesmo BP + nº à mesma distância da pesagem — verificar' },
  fora_periodo:   { r: 'Fora do período',   cor: 'gray',  t: 'Pesagem anterior à ZSD033N importada' },
  nao_encontrada: { r: 'Não encontrada',    cor: 'red',   t: 'Período já está na ZSD033N e a nota não aparece para esse BP — verificar' },
};
const _ALERTAS = {
  sem_medicao:       { r: 'Sem medição',       t: 'Quantidade vazia ou zero na planilha' },
  divergente:        { r: 'Divergente',        t: 'Medido difere mais de 30% do faturado' },
};

const _LIMIT = 500;
let _linhas = [], _total = 0, _offset = 0;
let _situacao = '', _alerta = '';
let _arquivo = null;

export async function renderMedicaoClientes() {
  const root = document.getElementById('screen-root');
  root.innerHTML = `
    <div class="topbar"><h2>Medição Clientes</h2></div>
    <div class="content">

      <div class="card" style="margin-bottom:12px">
        <div class="card-title">Importar planilha</div>
        <p style="font-size:13px;color:var(--text2);margin-bottom:14px;line-height:1.6">
          Importe a planilha <strong>Medição Clientes</strong> (.xlsx). Ela tem todo o histórico, então cada
          importação <strong>substitui a base</strong>. O cruzamento com a ZSD033N é feito aqui, por
          <strong>BP do cliente + nº da nota</strong>; as colunas de chave da planilha (nota_fiscal_id, centro_id,
          Centro) não são usadas.
        </p>
        <div class="drop-zone" id="drop-mc">
          <p style="font-weight:500;margin-bottom:4px">Arraste a planilha aqui</p>
          <p class="text-muted" style="font-size:12px;margin-bottom:12px">ou clique para selecionar</p>
          <button class="btn" id="btn-sel-mc" data-readonly-ok>Selecionar arquivo</button>
          <input type="file" id="file-mc" accept=".xlsx" style="display:none" />
        </div>
        <div id="mc-file-info" style="display:none;margin-top:12px;padding:10px 14px;background:var(--bg2);border-radius:var(--radius);font-size:12px">
          <div style="display:flex;align-items:center;gap:10px">
            <div style="flex:1"><span id="mc-file-name" style="font-weight:500"></span>
              <span id="mc-file-size" class="text-muted" style="margin-left:8px"></span></div>
            <button class="btn btn-primary btn-sm" id="btn-mc-importar">Importar</button>
          </div>
        </div>
        <div id="mc-resultado" class="log-box" style="display:none;margin-top:10px"></div>
      </div>

      <div class="card" style="margin-bottom:12px">
        <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:8px">
          <div class="card-title" style="margin:0">Banco de dados</div>
          <button class="btn btn-sm" id="btn-mc-limpar" style="color:var(--red);border-color:var(--red)">Limpar medições</button>
        </div>
        <div id="mc-banco" class="metric-row" style="grid-template-columns:repeat(3,minmax(0,1fr))">
          <div class="loading" style="grid-column:1/-1">Carregando...</div>
        </div>
        <div class="table-wrap" id="mc-hist" style="margin-top:10px"></div>
      </div>

      <div class="card" style="margin-bottom:12px">
        <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
          <div class="card-title" style="margin:0">Filtros</div>
          <select id="mc-cliente" data-readonly-ok style="height:28px;font-size:12px;min-width:240px">
            <option value="">Cliente: Todos</option>
          </select>
          <span style="font-size:12px;color:var(--text2)">Pesagem</span>
          <input type="date" id="mc-ini" data-readonly-ok style="height:28px;font-size:12px">
          <span style="font-size:12px;color:var(--text2)">até</span>
          <input type="date" id="mc-fim" data-readonly-ok style="height:28px;font-size:12px">
          <input id="mc-busca" type="text" placeholder="Nota, cliente, transportadora, localidade…" data-readonly-ok
            style="height:28px;font-size:12px;width:240px">
          <button class="btn btn-primary btn-sm" id="btn-mc-buscar" data-readonly-ok>Buscar</button>
        </div>
      </div>

      <div class="card" style="margin-bottom:12px">
        <div class="card-title">Conciliação com a ZSD033N</div>
        <div id="mc-resumo"><div class="loading">Carregando...</div></div>
      </div>

      <div class="card">
        <div style="display:flex;align-items:center;gap:8px;margin-bottom:8px">
          <div class="card-title" style="margin:0">Medições</div>
          <span id="mc-total" class="text-muted" style="font-size:12px;margin-left:auto"></span>
        </div>
        <div id="mc-tabela" style="overflow:auto;max-height:520px"></div>
        <div style="text-align:center;margin-top:8px;display:none" id="mc-mais-wrap">
          <button class="btn btn-sm" id="btn-mc-mais" data-readonly-ok>Carregar mais ${_LIMIT}</button>
        </div>
      </div>
    </div>`;

  document.getElementById('btn-sel-mc').onclick = () => document.getElementById('file-mc').click();
  document.getElementById('file-mc').onchange = (e) => e.target.files[0] && _selecionar(e.target.files[0]);
  const drop = document.getElementById('drop-mc');
  drop.ondragover = (e) => { e.preventDefault(); drop.classList.add('over'); };
  drop.ondragleave = () => drop.classList.remove('over');
  drop.ondrop = (e) => { e.preventDefault(); drop.classList.remove('over'); e.dataTransfer.files[0] && _selecionar(e.dataTransfer.files[0]); };
  document.getElementById('btn-mc-importar').onclick = (e) => _importar(e.currentTarget);
  document.getElementById('btn-mc-limpar').onclick = _limpar;
  document.getElementById('btn-mc-buscar').onclick = () => _buscar(true);
  document.getElementById('btn-mc-mais').onclick = () => _buscar(false);
  document.getElementById('mc-cliente').onchange = () => _buscar(true);
  document.getElementById('mc-busca').onkeydown = (e) => { if (e.key === 'Enter') _buscar(true); };

  await _carregarBanco();
  await _buscar(true);
}

// ── Importação ───────────────────────────────────────────────────────────────

function _selecionar(arquivo) {
  if (!arquivo.name.toLowerCase().endsWith('.xlsx')) return toast('O arquivo deve ser .xlsx', 'error');
  _arquivo = arquivo;
  document.getElementById('mc-file-name').textContent = arquivo.name;
  document.getElementById('mc-file-size').textContent = `${(arquivo.size / 1024).toFixed(0)} KB`;
  document.getElementById('mc-file-info').style.display = '';
}

async function _importar(btn) {
  if (!_arquivo) return;
  btn.disabled = true; btn.textContent = 'Importando...';
  try {
    const r = await api.medicaoClientes.importar(_arquivo);
    const box = document.getElementById('mc-resultado');
    box.style.display = '';
    box.innerHTML = `<div style="color:var(--green)">✔ ${fmtNum(r.inseridas, 0)} medição(ões) importada(s) de ${fmtNum(r.total_lidas, 0)} linha(s) — base substituída` + (r.novas != null ? ` (${fmtNum(r.novas, 0)} nova(s), ${fmtNum(r.removidas, 0)} removida(s), ${fmtNum(r.iguais, 0)} igual(is) — só a diferença foi gravada)` : '') + ` (${r.duracao_segundos}s)</div>`
      + (r.avisos || []).map(a => `<div style="color:var(--amber)">⚠ ${esc(a)}</div>`).join('');
    toast(`${fmtNum(r.inseridas, 0)} medição(ões) importada(s).`);
    await _carregarBanco();
    await _buscar(true);
  } catch (e) {
    toast(e.message, 'error');
  } finally {
    btn.disabled = false; btn.textContent = 'Importar';
  }
}

async function _limpar() {
  if (!confirm('Remover todas as medições de clientes? Só voltam importando a planilha de novo.')) return;
  try {
    const r = await api.medicaoClientes.limpar();
    toast(`${fmtNum(r.removidos, 0)} medição(ões) removida(s).`);
    await _carregarBanco();
    await _buscar(true);
  } catch (e) { toast(e.message, 'error'); }
}

async function _carregarBanco() {
  try {
    const d = await api.medicaoClientes.historico();
    document.getElementById('mc-banco').innerHTML = `
      ${_metrica('Medições no banco', fmtNum(d.total_registros, 0), d.primeira_pesagem ? `${fmtData(d.primeira_pesagem)} a ${fmtData(d.ultima_pesagem)}` : '—')}
      ${_metrica('Clientes', fmtNum(d.clientes.length, 0), 'BPs distintos')}
      ${_metrica('Última importação', d.ultimas_importacoes[0] ? fmtDataHora(d.ultimas_importacoes[0].importado_em) : '—',
                 d.ultimas_importacoes[0] ? esc(d.ultimas_importacoes[0].nome_arquivo || '') : '')}`;
    const sel = document.getElementById('mc-cliente');
    const atual = sel.value;
    sel.innerHTML = '<option value="">Cliente: Todos</option>' + d.clientes.map(c =>
      `<option value="${esc(c.bp)}">${esc(c.nome || '—')} (${esc(c.bp)})</option>`).join('');
    sel.value = atual;
  } catch (e) {
    document.getElementById('mc-banco').innerHTML = `<div class="empty-state" style="grid-column:1/-1">Erro: ${esc(e.message)}</div>`;
  }
}

// ── Consulta e conciliação ───────────────────────────────────────────────────

function _params() {
  const p = { limit: _LIMIT, offset: _offset };
  const v = (id) => document.getElementById(id)?.value.trim();
  if (v('mc-cliente')) p.cliente = v('mc-cliente');
  if (v('mc-ini')) p.data_inicio = v('mc-ini');
  if (v('mc-fim')) p.data_fim = v('mc-fim');
  if (v('mc-busca')) p.busca = v('mc-busca');
  if (_situacao) p.situacao = _situacao;
  if (_alerta) p.alerta = _alerta;
  return p;
}

async function _buscar(reset) {
  const tab = document.getElementById('mc-tabela');
  if (!tab) return;
  if (reset) { _offset = 0; _linhas = []; tab.innerHTML = '<div class="loading">Carregando...</div>'; }
  try {
    const d = await api.medicaoClientes.dados(_params());
    _total = d.total;
    _linhas = reset ? d.linhas : _linhas.concat(d.linhas);
    _offset = _linhas.length;
    if (reset) _desenharResumo(d.resumo);
    tab.innerHTML = _tabela();
    document.getElementById('mc-total').textContent = `${fmtNum(_linhas.length, 0)} de ${fmtNum(_total, 0)} medição(ões)`;
    document.getElementById('mc-mais-wrap').style.display = _linhas.length < _total ? '' : 'none';
  } catch (e) {
    tab.innerHTML = `<div class="empty-state">Erro: ${esc(e.message)}</div>`;
  }
}

function _desenharResumo(r) {
  const el = document.getElementById('mc-resumo');
  if (!r.total) { el.innerHTML = '<div class="empty-state" style="padding:18px">Nenhuma medição importada.</div>'; return; }
  const chip = (tipo, k, rot, n, cor, titulo) => {
    const ativo = (tipo === 'situacao' ? _situacao : _alerta) === k;
    return `<button type="button" class="mc-chip" data-tipo="${tipo}" data-k="${k}" data-readonly-ok title="${esc(titulo)}"
      style="text-align:left;padding:8px 10px;border-radius:var(--radius);cursor:pointer;color:var(--text);
             border:1px solid ${ativo ? 'var(--blue)' : 'var(--border)'};background:${ativo ? 'var(--blue-light)' : 'var(--bg)'}">
      <div><span class="badge badge-${cor}" style="font-size:10px">${rot}</span></div>
      <div style="font-size:18px;font-weight:600;margin-top:4px">${fmtNum(n, 0)}</div>
    </button>`;
  };
  el.innerHTML = `
    <div style="display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:6px;margin-bottom:6px">
      ${Object.entries(_SITUACOES).map(([k, s]) => chip('situacao', k, s.r, r[k], s.cor, s.t)).join('')}
    </div>
    <div style="display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:6px;margin-bottom:10px">
      ${Object.entries(_ALERTAS).map(([k, a]) => chip('alerta', k, a.r, r[k], r[k] ? 'amber' : 'gray', a.t)).join('')}
      <div style="padding:8px 10px;border-radius:var(--radius);border:1px dashed var(--border)"
        title="Linhas da planilha que caem na mesma nota da ZSD033N que outra linha. Fica uma (a com quantidade e pesagem mais próxima da nota); as outras saem da lista e dos totais. A planilha não é alterada.">
        <div><span class="badge badge-gray" style="font-size:10px">Duplicadas removidas</span></div>
        <div style="font-size:18px;font-weight:600;margin-top:4px">${fmtNum(r.duplicadas_removidas, 0)}</div>
      </div>
    </div>
    ${r.por_unidade.length ? `
      <table style="border-collapse:collapse;width:auto;font-size:12px">
        <thead><tr>
          ${['Unidade', 'Medições casadas', 'Medido', 'Faturado (ZSD033N)', 'Diferença', '%'].map((h, i) =>
            `<th style="padding:4px 10px;font-weight:500;color:var(--text2);text-align:${i ? 'right' : 'left'};border-bottom:1px solid var(--border)">${h}</th>`).join('')}
        </tr></thead>
        <tbody>${r.por_unidade.map(u => `<tr>
          <td style="padding:3px 10px;font-weight:600">${esc(u.unidade)}</td>
          <td style="padding:3px 10px;text-align:right">${fmtNum(u.linhas, 0)}</td>
          <td style="padding:3px 10px;text-align:right">${fmtNum(u.medido, 2)}</td>
          <td style="padding:3px 10px;text-align:right">${fmtNum(u.faturado, 2)}</td>
          <td style="padding:3px 10px;text-align:right;${u.diferenca < 0 ? 'color:var(--red)' : ''}">${u.diferenca >= 0 ? '+' : ''}${fmtNum(u.diferenca, 2)}</td>
          <td style="padding:3px 10px;text-align:right">${u.diferenca_pct != null ? `${u.diferenca_pct >= 0 ? '+' : ''}${fmtNum(u.diferenca_pct, 2)}%` : '—'}</td>
        </tr>`).join('')}</tbody>
      </table>
      <div class="text-muted" style="font-size:11px;margin-top:4px">Só medições casadas e com quantidade, na unidade do material de venda da nota.</div>` : ''}`;
  el.querySelectorAll('.mc-chip').forEach(b => {
    b.onclick = () => {
      const { tipo, k } = b.dataset;
      if (tipo === 'situacao') { _situacao = _situacao === k ? '' : k; _alerta = ''; }
      else { _alerta = _alerta === k ? '' : k; _situacao = ''; }
      _buscar(true);
    };
  });
}

function _tabela() {
  if (!_linhas.length) return '<div class="empty-state" style="padding:18px">Nenhuma medição com esse filtro.</div>';
  const th = 'padding:4px 5px;font-size:10.5px;font-weight:500;color:var(--text2);white-space:normal;line-height:1.15;vertical-align:bottom;border-bottom:2px solid var(--border);position:sticky;top:0;background:var(--bg)';
  const td = 'padding:3px 5px;font-size:11px;white-space:nowrap;border-bottom:1px solid var(--border)';
  const cols = [['Pesagem'], ['Cliente'], ['BP'], ['NF FS'], ['NF terceiro'], ['UM'], ['Medido', 1], ['Faturado ZSD033N', 1],
                ['Dif.', 1], ['Dif. %', 1], ['Situação'], ['Alertas'], ['Data NF'], ['Centro'], ['Romaneio SAP'],
                ['Contrato venda'], ['Transportadora'], ['Umidade', 1]];
  return `
    <table style="border-collapse:collapse;width:100%">
      <thead><tr>${cols.map(([r, n]) => `<th style="${th};text-align:${n ? 'right' : 'left'}">${r}</th>`).join('')}</tr></thead>
      <tbody>${_linhas.map(l => {
        const s = _SITUACOES[l.situacao];
        const alertas = Object.entries(_ALERTAS).filter(([k]) => l[k])
          .map(([, a]) => `<span class="badge badge-amber" style="font-size:9px" title="${esc(a.t)}">${a.r}</span>`).join(' ');
        return `<tr>
          <td style="${td}">${fmtData(l.data_pesagem)}</td>
          <td style="${td};max-width:180px;overflow:hidden;text-overflow:ellipsis" title="${esc(l.cliente)}">${esc(l.cliente || '—')}</td>
          <td style="${td}">${esc(l.bp_cliente)}</td>
          <td style="${td};font-weight:600">${esc(l.nota_fiscal)}</td>
          <td style="${td}">${esc(l.nota_fiscal_terceiro || '—')}</td>
          <td style="${td}" title="Unidade do material de venda da nota (ZSD033N)">${esc(l.unidade_faturada || '—')}</td>
          <td style="${td};text-align:right">${l.quantidade ? fmtNum(l.quantidade, 2) : '—'}</td>
          <td style="${td};text-align:right">${l.faturado != null ? fmtNum(l.faturado, 2) : '—'}</td>
          <td style="${td};text-align:right;${l.diferenca < 0 ? 'color:var(--red)' : ''}">${l.diferenca != null ? `${l.diferenca >= 0 ? '+' : ''}${fmtNum(l.diferenca, 2)}` : '—'}</td>
          <td style="${td};text-align:right;${l.divergente ? 'color:var(--red);font-weight:600' : ''}">${l.diferenca_pct != null ? `${l.diferenca_pct >= 0 ? '+' : ''}${fmtNum(l.diferenca_pct, 1)}%` : '—'}</td>
          <td style="${td}"><span class="badge badge-${s.cor}" style="font-size:9px" title="${esc(s.t)}${l.candidatas > 1 ? ` (${l.candidatas} candidatas)` : ''}">${s.r}</span></td>
          <td style="${td}">${alertas || ''}</td>
          <td style="${td}">${fmtData(l.data_nota)}</td>
          <td style="${td}">${esc(l.centro || '—')}</td>
          <td style="${td}">${esc(l.romaneios || '—')}</td>
          <td style="${td}">${esc(l.contratos || '—')}</td>
          <td style="${td};max-width:140px;overflow:hidden;text-overflow:ellipsis" title="${esc(l.transportadora)}">${esc(l.transportadora || '—')}</td>
          <td style="${td};text-align:right">${l.umidade != null ? fmtNum(l.umidade, 2) : '—'}</td>
        </tr>`;
      }).join('')}</tbody>
    </table>`;
}

// ── Helpers ──────────────────────────────────────────────────────────────────

function _metrica(rotulo, valor, sub) {
  return `<div class="metric"><div class="metric-label">${rotulo}</div>
    <div class="metric-value" style="font-size:16px">${valor}</div><div class="metric-sub">${sub || ''}</div></div>`;
}
