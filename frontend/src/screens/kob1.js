import { api } from '../api.js';
import { toast } from '../app.js';
import { esc, fmtNum, fmtRS, fmtDataHora } from '../lib/formatar.js';

export async function renderKob1() {
  const root = document.getElementById('screen-root');
  root.innerHTML = `
    <div class="topbar">
      <h2>Importar KOB1</h2>
    </div>
    <div class="content">

      <div class="card" style="margin-bottom:12px">
        <div class="card-title">Importar arquivo</div>
        <p style="font-size:13px;color:var(--text2);margin-bottom:14px;line-height:1.6">
          Exporte o relatório <strong>KOB1</strong> do SAP em formato <strong>.xlsx</strong>
          e importe abaixo. Ao reimportar, em cada mês do arquivo são
          <strong>substituídas as ordens que vieram nele</strong> — as demais ordens
          daquele mês ficam como estão, então dá para reimportar uma ordem só.
          Não é upsert linha a linha: o KOB1 traz lançamentos de rateio idênticos
          entre si (mesmo documento, item 0, mesmo valor) que nenhuma chave consegue
          distinguir, e um upsert descartaria os repetidos. Para tirar uma ordem que
          não deve mais existir, use <strong>Remover por ordem</strong>, abaixo.
        </p>

        <div class="drop-zone" id="drop-kob1">
          <svg width="40" height="40" viewBox="0 0 40 40" fill="none" style="margin:0 auto 12px;display:block">
            <rect width="40" height="40" rx="8" fill="var(--bg2)"/>
            <path d="M20 8v16M13 17l7-7 7 7M10 28h20" stroke="var(--text2)" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>
          </svg>
          <p style="font-weight:500;margin-bottom:4px">Arraste o arquivo KOB1.xlsx aqui</p>
          <p class="text-muted" style="font-size:12px;margin-bottom:12px">ou clique para selecionar</p>
          <button class="btn" id="btn-sel-kob1" data-readonly-ok>Selecionar arquivo</button>
          <input type="file" id="file-kob1" accept=".xlsx" style="display:none" />
        </div>

        <div id="file-info" style="display:none;margin-top:12px;padding:10px 14px;background:var(--bg2);border-radius:var(--radius);font-size:12px">
          <div style="display:flex;align-items:center;gap:10px">
            <div style="flex:1">
              <span id="file-name" style="font-weight:500"></span>
              <span id="file-size" class="text-muted" style="margin-left:8px"></span>
            </div>
            <button class="btn btn-primary btn-sm" id="btn-importar" style="flex-shrink:0">Importar</button>
          </div>
        </div>
      </div>

      <div class="card" id="card-progresso" style="display:none;margin-bottom:12px">
        <div class="card-title">Processando...</div>
        <div style="height:4px;background:var(--bg2);border-radius:2px;overflow:hidden;margin-bottom:12px">
          <div id="barra-prog" style="height:100%;width:0%;background:var(--blue);border-radius:2px;transition:width .4s"></div>
        </div>
        <div id="status-msg" class="text-muted" style="font-size:12px">Lendo arquivo...</div>
      </div>

      <div class="card" id="card-resultado" style="display:none;margin-bottom:12px">
        <div class="card-title">Resultado da importação</div>
        <div id="metricas-import" class="metric-row" style="grid-template-columns:repeat(4,minmax(0,1fr));margin-bottom:12px"></div>
        <div id="log-import" class="log-box"></div>
      </div>

      <div class="card">
        <div class="card-title">Banco de dados</div>
        <div id="stats-db" class="metric-row" style="grid-template-columns:repeat(4,minmax(0,1fr));margin-bottom:16px">
          <div class="loading" style="grid-column:1/-1">Carregando...</div>
        </div>

        <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:8px">
          <span style="font-size:12px;font-weight:500;color:var(--text2)">Histórico de importações</span>
          <button class="btn btn-sm" id="btn-limpar-kob1"
                  style="color:var(--red);border-color:var(--red)">
            Limpar dados KOB1
          </button>
        </div>

        <div id="confirm-limpar" style="display:none;padding:10px 14px;background:var(--bg2);
             border-radius:var(--radius);border:1px solid var(--red);margin-bottom:10px;font-size:12px">
          <p style="margin-bottom:8px;font-weight:500;color:var(--red)">
            Remover todos os lançamentos KOB1 do banco?
          </p>
          <p style="margin-bottom:10px;color:var(--text2)">
            Esta ação é irreversível. Os dados só poderão ser recuperados via nova importação.
          </p>
          <div style="display:flex;gap:8px">
            <button class="btn btn-sm btn-danger" id="btn-confirmar-limpar">Sim, remover tudo</button>
            <button class="btn btn-sm" id="btn-cancelar-limpar" data-readonly-ok>Cancelar</button>
          </div>
        </div>

        <!-- Remover por mês -->
        <div style="margin-top:14px;padding-top:12px;border-top:1px solid var(--border)">
          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:6px">
            <span style="font-size:12px;font-weight:500;color:var(--text2)">Remover por mês específico:</span>
            <select id="rm-exercicio" style="height:28px;font-size:12px;width:90px">
              <option value="">Exercício</option>
            </select>
            <select id="rm-periodo" style="height:28px;font-size:12px;width:90px">
              <option value="">Período</option>
              ${Array.from({length:12},(_,i)=>`<option value="${i+1}">${String(i+1).padStart(2,'0')}</option>`).join('')}
            </select>
            <button class="btn btn-sm" id="btn-verificar-mes" data-readonly-ok
              style="color:var(--red);border-color:var(--red)">
              Remover
            </button>
          </div>

          <div id="confirm-remover-mes" style="display:none;padding:10px 14px;background:var(--bg2);
               border-radius:var(--radius);border:1px solid var(--red);font-size:12px">
            <p id="rm-mes-msg" style="margin-bottom:6px;font-weight:500;color:var(--red)"></p>
            <p style="margin-bottom:10px;color:var(--text2)">
              Esta ação é irreversível. Os dados só poderão ser recuperados via nova importação.
            </p>
            <div style="display:flex;gap:8px">
              <button class="btn btn-sm btn-danger" id="btn-confirmar-mes">Sim, remover</button>
              <button class="btn btn-sm" id="btn-cancelar-mes" data-readonly-ok>Cancelar</button>
            </div>
          </div>
        </div>

        <!-- Remover por ordem -->
        <div style="margin-top:14px;padding-top:12px;border-top:1px solid var(--border)">
          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:6px">
            <span style="font-size:12px;font-weight:500;color:var(--text2)">Remover por ordem:</span>
            <input id="rm-ordens" type="text" placeholder="Ex.: 8000901, 8000903"
                   title="Uma ou mais ordens, separadas por vírgula ou espaço"
                   style="height:28px;font-size:12px;width:240px" />
            <button class="btn btn-sm" id="btn-verificar-ordens" data-readonly-ok
              style="color:var(--red);border-color:var(--red)">
              Remover
            </button>
          </div>
          <p class="text-muted" style="font-size:11px;margin-bottom:6px">
            Apaga todos os lançamentos das ordens informadas, em todos os meses, sem tocar nas demais ordens.
          </p>

          <div id="confirm-remover-ordens" style="display:none;padding:10px 14px;background:var(--bg2);
               border-radius:var(--radius);border:1px solid var(--red);font-size:12px">
            <div id="rm-ordens-previa" style="margin-bottom:8px"></div>
            <p style="margin-bottom:10px;color:var(--text2)">
              Esta ação é irreversível. Os dados só poderão ser recuperados via nova importação.
            </p>
            <div style="display:flex;gap:8px">
              <button class="btn btn-sm btn-danger" id="btn-confirmar-ordens">Sim, remover</button>
              <button class="btn btn-sm" id="btn-cancelar-ordens" data-readonly-ok>Cancelar</button>
            </div>
          </div>
        </div>

        <div class="table-wrap" id="tabela-hist">
          <div class="loading">Carregando...</div>
        </div>
      </div>

      <!-- ── Análise de lançamentos ─────────────────────────────────────── -->
      <div class="card" style="margin-top:12px">
        <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:12px">
          <div class="card-title" style="margin:0;flex-shrink:0">Análise de lançamentos</div>
          <select id="kob1-fil-exercicio" style="height:28px;font-size:12px;width:90px">
            <option value="">Exercício</option>
          </select>
          <select id="kob1-fil-periodo" style="height:28px;font-size:12px;width:90px">
            <option value="">Período</option>
            ${Array.from({length:12},(_,i)=>`<option value="${i+1}">${String(i+1).padStart(2,'0')}</option>`).join('')}
          </select>
          <input id="kob1-fil-busca" type="text" placeholder="Buscar ordem ou objeto…"
            style="height:28px;font-size:12px;width:200px" />
          <button class="btn btn-primary btn-sm" id="btn-kob1-buscar" data-readonly-ok>Buscar</button>
          <span id="kob1-total-label" class="text-muted" style="font-size:12px;margin-left:auto"></span>
        </div>
        <div style="overflow-x:auto;overflow-y:auto;max-height:480px" id="kob1-dados-wrap">
          <div class="empty-state" style="padding:24px">
            Aplique um filtro e clique em <strong>Buscar</strong> para carregar os lançamentos.
          </div>
        </div>
        <div id="kob1-totais-row" style="display:none;padding:10px 0 0;border-top:2px solid var(--border);
             display:flex;gap:16px;flex-wrap:wrap;margin-top:8px"></div>
        <div style="text-align:center;margin-top:8px;display:none" id="kob1-mais-wrap">
          <button class="btn btn-sm" id="btn-kob1-mais" data-readonly-ok>Carregar mais 500</button>
        </div>
      </div>

      <!-- ── Classes não mapeadas ──────────────────────────────────────── -->
      <div class="card" style="margin-top:12px">
        <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:12px">
          <div class="card-title" style="margin:0">Classes de Custo não cadastradas</div>
          <button class="btn btn-sm" id="btn-kob1-classes" data-readonly-ok>Carregar</button>
        </div>
        <p style="font-size:12px;color:var(--text2);margin-bottom:10px">
          Códigos de classe de custo encontrados nos arquivos KOB1 importados mas
          ainda <strong>não cadastrados</strong> em Contas Contábeis.
          Enquanto não forem cadastrados, os lançamentos dessas classes são ignorados na importação.
        </p>
        <div id="kob1-classes-wrap">
          <div class="empty-state" style="padding:16px">Clique em <strong>Carregar</strong> para verificar.</div>
        </div>
      </div>

      <div id="painel-diagnostico"></div>

    </div>`;

  // Eventos
  document.getElementById('btn-sel-kob1').onclick = () =>
    document.getElementById('file-kob1').click();

  document.getElementById('file-kob1').onchange = (e) =>
    e.target.files[0] && selecionarArquivo(e.target.files[0]);

  const drop = document.getElementById('drop-kob1');
  drop.ondragover  = (e) => { e.preventDefault(); drop.classList.add('over'); };
  drop.ondragleave = ()  => drop.classList.remove('over');
  drop.ondrop      = (e) => {
    e.preventDefault(); drop.classList.remove('over');
    const f = e.dataTransfer.files[0];
    if (f) selecionarArquivo(f);
  };

  await carregarHistorico();
  _iniciarAnalise();
  renderKob1Diagnostico(document.getElementById('painel-diagnostico'));

  document.getElementById('btn-kob1-classes').onclick = async () => {
    const wrap = document.getElementById('kob1-classes-wrap');
    wrap.innerHTML = '<div class="loading">Carregando...</div>';
    try {
      const r = await api.kob1.classesNaoMapeadas();
      if (!r.classes?.length) {
        wrap.innerHTML = '<div class="empty-state" style="padding:16px;color:var(--green)">✓ Nenhuma classe sem cadastro detectada nos imports.</div>';
        return;
      }
      wrap.innerHTML = `
        <div style="display:flex;align-items:center;gap:8px;margin-bottom:10px">
          <span style="font-size:12px;color:var(--red);font-weight:500">
            ⚠ ${r.total} classe(s) sem cadastro — lançamentos ignorados na importação
          </span>
        </div>
        <table style="width:100%;font-size:12px;border-collapse:collapse">
          <thead><tr style="border-bottom:1px solid var(--border)">
            <th style="padding:6px 10px;text-align:left;font-weight:500;color:var(--text2)">Código da classe</th>
            <th style="padding:6px 10px;text-align:left;font-weight:500;color:var(--text2)">Situação</th>
          </tr></thead>
          <tbody>
            ${r.classes.map(c => `<tr style="border-bottom:0.5px solid var(--border)">
              <td style="padding:6px 10px;font-family:var(--font-mono)">${c.codigo}</td>
              <td style="padding:6px 10px">
                <span style="color:var(--red);font-size:11px">Não cadastrada — acesse Contas Contábeis para cadastrar e reimporte o KOB1</span>
              </td>
            </tr>`).join('')}
          </tbody>
        </table>`;
    } catch (e) {
      wrap.innerHTML = `<div class="empty-state text-muted">Erro: ${esc(e.message)}</div>`;
    }
  };

  document.getElementById('btn-limpar-kob1').onclick = () => {
    document.getElementById('confirm-limpar').style.display = '';
  };
  document.getElementById('btn-cancelar-limpar').onclick = () => {
    document.getElementById('confirm-limpar').style.display = 'none';
  };
  document.getElementById('btn-confirmar-limpar').onclick = async () => {
    const btn = document.getElementById('btn-confirmar-limpar');
    btn.disabled = true;
    btn.textContent = 'Removendo...';
    try {
      const res = await api.kob1.limpar();
      document.getElementById('confirm-limpar').style.display = 'none';
      toast(`${fmtNum(res.removidos)} lançamentos removidos do banco.`);
      await carregarHistorico();
    } catch (e) {
      toast(e.message, 'error');
    } finally {
      btn.disabled = false;
      btn.textContent = 'Sim, remover tudo';
    }
  };

  // ── Remover por mês ──────────────────────────────────────────────────────────
  const MESES_ABREV = ['Jan','Fev','Mar','Abr','Mai','Jun','Jul','Ago','Set','Out','Nov','Dez'];

  document.getElementById('btn-verificar-mes').onclick = async () => {
    const ex  = document.getElementById('rm-exercicio').value;
    const pe  = document.getElementById('rm-periodo').value;
    if (!ex || !pe) { toast('Selecione exercício e período.', 'error'); return; }

    const btn = document.getElementById('btn-verificar-mes');
    btn.disabled = true; btn.textContent = 'Verificando...';
    try {
      const data  = await api.kob1.dados({ exercicio: ex, periodo: pe, limit: 1, offset: 0 });
      const total = data.total;
      const label = `${MESES_ABREV[parseInt(pe) - 1]}/${ex}`;
      document.getElementById('rm-mes-msg').textContent =
        total > 0
          ? `${fmtNum(total)} lançamento(s) encontrados para ${label}.`
          : `Nenhum lançamento encontrado para ${label}.`;
      document.getElementById('confirm-remover-mes').style.display = '';
      const btnConf = document.getElementById('btn-confirmar-mes');
      btnConf.disabled          = total === 0;
      btnConf.dataset.exercicio = ex;
      btnConf.dataset.periodo   = pe;
      btnConf.dataset.label     = label;
    } catch (e) {
      toast(e.message, 'error');
    } finally {
      btn.disabled = false; btn.textContent = 'Remover';
    }
  };

  document.getElementById('btn-cancelar-mes').onclick = () => {
    document.getElementById('confirm-remover-mes').style.display = 'none';
  };

  document.getElementById('btn-confirmar-mes').onclick = async () => {
    const btn = document.getElementById('btn-confirmar-mes');
    const ex  = btn.dataset.exercicio;
    const pe  = btn.dataset.periodo;
    const lbl = btn.dataset.label;
    btn.disabled = true; btn.textContent = 'Removendo...';
    try {
      const res = await api.kob1.limpar({ exercicio: ex, periodo: pe });
      document.getElementById('confirm-remover-mes').style.display = 'none';
      toast(`${fmtNum(res.removidos)} lançamentos de ${lbl} removidos.`);
      await carregarHistorico();
    } catch (e) {
      toast(e.message, 'error');
    } finally {
      btn.disabled = false; btn.textContent = 'Sim, remover';
    }
  };

  // ── Remover por ordem ────────────────────────────────────────────────────────
  // Prévia antes de apagar: por ordem, lançamentos, meses, valor e os contratos
  // que usam a ordem. Ordem compartilhada entre contratos ganha aviso, porque
  // apagá-la zera o realizado de todos eles, não só do que motivou a remoção.
  document.getElementById('btn-verificar-ordens').onclick = async () => {
    const texto = document.getElementById('rm-ordens').value.trim();
    if (!texto) { toast('Informe ao menos uma ordem.', 'error'); return; }

    const btn = document.getElementById('btn-verificar-ordens');
    btn.disabled = true; btn.textContent = 'Verificando...';
    try {
      const r = await api.kob1.previaOrdens(texto);
      const linhas = r.ordens.map(o => {
        const contratos = o.contratos.length
          ? o.contratos.map(c => `${esc(c.contrato)} (${esc(c.filial)})`).join(', ')
          : '<span class="text-muted">nenhum pedido cadastrado</span>';
        return `<tr style="border-bottom:0.5px solid var(--border)">
          <td style="padding:4px 8px;font-family:var(--font-mono)">${o.ordem}</td>
          <td style="padding:4px 8px;text-align:right">${fmtNum(o.lancamentos)}</td>
          <td style="padding:4px 8px">${o.de ? `${o.de} a ${o.ate}` : '—'}</td>
          <td style="padding:4px 8px;text-align:right">${o.lancamentos ? fmtRS(o.valor) : '—'}</td>
          <td style="padding:4px 8px">${contratos}
            ${o.compartilhada ? `<div style="color:var(--red);font-weight:500;margin-top:2px">⚠ Ordem compartilhada: o realizado de todos estes contratos será apagado.</div>` : ''}
          </td>
        </tr>`;
      }).join('');
      document.getElementById('rm-ordens-previa').innerHTML = `
        <p style="margin-bottom:6px;font-weight:500;color:var(--red)">
          ${r.total > 0 ? `${fmtNum(r.total)} lançamento(s) serão removidos:` : 'Nenhum lançamento encontrado para estas ordens.'}
        </p>
        ${r.invalidas?.length ? `<p style="margin-bottom:6px;color:var(--text2)">Ignorado (não é número de ordem): ${r.invalidas.map(esc).join(', ')}</p>` : ''}
        <table style="width:100%;font-size:12px;border-collapse:collapse">
          <thead><tr style="border-bottom:1px solid var(--border);color:var(--text2)">
            <th style="padding:4px 8px;text-align:left;font-weight:500">Ordem</th>
            <th style="padding:4px 8px;text-align:right;font-weight:500">Lançamentos</th>
            <th style="padding:4px 8px;text-align:left;font-weight:500">Meses</th>
            <th style="padding:4px 8px;text-align:right;font-weight:500">Valor</th>
            <th style="padding:4px 8px;text-align:left;font-weight:500">Contratos que usam a ordem</th>
          </tr></thead>
          <tbody>${linhas}</tbody>
        </table>`;
      document.getElementById('confirm-remover-ordens').style.display = '';
      const btnConf = document.getElementById('btn-confirmar-ordens');
      btnConf.disabled       = r.total === 0;
      // Apaga exatamente as ordens da prévia, não o que estiver no campo agora.
      btnConf.dataset.ordens = r.ordens.map(o => o.ordem).join(',');
    } catch (e) {
      toast(e.message, 'error');
    } finally {
      btn.disabled = false; btn.textContent = 'Remover';
    }
  };

  document.getElementById('btn-cancelar-ordens').onclick = () => {
    document.getElementById('confirm-remover-ordens').style.display = 'none';
  };

  document.getElementById('btn-confirmar-ordens').onclick = async () => {
    const btn    = document.getElementById('btn-confirmar-ordens');
    const ordens = btn.dataset.ordens;
    if (!ordens) return;
    btn.disabled = true; btn.textContent = 'Removendo...';
    try {
      const res = await api.kob1.limpar({ ordens });
      document.getElementById('confirm-remover-ordens').style.display = 'none';
      document.getElementById('rm-ordens').value = '';
      toast(`${fmtNum(res.removidos)} lançamentos das ordens ${ordens.replaceAll(',', ', ')} removidos.`);
      await carregarHistorico();
    } catch (e) {
      toast(e.message, 'error');
    } finally {
      btn.disabled = false; btn.textContent = 'Sim, remover';
    }
  };
}

// ── Análise de lançamentos ────────────────────────────────────────────────────
const _LIMIT = 500;
let _kob1Offset  = 0;
let _kob1Total   = 0;
let _kob1Totais  = null;   // totais do servidor (todos os filtros)
let _kob1Dados   = [];     // todos os registros carregados (acumulativo)
let _kob1ColFil  = {};     // { key: Set<string> | null }  null = sem filtro
let _dropCol     = null;   // coluna com dropdown aberto
let _dropTmp     = null;   // seleção temporária no dropdown

// Definição das colunas
const _COLS = [
  { key:'divisao',            label:'Divisão',              align:'left',  mono:false, calc:false, wide:false },
  { key:'ordem',              label:'Ordem',                align:'left',  mono:true,  calc:false, wide:false },
  { key:'denom_objeto',       label:'Denom. Objeto',        align:'left',  mono:false, calc:false, wide:true  },
  { key:'classe_custo',       label:'Classe Custo',         align:'left',  mono:true,  calc:false, wide:false },
  { key:'denom_classe_custo', label:'Denom. Classe Custo',  align:'left',  mono:false, calc:false, wide:true  },
  { key:'valor',              label:'Valor/MR',             align:'right', mono:false, calc:false, wide:false },
  { key:'texto_breve_mat',    label:'Texto Material',       align:'left',  mono:false, calc:false, wide:true  },
  { key:'quantidade',         label:'Qtd. Entrada',         align:'right', mono:false, calc:false, wide:false },
  { key:'documento_compras',  label:'Doc. Compras',         align:'left',  mono:true,  calc:false, wide:false },
  { key:'data_documento',     label:'Data Doc.',            align:'left',  mono:false, calc:false, wide:false },
  { key:'data_lancamento',    label:'Data Lanç.',           align:'left',  mono:false, calc:false, wide:false },
  { key:'fornecedor',         label:'Fornecedor',           align:'left',  mono:false, calc:true,  wide:true  },
  { key:'modalidade_frete',   label:'Mod. Frete',           align:'left',  mono:false, calc:true,  wide:false },
  { key:'elemento_custo',     label:'Elem. Custo',          align:'left',  mono:false, calc:true,  wide:false },
  { key:'mes_lancamento',     label:'Mês Lanç.',            align:'left',  mono:false, calc:true,  wide:false },
  { key:'descricao_material', label:'Desc. Material',       align:'left',  mono:false, calc:true,  wide:true  },
  { key:'grupo_material',     label:'Grupo',                align:'left',  mono:false, calc:true,  wide:false },
  { key:'vol_eq_euc',         label:'Vol Eq. Euc. (m³)',    align:'right', mono:false, calc:true,  wide:false },
];

function _valStr(r, key) {
  const v = r[key];
  if (v === null || v === undefined || v === '') return '(vazio)';
  return String(v);
}

function _iniciarAnalise() {
  _popularExercicios();
  // Criar dropdown singleton
  if (!document.getElementById('kob1-col-drop')) {
    const d = document.createElement('div');
    d.id = 'kob1-col-drop';
    d.style.cssText = 'position:fixed;z-index:9999;background:var(--bg);border:1px solid var(--border);'
      + 'border-radius:6px;box-shadow:0 4px 16px rgba(0,0,0,.18);width:240px;display:none';
    d.innerHTML = `
      <div style="padding:8px 8px 4px">
        <input id="kob1-drop-busca" type="text" placeholder="Buscar valor…"
          style="width:100%;height:26px;font-size:12px;box-sizing:border-box" />
      </div>
      <div style="padding:2px 8px 4px;border-bottom:1px solid var(--border)">
        <label style="display:flex;align-items:center;gap:6px;font-size:12px;cursor:pointer">
          <input type="checkbox" id="kob1-drop-all"> <span>Selecionar tudo</span>
        </label>
      </div>
      <div id="kob1-drop-lista" style="max-height:220px;overflow-y:auto;padding:4px 0"></div>
      <div style="padding:8px;border-top:1px solid var(--border);display:flex;gap:6px;justify-content:flex-end">
        <button class="btn btn-sm" id="kob1-drop-limpar">Limpar</button>
        <button class="btn btn-primary btn-sm" id="kob1-drop-ok">OK</button>
      </div>`;
    document.body.appendChild(d);

    document.getElementById('kob1-drop-busca').oninput = _filtrarListaDrop;
    document.getElementById('kob1-drop-all').onchange  = _toggleTudoDrop;
    document.getElementById('kob1-drop-limpar').onclick = () => {
      delete _kob1ColFil[_dropCol];
      _fecharDrop();
      _aplicarFiltrosCols();
    };
    document.getElementById('kob1-drop-ok').onclick = () => {
      if (_dropTmp && _dropTmp.size > 0) _kob1ColFil[_dropCol] = _dropTmp;
      else delete _kob1ColFil[_dropCol];
      _fecharDrop();
      _aplicarFiltrosCols();
    };
    document.addEventListener('mousedown', e => {
      const d = document.getElementById('kob1-col-drop');
      if (d && !d.contains(e.target) && !e.target.closest('.kob1-fil-btn')) _fecharDrop();
    });
  }

  document.getElementById('btn-kob1-buscar').onclick = () => {
    _kob1Offset = 0; _kob1Dados = []; _kob1ColFil = {};
    _carregarDados(false);
  };
  document.getElementById('kob1-fil-busca').onkeydown = e => {
    if (e.key === 'Enter') { _kob1Offset = 0; _kob1Dados = []; _kob1ColFil = {}; _carregarDados(false); }
  };
  document.getElementById('btn-kob1-mais').onclick = () => _carregarDados(true);
}

// ── Dropdown ─────────────────────────────────────────────────────────────────
function _abrirDrop(key, btn) {
  if (_dropCol === key) { _fecharDrop(); return; }
  _dropCol = key;
  _dropTmp = _kob1ColFil[key] ? new Set(_kob1ColFil[key]) : null;

  // Valores únicos da coluna em todos os dados carregados
  const unicos = [...new Set(_kob1Dados.map(r => _valStr(r, key)))].sort((a,b) => a.localeCompare(b,'pt-BR'));

  document.getElementById('kob1-drop-busca').value = '';
  _renderListaDrop(unicos);
  _sincronizarAll(unicos);

  const d = document.getElementById('kob1-col-drop');
  const rect = btn.getBoundingClientRect();
  d.style.display = '';
  const dh = d.offsetHeight || 340;
  const spaceBelow = window.innerHeight - rect.bottom;
  d.style.top  = (spaceBelow > dh ? rect.bottom + 2 : rect.top - dh - 2) + 'px';
  d.style.left = Math.min(rect.left, window.innerWidth - 250) + 'px';
}

function _fecharDrop() {
  const d = document.getElementById('kob1-col-drop');
  if (d) d.style.display = 'none';
  _dropCol = null;
}

function _renderListaDrop(unicos) {
  const lista = document.getElementById('kob1-drop-lista');
  lista.innerHTML = unicos.map(v => {
    const checked = !_dropTmp || _dropTmp.has(v) ? 'checked' : '';
    return `<label style="display:flex;align-items:center;gap:6px;padding:2px 8px;font-size:12px;cursor:pointer;white-space:nowrap">
      <input type="checkbox" class="kob1-drop-chk" value="${esc(v)}" ${checked}>
      <span style="overflow:hidden;text-overflow:ellipsis">${esc(v)}</span>
    </label>`;
  }).join('');
  lista.querySelectorAll('.kob1-drop-chk').forEach(cb =>
    cb.onchange = () => {
      if (!_dropTmp) {
        const all = [...lista.querySelectorAll('.kob1-drop-chk')].map(c => c.value);
        _dropTmp = new Set(all);
      }
      cb.checked ? _dropTmp.add(cb.value) : _dropTmp.delete(cb.value);
      _sincronizarAll([...lista.querySelectorAll('.kob1-drop-chk')].map(c => c.value));
    }
  );
}

function _filtrarListaDrop() {
  const q = document.getElementById('kob1-drop-busca').value.toLowerCase();
  document.getElementById('kob1-drop-lista').querySelectorAll('label').forEach(lbl => {
    lbl.style.display = lbl.textContent.toLowerCase().includes(q) ? '' : 'none';
  });
}

function _toggleTudoDrop() {
  const all = document.getElementById('kob1-drop-all').checked;
  const chks = document.getElementById('kob1-drop-lista').querySelectorAll('.kob1-drop-chk');
  chks.forEach(cb => { cb.checked = all; });
  if (all) _dropTmp = null;
  else _dropTmp = new Set();
}

function _sincronizarAll(unicos) {
  const chks = [...document.getElementById('kob1-drop-lista').querySelectorAll('.kob1-drop-chk')];
  const todosCheck = chks.every(c => c.checked);
  document.getElementById('kob1-drop-all').checked = todosCheck;
  if (todosCheck) _dropTmp = null;
}

// ── Carregar dados ────────────────────────────────────────────────────────────
async function _popularExercicios() {
  const sel = document.getElementById('kob1-fil-exercicio');
  if (!sel) return;
  try {
    const h = await api.kob1.historico();
    const min = h.exercicio_min, max = h.exercicio_max;
    if (!min || !max) return;
    let opts = '<option value="">Exercício</option>';
    for (let y = max; y >= min; y--) opts += `<option value="${y}">${y}</option>`;
    sel.innerHTML = opts;
  } catch (_) {}
}

async function _carregarDados(append) {
  const wrap  = document.getElementById('kob1-dados-wrap');
  const maisW = document.getElementById('kob1-mais-wrap');
  const label = document.getElementById('kob1-total-label');
  if (!wrap) return;

  const params = { limit: _LIMIT, offset: _kob1Offset };
  const ex = document.getElementById('kob1-fil-exercicio').value;
  const pe = document.getElementById('kob1-fil-periodo').value;
  const bu = document.getElementById('kob1-fil-busca').value.trim();
  if (ex) params.exercicio = ex;
  if (pe) params.periodo   = pe;
  if (bu) params.busca     = bu;

  if (!append) wrap.innerHTML = '<div class="loading">Carregando...</div>';

  try {
    const data = await api.kob1.dados(params);
    _kob1Total   = data.total;
    _kob1Totais  = data.totais;
    _kob1Offset += data.registros.length;
    _kob1Dados   = append ? [..._kob1Dados, ...data.registros] : data.registros;

    label.textContent = `${fmtNum(_kob1Dados.length)} de ${fmtNum(_kob1Total)} carregados`;

    _renderTabela();
    _renderTotais();

    maisW.style.display = _kob1Offset < _kob1Total ? '' : 'none';
  } catch (e) {
    if (!append) wrap.innerHTML = `<div class="empty-state text-muted">Erro: ${esc(e.message)}</div>`;
    toast(e.message, 'error');
  }
}

// ── Renderização ──────────────────────────────────────────────────────────────
function _aplicarFiltrosCols() {
  _renderTabela();
  _renderTotais();
}

function _dadosFiltrados() {
  const filtros = Object.entries(_kob1ColFil);
  if (!filtros.length) return _kob1Dados;
  return _kob1Dados.filter(r =>
    filtros.every(([key, conjunto]) => !conjunto || conjunto.has(_valStr(r, key)))
  );
}

function _renderTabela() {
  const wrap = document.getElementById('kob1-dados-wrap');
  if (!wrap) return;

  const ativo = Object.keys(_kob1ColFil);
  const thead = `<thead style="position:sticky;top:0;z-index:5;background:var(--bg)"><tr>
    ${_COLS.map(c => {
      const bg   = c.calc ? 'var(--blue-light)' : 'var(--bg)';
      const wd   = c.wide ? 'min-width:160px;' : '';
      const al   = c.align === 'right' ? 'text-align:right;' : '';
      const filtrado = ativo.includes(c.key);
      return `<th style="${_TH};background:${bg};${wd}${al}">
        <div style="display:flex;align-items:center;gap:4px;justify-content:${c.align==='right'?'flex-end':'space-between'}">
          <span>${c.label}</span>
          <button class="kob1-fil-btn" data-col="${c.key}" data-readonly-ok
            title="Filtrar ${c.label}"
            style="flex-shrink:0;border:none;background:none;cursor:pointer;padding:1px 3px;
                   border-radius:3px;font-size:10px;line-height:1;
                   color:${filtrado ? 'var(--blue)' : 'var(--text3)'}">
            ${filtrado ? '▼' : '⊟'}
          </button>
        </div>
      </th>`;
    }).join('')}
  </tr></thead>`;

  const visiveis = _dadosFiltrados();
  const tbody = `<tbody>${visiveis.map(r => `<tr>
    ${_COLS.map(c => {
      const bg  = c.calc ? 'background:var(--blue-light);' : '';
      const al  = c.align === 'right' ? 'text-align:right;' : '';
      const mo  = c.mono ? 'font-family:var(--font-mono);' : '';
      let val;
      if (c.key === 'valor') val = `<span style="${r.valor<0?'color:var(--red)':''}">${fmtRS(r.valor)}</span>`;
      else if (c.key === 'quantidade' || c.key === 'vol_eq_euc') val = fmtNum(r[c.key]);
      else val = esc(r[c.key] ?? '—');
      return `<td style="${_TD};${bg}${al}${mo}">${val}</td>`;
    }).join('')}
  </tr>`).join('')}</tbody>`;

  wrap.innerHTML = `<table style="min-width:2000px;border-collapse:collapse;font-size:11px">
    ${thead}${tbody}
  </table>`;

  // Wiring dos botões de filtro
  wrap.querySelectorAll('.kob1-fil-btn').forEach(btn => {
    btn.onclick = e => { e.stopPropagation(); _abrirDrop(btn.dataset.col, btn); };
  });

  // Atualizar label de filtros ativos
  const label = document.getElementById('kob1-total-label');
  if (label) {
    const info = ativo.length ? ` · ${ativo.length} filtro(s) col. · ${fmtNum(visiveis.length)} visíveis` : '';
    label.textContent = `${fmtNum(_kob1Dados.length)} de ${fmtNum(_kob1Total)} carregados${info}`;
  }
}

function _renderTotais() {
  const el = document.getElementById('kob1-totais-row');
  if (!el) return;

  const vis = _dadosFiltrados();
  if (!vis.length) { el.style.display = 'none'; return; }

  // Sem filtro de coluna ativo: valor/volume vêm do agregado do servidor
  // (soma via SQL sobre TODOS os registros que batem com o filtro de busca,
  // não só os já carregados — ver core/views/kob1.py::dados). Com filtro de
  // coluna ativo, o servidor não sabe desse filtro (é só client-side), então
  // soma apenas o que já foi carregado. vol_eq_euc depende do fator de
  // conversão por material (join sem FK direta com OrdemProducao) e o
  // backend só calcula sobre a página — por isso é sempre "carregados".
  const semFiltroCol = Object.keys(_kob1ColFil).length === 0 && _kob1Totais;
  const valor = semFiltroCol ? _kob1Totais.valor  : vis.reduce((s, r) => s + (r.valor     || 0), 0);
  const vol   = semFiltroCol ? _kob1Totais.volume : vis.reduce((s, r) => s + (r.quantidade || 0), 0);
  const eq    = vis.reduce((s, r) => s + (r.vol_eq_euc || 0), 0);
  const subLabel = semFiltroCol && _kob1Offset < _kob1Total
    ? `todos os ${fmtNum(_kob1Total)}`
    : `${fmtNum(vis.length)} linhas`;

  el.style.display = 'flex';
  el.innerHTML = `
    <div class="metric" style="min-width:170px">
      <div class="metric-label">Valor/MR</div>
      <div class="metric-value" style="font-size:15px;${valor<0?'color:var(--red)':''}">${fmtRS(valor)}</div>
      <div class="metric-sub">${subLabel}</div>
    </div>
    <div class="metric" style="min-width:150px">
      <div class="metric-label">Qtd. total entrada</div>
      <div class="metric-value" style="font-size:15px">${fmtNum(vol)}</div>
      <div class="metric-sub">${subLabel}</div>
    </div>
    <div class="metric" style="min-width:160px">
      <div class="metric-label">Vol. Eq. Eucalipto (m³)</div>
      <div class="metric-value" style="font-size:15px">${fmtNum(eq)}</div>
      <div class="metric-sub">${fmtNum(vis.length)} linhas carregadas</div>
    </div>`;
}

const _TH = 'padding:5px 8px;font-size:11px;font-weight:500;text-align:left;color:var(--text2);white-space:nowrap;border-bottom:2px solid var(--border);border-right:1px solid var(--border)';
const _TD = 'padding:3px 8px;border-bottom:1px solid var(--border);border-right:1px solid var(--border);white-space:nowrap';

// ── Arquivo selecionado ───────────────────────────────────────────────────────
let _arquivoSelecionado = null;

function selecionarArquivo(arquivo) {
  if (!arquivo.name.endsWith('.xlsx')) {
    toast('O arquivo deve estar no formato .xlsx', 'error');
    return;
  }
  _arquivoSelecionado = arquivo;

  document.getElementById('file-name').textContent = arquivo.name;
  document.getElementById('file-size').textContent  = formatarTamanho(arquivo.size);
  document.getElementById('file-info').style.display = '';
  document.getElementById('card-resultado').style.display = 'none';

  document.getElementById('btn-importar').onclick = () => executarImport();
}

async function executarImport() {
  if (!_arquivoSelecionado) return;

  const cardProg = document.getElementById('card-progresso');
  const barra    = document.getElementById('barra-prog');
  const statusMsg= document.getElementById('status-msg');
  const btnImp   = document.getElementById('btn-importar');

  btnImp.disabled    = true;
  btnImp.textContent = 'Importando...';
  cardProg.style.display = '';

  // animação de progresso simulada (processo real é no backend)
  const etapas = [
    { pct: 15, msg: 'Lendo arquivo Excel...' },
    { pct: 35, msg: 'Normalizando colunas e tipos...' },
    { pct: 55, msg: 'Validando classes de custo...' },
    { pct: 75, msg: 'Executando upsert no banco...' },
    { pct: 90, msg: 'Salvando log de importação...' },
  ];
  let etapaIdx = 0;
  const intervalo = setInterval(() => {
    if (etapaIdx < etapas.length) {
      barra.style.width    = etapas[etapaIdx].pct + '%';
      statusMsg.textContent= etapas[etapaIdx].msg;
      etapaIdx++;
    }
  }, 600);

  try {
    const resultado = await api.kob1.importar(_arquivoSelecionado);
    clearInterval(intervalo);
    barra.style.width = '100%';
    statusMsg.textContent = 'Concluído!';

    setTimeout(() => { cardProg.style.display = 'none'; }, 800);

    exibirResultado(resultado, _arquivoSelecionado.name);
    await carregarHistorico();
    // Ordens vinculadas sozinhas a pedidos que ainda não tinham (ver
    // core/services/zmm172_cadastro.py::vincular_ordens_pela_kob1).
    const vinc = resultado.ordens_vinculadas?.vinculadas || [];
    const r = resultado;
    toast(`Importação concluída: ${fmtNum(resultado.inseridas)} lançamentos` + (r.novas != null ? ` (${fmtNum(r.novas)} nova(s), ${fmtNum(r.removidas)} removida(s), ${fmtNum(r.iguais)} igual(is) — só a diferença foi gravada)` : '')
        + `, períodos ${(resultado.periodos || []).join(', ') || '—'}.`
        + (vinc.length ? ` ${vinc.length} ordem(ns) vinculada(s) a pedido(s) sem ordem: `
            + vinc.map(o => `${o.numero_pedido} → ${o.ordem}`).join(', ') + '.' : ''));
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
  const card = document.getElementById('card-resultado');
  card.style.display = '';

  document.getElementById('metricas-import').innerHTML = `
    <div class="metric">
      <div class="metric-label">Total lidas</div>
      <div class="metric-value">${fmtNum(r.total_lidas)}</div>
      <div class="metric-sub">${nomeArq}</div>
    </div>
    <div class="metric">
      <div class="metric-label">Inseridos</div>
      <div class="metric-value" style="color:var(--green)">${fmtNum(r.inseridas)}</div>
      <div class="metric-sub">registros novos</div>
    </div>
    <div class="metric">
      <div class="metric-label">Meses atualizados</div>
      <div class="metric-value" style="color:var(--blue)">${(r.periodos || []).length}</div>
      <div class="metric-sub">${esc((r.periodos || []).join(', ')) || '—'}</div>
    </div>
    <div class="metric">
      <div class="metric-label">Ignorados</div>
      <div class="metric-value" style="color:${r.ignoradas > 0 ? 'var(--amber)' : 'var(--text3)'}">${fmtNum(r.ignoradas)}</div>
      <div class="metric-sub">classe não mapeada</div>
    </div>`;

  const linhasLog = [
    `<span class="log-ok">✓</span> Arquivo lido: ${fmtNum(r.total_lidas)} linhas`,
    `<span class="log-ok">✓</span> Registros novos inseridos: ${fmtNum(r.inseridas)}`,
    `<span class="log-ok">✓</span> Meses atualizados (só as ordens do arquivo): ${esc((r.periodos || []).join(', ')) || '—'}`,
    ...r.avisos.map(a => `<span class="log-warn">⚠</span> ${esc(a)}`),
    `<span class="log-ok">✓</span> Processamento concluído em ${r.duracao_segundos}s`,
  ];
  document.getElementById('log-import').innerHTML = linhasLog.join('<br>');
}

async function carregarHistorico() {
  const statsEl = document.getElementById('stats-db');
  const tabelaEl= document.getElementById('tabela-hist');

  try {
    const h = await api.kob1.historico();

    statsEl.innerHTML = `
      <div class="metric">
        <div class="metric-label">Total de lançamentos</div>
        <div class="metric-value">${fmtNum(h.total_registros)}</div>
        <div class="metric-sub">no banco</div>
      </div>
      <div class="metric">
        <div class="metric-label">Último import</div>
        <div class="metric-value" style="font-size:14px">${h.ultimo_import ? fmtDataHora(h.ultimo_import) : '—'}</div>
      </div>
      <div class="metric">
        <div class="metric-label">Exercício mín.</div>
        <div class="metric-value">${h.exercicio_min || '—'}</div>
      </div>
      <div class="metric">
        <div class="metric-label">Exercício máx.</div>
        <div class="metric-value">${h.exercicio_max || '—'}</div>
      </div>`;

    // Popula exercício no select "remover por mês"
    const rmSel = document.getElementById('rm-exercicio');
    if (rmSel && h.exercicio_min && h.exercicio_max) {
      let opts = '<option value="">Exercício</option>';
      for (let y = h.exercicio_max; y >= h.exercicio_min; y--)
        opts += `<option value="${y}">${y}</option>`;
      rmSel.innerHTML = opts;
    }

    if (!h.imports_recentes?.length) {
      tabelaEl.innerHTML = '<div class="empty-state">Nenhuma importação realizada ainda.</div>';
      return;
    }

    tabelaEl.innerHTML = `
      <table>
        <thead>
          <tr>
            <th>Arquivo</th>
            <th style="text-align:right">Total lidas</th>
            <th style="text-align:right">Inseridas</th>
            <th>Períodos</th>
            <th style="text-align:right">Ignoradas</th>
            <th style="text-align:right">Duração</th>
            <th>Data</th>
            <th>Avisos</th>
          </tr>
        </thead>
        <tbody>
          ${h.imports_recentes.map((l, idx) => `
            <tr ${idx === 0 ? 'style="font-weight:500"' : ''}>
              <td>${esc(l.nome_arquivo)}</td>
              <td style="text-align:right">${fmtNum(l.total_lidas)}</td>
              <td style="text-align:right;color:var(--green)">${fmtNum(l.inseridas)}</td>
              <td style="color:var(--blue)">${esc(l.periodos || '—')}</td>
              <td style="text-align:right;color:${l.ignoradas > 0 ? 'var(--amber)' : 'var(--text3)'}">${fmtNum(l.ignoradas)}</td>
              <td style="text-align:right;color:var(--text2)">${l.duracao_segundos}s</td>
              <td class="text-muted">${fmtDataHora(l.importado_em)}</td>
              <td>
                ${l.avisos.length
                  ? `<span class="badge badge-amber">${l.avisos.length} aviso${l.avisos.length > 1 ? 's' : ''}</span>`
                  : '<span class="badge badge-green">OK</span>'}
              </td>
            </tr>`).join('')}
        </tbody>
      </table>`;
  } catch (e) {
    statsEl.innerHTML = `<div class="empty-state text-muted">Erro ao carregar estatísticas: ${e.message}</div>`;
  }
}

// ── helpers ───────────────────────────────────────────────────────────────

function formatarTamanho(bytes) {
  if (bytes < 1024)        return bytes + ' B';
  if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + ' KB';
  return (bytes / 1024 / 1024).toFixed(1) + ' MB';
}


// ── Painéis de diagnóstico ────────────────────────────────────────────────────

export async function renderKob1Diagnostico(container) {
  if (!container) return;
  container.innerHTML = `
    <div class="card" style="margin-bottom:10px">
      <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap">
        <div class="card-title" style="margin:0;flex-shrink:0">Ordens não cadastradas</div>
        <select id="onc-exercicio" style="height:28px;font-size:12px;width:90px">
          <option value="">Exercício</option>
        </select>
        <select id="onc-periodo" style="height:28px;font-size:12px;width:90px">
          <option value="">Período</option>
          ${Array.from({length:12},(_,i)=>`<option value="${i+1}">${String(i+1).padStart(2,'0')}</option>`).join('')}
        </select>
        <button class="btn btn-sm" id="btn-onc-limpar" data-readonly-ok
          title="Voltar a olhar o KOB1 inteiro">Todo o período</button>
      </div>
      <p style="font-size:12px;color:var(--text2);margin:8px 0 10px">
        Ordens presentes no KOB1 que não têm contrato cadastrado no sistema.
        Com filtro, só as que têm lançamento no período — e as colunas contam
        apenas as linhas dele.
      </p>
      <div id="tabela-ordens-nc"><div class="loading">Carregando...</div></div>
    </div>
    <div class="card">
      <div class="card-title">Valores negativos por ordem</div>
      <p style="font-size:12px;color:var(--text2);margin-bottom:10px">
        Lançamentos com valor negativo — indicam estorno ou ajuste.
      </p>
      <div id="tabela-val-neg"><div class="loading">Carregando...</div></div>
    </div>`;

  _popularExerciciosOnc();
  // Filtra na própria troca do select: são ~35 ordens agregadas, consulta
  // barata — diferente da "Análise de lançamentos" acima, que tem botão
  // Buscar porque pagina milhares de linhas e tem campo de texto.
  document.getElementById('onc-exercicio').onchange = () => carregarOrdensNaoCadastradas();
  document.getElementById('onc-periodo').onchange = () => carregarOrdensNaoCadastradas();
  document.getElementById('btn-onc-limpar').onclick = () => {
    document.getElementById('onc-exercicio').value = '';
    document.getElementById('onc-periodo').value = '';
    carregarOrdensNaoCadastradas();
  };

  carregarOrdensNaoCadastradas();
  carregarValoresNegativos();
}

// Mesma fonte de _popularExercicios (o histórico do KOB1 sabe o intervalo
// importado), mas este painel é montado em outro lugar da tela e tem seus
// próprios selects.
async function _popularExerciciosOnc() {
  const sel = document.getElementById('onc-exercicio');
  if (!sel) return;
  try {
    const h = await api.kob1.historico();
    if (!h.exercicio_min || !h.exercicio_max) return;
    let opts = '<option value="">Exercício</option>';
    for (let y = h.exercicio_max; y >= h.exercicio_min; y--) opts += `<option value="${y}">${y}</option>`;
    sel.innerHTML = opts;
  } catch (_) {}
}

async function carregarOrdensNaoCadastradas() {
  const el = document.getElementById('tabela-ordens-nc');
  if (!el) return;
  const ex = document.getElementById('onc-exercicio')?.value || '';
  const pe = document.getElementById('onc-periodo')?.value || '';
  const params = {};
  if (ex) params.exercicio = ex;
  if (pe) params.periodo = pe;
  // Rótulo do recorte: sem ele, "nenhuma ordem sem cadastro" com um período
  // selecionado parece dizer que o KOB1 inteiro está limpo.
  const recorte = (ex || pe)
    ? `no período ${pe ? String(pe).padStart(2, '0') : 'todos os meses'}/${ex || 'todos os exercícios'}`
    : 'em todo o KOB1';
  el.innerHTML = '<div class="loading">Carregando...</div>';
  try {
    const data = await api.kob1.ordensNaoCadastradas(params);
    if (!data.ordens.length) {
      el.innerHTML = `<div class="empty-state" style="padding:16px">Nenhuma ordem sem cadastro ${esc(recorte)}.</div>`;
      return;
    }
    el.innerHTML = `
      <p style="font-size:12px;font-weight:500;margin-bottom:8px;color:var(--amber)">
        ${data.total_ordens} ordem(ns) sem contrato cadastrado ${esc(recorte)}
      </p>
      <div style="overflow-x:auto;overflow-y:auto;max-height:320px">
      <table>
        <thead><tr>
          <th>Ordem</th><th>Descrição</th>
          <th style="text-align:right">Lançamentos</th>
          <th style="text-align:right">Valor total</th>
          <th>Exercícios</th>
        </tr></thead>
        <tbody>
          ${data.ordens.map(o => `<tr>
            <td style="font-family:var(--font-mono);font-size:12px">${o.ordem}</td>
            <td>${esc(o.descricao || '—')}</td>
            <td style="text-align:right">${fmtNum(o.lancamentos)}</td>
            <td style="text-align:right;color:${o.valor_total < 0 ? 'var(--green)' : 'var(--text)'}">${fmtRS(o.valor_total)}</td>
            <td class="text-muted">${o.exercicio_min === o.exercicio_max ? o.exercicio_min : o.exercicio_min+'–'+o.exercicio_max}</td>
          </tr>`).join('')}
        </tbody>
      </table>
      </div>`;
  } catch (e) {
    el.innerHTML = `<div class="empty-state text-muted">Erro: ${e.message}</div>`;
  }
}

async function carregarValoresNegativos() {
  const el = document.getElementById('tabela-val-neg');
  if (!el) return;
  try {
    const data = await api.kob1.valoresNegativos();
    if (!data.registros.length) {
      el.innerHTML = '<div class="empty-state" style="padding:16px">Nenhum valor negativo encontrado.</div>';
      return;
    }
    el.innerHTML = `
      <p style="font-size:12px;font-weight:500;margin-bottom:8px;color:var(--amber)">
        ${data.total_registros} registro(s) · Total: ${fmtRS(data.valor_total)}
      </p>
      <div style="overflow-x:auto;overflow-y:auto;max-height:320px">
      <table>
        <thead><tr>
          <th>Ordem</th><th>Descrição</th>
          <th>Elemento</th><th>Período</th>
          <th style="text-align:right">Lançamentos</th>
          <th style="text-align:right">Valor</th>
        </tr></thead>
        <tbody>
          ${data.registros.map(r => `<tr>
            <td style="font-family:var(--font-mono);font-size:12px">${r.ordem}</td>
            <td>${esc(r.descricao_ordem || '—')}</td>
            <td><span class="badge badge-amber">${r.elemento_custo}</span></td>
            <td class="text-muted">${r.periodo}/${r.exercicio}</td>
            <td style="text-align:right">${r.lancamentos}</td>
            <td style="text-align:right;color:var(--green)">${fmtRS(r.valor_total)}</td>
          </tr>`).join('')}
        </tbody>
      </table>
      </div>`;
  } catch (e) {
    el.innerHTML = `<div class="empty-state text-muted">Erro: ${e.message}</div>`;
  }
}

