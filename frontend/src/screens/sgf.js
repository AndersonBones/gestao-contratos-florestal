import { api } from '../api.js';
import { toast } from '../app.js';
import { esc, fmtNum, fmtData, fmtDataHora } from '../lib/formatar.js';

// Romaneios de carregamento do SGF — o TALHÃO de cada carga, que o SAP não
// tem. Liga com a ZSD033N pelo nº do romaneio SAP ("Extra 01" do SGF). Ver
// core/views/sgf.py.

export async function renderSgf() {
  const root = document.getElementById('screen-root');
  root.innerHTML = `
    <div class="topbar">
      <h2>Importar SGF</h2>
    </div>
    <div class="content">

      <div class="card" style="margin-bottom:12px">
        <div class="card-title">Importar arquivo</div>
        <p style="font-size:13px;color:var(--text2);margin-bottom:14px;line-height:1.6">
          Exporte os <strong>romaneios de carregamento</strong> do <strong>SGF</strong> em
          <strong>.xlsx</strong> e importe abaixo. Cada romaneio traz o <strong>talhão</strong> e a
          quadra/pilha de onde a carga saiu. A importação <strong>acumula</strong>: romaneio que já existe
          (mesmo Id do SGF) é atualizado, e os de importações anteriores ficam. O nº do romaneio SAP
          (coluna <strong>Extra 01</strong>) liga cada carga ao contrato de venda, à nota e ao cliente da ZSD033N.
        </p>

        <div class="drop-zone" id="drop-sgf">
          <svg width="40" height="40" viewBox="0 0 40 40" fill="none" style="margin:0 auto 12px;display:block">
            <rect width="40" height="40" rx="8" fill="var(--bg2)"/>
            <path d="M20 8v16M13 17l7-7 7 7M10 28h20" stroke="var(--text2)" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>
          </svg>
          <p style="font-weight:500;margin-bottom:4px">Arraste o export do SGF (.xlsx) aqui</p>
          <p class="text-muted" style="font-size:12px;margin-bottom:12px">ou clique para selecionar</p>
          <button class="btn" id="btn-sel-sgf" data-readonly-ok>Selecionar arquivo</button>
          <input type="file" id="file-sgf" accept=".xlsx" style="display:none" />
        </div>

        <div id="sg-file-info" style="display:none;margin-top:12px;padding:10px 14px;background:var(--bg2);border-radius:var(--radius);font-size:12px">
          <div style="display:flex;align-items:center;gap:10px">
            <div style="flex:1">
              <span id="sg-file-name" style="font-weight:500"></span>
              <span id="sg-file-size" class="text-muted" style="margin-left:8px"></span>
            </div>
            <button class="btn btn-primary btn-sm" id="btn-sg-importar" style="flex-shrink:0">Importar</button>
          </div>
        </div>
      </div>

      <div class="card" id="sg-card-progresso" style="display:none;margin-bottom:12px">
        <div class="card-title">Processando...</div>
        <div style="height:4px;background:var(--bg2);border-radius:2px;overflow:hidden;margin-bottom:12px">
          <div id="sg-barra-prog" style="height:100%;width:0%;background:var(--blue);border-radius:2px;transition:width .4s"></div>
        </div>
        <div id="sg-status-msg" class="text-muted" style="font-size:12px">Lendo arquivo...</div>
      </div>

      <div class="card" id="sg-card-resultado" style="display:none;margin-bottom:12px">
        <div class="card-title">Resultado da importação</div>
        <div id="sg-metricas-import" class="metric-row" style="grid-template-columns:repeat(4,minmax(0,1fr));margin-bottom:12px"></div>
        <div id="sg-log-import" class="log-box"></div>
      </div>

      <div class="card">
        <div class="card-title">Banco de dados</div>
        <div id="sg-stats-db" class="metric-row" style="grid-template-columns:repeat(3,minmax(0,1fr));margin-bottom:16px">
          <div class="loading" style="grid-column:1/-1">Carregando...</div>
        </div>

        <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:8px">
          <span style="font-size:12px;font-weight:500;color:var(--text2)">Histórico de importações</span>
          <div style="display:flex;gap:6px">
            <button class="btn btn-sm" id="btn-sg-periodo" style="color:var(--red);border-color:var(--red)"
              title="Remove só os romaneios emitidos num período (e, se quiser, de um projeto)">
              Remover por período…
            </button>
            <button class="btn btn-sm" id="btn-limpar-sgf" style="color:var(--red);border-color:var(--red)">
              Limpar dados SGF
            </button>
          </div>
        </div>

        <div id="sg-periodo-limpar" style="display:none;padding:10px 14px;background:var(--bg2);
             border-radius:var(--radius);border:1px solid var(--red);margin-bottom:10px;font-size:12px">
          <p style="margin-bottom:8px;font-weight:500;color:var(--red)">Remover romaneios do SGF por período de emissão</p>
          <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-bottom:8px">
            <label>De <input type="date" id="sg-lp-ini" style="height:28px;font-size:12px"></label>
            <label>Até <input type="date" id="sg-lp-fim" style="height:28px;font-size:12px"></label>
            <select id="sg-lp-projeto" style="height:28px;font-size:12px;width:200px"></select>
            <button class="btn btn-sm" id="btn-sg-lp-previa">Conferir</button>
          </div>
          <p id="sg-lp-msg" style="margin-bottom:10px;color:var(--text2)">
            Escolha o período e clique em Conferir para ver quantos romaneios saem. Eles voltam numa nova
            importação do SGF.
          </p>
          <div style="display:flex;gap:8px">
            <button class="btn btn-sm btn-danger" id="btn-sg-lp-confirmar" disabled>Remover</button>
            <button class="btn btn-sm" id="btn-sg-lp-cancelar" data-readonly-ok>Cancelar</button>
          </div>
        </div>

        <div id="sg-confirm-limpar" style="display:none;padding:10px 14px;background:var(--bg2);
             border-radius:var(--radius);border:1px solid var(--red);margin-bottom:10px;font-size:12px">
          <p style="margin-bottom:8px;font-weight:500;color:var(--red)">Remover toda a base de romaneios do SGF?</p>
          <p style="margin-bottom:10px;color:var(--text2)">
            Esta ação é irreversível. Os dados só poderão ser recuperados via nova importação.
          </p>
          <div style="display:flex;gap:8px">
            <button class="btn btn-sm btn-danger" id="btn-sg-confirmar-limpar">Sim, remover tudo</button>
            <button class="btn btn-sm" id="btn-sg-cancelar-limpar" data-readonly-ok>Cancelar</button>
          </div>
        </div>

        <div class="table-wrap" id="sg-tabela-hist" style="margin-top:12px">
          <div class="loading">Carregando...</div>
        </div>
      </div>

      <!-- ── Filtros (valem para a conciliação e para os romaneios) ─────────── -->
      <div class="card" style="margin-top:12px">
        <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
          <div class="card-title" style="margin:0;flex-shrink:0">Filtros</div>
          <span style="font-size:12px;color:var(--text2)">Emissão</span>
          <input type="date" id="sg-fil-ini" style="height:28px;font-size:12px" data-readonly-ok>
          <span style="font-size:12px;color:var(--text2)">até</span>
          <input type="date" id="sg-fil-fim" style="height:28px;font-size:12px" data-readonly-ok>
          <select id="sg-fil-projeto" style="height:28px;font-size:12px;width:170px" data-readonly-ok>
            <option value="">Projeto: Todos</option>
          </select>
          <select id="sg-fil-talhao" style="height:28px;font-size:12px;width:120px" data-readonly-ok>
            <option value="">Talhão: Todos</option>
          </select>
          <select id="sg-fil-destino" style="height:28px;font-size:12px;width:200px" data-readonly-ok>
            <option value="">Destino: Todos</option>
          </select>
          <input id="sg-fil-busca" type="text" placeholder="Romaneio SAP, CEM, quadra, placa, transportadora…"
            style="height:28px;font-size:12px;width:260px" data-readonly-ok />
          <button class="btn btn-primary btn-sm" id="btn-sg-buscar" data-readonly-ok>Buscar</button>
        </div>
      </div>

      <!-- ── Conciliação com a ZSD033N ──────────────────────────────────────── -->
      <div class="card" style="margin-top:12px">
        <div class="card-title">Conciliação com a ZSD033N</div>
        <p style="font-size:12px;color:var(--text2);margin:0 0 10px;line-height:1.5">
          Cada romaneio do SGF é procurado na ZSD033N pelo nº do romaneio SAP (Extra 01). O que não foi
          achado é separado pelo motivo: <strong>não encontrado</strong> (o período já está na ZSD033N e o nº
          não aparece — verificar), <strong>sem nº SAP</strong> (corrigir no SGF) e <strong>aguardando
          ZSD033N</strong> (emitido no último dia importado da ZSD033N ou depois — importe a ZSD033N).
        </p>
        <div id="sg-conc-metricas" class="metric-row" style="grid-template-columns:repeat(6,minmax(0,1fr));margin-bottom:12px">
          <div class="loading" style="grid-column:1/-1">Carregando...</div>
        </div>
        <div style="display:flex;gap:4px;flex-wrap:wrap;margin-bottom:8px" id="sg-conc-abas"></div>
        <div style="overflow-x:auto;overflow-y:auto;max-height:420px" id="sg-conc-wrap"></div>
      </div>

      <!-- ── Romaneios ──────────────────────────────────────────────────────── -->
      <div class="card" style="margin-top:12px">
        <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:12px">
          <div class="card-title" style="margin:0;flex-shrink:0">Romaneios por talhão</div>
          <span id="sg-total-label" class="text-muted" style="font-size:12px;margin-left:auto"></span>
        </div>
        <div id="sg-por-talhao" style="margin-bottom:12px"></div>
        <div style="overflow-x:auto;overflow-y:auto;max-height:480px" id="sg-dados-wrap">
          <div class="loading">Carregando...</div>
        </div>
        <div style="text-align:center;margin-top:8px;display:none" id="sg-mais-wrap">
          <button class="btn btn-sm" id="btn-sg-mais" data-readonly-ok>Carregar mais ${_LIMIT}</button>
        </div>
      </div>

    </div>`;

  // ── Upload ────────────────────────────────────────────────────────────────
  document.getElementById('btn-sel-sgf').onclick = () => document.getElementById('file-sgf').click();
  document.getElementById('file-sgf').onchange = (e) => e.target.files[0] && _selecionarArquivo(e.target.files[0]);
  const drop = document.getElementById('drop-sgf');
  drop.ondragover  = (e) => { e.preventDefault(); drop.classList.add('over'); };
  drop.ondragleave = ()  => drop.classList.remove('over');
  drop.ondrop      = (e) => {
    e.preventDefault(); drop.classList.remove('over');
    const f = e.dataTransfer.files[0];
    if (f) _selecionarArquivo(f);
  };

  // ── Limpar ────────────────────────────────────────────────────────────────
  const confirmLimpar = document.getElementById('sg-confirm-limpar');
  document.getElementById('btn-limpar-sgf').onclick       = () => {
    document.getElementById('sg-periodo-limpar').style.display = 'none';
    confirmLimpar.style.display = '';
  };
  document.getElementById('btn-sg-cancelar-limpar').onclick = () => { confirmLimpar.style.display = 'none'; };
  document.getElementById('btn-sg-confirmar-limpar').onclick = async () => {
    try {
      const r = await api.sgf.limpar();
      confirmLimpar.style.display = 'none';
      toast(`${fmtNum(r.removidos)} romaneio(s) removido(s).`);
      await _carregarHistorico();
      await _buscar(true);
    } catch (e) { toast(e.message, 'error'); }
  };

  // ── Remover por período ───────────────────────────────────────────────────
  // Conferir mostra quantos saem; Remover só fica liberado depois de conferir
  // e volta a travar se o período ou o projeto mudar.
  const painelPeriodo = document.getElementById('sg-periodo-limpar');
  const btnRemoverPeriodo = document.getElementById('btn-sg-lp-confirmar');
  const msgPeriodo = document.getElementById('sg-lp-msg');
  const paramsPeriodo = () => {
    const p = {};
    const ini = document.getElementById('sg-lp-ini').value;
    const fim = document.getElementById('sg-lp-fim').value;
    const proj = document.getElementById('sg-lp-projeto').value;
    if (ini) p.data_inicio = ini;
    if (fim) p.data_fim = fim;
    if (proj) p.projeto = proj;
    return p;
  };
  let conferido = null;   // params conferidos (JSON) — só esses podem ser removidos
  const travar = () => {
    conferido = null;
    btnRemoverPeriodo.disabled = true;
    btnRemoverPeriodo.textContent = 'Remover';
  };
  document.getElementById('btn-sg-periodo').onclick = () => {
    confirmLimpar.style.display = 'none';
    document.getElementById('sg-lp-projeto').innerHTML = document.getElementById('sg-fil-projeto').innerHTML
      .replace('Projeto: Todos', 'Todos os projetos');
    document.getElementById('sg-lp-projeto').value = '';
    travar();
    painelPeriodo.style.display = '';
  };
  document.getElementById('btn-sg-lp-cancelar').onclick = () => { painelPeriodo.style.display = 'none'; travar(); };
  ['sg-lp-ini', 'sg-lp-fim', 'sg-lp-projeto'].forEach(id => {
    document.getElementById(id).onchange = () => {
      travar();
      msgPeriodo.textContent = 'Clique em Conferir para ver quantos romaneios saem.';
    };
  });
  document.getElementById('btn-sg-lp-previa').onclick = async () => {
    const p = paramsPeriodo();
    travar();
    if (!p.data_inicio && !p.data_fim) {
      msgPeriodo.textContent = 'Informe ao menos uma data (para remover tudo, use "Limpar dados SGF").';
      return;
    }
    try {
      const r = await api.sgf.limparPrevia(p);
      if (!r.removeriam) { msgPeriodo.textContent = 'Nenhum romaneio do SGF nesse período.'; return; }
      msgPeriodo.textContent = `${fmtNum(r.removeriam)} romaneio(s) emitido(s) de ${fmtData(r.primeira_emissao)} `
        + `a ${fmtData(r.ultima_emissao)}${p.projeto ? ` do projeto ${p.projeto}` : ''} serão removido(s). `
        + 'Eles voltam numa nova importação do SGF.';
      conferido = JSON.stringify(p);
      btnRemoverPeriodo.disabled = false;
      btnRemoverPeriodo.textContent = `Remover ${fmtNum(r.removeriam)} romaneio(s)`;
    } catch (e) { msgPeriodo.textContent = e.message; }
  };
  btnRemoverPeriodo.onclick = async () => {
    const p = paramsPeriodo();
    if (!conferido || conferido !== JSON.stringify(p)) { travar(); return; }
    btnRemoverPeriodo.disabled = true;
    try {
      const r = await api.sgf.limpar(p);
      painelPeriodo.style.display = 'none';
      travar();
      toast(`${fmtNum(r.removidos)} romaneio(s) removido(s).`);
      await _carregarHistorico();
      await _buscar(true);
    } catch (e) { toast(e.message, 'error'); btnRemoverPeriodo.disabled = false; }
  };

  // ── Romaneios ─────────────────────────────────────────────────────────────
  document.getElementById('btn-sg-buscar').onclick = () => _buscar(true);
  document.getElementById('btn-sg-mais').onclick   = () => _buscar(false);
  document.getElementById('sg-fil-busca').onkeydown = (e) => { if (e.key === 'Enter') _buscar(true); };
  ['sg-fil-projeto', 'sg-fil-talhao', 'sg-fil-destino'].forEach(id => {
    document.getElementById(id).onchange = () => _buscar(true);
  });

  await _carregarHistorico();
  await _buscar(true);
}

// ── Importação ───────────────────────────────────────────────────────────────

let _arquivoSelecionado = null;

function _selecionarArquivo(arquivo) {
  if (!arquivo.name.endsWith('.xlsx')) {
    toast('O arquivo deve estar no formato .xlsx', 'error');
    return;
  }
  _arquivoSelecionado = arquivo;
  document.getElementById('sg-file-name').textContent = arquivo.name;
  document.getElementById('sg-file-size').textContent = _tamanho(arquivo.size);
  document.getElementById('sg-file-info').style.display = '';
  document.getElementById('sg-card-resultado').style.display = 'none';
  document.getElementById('btn-sg-importar').onclick = () => _importar();
}

async function _importar() {
  if (!_arquivoSelecionado) return;
  const cardProg  = document.getElementById('sg-card-progresso');
  const barra     = document.getElementById('sg-barra-prog');
  const statusMsg = document.getElementById('sg-status-msg');
  const btnImp    = document.getElementById('btn-sg-importar');

  btnImp.disabled = true; btnImp.textContent = 'Importando...';
  cardProg.style.display = '';
  barra.style.background = 'var(--blue)';
  const etapas = [
    { pct: 25, msg: 'Lendo arquivo Excel...' },
    { pct: 55, msg: 'Normalizando romaneios, talhões e pesagens...' },
    { pct: 85, msg: 'Gravando no banco...' },
  ];
  let i = 0;
  const intervalo = setInterval(() => {
    if (i < etapas.length) { barra.style.width = etapas[i].pct + '%'; statusMsg.textContent = etapas[i].msg; i++; }
  }, 500);

  try {
    const r = await api.sgf.importar(_arquivoSelecionado);
    clearInterval(intervalo);
    barra.style.width = '100%';
    statusMsg.textContent = 'Concluído!';
    setTimeout(() => { cardProg.style.display = 'none'; }, 800);
    _exibirResultado(r, _arquivoSelecionado.name);
    await _carregarHistorico();
    await _buscar(true);
    toast(`Importação concluída: ${fmtNum(r.inseridas)} novo(s), ${fmtNum(r.atualizadas)} atualizado(s).`);
  } catch (e) {
    clearInterval(intervalo);
    barra.style.width = '100%';
    barra.style.background = 'var(--red)';
    statusMsg.textContent = `Erro: ${e.message}`;
    toast(e.message, 'error');
  } finally {
    btnImp.disabled = false; btnImp.textContent = 'Importar';
  }
}

function _exibirResultado(r, nomeArq) {
  document.getElementById('sg-card-resultado').style.display = '';
  document.getElementById('sg-metricas-import').innerHTML = `
    ${_metrica('Total lidas', fmtNum(r.total_lidas), esc(nomeArq))}
    ${_metrica('Novos', fmtNum(r.inseridas), 'romaneios que não estavam na base', 'var(--green)')}
    ${_metrica('Atualizados', fmtNum(r.atualizadas), 'mesmo Id do SGF')}
    ${_metrica('Ignorados', fmtNum(r.ignoradas), `${r.duracao_segundos}s`, r.ignoradas ? 'var(--amber)' : 'var(--text2)')}`;
  const avisos = r.avisos || [];
  document.getElementById('sg-log-import').innerHTML = avisos.length
    ? avisos.map(a => `<div style="color:var(--amber)">⚠ ${esc(a)}</div>`).join('')
    : '<div class="text-muted">Nenhuma linha descartada.</div>';
}

function _metrica(rotulo, valor, sub, cor) {
  return `<div class="metric">
    <div class="metric-label">${rotulo}</div>
    <div class="metric-value"${cor ? ` style="color:${cor}"` : ''}>${valor}</div>
    <div class="metric-sub">${sub || ''}</div>
  </div>`;
}

function _opcoes(id, rotuloTodos, itens) {
  const sel = document.getElementById(id);
  if (!sel) return;
  const atual = sel.value;
  sel.innerHTML = `<option value="">${rotuloTodos}</option>`
    + itens.map(([v, r]) => `<option value="${esc(v)}">${esc(r)}</option>`).join('');
  sel.value = atual;
}

async function _carregarHistorico() {
  try {
    const d = await api.sgf.historico();
    const pct = d.total_registros ? Math.round(100 * d.com_zsd033n / d.total_registros) : 0;
    document.getElementById('sg-stats-db').innerHTML = `
      ${_metrica('Romaneios no banco', fmtNum(d.total_registros),
                 d.primeira_emissao ? `${fmtData(d.primeira_emissao)} a ${fmtData(d.ultima_emissao)}` : '—')}
      ${_metrica('Talhões', fmtNum(d.talhoes), esc((d.projetos || []).map(p => p.projeto || p.projeto_codigo).join(', ')) || '—')}
      ${_metrica('Ligados à ZSD033N', fmtNum(d.com_zsd033n), `${pct}% — pelo nº do romaneio SAP`, 'var(--green)')}`;

    _opcoes('sg-fil-projeto', 'Projeto: Todos',
            (d.projetos || []).map(p => [p.projeto_codigo, `${p.projeto_codigo} – ${p.projeto || ''}`]));
    _opcoes('sg-fil-talhao',  'Talhão: Todos',  (d.lista_talhoes || []).map(t => [t, t]));
    _opcoes('sg-fil-destino', 'Destino: Todos', (d.locais_destino || []).map(t => [t, t]));

    const logs = d.ultimas_importacoes || [];
    document.getElementById('sg-tabela-hist').innerHTML = logs.length ? `
      <table>
        <thead><tr>
          <th>Arquivo</th><th style="text-align:right">Lidas</th><th style="text-align:right">Novos</th>
          <th style="text-align:right">Atualizados</th><th style="text-align:right">Ignorados</th>
          <th style="text-align:right">Duração</th><th>Quando</th>
        </tr></thead>
        <tbody>
          ${logs.map(l => `
            <tr>
              <td>${esc(l.nome_arquivo || '—')}</td>
              <td style="text-align:right">${fmtNum(l.total_lidas)}</td>
              <td style="text-align:right">${fmtNum(l.inseridas)}</td>
              <td style="text-align:right">${fmtNum(l.atualizadas)}</td>
              <td style="text-align:right">${fmtNum(l.ignoradas)}</td>
              <td style="text-align:right">${l.duracao_segundos ?? '—'}s</td>
              <td>${fmtDataHora(l.importado_em)}</td>
            </tr>`).join('')}
        </tbody>
      </table>`
      : '<div class="empty-state">Nenhuma importação registrada.</div>';
  } catch (e) {
    document.getElementById('sg-stats-db').innerHTML =
      `<div class="empty-state" style="grid-column:1/-1">Erro: ${esc(e.message)}</div>`;
  }
}

// ── Romaneios ────────────────────────────────────────────────────────────────

const _LIMIT = 500;
let _offset = 0;
let _total  = 0;
let _linhas = [];

const _TH = 'padding:5px 8px;font-size:11px;font-weight:500;text-align:left;color:var(--text2);white-space:nowrap;border-bottom:2px solid var(--border);border-right:1px solid var(--border);position:sticky;top:0;background:var(--bg)';
const _TD = 'padding:3px 8px;border-bottom:1px solid var(--border);border-right:1px solid var(--border);white-space:nowrap';

const _COLS = [
  { k: 'data_emissao',     r: 'Emissão', f: fmtDataHora },
  { k: 'num_cem',          r: 'CEM' },
  { k: 'romaneio_sap',     r: 'Romaneio SAP' },
  { k: 'projeto',          r: 'Projeto' },
  { k: 'talhao',           r: 'Talhão', forte: true },
  { k: 'quadra_pilha',     r: 'Quadra/Pilha' },
  { k: 'transportadora',   r: 'Transportadora' },
  { k: 'cavalo_mecanico',  r: 'Cavalo' },
  { k: 'tipo_conjunto',    r: 'Conjunto' },
  { k: 'local_destino',    r: 'Destino' },
  { k: 'peso_liquido',     r: 'Peso líq. (kg)', num: true, f: n => fmtNum(n, 2) },
  { k: 'volume',           r: 'Volume (m³)',    num: true, f: n => fmtNum(n, 2) },
  { k: 'contrato_venda',   r: 'Contrato venda (ZSD033N)' },
  { k: 'nota_fiscal_sap',  r: 'NF (ZSD033N)' },
  { k: 'cliente_sap',      r: 'Cliente (ZSD033N)' },
  { k: 'volume_sap',       r: 'Volume ZSD033N', num: true, f: n => fmtNum(n, 2) },
];

function _params() {
  const p = { limit: _LIMIT, offset: _offset };
  const v = (id) => document.getElementById(id)?.value.trim();
  if (v('sg-fil-ini'))     p.data_inicio   = v('sg-fil-ini');
  if (v('sg-fil-fim'))     p.data_fim      = v('sg-fil-fim');
  if (v('sg-fil-projeto')) p.projeto       = v('sg-fil-projeto');
  if (v('sg-fil-talhao'))  p.talhao        = v('sg-fil-talhao');
  if (v('sg-fil-destino')) p.local_destino = v('sg-fil-destino');
  if (v('sg-fil-busca'))   p.busca         = v('sg-fil-busca');
  return p;
}

async function _buscar(reset) {
  const wrap = document.getElementById('sg-dados-wrap');
  if (!wrap) return;
  if (reset) {
    _offset = 0; _linhas = []; wrap.innerHTML = '<div class="loading">Carregando...</div>';
    _carregarAnalise();  // mesmos filtros; em paralelo com a lista
  }
  try {
    const d = await api.sgf.dados(_params());
    _total  = d.total;
    _linhas = reset ? d.linhas : _linhas.concat(d.linhas);
    _offset = _linhas.length;
    if (reset) document.getElementById('sg-por-talhao').innerHTML = _tabelaTalhoes(d.por_talhao || []);
    wrap.innerHTML = _tabela();
    document.getElementById('sg-total-label').textContent = `${fmtNum(_linhas.length)} de ${fmtNum(_total)} romaneio(s)`;
    document.getElementById('sg-mais-wrap').style.display = _linhas.length < _total ? '' : 'none';
  } catch (e) {
    wrap.innerHTML = `<div class="empty-state">Erro: ${esc(e.message)}</div>`;
  }
}

// ── Conciliação com a ZSD033N (core/views/sgf.py::analise) ─────────────────

let _conc = null;
let _concAba = 'sem_zsd';
let _concMotivo = '';

const _MOTIVOS = {
  nao_encontrado: { r: 'Não encontrado', cor: 'var(--badge-red-text)',
                    t: 'O período já está na ZSD033N e o nº SAP não aparece — verificar o romaneio' },
  sem_numero:     { r: 'Sem nº SAP',     cor: 'var(--amber)',
                    t: 'O SGF não tem o nº do romaneio SAP (Extra 01) — corrigir no SGF' },
  aguardando:     { r: 'Aguardando ZSD033N', cor: 'var(--text3)',
                    t: 'Emitido no último dia importado da ZSD033N ou depois — importe a ZSD033N' },
};

async function _carregarAnalise() {
  const wrap = document.getElementById('sg-conc-wrap');
  if (!wrap) return;
  wrap.innerHTML = '<div class="loading">Carregando...</div>';
  try {
    const p = _params();
    delete p.limit; delete p.offset;
    _conc = await api.sgf.analise(p);
    _desenharAnalise();
  } catch (e) {
    wrap.innerHTML = `<div class="empty-state">Erro: ${esc(e.message)}</div>`;
  }
}

function _desenharAnalise() {
  const r = _conc.resumo;
  const pct = r.total ? Math.round(100 * r.ligados / r.total) : 0;
  const ult = _conc.ultima_data_zsd033n;
  document.getElementById('sg-conc-metricas').innerHTML = `
    ${_metrica('Ligados à ZSD033N', fmtNum(r.ligados), `${pct}% de ${fmtNum(r.total)}`, 'var(--green)')}
    ${_metrica('Não encontrados', fmtNum(r.nao_encontrado), 'período já na ZSD033N — verificar',
               r.nao_encontrado ? 'var(--badge-red-text)' : 'var(--text2)')}
    ${_metrica('Sem nº SAP', fmtNum(r.sem_numero), 'Extra 01 vazio no SGF', r.sem_numero ? 'var(--amber)' : 'var(--text2)')}
    ${_metrica('Aguardando ZSD033N', fmtNum(r.aguardando), ult ? `ZSD033N importada até ${fmtData(ult)}` : 'ZSD033N vazia')}
    ${_metrica('Nº SAP repetido', fmtNum(r.sap_repetido), 'mesmo nº em 2+ romaneios do SGF',
               r.sap_repetido ? 'var(--amber)' : 'var(--text2)')}
    ${_metrica('Faturado sem SGF', fmtNum(r.zsd_sem_sgf), `${fmtNum(r.zsd_sem_sgf_volume, 2)} m³ · mesmos contratos`,
               r.zsd_sem_sgf ? 'var(--amber)' : 'var(--text2)')}`;

  const abas = [
    ['sem_zsd', `Sem registro na ZSD033N (${fmtNum(r.sem_zsd)})`],
    ['sap_repetido', `Nº SAP repetido (${fmtNum(r.sap_repetido)})`],
    ['volume_divergente', `Volume divergente (${fmtNum(r.volume_divergente)})`],
    ['zsd_sem_sgf', `Na ZSD033N sem SGF (${fmtNum(r.zsd_sem_sgf)})`],
  ];
  const abasEl = document.getElementById('sg-conc-abas');
  abasEl.innerHTML = abas.map(([k, rot]) =>
    `<button class="btn btn-sm ${k === _concAba ? 'btn-primary' : ''}" data-aba="${k}" data-readonly-ok>${rot}</button>`).join('')
    + (_concAba === 'sem_zsd'
      ? `<select id="sg-conc-motivo" data-readonly-ok style="height:28px;font-size:12px;margin-left:8px">
           <option value="">Motivo: Todos</option>
           ${Object.entries(_MOTIVOS).map(([k, m]) =>
             `<option value="${k}" ${k === _concMotivo ? 'selected' : ''}>${m.r} (${fmtNum(r[k])})</option>`).join('')}
         </select>` : '');
  abasEl.querySelectorAll('[data-aba]').forEach(b => { b.onclick = () => { _concAba = b.dataset.aba; _desenharAnalise(); }; });
  const selMotivo = document.getElementById('sg-conc-motivo');
  if (selMotivo) selMotivo.onchange = () => { _concMotivo = selMotivo.value; _desenharAnalise(); };

  document.getElementById('sg-conc-wrap').innerHTML = {
    sem_zsd:           _tabSemZsd,
    sap_repetido:      _tabRepetidos,
    volume_divergente: _tabDivergentes,
    zsd_sem_sgf:       _tabZsdSemSgf,
  }[_concAba]();
}

function _tabelaSimples(cabecalho, linhas, vazio) {
  if (!linhas.length) return `<div class="empty-state" style="padding:18px">${vazio}</div>`;
  return `
    <table style="border-collapse:separate;border-spacing:0;font-size:11px;width:auto">
      <thead><tr>${cabecalho.map(([r, num]) => `<th style="${_TH}${num ? ';text-align:right' : ''}">${r}</th>`).join('')}</tr></thead>
      <tbody>${linhas.join('')}</tbody>
    </table>`;
}

function _td(v, opts = {}) {
  return `<td style="${_TD}${opts.num ? ';text-align:right' : ''}${opts.forte ? ';font-weight:600' : ''}${opts.cor ? ';color:' + opts.cor : ''}"${opts.title ? ` title="${esc(opts.title)}"` : ''}>${v}</td>`;
}

function _tabSemZsd() {
  const lista = _conc.sem_zsd.filter(l => !_concMotivo || l.motivo === _concMotivo);
  return _tabelaSimples(
    [['Motivo'], ['Emissão'], ['CEM'], ['Romaneio SAP'], ['Projeto'], ['Talhão'], ['Quadra/Pilha'],
     ['Transportadora'], ['Cavalo'], ['Destino'], ['Volume (m³)', true]],
    lista.map(l => {
      const m = _MOTIVOS[l.motivo];
      return `<tr>
        ${_td(esc(m.r), { cor: m.cor, forte: l.motivo === 'nao_encontrado', title: m.t })}
        ${_td(fmtDataHora(l.data_emissao))}${_td(esc(l.num_cem ?? '—'))}
        ${_td(esc(l.romaneio_sap || '—'))}${_td(esc(l.projeto || '—'))}
        ${_td(esc(l.talhao || '—'), { forte: true })}${_td(esc(l.quadra_pilha || '—'))}
        ${_td(esc(l.transportadora || '—'))}${_td(esc(l.cavalo_mecanico || '—'))}
        ${_td(esc(l.local_destino || '—'))}${_td(fmtNum(l.volume, 2), { num: true })}
      </tr>`;
    }),
    _concMotivo ? 'Nenhum romaneio com esse motivo.' : 'Todo romaneio do filtro está na ZSD033N.');
}

function _tabRepetidos() {
  const linhas = [];
  _conc.sap_repetido.forEach(g => g.romaneios.forEach((l, i) => linhas.push(`<tr>
    ${_td(i === 0 ? esc(g.romaneio_sap) : '', { forte: true })}
    ${_td(fmtDataHora(l.data_emissao))}${_td(esc(l.num_cem ?? '—'))}
    ${_td(esc(l.talhao || '—'), { forte: true })}${_td(esc(l.quadra_pilha || '—'))}
    ${_td(esc(l.transportadora || '—'))}${_td(esc(l.cavalo_mecanico || '—'))}
    ${_td(fmtNum(l.volume, 2), { num: true })}
  </tr>`)));
  return _tabelaSimples(
    [['Romaneio SAP'], ['Emissão'], ['CEM'], ['Talhão'], ['Quadra/Pilha'], ['Transportadora'], ['Cavalo'], ['Volume (m³)', true]],
    linhas, 'Nenhum nº SAP usado em mais de um romaneio do SGF.');
}

function _tabDivergentes() {
  return _tabelaSimples(
    [['Romaneio SAP'], ['Emissão'], ['Talhão'], ['Contrato venda'], ['NF'], ['Volume SGF', true],
     ['Volume ZSD033N', true], ['Diferença', true]],
    _conc.volume_divergente.map(l => `<tr>
      ${_td(esc(l.romaneio_sap))}${_td(fmtDataHora(l.data_emissao))}${_td(esc(l.talhao || '—'), { forte: true })}
      ${_td(esc(l.contrato_venda || '—'))}${_td(esc(l.nota_fiscal_sap || '—'))}
      ${_td(fmtNum(l.volume, 2), { num: true })}${_td(fmtNum(l.volume_sap, 2), { num: true })}
      ${_td(fmtNum(l.diferenca, 2), { num: true, forte: true, cor: 'var(--badge-red-text)' })}
    </tr>`),
    'O volume de todo romaneio ligado bate com a ZSD033N (somando as linhas de split).');
}

function _tabZsdSemSgf() {
  return `<p style="font-size:12px;color:var(--text2);margin:0 0 8px">
      Romaneios da ZSD033N dos <strong>mesmos contratos de venda</strong> dos romaneios ligados, no período do
      filtro, que não têm romaneio no SGF — carga faturada sem talhão.</p>`
    + _tabelaSimples(
      [['Romaneio SAP'], ['Data doc.'], ['Contrato venda'], ['Cliente'], ['NF'], ['Volume (m³)', true]],
      _conc.zsd_sem_sgf.map(g => `<tr>
        ${_td(esc(g.nr_romaneio), { forte: true })}${_td(fmtData(g.data_documento))}
        ${_td(esc(g.contrato_venda || '—'))}${_td(esc(g.cliente || '—'))}${_td(esc(g.notas || '—'))}
        ${_td(fmtNum(g.volume, 2), { num: true })}
      </tr>`),
      'Todo romaneio da ZSD033N desses contratos no período tem romaneio no SGF.');
}

// Resumo do filtro por talhão: cargas, volume e peso — o que o SAP não mostra.
function _tabelaTalhoes(lista) {
  if (!lista.length) return '';
  const th = 'padding:4px 8px;font-size:11px;font-weight:500;color:var(--text2);border-bottom:1px solid var(--border);text-align:right';
  const td = 'padding:3px 8px;font-size:12px;text-align:right';
  const tot = lista.reduce((a, t) => ({ cargas: a.cargas + t.cargas, volume: a.volume + t.volume,
                                        peso: a.peso + t.peso_liquido }), { cargas: 0, volume: 0, peso: 0 });
  return `
    <div style="font-size:12px;font-weight:500;color:var(--text2);margin-bottom:4px">Resumo do filtro por talhão</div>
    <div style="overflow-x:auto;max-height:220px;overflow-y:auto">
    <table style="border-collapse:collapse;width:auto">
      <thead><tr>
        <th style="${th};text-align:left">Projeto</th><th style="${th};text-align:left">Talhão</th>
        <th style="${th}">Cargas</th><th style="${th}">Volume (m³)</th><th style="${th}">Peso líq. (kg)</th>
        <th style="${th};text-align:left">Período</th>
      </tr></thead>
      <tbody>
        ${lista.map(t => `
          <tr>
            <td style="${td};text-align:left">${esc(t.projeto || t.projeto_codigo || '—')}</td>
            <td style="${td};text-align:left;font-weight:600">${esc(t.talhao || '—')}</td>
            <td style="${td}">${fmtNum(t.cargas)}</td>
            <td style="${td}">${fmtNum(t.volume, 2)}</td>
            <td style="${td}">${fmtNum(t.peso_liquido, 2)}</td>
            <td style="${td};text-align:left">${fmtData(String(t.primeira || '').slice(0, 10))} a ${fmtData(String(t.ultima || '').slice(0, 10))}</td>
          </tr>`).join('')}
        <tr style="border-top:2px solid var(--border)">
          <td style="${td};text-align:left;font-weight:600" colspan="2">Total</td>
          <td style="${td};font-weight:600">${fmtNum(tot.cargas)}</td>
          <td style="${td};font-weight:600">${fmtNum(tot.volume, 2)}</td>
          <td style="${td};font-weight:600">${fmtNum(tot.peso, 2)}</td>
          <td></td>
        </tr>
      </tbody>
    </table>
    </div>`;
}

function _tabela() {
  if (!_linhas.length) {
    return '<div class="empty-state" style="padding:24px">Nenhum romaneio encontrado com esse filtro.</div>';
  }
  return `
    <table style="border-collapse:separate;border-spacing:0;font-size:11px;width:auto">
      <thead><tr>
        ${_COLS.map(c => `<th style="${_TH}${c.num ? ';text-align:right' : ''}">${c.r}</th>`).join('')}
      </tr></thead>
      <tbody>
        ${_linhas.map(l => `
          <tr>
            ${_COLS.map(c => {
              const v = l[c.k];
              let txt = v == null || v === '' ? '—' : (c.f ? c.f(v) : esc(String(v)));
              if (c.k === 'contrato_venda' && !l.na_zsd033n) {
                txt = l.romaneio_sap
                  ? '<span class="text-muted" title="Romaneio SAP ainda não está na ZSD033N importada">fora da ZSD033N</span>'
                  : '<span class="text-muted" title="Romaneio sem nº SAP (Extra 01) no SGF">sem nº SAP</span>';
              }
              return `<td style="${_TD}${c.num ? ';text-align:right' : ''}${c.forte ? ';font-weight:600' : ''}">${txt}</td>`;
            }).join('')}
          </tr>`).join('')}
      </tbody>
    </table>`;
}

// ── Helpers ──────────────────────────────────────────────────────────────────

function _tamanho(bytes) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}
