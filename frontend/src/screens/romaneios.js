import { api }  from '../api.js';
import { toast } from '../app.js';
import { esc, fmtNum, fmtValorOuTraco, fmtData, fmtDataHora } from '../lib/formatar.js';

const MATERIAIS = [
  { codigo: '200004', desc: 'Resíduo Florestal' },
  { codigo: '200003', desc: 'Cavaco Eucalipto' },
  { codigo: '200002', desc: 'Casca de Arroz' },
  { codigo: '250008', desc: 'Cavaco de Bambu' },
  { codigo: '200057', desc: 'Pó de Serra' },
  { codigo: '200060', desc: 'Cavaco de Teca' },
  { codigo: '200118', desc: 'Cavaco Palete' },
  { codigo: '200391', desc: 'Caroço de Algodão' },
];

const ANOS = Array.from({ length: 8 }, (_, i) => 2023 + i);

// ── Análise: estado ────────────────────────────────────────────────────────────
const _LIMIT = 500;
let _zcpDados = [], _zcpColFil = {}, _zcpOffset = 0, _zcpTotal = 0, _zcpTotaisServidor = null;
let _zsdDados = [], _zsdColFil = {}, _zsdOffset = 0, _zsdTotal = 0, _zsdTotaisServidor = null;
let _dropCtx  = null;   // 'zcp' | 'zsd'
let _dropCol  = null;
let _dropTmp  = null;

// ── Definição de colunas ───────────────────────────────────────────────────────
const _ZCP_COLS = [
  { key: 'nr_romaneio',        label: 'Romaneio',       align: 'left',  fmt: 'text' },
  { key: 'contrato_compra',    label: 'Contrato',       align: 'left',  fmt: 'text' },
  { key: 'numero_jur',         label: 'N° JUR',         align: 'left',  fmt: 'jur'  },
  { key: 'nome_fornecedor',    label: 'Fornecedor',     align: 'left',  fmt: 'text' },
  { key: 'filial_destino',     label: 'Filial',         align: 'left',  fmt: 'text' },
  { key: 'material_descricao', label: 'Material',       align: 'left',  fmt: 'text' },
  { key: 'volume_m3',          label: 'Qtde (m³)',      align: 'right', fmt: 'num'  },
  { key: 'peso_liquido',       label: 'Peso NF (kg)',   align: 'right', fmt: 'num'  },
  { key: 'valor_total',        label: 'Valor Total',    align: 'right', fmt: 'rs'   },
  { key: 'valor_frete_bruto',  label: 'Frete Bruto',   align: 'right', fmt: 'rs'   },
  { key: 'valor_frete_prov',   label: 'Frete Prov.',   align: 'right', fmt: 'rs'   },
  { key: 'valor_imp_frete',    label: 'Imp. Frete',    align: 'right', fmt: 'rs'   },
  { key: 'tarifa_frete',       label: 'Tarifa R$/kg',  align: 'right', fmt: 'rs4'  },
  { key: 'nr_nota_fiscal',     label: 'NF',             align: 'left',  fmt: 'text' },
  { key: 'data_pesagem',       label: 'Data',           align: 'left',  fmt: 'data' },
];

const _ZSD_COLS = [
  { key: 'nr_romaneio',        label: 'Romaneio',       align: 'left',  fmt: 'text' },
  { key: 'nr_documento',       label: 'Nº Documento',   align: 'left',  fmt: 'text' },
  { key: 'contrato_venda',     label: 'Contrato Venda', align: 'left',  fmt: 'text' },
  { key: 'nome_cliente',       label: 'Cliente',        align: 'left',  fmt: 'text' },
  { key: 'material_descricao', label: 'Material',       align: 'left',  fmt: 'text' },
  { key: 'centro_vendedor',    label: 'Centro',         align: 'left',  fmt: 'text' },
  { key: 'volume_m3',          label: 'Qtde (m³)',      align: 'right', fmt: 'num'  },
  { key: 'valor_unitario',     label: 'Valor Unit.',    align: 'right', fmt: 'rs'   },
  { key: 'valor_total',        label: 'Valor Total',    align: 'right', fmt: 'rs'   },
  { key: 'nr_nota_fiscal',     label: 'NF',             align: 'left',  fmt: 'text' },
  { key: 'data_documento',     label: 'Data',           align: 'left',  fmt: 'data' },
];

const _TH = 'padding:5px 8px;font-size:11px;font-weight:500;text-align:left;color:var(--text2);white-space:nowrap;border-bottom:2px solid var(--border);border-right:1px solid var(--border)';
const _TD = 'padding:3px 8px;border-bottom:1px solid var(--border);border-right:1px solid var(--border);white-space:nowrap';

// ── Render principal ───────────────────────────────────────────────────────────
export async function renderRomaneios() {
  const root = document.getElementById('screen-root');
  root.innerHTML = `
    <div class="topbar"><h2>Romaneios (ZCP015 / ZSD033N)</h2></div>
    <div class="content">

      <!-- Importação -->
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:12px;margin-bottom:12px">
        <div>
          <div class="card" style="margin-bottom:10px">
            <div class="card-title">ZCP015 — Romaneios de Entrada (FS Indústria)</div>
            <p style="font-size:12px;color:var(--text2);margin-bottom:12px;line-height:1.6">
              Exporte o relatório <strong>ZCP015</strong> do SAP em <strong>.xlsx</strong>.
              Cada linha é um romaneio de entrada de biomassa na FS Indústria.
            </p>
            ${_dropZoneHtml('zcp015')}
            <div id="resultado-zcp015"></div>
          </div>
          <div class="card">
            <div class="card-title">Histórico ZCP015</div>
            <div id="hist-zcp015"><div class="loading">Carregando...</div></div>
          </div>
        </div>
        <div>
          <div class="card" style="margin-bottom:10px">
            <div class="card-title">ZSD033N — Romaneios de Saída (FS Florestal)</div>
            <p style="font-size:12px;color:var(--text2);margin-bottom:12px;line-height:1.6">
              Exporte o relatório <strong>ZSD033N</strong> do SAP em <strong>.xlsx</strong>.
              Cada linha é uma saída de biomassa da FS Florestal para FS Indústria ou cliente externo.
            </p>
            ${_dropZoneHtml('zsd033n')}
            <div id="resultado-zsd033n"></div>
          </div>
          <div class="card">
            <div class="card-title">Histórico ZSD033N</div>
            <div id="hist-zsd033n"><div class="loading">Carregando...</div></div>
          </div>
        </div>
      </div>

      <!-- Análise ZCP015 -->
      <div class="card" style="margin-bottom:12px">
        <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:12px">
          <div class="card-title" style="margin:0;flex-shrink:0">Análise ZCP015</div>
          <select id="zcp-ano" style="height:28px;font-size:12px;width:92px">
            <option value="">Exercício</option>
            ${ANOS.map(a => `<option value="${a}">${a}</option>`).join('')}
          </select>
          <select id="zcp-mes" style="height:28px;font-size:12px;width:86px">
            <option value="">Período</option>
            ${Array.from({length:12},(_,i) => `<option value="${i+1}">${String(i+1).padStart(2,'0')}</option>`).join('')}
          </select>
          <input id="zcp-filial" type="text" placeholder="Filial"
            style="height:28px;font-size:12px;width:88px;padding:0 6px;border:1px solid var(--border);border-radius:var(--radius);background:var(--bg1);color:var(--text1)" />
          <input id="zcp-forn" type="text" placeholder="BP Fornecedor"
            style="height:28px;font-size:12px;width:128px;padding:0 6px;border:1px solid var(--border);border-radius:var(--radius);background:var(--bg1);color:var(--text1)" />
          <select id="zcp-mat" style="height:28px;font-size:12px;min-width:150px">
            <option value="">Todos os materiais</option>
            ${MATERIAIS.map(m => `<option value="${m.codigo}">${m.desc}</option>`).join('')}
          </select>
          <button class="btn btn-primary btn-sm" id="btn-zcp-buscar" data-readonly-ok>Buscar</button>
          <span id="zcp-total-label" class="text-muted" style="font-size:12px;margin-left:auto"></span>
        </div>
        <div style="overflow-x:auto;overflow-y:auto;max-height:480px" id="zcp-dados-wrap">
          <div class="empty-state" style="padding:24px">
            Aplique um filtro e clique em <strong>Buscar</strong> para carregar os lançamentos ZCP015.
          </div>
        </div>
        <div id="zcp-totais-row" style="display:none;padding:10px 0 0;border-top:2px solid var(--border);gap:16px;flex-wrap:wrap;margin-top:8px"></div>
        <div style="text-align:center;margin-top:8px;display:none" id="zcp-mais-wrap">
          <button class="btn btn-sm" id="btn-zcp-mais" data-readonly-ok>Carregar mais 500</button>
        </div>
      </div>

      <!-- Análise ZSD033N -->
      <div class="card" style="margin-bottom:12px">
        <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:12px">
          <div class="card-title" style="margin:0;flex-shrink:0">Análise ZSD033N</div>
          <select id="zsd-ano" style="height:28px;font-size:12px;width:92px">
            <option value="">Exercício</option>
            ${ANOS.map(a => `<option value="${a}">${a}</option>`).join('')}
          </select>
          <select id="zsd-mes" style="height:28px;font-size:12px;width:86px">
            <option value="">Período</option>
            ${Array.from({length:12},(_,i) => `<option value="${i+1}">${String(i+1).padStart(2,'0')}</option>`).join('')}
          </select>
          <input id="zsd-cliente" type="text" placeholder="BP Cliente"
            style="height:28px;font-size:12px;width:128px;padding:0 6px;border:1px solid var(--border);border-radius:var(--radius);background:var(--bg1);color:var(--text1)" />
          <select id="zsd-mat" style="height:28px;font-size:12px;min-width:150px">
            <option value="">Todos os materiais</option>
            ${MATERIAIS.map(m => `<option value="${m.codigo}">${m.desc}</option>`).join('')}
          </select>
          <button class="btn btn-primary btn-sm" id="btn-zsd-buscar" data-readonly-ok>Buscar</button>
          <span id="zsd-total-label" class="text-muted" style="font-size:12px;margin-left:auto"></span>
        </div>
        <div style="overflow-x:auto;overflow-y:auto;max-height:480px" id="zsd-dados-wrap">
          <div class="empty-state" style="padding:24px">
            Aplique um filtro e clique em <strong>Buscar</strong> para carregar os lançamentos ZSD033N.
          </div>
        </div>
        <div id="zsd-totais-row" style="display:none;padding:10px 0 0;border-top:2px solid var(--border);gap:16px;flex-wrap:wrap;margin-top:8px"></div>
        <div style="text-align:center;margin-top:8px;display:none" id="zsd-mais-wrap">
          <button class="btn btn-sm" id="btn-zsd-mais" data-readonly-ok>Carregar mais 500</button>
        </div>
      </div>

    </div>`;

  _configurarDrop('zcp015');
  _configurarDrop('zsd033n');
  await Promise.all([_carregarHistorico('zcp015'), _carregarHistorico('zsd033n')]);
  _iniciarAnalises();
}


// ── Drop zone de importação ────────────────────────────────────────────────────

function _dropZoneHtml(tipo) {
  return `
    <div class="drop-zone" id="drop-${tipo}">
      <svg width="36" height="36" viewBox="0 0 40 40" fill="none" style="margin:0 auto 10px;display:block">
        <rect width="40" height="40" rx="8" fill="var(--bg2)"/>
        <path d="M20 8v16M13 17l7-7 7 7M10 28h20" stroke="var(--text2)" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>
      </svg>
      <p style="font-weight:500;font-size:13px;margin-bottom:4px">Arraste o ${tipo.toUpperCase()}.xlsx aqui</p>
      <p class="text-muted" style="font-size:11px;margin-bottom:10px">ou clique para selecionar</p>
      <button class="btn btn-sm" data-readonly-ok onclick="document.getElementById('file-${tipo}').click()">Selecionar</button>
      <input type="file" id="file-${tipo}" accept=".xlsx" style="display:none" />
    </div>
    <div id="file-info-${tipo}" style="display:none;margin-top:10px;padding:8px 12px;background:var(--bg2);border-radius:var(--radius);font-size:12px">
      <div style="display:flex;align-items:center;gap:10px">
        <div style="flex:1">
          <span id="fname-${tipo}" style="font-weight:500"></span>
          <span id="fsize-${tipo}" class="text-muted" style="margin-left:6px"></span>
        </div>
        <button class="btn btn-primary btn-sm" id="btn-imp-${tipo}">Importar</button>
      </div>
    </div>`;
}

function _configurarDrop(tipo) {
  const drop    = document.getElementById(`drop-${tipo}`);
  const fileInp = document.getElementById(`file-${tipo}`);
  if (!drop || !fileInp) return;
  fileInp.onchange = (e) => e.target.files[0] && _selecionarArquivo(tipo, e.target.files[0]);
  drop.ondragover  = (e) => { e.preventDefault(); drop.classList.add('over'); };
  drop.ondragleave = ()  => drop.classList.remove('over');
  drop.ondrop      = (e) => { e.preventDefault(); drop.classList.remove('over');
    const f = e.dataTransfer.files[0]; if (f) _selecionarArquivo(tipo, f); };
}

function _selecionarArquivo(tipo, arquivo) {
  if (!arquivo.name.endsWith('.xlsx')) { toast('Apenas arquivos .xlsx', 'error'); return; }
  document.getElementById(`fname-${tipo}`).textContent = arquivo.name;
  document.getElementById(`fsize-${tipo}`).textContent = _fmtTamanho(arquivo.size);
  document.getElementById(`file-info-${tipo}`).style.display = '';
  document.getElementById(`resultado-${tipo}`).innerHTML = '';
  document.getElementById(`btn-imp-${tipo}`).onclick = () => _executarImport(tipo, arquivo);
}

async function _executarImport(tipo, arquivo) {
  const btn = document.getElementById(`btn-imp-${tipo}`);
  btn.disabled = true; btn.textContent = 'Importando...';
  try {
    const r = tipo === 'zcp015'
      ? await api.romaneios.importarZCP015(arquivo)
      : await api.romaneios.importarZSD033N(arquivo);
    document.getElementById(`resultado-${tipo}`).innerHTML = `
      <div style="margin-top:10px;padding:10px;background:var(--bg2);border-radius:var(--radius);font-size:12px">
        <span style="color:var(--green)">✓</span> <strong>${r.total_lidas}</strong> linhas lidas ·
        <strong style="color:var(--green)">${r.inseridas}</strong> inseridas ·
        <strong style="color:var(--blue)">${r.atualizadas}</strong> atualizadas ·
        ${r.ignoradas ? `<strong style="color:var(--amber)">${r.ignoradas}</strong> ignoradas ·` : ''}
        ${r.duracao_segundos}s
      </div>`;
    toast(`${tipo.toUpperCase()} importado: ${r.inseridas} novos, ${r.atualizadas} atualizados.`);
    await _carregarHistorico(tipo);
  } catch (e) {
    toast(e.message, 'error');
  } finally {
    btn.disabled = false; btn.textContent = 'Importar';
  }
}

async function _carregarHistorico(tipo) {
  const el = document.getElementById(`hist-${tipo}`);
  if (!el) return;
  try {
    const h = tipo === 'zcp015'
      ? await api.romaneios.zcp015Historico()
      : await api.romaneios.zsd033nHistorico();

    const stats = `
      <div class="metric-row" style="grid-template-columns:repeat(4,1fr);margin-bottom:12px">
        <div class="metric"><div class="metric-label">Total</div>
          <div class="metric-value">${fmtNum(h.total_registros)}</div></div>
        <div class="metric"><div class="metric-label">Último import</div>
          <div class="metric-value" style="font-size:13px">${h.ultimo_import ? fmtDataHora(h.ultimo_import) : '—'}</div></div>
        <div class="metric"><div class="metric-label">Exerc. mín.</div>
          <div class="metric-value">${h.exercicio_min || '—'}</div></div>
        <div class="metric"><div class="metric-label">Exerc. máx.</div>
          <div class="metric-value">${h.exercicio_max || '—'}</div></div>
      </div>`;

    if (!h.imports_recentes?.length) {
      el.innerHTML = stats + '<div class="empty-state text-muted">Nenhuma importação ainda.</div>';
      return;
    }

    el.innerHTML = stats + `
      <table>
        <thead><tr>
          <th>Arquivo</th>
          <th style="text-align:right">Lidas</th>
          <th style="text-align:right">Insert.</th>
          <th style="text-align:right">Atual.</th>
          <th>Data</th>
        </tr></thead>
        <tbody>
          ${h.imports_recentes.map((l, i) => `
            <tr ${i === 0 ? 'style="font-weight:500"' : ''}>
              <td>${esc(l.nome_arquivo)}</td>
              <td style="text-align:right">${fmtNum(l.total_lidas)}</td>
              <td style="text-align:right;color:var(--green)">${fmtNum(l.inseridas)}</td>
              <td style="text-align:right;color:var(--blue)">${fmtNum(l.atualizadas)}</td>
              <td class="text-muted" style="font-size:11px">${fmtDataHora(l.importado_em)}</td>
            </tr>`).join('')}
        </tbody>
      </table>`;
  } catch (e) { el.innerHTML = `<div class="empty-state text-muted">${e.message}</div>`; }
}


// ── Análise: inicialização ─────────────────────────────────────────────────────

function _iniciarAnalises() {
  // Dropdown singleton compartilhado entre as duas análises
  if (!document.getElementById('rom-col-drop')) {
    const d = document.createElement('div');
    d.id = 'rom-col-drop';
    d.style.cssText = 'position:fixed;z-index:9999;background:var(--bg);border:1px solid var(--border);'
      + 'border-radius:6px;box-shadow:0 4px 16px rgba(0,0,0,.18);width:240px;display:none';
    d.innerHTML = `
      <div style="padding:8px 8px 4px">
        <input id="rom-drop-busca" type="text" placeholder="Buscar valor…"
          style="width:100%;height:26px;font-size:12px;box-sizing:border-box" />
      </div>
      <div style="padding:2px 8px 4px;border-bottom:1px solid var(--border)">
        <label style="display:flex;align-items:center;gap:6px;font-size:12px;cursor:pointer">
          <input type="checkbox" id="rom-drop-all"> <span>Selecionar tudo</span>
        </label>
      </div>
      <div id="rom-drop-lista" style="max-height:220px;overflow-y:auto;padding:4px 0"></div>
      <div style="padding:8px;border-top:1px solid var(--border);display:flex;gap:6px;justify-content:flex-end">
        <button class="btn btn-sm" id="rom-drop-limpar">Limpar</button>
        <button class="btn btn-primary btn-sm" id="rom-drop-ok">OK</button>
      </div>`;
    document.body.appendChild(d);

    document.getElementById('rom-drop-busca').oninput = _romFiltrarLista;
    document.getElementById('rom-drop-all').onchange  = _romToggleTudo;
    document.getElementById('rom-drop-limpar').onclick = () => {
      if (_dropCtx === 'zcp') delete _zcpColFil[_dropCol];
      else                    delete _zsdColFil[_dropCol];
      _fecharRomDrop();
      _dropCtx === 'zcp' ? (_renderTabelaZCP(), _renderTotaisZCP())
                         : (_renderTabelaZSD(), _renderTotaisZSD());
    };
    document.getElementById('rom-drop-ok').onclick = () => {
      const fil = _dropCtx === 'zcp' ? _zcpColFil : _zsdColFil;
      if (_dropTmp && _dropTmp.size > 0) fil[_dropCol] = _dropTmp;
      else delete fil[_dropCol];
      _fecharRomDrop();
      _dropCtx === 'zcp' ? (_renderTabelaZCP(), _renderTotaisZCP())
                         : (_renderTabelaZSD(), _renderTotaisZSD());
    };
    document.addEventListener('mousedown', e => {
      const dd = document.getElementById('rom-col-drop');
      if (dd && !dd.contains(e.target) && !e.target.closest('.rom-fil-btn')) _fecharRomDrop();
    });
  }

  // Botões Buscar (nova busca — reseta acumulado) e Carregar mais (append)
  document.getElementById('btn-zcp-buscar').onclick = () => { _zcpColFil = {}; _zcpOffset = 0; _zcpDados = []; _buscarZCP(false); };
  document.getElementById('btn-zsd-buscar').onclick = () => { _zsdColFil = {}; _zsdOffset = 0; _zsdDados = []; _buscarZSD(false); };
  document.getElementById('btn-zcp-mais').onclick   = () => _buscarZCP(true);
  document.getElementById('btn-zsd-mais').onclick   = () => _buscarZSD(true);

  // Enter nos inputs de texto
  const enterZCP = e => { if (e.key === 'Enter') { _zcpColFil = {}; _zcpOffset = 0; _zcpDados = []; _buscarZCP(false); } };
  document.getElementById('zcp-filial').onkeydown = enterZCP;
  document.getElementById('zcp-forn').onkeydown   = enterZCP;
  const enterZSD = e => { if (e.key === 'Enter') { _zsdColFil = {}; _zsdOffset = 0; _zsdDados = []; _buscarZSD(false); } };
  document.getElementById('zsd-cliente').onkeydown = enterZSD;
}


// ── Análise ZCP015 ─────────────────────────────────────────────────────────────

// `append`: false = nova busca (reseta acumulado), true = "Carregar mais"
// (mesmo padrão de kob1.js/zsd033n.js) — a tabela ZCP015 tem ~170 mil linhas,
// não dá pra carregar tudo de uma vez.
async function _buscarZCP(append) {
  const wrap  = document.getElementById('zcp-dados-wrap');
  const label = document.getElementById('zcp-total-label');
  const maisW = document.getElementById('zcp-mais-wrap');
  if (!wrap) return;

  const params = { limit: _LIMIT, offset: _zcpOffset };
  const ano    = document.getElementById('zcp-ano')?.value;
  const mes    = document.getElementById('zcp-mes')?.value;
  const filial = document.getElementById('zcp-filial')?.value.trim();
  const forn   = document.getElementById('zcp-forn')?.value.trim();
  const mat    = document.getElementById('zcp-mat')?.value;
  if (ano)    params.exercicio  = ano;
  if (mes)    params.periodo    = mes;
  if (filial) params.filial     = filial;
  if (forn)   params.fornecedor = forn;
  if (mat)    params.material   = mat;

  if (!append) wrap.innerHTML = '<div class="loading">Carregando...</div>';

  try {
    const data = await api.analises.zcp015(params);
    _zcpTotal          = data.total;
    _zcpTotaisServidor = data.totais;
    _zcpOffset        += data.rows.length;
    _zcpDados          = append ? [..._zcpDados, ...data.rows] : data.rows;

    _renderTabelaZCP();
    _renderTotaisZCP();

    if (maisW) maisW.style.display = _zcpOffset < _zcpTotal ? '' : 'none';
  } catch (e) {
    if (!append) wrap.innerHTML = `<div class="empty-state text-muted">Erro: ${esc(e.message)}</div>`;
    if (label) label.textContent = '';
    toast(e.message, 'error');
  }
}

function _zcpFiltrados() {
  const entries = Object.entries(_zcpColFil);
  if (!entries.length) return _zcpDados;
  return _zcpDados.filter(r => entries.every(([k, s]) => !s || s.has(_valStr(r, k))));
}

function _renderTabelaZCP() {
  const wrap  = document.getElementById('zcp-dados-wrap');
  const label = document.getElementById('zcp-total-label');
  if (!wrap) return;
  const vis   = _zcpFiltrados();
  const ativo = Object.keys(_zcpColFil);

  if (!_zcpDados.length) {
    wrap.innerHTML = '<div class="empty-state text-muted">Nenhum resultado.</div>';
    if (label) label.textContent = '';
    return;
  }

  const thead = `<thead style="position:sticky;top:0;z-index:5;background:var(--bg)"><tr>
    ${_ZCP_COLS.map(c => {
      const al  = c.align === 'right' ? 'text-align:right;' : '';
      const fil = ativo.includes(c.key);
      return `<th style="${_TH};${al}">
        <div style="display:flex;align-items:center;gap:4px;justify-content:${c.align === 'right' ? 'flex-end' : 'space-between'}">
          <span>${c.label}</span>
          <button class="rom-fil-btn" data-ctx="zcp" data-col="${c.key}" data-readonly-ok
            title="Filtrar ${c.label}"
            style="flex-shrink:0;border:none;background:none;cursor:pointer;padding:1px 3px;
                   border-radius:3px;font-size:10px;line-height:1;
                   color:${fil ? 'var(--blue)' : 'var(--text3)'}">
            ${fil ? '▼' : '⊟'}
          </button>
        </div>
      </th>`;
    }).join('')}
  </tr></thead>`;

  const tbody = `<tbody>${vis.map(r => `<tr>
    ${_ZCP_COLS.map(c => {
      const al = c.align === 'right' ? 'text-align:right;' : '';
      return `<td style="${_TD};${al}">${_fmtCell(c, r)}</td>`;
    }).join('')}
  </tr>`).join('')}</tbody>`;

  wrap.innerHTML = `<table style="min-width:1800px;border-collapse:collapse;font-size:11px">${thead}${tbody}</table>`;
  wrap.querySelectorAll('.rom-fil-btn').forEach(btn =>
    btn.onclick = e => { e.stopPropagation(); _abrirRomDrop(btn.dataset.ctx, btn.dataset.col, btn); }
  );

  if (label) {
    const info = ativo.length ? ` · ${ativo.length} filtro(s) · ${fmtNum(vis.length)} visíveis` : '';
    label.textContent = `${fmtNum(_zcpDados.length)} de ${fmtNum(_zcpTotal)} carregados${info}`;
  }
}

function _renderTotaisZCP() {
  const el = document.getElementById('zcp-totais-row');
  if (!el) return;
  const vis = _zcpFiltrados();
  if (!vis.length) { el.style.display = 'none'; return; }

  // Sem filtro de coluna ativo: usa o total do servidor (soma TODOS os
  // registros que batem com o filtro de busca, não só os já carregados —
  // ver core/views/analises.py::analise_zcp015). Com filtro de coluna ativo,
  // o servidor não sabe desse filtro (é só client-side), então soma apenas
  // o que já foi carregado.
  const semFiltroCol = Object.keys(_zcpColFil).length === 0 && _zcpTotaisServidor;
  const t = _zcpTotaisServidor || {};
  const vol   = semFiltroCol ? (t.volume_m3         || 0) : vis.reduce((s, r) => s + (r.volume_m3         || 0), 0);
  const peso  = semFiltroCol ? (t.peso_liquido      || 0) : vis.reduce((s, r) => s + (r.peso_liquido      || 0), 0);
  const valt  = semFiltroCol ? (t.valor_total       || 0) : vis.reduce((s, r) => s + (r.valor_total       || 0), 0);
  const fbrut = semFiltroCol ? (t.valor_frete_bruto || 0) : vis.reduce((s, r) => s + (r.valor_frete_bruto || 0), 0);
  const fprov = semFiltroCol ? (t.valor_frete_prov  || 0) : vis.reduce((s, r) => s + (r.valor_frete_prov  || 0), 0);
  const fimp  = semFiltroCol ? (t.valor_imp_frete   || 0) : vis.reduce((s, r) => s + (r.valor_imp_frete   || 0), 0);
  const tar   = peso > 0 ? fbrut / peso : null;
  const subLabel = semFiltroCol
    ? `${fmtNum(vis.length)} registros carregados${_zcpOffset < _zcpTotal ? ` (total: todos os ${fmtNum(_zcpTotal)})` : ''}`
    : `${fmtNum(vis.length)} registros (filtro de coluna ativo)`;

  el.style.display = 'flex';
  el.innerHTML = `
    ${_metrica('Quantidade',   fmtNum(vol)  + ' m³')}
    ${_metrica('Peso NF',      fmtNum(peso) + ' kg')}
    ${_metrica('Valor Total',  fmtValorOuTraco(valt))}
    ${_metrica('Frete Bruto',  fmtValorOuTraco(fbrut))}
    ${_metrica('Frete Prov.',  fmtValorOuTraco(fprov))}
    ${_metrica('Imp. Frete',   fmtValorOuTraco(fimp))}
    ${tar != null ? _metrica('Tarifa R$/kg', fmtRS4(tar)) : ''}
    <span class="text-muted" style="font-size:11px;align-self:center;margin-left:auto">${subLabel}</span>`;
}


// ── Análise ZSD033N ────────────────────────────────────────────────────────────

// `append`: false = nova busca (reseta acumulado), true = "Carregar mais"
async function _buscarZSD(append) {
  const wrap  = document.getElementById('zsd-dados-wrap');
  const label = document.getElementById('zsd-total-label');
  const maisW = document.getElementById('zsd-mais-wrap');
  if (!wrap) return;

  const params = { limit: _LIMIT, offset: _zsdOffset };
  const ano = document.getElementById('zsd-ano')?.value;
  const mes = document.getElementById('zsd-mes')?.value;
  const cli = document.getElementById('zsd-cliente')?.value.trim();
  const mat = document.getElementById('zsd-mat')?.value;
  if (ano) params.exercicio = ano;
  if (mes) params.periodo   = mes;
  if (cli) params.cliente   = cli;
  if (mat) params.material  = mat;

  if (!append) wrap.innerHTML = '<div class="loading">Carregando...</div>';

  try {
    const data = await api.analises.zsd033n(params);
    _zsdTotal          = data.total;
    _zsdTotaisServidor = data.totais;
    _zsdOffset        += data.rows.length;
    _zsdDados          = append ? [..._zsdDados, ...data.rows] : data.rows;

    _renderTabelaZSD();
    _renderTotaisZSD();

    if (maisW) maisW.style.display = _zsdOffset < _zsdTotal ? '' : 'none';
  } catch (e) {
    if (!append) wrap.innerHTML = `<div class="empty-state text-muted">Erro: ${esc(e.message)}</div>`;
    if (label) label.textContent = '';
    toast(e.message, 'error');
  }
}

function _zsdFiltrados() {
  const entries = Object.entries(_zsdColFil);
  if (!entries.length) return _zsdDados;
  return _zsdDados.filter(r => entries.every(([k, s]) => !s || s.has(_valStr(r, k))));
}

function _renderTabelaZSD() {
  const wrap  = document.getElementById('zsd-dados-wrap');
  const label = document.getElementById('zsd-total-label');
  if (!wrap) return;
  const vis   = _zsdFiltrados();
  const ativo = Object.keys(_zsdColFil);

  if (!_zsdDados.length) {
    wrap.innerHTML = '<div class="empty-state text-muted">Nenhum resultado.</div>';
    if (label) label.textContent = '';
    return;
  }

  const thead = `<thead style="position:sticky;top:0;z-index:5;background:var(--bg)"><tr>
    ${_ZSD_COLS.map(c => {
      const al  = c.align === 'right' ? 'text-align:right;' : '';
      const fil = ativo.includes(c.key);
      return `<th style="${_TH};${al}">
        <div style="display:flex;align-items:center;gap:4px;justify-content:${c.align === 'right' ? 'flex-end' : 'space-between'}">
          <span>${c.label}</span>
          <button class="rom-fil-btn" data-ctx="zsd" data-col="${c.key}" data-readonly-ok
            title="Filtrar ${c.label}"
            style="flex-shrink:0;border:none;background:none;cursor:pointer;padding:1px 3px;
                   border-radius:3px;font-size:10px;line-height:1;
                   color:${fil ? 'var(--blue)' : 'var(--text3)'}">
            ${fil ? '▼' : '⊟'}
          </button>
        </div>
      </th>`;
    }).join('')}
  </tr></thead>`;

  const tbody = `<tbody>${vis.map(r => `<tr>
    ${_ZSD_COLS.map(c => {
      const al = c.align === 'right' ? 'text-align:right;' : '';
      return `<td style="${_TD};${al}">${_fmtCell(c, r)}</td>`;
    }).join('')}
  </tr>`).join('')}</tbody>`;

  wrap.innerHTML = `<table style="min-width:1400px;border-collapse:collapse;font-size:11px">${thead}${tbody}</table>`;
  wrap.querySelectorAll('.rom-fil-btn').forEach(btn =>
    btn.onclick = e => { e.stopPropagation(); _abrirRomDrop(btn.dataset.ctx, btn.dataset.col, btn); }
  );

  if (label) {
    const info = ativo.length ? ` · ${ativo.length} filtro(s) · ${fmtNum(vis.length)} visíveis` : '';
    label.textContent = `${fmtNum(_zsdDados.length)} de ${fmtNum(_zsdTotal)} carregados${info}`;
  }
}

function _renderTotaisZSD() {
  const el = document.getElementById('zsd-totais-row');
  if (!el) return;
  const vis = _zsdFiltrados();
  if (!vis.length) { el.style.display = 'none'; return; }

  const semFiltroCol = Object.keys(_zsdColFil).length === 0 && _zsdTotaisServidor;
  const vol  = semFiltroCol ? (_zsdTotaisServidor.volume_m3   || 0) : vis.reduce((s, r) => s + (r.volume_m3   || 0), 0);
  const valt = semFiltroCol ? (_zsdTotaisServidor.valor_total || 0) : vis.reduce((s, r) => s + (r.valor_total || 0), 0);
  const subLabel = semFiltroCol
    ? `${fmtNum(vis.length)} registros carregados${_zsdOffset < _zsdTotal ? ` (total: todos os ${fmtNum(_zsdTotal)})` : ''}`
    : `${fmtNum(vis.length)} registros (filtro de coluna ativo)`;

  el.style.display = 'flex';
  el.innerHTML = `
    ${_metrica('Quantidade',  fmtNum(vol) + ' m³')}
    ${_metrica('Valor Total', fmtValorOuTraco(valt))}
    <span class="text-muted" style="font-size:11px;align-self:center;margin-left:auto">${subLabel}</span>`;
}


// ── Dropdown de filtro de coluna ───────────────────────────────────────────────

function _abrirRomDrop(ctx, col, btn) {
  if (_dropCtx === ctx && _dropCol === col) { _fecharRomDrop(); return; }
  _dropCtx = ctx;
  _dropCol = col;
  const colFil = ctx === 'zcp' ? _zcpColFil : _zsdColFil;
  const dados  = ctx === 'zcp' ? _zcpDados  : _zsdDados;
  _dropTmp = colFil[col] ? new Set(colFil[col]) : null;

  const unicos = [...new Set(dados.map(r => _valStr(r, col)))].sort((a, b) => a.localeCompare(b, 'pt-BR'));
  document.getElementById('rom-drop-busca').value = '';
  _romRenderLista(unicos);
  _romSincAll();

  const d    = document.getElementById('rom-col-drop');
  const rect = btn.getBoundingClientRect();
  d.style.display = '';
  const dh    = d.offsetHeight || 340;
  const below = window.innerHeight - rect.bottom;
  d.style.top  = (below > dh ? rect.bottom + 2 : rect.top - dh - 2) + 'px';
  d.style.left = Math.min(rect.left, window.innerWidth - 250) + 'px';
}

function _fecharRomDrop() {
  const d = document.getElementById('rom-col-drop');
  if (d) d.style.display = 'none';
  _dropCtx = null;
  _dropCol = null;
}

function _romRenderLista(unicos) {
  const lista = document.getElementById('rom-drop-lista');
  lista.innerHTML = unicos.map(v => {
    const checked = !_dropTmp || _dropTmp.has(v) ? 'checked' : '';
    return `<label style="display:flex;align-items:center;gap:6px;padding:2px 8px;font-size:12px;cursor:pointer;white-space:nowrap">
      <input type="checkbox" class="rom-drop-chk" value="${esc(v)}" ${checked}>
      <span style="overflow:hidden;text-overflow:ellipsis">${esc(v)}</span>
    </label>`;
  }).join('');
  lista.querySelectorAll('.rom-drop-chk').forEach(cb =>
    cb.onchange = () => {
      if (!_dropTmp) {
        const all = [...lista.querySelectorAll('.rom-drop-chk')].map(c => c.value);
        _dropTmp = new Set(all);
      }
      cb.checked ? _dropTmp.add(cb.value) : _dropTmp.delete(cb.value);
      _romSincAll();
    }
  );
}

function _romFiltrarLista() {
  const q = document.getElementById('rom-drop-busca').value.toLowerCase();
  document.getElementById('rom-drop-lista').querySelectorAll('label').forEach(lbl => {
    lbl.style.display = lbl.textContent.toLowerCase().includes(q) ? '' : 'none';
  });
}

function _romToggleTudo() {
  const all  = document.getElementById('rom-drop-all').checked;
  const chks = document.getElementById('rom-drop-lista').querySelectorAll('.rom-drop-chk');
  chks.forEach(cb => cb.checked = all);
  _dropTmp = all ? null : new Set();
}

function _romSincAll() {
  const chks = [...document.getElementById('rom-drop-lista').querySelectorAll('.rom-drop-chk')];
  const todos = chks.every(c => c.checked);
  document.getElementById('rom-drop-all').checked = todos;
  if (todos) _dropTmp = null;
}


// ── Helpers ────────────────────────────────────────────────────────────────────

function _valStr(r, key) {
  const v = r[key];
  if (v === null || v === undefined || v === '') return '(vazio)';
  return String(v);
}

function _fmtCell(c, r) {
  const v = r[c.key];
  switch (c.fmt) {
    case 'num':  return fmtNum(v);
    case 'rs':   return fmtValorOuTraco(v);
    case 'rs4':  return v != null ? fmtRS4(v) : '—';
    case 'jur':  return v
      ? `<span class="badge badge-blue" style="font-size:10px">${esc(v)}</span>`
      : '<span style="color:var(--text3)">—</span>';
    case 'data': return fmtData(v);
    default:     return esc(v ?? '—');
  }
}

function _metrica(label, value) {
  return `<div class="metric" style="min-width:130px">
    <div class="metric-label">${label}</div>
    <div class="metric-value" style="font-size:15px">${value}</div>
  </div>`;
}

function fmtRS4(n) {
  if (n == null) return '—';
  return Number(n).toLocaleString('pt-BR', { minimumFractionDigits: 4, maximumFractionDigits: 4 });
}
function _fmtTamanho(b) {
  if (b < 1024) return b + 'B';
  if (b < 1048576) return (b / 1024).toFixed(1) + 'KB';
  return (b / 1048576).toFixed(1) + 'MB';
}
