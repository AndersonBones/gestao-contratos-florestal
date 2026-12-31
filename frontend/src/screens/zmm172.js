import { api } from '../api.js';
import { toast } from '../app.js';
import { esc, fmtNum, fmtValor, fmtData, fmtDataHora } from '../lib/formatar.js';

export async function renderZmm172() {
  const root = document.getElementById('screen-root');
  root.innerHTML = `
    <div class="topbar">
      <h2>Importar ZMM172</h2>
    </div>
    <div class="content">

      <div class="card" style="margin-bottom:12px">
        <div class="card-title">Importar arquivo</div>
        <p style="font-size:13px;color:var(--text2);margin-bottom:14px;line-height:1.6">
          Exporte o relatório <strong>ZMM172</strong> (contratos de compra e pedidos) do SAP
          em <strong>.xlsx</strong> e importe abaixo. É uma <strong>fotografia da posição
          atual</strong>: cada importação <strong>substitui a base inteira</strong>, para
          contrato encerrado ou pedido que saiu do relatório não ficar para trás.
        </p>

        <div class="drop-zone" id="drop-zmm172">
          <svg width="40" height="40" viewBox="0 0 40 40" fill="none" style="margin:0 auto 12px;display:block">
            <rect width="40" height="40" rx="8" fill="var(--bg2)"/>
            <path d="M20 8v16M13 17l7-7 7 7M10 28h20" stroke="var(--text2)" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>
          </svg>
          <p style="font-weight:500;margin-bottom:4px">Arraste o arquivo ZMM172.xlsx aqui</p>
          <p class="text-muted" style="font-size:12px;margin-bottom:12px">ou clique para selecionar</p>
          <button class="btn" id="btn-sel-zmm172" data-readonly-ok>Selecionar arquivo</button>
          <input type="file" id="file-zmm172" accept=".xlsx" style="display:none" />
        </div>

        <div id="zm-file-info" style="display:none;margin-top:12px;padding:10px 14px;background:var(--bg2);border-radius:var(--radius);font-size:12px">
          <div style="display:flex;align-items:center;gap:10px">
            <div style="flex:1">
              <span id="zm-file-name" style="font-weight:500"></span>
              <span id="zm-file-size" class="text-muted" style="margin-left:8px"></span>
            </div>
            <button class="btn btn-primary btn-sm" id="btn-zm-importar" style="flex-shrink:0">Importar</button>
          </div>
        </div>
      </div>

      <div class="card" id="zm-card-progresso" style="display:none;margin-bottom:12px">
        <div class="card-title">Processando...</div>
        <div style="height:4px;background:var(--bg2);border-radius:2px;overflow:hidden;margin-bottom:12px">
          <div id="zm-barra-prog" style="height:100%;width:0%;background:var(--blue);border-radius:2px;transition:width .4s"></div>
        </div>
        <div id="zm-status-msg" class="text-muted" style="font-size:12px">Lendo arquivo...</div>
      </div>

      <div class="card" id="zm-card-resultado" style="display:none;margin-bottom:12px">
        <div class="card-title">Resultado da importação</div>
        <div id="zm-metricas-import" class="metric-row" style="grid-template-columns:repeat(3,minmax(0,1fr));margin-bottom:12px"></div>
        <div id="zm-log-import" class="log-box"></div>
      </div>

      <div class="card">
        <div class="card-title">Banco de dados</div>
        <div id="zm-stats-db" class="metric-row" style="grid-template-columns:repeat(3,minmax(0,1fr));margin-bottom:16px">
          <div class="loading" style="grid-column:1/-1">Carregando...</div>
        </div>

        <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:8px">
          <span style="font-size:12px;font-weight:500;color:var(--text2)">Histórico de importações</span>
          <button class="btn btn-sm" id="btn-limpar-zmm172"
                  style="color:var(--red);border-color:var(--red)">
            Limpar dados ZMM172
          </button>
        </div>

        <div id="zm-confirm-limpar" style="display:none;padding:10px 14px;background:var(--bg2);
             border-radius:var(--radius);border:1px solid var(--red);margin-bottom:10px;font-size:12px">
          <p style="margin-bottom:8px;font-weight:500;color:var(--red)">
            Remover toda a base ZMM172 do banco?
          </p>
          <p style="margin-bottom:10px;color:var(--text2)">
            Esta ação é irreversível. Os dados só poderão ser recuperados via nova importação.
          </p>
          <div style="display:flex;gap:8px">
            <button class="btn btn-sm btn-danger" id="btn-zm-confirmar-limpar">Sim, remover tudo</button>
            <button class="btn btn-sm" id="btn-zm-cancelar-limpar" data-readonly-ok>Cancelar</button>
          </div>
        </div>

        <div class="table-wrap" id="zm-tabela-hist" style="margin-top:12px">
          <div class="loading">Carregando...</div>
        </div>
      </div>

      <!-- ── Contratos e pedidos ───────────────────────────────────────────── -->
      <div class="card" style="margin-top:12px">
        <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:12px">
          <div class="card-title" style="margin:0;flex-shrink:0">Contratos e pedidos</div>
          <select id="zm-fil-safra" style="height:28px;font-size:12px;width:150px">
            <option value="">Safra: Todas</option>
          </select>
          <select id="zm-fil-status" style="height:28px;font-size:12px;width:130px">
            <option value="">Status: Todos</option>
          </select>
          <select id="zm-fil-unidade" style="height:28px;font-size:12px;width:100px">
            <option value="">UM: Todas</option>
          </select>
          <input id="zm-fil-busca" type="text" placeholder="JUR, contrato, pedido, fornecedor, fazenda, material…"
            style="height:28px;font-size:12px;width:300px" />
          <button class="btn btn-primary btn-sm" id="btn-zm-buscar" data-readonly-ok>Buscar</button>
          <span id="zm-total-label" class="text-muted" style="font-size:12px;margin-left:auto"></span>
        </div>
        <div style="overflow-x:auto;overflow-y:auto;max-height:480px" id="zm-dados-wrap">
          <div class="empty-state" style="padding:24px">
            Aplique um filtro e clique em <strong>Buscar</strong> para carregar os contratos.
          </div>
        </div>
        <div id="zm-totais" style="display:none;margin-top:8px"></div>
        <div style="text-align:center;margin-top:8px;display:none" id="zm-mais-wrap">
          <button class="btn btn-sm" id="btn-zm-mais" data-readonly-ok>Carregar mais ${_LIMIT}</button>
        </div>
      </div>

      <!-- ── Pedidos sem cadastro ──────────────────────────────────────────── -->
      <div class="card" style="margin-top:12px">
        <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:6px">
          <div class="card-title" style="margin:0;flex-shrink:0">Pedidos e contratos sem cadastro</div>
          <label style="display:flex;align-items:center;gap:5px;font-size:12px;color:var(--text2);cursor:pointer">
            <input type="checkbox" id="zm-pend-historico" data-readonly-ok>
            Incluir encerrados e cancelados (histórico)
          </label>
          <span id="zm-pend-label" class="text-muted" style="font-size:12px"></span>
          <div style="margin-left:auto;display:flex;gap:6px">
            <button class="btn btn-sm" id="btn-zm-vincular"
              title="Vincula a ordem de todo pedido cadastrado que ainda não tem, pelos lançamentos da KOB1 do pedido na filial dele (o mesmo que roda sozinho a cada importação da KOB1)">
              Vincular ordens pela KOB1</button>
            <button class="btn btn-primary btn-sm" id="btn-zm-cadastrar">Cadastrar selecionados</button>
          </div>
        </div>
        <p style="font-size:12px;color:var(--text2);margin:0 0 10px;line-height:1.5">
          Cria o que faltar — fornecedor (pelo BP), contrato e pedido — com os dados básicos da ZMM172,
          vincula a ordem se a KOB1 já a mostrar e põe o pedido na grade de projeção.
          <strong>Bônus, frete, colheita, estradas e alíquotas ficam de fora</strong>: complete no cadastro
          do contrato. A <strong>filial</strong> vem do histórico do pedido na ZCP015 (ou da KOB1) e a
          <strong>modalidade</strong> é a do contrato — no contrato novo, sugerida pelos romaneios da ZCP015.
          Sem histórico, escolha.
        </p>
        <div style="overflow-x:auto;overflow-y:auto;max-height:420px" id="zm-pend-wrap">
          <div class="loading">Carregando...</div>
        </div>
        <div id="zm-pend-resultado" class="log-box" style="display:none;margin-top:8px"></div>
      </div>

      <!-- ── Divergências com o cadastro ───────────────────────────────────── -->
      <div class="card" style="margin-top:12px">
        <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:6px">
          <div class="card-title" style="margin:0;flex-shrink:0">Divergências com o cadastro</div>
          <select id="zm-div-campo" style="height:28px;font-size:12px;width:150px" data-readonly-ok>
            <option value="">Campo: Todos</option>
          </select>
          <span id="zm-div-label" class="text-muted" style="font-size:12px"></span>
          <button class="btn btn-primary btn-sm" id="btn-zm-aplicar" style="margin-left:auto">
            Trazer valor da ZMM172 nos selecionados</button>
        </div>
        <p style="font-size:12px;color:var(--text2);margin:0 0 10px;line-height:1.5">
          Contratos já cadastrados cujos dados básicos diferem da ZMM172. Marque o que deve seguir o SAP;
          o resto do cadastro (bônus e custos) não é tocado.
        </p>
        <div style="overflow-x:auto;overflow-y:auto;max-height:420px" id="zm-div-wrap">
          <div class="loading">Carregando...</div>
        </div>
      </div>

    </div>`;

  // ── Upload ────────────────────────────────────────────────────────────────
  document.getElementById('btn-sel-zmm172').onclick = () =>
    document.getElementById('file-zmm172').click();
  document.getElementById('file-zmm172').onchange = (e) =>
    e.target.files[0] && selecionarArquivo(e.target.files[0]);

  const drop = document.getElementById('drop-zmm172');
  drop.ondragover  = (e) => { e.preventDefault(); drop.classList.add('over'); };
  drop.ondragleave = ()  => drop.classList.remove('over');
  drop.ondrop      = (e) => {
    e.preventDefault(); drop.classList.remove('over');
    const f = e.dataTransfer.files[0];
    if (f) selecionarArquivo(f);
  };

  await carregarHistorico();

  // ── Limpar tudo ──────────────────────────────────────────────────────────
  const confirmLimpar = document.getElementById('zm-confirm-limpar');
  document.getElementById('btn-limpar-zmm172').onclick      = () => { confirmLimpar.style.display = ''; };
  document.getElementById('btn-zm-cancelar-limpar').onclick = () => { confirmLimpar.style.display = 'none'; };
  document.getElementById('btn-zm-confirmar-limpar').onclick = async () => {
    try {
      const r = await api.zmm172.limpar();
      confirmLimpar.style.display = 'none';
      toast(`${fmtNum(r.removidos)} registro(s) removido(s).`);
      await carregarHistorico();
      _resetarTabela();
      await Promise.all([_carregarPendentes(), _carregarDivergencias()]);
    } catch (e) { toast(e.message, 'error'); }
  };

  // ── Contratos ────────────────────────────────────────────────────────────
  document.getElementById('btn-zm-buscar').onclick = () => _buscar(true);
  document.getElementById('btn-zm-mais').onclick   = () => _buscar(false);
  document.getElementById('zm-fil-busca').onkeydown = (e) => {
    if (e.key === 'Enter') _buscar(true);
  };

  // ── Cadastro a partir da ZMM172 ──────────────────────────────────────────
  document.getElementById('zm-pend-historico').onchange = () => _carregarPendentes();
  document.getElementById('btn-zm-cadastrar').onclick = (e) => _cadastrar(e.currentTarget);
  document.getElementById('btn-zm-vincular').onclick  = (e) => _vincularOrdens(e.currentTarget);
  document.getElementById('btn-zm-aplicar').onclick   = (e) => _aplicarDivergencias(e.currentTarget);
  document.getElementById('zm-div-campo').onchange    = () => _desenharDivergencias();
  try { _filiais = await api.filiais.listar(); } catch { _filiais = []; }
  await Promise.all([_carregarPendentes(), _carregarDivergencias()]);
}

// ── Importação ───────────────────────────────────────────────────────────────

let _arquivoSelecionado = null;

function selecionarArquivo(arquivo) {
  if (!arquivo.name.endsWith('.xlsx')) {
    toast('O arquivo deve estar no formato .xlsx', 'error');
    return;
  }
  _arquivoSelecionado = arquivo;
  document.getElementById('zm-file-name').textContent = arquivo.name;
  document.getElementById('zm-file-size').textContent = formatarTamanho(arquivo.size);
  document.getElementById('zm-file-info').style.display = '';
  document.getElementById('zm-card-resultado').style.display = 'none';
  document.getElementById('btn-zm-importar').onclick = () => executarImport();
}

async function executarImport() {
  if (!_arquivoSelecionado) return;

  const cardProg  = document.getElementById('zm-card-progresso');
  const barra     = document.getElementById('zm-barra-prog');
  const statusMsg = document.getElementById('zm-status-msg');
  const btnImp    = document.getElementById('btn-zm-importar');

  btnImp.disabled    = true;
  btnImp.textContent = 'Importando...';
  cardProg.style.display = '';
  barra.style.background = 'var(--blue)';

  const etapas = [
    { pct: 20, msg: 'Lendo arquivo Excel...' },
    { pct: 45, msg: 'Normalizando contratos, pedidos e quantidades...' },
    { pct: 70, msg: 'Substituindo a base no banco...' },
    { pct: 90, msg: 'Salvando log de importação...' },
  ];
  let i = 0;
  const intervalo = setInterval(() => {
    if (i < etapas.length) {
      barra.style.width     = etapas[i].pct + '%';
      statusMsg.textContent = etapas[i].msg;
      i++;
    }
  }, 500);

  try {
    const r = await api.zmm172.importar(_arquivoSelecionado);
    clearInterval(intervalo);
    barra.style.width = '100%';
    statusMsg.textContent = 'Concluído!';
    setTimeout(() => { cardProg.style.display = 'none'; }, 800);

    exibirResultado(r, _arquivoSelecionado.name);
    await carregarHistorico();
    _resetarTabela();
    await Promise.all([_carregarPendentes(), _carregarDivergencias()]);
    toast(`Importação concluída: ${fmtNum(r.inseridas)} linha(s) de contratos e pedidos.`);
  } catch (e) {
    clearInterval(intervalo);
    barra.style.width = '100%';
    barra.style.background = 'var(--red)';
    statusMsg.textContent = `Erro: ${e.message}`;
    toast(e.message, 'error');
  } finally {
    btnImp.disabled    = false;
    btnImp.textContent = 'Importar';
  }
}

function exibirResultado(r, nomeArq) {
  document.getElementById('zm-card-resultado').style.display = '';
  document.getElementById('zm-metricas-import').innerHTML = `
    <div class="metric">
      <div class="metric-label">Total lidas</div>
      <div class="metric-value">${fmtNum(r.total_lidas)}</div>
      <div class="metric-sub">${esc(nomeArq)}</div>
    </div>
    <div class="metric">
      <div class="metric-label">Importadas</div>
      <div class="metric-value" style="color:var(--green)">${fmtNum(r.inseridas)}</div>
      <div class="metric-sub">base substituída</div>
    </div>
    <div class="metric">
      <div class="metric-label">Ignoradas</div>
      <div class="metric-value" style="color:${r.ignoradas ? 'var(--amber)' : 'var(--text2)'}">${fmtNum(r.ignoradas)}</div>
      <div class="metric-sub">${r.duracao_segundos}s</div>
    </div>`;

  // Linha ignorada some sem rastro — o motivo aparece aqui, não só o número
  // (mesma decisão do import do KOB1 e da FBL1N).
  const avisos = r.avisos || [];
  document.getElementById('zm-log-import').innerHTML = avisos.length
    ? avisos.map(a => `<div style="color:var(--amber)">⚠ ${esc(a)}</div>`).join('')
    : '<div class="text-muted">Nenhuma linha descartada.</div>';
}

// Opções de um select a partir de uma lista, mantendo o valor escolhido.
function _opcoes(id, rotuloTodos, valores) {
  const sel = document.getElementById(id);
  if (!sel) return;
  const atual = sel.value;
  sel.innerHTML = `<option value="">${rotuloTodos}</option>`
    + valores.map(v => `<option value="${esc(v)}">${esc(v)}</option>`).join('');
  sel.value = atual;
}

async function carregarHistorico() {
  try {
    const d = await api.zmm172.historico();

    document.getElementById('zm-stats-db').innerHTML = `
      <div class="metric">
        <div class="metric-label">Linhas no banco</div>
        <div class="metric-value">${fmtNum(d.total_registros)}</div>
        <div class="metric-sub">contrato/item × pedido/item</div>
      </div>
      <div class="metric">
        <div class="metric-label">Contratos</div>
        <div class="metric-value">${fmtNum(d.contratos)}</div>
        <div class="metric-sub">${esc((d.safras || []).join(', ')) || '—'}</div>
      </div>
      <div class="metric">
        <div class="metric-label">Contratos ativos</div>
        <div class="metric-value" style="color:var(--green)">${fmtNum(d.contratos_ativos)}</div>
        <div class="metric-sub">status "Ativo" no SAP</div>
      </div>`;

    _opcoes('zm-fil-safra',   'Safra: Todas',  d.safras || []);
    _opcoes('zm-fil-status',  'Status: Todos', d.status || []);
    _opcoes('zm-fil-unidade', 'UM: Todas',     d.unidades || []);

    const logs = d.ultimas_importacoes || [];
    document.getElementById('zm-tabela-hist').innerHTML = logs.length ? `
      <table>
        <thead><tr>
          <th>Arquivo</th><th style="text-align:right">Lidas</th>
          <th style="text-align:right">Importadas</th>
          <th style="text-align:right">Duração</th><th>Quando</th>
        </tr></thead>
        <tbody>
          ${logs.map(l => `
            <tr>
              <td>${esc(l.nome_arquivo || '—')}</td>
              <td style="text-align:right">${fmtNum(l.total_lidas)}</td>
              <td style="text-align:right">${fmtNum(l.inseridas)}</td>
              <td style="text-align:right">${l.duracao_segundos ?? '—'}s</td>
              <td>${fmtDataHora(l.importado_em)}</td>
            </tr>`).join('')}
        </tbody>
      </table>`
      : '<div class="empty-state">Nenhuma importação registrada.</div>';
  } catch (e) {
    document.getElementById('zm-stats-db').innerHTML =
      `<div class="empty-state" style="grid-column:1/-1">Erro: ${esc(e.message)}</div>`;
  }
}

// ── Contratos e pedidos ──────────────────────────────────────────────────────

const _LIMIT = 500;
let _offset = 0;
let _total  = 0;
let _linhas = [];

const _COLS = [
  { k: 'safra',                r: 'Safra' },
  { k: 'numero_jur',           r: 'Nº JUR' },
  { k: 'numero_contrato',      r: 'Contrato' },
  { k: 'item',                 r: 'Item' },
  { k: 'numero_pedido',        r: 'Pedido' },
  { k: 'item_pedido',          r: 'Item ped.' },
  { k: 'fornecedor',           r: 'BP' },
  { k: 'nome_fornecedor',      r: 'Fornecedor' },
  { k: 'fazenda_origem',       r: 'Fazenda/Origem' },
  { k: 'municipio',            r: 'Município' },
  { k: 'inicio_validade',      r: 'Início', f: fmtData },
  { k: 'fim_validade',         r: 'Fim', f: fmtData },
  { k: 'material_codigo',      r: 'Material' },
  { k: 'material_descricao',   r: 'Descrição' },
  { k: 'unidade',              r: 'UM' },
  { k: 'modalidade_pagamento', r: 'Modalidade' },
  { k: 'preco_bruto',          r: 'Preço bruto', num: true, f: fmtValor },
  { k: 'valor_pedido_bruto',   r: 'Valor bruto (contrato)', num: true, f: fmtValor },
  { k: 'qtd_contrato',         r: 'Qtd. contrato', num: true, f: n => fmtNum(n, 2) },
  { k: 'qtd_pedido',           r: 'Qtd. pedido',   num: true, f: n => fmtNum(n, 2) },
  { k: 'qtd_entregue',         r: 'Entregue',      num: true, f: n => fmtNum(n, 2) },
  { k: 'saldo_pedido',         r: 'Saldo pedido',  num: true, f: n => fmtNum(n, 2) },
  { k: 'saldo_contrato',       r: 'Saldo contrato', num: true, f: n => fmtNum(n, 2) },
  // Layout de 18/11/2026 (vazias em importação do layout antigo).
  { k: 'qtd_faturada',         r: 'Faturado',       num: true, f: n => fmtNum(n, 2) },
  { k: 'cadencia_mensal',      r: 'Cadência mensal', num: true, f: v => v == null ? '—' : fmtNum(v, 2) },
  { k: 'incoterms',            r: 'Incoterms' },
  { k: 'centro',               r: 'Centro' },
  { k: 'ordem',                r: 'Ordem' },
  { k: 'colheita_propria',     r: 'Colheita própria' },
  { k: 'custo_estrada',        r: 'Custo estrada' },
  { k: 'regiao',               r: 'Região' },
];

const _STATUS_BADGE = { Ativo: 'badge-green', Encerrado: '', Cancelado: 'badge-red', Processo: 'badge-amber' };

const _TH = 'padding:5px 8px;font-size:11px;font-weight:500;text-align:left;color:var(--text2);white-space:nowrap;border-bottom:2px solid var(--border);border-right:1px solid var(--border);position:sticky;top:0;background:var(--bg)';
const _TD = 'padding:3px 8px;border-bottom:1px solid var(--border);border-right:1px solid var(--border);white-space:nowrap';

function _resetarTabela() {
  _offset = 0; _total = 0; _linhas = [];
  document.getElementById('zm-dados-wrap').innerHTML =
    '<div class="empty-state" style="padding:24px">Aplique um filtro e clique em <strong>Buscar</strong>.</div>';
  document.getElementById('zm-totais').style.display   = 'none';
  document.getElementById('zm-mais-wrap').style.display = 'none';
  document.getElementById('zm-total-label').textContent = '';
}

function _params() {
  const p = { limit: _LIMIT, offset: _offset };
  const sf = document.getElementById('zm-fil-safra')?.value;
  const st = document.getElementById('zm-fil-status')?.value;
  const um = document.getElementById('zm-fil-unidade')?.value;
  const bu = document.getElementById('zm-fil-busca')?.value.trim();
  if (sf) p.safra   = sf;
  if (st) p.status  = st;
  if (um) p.unidade = um;
  if (bu) p.busca   = bu;
  return p;
}

async function _buscar(reset) {
  const wrap = document.getElementById('zm-dados-wrap');
  if (reset) { _offset = 0; _linhas = []; wrap.innerHTML = '<div class="loading">Carregando...</div>'; }

  try {
    const d = await api.zmm172.dados(_params());
    _total  = d.total;
    _linhas = reset ? d.linhas : _linhas.concat(d.linhas);
    _offset = _linhas.length;

    wrap.innerHTML = _tabela();
    document.getElementById('zm-total-label').textContent =
      `${fmtNum(_linhas.length)} de ${fmtNum(_total)} linha(s)`;

    const totais = document.getElementById('zm-totais');
    totais.style.display = '';
    totais.innerHTML = _tabelaTotais(d.totais_por_unidade || []);

    document.getElementById('zm-mais-wrap').style.display =
      _linhas.length < _total ? '' : 'none';
  } catch (e) {
    wrap.innerHTML = `<div class="empty-state">Erro: ${esc(e.message)}</div>`;
  }
}

function _tabela() {
  if (!_linhas.length) {
    return '<div class="empty-state" style="padding:24px">Nenhum contrato encontrado com esse filtro.</div>';
  }
  return `
    <table style="border-collapse:separate;border-spacing:0;font-size:11px;width:auto">
      <thead><tr>
        <th style="${_TH}">Status</th>
        ${_COLS.map(c => `<th style="${_TH}${c.num ? ';text-align:right' : ''}">${c.r}</th>`).join('')}
      </tr></thead>
      <tbody>
        ${_linhas.map(l => `
          <tr>
            <td style="${_TD}"><span class="badge ${_STATUS_BADGE[l.status_contrato] ?? ''}">${esc(l.status_contrato || '—')}</span></td>
            ${_COLS.map(c => {
              const v = l[c.k];
              const txt = v == null || v === '' ? '—' : (c.f ? c.f(v) : esc(String(v)));
              const cor = c.num && Number(v) < 0 ? ';color:var(--red)' : '';
              return `<td style="${_TD}${c.num ? ';text-align:right' : ''}${cor}">${txt}</td>`;
            }).join('')}
          </tr>`).join('')}
      </tbody>
    </table>`;
}

// Totais do filtro POR UNIDADE: o relatório mistura M3, KG e TO, e uma soma
// única juntaria tonelada com metro cúbico.
function _tabelaTotais(totais) {
  if (!totais.length) return '';
  const th = 'padding:4px 8px;font-size:11px;font-weight:500;color:var(--text2);text-align:right;border-bottom:1px solid var(--border)';
  const td = 'padding:4px 8px;font-size:12px;text-align:right';
  return `
    <div style="font-size:12px;font-weight:500;color:var(--text2);margin:6px 0 4px">Totais do filtro, por unidade</div>
    <table style="border-collapse:collapse;width:auto">
      <thead><tr>
        <th style="${th};text-align:left">UM</th><th style="${th}">Linhas</th>
        <th style="${th}">Qtd. contrato</th><th style="${th}">Qtd. pedido</th>
        <th style="${th}">Entregue</th><th style="${th}">Saldo pedido</th>
        <th style="${th}">Saldo contrato</th><th style="${th}">Valor bruto (R$)</th>
      </tr></thead>
      <tbody>
        ${totais.map(t => `
          <tr>
            <td style="${td};text-align:left;font-weight:600">${esc(t.unidade || '—')}</td>
            <td style="${td}">${fmtNum(t.linhas)}</td>
            <td style="${td}">${fmtNum(t.qtd_contrato, 2)}</td>
            <td style="${td}">${fmtNum(t.qtd_pedido, 2)}</td>
            <td style="${td};color:var(--green)">${fmtNum(t.qtd_entregue, 2)}</td>
            <td style="${td}">${fmtNum(t.saldo_pedido, 2)}</td>
            <td style="${td};color:var(--amber)">${fmtNum(t.saldo_contrato, 2)}</td>
            <td style="${td}">${fmtValor(t.valor_pedido_bruto)}</td>
          </tr>`).join('')}
      </tbody>
    </table>`;
}

// ── Pedidos sem cadastro ─────────────────────────────────────────────────────

let _filiais    = [];
let _pendentes  = [];
// Contratos da ZMM172 sem cadastro que a lista de pedidos não mostra: sem
// pedido no SAP, ou com o pedido já cadastrado em outro contrato.
let _ctrPendentes = [];

const _TH2 = _TH + ';z-index:1';

async function _carregarPendentes() {
  const wrap = document.getElementById('zm-pend-wrap');
  const historico = document.getElementById('zm-pend-historico')?.checked;
  wrap.innerHTML = '<div class="loading">Carregando...</div>';
  try {
    const r = await api.zmm172.pendentes(historico);
    _pendentes = r.pedidos || [];
    _ctrPendentes = r.contratos || [];
    _desenharPendentes();
  } catch (e) {
    wrap.innerHTML = `<div class="empty-state">Erro: ${esc(e.message)}</div>`;
  }
}

function _desenharPendentes() {
  const wrap = document.getElementById('zm-pend-wrap');
  const historico = document.getElementById('zm-pend-historico')?.checked;
  document.getElementById('zm-pend-label').textContent =
    `${fmtNum(_pendentes.length)} pedido(s) e ${fmtNum(_ctrPendentes.length)} contrato(s) sem pedido`
    + `${historico ? '' : ' em andamento'}`;
  if (!_pendentes.length && !_ctrPendentes.length) {
    wrap.innerHTML = `<div class="empty-state" style="padding:18px">${historico
      ? 'Todo pedido e todo contrato da ZMM172 já têm cadastro.'
      : 'Nenhum pedido ou contrato ativo ou em processo sem cadastro. Marque "Incluir encerrados e cancelados" para ver o histórico.'}</div>`;
    return;
  }
  const optFiliais = (sel) => '<option value="">Filial…</option>' + _filiais.map(f =>
    `<option value="${esc(f.codigo)}" ${f.codigo === sel ? 'selected' : ''}>${esc(f.codigo)} – ${esc(f.nome)}</option>`).join('');
  const htmlPedidos = !_pendentes.length ? '' : `
    <table style="border-collapse:separate;border-spacing:0;font-size:11px;width:auto">
      <thead><tr>
        <th style="${_TH2}"><input type="checkbox" id="zm-pend-todos" data-readonly-ok title="Marcar todos"></th>
        <th style="${_TH2}">Status</th><th style="${_TH2}">Safra</th><th style="${_TH2}">Nº JUR</th>
        <th style="${_TH2}">Contrato</th><th style="${_TH2}">Pedido</th><th style="${_TH2}">Fornecedor</th>
        <th style="${_TH2}">Material</th><th style="${_TH2}">UM</th>
        <th style="${_TH2};text-align:right">Preço bruto</th>
        <th style="${_TH2};text-align:right">Qtd. contrato</th>
        <th style="${_TH2};text-align:right">Qtd. pedido</th>
        <th style="${_TH2};text-align:right">Entregue</th>
        <th style="${_TH2}">Validade</th>
        <th style="${_TH2}">Filial</th><th style="${_TH2}">Modalidade</th><th style="${_TH2}">Ordem</th>
      </tr></thead>
      <tbody>
        ${_pendentes.map((p, i) => `
          <tr>
            <td style="${_TD}"><input type="checkbox" class="zm-pend-sel" data-i="${i}" data-readonly-ok></td>
            <td style="${_TD}"><span class="badge ${_STATUS_BADGE[p.status_sap] ?? ''}">${esc(p.status_sap || '—')}</span></td>
            <td style="${_TD}">${esc(p.safra || '—')}</td>
            <td style="${_TD}">${esc(p.numero_jur || '—')}</td>
            <td style="${_TD}">${esc(p.numero_contrato)}
              ${p.contrato_id ? '' : '<span class="badge badge-blue" title="Contrato será criado">novo</span>'}</td>
            <td style="${_TD};font-weight:600">${esc(p.numero_pedido)}</td>
            <td style="${_TD}">${esc(p.fornecedor_nome || '—')} <span class="text-muted">(${esc(p.fornecedor_bp || '—')})</span>
              ${p.fornecedor_cadastrado ? '' : '<span class="badge badge-blue" title="Fornecedor será criado pelo BP">novo</span>'}</td>
            <td style="${_TD}">${esc(p.material_codigo)} – ${esc(p.material_descricao || '')}</td>
            <td style="${_TD}">${esc(p.unidade || '—')}</td>
            <td style="${_TD};text-align:right">${fmtValor(p.preco_bruto)}</td>
            <td style="${_TD};text-align:right">${fmtNum(p.qtd_contrato, 2)}</td>
            <td style="${_TD};text-align:right">${fmtNum(p.qtd_pedido, 2)}</td>
            <td style="${_TD};text-align:right">${fmtNum(p.qtd_entregue, 2)}</td>
            <td style="${_TD}">${fmtData(p.inicio_validade)} a ${fmtData(p.fim_validade)}</td>
            <td style="${_TD}">
              <select class="zm-pend-filial" data-i="${i}" style="height:24px;font-size:11px;width:150px" data-readonly-ok
                title="${p.origem_filial === 'ZMM172' ? 'Centro do pedido na própria ZMM172'
                       : p.origem_filial === 'ZCP015' ? 'Filial dos romaneios do pedido na ZCP015'
                       : p.origem_filial === 'KOB1' ? 'Divisão dos lançamentos do pedido na KOB1 (sem romaneio na ZCP015)'
                       : 'Pedido sem movimento ainda — escolha a filial'}">
                ${optFiliais(p.filial_sugerida)}</select>
              ${p.origem_filial ? `<span class="badge badge-gray" style="font-size:9px">${esc(p.origem_filial)}</span>` : ''}
            </td>
            <td style="${_TD}">${p.contrato_id
              ? `<span title="Modalidade definida no contrato já cadastrado">${esc(p.modalidade_transporte || '—')}
                   <span class="text-muted">(do contrato)</span></span>`
              : `<select class="zm-pend-modal" data-i="${i}" style="height:24px;font-size:11px;width:80px" data-readonly-ok
                   title="${p.origem_modalidade === 'ZMM172' ? 'Incoterms do pedido na própria ZMM172'
                          : p.origem_modalidade ? 'Incoterms dos romaneios do pedido na ZCP015' : 'Contrato novo sem Incoterms — escolha a modalidade'}">
                   <option value="">—</option>
                   ${['CIF', 'FOB'].map(m => `<option value="${m}" ${m === p.modalidade_sugerida ? 'selected' : ''}>${m}</option>`).join('')}
                 </select>
                 ${p.origem_modalidade ? `<span class="badge badge-gray" style="font-size:9px">${esc(p.origem_modalidade)}</span>` : ''}`}</td>
            <td style="${_TD}">${p.ordens_vistas.length ? esc(p.ordens_vistas.join(', '))
              : '<span class="text-muted" title="A ordem é vinculada sozinha na primeira KOB1 do pedido">na 1ª KOB1</span>'}</td>
          </tr>`).join('')}
      </tbody>
    </table>`;
  wrap.innerHTML = htmlPedidos + _htmlContratosPendentes();
  const todos = document.getElementById('zm-pend-todos');
  if (todos) todos.onchange = (e) =>
    document.querySelectorAll('.zm-pend-sel').forEach(c => { c.checked = e.target.checked; });
  const todosCtr = document.getElementById('zm-ctr-todos');
  if (todosCtr) todosCtr.onchange = (e) =>
    document.querySelectorAll('.zm-ctr-sel').forEach(c => { c.checked = e.target.checked; });
}

function _htmlContratosPendentes() {
  if (!_ctrPendentes.length) return '';
  const situacao = (c) => c.motivo === 'sem_pedido'
    ? '<span class="text-muted">sem pedido no SAP</span>'
    : `<span style="color:var(--amber)" title="O pedido está ligado a outro nº de contrato no cadastro — confira se é renovação ou cadastro errado">`
      + c.pedidos_em_outro.map(x => `pedido ${esc(x.numero_pedido)} está no contrato ${esc(x.numero_contrato)}`).join('; ')
      + '</span>';
  return `
    <div style="font-size:12px;font-weight:600;margin:${_pendentes.length ? '16px' : '0'} 0 4px">
      Contratos sem cadastro e sem pedido a cadastrar</div>
    <p style="font-size:11px;color:var(--text2);margin:0 0 6px;line-height:1.5">
      Não aparecem na lista de pedidos: o SAP ainda não tem pedido para eles, ou o pedido já está
      cadastrado em outro contrato. Cadastrar aqui cria só o contrato (e o fornecedor); o pedido aparece
      acima quando entrar na ZMM172.</p>
    <table style="border-collapse:separate;border-spacing:0;font-size:11px;width:auto">
      <thead><tr>
        <th style="${_TH2}"><input type="checkbox" id="zm-ctr-todos" data-readonly-ok title="Marcar todos"></th>
        <th style="${_TH2}">Status</th><th style="${_TH2}">Safra</th><th style="${_TH2}">Nº JUR</th>
        <th style="${_TH2}">Contrato</th><th style="${_TH2}">Situação</th><th style="${_TH2}">Fornecedor</th>
        <th style="${_TH2}">Material</th><th style="${_TH2}">UM</th>
        <th style="${_TH2};text-align:right">Preço bruto</th>
        <th style="${_TH2};text-align:right">Qtd. contrato</th>
        <th style="${_TH2}">Validade</th><th style="${_TH2}">Modalidade</th>
      </tr></thead>
      <tbody>
        ${_ctrPendentes.map((c, i) => `
          <tr>
            <td style="${_TD}"><input type="checkbox" class="zm-ctr-sel" data-i="${i}" data-readonly-ok></td>
            <td style="${_TD}"><span class="badge ${_STATUS_BADGE[c.status_sap] ?? ''}">${esc(c.status_sap || '—')}</span></td>
            <td style="${_TD}">${esc(c.safra || '—')}</td>
            <td style="${_TD}">${esc(c.numero_jur || '—')}</td>
            <td style="${_TD};font-weight:600">${esc(c.numero_contrato)}
              <span class="badge badge-blue" title="Contrato será criado">novo</span></td>
            <td style="${_TD}">${situacao(c)}</td>
            <td style="${_TD}">${esc(c.fornecedor_nome || '—')} <span class="text-muted">(${esc(c.fornecedor_bp || '—')})</span>
              ${c.fornecedor_cadastrado ? '' : '<span class="badge badge-blue" title="Fornecedor será criado pelo BP">novo</span>'}</td>
            <td style="${_TD}">${esc(c.material_codigo || '')} – ${esc(c.material_descricao || '')}</td>
            <td style="${_TD}">${esc(c.unidade || '—')}</td>
            <td style="${_TD};text-align:right">${fmtValor(c.preco_bruto)}</td>
            <td style="${_TD};text-align:right">${fmtNum(c.qtd_contrato, 2)}</td>
            <td style="${_TD}">${fmtData(c.inicio_validade)} a ${fmtData(c.fim_validade)}</td>
            <td style="${_TD}">
              <select class="zm-ctr-modal" data-i="${i}" style="height:24px;font-size:11px;width:80px" data-readonly-ok
                title="${c.origem_modalidade ? 'Incoterms do contrato na própria ZMM172' : 'Sem Incoterms na ZMM172 — escolha a modalidade'}">
                <option value="">—</option>
                ${['CIF', 'FOB'].map(m => `<option value="${m}" ${m === c.modalidade_sugerida ? 'selected' : ''}>${m}</option>`).join('')}
              </select>
              ${c.origem_modalidade ? `<span class="badge badge-gray" style="font-size:9px">${esc(c.origem_modalidade)}</span>` : ''}</td>
          </tr>`).join('')}
      </tbody>
    </table>`;
}

async function _cadastrar(btn) {
  const marcados = [...document.querySelectorAll('.zm-pend-sel:checked')].map(c => Number(c.dataset.i));
  const marcadosCtr = [...document.querySelectorAll('.zm-ctr-sel:checked')].map(c => Number(c.dataset.i));
  if (!marcados.length && !marcadosCtr.length) return toast('Marque ao menos um pedido ou contrato.', 'error');
  const itens = [];
  for (const i of marcados) {
    const p = _pendentes[i];
    const filial = document.querySelector(`.zm-pend-filial[data-i="${i}"]`)?.value || '';
    const modal  = document.querySelector(`.zm-pend-modal[data-i="${i}"]`)?.value || '';
    if (!filial) return toast(`Escolha a filial do pedido ${p.numero_pedido}.`, 'error');
    if (!p.contrato_id && !modal)
      return toast(`Escolha a modalidade (CIF/FOB) do contrato novo ${p.numero_contrato}.`, 'error');
    itens.push({ numero_pedido: p.numero_pedido, filial, modalidade_transporte: modal });
  }
  for (const i of marcadosCtr) {
    const c = _ctrPendentes[i];
    const modal = document.querySelector(`.zm-ctr-modal[data-i="${i}"]`)?.value || '';
    if (!modal) return toast(`Escolha a modalidade (CIF/FOB) do contrato ${c.numero_contrato}.`, 'error');
    itens.push({ numero_contrato: c.numero_contrato, modalidade_transporte: modal });
  }
  const rotulo = btn.textContent;
  btn.disabled = true; btn.textContent = 'Cadastrando...';
  try {
    const r = await api.zmm172.cadastrar(itens);
    const vinc = r.ordens?.vinculadas || [];
    const linhas = [
      `<div style="color:var(--green)">✔ ${fmtNum(r.criados.length)} pedido(s) cadastrado(s) e incluído(s) na grade`
        + `${r.contratos_criados.length ? ` · ${r.contratos_criados.length} contrato(s) novo(s): ${esc(r.contratos_criados.join(', '))}` : ''}`
        + `${r.contratos_sem_pedido?.length ? ` (${r.contratos_sem_pedido.length} ainda sem pedido)` : ''}`
        + `${r.fornecedores_criados.length ? ` · ${r.fornecedores_criados.length} fornecedor(es) novo(s) (BP ${esc(r.fornecedores_criados.join(', '))})` : ''}</div>`,
      ...vinc.map(o => `<div>• Ordem ${esc(o.ordem)} vinculada ao pedido ${esc(o.numero_pedido)} (KOB1)</div>`),
      ...(r.ordens?.ambiguas || []).map(o => `<div style="color:var(--amber)">⚠ Pedido ${esc(o.numero_pedido)}: mais de uma ordem na KOB1 (${esc(o.ordens.join(', '))}) — vincule no cadastro do pedido</div>`),
      ...(r.ordens?.outra_filial || []).map(o => `<div style="color:var(--amber)">⚠ Pedido ${esc(o.numero_pedido)}: a KOB1 mostra a divisão ${esc(o.divisoes_kob1.join(', '))}, não a filial ${esc(o.filial)} escolhida — confira a filial</div>`),
      ...r.ignorados.map(g => `<div style="color:var(--red)">✖ ${esc(g.numero_pedido || `contrato ${g.numero_contrato}`)}: ${esc(g.motivo)}</div>`),
    ];
    if (r.contratos_criados.length)
      linhas.push('<div class="text-muted">Complete bônus, frete, colheita, estradas e alíquotas dos contratos novos em Cadastros → Contratos.</div>');
    const box = document.getElementById('zm-pend-resultado');
    box.style.display = '';
    box.innerHTML = linhas.join('');
    const nSemPed = r.contratos_sem_pedido?.length || 0;
    toast(`${fmtNum(r.criados.length)} pedido(s)${nSemPed ? ` e ${fmtNum(nSemPed)} contrato(s) sem pedido` : ''} cadastrado(s).`,
      r.ignorados.length ? 'error' : undefined);
    await Promise.all([_carregarPendentes(), _carregarDivergencias()]);
  } catch (e) {
    toast(e.message, 'error');
  } finally {
    btn.disabled = false; btn.textContent = rotulo;
  }
}

async function _vincularOrdens(btn) {
  const rotulo = btn.textContent;
  btn.disabled = true; btn.textContent = 'Vinculando...';
  try {
    const r = await api.zmm172.vincularOrdens();
    const box = document.getElementById('zm-pend-resultado');
    box.style.display = '';
    box.innerHTML = [
      `<div style="color:var(--green)">✔ ${fmtNum(r.vinculadas.length)} ordem(ns) vinculada(s) (ZMM172 ou KOB1)</div>`,
      ...r.vinculadas.map(o => `<div>• Pedido ${esc(o.numero_pedido)} (filial ${esc(o.filial)}) → ordem ${esc(o.ordem)} <span class="text-muted">(${esc(o.origem || 'KOB1')})</span></div>`),
      ...r.ambiguas.map(o => `<div style="color:var(--amber)">⚠ Pedido ${esc(o.numero_pedido)}: mais de uma ordem (${esc(o.ordens.join(', '))}) — vincule no cadastro do pedido</div>`),
      ...r.outra_filial.map(o => `<div style="color:var(--amber)">⚠ Pedido ${esc(o.numero_pedido)} (filial ${esc(o.filial)}): a KOB1 só mostra a divisão ${esc(o.divisoes_kob1.join(', '))}</div>`),
    ].join('');
    toast(`${fmtNum(r.vinculadas.length)} ordem(ns) vinculada(s).`);
  } catch (e) {
    toast(e.message, 'error');
  } finally {
    btn.disabled = false; btn.textContent = rotulo;
  }
}

// ── Divergências com o cadastro ──────────────────────────────────────────────

let _divergencias = [];

async function _carregarDivergencias() {
  const wrap = document.getElementById('zm-div-wrap');
  wrap.innerHTML = '<div class="loading">Carregando...</div>';
  try {
    _divergencias = (await api.zmm172.divergencias()).divergencias || [];
    const campos = [...new Map(_divergencias.map(d => [d.campo, d.rotulo])).entries()];
    const sel = document.getElementById('zm-div-campo');
    const atual = sel.value;
    sel.innerHTML = '<option value="">Campo: Todos</option>'
      + campos.map(([k, r]) => `<option value="${esc(k)}">${esc(r)} (${_divergencias.filter(d => d.campo === k).length})</option>`).join('');
    sel.value = campos.some(([k]) => k === atual) ? atual : '';
    _desenharDivergencias();
  } catch (e) {
    wrap.innerHTML = `<div class="empty-state">Erro: ${esc(e.message)}</div>`;
  }
}

function _valorDiv(campo, v) {
  if (v == null || v === '') return '<span class="text-muted">vazio</span>';
  if (campo.startsWith('data_')) return fmtData(v);
  if (campo === 'preco_material') return fmtValor(v);
  if (campo === 'quantidade_contrato' || campo === 'cadencia_mensal_m3') return fmtNum(v, 2);
  if (typeof v === 'boolean') return v ? 'Sim' : 'Não';
  return esc(String(v));
}

function _desenharDivergencias() {
  const wrap = document.getElementById('zm-div-wrap');
  const campo = document.getElementById('zm-div-campo').value;
  const lista = _divergencias.map((d, i) => ({ ...d, i })).filter(d => !campo || d.campo === campo);
  document.getElementById('zm-div-label').textContent =
    `${fmtNum(lista.length)} divergência(s) em ${fmtNum(new Set(lista.map(d => d.contrato_id)).size)} contrato(s)`;
  if (!lista.length) {
    wrap.innerHTML = '<div class="empty-state" style="padding:18px">Nenhuma divergência — o cadastro bate com a ZMM172.</div>';
    return;
  }
  wrap.innerHTML = `
    <table style="border-collapse:separate;border-spacing:0;font-size:11px;width:auto">
      <thead><tr>
        <th style="${_TH2}"><input type="checkbox" id="zm-div-todos" data-readonly-ok title="Marcar todos os listados"></th>
        <th style="${_TH2}">Contrato</th><th style="${_TH2}">Nº JUR</th><th style="${_TH2}">Fornecedor</th>
        <th style="${_TH2}">Status SAP</th><th style="${_TH2}">Campo</th>
        <th style="${_TH2}">No cadastro</th><th style="${_TH2}">Na ZMM172</th>
      </tr></thead>
      <tbody>
        ${lista.map(d => `
          <tr>
            <td style="${_TD}"><input type="checkbox" class="zm-div-sel" data-i="${d.i}" data-readonly-ok></td>
            <td style="${_TD};font-weight:600">${esc(d.numero_contrato)}</td>
            <td style="${_TD}">${esc(d.numero_jur || '—')}</td>
            <td style="${_TD}">${esc(d.fornecedor)}</td>
            <td style="${_TD}"><span class="badge ${_STATUS_BADGE[d.status_sap] ?? ''}">${esc(d.status_sap || '—')}</span></td>
            <td style="${_TD}">${esc(d.rotulo)}</td>
            <td style="${_TD};color:var(--text2)">${_valorDiv(d.campo, d.valor_sistema)}</td>
            <td style="${_TD};font-weight:600">${_valorDiv(d.campo, d.valor_sap)}</td>
          </tr>`).join('')}
      </tbody>
    </table>`;
  document.getElementById('zm-div-todos').onchange = (e) =>
    document.querySelectorAll('.zm-div-sel').forEach(c => { c.checked = e.target.checked; });
}

async function _aplicarDivergencias(btn) {
  const itens = [...document.querySelectorAll('.zm-div-sel:checked')].map(c => {
    const d = _divergencias[Number(c.dataset.i)];
    return { contrato_id: d.contrato_id, campo: d.campo };
  });
  if (!itens.length) return toast('Marque ao menos uma divergência.', 'error');
  const rotulo = btn.textContent;
  btn.disabled = true; btn.textContent = 'Aplicando...';
  try {
    const r = await api.zmm172.aplicarDivergencias(itens);
    toast(`${fmtNum(r.aplicadas)} campo(s) atualizado(s) com o valor da ZMM172`
      + (r.ignoradas.length ? ` · ${r.ignoradas.length} ignorado(s) (valor vazio no SAP)` : '') + '.');
    await _carregarDivergencias();
  } catch (e) {
    toast(e.message, 'error');
  } finally {
    btn.disabled = false; btn.textContent = rotulo;
  }
}

// ── Formatação ───────────────────────────────────────────────────────────────

function formatarTamanho(bytes) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}
