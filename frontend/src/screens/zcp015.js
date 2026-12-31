import { api }  from '../api.js';
import { toast } from '../app.js';
import { esc, fmtNum, fmtDataHora, fmtBytes } from '../lib/formatar.js';

const HOJE      = new Date();
const ANO_ATUAL = HOJE.getFullYear();
const MES_ATUAL = HOJE.getMonth() + 1;

// Caminho de onde o ZCP015 costuma ser exportado do SAP. Editável na tela e
// guardado em localStorage: é um caminho de disco, vale por máquina, não por
// usuário — por isso não vai pro banco.
const CAMINHO_PADRAO_ZCP = 'C:\\Temp\\ZCP015.xlsx';
const LS_CAMINHO_ZCP     = 'zcp015:caminhoImport';

export async function renderZCP015() {
  const root = document.getElementById('screen-root');
  root.innerHTML = `
    <div class="topbar"><h2>ZCP015 — Romaneios de Entrada</h2></div>
    <div class="content">

      <div class="card" style="margin-bottom:12px">
        <div class="card-title">Importar arquivo</div>
        <p style="font-size:13px;color:var(--text2);margin-bottom:14px;line-height:1.6">
          Exporte o relatório <strong>ZCP015</strong> do SAP em formato <strong>.xlsx</strong>
          e importe abaixo. Romaneios existentes são atualizados pelo <em>Nº Romaneio</em>;
          novos registros são inseridos.
        </p>
        <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:6px">
          <span style="font-size:12px;font-weight:500;color:var(--text2);white-space:nowrap">Caminho do arquivo:</span>
          <input type="text" id="caminho-zcp" spellcheck="false" autocomplete="off"
            placeholder="${CAMINHO_PADRAO_ZCP}"
            style="height:28px;font-size:12px;flex:1;min-width:240px" />
          <button class="btn btn-primary btn-sm" id="btn-importar-caminho-zcp">Importar deste caminho</button>
        </div>
        <p style="font-size:11px;color:var(--text3);margin-bottom:14px">
          Editável — o caminho fica salvo nesta máquina para os próximos imports.
          Ou use a área abaixo para enviar o arquivo manualmente.
        </p>

        <div class="drop-zone" id="drop-zcp">
          <svg width="40" height="40" viewBox="0 0 40 40" fill="none" style="margin:0 auto 12px;display:block">
            <rect width="40" height="40" rx="8" fill="var(--bg2)"/>
            <path d="M20 8v16M13 17l7-7 7 7M10 28h20" stroke="var(--text2)" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>
          </svg>
          <p style="font-weight:500;margin-bottom:4px">Arraste o ZCP015.xlsx aqui</p>
          <p class="text-muted" style="font-size:12px;margin-bottom:12px">ou clique para selecionar</p>
          <button class="btn" id="btn-sel-zcp" data-readonly-ok>Selecionar arquivo</button>
          <input type="file" id="file-zcp" accept=".xlsx" style="display:none" />
        </div>
        <div id="file-info-zcp" style="display:none;margin-top:12px;padding:10px 14px;background:var(--bg2);border-radius:var(--radius);font-size:12px">
          <div style="display:flex;align-items:center;gap:10px">
            <div style="flex:1">
              <span id="file-name-zcp" style="font-weight:500"></span>
              <span id="file-size-zcp" class="text-muted" style="margin-left:8px"></span>
            </div>
            <button class="btn btn-primary btn-sm" id="btn-importar-zcp">Importar</button>
          </div>
        </div>
        <div id="zcp-progress-wrap" style="display:none;margin-top:12px">
          <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:4px">
            <span id="zcp-progress-txt" style="font-size:11px;color:var(--text2)">Preparando...</span>
          </div>
          <div style="background:var(--bg2);border-radius:4px;height:8px;overflow:hidden">
            <div id="zcp-progress-bar" style="background:var(--blue);height:100%;width:0%;transition:width .3s ease"></div>
          </div>
        </div>
      </div>

      <div class="card" id="card-resultado-zcp" style="display:none;margin-bottom:12px">
        <div class="card-title">Resultado da importação</div>
        <div id="metricas-zcp" class="metric-row" style="grid-template-columns:repeat(4,minmax(0,1fr));margin-bottom:12px"></div>
        <div id="log-zcp" class="log-box"></div>
      </div>

      <div class="card">
        <div class="card-title">Banco de dados</div>
        <div id="stats-zcp" class="metric-row" style="grid-template-columns:repeat(4,minmax(0,1fr));margin-bottom:16px">
          <div class="loading" style="grid-column:1/-1">Carregando...</div>
        </div>
        <span style="font-size:12px;font-weight:500;color:var(--text2)">Histórico de importações</span>

        <!-- Remover por exercício/período (pela Dt. Pesagem Inicial) -->
        <div style="margin-top:14px;padding-top:12px;border-top:1px solid var(--border)">
          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:6px">
            <span style="font-size:12px;font-weight:500;color:var(--text2)">Remover por exercício/período (Dt. Pesagem Inicial):</span>
            <select id="rm-exercicio-zcp" style="height:28px;font-size:12px;min-width:130px">
              <option value="">Todos os exercícios</option>
            </select>
            <select id="rm-periodo-zcp" style="height:28px;font-size:12px;min-width:120px">
              <option value="">Todos os períodos</option>
              ${Array.from({length:12},(_,i)=>`<option value="${i+1}"${i+1===MES_ATUAL?' selected':''}>${String(i+1).padStart(2,'0')}</option>`).join('')}
            </select>
            <button class="btn btn-sm" id="btn-verificar-mes-zcp" data-readonly-ok
              style="color:var(--red);border-color:var(--red)">
              Remover
            </button>
          </div>
          <p style="font-size:11px;color:var(--text3);margin-bottom:6px">
            Com os dois campos em &laquo;Todos&raquo;, remove a base ZCP015 inteira.
          </p>

          <div id="confirm-remover-mes-zcp" style="display:none;padding:10px 14px;background:var(--bg2);
               border-radius:var(--radius);border:1px solid var(--red);font-size:12px">
            <p id="rm-mes-msg-zcp" style="margin-bottom:6px;font-weight:500;color:var(--red)"></p>
            <p id="rm-mes-aviso-zcp" style="margin-bottom:10px;color:var(--text2)">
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
              <button class="btn btn-sm btn-danger" id="btn-confirmar-mes-zcp">Sim, remover</button>
              <button class="btn btn-sm" id="btn-cancelar-mes-zcp" data-readonly-ok>Cancelar</button>
            </div>
          </div>
        </div>

        <!-- Remover por período (pela Dt. Pesagem Inicial) -->
        <div style="margin-top:14px;padding-top:12px;border-top:1px solid var(--border)">
          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:6px">
            <span style="font-size:12px;font-weight:500;color:var(--text2)">Remover por período (Dt. Pesagem Inicial):</span>
            <label style="font-size:12px;color:var(--text2)">De</label>
            <input type="date" id="rm-periodo-inicio-zcp" style="height:28px;font-size:12px" />
            <label style="font-size:12px;color:var(--text2)">até</label>
            <input type="date" id="rm-periodo-fim-zcp" style="height:28px;font-size:12px" />
            <button class="btn btn-sm" id="btn-verificar-periodo-zcp" data-readonly-ok
              style="color:var(--red);border-color:var(--red)">
              Remover
            </button>
          </div>

          <div id="confirm-remover-periodo-zcp" style="display:none;padding:10px 14px;background:var(--bg2);
               border-radius:var(--radius);border:1px solid var(--red);font-size:12px">
            <p id="rm-periodo-msg-zcp" style="margin-bottom:6px;font-weight:500;color:var(--red)"></p>
            <p style="margin-bottom:10px;color:var(--text2)">
              Esta ação é irreversível. Os dados só poderão ser recuperados via nova importação.
            </p>
            <div style="display:flex;gap:8px">
              <button class="btn btn-sm btn-danger" id="btn-confirmar-periodo-zcp">Sim, remover</button>
              <button class="btn btn-sm" id="btn-cancelar-periodo-zcp" data-readonly-ok>Cancelar</button>
            </div>
          </div>
        </div>

        <!-- Remover por pedido(s) -->
        <div style="margin-top:14px;padding-top:12px;border-top:1px solid var(--border)">
          <div style="display:flex;align-items:flex-start;gap:8px;flex-wrap:wrap;margin-bottom:6px">
            <span style="font-size:12px;font-weight:500;color:var(--text2);padding-top:6px">Remover por pedido(s):</span>
            <textarea id="rm-pedidos-zcp" rows="2" spellcheck="false"
              placeholder="4700025607, 4700027315 — ou cole uma coluna do Excel"
              style="font-size:12px;min-width:320px;flex:1;max-width:520px;resize:vertical;padding:4px 8px"></textarea>
            <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap">
              <label style="font-size:12px;color:var(--text2)">De</label>
              <input type="date" id="rm-pedidos-inicio-zcp" style="height:28px;font-size:12px" />
              <label style="font-size:12px;color:var(--text2)">até</label>
              <input type="date" id="rm-pedidos-fim-zcp" style="height:28px;font-size:12px" />
              <button class="btn btn-sm" id="btn-verificar-pedidos-zcp" data-readonly-ok
                style="color:var(--red);border-color:var(--red)">
                Remover
              </button>
            </div>
          </div>
          <p style="font-size:11px;color:var(--text3);margin-bottom:6px">
            Remove os lançamentos dos pedidos informados (coluna Contrato/Pedido). Período opcional,
            pela Dt. Pesagem Inicial — em branco, remove de qualquer data.
          </p>

          <div id="confirm-remover-pedidos-zcp" style="display:none;padding:10px 14px;background:var(--bg2);
               border-radius:var(--radius);border:1px solid var(--red);font-size:12px">
            <p id="rm-pedidos-msg-zcp" style="margin-bottom:6px;font-weight:500;color:var(--red)"></p>
            <div id="rm-pedidos-lista-zcp" style="margin-bottom:8px"></div>
            <p style="margin-bottom:10px;color:var(--text2)">
              Esta ação é irreversível. Os dados só poderão ser recuperados via nova importação.
            </p>
            <div style="display:flex;gap:8px">
              <button class="btn btn-sm btn-danger" id="btn-confirmar-pedidos-zcp">Sim, remover</button>
              <button class="btn btn-sm" id="btn-cancelar-pedidos-zcp" data-readonly-ok>Cancelar</button>
            </div>
          </div>
        </div>

        <div class="table-wrap" id="tabela-hist-zcp" style="margin-top:8px">
          <div class="loading">Carregando...</div>
        </div>
      </div>

      <!-- Pedidos — Situação no Sistema -->
      <div class="card" style="margin-top:12px" data-readonly-ok>
        <div style="display:flex;align-items:center;gap:10px;margin-bottom:8px;flex-wrap:wrap">
          <div class="card-title" style="margin:0">Pedidos — Situação no Sistema</div>
          <div style="display:flex;gap:4px;margin-left:auto" id="pn-filtros">
            <button id="pn-fil-todos" class="btn btn-sm btn-primary" onclick="window._pnFiltrar('todos')">Todos</button>
            <button id="pn-fil-cad"   class="btn btn-sm"             onclick="window._pnFiltrar('cadastrados')">Cadastrados</button>
            <button id="pn-fil-nao"   class="btn btn-sm"             onclick="window._pnFiltrar('nao')">Não cadastrados</button>
          </div>
        </div>
        <div style="display:flex;align-items:center;gap:8px;margin-bottom:12px;flex-wrap:wrap">
          <span style="font-size:12px;color:var(--text2)">Exercício</span>
          <select id="pn-exercicio" style="height:28px;font-size:12px;width:90px">
            <option value="">Todos</option>
          </select>
          <span style="font-size:12px;color:var(--text2)">Período</span>
          <select id="pn-periodo" style="height:28px;font-size:12px;width:90px">
            <option value="">Todos</option>
            ${Array.from({length:12},(_,i)=>`<option value="${i+1}">${String(i+1).padStart(2,'0')}</option>`).join('')}
          </select>
          <span style="font-size:12px;color:var(--text2)">Filial</span>
          <select id="pn-filial" style="height:28px;font-size:12px;min-width:110px">
            <option value="">Todas</option>
          </select>
          <span style="font-size:12px;color:var(--text2)">Fornecedor</span>
          <select id="pn-fornecedor" style="height:28px;font-size:12px;min-width:140px">
            <option value="">Todos</option>
          </select>
          <span style="font-size:12px;color:var(--text2)">Material</span>
          <select id="pn-material" style="height:28px;font-size:12px;min-width:140px">
            <option value="">Todos</option>
          </select>
          <button class="btn btn-sm btn-primary" onclick="window._pnBuscar()">Buscar</button>
          <button class="btn btn-sm" onclick="window._pnLimpar()">Limpar</button>
        </div>
        <div id="pn-metricas" class="metric-row"
          style="grid-template-columns:repeat(3,minmax(0,1fr));margin-bottom:14px">
          <div class="loading" style="grid-column:1/-1">Carregando...</div>
        </div>
        <div id="pn-tabela-wrap" style="overflow-x:auto;overflow-y:auto;max-height:400px">
          <div class="loading">Carregando...</div>
        </div>
      </div>

    </div>`;

  document.getElementById('btn-sel-zcp').onclick = () => document.getElementById('file-zcp').click();
  document.getElementById('file-zcp').onchange   = e => e.target.files[0] && _selecionarArquivo(e.target.files[0]);
  const drop = document.getElementById('drop-zcp');
  drop.ondragover  = e => { e.preventDefault(); drop.classList.add('over'); };
  drop.ondragleave = ()  => drop.classList.remove('over');
  drop.ondrop      = e  => { e.preventDefault(); drop.classList.remove('over'); e.dataTransfer.files[0] && _selecionarArquivo(e.dataTransfer.files[0]); };

  _ligarCaminhoImport();
  _ligarRemoverPorMes();
  _ligarRemoverPorPeriodo();
  _ligarRemoverPorPedidos();
  await Promise.all([
    _carregarHistorico(),
    _pnCarregar(),
  ]);
}

// ── Remover por exercício/período (Dt. Pesagem Inicial) ─────────────────────────
// Os dois selects são opcionais e se combinam: exercício+período apaga um mês,
// só exercício apaga o ano inteiro, só período apaga aquele mês em todos os
// anos, e nenhum dos dois apaga a base inteira — o backend trata filtro ausente
// como "sem recorte" (ver core/views/romaneios.py::_zcp015_filtrar).
const MESES_ABREV = ['Jan','Fev','Mar','Abr','Mai','Jun','Jul','Ago','Set','Out','Nov','Dez'];

// Frase exigida antes de apagar a base inteira — os selects nascem em "Todos",
// então sem isso um duplo clique distraído levaria tudo.
const FRASE_REMOVER_TUDO = 'REMOVER TUDO';

function _rotuloEscopoZcp(ex, pe) {
  if (ex && pe) return `${MESES_ABREV[parseInt(pe) - 1]}/${ex}`;
  if (ex)       return `o exercício ${ex} inteiro`;
  if (pe)       return `${MESES_ABREV[parseInt(pe) - 1]} de todos os exercícios`;
  return 'TODA a base ZCP015';
}

function _rmMesParams(ex, pe) {
  const params = {};
  if (ex) params.exercicio = ex;
  if (pe) params.periodo   = pe;
  return params;
}

function _ligarRemoverPorMes() {
  document.getElementById('btn-verificar-mes-zcp').onclick = async () => {
    const ex   = document.getElementById('rm-exercicio-zcp').value;
    const pe   = document.getElementById('rm-periodo-zcp').value;
    const tudo = !ex && !pe;

    const btn = document.getElementById('btn-verificar-mes-zcp');
    btn.disabled = true; btn.textContent = 'Verificando...';
    try {
      const data  = await api.romaneios.zcp015Contagem(_rmMesParams(ex, pe));
      const total = data.total;
      const label = _rotuloEscopoZcp(ex, pe);
      document.getElementById('rm-mes-msg-zcp').textContent =
        total > 0
          ? `${fmtNum(total)} lançamento(s) encontrados para ${label}.`
          : `Nenhum lançamento encontrado para ${label}.`;
      document.getElementById('rm-mes-aviso-zcp').textContent = tudo
        ? 'Isto esvazia a tabela do ZCP015, inclusive lançamentos sem Dt. Pesagem Inicial. '
          + 'Esta ação é irreversível — os dados só poderão ser recuperados via nova importação.'
        : 'Esta ação é irreversível. Os dados só poderão ser recuperados via nova importação.';

      const btnConf = document.getElementById('btn-confirmar-mes-zcp');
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

      document.getElementById('confirm-remover-mes-zcp').style.display = '';
      if (exigeFrase) inputTudo.focus();
    } catch (e) {
      toast(e.message, 'error');
    } finally {
      btn.disabled = false; btn.textContent = 'Remover';
    }
  };

  document.getElementById('btn-cancelar-mes-zcp').onclick = () => {
    document.getElementById('confirm-remover-mes-zcp').style.display = 'none';
    document.getElementById('rm-mes-tudo-input').value = '';
  };

  document.getElementById('btn-confirmar-mes-zcp').onclick = async () => {
    const btn = document.getElementById('btn-confirmar-mes-zcp');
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
      const res = await api.romaneios.zcp015Limpar(_rmMesParams(ex, pe));
      document.getElementById('confirm-remover-mes-zcp').style.display = 'none';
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

// ── Remover por período (Dt. Pesagem Inicial) ───────────────────────────────────
function _fmtDataBR(iso) {
  if (!iso) return '';
  const [y, m, d] = iso.split('-');
  return `${d}/${m}/${y}`;
}

function _ligarRemoverPorPeriodo() {
  document.getElementById('btn-verificar-periodo-zcp').onclick = async () => {
    const ini = document.getElementById('rm-periodo-inicio-zcp').value;
    const fim = document.getElementById('rm-periodo-fim-zcp').value;
    if (!ini || !fim) { toast('Selecione as datas de início e fim.', 'error'); return; }
    if (fim < ini) { toast('Data fim deve ser posterior à data início.', 'error'); return; }

    const btn = document.getElementById('btn-verificar-periodo-zcp');
    btn.disabled = true; btn.textContent = 'Verificando...';
    try {
      const data  = await api.romaneios.zcp015Contagem({ data_inicio: ini, data_fim: fim });
      const total = data.total;
      const label = `${_fmtDataBR(ini)} até ${_fmtDataBR(fim)}`;
      document.getElementById('rm-periodo-msg-zcp').textContent =
        total > 0
          ? `${fmtNum(total)} lançamento(s) encontrados de ${label}.`
          : `Nenhum lançamento encontrado de ${label}.`;
      document.getElementById('confirm-remover-periodo-zcp').style.display = '';
      const btnConf = document.getElementById('btn-confirmar-periodo-zcp');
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

  document.getElementById('btn-cancelar-periodo-zcp').onclick = () => {
    document.getElementById('confirm-remover-periodo-zcp').style.display = 'none';
  };

  document.getElementById('btn-confirmar-periodo-zcp').onclick = async () => {
    const btn = document.getElementById('btn-confirmar-periodo-zcp');
    const ini = btn.dataset.dataInicio;
    const fim = btn.dataset.dataFim;
    const lbl = btn.dataset.label;
    btn.disabled = true; btn.textContent = 'Removendo...';
    try {
      const res = await api.romaneios.zcp015Limpar({ data_inicio: ini, data_fim: fim });
      document.getElementById('confirm-remover-periodo-zcp').style.display = 'none';
      toast(`${fmtNum(res.removidos)} lançamento(s) de ${lbl} removidos.`);
      await _carregarHistorico();
    } catch (e) {
      toast(e.message, 'error');
    } finally {
      btn.disabled = false; btn.textContent = 'Sim, remover';
    }
  };
}

// ── Remover por pedido(s) ────────────────────────────────────────────────────
// Aceita vírgula, ponto e vírgula, espaço ou quebra de linha (colar coluna do
// Excel). O backend normaliza do mesmo jeito (romaneios.py::
// _zcp015_pedidos_do_request) e recusa a limpeza se nenhum número for válido —
// nunca vira "sem filtro".
function _pedidosDoTexto(txt) {
  const vistos = new Set();
  for (const p of String(txt || '').split(/[\s,;]+/)) {
    const n = p.trim().replace(/\.0+$/, '');
    if (/^\d+$/.test(n)) vistos.add(String(Number(n)));
  }
  return [...vistos];
}

function _ligarRemoverPorPedidos() {
  const caixa = document.getElementById('confirm-remover-pedidos-zcp');
  const btnConf = document.getElementById('btn-confirmar-pedidos-zcp');

  document.getElementById('btn-verificar-pedidos-zcp').onclick = async () => {
    const pedidos = _pedidosDoTexto(document.getElementById('rm-pedidos-zcp').value);
    if (!pedidos.length) { toast('Informe ao menos um número de pedido.', 'error'); return; }
    // Período opcional: pode informar só um dos lados (a partir de / até).
    const ini = document.getElementById('rm-pedidos-inicio-zcp').value;
    const fim = document.getElementById('rm-pedidos-fim-zcp').value;
    if (ini && fim && fim < ini) { toast('Data fim deve ser posterior à data início.', 'error'); return; }
    const periodo = {};
    if (ini) periodo.data_inicio = ini;
    if (fim) periodo.data_fim    = fim;
    const lblPeriodo = ini && fim ? ` de ${_fmtDataBR(ini)} até ${_fmtDataBR(fim)}`
                     : ini ? ` a partir de ${_fmtDataBR(ini)}`
                     : fim ? ` até ${_fmtDataBR(fim)}` : '';

    const btn = document.getElementById('btn-verificar-pedidos-zcp');
    btn.disabled = true; btn.textContent = 'Verificando...';
    try {
      const data = await api.romaneios.zcp015Contagem({ pedidos: pedidos.join(','), ...periodo });
      const qtdPed = data.por_pedido.length;
      document.getElementById('rm-pedidos-msg-zcp').textContent = data.total > 0
        ? `${fmtNum(data.total)} lançamento(s) encontrados em ${qtdPed} pedido(s)${lblPeriodo}.`
        : `Nenhum lançamento encontrado para os pedidos informados${lblPeriodo}.`;
      const linhas = data.por_pedido.map(p =>
        `<tr><td style="padding:2px 10px 2px 0">${esc(p.pedido)}</td>`
        + `<td style="padding:2px 10px 2px 0;color:var(--text2)">${esc(p.fornecedor)}</td>`
        + `<td style="padding:2px 10px 2px 0;text-align:right">${fmtNum(p.linhas)} linha(s)</td>`
        + `<td style="padding:2px 0;text-align:right">${fmtNum(p.volume)} m³</td></tr>`).join('');
      document.getElementById('rm-pedidos-lista-zcp').innerHTML =
        (linhas ? `<table style="font-size:12px;border-collapse:collapse">${linhas}</table>` : '')
        + (data.nao_encontrados.length
            ? `<p style="margin-top:6px;color:var(--text2)">Sem lançamentos${esc(lblPeriodo)}: ${data.nao_encontrados.map(esc).join(', ')}</p>`
            : '');
      btnConf.disabled = data.total === 0;
      btnConf.dataset.pedidos    = data.por_pedido.map(p => p.pedido).join(',');
      btnConf.dataset.dataInicio = ini;
      btnConf.dataset.dataFim    = fim;
      caixa.style.display = '';
    } catch (e) {
      toast(e.message, 'error');
    } finally {
      btn.disabled = false; btn.textContent = 'Remover';
    }
  };

  document.getElementById('btn-cancelar-pedidos-zcp').onclick = () => {
    caixa.style.display = 'none';
  };

  btnConf.onclick = async () => {
    // Só os pedidos que a verificação encontrou — o que foi mostrado na
    // confirmação é exatamente o que sai.
    // Mesmo período da verificação, guardado no botão: mexer nas datas depois
    // de verificar não muda o que sai.
    const pedidos = btnConf.dataset.pedidos;
    if (!pedidos) return;
    const params = { pedidos };
    if (btnConf.dataset.dataInicio) params.data_inicio = btnConf.dataset.dataInicio;
    if (btnConf.dataset.dataFim)    params.data_fim    = btnConf.dataset.dataFim;
    btnConf.disabled = true; btnConf.textContent = 'Removendo...';
    try {
      const res = await api.romaneios.zcp015Limpar(params);
      caixa.style.display = 'none';
      document.getElementById('rm-pedidos-zcp').value = '';
      toast(`${fmtNum(res.removidos)} lançamento(s) removidos de ${pedidos.split(',').length} pedido(s).`);
      await Promise.all([_carregarHistorico(), _pnCarregar()]);
    } catch (e) {
      toast(e.message, 'error');
    } finally {
      btnConf.disabled = false; btnConf.textContent = 'Sim, remover';
    }
  };
}

// Caminho salvo x padrao: um campo vazio não "apaga" a preferência, só volta
// pro padrão na próxima abertura da tela.
function _ligarCaminhoImport() {
  const inp = document.getElementById('caminho-zcp');
  let salvo = null;
  try { salvo = localStorage.getItem(LS_CAMINHO_ZCP); } catch (e) { /* storage indisponível */ }
  inp.value = salvo || CAMINHO_PADRAO_ZCP;

  inp.onchange = () => {
    const v = inp.value.trim();
    try {
      if (v) localStorage.setItem(LS_CAMINHO_ZCP, v);
      else   localStorage.removeItem(LS_CAMINHO_ZCP);
    } catch (e) { /* só não persiste entre sessões */ }
  };

  document.getElementById('btn-importar-caminho-zcp').onclick = () => {
    const v = inp.value.trim();
    if (!v) { toast('Informe o caminho do arquivo .xlsx', 'error'); return; }
    inp.onchange();                       // grava antes de importar
    _executarImport(v);
  };
}

let _arquivoSelecionado = null;

function _selecionarArquivo(arquivo) {
  if (!arquivo.name.endsWith('.xlsx')) { toast('O arquivo deve estar no formato .xlsx', 'error'); return; }
  _arquivoSelecionado = arquivo;
  document.getElementById('file-name-zcp').textContent = arquivo.name;
  document.getElementById('file-size-zcp').textContent = fmtBytes(arquivo.size);
  document.getElementById('file-info-zcp').style.display = '';
  document.getElementById('card-resultado-zcp').style.display = 'none';
  document.getElementById('btn-importar-zcp').onclick = _executarImport;
}

let _pollTimer = null;

function _iniciarProgress() {
  const wrap = document.getElementById('zcp-progress-wrap');
  if (wrap) wrap.style.display = '';
  _atualizarProgress(0, 'Preparando...');
  _pollTimer = setInterval(async () => {
    try {
      const p = await api.romaneios.zcp015Progresso();
      const faseLabel = { lendo: 'Lendo arquivo...', normalizando: 'Normalizando...', verificando: 'Verificando registros...', gravando: 'Gravando no banco...', concluido: 'Concluído' }[p.fase] || p.fase;
      _atualizarProgress(p.pct, `${faseLabel} ${p.pct > 0 ? p.pct.toFixed(0) + '%' : ''}`);
      if (p.fase === 'concluido' || p.fase === 'erro') _pararProgress();
    } catch (_) {}
  }, 500);
}

function _pararProgress() {
  if (_pollTimer) { clearInterval(_pollTimer); _pollTimer = null; }
}

function _atualizarProgress(pct, label) {
  const bar  = document.getElementById('zcp-progress-bar');
  const txt  = document.getElementById('zcp-progress-txt');
  if (bar) bar.style.width = pct + '%';
  if (txt) txt.textContent = label;
}

// Recebe o caminho no disco (botão "Importar deste caminho") ou nada — nesse
// caso vale o arquivo já selecionado. Como também é usada direto como onclick,
// o argumento pode chegar como Event: só string conta.
async function _executarImport(origem) {
  const caminho = typeof origem === 'string' ? origem : null;
  if (!caminho && !_arquivoSelecionado) return;
  const btn = document.getElementById(caminho ? 'btn-importar-caminho-zcp' : 'btn-importar-zcp');
  const rotulo = btn.textContent;
  btn.disabled = true; btn.textContent = 'Importando...';
  _iniciarProgress();
  try {
    const r = caminho
      ? await api.romaneios.importarZCP015DeCaminho(caminho)
      : await api.romaneios.importarZCP015(_arquivoSelecionado);
    _pararProgress();
    _atualizarProgress(100, 'Concluído');
    document.getElementById('card-resultado-zcp').style.display = '';
    document.getElementById('metricas-zcp').innerHTML = `
      <div class="metric"><div class="metric-label">Total lidas</div><div class="metric-value">${fmtNum(r.total_lidas)}</div></div>
      <div class="metric"><div class="metric-label">Inseridas</div><div class="metric-value" style="color:var(--green)">${fmtNum(r.inseridas)}</div></div>
      <div class="metric"><div class="metric-label">Atualizadas</div><div class="metric-value" style="color:var(--blue)">${fmtNum(r.atualizadas)}</div></div>
      <div class="metric"><div class="metric-label">Ignoradas</div><div class="metric-value" style="color:${r.ignoradas > 0 ? 'var(--amber)' : 'var(--text3)'}">${fmtNum(r.ignoradas)}</div></div>`;
    document.getElementById('log-zcp').innerHTML = [
      `<span class="log-ok">✓</span> Arquivo lido: ${fmtNum(r.total_lidas)} linhas`,
      `<span class="log-ok">✓</span> Inseridas: ${fmtNum(r.inseridas)}`,
      `<span class="log-ok">✓</span> Atualizadas: ${fmtNum(r.atualizadas)}`,
      `<span class="log-ok">✓</span> Concluído em ${r.duracao_segundos}s`,
      ...(r.avisos || []).map(a => `<span class="log-warn">⚠</span> ${esc(a)}`),
    ].join('<br>');
    toast(`ZCP015: ${fmtNum(r.inseridas)} novos, ${fmtNum(r.atualizadas)} atualizados.`);
    await _carregarHistorico();
  } catch (e) {
    _pararProgress();
    _atualizarProgress(0, 'Erro na importação');
    toast(e.message, 'error');
  } finally {
    btn.disabled = false; btn.textContent = rotulo;
  }
}

async function _carregarHistorico() {
  try {
    const h = await api.romaneios.zcp015Historico();
    document.getElementById('stats-zcp').innerHTML = `
      <div class="metric"><div class="metric-label">Total de lançamentos</div><div class="metric-value">${fmtNum(h.total_registros)}</div></div>
      <div class="metric"><div class="metric-label">Último import</div><div class="metric-value" style="font-size:14px">${h.ultimo_import ? fmtDataHora(h.ultimo_import) : '—'}</div></div>
      <div class="metric"><div class="metric-label">Exercício mín.</div><div class="metric-value">${h.exercicio_min || '—'}</div></div>
      <div class="metric"><div class="metric-label">Exercício máx.</div><div class="metric-value">${h.exercicio_max || '—'}</div></div>`;

    // Popula exercício no select "remover por mês" e no filtro de pedidos
    if (h.exercicio_min && h.exercicio_max) {
      let anos = '';
      for (let y = h.exercicio_max; y >= h.exercicio_min; y--) anos += `<option value="${y}">${y}</option>`;
      const rmSel = document.getElementById('rm-exercicio-zcp');
      if (rmSel) {
        rmSel.innerHTML = '<option value="">Todos os exercícios</option>' + anos;
        // Padrão: exercício atual, quando existir na base
        if (rmSel.querySelector(`option[value="${ANO_ATUAL}"]`)) rmSel.value = String(ANO_ATUAL);
      }
      const pnSel = document.getElementById('pn-exercicio');
      if (pnSel) pnSel.innerHTML = '<option value="">Todos</option>' + anos;
    }

    const tabela = document.getElementById('tabela-hist-zcp');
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
    document.getElementById('stats-zcp').innerHTML = `<div class="empty-state text-muted">${e.message}</div>`;
  }
}

// ── Pedidos — Situação no Sistema ────────────────────────────────────────────
// Pedidos (contrato_compra) únicos do ZCP015, cruzados com PedidoFilho —
// mesmo padrão da análise "Contratos de Venda" do ZSD033N, adaptado pra
// Pedidos de compra (ver core/views/analises.py::zcp015_pedidos_nao_cadastrados).
let _pnDados  = [];
let _pnFiltro = 'todos';

function _pnParamsFiltro() {
  const v = id => document.getElementById(id)?.value || '';
  const params = {};
  if (v('pn-exercicio'))  params.exercicio  = v('pn-exercicio');
  if (v('pn-periodo'))    params.periodo    = v('pn-periodo');
  if (v('pn-filial'))     params.filial     = v('pn-filial');
  if (v('pn-fornecedor')) params.fornecedor = v('pn-fornecedor');
  if (v('pn-material'))   params.material   = v('pn-material');
  return params;
}

async function _pnCarregar() {
  const wrap = document.getElementById('pn-tabela-wrap');
  if (wrap) wrap.innerHTML = '<div class="loading">Carregando...</div>';
  try {
    _pnDados = await api.analises.zcp015PedidosNaoCadastrados(_pnParamsFiltro());
    // não cadastrados primeiro, depois por pedido
    _pnDados.sort((a, b) => {
      if (a.cadastrado !== b.cadastrado) return a.cadastrado ? 1 : -1;
      return (a.pedido || '').localeCompare(b.pedido || '');
    });
    _pnPopularSelects();
    _renderPedidosNaoCadastrados();
  } catch (e) {
    if (wrap) wrap.innerHTML = `<div class="empty-state text-muted">Erro: ${esc(e.message)}</div>`;
  }
}

window._pnBuscar = () => _pnCarregar();

function _pnPopularSelects() {
  const preencher = (id, vals) => {
    const el = document.getElementById(id);
    if (!el) return;
    const cur = el.value;
    el.innerHTML = '<option value="">Todos</option>'
      + vals.map(v => `<option value="${esc(v)}"${v === cur ? ' selected' : ''}>${esc(v)}</option>`).join('');
  };
  preencher('pn-filial',     [...new Set(_pnDados.map(d => d.filial).filter(Boolean))].sort());
  preencher('pn-fornecedor', [...new Set(_pnDados.map(d => d.fornecedor).filter(Boolean))].sort());
  preencher('pn-material',   [...new Set(_pnDados.map(d => d.material).filter(Boolean))].sort());
}

window._pnLimpar = () => {
  ['pn-exercicio','pn-periodo','pn-filial','pn-fornecedor','pn-material'].forEach(id => {
    const el = document.getElementById(id); if (el) el.value = '';
  });
  _pnCarregar();
};

window._pnFiltrar = (filtro) => {
  _pnFiltro = filtro;
  ['todos','cad','nao'].forEach(f => {
    const btn = document.getElementById(`pn-fil-${f}`);
    if (!btn) return;
    const ativo = (f === 'todos' && filtro === 'todos') ||
                  (f === 'cad'   && filtro === 'cadastrados') ||
                  (f === 'nao'   && filtro === 'nao');
    btn.className = ativo ? 'btn btn-sm btn-primary' : 'btn btn-sm';
  });
  _renderPedidosNaoCadastrados();
};

function _renderPedidosNaoCadastrados() {
  const total = _pnDados.length;
  const ncad  = _pnDados.filter(d => d.cadastrado).length;
  const nnao  = total - ncad;

  const metrEl = document.getElementById('pn-metricas');
  if (metrEl) metrEl.innerHTML = `
    <div class="metric"><div class="metric-label">Total de pedidos</div><div class="metric-value">${fmtNum(total)}</div></div>
    <div class="metric" style="border-left:3px solid var(--green);padding-left:10px">
      <div class="metric-label">Cadastrados</div>
      <div class="metric-value" style="color:var(--green)">${fmtNum(ncad)}</div>
    </div>
    <div class="metric" style="border-left:3px solid var(--red);padding-left:10px">
      <div class="metric-label">Não cadastrados</div>
      <div class="metric-value" style="color:var(--red)">${fmtNum(nnao)}</div>
    </div>`;

  const vis = _pnFiltro === 'cadastrados' ? _pnDados.filter(d => d.cadastrado)
            : _pnFiltro === 'nao'         ? _pnDados.filter(d => !d.cadastrado)
            : _pnDados;

  const wrap = document.getElementById('pn-tabela-wrap');
  if (!wrap) return;
  if (!vis.length) {
    wrap.innerHTML = '<div class="empty-state text-muted">Nenhum registro.</div>';
    return;
  }

  const TH  = 'padding:5px 10px;font-size:11px;font-weight:500;color:var(--text2);white-space:nowrap;border-bottom:2px solid var(--border);text-align:left';
  const THR = TH + ';text-align:right';
  const TD  = 'padding:4px 10px;font-size:12px;border-bottom:1px solid var(--border);white-space:nowrap';
  const TDR = TD + ';text-align:right';
  const txt = v => v ? esc(v) : '<span style="color:var(--text3)">—</span>';

  wrap.innerHTML = `
    <table style="width:100%;border-collapse:collapse;min-width:800px">
      <thead style="position:sticky;top:0;z-index:2;background:var(--bg)">
        <tr>
          <th style="${TH}">Status</th>
          <th style="${TH}">Pedido</th>
          <th style="${TH}">Material</th>
          <th style="${THR}">Volume (m³)</th>
          <th style="${THR}">Lançamentos</th>
          <th style="${TH}">Fornecedor</th>
          <th style="${TH}">Filial</th>
          <th style="${TH}">JUR</th>
          <th style="${TH}">Fazenda</th>
        </tr>
      </thead>
      <tbody>
        ${vis.map(d => {
          const badge = d.cadastrado
            ? `<span class="badge badge-green" style="font-size:10px">Cadastrado</span>`
            : `<span class="badge" style="font-size:10px;background:var(--red-light);color:var(--badge-red-text);border:0.5px solid var(--red)">Não cadastrado</span>`;
          return `<tr style="border-bottom:1px solid var(--border)">
            <td style="${TD}">${badge}</td>
            <td style="${TD};font-family:var(--font-mono)">${esc(d.pedido || '—')}</td>
            <td style="${TD};color:var(--text2)">${txt(d.material)}</td>
            <td style="${TDR};font-weight:500">${fmtNum(d.volume)}</td>
            <td style="${TDR};color:var(--text2)">${fmtNum(d.lancamentos)}</td>
            <td style="${TD}">${txt(d.fornecedor)}</td>
            <td style="${TD}">${txt(d.filial)}</td>
            <td style="${TD}">${txt(d.jur)}</td>
            <td style="${TD}">${txt(d.fazenda)}</td>
          </tr>`;
        }).join('')}
      </tbody>
    </table>`;
}
