import { api }  from '../api.js';
import { toast } from '../app.js';
import { esc, fmtNum, fmtValorOuTraco, fmtData, fmtDataHora, fmtBytes } from '../lib/formatar.js';

// ── Estado da análise ──────────────────────────────────────────────────────────
const _LIMIT = 500;
let _offset  = 0;
let _total   = 0;
let _totaisServidor = null;  // totais do servidor sobre TODOS os registros filtrados
let _dados  = [];            // registros carregados até agora (acumulativo)
let _colFil = {};
let _dropCol = null;
let _dropTmp = null;

// ── Colunas ────────────────────────────────────────────────────────────────────
const COLS = [
  { key: 'nr_romaneio',        label: 'Romaneio',       align: 'left',  fmt: 'text' },
  { key: 'data_documento',     label: 'Data',           align: 'left',  fmt: 'data' },
  { key: 'nr_documento',       label: 'Nº Documento',   align: 'left',  fmt: 'text' },
  { key: 'contrato_venda',     label: 'Contrato Venda', align: 'left',  fmt: 'text' },
  { key: 'nome_cliente',       label: 'Cliente',        align: 'left',  fmt: 'text' },
  { key: 'material_descricao', label: 'Material',       align: 'left',  fmt: 'text' },
  { key: 'centro_vendedor',    label: 'Centro',         align: 'left',  fmt: 'text' },
  { key: 'volume_m3',          label: 'Qtde (m³)',      align: 'right', fmt: 'num'  },
  { key: 'valor_unitario',     label: 'Valor Unit.',    align: 'right', fmt: 'rs'   },
  { key: 'valor_total',        label: 'Valor Total',    align: 'right', fmt: 'rs'   },
  { key: 'nr_nota_fiscal',     label: 'NF',             align: 'left',  fmt: 'text' },
];

const _TH = 'padding:5px 8px;font-size:11px;font-weight:500;text-align:left;color:var(--text2);white-space:nowrap;border-bottom:2px solid var(--border);border-right:1px solid var(--border)';
const _TD = 'padding:3px 8px;border-bottom:1px solid var(--border);border-right:1px solid var(--border);white-space:nowrap';

// ── Render ─────────────────────────────────────────────────────────────────────
export async function renderZSD033N() {
  const root = document.getElementById('screen-root');
  root.innerHTML = `
    <div class="topbar"><h2>ZSD033N — Romaneios de Saída</h2></div>
    <div class="content">

      <!-- Importação -->
      <div class="card" style="margin-bottom:12px">
        <div class="card-title">Importar arquivo</div>
        <p style="font-size:13px;color:var(--text2);margin-bottom:14px;line-height:1.6">
          Exporte o relatório <strong>ZSD033N</strong> do SAP em formato <strong>.xlsx</strong>
          e importe abaixo. Um mesmo romaneio pode ter múltiplas linhas (split 30%/70%).
          A chave única é <em>(Romaneio + Nº Documento + Quantidade)</em>.
        </p>
        <div class="drop-zone" id="drop-zsd">
          <svg width="40" height="40" viewBox="0 0 40 40" fill="none" style="margin:0 auto 12px;display:block">
            <rect width="40" height="40" rx="8" fill="var(--bg2)"/>
            <path d="M20 8v16M13 17l7-7 7 7M10 28h20" stroke="var(--text2)" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>
          </svg>
          <p style="font-weight:500;margin-bottom:4px">Arraste o ZSD033N.xlsx aqui</p>
          <p class="text-muted" style="font-size:12px;margin-bottom:12px">ou clique para selecionar</p>
          <button class="btn" id="btn-sel-zsd" data-readonly-ok>Selecionar arquivo</button>
          <input type="file" id="file-zsd" accept=".xlsx" style="display:none" />
        </div>
        <div id="file-info-zsd" style="display:none;margin-top:12px;padding:10px 14px;background:var(--bg2);border-radius:var(--radius);font-size:12px">
          <div style="display:flex;align-items:center;gap:10px">
            <div style="flex:1">
              <span id="file-name-zsd" style="font-weight:500"></span>
              <span id="file-size-zsd" class="text-muted" style="margin-left:8px"></span>
            </div>
            <button class="btn btn-primary btn-sm" id="btn-importar-zsd">Importar</button>
          </div>
        </div>
        <div id="zsd-progress-wrap" style="display:none;margin-top:12px">
          <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:4px">
            <span id="zsd-progress-txt" style="font-size:11px;color:var(--text2)">Preparando...</span>
          </div>
          <div style="background:var(--bg2);border-radius:4px;height:8px;overflow:hidden">
            <div id="zsd-progress-bar" style="background:var(--blue);height:100%;width:0%;transition:width .3s ease"></div>
          </div>
        </div>
      </div>

      <div class="card" id="card-resultado-zsd" style="display:none;margin-bottom:12px">
        <div class="card-title">Resultado da importação</div>
        <div id="metricas-zsd" class="metric-row" style="grid-template-columns:repeat(4,minmax(0,1fr));margin-bottom:12px"></div>
        <div id="log-zsd" class="log-box"></div>
      </div>

      <!-- Histórico -->
      <div class="card" style="margin-bottom:12px">
        <div class="card-title">Banco de dados</div>
        <div id="stats-zsd" class="metric-row" style="grid-template-columns:repeat(4,minmax(0,1fr));margin-bottom:16px">
          <div class="loading" style="grid-column:1/-1">Carregando...</div>
        </div>
        <span style="font-size:12px;font-weight:500;color:var(--text2)">Histórico de importações</span>

        <!-- Remover por exercício/período (pela Data documento) -->
        <div style="margin-top:14px;padding-top:12px;border-top:1px solid var(--border)">
          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:6px">
            <span style="font-size:12px;font-weight:500;color:var(--text2)">Remover por exercício/período (Data documento):</span>
            <select id="rm-exercicio-zsd" style="height:28px;font-size:12px;min-width:130px">
              <option value="">Todos os exercícios</option>
            </select>
            <select id="rm-periodo-zsd" style="height:28px;font-size:12px;min-width:120px">
              <option value="">Todos os períodos</option>
              ${Array.from({length:12},(_,i)=>`<option value="${i+1}">${String(i+1).padStart(2,'0')}</option>`).join('')}
            </select>
            <button class="btn btn-sm" id="btn-verificar-mes-zsd" data-readonly-ok
              style="color:var(--red);border-color:var(--red)">
              Remover
            </button>
          </div>
          <p style="font-size:11px;color:var(--text3);margin-bottom:6px">
            Com os dois campos em &laquo;Todos&raquo;, remove a base ZSD033N inteira.
          </p>

          <div id="confirm-remover-mes-zsd" style="display:none;padding:10px 14px;background:var(--bg2);
               border-radius:var(--radius);border:1px solid var(--red);font-size:12px">
            <p id="rm-mes-msg-zsd" style="margin-bottom:6px;font-weight:500;color:var(--red)"></p>
            <p id="rm-mes-aviso-zsd" style="margin-bottom:10px;color:var(--text2)">
              Esta ação é irreversível. Os dados só poderão ser recuperados via nova importação.
            </p>
            <div id="rm-mes-tudo-wrap" style="display:none;margin-bottom:10px">
              <label for="rm-mes-tudo-input" style="display:block;margin-bottom:4px;color:var(--text2)">
                Para confirmar, digite <strong>${FRASE_REMOVER_TUDO}</strong>:
              </label>
              <input type="text" id="rm-mes-tudo-input" autocomplete="off" spellcheck="false"
                placeholder="${FRASE_REMOVER_TUDO}" style="height:28px;font-size:12px;width:180px" />
            </div>
            <div style="display:flex;gap:8px">
              <button class="btn btn-sm btn-danger" id="btn-confirmar-mes-zsd">Sim, remover</button>
              <button class="btn btn-sm" id="btn-cancelar-mes-zsd" data-readonly-ok>Cancelar</button>
            </div>
          </div>
        </div>

        <!-- Remover por período (pela Data documento) -->
        <div style="margin-top:14px;padding-top:12px;border-top:1px solid var(--border)">
          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:6px">
            <span style="font-size:12px;font-weight:500;color:var(--text2)">Remover por período (Data documento):</span>
            <label style="font-size:12px;color:var(--text2)">De</label>
            <input type="date" id="rm-periodo-inicio-zsd" style="height:28px;font-size:12px" />
            <label style="font-size:12px;color:var(--text2)">até</label>
            <input type="date" id="rm-periodo-fim-zsd" style="height:28px;font-size:12px" />
            <button class="btn btn-sm" id="btn-verificar-periodo-zsd" data-readonly-ok
              style="color:var(--red);border-color:var(--red)">
              Remover
            </button>
          </div>

          <div id="confirm-remover-periodo-zsd" style="display:none;padding:10px 14px;background:var(--bg2);
               border-radius:var(--radius);border:1px solid var(--red);font-size:12px">
            <p id="rm-periodo-msg-zsd" style="margin-bottom:6px;font-weight:500;color:var(--red)"></p>
            <p style="margin-bottom:10px;color:var(--text2)">
              Esta ação é irreversível. Os dados só poderão ser recuperados via nova importação.
            </p>
            <div style="display:flex;gap:8px">
              <button class="btn btn-sm btn-danger" id="btn-confirmar-periodo-zsd">Sim, remover</button>
              <button class="btn btn-sm" id="btn-cancelar-periodo-zsd" data-readonly-ok>Cancelar</button>
            </div>
          </div>
        </div>

        <div class="table-wrap" id="tabela-hist-zsd" style="margin-top:8px">
          <div class="loading">Carregando...</div>
        </div>
      </div>

      <!-- Análise -->
      <div class="card" style="margin-bottom:12px" data-readonly-ok>
        <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:12px">
          <div class="card-title" style="margin:0;flex-shrink:0">Análise de lançamentos</div>

          <label style="font-size:11px;color:var(--text2);display:flex;align-items:center;gap:4px">
            De
            <input type="date" id="zsd-inicio"
              style="height:28px;font-size:12px;padding:0 6px;border:1px solid var(--border);border-radius:var(--radius);background:var(--bg1);color:var(--text1)" />
          </label>
          <label style="font-size:11px;color:var(--text2);display:flex;align-items:center;gap:4px">
            até
            <input type="date" id="zsd-fim"
              style="height:28px;font-size:12px;padding:0 6px;border:1px solid var(--border);border-radius:var(--radius);background:var(--bg1);color:var(--text1)" />
          </label>

          <select id="zsd-centro" style="height:28px;font-size:12px;min-width:110px">
            <option value="">Todos os centros</option>
          </select>

          <select id="zsd-mat" style="height:28px;font-size:12px;min-width:160px">
            <option value="">Todos os materiais</option>
          </select>

          <input id="zsd-cliente" type="text" placeholder="BP Cliente"
            style="height:28px;font-size:12px;width:130px;padding:0 6px;border:1px solid var(--border);border-radius:var(--radius);background:var(--bg1);color:var(--text1)" />

          <button class="btn btn-primary btn-sm" id="btn-zsd-buscar">Buscar</button>
          <span id="zsd-total-label" class="text-muted" style="font-size:12px;margin-left:auto"></span>
        </div>
        <div style="overflow-x:auto;overflow-y:auto;max-height:480px" id="zsd-dados-wrap">
          <div class="empty-state" style="padding:24px">
            Aplique um filtro e clique em <strong>Buscar</strong> para carregar os lançamentos.
          </div>
        </div>
        <div id="zsd-totais-row" style="display:none;padding:10px 0 0;border-top:2px solid var(--border);gap:16px;flex-wrap:wrap;margin-top:8px"></div>
        <div style="text-align:center;margin-top:8px;display:none" id="zsd-mais-wrap">
          <button class="btn btn-sm" id="btn-zsd-mais">Carregar mais 500</button>
        </div>
      </div>

      <!-- Contratos de Venda -->
      <div class="card" style="margin-bottom:12px" data-readonly-ok>
        <div style="display:flex;align-items:center;gap:10px;margin-bottom:8px;flex-wrap:wrap">
          <div class="card-title" style="margin:0">Contratos de Venda — Situação no Sistema</div>
          <div style="display:flex;gap:4px;margin-left:auto" id="ct-filtros">
            <button id="ct-fil-todos"  class="btn btn-sm btn-primary" onclick="window._ctFiltrar('todos')">Todos</button>
            <button id="ct-fil-cad"    class="btn btn-sm"             onclick="window._ctFiltrar('cadastrados')">Cadastrados</button>
            <button id="ct-fil-nao"    class="btn btn-sm"             onclick="window._ctFiltrar('nao')">Não cadastrados</button>
          </div>
        </div>
        <div style="display:flex;align-items:center;gap:8px;margin-bottom:12px;flex-wrap:wrap">
          <span style="font-size:12px;color:var(--text2)">Período</span>
          <input type="date" id="ct-data-ini" style="font-size:12px;padding:3px 6px;border:1px solid var(--border);border-radius:4px;background:var(--bg);color:var(--text)">
          <span style="font-size:12px;color:var(--text2)">até</span>
          <input type="date" id="ct-data-fim" style="font-size:12px;padding:3px 6px;border:1px solid var(--border);border-radius:4px;background:var(--bg);color:var(--text)">
          <button class="btn btn-sm btn-primary" onclick="window._ctBuscar()">Buscar</button>
          <button class="btn btn-sm" onclick="window._ctLimparPeriodo()">Limpar</button>
        </div>
        <div style="display:flex;align-items:center;gap:8px;margin-bottom:12px;flex-wrap:wrap">
          <span style="font-size:12px;color:var(--text2)">Centro</span>
          <select id="ct-sel-centro" style="font-size:12px;padding:3px 6px;border:1px solid var(--border);border-radius:4px;background:var(--bg);color:var(--text)" onchange="_renderContratos()">
            <option value="">Todos</option>
          </select>
          <span style="font-size:12px;color:var(--text2)">Material</span>
          <select id="ct-sel-material" style="font-size:12px;padding:3px 6px;border:1px solid var(--border);border-radius:4px;background:var(--bg);color:var(--text)" onchange="_renderContratos()">
            <option value="">Todos</option>
          </select>
        </div>
        <div id="ct-metricas" class="metric-row"
          style="grid-template-columns:repeat(3,minmax(0,1fr));margin-bottom:14px">
          <div class="loading" style="grid-column:1/-1">Carregando...</div>
        </div>
        <div id="ct-tabela-wrap" style="overflow-x:auto;overflow-y:auto;max-height:400px">
          <div class="loading">Carregando...</div>
        </div>
      </div>

      <!-- Cadastro rápido dos contratos de venda sem cadastro -->
      <div class="card" style="margin-bottom:12px">
        <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:6px">
          <div class="card-title" style="margin:0;flex-shrink:0">Cadastro rápido — contratos de venda sem cadastro</div>
          <span id="cvp-label" class="text-muted" style="font-size:12px"></span>
          <div style="margin-left:auto">
            <button class="btn btn-primary btn-sm" id="btn-cvp-cadastrar">Cadastrar selecionados</button>
          </div>
        </div>
        <p style="font-size:12px;color:var(--text2);margin:0 0 10px;line-height:1.5">
          Sugestões tiradas das notas da ZSD033N do período acima. <strong>Cliente, material, centro e preço</strong>
          vêm dos romaneios (o preço é o mais frequente, sem estornos). O <strong>JUR</strong> é o dos contratos já
          cadastrados com o mesmo centro, e o <strong>fornecedor</strong> acompanha o JUR. O <strong>contrato
          comercial</strong> (opcional) é o do cliente em vigência na 1ª nota e com o mesmo preço. Cliente que
          ainda não existe é criado pelo BP. Revise antes de gravar. O vínculo com o contrato de compra
          intercompany fica para o cadastro do contrato.
        </p>
        <div id="cvp-wrap" style="overflow-x:auto;overflow-y:auto;max-height:420px">
          <div class="loading">Carregando...</div>
        </div>
        <div id="cvp-resultado" class="log-box" style="display:none;margin-top:8px"></div>
      </div>

    </div>`;

  // Import wiring
  document.getElementById('btn-sel-zsd').onclick = () => document.getElementById('file-zsd').click();
  document.getElementById('file-zsd').onchange   = e => e.target.files[0] && _selecionarArquivo(e.target.files[0]);
  const drop = document.getElementById('drop-zsd');
  drop.ondragover  = e => { e.preventDefault(); drop.classList.add('over'); };
  drop.ondragleave = ()  => drop.classList.remove('over');
  drop.ondrop      = e  => { e.preventDefault(); drop.classList.remove('over'); e.dataTransfer.files[0] && _selecionarArquivo(e.dataTransfer.files[0]); };

  _ligarRemoverPorMes();
  _ligarRemoverPorPeriodo();
  document.getElementById('btn-cvp-cadastrar').onclick = (e) => _cadastrarPendentesCV(e.currentTarget);

  // Carregar histórico + filtros + contratos em paralelo
  await Promise.all([
    _carregarHistorico(),
    _popularFiltros(),
    _carregarContratos(),
  ]);

  _iniciarAnalise();
}

// ── Popular filtros ────────────────────────────────────────────────────────────
async function _popularFiltros() {
  try {
    const [materiais, contratos] = await Promise.all([
      api.materiais.vendas(),
      api.contratosVenda.listar(),
    ]);

    // Materiais de venda FS Florestal
    const selMat = document.getElementById('zsd-mat');
    if (selMat && materiais?.length) {
      materiais.forEach(m => {
        const opt = document.createElement('option');
        opt.value = m.codigo;
        opt.textContent = m.descricao ? `${m.descricao}` : m.codigo;
        selMat.appendChild(opt);
      });
    }

    // Centros únicos dos Contratos de Venda cadastrados
    const selCentro = document.getElementById('zsd-centro');
    if (selCentro && contratos?.length) {
      const centros = [...new Set(contratos.map(c => c.centro).filter(Boolean))].sort();
      centros.forEach(c => {
        const opt = document.createElement('option');
        opt.value = c;
        opt.textContent = c;
        selCentro.appendChild(opt);
      });
    }
  } catch (_) { /* filtros opcionais — falha silenciosa */ }
}

// ── Remover por exercício/período (Data documento) ─────────────────────────────
// Espelha a remoção do ZCP015 (frontend/src/screens/zcp015.js) — aqui o recorte
// é pela Data documento. Os dois selects são opcionais e se combinam:
// exercício+período apaga um mês, só exercício apaga o ano inteiro, só período
// apaga aquele mês em todos os anos, e nenhum dos dois apaga a base inteira —
// o backend trata filtro ausente como "sem recorte" (ver
// core/views/romaneios.py::_zsd033n_filtrar).
const MESES_ABREV = ['Jan','Fev','Mar','Abr','Mai','Jun','Jul','Ago','Set','Out','Nov','Dez'];

// Frase exigida antes de apagar a base inteira — os selects nascem em "Todos",
// então sem isso um duplo clique distraído levaria tudo.
const FRASE_REMOVER_TUDO = 'REMOVER TUDO';

function _rotuloEscopoZsd(ex, pe) {
  if (ex && pe) return `${MESES_ABREV[parseInt(pe) - 1]}/${ex}`;
  if (ex)       return `o exercício ${ex} inteiro`;
  if (pe)       return `${MESES_ABREV[parseInt(pe) - 1]} de todos os exercícios`;
  return 'TODA a base ZSD033N';
}

function _rmMesParams(ex, pe) {
  const params = {};
  if (ex) params.exercicio = ex;
  if (pe) params.periodo   = pe;
  return params;
}

function _ligarRemoverPorMes() {
  document.getElementById('btn-verificar-mes-zsd').onclick = async () => {
    const ex   = document.getElementById('rm-exercicio-zsd').value;
    const pe   = document.getElementById('rm-periodo-zsd').value;
    const tudo = !ex && !pe;

    const btn = document.getElementById('btn-verificar-mes-zsd');
    btn.disabled = true; btn.textContent = 'Verificando...';
    try {
      const data  = await api.romaneios.zsd033nContagem(_rmMesParams(ex, pe));
      const total = data.total;
      const label = _rotuloEscopoZsd(ex, pe);
      document.getElementById('rm-mes-msg-zsd').textContent =
        total > 0
          ? `${fmtNum(total)} lançamento(s) encontrados para ${label}.`
          : `Nenhum lançamento encontrado para ${label}.`;
      document.getElementById('rm-mes-aviso-zsd').textContent = tudo
        ? 'Isto esvazia a tabela do ZSD033N, inclusive lançamentos sem Data documento. '
          + 'Esta ação é irreversível — os dados só poderão ser recuperados via nova importação.'
        : 'Esta ação é irreversível. Os dados só poderão ser recuperados via nova importação.';

      const btnConf = document.getElementById('btn-confirmar-mes-zsd');
      btnConf.dataset.exercicio = ex;
      btnConf.dataset.periodo   = pe;
      btnConf.dataset.label     = label;

      const exigeFrase = tudo && total > 0;
      const wrapTudo   = document.getElementById('rm-mes-tudo-wrap');
      const inputTudo  = document.getElementById('rm-mes-tudo-input');
      wrapTudo.style.display = exigeFrase ? '' : 'none';
      inputTudo.value  = '';
      btnConf.disabled = total === 0 || exigeFrase;
      inputTudo.oninput = () => {
        btnConf.disabled = inputTudo.value.trim().toUpperCase() !== FRASE_REMOVER_TUDO;
      };

      document.getElementById('confirm-remover-mes-zsd').style.display = '';
      if (exigeFrase) inputTudo.focus();
    } catch (e) {
      toast(e.message, 'error');
    } finally {
      btn.disabled = false; btn.textContent = 'Remover';
    }
  };

  document.getElementById('btn-cancelar-mes-zsd').onclick = () => {
    document.getElementById('confirm-remover-mes-zsd').style.display = 'none';
    document.getElementById('rm-mes-tudo-input').value = '';
  };

  document.getElementById('btn-confirmar-mes-zsd').onclick = async () => {
    const btn = document.getElementById('btn-confirmar-mes-zsd');
    const ex  = btn.dataset.exercicio;
    const pe  = btn.dataset.periodo;
    const lbl = btn.dataset.label;
    const digitado = document.getElementById('rm-mes-tudo-input').value.trim().toUpperCase();
    if (!ex && !pe && digitado !== FRASE_REMOVER_TUDO) {
      toast(`Digite ${FRASE_REMOVER_TUDO} para confirmar.`, 'error');
      return;
    }
    btn.disabled = true; btn.textContent = 'Removendo...';
    try {
      const res = await api.romaneios.zsd033nLimpar(_rmMesParams(ex, pe));
      document.getElementById('confirm-remover-mes-zsd').style.display = 'none';
      document.getElementById('rm-mes-tudo-input').value = '';
      toast(`${fmtNum(res.removidos)} lançamento(s) de ${lbl} removidos.`);
      await _carregarHistorico();
    } catch (e) {
      toast(e.message, 'error');
    } finally {
      btn.disabled = false; btn.textContent = 'Sim, remover';
    }
  };
}

// ── Remover por período (Data documento) ──────────────────────────────────────
function _fmtDataBR(iso) {
  if (!iso) return '';
  const [y, m, d] = iso.split('-');
  return `${d}/${m}/${y}`;
}

function _ligarRemoverPorPeriodo() {
  document.getElementById('btn-verificar-periodo-zsd').onclick = async () => {
    const ini = document.getElementById('rm-periodo-inicio-zsd').value;
    const fim = document.getElementById('rm-periodo-fim-zsd').value;
    if (!ini || !fim) { toast('Selecione as datas de início e fim.', 'error'); return; }
    if (fim < ini) { toast('Data fim deve ser posterior à data início.', 'error'); return; }

    const btn = document.getElementById('btn-verificar-periodo-zsd');
    btn.disabled = true; btn.textContent = 'Verificando...';
    try {
      const data  = await api.romaneios.zsd033nContagem({ data_inicio: ini, data_fim: fim });
      const total = data.total;
      const label = `${_fmtDataBR(ini)} até ${_fmtDataBR(fim)}`;
      document.getElementById('rm-periodo-msg-zsd').textContent =
        total > 0
          ? `${fmtNum(total)} lançamento(s) encontrados de ${label}.`
          : `Nenhum lançamento encontrado de ${label}.`;
      document.getElementById('confirm-remover-periodo-zsd').style.display = '';
      const btnConf = document.getElementById('btn-confirmar-periodo-zsd');
      btnConf.disabled            = total === 0;
      btnConf.dataset.dataInicio  = ini;
      btnConf.dataset.dataFim     = fim;
      btnConf.dataset.label       = label;
    } catch (e) {
      toast(e.message, 'error');
    } finally {
      btn.disabled = false; btn.textContent = 'Remover';
    }
  };

  document.getElementById('btn-cancelar-periodo-zsd').onclick = () => {
    document.getElementById('confirm-remover-periodo-zsd').style.display = 'none';
  };

  document.getElementById('btn-confirmar-periodo-zsd').onclick = async () => {
    const btn = document.getElementById('btn-confirmar-periodo-zsd');
    const ini = btn.dataset.dataInicio;
    const fim = btn.dataset.dataFim;
    const lbl = btn.dataset.label;
    btn.disabled = true; btn.textContent = 'Removendo...';
    try {
      const res = await api.romaneios.zsd033nLimpar({ data_inicio: ini, data_fim: fim });
      document.getElementById('confirm-remover-periodo-zsd').style.display = 'none';
      toast(`${fmtNum(res.removidos)} lançamento(s) de ${lbl} removidos.`);
      await _carregarHistorico();
    } catch (e) {
      toast(e.message, 'error');
    } finally {
      btn.disabled = false; btn.textContent = 'Sim, remover';
    }
  };
}

// ── Importação ─────────────────────────────────────────────────────────────────
let _arquivoSelecionado = null;

function _selecionarArquivo(arquivo) {
  if (!arquivo.name.endsWith('.xlsx')) { toast('O arquivo deve estar no formato .xlsx', 'error'); return; }
  _arquivoSelecionado = arquivo;
  document.getElementById('file-name-zsd').textContent = arquivo.name;
  document.getElementById('file-size-zsd').textContent = fmtBytes(arquivo.size);
  document.getElementById('file-info-zsd').style.display = '';
  document.getElementById('card-resultado-zsd').style.display = 'none';
  document.getElementById('btn-importar-zsd').onclick = _executarImport;
}

let _pollTimerZsd = null;

function _iniciarProgressZsd() {
  const wrap = document.getElementById('zsd-progress-wrap');
  if (wrap) wrap.style.display = '';
  _atualizarProgressZsd(0, 'Preparando...');
  _pollTimerZsd = setInterval(async () => {
    try {
      const p = await api.romaneios.zsd033nProgresso();
      const faseLabel = { lendo: 'Lendo arquivo...', normalizando: 'Normalizando...', verificando: 'Verificando registros...', gravando: 'Gravando no banco...', concluido: 'Concluído' }[p.fase] || p.fase;
      _atualizarProgressZsd(p.pct, `${faseLabel} ${p.pct > 0 ? p.pct.toFixed(0) + '%' : ''}`);
      if (p.fase === 'concluido' || p.fase === 'erro') _pararProgressZsd();
    } catch (_) {}
  }, 500);
}

function _pararProgressZsd() {
  if (_pollTimerZsd) { clearInterval(_pollTimerZsd); _pollTimerZsd = null; }
}

function _atualizarProgressZsd(pct, label) {
  const bar = document.getElementById('zsd-progress-bar');
  const txt = document.getElementById('zsd-progress-txt');
  if (bar) bar.style.width = pct + '%';
  if (txt) txt.textContent = label;
}

async function _executarImport() {
  if (!_arquivoSelecionado) return;
  const btn = document.getElementById('btn-importar-zsd');
  btn.disabled = true; btn.textContent = 'Importando...';
  _iniciarProgressZsd();
  try {
    const r = await api.romaneios.importarZSD033N(_arquivoSelecionado);
    _pararProgressZsd();
    _atualizarProgressZsd(100, 'Concluído');
    document.getElementById('card-resultado-zsd').style.display = '';
    document.getElementById('metricas-zsd').innerHTML = `
      <div class="metric"><div class="metric-label">Total lidas</div><div class="metric-value">${fmtNum(r.total_lidas)}</div></div>
      <div class="metric"><div class="metric-label">Inseridas</div><div class="metric-value" style="color:var(--green)">${fmtNum(r.inseridas)}</div></div>
      <div class="metric"><div class="metric-label">Atualizadas</div><div class="metric-value" style="color:var(--blue)">${fmtNum(r.atualizadas)}</div></div>
      <div class="metric"><div class="metric-label">Ignoradas</div><div class="metric-value" style="color:${r.ignoradas > 0 ? 'var(--amber)' : 'var(--text3)'}">${fmtNum(r.ignoradas)}</div></div>`;
    document.getElementById('log-zsd').innerHTML = [
      `<span class="log-ok">✓</span> Arquivo lido: ${fmtNum(r.total_lidas)} linhas`,
      `<span class="log-ok">✓</span> Inseridas: ${fmtNum(r.inseridas)}`,
      `<span class="log-ok">✓</span> Atualizadas: ${fmtNum(r.atualizadas)}`,
      `<span class="log-ok">✓</span> Concluído em ${r.duracao_segundos}s`,
    ].join('<br>');
    toast(`ZSD033N: ${fmtNum(r.inseridas)} novos, ${fmtNum(r.atualizadas)} atualizados.`);
    await _carregarHistorico();
  } catch (e) {
    _pararProgressZsd();
    _atualizarProgressZsd(0, 'Erro na importação');
    toast(e.message, 'error');
  } finally {
    btn.disabled = false; btn.textContent = 'Importar';
  }
}

async function _carregarHistorico() {
  try {
    const h = await api.romaneios.zsd033nHistorico();
    document.getElementById('stats-zsd').innerHTML = `
      <div class="metric"><div class="metric-label">Total de lançamentos</div><div class="metric-value">${fmtNum(h.total_registros)}</div></div>
      <div class="metric"><div class="metric-label">Último import</div><div class="metric-value" style="font-size:14px">${h.ultimo_import ? fmtDataHora(h.ultimo_import) : '—'}</div></div>
      <div class="metric"><div class="metric-label">Exercício mín.</div><div class="metric-value">${h.exercicio_min || '—'}</div></div>
      <div class="metric"><div class="metric-label">Exercício máx.</div><div class="metric-value">${h.exercicio_max || '—'}</div></div>`;

    // Popula o exercício do bloco "remover por exercício/período"
    if (h.exercicio_min && h.exercicio_max) {
      let anos = '';
      for (let y = h.exercicio_max; y >= h.exercicio_min; y--) anos += `<option value="${y}">${y}</option>`;
      const rmSel = document.getElementById('rm-exercicio-zsd');
      if (rmSel) rmSel.innerHTML = '<option value="">Todos os exercícios</option>' + anos;
    }

    const tabela = document.getElementById('tabela-hist-zsd');
    if (!h.imports_recentes?.length) {
      tabela.innerHTML = '<div class="empty-state">Nenhuma importação realizada ainda.</div>'; return;
    }
    tabela.innerHTML = `<table>
      <thead><tr>
        <th>Arquivo</th>
        <th style="text-align:right">Lidas</th>
        <th style="text-align:right">Inseridas</th>
        <th style="text-align:right">Atualizadas</th>
        <th style="text-align:right">Ignoradas</th>
        <th style="text-align:right">Duração</th>
        <th>Data</th>
      </tr></thead>
      <tbody>${h.imports_recentes.map((l, i) => `
        <tr ${i === 0 ? 'style="font-weight:500"' : ''}>
          <td>${esc(l.nome_arquivo)}</td>
          <td style="text-align:right">${fmtNum(l.total_lidas)}</td>
          <td style="text-align:right;color:var(--green)">${fmtNum(l.inseridas)}</td>
          <td style="text-align:right;color:var(--blue)">${fmtNum(l.atualizadas)}</td>
          <td style="text-align:right;color:${l.ignoradas > 0 ? 'var(--amber)' : 'var(--text3)'}">${fmtNum(l.ignoradas)}</td>
          <td style="text-align:right;color:var(--text2)">${l.duracao_segundos}s</td>
          <td class="text-muted">${fmtDataHora(l.importado_em)}</td>
        </tr>`).join('')}
      </tbody></table>`;
  } catch (e) {
    document.getElementById('stats-zsd').innerHTML = `<div class="empty-state text-muted">${e.message}</div>`;
  }
}

// ── Análise ────────────────────────────────────────────────────────────────────
function _iniciarAnalise() {
  if (!document.getElementById('zsd-col-drop')) {
    const d = document.createElement('div');
    d.id = 'zsd-col-drop';
    d.style.cssText = 'position:fixed;z-index:9999;background:var(--bg);border:1px solid var(--border);'
      + 'border-radius:6px;box-shadow:0 4px 16px rgba(0,0,0,.18);width:240px;display:none';
    d.innerHTML = `
      <div style="padding:8px 8px 4px">
        <input id="zsd-drop-busca" type="text" placeholder="Buscar valor…"
          style="width:100%;height:26px;font-size:12px;box-sizing:border-box" />
      </div>
      <div style="padding:2px 8px 4px;border-bottom:1px solid var(--border)">
        <label style="display:flex;align-items:center;gap:6px;font-size:12px;cursor:pointer">
          <input type="checkbox" id="zsd-drop-all"> <span>Selecionar tudo</span>
        </label>
      </div>
      <div id="zsd-drop-lista" style="max-height:220px;overflow-y:auto;padding:4px 0"></div>
      <div style="padding:8px;border-top:1px solid var(--border);display:flex;gap:6px;justify-content:flex-end">
        <button class="btn btn-sm" id="zsd-drop-limpar">Limpar</button>
        <button class="btn btn-primary btn-sm" id="zsd-drop-ok">OK</button>
      </div>`;
    document.body.appendChild(d);

    document.getElementById('zsd-drop-busca').oninput  = _filtrarLista;
    document.getElementById('zsd-drop-all').onchange   = _toggleTudo;
    document.getElementById('zsd-drop-limpar').onclick = () => { delete _colFil[_dropCol]; _fecharDrop(); _renderTabela(); _renderTotais(); };
    document.getElementById('zsd-drop-ok').onclick     = () => {
      if (_dropTmp && _dropTmp.size > 0) _colFil[_dropCol] = _dropTmp;
      else delete _colFil[_dropCol];
      _fecharDrop(); _renderTabela(); _renderTotais();
    };
    document.addEventListener('mousedown', e => {
      const dd = document.getElementById('zsd-col-drop');
      if (dd && !dd.contains(e.target) && !e.target.closest('.zsd-fil-btn')) _fecharDrop();
    });
  }

  document.getElementById('btn-zsd-buscar').onclick = () => { _colFil = {}; _offset = 0; _dados = []; _buscar(false); };
  document.getElementById('zsd-cliente').onkeydown  = e => { if (e.key === 'Enter') { _colFil = {}; _offset = 0; _dados = []; _buscar(false); } };
  document.getElementById('btn-zsd-mais').onclick   = () => _buscar(true);
}

// `append`: false = nova busca (reseta acumulado), true = "Carregar mais"
// (mesmo padrão de kob1.js) — a tabela tem ~47 mil linhas, não dá pra
// carregar tudo de uma vez.
async function _buscar(append) {
  const wrap  = document.getElementById('zsd-dados-wrap');
  const label = document.getElementById('zsd-total-label');
  const maisW = document.getElementById('zsd-mais-wrap');
  if (!wrap) return;

  const params = { limit: _LIMIT, offset: _offset };
  const inicio = document.getElementById('zsd-inicio')?.value;
  const fim    = document.getElementById('zsd-fim')?.value;
  const centro = document.getElementById('zsd-centro')?.value;
  const cli    = document.getElementById('zsd-cliente')?.value.trim();
  const mat    = document.getElementById('zsd-mat')?.value;
  if (inicio) params.data_inicio = inicio;
  if (fim)    params.data_fim    = fim;
  if (centro) params.centro      = centro;
  if (cli)    params.cliente     = cli;
  if (mat)    params.material    = mat;

  if (!append) wrap.innerHTML = '<div class="loading">Carregando...</div>';

  try {
    const data = await api.analises.zsd033n(params);
    _total          = data.total;
    _totaisServidor = data.totais;
    _offset        += data.rows.length;
    _dados          = append ? [..._dados, ...data.rows] : data.rows;

    _renderTabela();
    _renderTotais();

    if (maisW) maisW.style.display = _offset < _total ? '' : 'none';
  } catch (e) {
    if (!append) wrap.innerHTML = `<div class="empty-state text-muted">Erro: ${esc(e.message)}</div>`;
    if (label) label.textContent = '';
    toast(e.message, 'error');
  }
}

function _filtrados() {
  const entries = Object.entries(_colFil);
  if (!entries.length) return _dados;
  return _dados.filter(r => entries.every(([k, s]) => !s || s.has(_valStr(r, k))));
}

function _renderTabela() {
  const wrap  = document.getElementById('zsd-dados-wrap');
  const label = document.getElementById('zsd-total-label');
  if (!wrap) return;
  const vis   = _filtrados();
  const ativo = Object.keys(_colFil);

  if (!_dados.length) {
    wrap.innerHTML = '<div class="empty-state text-muted">Nenhum resultado.</div>';
    if (label) label.textContent = ''; return;
  }

  const thead = `<thead style="position:sticky;top:0;z-index:5;background:var(--bg)"><tr>
    ${COLS.map(c => {
      const al  = c.align === 'right' ? 'text-align:right;' : '';
      const fil = ativo.includes(c.key);
      return `<th style="${_TH};${al}">
        <div style="display:flex;align-items:center;gap:4px;justify-content:${c.align === 'right' ? 'flex-end' : 'space-between'}">
          <span>${c.label}</span>
          <button class="zsd-fil-btn" data-col="${c.key}" title="Filtrar ${c.label}"
            style="flex-shrink:0;border:none;background:none;cursor:pointer;padding:1px 3px;border-radius:3px;font-size:10px;line-height:1;color:${fil ? 'var(--blue)' : 'var(--text3)'}">
            ${fil ? '▼' : '⊟'}
          </button>
        </div>
      </th>`;
    }).join('')}
  </tr></thead>`;

  const tbody = `<tbody>${vis.map(r => `<tr>
    ${COLS.map(c => {
      const al = c.align === 'right' ? 'text-align:right;' : '';
      return `<td style="${_TD};${al}">${_fmtCell(c, r)}</td>`;
    }).join('')}
  </tr>`).join('')}</tbody>`;

  wrap.innerHTML = `<table style="min-width:1400px;border-collapse:collapse;font-size:11px">${thead}${tbody}</table>`;
  wrap.querySelectorAll('.zsd-fil-btn').forEach(btn =>
    btn.onclick = e => { e.stopPropagation(); _abrirDrop(btn.dataset.col, btn); }
  );

  if (label) {
    const info = ativo.length ? ` · ${ativo.length} filtro(s) · ${fmtNum(vis.length)} visíveis` : '';
    label.textContent = `${fmtNum(_dados.length)} de ${fmtNum(_total)} carregados${info}`;
  }
}

function _renderTotais() {
  const el = document.getElementById('zsd-totais-row');
  if (!el) return;
  const vis = _filtrados();
  if (!vis.length) { el.style.display = 'none'; return; }

  // Sem filtro de coluna ativo: usa o total do servidor (soma TODOS os
  // registros que batem com o filtro de busca, não só os já carregados —
  // ver core/views/analises.py::analise_zsd033n). Com filtro de coluna
  // ativo, o servidor não sabe desse filtro (é só client-side), então soma
  // apenas o que já foi carregado, com aviso.
  const semFiltroCol = Object.keys(_colFil).length === 0 && _totaisServidor;
  const vol  = semFiltroCol ? _totaisServidor.volume_m3   : vis.reduce((s, r) => s + (r.volume_m3   || 0), 0);
  const valt = semFiltroCol ? _totaisServidor.valor_total : vis.reduce((s, r) => s + (r.valor_total || 0), 0);
  const nota = semFiltroCol && _offset < _total
    ? ` <span title="Ainda faltam registros carregar — total já inclui todos, não só os carregados">(todos os ${fmtNum(_total)})</span>`
    : '';

  el.style.display = 'flex';
  el.innerHTML = `
    ${_met('Quantidade',  fmtNum(vol) + ' m³' + (semFiltroCol ? nota : ''))}
    ${_met('Valor Total', fmtValorOuTraco(valt))}
    <span class="text-muted" style="font-size:11px;align-self:center;margin-left:auto">${fmtNum(vis.length)} registros carregados${semFiltroCol ? '' : ' (filtro de coluna ativo)'}</span>`;
}

// ── Dropdown de coluna ─────────────────────────────────────────────────────────
function _abrirDrop(col, btn) {
  if (_dropCol === col) { _fecharDrop(); return; }
  _dropCol = col;
  _dropTmp = _colFil[col] ? new Set(_colFil[col]) : null;

  const unicos = [...new Set(_dados.map(r => _valStr(r, col)))].sort((a, b) => a.localeCompare(b, 'pt-BR'));
  document.getElementById('zsd-drop-busca').value = '';
  _renderLista(unicos);
  _sincAll();

  const d    = document.getElementById('zsd-col-drop');
  const rect = btn.getBoundingClientRect();
  d.style.display = '';
  const dh = d.offsetHeight || 340;
  d.style.top  = (window.innerHeight - rect.bottom > dh ? rect.bottom + 2 : rect.top - dh - 2) + 'px';
  d.style.left = Math.min(rect.left, window.innerWidth - 250) + 'px';
}

function _fecharDrop() {
  const d = document.getElementById('zsd-col-drop');
  if (d) d.style.display = 'none';
  _dropCol = null;
}

function _renderLista(unicos) {
  const lista = document.getElementById('zsd-drop-lista');
  lista.innerHTML = unicos.map(v => `
    <label style="display:flex;align-items:center;gap:6px;padding:2px 8px;font-size:12px;cursor:pointer;white-space:nowrap">
      <input type="checkbox" class="zsd-drop-chk" value="${esc(v)}" ${!_dropTmp || _dropTmp.has(v) ? 'checked' : ''}>
      <span style="overflow:hidden;text-overflow:ellipsis">${esc(v)}</span>
    </label>`).join('');
  lista.querySelectorAll('.zsd-drop-chk').forEach(cb =>
    cb.onchange = () => {
      if (!_dropTmp) _dropTmp = new Set([...lista.querySelectorAll('.zsd-drop-chk')].map(c => c.value));
      cb.checked ? _dropTmp.add(cb.value) : _dropTmp.delete(cb.value);
      _sincAll();
    }
  );
}

function _filtrarLista() {
  const q = document.getElementById('zsd-drop-busca').value.toLowerCase();
  document.getElementById('zsd-drop-lista').querySelectorAll('label').forEach(lbl => {
    lbl.style.display = lbl.textContent.toLowerCase().includes(q) ? '' : 'none';
  });
}

function _toggleTudo() {
  const all = document.getElementById('zsd-drop-all').checked;
  document.getElementById('zsd-drop-lista').querySelectorAll('.zsd-drop-chk').forEach(cb => cb.checked = all);
  _dropTmp = all ? null : new Set();
}

function _sincAll() {
  const chks = [...document.getElementById('zsd-drop-lista').querySelectorAll('.zsd-drop-chk')];
  document.getElementById('zsd-drop-all').checked = chks.every(c => c.checked);
  if (chks.every(c => c.checked)) _dropTmp = null;
}

// ── Contratos de Venda ─────────────────────────────────────────────────────────
let _ctDados = [];
let _ctFiltro = 'todos';

async function _carregarContratos() {
  const params = {};
  const ini = document.getElementById('ct-data-ini');
  const fim = document.getElementById('ct-data-fim');
  if (ini?.value) params.data_inicio = ini.value;
  if (fim?.value) params.data_fim    = fim.value;

  const wrap = document.getElementById('ct-tabela-wrap');
  if (wrap) wrap.innerHTML = '<div class="loading">Carregando...</div>';

  try {
    _ctDados = await api.analises.zsd033nContratos(params);
    // não cadastrados primeiro, depois por SAP
    _ctDados.sort((a, b) => {
      if (a.cadastrado !== b.cadastrado) return a.cadastrado ? 1 : -1;
      return (a.contrato_venda || '').localeCompare(b.contrato_venda || '');
    });
    _ctPopularSelects();
    _renderContratos();
  } catch (e) {
    if (wrap) wrap.innerHTML = `<div class="empty-state text-muted">Erro: ${esc(e.message)}</div>`;
  }
  // O cadastro rápido usa o mesmo período.
  await _carregarPendentesCV(params);
}

// ── Cadastro rápido dos contratos sem cadastro ──────────────────────────────
// (core/services/zsd033n_cadastro.py) — mesmo padrão do cadastro pela ZMM172.
let _cvp = { pendentes: [], jurs: [], fornecedor_por_jur: {}, fornecedores: {} };

async function _carregarPendentesCV(params = {}) {
  const wrap = document.getElementById('cvp-wrap');
  if (!wrap) return;
  wrap.innerHTML = '<div class="loading">Carregando...</div>';
  try {
    _cvp = await api.contratosVenda.pendentesZsd033n(params);
    _desenharPendentesCV();
  } catch (e) {
    wrap.innerHTML = `<div class="empty-state text-muted">Erro: ${esc(e.message)}</div>`;
  }
}

function _fornecedorCV(p, jurId) {
  const id = (jurId && _cvp.fornecedor_por_jur[String(jurId)]) || p.fornecedor_do_centro_id;
  return id ? (_cvp.fornecedores[String(id)] || `#${id}`) : null;
}

function _desenharPendentesCV() {
  const wrap = document.getElementById('cvp-wrap');
  const lista = _cvp.pendentes || [];
  const prontos = lista.filter(p => !p.bloqueio).length;
  document.getElementById('cvp-label').textContent = lista.length
    ? `${fmtNum(lista.length)} sem cadastro · ${fmtNum(prontos)} prontos para cadastrar`
    : '';
  if (!lista.length) {
    wrap.innerHTML = '<div class="empty-state" style="padding:18px">Todo contrato de venda da ZSD033N no período já tem cadastro.</div>';
    return;
  }
  const TH = _TH + ';position:sticky;top:0;z-index:1;background:var(--bg)';
  const selStyle = 'height:24px;font-size:11px';
  const badge = (t, title) => t ? `<span class="badge badge-gray" style="font-size:9px" title="${esc(title || '')}">${esc(t)}</span>` : '';
  const optJur = (sel) => '<option value="">— sem JUR —</option>' + _cvp.jurs.map(j =>
    `<option value="${j.id}" ${j.id === sel ? 'selected' : ''}>${esc(j.numero_jur)}${j.fazenda ? ' – ' + esc(j.fazenda) : ''}${j.ativo ? '' : ' (inativo)'}</option>`).join('');
  const optCvc = (p) => `<option value="">— sem contrato comercial —</option>` + p.comerciais.map(c =>
    `<option value="${c.id}" ${c.id === p.comercial_sugerido_id ? 'selected' : ''}>${esc(c.numero_jur)} · R$ ${fmtValorOuTraco(c.preco_unitario)} · ${fmtData(c.data_inicio)} a ${fmtData(c.data_fim)}${c.ativo ? '' : ' (inativo)'}</option>`).join('');

  wrap.innerHTML = `
    <table style="border-collapse:separate;border-spacing:0;font-size:11px;width:auto">
      <thead><tr>
        <th style="${TH}"><input type="checkbox" id="cvp-todos" data-readonly-ok title="Marcar todos os prontos"></th>
        <th style="${TH}">Contrato SAP</th><th style="${TH}">Cliente</th><th style="${TH}">Material</th>
        <th style="${TH}">Centro</th><th style="${TH}">Notas</th>
        <th style="${TH};text-align:right">Volume</th><th style="${TH};text-align:right">Preço (R$)</th>
        <th style="${TH}">JUR</th><th style="${TH}">Fornecedor</th><th style="${TH}">Contrato comercial</th>
        <th style="${TH}">Situação</th>
      </tr></thead>
      <tbody>
        ${lista.map((p, i) => {
          const bloq = !!p.bloqueio;
          return `<tr ${bloq ? 'style="opacity:.6"' : ''}>
            <td style="${_TD}"><input type="checkbox" class="cvp-sel" data-i="${i}" data-readonly-ok ${bloq ? 'disabled' : ''}></td>
            <td style="${_TD};font-family:var(--font-mono);font-weight:600">${esc(p.numero_contrato_sap)}</td>
            <td style="${_TD}">${esc(p.cliente_nome || '—')} <span class="text-muted">(${esc(p.cliente_bp || '—')})</span>
              ${p.cliente_id ? '' : '<span class="badge badge-blue" title="Cliente será criado pelo BP">novo</span>'}</td>
            <td style="${_TD}">${esc(p.material_codigo || '—')} – ${esc(p.material_descricao || '')}
              ${p.tipo_cliente ? badge(p.tipo_cliente === 'INTERCOMPANY' ? 'IC' : 'EXT', p.tipo_cliente) : ''}</td>
            <td style="${_TD}">${esc(p.centro || '—')}</td>
            <td style="${_TD}">${fmtNum(p.lancamentos)} · ${fmtData(p.primeira_nota)} a ${fmtData(p.ultima_nota)}</td>
            <td style="${_TD};text-align:right">${fmtNum(p.volume)}</td>
            <td style="${_TD};text-align:right">${bloq ? fmtValorOuTraco(p.preco_sugerido)
              : `<input type="number" class="cvp-preco" data-i="${i}" step="0.01" min="0" data-readonly-ok
                   value="${p.preco_sugerido ?? ''}" title="Valor unitário mais frequente nas notas (sem estornos)"
                   style="${selStyle};width:90px;text-align:right">`}</td>
            <td style="${_TD}">${bloq ? '—'
              : `<select class="cvp-jur" data-i="${i}" data-readonly-ok style="${selStyle};width:190px"
                   title="${p.origem_jur ? 'JUR dos contratos já cadastrados com o centro ' + esc(p.centro) : 'Nenhum contrato cadastrado com este centro — escolha, se houver'}">${optJur(p.jur_sugerido_id)}</select>
                 ${badge(p.origem_jur, 'Sugerido pelo centro')}`}</td>
            <td style="${_TD}" id="cvp-forn-${i}">${esc(_fornecedorCV(p, p.jur_sugerido_id) || '—')}</td>
            <td style="${_TD}">${bloq ? '—'
              : p.comerciais.length
                ? `<select class="cvp-cvc" data-i="${i}" data-readonly-ok style="${selStyle};width:270px">${optCvc(p)}</select>
                   ${badge(p.origem_comercial, 'Como foi sugerido')}`
                : '<span class="text-muted" title="O cliente não tem contrato de venda comercial — vincule depois, se houver">cliente sem comercial</span>'}</td>
            <td style="${_TD}">${bloq
              ? `<span style="color:var(--badge-red-text)">${esc(p.bloqueio)}</span>`
              : '<span style="color:var(--green)">pronto</span>'}</td>
          </tr>`;
        }).join('')}
      </tbody>
    </table>`;

  document.getElementById('cvp-todos').onchange = (e) =>
    document.querySelectorAll('.cvp-sel:not(:disabled)').forEach(c => { c.checked = e.target.checked; });
  document.querySelectorAll('.cvp-jur').forEach(sel => {
    sel.onchange = () => {
      const i = Number(sel.dataset.i);
      const cel = document.getElementById(`cvp-forn-${i}`);
      if (cel) cel.textContent = _fornecedorCV(lista[i], Number(sel.value) || null) || '—';
    };
  });
}

async function _cadastrarPendentesCV(btn) {
  const marcados = [...document.querySelectorAll('.cvp-sel:checked')].map(c => Number(c.dataset.i));
  if (!marcados.length) return toast('Marque ao menos um contrato.', 'error');
  const itens = [];
  for (const i of marcados) {
    const p = _cvp.pendentes[i];
    const cvc   = Number(document.querySelector(`.cvp-cvc[data-i="${i}"]`)?.value) || null;
    const jur   = Number(document.querySelector(`.cvp-jur[data-i="${i}"]`)?.value) || null;
    const preco = parseFloat(document.querySelector(`.cvp-preco[data-i="${i}"]`)?.value);
    if (!(preco > 0)) return toast(`Informe o preço do contrato ${p.numero_contrato_sap}.`, 'error');
    itens.push({ numero_contrato_sap: p.numero_contrato_sap, contrato_venda_comercial_id: cvc,
                 contrato_jur_id: jur, preco_unitario: preco });
  }
  const rotulo = btn.textContent;
  btn.disabled = true; btn.textContent = 'Cadastrando...';
  try {
    const r = await api.contratosVenda.cadastrarZsd033n(itens);
    const box = document.getElementById('cvp-resultado');
    box.style.display = '';
    box.innerHTML = [
      `<div style="color:var(--green)">✔ ${fmtNum(r.criados.length)} contrato(s) de venda cadastrado(s)`
        + `${r.criados.length ? ': ' + esc(r.criados.map(c => c.numero_contrato_sap).join(', ')) : ''}`
        + `${r.clientes_criados?.length ? ` · ${r.clientes_criados.length} cliente(s) novo(s) (BP ${esc(r.clientes_criados.join(', '))})` : ''}</div>`,
      ...(r.criados.some(c => c.sem_comercial)
        ? [`<div class="text-muted">Sem contrato comercial: ${esc(r.criados.filter(c => c.sem_comercial).map(c => c.numero_contrato_sap).join(', '))} — vincule em Cadastros → Contratos → Contratos de Venda SAP, se houver.</div>`]
        : []),
      ...r.ignorados.map(g => `<div style="color:var(--red)">✖ ${esc(g.numero_contrato_sap)}: ${esc(g.motivo)}</div>`),
    ].join('');
    toast(`${fmtNum(r.criados.length)} contrato(s) cadastrado(s).`, r.ignorados.length ? 'error' : undefined);
    await _carregarContratos();
  } catch (e) {
    toast(e.message, 'error');
  } finally {
    btn.disabled = false; btn.textContent = rotulo;
  }
}

window._ctBuscar = () => _carregarContratos();

function _ctPopularSelects() {
  const centros   = [...new Set(_ctDados.map(d => d.centro).filter(Boolean))].sort();
  const materiais = [...new Set(_ctDados.map(d => d.material).filter(Boolean))].sort();

  const preencher = (id, vals) => {
    const el = document.getElementById(id);
    if (!el) return;
    const cur = el.value;
    el.innerHTML = '<option value="">Todos</option>'
      + vals.map(v => `<option value="${esc(v)}"${v === cur ? ' selected' : ''}>${esc(v)}</option>`).join('');
  };

  preencher('ct-sel-centro',   centros);
  preencher('ct-sel-material', materiais);
}

window._ctLimparPeriodo = () => {
  ['ct-data-ini','ct-data-fim'].forEach(id => {
    const el = document.getElementById(id); if (el) el.value = '';
  });
  ['ct-sel-centro','ct-sel-material'].forEach(id => {
    const el = document.getElementById(id); if (el) el.value = '';
  });
  _carregarContratos();
};

window._ctFiltrar = (filtro) => {
  _ctFiltro = filtro;
  ['todos','cad','nao'].forEach(f => {
    const btn = document.getElementById(`ct-fil-${f}`);
    if (!btn) return;
    const ativo = (f === 'todos' && filtro === 'todos') ||
                  (f === 'cad'   && filtro === 'cadastrados') ||
                  (f === 'nao'   && filtro === 'nao');
    btn.className = ativo ? 'btn btn-sm btn-primary' : 'btn btn-sm';
  });
  _renderContratos();
};

function _renderContratos() {
  const total  = _ctDados.length;
  const ncad   = _ctDados.filter(d => d.cadastrado).length;
  const nnao   = total - ncad;

  const metrEl = document.getElementById('ct-metricas');
  if (metrEl) metrEl.innerHTML = `
    ${_met('Total de contratos', fmtNum(total))}
    <div class="metric" style="border-left:3px solid var(--green);padding-left:10px">
      <div class="metric-label">Cadastrados</div>
      <div class="metric-value" style="color:var(--green)">${fmtNum(ncad)}</div>
    </div>
    <div class="metric" style="border-left:3px solid var(--red);padding-left:10px">
      <div class="metric-label">Não cadastrados</div>
      <div class="metric-value" style="color:var(--red)">${fmtNum(nnao)}</div>
    </div>`;

  const selCentro   = document.getElementById('ct-sel-centro')?.value   || '';
  const selMaterial = document.getElementById('ct-sel-material')?.value || '';

  let vis = _ctFiltro === 'cadastrados' ? _ctDados.filter(d => d.cadastrado)
          : _ctFiltro === 'nao'         ? _ctDados.filter(d => !d.cadastrado)
          : [..._ctDados];

  if (selCentro)   vis = vis.filter(d => d.centro   === selCentro);
  if (selMaterial) vis = vis.filter(d => d.material === selMaterial);

  const wrap = document.getElementById('ct-tabela-wrap');
  if (!wrap) return;

  if (!vis.length) {
    wrap.innerHTML = '<div class="empty-state text-muted">Nenhum registro.</div>';
    return;
  }

  const TH = 'padding:5px 10px;font-size:11px;font-weight:500;color:var(--text2);white-space:nowrap;border-bottom:2px solid var(--border);text-align:left';
  const THR = TH + ';text-align:right';
  const TD = 'padding:4px 10px;font-size:12px;border-bottom:1px solid var(--border);white-space:nowrap';
  const TDR = TD + ';text-align:right';

  wrap.innerHTML = `
    <table style="width:100%;border-collapse:collapse;min-width:700px">
      <thead style="position:sticky;top:0;z-index:2;background:var(--bg)">
        <tr>
          <th style="${TH}">Status</th>
          <th style="${TH}">N° Contrato SAP</th>
          <th style="${TH}">Material</th>
          <th style="${THR}">Volume (m³)</th>
          <th style="${THR}">Lançamentos</th>
          <th style="${TH}">Cliente</th>
          <th style="${TH}">Centro</th>
          <th style="${TH}">JUR</th>
          <th style="${TH}">Fazenda</th>
        </tr>
      </thead>
      <tbody>
        ${vis.map(d => {
          const badge = d.cadastrado
            ? `<span class="badge badge-green" style="font-size:10px">Cadastrado</span>`
            : `<span class="badge" style="font-size:10px;background:var(--red-light);color:var(--badge-red-text);border:0.5px solid var(--red)">Não cadastrado</span>`;
          const txt = v => v ? esc(v) : '<span style="color:var(--text3)">—</span>';
          return `<tr style="border-bottom:1px solid var(--border)">
            <td style="${TD}">${badge}</td>
            <td style="${TD};font-family:var(--font-mono)">${esc(d.contrato_venda || '—')}</td>
            <td style="${TD};color:var(--text2)">${txt(d.material)}</td>
            <td style="${TDR};font-weight:500">${fmtNum(d.volume)}</td>
            <td style="${TDR};color:var(--text2)">${fmtNum(d.lancamentos)}</td>
            <td style="${TD}">${txt(d.cliente)}</td>
            <td style="${TD}">${txt(d.centro)}</td>
            <td style="${TD}">${txt(d.jur)}</td>
            <td style="${TD}">${txt(d.fazenda)}</td>
          </tr>`;
        }).join('')}
      </tbody>
    </table>`;
}

// ── Helpers ────────────────────────────────────────────────────────────────────
function _valStr(r, key) { const v = r[key]; return (v === null || v === undefined || v === '') ? '(vazio)' : String(v); }

function _fmtCell(c, r) {
  const v = r[c.key];
  switch (c.fmt) {
    case 'num':  return fmtNum(v);
    case 'rs':   return fmtValorOuTraco(v);
    case 'data': return fmtData(v);
    default:     return esc(v ?? '—');
  }
}

function _met(label, value) {
  return `<div class="metric" style="min-width:130px"><div class="metric-label">${label}</div><div class="metric-value" style="font-size:15px">${value}</div></div>`;
}
