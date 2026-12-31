import { api } from '../api.js';
import { toast } from '../app.js';
import { esc, fmtNum, fmtValor, fmtData, fmtDataHora } from '../lib/formatar.js';

export async function renderFbl1n() {
  const root = document.getElementById('screen-root');
  root.innerHTML = `
    <div class="topbar">
      <h2>Importar FBL1N</h2>
    </div>
    <div class="content">

      <div class="card" style="margin-bottom:12px">
        <div class="card-title">Importar arquivo</div>
        <p style="font-size:13px;color:var(--text2);margin-bottom:14px;line-height:1.6">
          Exporte o relatório <strong>FBL1N</strong> (partidas de fornecedor) do SAP em
          <strong>.xlsx</strong> e importe abaixo. O exercício e o período saem da
          <strong>Data de lançamento</strong>, e a partida é considerada
          <strong>em aberto</strong> quando não tem Data de compensação.
          Ao reimportar, todos os períodos presentes no arquivo são
          <strong>substituídos por inteiro</strong> — é assim que uma partida que
          foi compensada depois do primeiro export aparece atualizada.
        </p>

        <div class="drop-zone" id="drop-fbl1n">
          <svg width="40" height="40" viewBox="0 0 40 40" fill="none" style="margin:0 auto 12px;display:block">
            <rect width="40" height="40" rx="8" fill="var(--bg2)"/>
            <path d="M20 8v16M13 17l7-7 7 7M10 28h20" stroke="var(--text2)" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>
          </svg>
          <p style="font-weight:500;margin-bottom:4px">Arraste o arquivo FBL1N.xlsx aqui</p>
          <p class="text-muted" style="font-size:12px;margin-bottom:12px">ou clique para selecionar</p>
          <button class="btn" id="btn-sel-fbl1n" data-readonly-ok>Selecionar arquivo</button>
          <input type="file" id="file-fbl1n" accept=".xlsx" style="display:none" />
        </div>

        <div id="fb-file-info" style="display:none;margin-top:12px;padding:10px 14px;background:var(--bg2);border-radius:var(--radius);font-size:12px">
          <div style="display:flex;align-items:center;gap:10px">
            <div style="flex:1">
              <span id="fb-file-name" style="font-weight:500"></span>
              <span id="fb-file-size" class="text-muted" style="margin-left:8px"></span>
            </div>
            <button class="btn btn-primary btn-sm" id="btn-fb-importar" style="flex-shrink:0">Importar</button>
          </div>
        </div>
      </div>

      <div class="card" id="fb-card-progresso" style="display:none;margin-bottom:12px">
        <div class="card-title">Processando...</div>
        <div style="height:4px;background:var(--bg2);border-radius:2px;overflow:hidden;margin-bottom:12px">
          <div id="fb-barra-prog" style="height:100%;width:0%;background:var(--blue);border-radius:2px;transition:width .4s"></div>
        </div>
        <div id="fb-status-msg" class="text-muted" style="font-size:12px">Lendo arquivo...</div>
      </div>

      <div class="card" id="fb-card-resultado" style="display:none;margin-bottom:12px">
        <div class="card-title">Resultado da importação</div>
        <div id="fb-metricas-import" class="metric-row" style="grid-template-columns:repeat(3,minmax(0,1fr));margin-bottom:12px"></div>
        <div id="fb-log-import" class="log-box"></div>
      </div>

      <div class="card">
        <div class="card-title">Banco de dados</div>
        <div id="fb-stats-db" class="metric-row" style="grid-template-columns:repeat(3,minmax(0,1fr));margin-bottom:16px">
          <div class="loading" style="grid-column:1/-1">Carregando...</div>
        </div>

        <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:8px">
          <span style="font-size:12px;font-weight:500;color:var(--text2)">Histórico de importações</span>
          <button class="btn btn-sm" id="btn-limpar-fbl1n"
                  style="color:var(--red);border-color:var(--red)">
            Limpar dados FBL1N
          </button>
        </div>

        <div id="fb-confirm-limpar" style="display:none;padding:10px 14px;background:var(--bg2);
             border-radius:var(--radius);border:1px solid var(--red);margin-bottom:10px;font-size:12px">
          <p style="margin-bottom:8px;font-weight:500;color:var(--red)">
            Remover todos os lançamentos FBL1N do banco?
          </p>
          <p style="margin-bottom:10px;color:var(--text2)">
            Esta ação é irreversível. Os dados só poderão ser recuperados via nova importação.
          </p>
          <div style="display:flex;gap:8px">
            <button class="btn btn-sm btn-danger" id="btn-fb-confirmar-limpar">Sim, remover tudo</button>
            <button class="btn btn-sm" id="btn-fb-cancelar-limpar" data-readonly-ok>Cancelar</button>
          </div>
        </div>

        <div style="margin-top:14px;padding-top:12px;border-top:1px solid var(--border)">
          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:6px">
            <span style="font-size:12px;font-weight:500;color:var(--text2)">Remover por mês específico:</span>
            <select id="fb-rm-exercicio" style="height:28px;font-size:12px;width:90px">
              <option value="">Exercício</option>
            </select>
            <select id="fb-rm-periodo" style="height:28px;font-size:12px;width:90px">
              <option value="">Período</option>
              ${_meses()}
            </select>
            <button class="btn btn-sm" id="btn-fb-remover-mes" data-readonly-ok
              style="color:var(--red);border-color:var(--red)">
              Remover
            </button>
          </div>

          <div id="fb-confirm-mes" style="display:none;padding:10px 14px;background:var(--bg2);
               border-radius:var(--radius);border:1px solid var(--red);font-size:12px">
            <p id="fb-rm-mes-msg" style="margin-bottom:6px;font-weight:500;color:var(--red)"></p>
            <p style="margin-bottom:10px;color:var(--text2)">
              Esta ação é irreversível. Os dados só poderão ser recuperados via nova importação.
            </p>
            <div style="display:flex;gap:8px">
              <button class="btn btn-sm btn-danger" id="btn-fb-confirmar-mes">Sim, remover</button>
              <button class="btn btn-sm" id="btn-fb-cancelar-mes" data-readonly-ok>Cancelar</button>
            </div>
          </div>
        </div>

        <div class="table-wrap" id="fb-tabela-hist" style="margin-top:12px">
          <div class="loading">Carregando...</div>
        </div>
      </div>

      <!-- ── Partidas ──────────────────────────────────────────────────────── -->
      <div class="card" style="margin-top:12px">
        <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:12px">
          <div class="card-title" style="margin:0;flex-shrink:0">Partidas</div>
          <select id="fb-fil-exercicio" style="height:28px;font-size:12px;width:90px">
            <option value="">Exercício</option>
          </select>
          <select id="fb-fil-periodo" style="height:28px;font-size:12px;width:90px">
            <option value="">Período</option>
            ${_meses()}
          </select>
          <select id="fb-fil-situacao" style="height:28px;font-size:12px;width:140px">
            <option value="">Situação: Todas</option>
            <option value="ABERTO">Em aberto</option>
            <option value="COMPENSADO">Compensadas</option>
          </select>
          <select id="fb-fil-divisao" style="height:28px;font-size:12px;width:110px">
            <option value="">Divisão</option>
          </select>
          <input id="fb-fil-busca" type="text" placeholder="Fornecedor, documento, texto…"
            style="height:28px;font-size:12px;width:230px" />
          <button class="btn btn-primary btn-sm" id="btn-fb-buscar" data-readonly-ok>Buscar</button>
          <span id="fb-total-label" class="text-muted" style="font-size:12px;margin-left:auto"></span>
        </div>
        <div style="overflow-x:auto;overflow-y:auto;max-height:480px" id="fb-dados-wrap">
          <div class="empty-state" style="padding:24px">
            Aplique um filtro e clique em <strong>Buscar</strong> para carregar as partidas.
          </div>
        </div>
        <div id="fb-totais-row" style="display:none;padding:10px 0 0;border-top:2px solid var(--border);
             gap:16px;flex-wrap:wrap;margin-top:8px"></div>
        <div style="text-align:center;margin-top:8px;display:none" id="fb-mais-wrap">
          <button class="btn btn-sm" id="btn-fb-mais" data-readonly-ok>Carregar mais ${_LIMIT}</button>
        </div>
      </div>

    </div>`;

  // ── Upload ────────────────────────────────────────────────────────────────
  document.getElementById('btn-sel-fbl1n').onclick = () =>
    document.getElementById('file-fbl1n').click();

  document.getElementById('file-fbl1n').onchange = (e) =>
    e.target.files[0] && selecionarArquivo(e.target.files[0]);

  const drop = document.getElementById('drop-fbl1n');
  drop.ondragover  = (e) => { e.preventDefault(); drop.classList.add('over'); };
  drop.ondragleave = ()  => drop.classList.remove('over');
  drop.ondrop      = (e) => {
    e.preventDefault(); drop.classList.remove('over');
    const f = e.dataTransfer.files[0];
    if (f) selecionarArquivo(f);
  };

  await carregarHistorico();

  // ── Limpar tudo ──────────────────────────────────────────────────────────
  const confirmLimpar = document.getElementById('fb-confirm-limpar');
  document.getElementById('btn-limpar-fbl1n').onclick   = () => { confirmLimpar.style.display = ''; };
  document.getElementById('btn-fb-cancelar-limpar').onclick = () => { confirmLimpar.style.display = 'none'; };
  document.getElementById('btn-fb-confirmar-limpar').onclick = async () => {
    try {
      const r = await api.fbl1n.limpar();
      confirmLimpar.style.display = 'none';
      toast(`${fmtNum(r.removidos)} registro(s) removido(s).`);
      await carregarHistorico();
      _resetarTabela();
    } catch (e) { toast(e.message, 'error'); }
  };

  // ── Remover por mês ──────────────────────────────────────────────────────
  const confirmMes = document.getElementById('fb-confirm-mes');
  document.getElementById('btn-fb-remover-mes').onclick = () => {
    const ex = document.getElementById('fb-rm-exercicio').value;
    const pe = document.getElementById('fb-rm-periodo').value;
    if (!ex && !pe) return toast('Escolha ao menos exercício ou período.', 'error');
    document.getElementById('fb-rm-mes-msg').textContent =
      `Remover os lançamentos de ${ex || 'todos os exercícios'} / ${pe ? String(pe).padStart(2, '0') : 'todos os períodos'}?`;
    confirmMes.style.display = '';
  };
  document.getElementById('btn-fb-cancelar-mes').onclick = () => { confirmMes.style.display = 'none'; };
  document.getElementById('btn-fb-confirmar-mes').onclick = async () => {
    const params = {};
    const ex = document.getElementById('fb-rm-exercicio').value;
    const pe = document.getElementById('fb-rm-periodo').value;
    if (ex) params.exercicio = ex;
    if (pe) params.periodo   = pe;
    try {
      const r = await api.fbl1n.limpar(params);
      confirmMes.style.display = 'none';
      toast(`${fmtNum(r.removidos)} registro(s) removido(s).`);
      await carregarHistorico();
      _resetarTabela();
    } catch (e) { toast(e.message, 'error'); }
  };

  // ── Partidas ─────────────────────────────────────────────────────────────
  document.getElementById('btn-fb-buscar').onclick = () => _buscar(true);
  document.getElementById('btn-fb-mais').onclick   = () => _buscar(false);
  document.getElementById('fb-fil-busca').onkeydown = (e) => {
    if (e.key === 'Enter') _buscar(true);
  };
}

function _meses() {
  return Array.from({ length: 12 }, (_, i) =>
    `<option value="${i + 1}">${String(i + 1).padStart(2, '0')}</option>`).join('');
}

// ── Importação ───────────────────────────────────────────────────────────────

let _arquivoSelecionado = null;

function selecionarArquivo(arquivo) {
  if (!arquivo.name.endsWith('.xlsx')) {
    toast('O arquivo deve estar no formato .xlsx', 'error');
    return;
  }
  _arquivoSelecionado = arquivo;
  document.getElementById('fb-file-name').textContent = arquivo.name;
  document.getElementById('fb-file-size').textContent = formatarTamanho(arquivo.size);
  document.getElementById('fb-file-info').style.display = '';
  document.getElementById('fb-card-resultado').style.display = 'none';
  document.getElementById('btn-fb-importar').onclick = () => executarImport();
}

async function executarImport() {
  if (!_arquivoSelecionado) return;

  const cardProg  = document.getElementById('fb-card-progresso');
  const barra     = document.getElementById('fb-barra-prog');
  const statusMsg = document.getElementById('fb-status-msg');
  const btnImp    = document.getElementById('btn-fb-importar');

  btnImp.disabled    = true;
  btnImp.textContent = 'Importando...';
  cardProg.style.display = '';
  barra.style.background = 'var(--blue)';

  const etapas = [
    { pct: 20, msg: 'Lendo arquivo Excel...' },
    { pct: 45, msg: 'Normalizando datas, documentos e valores...' },
    { pct: 70, msg: 'Substituindo os períodos do arquivo no banco...' },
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
    const r = await api.fbl1n.importar(_arquivoSelecionado);
    clearInterval(intervalo);
    barra.style.width = '100%';
    statusMsg.textContent = 'Concluído!';
    setTimeout(() => { cardProg.style.display = 'none'; }, 800);

    exibirResultado(r, _arquivoSelecionado.name);
    await carregarHistorico();
    toast(`Importação concluída: ${fmtNum(r.inseridas)} partidas` + (r.novas != null ? ` (${fmtNum(r.novas)} nova(s), ${fmtNum(r.removidas)} removida(s), ${fmtNum(r.iguais)} igual(is) — só a diferença foi gravada)` : '') + `, períodos ${r.periodos.join(', ')}.`);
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
  document.getElementById('fb-card-resultado').style.display = '';
  document.getElementById('fb-metricas-import').innerHTML = `
    <div class="metric">
      <div class="metric-label">Total lidas</div>
      <div class="metric-value">${fmtNum(r.total_lidas)}</div>
      <div class="metric-sub">${esc(nomeArq)}</div>
    </div>
    <div class="metric">
      <div class="metric-label">Importadas</div>
      <div class="metric-value" style="color:var(--green)">${fmtNum(r.inseridas)}</div>
      <div class="metric-sub">${esc((r.periodos || []).join(', '))}</div>
    </div>
    <div class="metric">
      <div class="metric-label">Ignoradas</div>
      <div class="metric-value" style="color:${r.ignoradas ? 'var(--amber)' : 'var(--text2)'}">${fmtNum(r.ignoradas)}</div>
      <div class="metric-sub">${r.duracao_segundos}s</div>
    </div>`;

  // Linha ignorada é custo que some sem rastro — o motivo aparece aqui, não só
  // o número (mesma decisão do import do KOB1).
  const avisos = r.avisos || [];
  document.getElementById('fb-log-import').innerHTML = avisos.length
    ? avisos.map(a => `<div style="color:var(--amber)">⚠ ${esc(a)}</div>`).join('')
    : '<div class="text-muted">Nenhuma linha descartada.</div>';
}

async function carregarHistorico() {
  try {
    const d = await api.fbl1n.historico();

    document.getElementById('fb-stats-db').innerHTML = `
      <div class="metric">
        <div class="metric-label">Partidas no banco</div>
        <div class="metric-value">${fmtNum(d.total_registros)}</div>
        <div class="metric-sub">${esc((d.periodos_cadastrados || []).join(', ')) || '—'}</div>
      </div>
      <div class="metric">
        <div class="metric-label">Em aberto</div>
        <div class="metric-value" style="color:var(--amber)">${fmtNum(d.partidas_em_aberto)}</div>
        <div class="metric-sub">sem data de compensação</div>
      </div>
      <div class="metric">
        <div class="metric-label">Valor em aberto</div>
        <div class="metric-value">${fmtValor(d.valor_em_aberto)}</div>
        <div class="metric-sub">moeda interna</div>
      </div>`;

    // Exercícios dos dois selects saem dos períodos JÁ IMPORTADOS: oferecer ano
    // que não existe no banco só gera filtro que não acha nada.
    const anos = [...new Set((d.periodos_cadastrados || []).map(p => p.split('/')[0]))].sort();
    for (const id of ['fb-rm-exercicio', 'fb-fil-exercicio']) {
      const sel = document.getElementById(id);
      if (!sel) continue;
      const atual = sel.value;
      sel.innerHTML = '<option value="">Exercício</option>'
        + anos.map(a => `<option value="${a}">${a}</option>`).join('');
      sel.value = atual;
    }

    const logs = d.ultimas_importacoes || [];
    document.getElementById('fb-tabela-hist').innerHTML = logs.length ? `
      <table>
        <thead><tr>
          <th>Arquivo</th><th style="text-align:right">Lidas</th>
          <th style="text-align:right">Importadas</th><th>Períodos</th>
          <th style="text-align:right">Duração</th><th>Quando</th>
        </tr></thead>
        <tbody>
          ${logs.map(l => `
            <tr>
              <td>${esc(l.nome_arquivo || '—')}</td>
              <td style="text-align:right">${fmtNum(l.total_lidas)}</td>
              <td style="text-align:right">${fmtNum(l.inseridas)}</td>
              <td>${esc(l.periodos || '—')}</td>
              <td style="text-align:right">${l.duracao_segundos ?? '—'}s</td>
              <td>${fmtDataHora(l.importado_em)}</td>
            </tr>`).join('')}
        </tbody>
      </table>`
      : '<div class="empty-state">Nenhuma importação registrada.</div>';
  } catch (e) {
    document.getElementById('fb-stats-db').innerHTML =
      `<div class="empty-state" style="grid-column:1/-1">Erro: ${esc(e.message)}</div>`;
  }
}

// ── Partidas ─────────────────────────────────────────────────────────────────

const _LIMIT = 500;
let _offset = 0;
let _total  = 0;
let _linhas = [];

const _COLS = [
  { k: 'data_lancamento',    r: 'Dt. lançamento', f: fmtData },
  { k: 'vencimento_liquido', r: 'Vencimento',     f: fmtData },
  { k: 'data_compensacao',   r: 'Dt. compensação', f: fmtData },
  { k: 'conta',              r: 'Conta' },
  { k: 'nome',               r: 'Fornecedor' },
  { k: 'divisao',            r: 'Divisão' },
  { k: 'numero_documento',   r: 'Nº documento' },
  { k: 'tipo_documento',     r: 'Tipo' },
  { k: 'documento_compras',  r: 'Doc. compras' },
  { k: 'ordem',              r: 'Ordem' },
  { k: 'denom_material',     r: 'Material' },
  { k: 'texto',              r: 'Texto' },
  { k: 'montante',           r: 'Montante (R$)', num: true, f: fmtValor },
  { k: 'montante_irf',       r: 'IRF (R$)',      num: true, f: fmtValor },
];

const _TH = 'padding:5px 8px;font-size:11px;font-weight:500;text-align:left;color:var(--text2);white-space:nowrap;border-bottom:2px solid var(--border);border-right:1px solid var(--border)';
const _TD = 'padding:3px 8px;border-bottom:1px solid var(--border);border-right:1px solid var(--border);white-space:nowrap';

function _resetarTabela() {
  _offset = 0; _total = 0; _linhas = [];
  document.getElementById('fb-dados-wrap').innerHTML =
    '<div class="empty-state" style="padding:24px">Aplique um filtro e clique em <strong>Buscar</strong>.</div>';
  document.getElementById('fb-totais-row').style.display = 'none';
  document.getElementById('fb-mais-wrap').style.display  = 'none';
  document.getElementById('fb-total-label').textContent  = '';
}

function _params() {
  const p = { limit: _LIMIT, offset: _offset };
  const ex  = document.getElementById('fb-fil-exercicio')?.value;
  const pe  = document.getElementById('fb-fil-periodo')?.value;
  const si  = document.getElementById('fb-fil-situacao')?.value;
  const dv  = document.getElementById('fb-fil-divisao')?.value;
  const bu  = document.getElementById('fb-fil-busca')?.value.trim();
  if (ex) p.exercicio = ex;
  if (pe) p.periodo   = pe;
  if (si) p.situacao  = si;
  if (dv) p.divisao   = dv;
  if (bu) p.busca     = bu;
  return p;
}

async function _buscar(reset) {
  const wrap = document.getElementById('fb-dados-wrap');
  if (reset) { _offset = 0; _linhas = []; wrap.innerHTML = '<div class="loading">Carregando...</div>'; }

  try {
    const d = await api.fbl1n.dados(_params());
    _total  = d.total;
    _linhas = reset ? d.lancamentos : _linhas.concat(d.lancamentos);
    _offset = _linhas.length;

    _preencherDivisoes();
    wrap.innerHTML = _tabela();

    document.getElementById('fb-total-label').textContent =
      `${fmtNum(_linhas.length)} de ${fmtNum(_total)} partida(s)`;

    const totais = document.getElementById('fb-totais-row');
    totais.style.display = 'flex';
    totais.innerHTML = `
      <div style="font-size:12px"><span class="text-muted">Montante (filtro):</span>
        <strong style="margin-left:6px">${fmtValor(d.valor_total)}</strong></div>
      <div style="font-size:12px"><span class="text-muted">Em aberto:</span>
        <strong style="margin-left:6px;color:var(--amber)">${fmtValor(d.valor_aberto)}</strong></div>
      <div style="font-size:12px"><span class="text-muted">IRF:</span>
        <strong style="margin-left:6px">${fmtValor(d.irf_total)}</strong></div>`;

    document.getElementById('fb-mais-wrap').style.display =
      _linhas.length < _total ? '' : 'none';
  } catch (e) {
    wrap.innerHTML = `<div class="empty-state">Erro: ${esc(e.message)}</div>`;
  }
}

// As divisões do select saem dos dados JÁ carregados: não há endpoint próprio
// e inventar a lista fixa das filiais daria opção que não acha nada quando o
// arquivo importado não tem aquela divisão.
function _preencherDivisoes() {
  const sel = document.getElementById('fb-fil-divisao');
  if (!sel) return;
  const atual = sel.value;
  const vistas = [...new Set(_linhas.map(l => l.divisao).filter(v => v != null))].sort();
  const faltam = vistas.filter(v => !sel.querySelector(`option[value="${v}"]`));
  if (!faltam.length) return;
  sel.innerHTML = '<option value="">Divisão</option>'
    + [...new Set([...vistas])].map(v => `<option value="${v}">${v}</option>`).join('');
  sel.value = atual;
}

function _tabela() {
  if (!_linhas.length) {
    return '<div class="empty-state" style="padding:24px">Nenhuma partida encontrada com esse filtro.</div>';
  }
  return `
    <table style="border-collapse:separate;border-spacing:0;font-size:11px">
      <thead><tr>
        <th style="${_TH}">Situação</th>
        ${_COLS.map(c => `<th style="${_TH}${c.num ? ';text-align:right' : ''}">${c.r}</th>`).join('')}
      </tr></thead>
      <tbody>
        ${_linhas.map(l => `
          <tr>
            <td style="${_TD}">${l.em_aberto
              ? '<span class="badge badge-amber">Em aberto</span>'
              : '<span class="badge">Compensada</span>'}</td>
            ${_COLS.map(c => {
              const v = l[c.k];
              const txt = v == null || v === '' ? '—' : (c.f ? c.f(v) : esc(String(v)));
              // Negativo em vermelho: no FBL1N o crédito ao fornecedor é
              // negativo, e a cor é o que distingue de relance.
              const cor = c.num && Number(v) < 0 ? ';color:var(--red)' : '';
              return `<td style="${_TD}${c.num ? ';text-align:right' : ''}${cor}">${txt}</td>`;
            }).join('')}
          </tr>`).join('')}
      </tbody>
    </table>`;
}

// ── Formatação ───────────────────────────────────────────────────────────────

function formatarTamanho(bytes) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}
