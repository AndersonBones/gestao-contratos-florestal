import { api }  from '../api.js';
import { getToken } from '../auth.js';
import { toast, showModal, closeModal, makeSearchableSelect, debounce, salvarComoNativo } from '../app.js';
import { initContratosVendaTab } from './contratos_venda.js';
import { initContratosVendaComercialTab } from './contratos_venda_comercial.js';
import { initContratosTrocaTab } from './contratos_troca.js';
import { esc, fmtNum, fmtDec, fmtValor, fmtData } from '../lib/formatar.js';
import { estiloAba } from '../lib/abas.js';
import { soFornecedores } from '../lib/parceiros.js';

const _getFiliais = () => (window._app?.filiaisCache || []).filter(f => f.ativo !== false);
// Contrato.filiais_bonificacao é CSV ("1001,1002"); vazio/null = todas as filiais.
const _filiaisBonus = (c) =>
  (c?.filiais_bonificacao || '').split(',').map(s => s.trim()).filter(Boolean);

let _contratosCache = [];
let _fornMapCache   = {};

export async function renderContratos() {
  const root = document.getElementById('screen-root');
  root.innerHTML = `
    <div class="topbar">
      <h2>Contratos</h2>
      <button class="btn" style="background:var(--bg2);border-color:var(--border2)" data-readonly-ok
        onclick="window._baixarTemplateCadastro()">⬇ Baixar template</button>
      <button class="btn" style="background:#1B7754;color:#fff;border-color:#1B7754"
        id="btn-import-sap" onclick="window._abrirImportSAP()">⤴ Importar SAP</button>
      <button class="btn" style="background:#1B7754;color:#fff;border-color:#1B7754"
        id="btn-import-c" onclick="window._abrirImportTemplate?.('contratos')">⤴ Importar template</button>
      <div style="position:relative;display:inline-block" data-readonly-ok>
        <button id="btn-exportar-c" onclick="window._toggleExportMenu(event)"
          style="display:flex;align-items:center;gap:5px;padding:0 12px;height:30px;font-size:12px;
                 background:#4A6B1B;color:#fff;border:1px solid #4A6B1B;border-radius:var(--radius);cursor:pointer;font-weight:500">
          ↓ Exportar <span style="font-size:9px;opacity:0.8">▾</span>
        </button>
        <div id="export-menu" style="display:none;position:absolute;top:100%;right:0;margin-top:4px;
          background:var(--bg);border:1px solid var(--border2);border-radius:var(--radius);
          box-shadow:0 4px 12px rgba(0,0,0,0.12);z-index:50;min-width:150px;overflow:hidden">
          <button onclick="window._exportContratos('csv')"
            style="display:block;width:100%;text-align:left;padding:8px 14px;font-size:12px;
                   background:none;border:none;cursor:pointer;color:var(--text)">
            📄 CSV (.csv)
          </button>
          <button onclick="window._exportContratos('excel')"
            style="display:block;width:100%;text-align:left;padding:8px 14px;font-size:12px;
                   background:none;border:none;cursor:pointer;color:var(--text);
                   border-top:1px solid var(--border)">
            📊 Excel (.xls)
          </button>
        </div>
      </div>
    </div>
    <div class="content" style="overflow-y:hidden;display:flex;flex-direction:column">

      <!-- Tabs -->
      <div style="display:flex;border-bottom:1px solid var(--border);margin-bottom:12px;flex-shrink:0">
        <button id="tab-contratos" data-readonly-ok style="${estiloAba(true)}"
          onclick="window._switchTab('contratos')">Contratos Compra SAP</button>
        <button id="tab-florestal" data-readonly-ok style="${estiloAba(false)}"
          onclick="window._switchTab('florestal')">Projeto Florestal</button>
        <button id="tab-contratos-venda" data-readonly-ok style="${estiloAba(false)}"
          onclick="window._switchTab('contratos-venda')">Contratos de Venda SAP</button>
        <button id="tab-contratos-venda-comercial" data-readonly-ok style="${estiloAba(false)}"
          onclick="window._switchTab('contratos-venda-comercial')">Contratos de Venda Comercial</button>
        <button id="tab-contratos-troca" data-readonly-ok style="${estiloAba(false)}"
          onclick="window._switchTab('contratos-troca')">Contratos de Troca</button>
      </div>

      <!-- Painel: Contratos Compra SAP -->
      <div id="painel-contratos" style="display:flex;flex-direction:column;flex:1;min-height:0;overflow-y:hidden">
        <div style="display:flex;gap:8px;margin-bottom:12px;flex-wrap:wrap;align-items:center;flex-shrink:0">
          <div style="position:relative;flex:1;min-width:200px">
            <input type="text" id="busca-contratos"
              placeholder="Buscar por JUR, contrato, fornecedor..."
              style="width:100%;padding-left:28px;height:30px;font-size:12px"
              oninput="window._filtrarContratos()" data-readonly-ok />
            <span style="position:absolute;left:8px;top:50%;transform:translateY(-50%);color:var(--text3)">⌕</span>
          </div>
          <select id="mat-filter" style="height:30px;font-size:12px;min-width:160px"
            onchange="window._filtrarContratos()" data-readonly-ok>
            <option value="">Todos os materiais</option>
          </select>
          <select id="status-filter" style="height:30px;font-size:12px"
            onchange="window._filtrarContratos()" data-readonly-ok>
            <option value="">Status: Todos</option>
            <option value="ATIVO">Ativo</option>
            <option value="A_INICIAR">A iniciar</option>
            <option value="SUSPENSO">Suspenso</option>
            <option value="ENCERRADO">Encerrado</option>
          </select>
          <select id="modalidade-filter" style="height:30px;font-size:12px"
            onchange="window._filtrarContratos()" data-readonly-ok>
            <option value="">Modalidade: Todas</option>
            <option value="INTERCOMPANY">Intercompany</option>
            <option value="EXTERNO">Externo</option>
          </select>
          <select id="frete-filter" style="height:30px;font-size:12px"
            onchange="window._filtrarContratos()" data-readonly-ok>
            <option value="">Frete: Todos</option>
            <option value="CIF">CIF</option>
            <option value="FOB">FOB</option>
          </select>
          <div id="jur-chips" style="display:flex;gap:4px;flex-wrap:wrap"></div>
          <span id="jur-clear" onclick="window._clearJur()"
            style="display:none;font-size:11px;color:var(--blue);cursor:pointer">✕ limpar</span>
          <span id="contrato-count" style="font-size:11px;color:var(--text3)"></span>
          <button class="btn btn-primary" id="btn-novo-c">+ Novo contrato</button>
        </div>
        <div id="aba-industria" style="overflow-y:auto;flex:1;min-height:0"><div class="loading">Carregando...</div></div>
      </div>

      <!-- Painel: Contratos de Venda Comercial -->
      <div id="painel-contratos-venda-comercial" style="display:none;flex-direction:column;flex:1;min-height:0;overflow-y:hidden">
        <div style="display:flex;gap:8px;margin-bottom:12px;align-items:center;flex-shrink:0">
          <div style="position:relative">
            <span style="position:absolute;left:8px;top:50%;transform:translateY(-50%);color:var(--text3);pointer-events:none">⌕</span>
            <input id="busca-cvc" type="text" placeholder="Pesquisar por JUR, fazenda, cliente..."
              style="width:280px;padding-left:28px;height:30px;font-size:12px"
              oninput="window._filtrarCVC && window._filtrarCVC()" data-readonly-ok />
          </div>
          <button class="btn btn-primary" onclick="window._novoCVC && window._novoCVC()">+ Novo contrato</button>
        </div>
        <div id="lista-cvc" style="overflow-y:auto;flex:1;min-height:0"><div class="loading">Carregando...</div></div>
      </div>

      <!-- Painel: Contratos de Venda -->
      <div id="painel-contratos-venda" style="display:none;flex-direction:column;flex:1;min-height:0;overflow-y:hidden">
        <div style="display:flex;gap:8px;margin-bottom:12px;align-items:center;flex-shrink:0">
          <div style="position:relative">
            <span style="position:absolute;left:8px;top:50%;transform:translateY(-50%);color:var(--text3);pointer-events:none">⌕</span>
            <input id="busca-cv" type="text" placeholder="Pesquisar contratos de venda..."
              style="width:260px;padding-left:28px;height:30px;font-size:12px"
              oninput="window._filtrarCV && window._filtrarCV()" data-readonly-ok />
          </div>
          <button class="btn btn-primary" onclick="window._novoCV && window._novoCV()">+ Novo contrato</button>
        </div>
        <div id="lista-cv" style="overflow-y:auto;flex:1;min-height:0"><div class="loading">Carregando...</div></div>
      </div>

      <!-- Painel: Contratos de Troca -->
      <div id="painel-contratos-troca" style="display:none;flex-direction:column;flex:1;min-height:0;overflow:hidden">
        <div id="ct-root" style="flex:1;overflow-y:auto;padding:18px 20px"></div>
      </div>

      <!-- Painel: Projeto Florestal (JUR) -->
      <div id="painel-florestal" style="display:none;flex-direction:column;flex:1;min-height:0;overflow-y:hidden">
        <div style="display:flex;gap:8px;margin-bottom:12px;align-items:center;flex-shrink:0">
          <div style="position:relative;flex:1;min-width:200px">
            <input type="text" id="busca-jur"
              placeholder="Buscar por JUR, fazenda, fornecedor..."
              style="width:100%;padding-left:28px;height:30px;font-size:12px"
              oninput="window._carregarFlorestalDebounced()" data-readonly-ok />
            <span style="position:absolute;left:8px;top:50%;transform:translateY(-50%);color:var(--text3)">⌕</span>
          </div>
          <span id="jur-fl-count" style="font-size:11px;color:var(--text3)"></span>
          <button class="btn btn-primary" onclick="window._novoJur()">+ Novo JUR</button>
        </div>
        <div id="aba-florestal" style="overflow-y:auto;flex:1;min-height:0"><div class="loading">Carregando...</div></div>
      </div>
    </div>`;

  window._filtrarContratos = filtrar;
  window._clearJur = () => { window._jurAtivo = null; filtrar(); _atualizarChips(); };
  window._jurAtivo = null;

  const TABS = ['contratos', 'florestal', 'contratos-venda', 'contratos-venda-comercial', 'contratos-troca'];
  window._switchTab = (tab) => {
    TABS.forEach(t => {
      document.getElementById(`painel-${t}`).style.display = t === tab ? 'flex' : 'none';
      document.getElementById(`tab-${t}`).style.cssText = estiloAba(t === tab);
    });
    if (tab === 'florestal' && !window._jurCarregado)   { carregarFlorestal(); window._jurCarregado = true; }
    if (tab === 'contratos-venda' && !window._cvCarregado) { initContratosVendaTab(); window._cvCarregado = true; }
    if (tab === 'contratos-venda-comercial' && !window._cvcCarregado) { initContratosVendaComercialTab(); window._cvcCarregado = true; }
    if (tab === 'contratos-troca' && !window._ctCarregado) { initContratosTrocaTab(document.getElementById('ct-root')); window._ctCarregado = true; }
  };
  window._jurCarregado = false;
  window._cvCarregado  = false;
  window._cvcCarregado = false;
  window._ctCarregado  = false;

  document.getElementById('btn-novo-c').onclick = () => _abrirFormContratoAsync(null);

  await carregarIndustria();
}

// ── Filtro client-side ────────────────────────────────────────────────────────

function filtrar() {
  const busca      = document.getElementById('busca-contratos')?.value.toLowerCase() || '';
  const jur        = window._jurAtivo;
  const mat        = document.getElementById('mat-filter')?.value || '';
  const status     = document.getElementById('status-filter')?.value || '';
  const modalidade = document.getElementById('modalidade-filter')?.value || '';
  const frete      = document.getElementById('frete-filter')?.value || '';
  let vis = 0;
  document.querySelectorAll('.card-contrato').forEach(card => {
    const matchB = !busca      || (card.dataset.search||'').includes(busca);
    const matchJ = !jur        || (card.dataset.jur||'') === jur;
    const matchM = !mat        || (card.dataset.material||'') === mat;
    const matchS = !status     || (card.dataset.status||'') === status;
    const matchMo= !modalidade || (card.dataset.modalidade||'') === modalidade;
    const matchF = !frete      || (card.dataset.frete||'') === frete;
    const ok = matchB && matchJ && matchM && matchS && matchMo && matchF;
    card.style.display = ok ? '' : 'none';
    if (ok) vis++;
  });
  const el = document.getElementById('contrato-count');
  if (el) el.textContent = vis + ' registro' + (vis !== 1 ? 's' : '');
}

function _atualizarChips() {
  document.querySelectorAll('.jur-chip').forEach(ch => {
    const ativo = ch.dataset.jur === window._jurAtivo;
    ch.style.background  = ativo ? 'var(--blue)'     : 'var(--blue-light)';
    ch.style.color       = ativo ? '#fff'             : 'var(--badge-blue-text)';
    ch.style.borderColor = ativo ? 'var(--blue)'     : 'var(--blue-mid)';
  });
  const cl = document.getElementById('jur-clear');
  if (cl) cl.style.display = window._jurAtivo ? '' : 'none';
}

window._setJur = (jur) => {
  window._jurAtivo = window._jurAtivo === jur ? null : jur;
  _atualizarChips();
  filtrar();
};

// ── FS Indústria ──────────────────────────────────────────────────────────────

async function carregarIndustria() {
  const el = document.getElementById('aba-industria');
  if (!el) return;
  try {
    const [contratos, fornecedores, jurs, filiais] = await Promise.all([
      api.contratos.listar(), api.fornecedores.listar(), api.florestal.jurListar(),
      api.filiais.listar(),
    ]);
    window._app.fornecedoresCache = fornecedores;
    window._app.jurCache = jurs;
    // Alimenta o cache global de filiais (window._app.filiaisCache) usado por
    // _getFiliais() no <select> de Filial ao adicionar/editar pedido — sem
    // isso, o dropdown ficava vazio a menos que o usuário já tivesse visitado
    // antes alguma outra tela que carregasse esse cache (Filiais, Análises,
    // COGS, Projeções etc.).
    window._app.filiaisCache = filiais;
    const fornMap = Object.fromEntries(fornecedores.map(f => [f.id, f]));
    const jurMap  = Object.fromEntries(jurs.map(j => [j.numero_jur, j]));
    _contratosCache = contratos;
    _fornMapCache   = fornMap;

    if (!contratos.length) {
      el.innerHTML = `<div class="empty-state">Nenhum contrato cadastrado.<br>
        <button class="btn btn-primary" style="margin-top:10px"
          onclick="document.getElementById('btn-novo-c').click()">+ Cadastrar primeiro contrato</button>
      </div>`;
      return;
    }

    // select de materiais
    const matSel = document.getElementById('mat-filter');
    if (matSel) {
      const mats = [...new Map(contratos.map(c => [c.material_codigo, c.material_descricao || c.material_codigo])).entries()]
        .sort((a, b) => a[1].localeCompare(b[1]));
      const curMat = matSel.value;
      matSel.innerHTML = '<option value="">Todos os materiais</option>' +
        mats.map(([cod, desc]) => `<option value="${esc(cod)}" ${cod === curMat ? 'selected' : ''}>${esc(desc)}</option>`).join('');
    }

    // chips JUR
    const jurNums = [...new Set(contratos.map(c => c.numero_jur).filter(Boolean))].sort();
    const chipsEl = document.getElementById('jur-chips');
    if (chipsEl) {
      chipsEl.innerHTML = jurNums.map(j => `
        <span class="jur-chip" data-jur="${esc(j)}" onclick="window._setJur('${esc(j)}')"
          style="padding:2px 10px;border-radius:12px;font-size:11px;font-weight:500;cursor:pointer;
                 background:var(--blue-light);color:var(--badge-blue-text);border:0.5px solid var(--blue-mid)">
          ${esc(j)}
        </span>`).join('');
    }

    const countEl = document.getElementById('contrato-count');
    if (countEl) countEl.textContent = contratos.length + ' contrato' + (contratos.length !== 1 ? 's' : '');

    el.innerHTML = contratos.map(c => {
      const forn = fornMap[c.fornecedor_id];
      const aliq = c.aliquota_imposto != null ? (c.aliquota_imposto*100).toFixed(2) : '9.25';
      const aliqFinalLabel = c.desconta_credito_pis_cofins
        ? ` (MATERIAL: ${(c.aliquota_efetiva*100).toFixed(2)}% — incide s/ ${((c.credito_pis_cofins_pct||0)*100).toFixed(0)}% do valor)`
        : '';
      const isIC = c.tipo_fornecimento === 'INTERCOMPANY';
      const statusBadge = c.status_contrato === 'ENCERRADO'
        ? `<span class="badge" style="background:var(--red-light);color:var(--badge-red-text);border:0.5px solid var(--red);font-size:10px">Encerrado</span>`
        : c.status_contrato === 'A_INICIAR'
        ? `<span class="badge" style="background:var(--amber-light);color:var(--badge-amber-text);border:0.5px solid var(--amber);font-size:10px">A iniciar</span>`
        : c.status_contrato === 'SUSPENSO'
        ? `<span class="badge" style="background:var(--badge-purple-bg);color:var(--badge-purple-text);border:0.5px solid var(--badge-purple-text);font-size:10px">Suspenso</span>`
        : '';
      const search = [
        forn?.nome||'', forn?.bp||'', c.numero_contrato, c.numero_jur||'',
        c.material_descricao||'', c.material_codigo, c.fazenda||'',
        jurMap[c.numero_jur]?.fazenda||'', jurMap[c.numero_jur]?.nome_fomentado||'',
        ...(c.pedidos||[]).map(p=>p.numero_pedido||''),
        ...(c.pedidos||[]).flatMap(p=>(p.ordens||[]).map(o=>o.numero_ordem)),
      ].join(' ').toLowerCase();

      return `
      <div class="card card-contrato" style="margin-bottom:10px"
           data-search="${esc(search)}" data-jur="${esc(c.numero_jur||'')}" data-material="${esc(c.material_codigo||'')}"
           data-status="${esc(c.status_contrato||'')}" data-modalidade="${esc(c.tipo_fornecimento||'')}" data-frete="${esc(c.modalidade_transporte||'')}">
        <div style="display:flex;align-items:flex-start;justify-content:space-between;gap:12px;margin-bottom:10px">
          <div style="flex:1">
            <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;margin-bottom:3px">
              ${c.numero_jur ? `<span class="badge badge-blue">${esc(c.numero_jur)}</span>` : ''}
              ${statusBadge}
              ${c.pre_contrato
                ? `<span class="badge" style="background:var(--amber-light);color:var(--badge-amber-text);border:0.5px solid var(--amber);font-size:10px">⚠ Pré-contrato</span>`
                : ''}
              ${isIC
                ? `<span class="badge" style="background:var(--green-light);color:var(--toast-success-text);border:0.5px solid var(--green);font-size:10px">Intercompany FS Florestal</span>`
                : `<span class="badge badge-gray" style="font-size:10px">Externo</span>`}
              <span style="font-weight:500;font-size:13px">${esc(forn?.nome || '—')}</span>
              ${c.quantidade_contrato ? `<span style="font-size:12px;color:var(--text2)">· ${fmtNum(c.quantidade_contrato)} ${esc(c.unidade_medida)}</span>` : ''}
            </div>
            <div style="font-size:12px;color:var(--text2)">
              ${esc(c.numero_contrato)} ·
              <span class="badge" style="font-size:10px">${esc(c.tipo)}</span>
              <span class="badge" style="margin-left:4px;font-size:10px">${esc(c.material_descricao||c.material_codigo)}</span>
              · R$ ${fmtDec(c.preco_material)}/${esc(c.unidade_medida)}
              · PIS/COFINS ${aliq}%${aliqFinalLabel}
            </div>
            <div style="font-size:11px;color:var(--text3);margin-top:2px">
              ${fmtData(c.data_inicio)} – ${fmtData(c.data_fim)}
              ${c.modalidade_transporte ? '· '+c.modalidade_transporte : ''}
              ${c.tem_colheita ? `· <span style="color:var(--text2);font-size:10px">Colheita</span>` : ''}
              ${c.tem_estradas ? `· <span style="color:var(--text2);font-size:10px">Estradas</span>` : ''}
              ${c.tem_bonificacao && c.tipo_bonificacao ? `· <span style="color:var(--amber);font-size:10px">★ Bônus ${{'MENSAL':'mensal','VOLUME_ACUMULADO':'por vol.','FIM_CONTRATO':'fim contr.'}[c.tipo_bonificacao]||''} R$ ${fmtDec(c.preco_bonificacao||0)}/m³${
                (c.filiais_bonificacao||'').trim() ? ` · só ${esc(c.filiais_bonificacao)}` : ''}</span>` : ''}
            </div>
            ${isIC && c.numero_jur && jurMap[c.numero_jur]?.fazenda
              ? `<span style="font-size:12px;color:var(--text2)">· ${esc(jurMap[c.numero_jur].fazenda)}</span>`
              : !isIC && c.fazenda
              ? `<span style="font-size:12px;color:var(--text2)">· ${esc(c.fazenda)}</span>`
              : ''}
          </div>
          <div style="display:flex;gap:6px;flex-shrink:0">
            <button class="btn btn-sm" onclick="window._editarContrato(${c.id})">Editar</button>
            <button class="btn btn-sm" style="color:var(--red)"
              onclick="window._excluirContrato(${c.id},'${esc(c.numero_contrato)}')">Excluir</button>
          </div>
        </div>

        <!-- Pedidos -->
        <div style="background:var(--bg2);border-radius:var(--radius);padding:10px">
          <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:8px">
            <span style="font-size:12px;font-weight:500;color:var(--text2)">
              Pedidos (${(c.pedidos||[]).length})
            </span>
            <button class="btn btn-sm btn-primary" onclick="window._novoPedido(${c.id})">+ Pedido</button>
          </div>
          ${!(c.pedidos||[]).length
            ? `<div class="text-muted" style="font-size:12px">Nenhum pedido cadastrado.</div>`
            : `<div style="overflow-x:auto"><table style="width:100%">
                <thead><tr>
                  <th>Filial</th><th>Nº Pedido</th>
                  <th>Período</th><th>Ordens</th><th></th>
                </tr></thead>
                <tbody>
                  ${(c.pedidos||[]).map(p=>`<tr>
                    <td><span class="badge badge-blue">${esc(p.filial)}</span></td>
                    <td class="text-muted">${esc(p.numero_pedido||'—')}</td>
                    <td class="text-muted" style="font-size:11px">${p.data_inicio ? fmtData(p.data_inicio)+'–'+fmtData(p.data_fim||'') : '—'}</td>
                    <td>
                      <div style="display:flex;gap:4px;flex-wrap:wrap;align-items:center">
                        ${(p.ordens||[]).map(o=>`
                          <span class="badge" style="font-family:var(--font-mono);cursor:pointer"
                            onclick="window._removerOrdem(${p.id},${o.id},'${o.numero_ordem}')">
                            ${esc(o.numero_ordem)} ×
                          </span>`).join('')}
                        <button class="btn btn-sm" style="padding:2px 8px;font-size:11px"
                          onclick="window._adicionarOrdem(${p.id})">+ Ordem</button>
                      </div>
                    </td>
                    <td style="text-align:right;white-space:nowrap">
                      <button class="btn btn-sm" onclick="window._editarPedido(${p.id},${c.id})">Editar</button>
                      <button class="btn btn-sm" style="color:var(--red);margin-left:4px"
                        onclick="window._excluirPedido(${p.id})">Excluir</button>
                    </td>
                  </tr>`).join('')}
                </tbody>
              </table></div>`
          }
        </div>
      </div>`;
    }).join('');

    requestAnimationFrame(() => filtrar());
  } catch (e) {
    el.innerHTML = `<div class="empty-state text-muted">Erro: ${e.message}</div>`;
  }
}

// ── Formulário Contrato FS Indústria ──────────────────────────────────────────

window._editarContrato  = async (id) => { const c = await api.contratos.detalhe(id); _abrirFormContratoAsync(c); };
window._excluirContrato = async (id, num) => {
  if (!confirm(`Excluir contrato ${num}?`)) return;
  try { await api.contratos.excluir(id); toast('Contrato excluído.'); await carregarIndustria(); }
  catch (e) { toast(e.message, 'error'); }
};

async function _abrirFormContratoAsync(c) {
  await Promise.all([
    window._app.materiaisCache?.length ? null
      : api.materiais.entradas().then(r => { window._app.materiaisCache = r; }).catch(() => { window._app.materiaisCache = []; }),
    window._app.jurCache
      ? null
      : api.florestal.jurListar().then(r => { window._app.jurCache = r; }).catch(() => { window._app.jurCache = []; }),
  ]);
  abrirFormContrato(c);
}

function abrirFormContrato(c) {
  const forns = window._app.fornecedoresCache || [];
  const jurs  = window._app.jurCache || [];
  const isIC  = c?.tipo_fornecimento === 'INTERCOMPANY';
  showModal(`
    <h3 style="margin:0 0 14px;font-size:15px">${c ? 'Editar contrato' : 'Novo contrato'}</h3>

    <div class="form-section full" style="margin-bottom:10px">Anexar contrato (PDF)</div>
    <div class="form-grid" style="margin-bottom:12px">
      <div class="form-group full">
        <label class="form-label">Arquivo do contrato (PDF)</label>
        <input type="file" id="c-pdf" accept="application/pdf,.pdf" onchange="window._onContratoPdfChange(this)" />
        <span id="c-pdf-nome" style="font-size:11px;color:var(--text2);display:block;margin-top:4px"></span>
        <span style="font-size:11px;color:var(--text3);display:block;margin-top:2px">
          O anexo é só para referência e não é salvo.
        </span>
      </div>
    </div>

    <div class="form-section full" style="margin-bottom:10px">Tipo de fornecimento</div>
    <div class="form-grid" style="margin-bottom:12px">
      <div class="form-group full" style="display:flex;gap:20px">
        <label style="display:flex;align-items:center;gap:8px;cursor:pointer;font-size:13px">
          <input type="radio" name="tipo-forn" id="tf-externo" value="EXTERNO"
            ${(!c || c.tipo_fornecimento==='EXTERNO')?'checked':''}
            onchange="window._onTipoFornChange('EXTERNO')" />
          <span><strong>Externo</strong> — fornecedor direto</span>
        </label>
        <label style="display:flex;align-items:center;gap:8px;cursor:pointer;font-size:13px">
          <input type="radio" name="tipo-forn" id="tf-ic" value="INTERCOMPANY"
            ${isIC?'checked':''}
            onchange="window._onTipoFornChange('INTERCOMPANY')" />
          <span><strong>Intercompany</strong> — FS Florestal vende para FS Indústria</span>
        </label>
      </div>
    </div>

    <div class="form-section full" style="margin-bottom:10px">Dados do contrato</div>
    <div class="form-grid" style="margin-bottom:10px">
      <div class="form-group full">
        <label class="checkbox-row" style="cursor:pointer;gap:10px">
          <input type="checkbox" id="c-pre" ${c?.pre_contrato ? 'checked' : ''} />
          <span>
            <strong>Em negociação / Pré-contrato</strong>
            <span style="font-size:11px;color:var(--text2);margin-left:6px">
              — Contrato ainda não formalizado no SAP. Permitido para projeções.
            </span>
          </span>
        </label>
        <label class="checkbox-row" style="cursor:pointer;gap:10px;margin-top:6px">
          <input type="checkbox" id="c-revisao" ${c?.projecao_em_revisao ? 'checked' : ''} />
          <span>
            <strong>Projeção em revisão</strong>
            <span style="font-size:11px;color:var(--text2);margin-left:6px">
              — Fora do corte automático do Saldo á Projetar. Desmarque quando o cadastro estiver certo.
            </span>
          </span>
        </label>
      </div>
    </div>
    <div class="form-grid">
      <div class="form-group">
        <label class="form-label">Fornecedor *</label>
        <select id="c-forn">
          <option value="">Selecione...</option>
          ${soFornecedores(forns, c?.fornecedor_id).map(f=>`<option value="${f.id}" ${f.id===c?.fornecedor_id?'selected':''}>${esc(f.nome)} (${esc(f.bp)})</option>`).join('')}
        </select>
      </div>
      <div class="form-group" id="jur-field-wrap"></div>
      <div class="form-group">
        <label class="form-label">Nº Contrato SAP</label>
        <input type="text" id="c-num" value="${esc(c?.numero_contrato||'')}" placeholder="ex: 4600000545" />
      </div>
      <div class="form-group">
        <label class="form-label">Tipo *</label>
        <select id="c-tipo">
          <option value="SPOT"     ${c?.tipo==='SPOT'    ?'selected':''}>SPOT</option>
          <option value="JURIDICO" ${c?.tipo==='JURIDICO'?'selected':''}>JURÍDICO</option>
        </select>
      </div>
      <div class="form-group">
        <label class="form-label">Status *</label>
        <select id="c-status">
          <option value="ATIVO"     ${(!c || c.status_contrato==='ATIVO'    )?'selected':''}>Ativo</option>
          <option value="A_INICIAR" ${c?.status_contrato==='A_INICIAR'?'selected':''}>A iniciar</option>
          <option value="SUSPENSO"  ${c?.status_contrato==='SUSPENSO' ?'selected':''}>Suspenso</option>
          <option value="ENCERRADO" ${c?.status_contrato==='ENCERRADO'?'selected':''}>Encerrado</option>
        </select>
      </div>
      <div class="form-group">
        <label class="form-label">Modalidade *</label>
        <select id="c-modal" onchange="window._onModalChange(this.value)">
          <option value="CIF" ${c?.modalidade_transporte==='CIF'?'selected':''}>CIF</option>
          <option value="FOB" ${c?.modalidade_transporte==='FOB'?'selected':''}>FOB</option>
        </select>
      </div>
      <div class="form-group">
        <label class="form-label">Data início *</label>
        <input type="date" id="c-ini" value="${c?.data_inicio||''}" />
      </div>
      <div class="form-group">
        <label class="form-label">Data fim *</label>
        <input type="date" id="c-fim" value="${c?.data_fim||''}" />
      </div>
      <div class="form-group full">
        <label class="form-label">Material *</label>
        <select id="c-mat-sel" onchange="window._onMatChange(this)">
          <option value="">Selecione o material...</option>
          ${(window._app.materiaisCache||[]).map(m =>
            '<option value="'+esc(m.codigo)+'" data-desc="'+esc(m.descricao)+'" data-um="'+esc(m.unidade_medida||'M3')+'"'
            +(m.codigo===(c?.material_codigo||'')||m.descricao===(c?.material_descricao||'')?'selected':'')
            +'>'+esc(m.descricao)+'</option>'
          ).join('')}
        </select>
        <input type="hidden" id="c-mat-cod"  value="${esc(c?.material_codigo||'')}" />
        <input type="hidden" id="c-mat-desc" value="${esc(c?.material_descricao||'')}" />
      </div>
      <div class="form-group">
        <label class="form-label">Unidade</label>
        <input type="text" id="c-um" value="${esc(c?.unidade_medida||'')}" disabled style="background:var(--bg2);cursor:default" placeholder="Automático" />
      </div>
      <div class="form-group">
        <label class="form-label">Preço material (R$) *</label>
        <input type="number" id="c-preco" value="${c?.preco_material||''}" step="0.01" />
      </div>
      <div class="form-group">
        <label class="form-label">Base IPCA</label>
        <input type="date" id="c-base-ipca" value="${c?.base_ipca||''}"
          title="Data-base para consulta do índice IPCA — usada para calcular o reajuste do preço do material." />
      </div>
      <div class="form-group">
        <label class="form-label">Quantidade contrato *</label>
        <input type="number" id="c-qtd" value="${c?.quantidade_contrato||''}" step="0.001" />
      </div>
      <div class="form-group">
        <label class="form-label">Cadência mensal (volume/mês)</label>
        <input type="number" id="c-cadencia" value="${c?.cadencia_mensal_m3||''}" step="0.001" placeholder="ex: 3000" />
      </div>
      <div class="form-group">
        <label class="form-label">Alíquota PIS/COFINS (%)</label>
        <input type="number" id="c-aliquota"
          value="${c?.aliquota_imposto!=null?(c.aliquota_imposto*100).toFixed(2):'9.25'}"
          step="0.01" min="0" max="100" oninput="window._atualizarAliquotaFinal()" />
      </div>
      <div class="form-group full">
        <label class="checkbox-row" style="cursor:pointer;gap:10px">
          <input type="checkbox" id="c-desconta-credito" ${c?.desconta_credito_pis_cofins?'checked':''}
            onchange="window._onCreditoPisCofinsChange(this.checked)" />
          <span>
            <strong>Descontar crédito de PIS/COFINS</strong>
            <span style="font-size:11px;color:var(--text2);margin-left:6px">
              — o PIS/COFINS passa a incidir apenas sobre a parcela do valor informada abaixo.
            </span>
          </span>
        </label>
      </div>
      <div id="credito-pis-cofins-details" style="${c?.desconta_credito_pis_cofins ? '' : 'display:none'}" class="form-group full">
        <div style="background:var(--bg2);border-radius:var(--radius);padding:12px;display:flex;gap:20px;align-items:flex-end;flex-wrap:wrap">
          <div class="form-group" style="margin:0">
            <label class="form-label" title="Parcela do valor sobre a qual o PIS/COFINS incide. Ex.: 85% = alíquota cheia aplicada a 85% do montante.">PIS/COFINS incide sobre (% do valor)</label>
            <input type="number" id="c-credito-pct"
              value="${c?.credito_pis_cofins_pct!=null?(c.credito_pis_cofins_pct*100).toFixed(2):'70'}"
              step="0.01" min="0" max="100" oninput="window._atualizarAliquotaFinal()" />
          </div>
          <div id="aliquota-final-preview" style="font-size:12px;color:var(--text2)"></div>
        </div>
      </div>

      <div class="form-section full">Custos inclusos</div>
      <div class="form-group full" style="display:flex;gap:20px;flex-wrap:wrap;align-items:center">
        <div style="display:flex;align-items:center;gap:8px">
          <label class="checkbox-row">
            <input type="checkbox" id="c-frete" ${c?.tem_frete?'checked':''} />
            Frete
          </label>
        </div>
        <label class="checkbox-row">
          <input type="checkbox" id="c-colh" ${c?.tem_colheita?'checked':''} />
          Colheita
        </label>
        <label class="checkbox-row">
          <input type="checkbox" id="c-estr" ${c?.tem_estradas?'checked':''} />
          Estradas
        </label>
        <label class="checkbox-row"><input type="checkbox" id="c-bonif"
          ${c?.tem_bonificacao?'checked':''}
          onchange="window._onBonifChange(this.checked)">Bonificação</label>
        <label style="display:flex;align-items:center;gap:6px;font-size:12px;color:var(--text2)"
          title="Lançamentos KOB1 de classe 'Outros' das ordens deste contrato passam a contar no elemento escolhido (realizado em Gestão de Custos de Entrada, Projeção e COGS). A classe de custo não muda para os outros contratos.">
          Outros (KOB1) contam como
          <select id="c-outros-como" style="width:auto">
            <option value="">Outros</option>
            <option value="COLHEITA" ${c?.outros_como==='COLHEITA'?'selected':''}>Colheita</option>
            <option value="ESTRADAS" ${c?.outros_como==='ESTRADAS'?'selected':''}>Estradas</option>
            <option value="FRETE"    ${c?.outros_como==='FRETE'   ?'selected':''}>Frete</option>
          </select>
        </label>
      </div>

      <!-- Detalhes de bonificação -->
      <div id="bonif-details" style="${c?.tem_bonificacao ? '' : 'display:none'}" class="form-group full">
        <div style="background:var(--bg2);border-radius:var(--radius);padding:12px;display:grid;grid-template-columns:1fr 1fr 1fr;gap:10px">
          <div class="form-group">
            <label class="form-label">Tipo de bonificação *</label>
            <select id="c-bonif-tipo" onchange="window._onBonifTipoChange(this.value)">
              <option value="">Selecione...</option>
              <option value="MENSAL"           ${c?.tipo_bonificacao==='MENSAL'          ?'selected':''}>Cadência mensal</option>
              <option value="VOLUME_ACUMULADO" ${c?.tipo_bonificacao==='VOLUME_ACUMULADO'?'selected':''}>A cada N m³ acumulados</option>
              <option value="FIM_CONTRATO"     ${c?.tipo_bonificacao==='FIM_CONTRATO'    ?'selected':''}>Fim do contrato</option>
            </select>
          </div>
          <div class="form-group" id="bonif-meta-row" style="${(!c?.tipo_bonificacao || c?.tipo_bonificacao==='FIM_CONTRATO') ? 'display:none' : ''}">
            <label class="form-label" id="bonif-meta-label">
              ${c?.tipo_bonificacao==='MENSAL' ? 'Meta mensal (m³)' : 'Meta por ciclo (m³)'}
            </label>
            <input type="number" id="c-bonif-meta" value="${c?.meta_volume_bonus||''}" step="0.001" placeholder="ex: 10000" />
          </div>
          <div class="form-group">
            <label class="form-label">Preço bonificação (R$/m³) *</label>
            <input type="number" id="c-bonif-preco" value="${c?.preco_bonificacao||''}" step="0.01" placeholder="ex: 5.00" />
          </div>
          <div class="form-group" style="grid-column:1/-1">
            <label class="form-label">
              Filiais com direito ao bônus
              <span style="font-weight:400;color:var(--text3)">— nenhuma marcada = todas as filiais</span>
            </label>
            <div id="c-bonif-filiais" style="display:flex;flex-wrap:wrap;gap:14px;padding:4px 0">
              ${_getFiliais().map(f => `
                <label class="checkbox-row" style="cursor:pointer;gap:6px;font-size:12px">
                  <input type="checkbox" class="c-bonif-filial" value="${esc(f.codigo)}"
                    ${_filiaisBonus(c).includes(f.codigo) ? 'checked' : ''} />
                  ${esc(f.codigo)} – ${esc(f.nome)}
                </label>`).join('')}
            </div>
            <div style="font-size:11px;color:var(--text3);margin-top:2px">
              Só o volume das filiais marcadas conta para a meta, e só elas recebem o bônus.
              A meta continua sendo a do contrato — não é dividida entre as filiais, então um
              bônus de Fim de Contrato com vínculo pode nunca atingir.
            </div>
          </div>
        </div>
        <div style="font-size:11px;color:var(--text3);margin-top:6px" id="bonif-hint"></div>
      </div>

      <div class="form-section full">Antecipação Financeira</div>
      <div class="form-grid">
        <div class="form-group">
          <label class="form-label">Valor de Antecipação Financeira (R$)</label>
          <input type="number" id="c-antecipacao" value="${c?.valor_antecipacao_financeira ?? ''}"
            step="0.01" placeholder="0,00" oninput="window._atualizarSaldoAntecipacao()" />
        </div>
        <div class="form-group">
          <label class="form-label">Valor Compensado (R$)</label>
          <input type="number" id="c-valor-comp" value="${c?.valor_compensado ?? ''}"
            step="0.01" placeholder="0,00" oninput="window._atualizarSaldoAntecipacao()" />
        </div>
        <div class="form-group">
          <label class="form-label">Parcela de Compensação (R$)</label>
          <input type="number" id="c-parcela-comp" value="${c?.parcela_compensacao ?? ''}"
            step="0.01" placeholder="0,00" />
        </div>
        <div class="form-group">
          <label class="form-label">Qtde. Parcelas</label>
          <input type="number" id="c-qtde-parcelas" value="${c?.qtde_parcelas ?? ''}"
            step="1" min="0" placeholder="0" />
        </div>
        <div class="form-group full" id="saldo-antecipacao-preview" style="font-size:12px;color:var(--text2)"></div>
      </div>

      <div class="form-group full">
        <label class="form-label">Observações</label>
        <textarea id="c-obs" rows="2">${esc(c?.observacoes||'')}</textarea>
      </div>

      <div class="form-section full">
        Pedidos filhos${c ? ` já cadastrados (${(c.pedidos||[]).length})` : ''}
        <span style="font-size:11px;font-weight:400;color:var(--text3)">— adicione já aqui ou depois pela lista</span>
      </div>
      ${c && (c.pedidos||[]).length ? `
        <div class="form-group full" style="font-size:12px;color:var(--text2);margin-bottom:4px">
          ${(c.pedidos||[]).map(p => `<span class="badge" style="margin:0 4px 4px 0">${esc(p.filial)} – ${esc(p.numero_pedido||'sem nº')}</span>`).join('')}
        </div>` : ''}
      <div class="form-group full" id="pedidos-novos-list"></div>
      <div class="form-group full">
        <button type="button" class="btn btn-sm" id="btn-add-pedido-novo">+ Pedido filho</button>
      </div>
    </div>
    <div style="display:flex;gap:8px;justify-content:flex-end;margin-top:14px">
      <button class="btn" onclick="closeModal()">Cancelar</button>
      <button class="btn btn-primary" id="btn-salvar-c">Salvar</button>
    </div>`, { width: '700px' });

  makeSearchableSelect('c-forn', 'Buscar fornecedor...');

  // ── Pedidos filhos a criar junto com o contrato ──────────────────────────
  const _pedidosNovos = [];
  const _renderPedidosNovos = () => {
    const wrap = document.getElementById('pedidos-novos-list');
    if (!wrap) return;
    wrap.innerHTML = _pedidosNovos.map((pn, i) => `
      <div style="display:grid;grid-template-columns:110px 140px 1fr 32px;gap:6px;align-items:center;margin-bottom:6px">
        <select data-i="${i}" data-f="filial" class="pn-input">
          ${_getFiliais().map(f=>`<option value="${f.codigo}" ${pn.filial===f.codigo?'selected':''}>${f.codigo} – ${f.nome}</option>`).join('')}
        </select>
        <input type="text" data-i="${i}" data-f="numero_pedido" class="pn-input" placeholder="Nº pedido" value="${esc(pn.numero_pedido)}" />
        <input type="text" data-i="${i}" data-f="ordens" class="pn-input" placeholder="Ordens (ex: 8000061, 8000062)" value="${esc(pn.ordens)}" />
        <button type="button" class="btn btn-sm" style="color:var(--red)" onclick="window._removerPedidoNovo(${i})">×</button>
      </div>`).join('');
    wrap.querySelectorAll('.pn-input').forEach(el => {
      el.oninput = el.onchange = () => {
        _pedidosNovos[+el.dataset.i][el.dataset.f] = el.value;
      };
    });
  };
  window._removerPedidoNovo = (i) => { _pedidosNovos.splice(i, 1); _renderPedidosNovos(); };
  document.getElementById('btn-add-pedido-novo').onclick = () => {
    _pedidosNovos.push({ filial: _getFiliais()[0]?.codigo || '', numero_pedido: '', ordens: '' });
    _renderPedidosNovos();
  };

  window._onMatChange = (sel) => {
    const opt = sel.options[sel.selectedIndex];
    document.getElementById('c-mat-cod').value  = opt.value;
    document.getElementById('c-mat-desc').value = opt.dataset.desc || '';
    if (opt.value) document.getElementById('c-um').value = opt.dataset.um || 'M3';
  };
  window._onCreditoPisCofinsChange = (checked) => {
    document.getElementById('credito-pis-cofins-details').style.display = checked ? '' : 'none';
    window._atualizarAliquotaFinal();
  };
  window._atualizarAliquotaFinal = () => {
    const aliq    = parseFloat(document.getElementById('c-aliquota').value) || 0;
    const credito = parseFloat(document.getElementById('c-credito-pct')?.value) || 0;
    const checked = document.getElementById('c-desconta-credito').checked;
    const el = document.getElementById('aliquota-final-preview');
    if (!el) return;
    // Espelha Contrato.aliquota_efetiva (core/models.py). Mudou junto em
    // 14/10/2026, de `× (1 − crédito)` para `× crédito`.
    el.textContent = checked
      ? `Alíquota final (MATERIAL): ${(aliq * credito/100).toFixed(3)}% `
        + `— é ${aliq.toFixed(3)}% aplicado a ${credito.toFixed(2)}% do valor. `
        + `Demais custos seguem ${aliq.toFixed(3)}% (alíquota cheia).`
      : '';
  };
  window._atualizarAliquotaFinal();
  window._atualizarSaldoAntecipacao = () => {
    const antecipacao = parseFloat(document.getElementById('c-antecipacao').value) || 0;
    const compensado   = parseFloat(document.getElementById('c-valor-comp').value) || 0;
    const el = document.getElementById('saldo-antecipacao-preview');
    if (!el) return;
    el.textContent = antecipacao
      ? `Saldo: R$ ${fmtValor(antecipacao - compensado)}`
      : '';
  };
  window._atualizarSaldoAntecipacao();
  window._onBonifChange = (checked) => {
    document.getElementById('bonif-details').style.display = checked ? '' : 'none';
    if (!checked) {
      document.getElementById('c-bonif-tipo').value  = '';
      document.getElementById('c-bonif-meta').value  = '';
      document.getElementById('c-bonif-preco').value = '';
    }
  };
  window._onBonifTipoChange = (tipo) => {
    const metaRow   = document.getElementById('bonif-meta-row');
    const metaLabel = document.getElementById('bonif-meta-label');
    const hint      = document.getElementById('bonif-hint');
    if (tipo === 'MENSAL') {
      metaRow.style.display = ''; metaLabel.textContent = 'Meta mensal (m³)';
      hint.textContent = 'Bonus pago no mês em que o fornecedor atingir a meta mensal do contrato.';
    } else if (tipo === 'VOLUME_ACUMULADO') {
      metaRow.style.display = ''; metaLabel.textContent = 'Meta por ciclo (m³)';
      hint.textContent = 'Bonus pago a cada vez que o volume acumulado atingir a meta. Reinicia após cada pagamento.';
    } else if (tipo === 'FIM_CONTRATO') {
      metaRow.style.display = 'none';
      hint.textContent = 'Bonus pago no último mês quando o fornecedor entregar 100% da quantidade contratada.';
    } else {
      metaRow.style.display = 'none'; hint.textContent = '';
    }
  };
  window._onContratoPdfChange = (input) => {
    const nomeEl = document.getElementById('c-pdf-nome');
    const arquivo = input.files?.[0];
    nomeEl.textContent = arquivo ? `Selecionado: ${arquivo.name}` : '';
  };
  window._onModalChange = (modal) => {
    const chk = document.getElementById('c-frete');
    chk.checked  = modal === 'FOB';
    chk.disabled = true;
  };
  window._onModalChange(c?.modalidade_transporte || 'CIF');

  window._onJurSelect = (num) => {
    const ini = document.getElementById('c-ini');
    const fim = document.getElementById('c-fim');
    const jur = (window._app.jurCache || []).find(j => j.numero_jur === num);
    const tipo = document.getElementById('c-tipo');
    const qtd  = document.getElementById('c-qtd');
    if (jur) {
      if (jur.data_inicio)        ini.value  = jur.data_inicio;
      if (jur.data_fim)           fim.value  = jur.data_fim;
      if (jur.volume_estimado_m3) qtd.value  = jur.volume_estimado_m3;
      ini.disabled  = true;
      fim.disabled  = true;
      tipo.value    = 'JURIDICO';
      tipo.disabled = true;
      qtd.disabled  = true;
    } else {
      ini.disabled  = false;
      fim.disabled  = false;
      tipo.disabled = false;
      qtd.disabled  = false;
    }
  };

  function _renderJurField(isIC, currentJur, currentFazenda = '') {
    const wrap = document.getElementById('jur-field-wrap');
    if (!wrap) return;
    const jurList = window._app.jurCache || [];
    if (isIC) {
      const opts = jurList.map(j => {
        const label = j.fazenda ? `${esc(j.fazenda)} — ${esc(j.numero_jur)}` : esc(j.numero_jur);
        return `<option value="${esc(j.numero_jur)}" ${j.numero_jur === currentJur ? 'selected' : ''}>${label}</option>`;
      }).join('');
      wrap.innerHTML = `
        <label class="form-label">Projeto Florestal (JUR)</label>
        <select id="c-jur" onchange="window._onJurSelect(this.value)">
          <option value="">— Nenhum JUR vinculado —</option>
          ${opts}
        </select>`;
      window._onJurSelect(currentJur);
    } else {
      wrap.innerHTML = `
        <label class="form-label">Nº JUR (Projeto Florestal)</label>
        <input type="text" id="c-jur-txt" value="${esc(currentJur)}" placeholder="ex: N0327"
          style="margin-bottom:8px" />
        <label class="form-label" style="margin-top:4px">Nome da Fazenda <span style="font-weight:400;color:var(--text3)">(opcional)</span></label>
        <input type="text" id="c-fazenda" value="${esc(currentFazenda)}" placeholder="ex: Fazenda Boa Vista" />`;
    }
  }

  window._onTipoFornChange = (tipo) => {
    const isIC = tipo === 'INTERCOMPANY';
    const curJur = document.getElementById('c-jur')?.value || document.getElementById('c-jur-txt')?.value || '';
    if (!isIC) {
      ['c-ini', 'c-fim', 'c-qtd'].forEach(id => {
        const el = document.getElementById(id);
        if (el) el.disabled = false;
      });
      const tipoSel = document.getElementById('c-tipo');
      if (tipoSel) tipoSel.disabled = false;
    }
    _renderJurField(isIC, curJur);
  };

  _renderJurField(isIC, c?.numero_jur || '', c?.fazenda || '');

  document.getElementById('btn-salvar-c').onclick = async () => {
    const fornId = parseInt(document.getElementById('c-forn').value);
    const numero = document.getElementById('c-num').value.trim();
    const preco  = parseFloat(document.getElementById('c-preco').value);
    const ini    = document.getElementById('c-ini').value;
    const fim    = document.getElementById('c-fim').value;
    const matCod = document.getElementById('c-mat-cod').value.trim();
    const qtdVal = parseFloat(document.getElementById('c-qtd').value);
    if (!fornId || !ini || !fim || !matCod || isNaN(preco) || isNaN(qtdVal)) {
      toast('Preencha os campos obrigatórios.', 'error'); return;
    }
    const aliqPct  = parseFloat(document.getElementById('c-aliquota').value);
    const tipoForn = document.querySelector('input[name="tipo-forn"]:checked')?.value || 'EXTERNO';

    const jurNum   = (document.getElementById('c-jur')?.value || document.getElementById('c-jur-txt')?.value || '').trim() || null;
    const jurEntry = jurNum ? (window._app.jurCache || []).find(j => j.numero_jur === jurNum) : null;
    const fazendaVal = document.getElementById('c-fazenda')?.value?.trim()
      || jurEntry?.fazenda
      || null;

    const body = {
      fornecedor_id: fornId,
      numero_jur:    jurNum,
      fazenda:       fazendaVal,
      numero_contrato: numero,
      tipo:          document.getElementById('c-tipo').value,
      modalidade_transporte: document.getElementById('c-modal').value,
      data_inicio: ini, data_fim: fim,
      material_codigo:    matCod,
      material_descricao: document.getElementById('c-mat-desc').value.trim() || null,
      unidade_medida:     document.getElementById('c-um').value.trim() || 'M3',
      preco_material:     preco,
      base_ipca:          document.getElementById('c-base-ipca').value || null,
      quantidade_contrato: qtdVal,
      cadencia_mensal_m3: (() => {
        const v = parseFloat(document.getElementById('c-cadencia')?.value);
        return isNaN(v) ? null : v;
      })(),
      aliquota_imposto:   isNaN(aliqPct) ? 0.0925 : aliqPct / 100,
      desconta_credito_pis_cofins: document.getElementById('c-desconta-credito').checked,
      credito_pis_cofins_pct: (() => {
        const v = parseFloat(document.getElementById('c-credito-pct')?.value);
        return isNaN(v) ? null : v / 100;
      })(),
      tipo_fornecimento:  tipoForn,
      status_contrato:    document.getElementById('c-status').value,
      pre_contrato:       document.getElementById('c-pre').checked,
      projecao_em_revisao: document.getElementById('c-revisao').checked,
      tem_bonificacao:    document.getElementById('c-bonif').checked,
      tipo_bonificacao:   document.getElementById('c-bonif-tipo')?.value || null,
      meta_volume_bonus:  parseFloat(document.getElementById('c-bonif-meta')?.value) || null,
      preco_bonificacao:  parseFloat(document.getElementById('c-bonif-preco')?.value) || null,
      filiais_bonificacao: (() => {
        if (!document.getElementById('c-bonif').checked) return null;
        const cods = [...document.querySelectorAll('#c-bonif-filiais .c-bonif-filial:checked')]
          .map(el => el.value);
        // Nenhuma marcada = TODAS as filiais (null) — o default retrocompatível.
        // Não confundir com "nenhuma filial recebe", que não é um estado possível.
        return cods.length ? cods.join(',') : null;
      })(),
      tem_frete:          document.getElementById('c-frete').checked,
      tem_colheita:        document.getElementById('c-colh').checked,
      preco_colheita_fixo: null,
      tem_estradas:        document.getElementById('c-estr').checked,
      preco_estradas_fixo: null,
      outros_como:         document.getElementById('c-outros-como').value || null,
      valor_antecipacao_financeira: parseFloat(document.getElementById('c-antecipacao').value) || null,
      parcela_compensacao:          parseFloat(document.getElementById('c-parcela-comp').value) || null,
      qtde_parcelas:                parseInt(document.getElementById('c-qtde-parcelas').value) || null,
      valor_compensado:             parseFloat(document.getElementById('c-valor-comp').value) || null,
      observacoes:        document.getElementById('c-obs').value.trim() || null,
    };
    try {
      const salvo = c ? await api.contratos.atualizar(c.id, body) : await api.contratos.criar(body);
      const contratoId = c ? c.id : salvo.id;

      let pedidosCriados = 0;
      for (const pn of _pedidosNovos) {
        if (!pn.filial) continue;
        const ordens = (pn.ordens || '').split(',').map(o => o.trim()).filter(Boolean);
        try {
          await api.pedidos.criar({
            contrato_id:   contratoId,
            filial:        pn.filial,
            numero_pedido: (pn.numero_pedido || '').trim() || null,
            ordens,
          });
          pedidosCriados++;
        } catch (e) {
          toast(`Pedido ${pn.numero_pedido || pn.filial}: ${e.message}`, 'error');
        }
      }

      closeModal();
      toast(`${c ? 'Contrato atualizado' : 'Contrato criado'}${pedidosCriados ? ` — ${pedidosCriados} pedido(s) adicionado(s)` : ''}.`);
      await carregarIndustria();
    } catch (e) { toast(e.message, 'error'); }
  };
}

// ── Pedidos ───────────────────────────────────────────────────────────────────

window._novoPedido    = (contratoId) => abrirFormPedido(null, contratoId);
window._editarPedido  = async (id) => { const p = await api.pedidos.detalhe(id); abrirFormPedido(p, p.contrato_id); };
window._excluirPedido = async (id) => {
  if (!confirm('Excluir este pedido?')) return;
  try { await api.pedidos.excluir(id); toast('Pedido excluído.'); await carregarIndustria(); }
  catch (e) { toast(e.message, 'error'); }
};

function abrirFormPedido(p, contratoId) {
  showModal(`
    <h3 style="margin:0 0 14px;font-size:15px">${p ? 'Editar pedido' : 'Novo pedido'}</h3>
    <div class="form-grid">
      <div class="form-group">
        <label class="form-label">Filial *</label>
        <select id="p-filial">
          ${_getFiliais().map(f=>`<option value="${f.codigo}" ${p?.filial===f.codigo?'selected':''}>${f.codigo} – ${f.nome}</option>`).join('')}
        </select>
      </div>
      <div class="form-group">
        <label class="form-label">Nº Pedido</label>
        <input type="text" id="p-num" value="${esc(p?.numero_pedido||'')}" placeholder="ex: 4700022716" />
      </div>
      <div class="form-group">
        <label class="form-label">Cadência de bônus</label>
        <input type="number" id="p-cadencia" min="1" step="1"
          value="${p?.cadencia_bonus ?? ''}" placeholder="1, 2, 3..." />
        <span style="font-size:10px;color:var(--text3)">
          Contratos "A cada N m³ acumulados" (qual bloco de bônus) e "Fim do
          contrato" (qual ciclo do contrato) que este pedido cobre. Vazio = não
          atribuído (aparece em "Sem cadência"). Filtra a aba Bonificação.
        </span>
      </div>
      <div class="form-group full">
        <label class="form-label">Ordens de produção (separadas por vírgula)</label>
        <input type="text" id="p-ordens" value="${p ? (p.ordens||[]).map(o=>o.numero_ordem).join(', ') : ''}"
          placeholder="ex: 8000061, 8000062" />
      </div>
    </div>
    <div style="display:flex;gap:8px;justify-content:flex-end;margin-top:14px">
      <button class="btn" onclick="closeModal()">Cancelar</button>
      <button class="btn btn-primary" id="btn-salvar-p">Salvar</button>
    </div>`, { width: '500px' });

  document.getElementById('btn-salvar-p').onclick = async () => {
    const ordens = document.getElementById('p-ordens').value
      .split(',').map(o=>o.trim()).filter(Boolean);
    const body = {
      contrato_id:   contratoId,
      filial:        document.getElementById('p-filial').value,
      numero_pedido: document.getElementById('p-num').value.trim() || null,
      // Vazio tem de virar null, nao 0: 0 nao e' cadencia nenhuma e o backend
      // guarda inteiro positivo.
      cadencia_bonus: parseInt(document.getElementById('p-cadencia').value, 10) || null,
      ordens,
    };
    try {
      if (p) await api.pedidos.atualizar(p.id, body);
      else   await api.pedidos.criar(body);
      closeModal(); toast(p ? 'Pedido atualizado.' : 'Pedido criado.');
      await carregarIndustria();
    } catch (e) { toast(e.message, 'error'); }
  };
}

// ── Ordens ────────────────────────────────────────────────────────────────────

window._adicionarOrdem = (pedidoId) => {
  showModal(`
    <h3 style="margin:0 0 12px;font-size:15px">Adicionar ordem de produção</h3>
    <div class="form-group">
      <label class="form-label">Número da ordem *</label>
      <input type="text" id="inp-ordem" placeholder="ex: 8000061" autofocus />
    </div>
    <div style="display:flex;gap:8px;justify-content:flex-end;margin-top:12px">
      <button class="btn" onclick="closeModal()">Cancelar</button>
      <button class="btn btn-primary" id="btn-add-ordem">Adicionar</button>
    </div>`, { width: '360px' });

  const inp = document.getElementById('inp-ordem');
  document.getElementById('btn-add-ordem').onclick = async () => {
    const num = inp.value.trim();
    if (!num) { toast('Informe o número.', 'error'); return; }
    try {
      await api.pedidos.adicionarOrdem(pedidoId, { numero_ordem: num });
      closeModal(); toast(`Ordem ${num} adicionada.`); await carregarIndustria();
    } catch (e) { toast(e.message, 'error'); }
  };
  inp.addEventListener('keydown', e => { if(e.key==='Enter') document.getElementById('btn-add-ordem').click(); });
};

window._removerOrdem = async (pedidoId, ordemId, num) => {
  if (!confirm(`Remover ordem ${num}?`)) return;
  try { await api.pedidos.removerOrdem(pedidoId, ordemId); toast('Ordem removida.'); await carregarIndustria(); }
  catch (e) { toast(e.message, 'error'); }
};

// ── Importação SAP ────────────────────────────────────────────────────────────

window._abrirImportSAP = function() {
  let arquivo = null;
  showModal(`
    <h3 style="margin:0 0 8px;font-size:15px">Importar contratos — formato SAP</h3>
    <p style="font-size:12px;color:var(--text2);margin-bottom:12px;line-height:1.6">
      Arquivo no formato exportado do SAP.<br>
      <strong>Uma linha = um pedido filho.</strong> Colunas esperadas:
      Centro, Nº JUR, Nº Contrato, N° Pedido, Fornecedor (BP), Fazenda/Origem,
      Municipio, Inicio Vlidade, Fim da validade, Texto breve material,
      UM pedido, Preço Bruto, Qtd. Contrato, Quantidade do Pedido, Ordem 1, Ordem 2...
    </p>
    <div class="drop-zone" id="drop-sap">
      <p style="font-weight:500;margin-bottom:8px">Arraste o arquivo .xlsx aqui</p>
      <button class="btn btn-sm" onclick="document.getElementById('file-sap').click()">Selecionar</button>
      <input type="file" id="file-sap" accept=".xlsx" style="display:none" />
      <div id="fname-sap" style="font-size:11px;color:var(--text2);margin-top:6px"></div>
    </div>
    <div id="log-sap" style="margin-top:12px"></div>
    <div style="display:flex;gap:8px;justify-content:flex-end;margin-top:14px">
      <button class="btn" onclick="closeModal()">Fechar</button>
      <button class="btn btn-primary" id="btn-exec-sap" disabled>Importar</button>
    </div>`, { width: '560px' });

  const drop = document.getElementById('drop-sap');
  const inp  = document.getElementById('file-sap');
  const onFile = (f) => {
    if (!f.name.endsWith('.xlsx')) { toast('Apenas .xlsx', 'error'); return; }
    arquivo = f;
    document.getElementById('fname-sap').textContent = f.name;
    document.getElementById('btn-exec-sap').disabled = false;
  };
  inp.onchange = (e) => e.target.files[0] && onFile(e.target.files[0]);
  drop.ondragover  = (e) => { e.preventDefault(); drop.classList.add('over'); };
  drop.ondragleave = ()  => drop.classList.remove('over');
  drop.ondrop      = (e) => { e.preventDefault(); drop.classList.remove('over'); e.dataTransfer.files[0] && onFile(e.dataTransfer.files[0]); };

  document.getElementById('btn-exec-sap').onclick = async () => {
    if (!arquivo) return;
    const btn = document.getElementById('btn-exec-sap');
    btn.disabled = true; btn.textContent = 'Importando...';
    const log = document.getElementById('log-sap');
    try {
      const r = await api.importar.contratosSAP(arquivo);
      log.innerHTML = `
        <div style="font-size:12px;background:var(--bg2);border-radius:var(--radius);padding:12px;line-height:1.8">
          <div style="font-weight:500;color:${r.sucesso?'var(--green)':'var(--amber)'}">
            ${r.sucesso ? '✓ Importação concluída' : '⚠ Concluída com avisos'}
          </div>
          <div>Contratos inseridos: <strong style="color:var(--green)">${r.contratos_inseridos}</strong></div>
          <div>Contratos atualizados: <strong style="color:var(--blue)">${r.contratos_atualizados}</strong></div>
          <div>Pedidos criados: <strong>${r.pedidos_criados}</strong></div>
          ${r.erros?.length ? '<div style="margin-top:8px;color:var(--red)">'+r.erros.map(e=>`• ${esc(e)}`).join('<br>')+'</div>' : ''}
        </div>`;
      toast(`Importado: ${r.contratos_inseridos} novos, ${r.contratos_atualizados} atualizados`);
      await carregarIndustria();
    } catch (e) {
      log.innerHTML = `<div style="color:var(--red);font-size:12px">Erro: ${esc(e.message)}</div>`;
    } finally {
      btn.disabled = false; btn.textContent = 'Importar';
    }
  };
};

// ── Aba: Projeto Florestal ─────────────────────────────────────────

async function carregarFlorestal() {
  const busca = document.getElementById('busca-jur')?.value || '';
  const el    = document.getElementById('aba-florestal');
  if (!el) return;
  try {
    const jurs = await api.florestal.jurListar(busca ? { busca } : {});

    const countEl = document.getElementById('jur-fl-count');
    if (countEl) countEl.textContent = jurs.length + ' registro' + (jurs.length !== 1 ? 's' : '');

    if (!jurs.length) {
      el.innerHTML = '<div class="empty-state">Nenhum contrato JUR cadastrado.<br>' +
        '<button class="btn btn-primary" style="margin-top:10px" onclick="window._novoJur()">+ Cadastrar primeiro JUR</button></div>';
      return;
    }

    el.innerHTML = jurs.map(j => {
      return `
      <div class="card" style="margin-bottom:8px">
        <div style="display:flex;align-items:flex-start;justify-content:space-between;gap:10px">
          <div style="flex:1">
            <div style="display:flex;align-items:center;gap:6px;margin-bottom:4px">
              <span class="badge badge-green">${esc(j.numero_jur)}</span>
              <span style="font-weight:500;font-size:13px">${esc(j.nome_fomentado || '—')}</span>
            </div>
            <div style="font-size:12px;color:var(--text2)">
              ${j.fazenda ? esc(j.fazenda) : '<span style="color:var(--text3)">Fazenda não informada</span>'}
            </div>
            <div style="font-size:11px;color:var(--text3);margin-top:3px">
              ${j.area_hectares ? fmtNum(j.area_hectares)+' ha' : '—'}
              · Vol. est.: <strong>${j.volume_estimado_m3 ? fmtNum(j.volume_estimado_m3)+' m³' : '—'}</strong>
              ${j.inventario?.length ? `· Inventário: ${j.inventario.length} talhão(ões)` : ''}
              · ${fmtData(j.data_inicio)} – ${fmtData(j.data_fim)}
            </div>
          </div>
          <div style="display:flex;gap:6px;flex-shrink:0">
            <button class="btn btn-sm btn-primary" data-readonly-ok onclick="window._saldoJur(${j.id})">Ver saldo</button>
            <button class="btn btn-sm" onclick="window._editarJur(${j.id})">Editar</button>
            <button class="btn btn-sm" style="color:var(--red)"
              onclick="window._excluirJur(${j.id},'${esc(j.numero_jur)}')">Excluir</button>
          </div>
        </div>
      </div>`;
    }).join('');
  } catch (e) {
    el.innerHTML = `<div class="empty-state text-muted">Erro: ${esc(e.message)}</div>`;
  }
}
window._carregarFlorestal = carregarFlorestal;
window._carregarFlorestalDebounced = debounce(carregarFlorestal, 300);

window._novoJur    = () => _abrirFormJur(null);
window._editarJur  = async (id) => { const j = await api.florestal.jurDetalhe(id); _abrirFormJur(j); };
window._excluirJur = async (id, num) => {
  if (!confirm(`Excluir JUR ${num}?`)) return;
  try { await api.florestal.jurExcluir(id); toast('JUR excluído.'); carregarFlorestal(); }
  catch (e) { toast(e.message, 'error'); }
};

window._saldoJur = async (id) => {
  showModal('<div class="loading">Carregando saldo...</div>', { width: '620px' });
  try {
    const s      = await api.florestal.jurSaldo(id);
    const pct    = s.pct_realizado;
    const barW   = Math.min(pct, 100);
    const barColor = pct >= 90 ? 'var(--red)' : pct >= 60 ? 'var(--amber)' : 'var(--green)';
    document.getElementById('modal-box').innerHTML = `
      <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:16px">
        <div>
          <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap">
            <span class="badge badge-green">${esc(s.numero_jur)}</span>
            ${s.fazenda ? `<span style="font-size:13px;color:var(--text2)">— ${esc(s.fazenda)}</span>` : ''}
          </div>
          <div style="font-size:12px;color:var(--text2);margin-top:3px">${esc(s.fornecedor_nome)}</div>
          <div style="font-size:11px;color:var(--text3)">${fmtData(s.data_inicio)} – ${fmtData(s.data_fim)}</div>
        </div>
        <button class="btn btn-sm" data-readonly-ok onclick="closeModal()">Fechar</button>
      </div>
      <div class="metric-row" style="grid-template-columns:repeat(4,1fr);margin-bottom:14px">
        <div class="metric">
          <div class="metric-label">Estimado</div>
          <div class="metric-value">${fmtNum(s.volume_estimado_m3)}</div>
          <div class="metric-sub">m³</div>
        </div>
        <div class="metric">
          <div class="metric-label">Saído (ZSD033N)</div>
          <div class="metric-value" style="color:var(--blue)">${fmtNum(s.total_saido)}</div>
          <div class="metric-sub">${pct.toFixed(1)}% do estimado</div>
        </div>
        <div class="metric">
          <div class="metric-label">Recebido (ZCP015)</div>
          <div class="metric-value" style="color:var(--green)">${fmtNum(s.total_recebido)}</div>
          <div class="metric-sub">FS Indústria</div>
        </div>
        <div class="metric">
          <div class="metric-label">Saldo</div>
          <div class="metric-value" style="color:${s.saldo < 0 ? 'var(--red)' : 'var(--text)'}">${fmtNum(s.saldo)}</div>
          <div class="metric-sub ${s.divergencia_ic !== 0 ? 'text-muted' : ''}">
            ${s.divergencia_ic !== 0 ? `Divergência: ${fmtNum(Math.abs(s.divergencia_ic))} m³` : 'Sem divergência'}
          </div>
        </div>
      </div>
      <div style="height:6px;background:var(--bg2);border-radius:3px;margin-bottom:14px;overflow:hidden">
        <div style="height:100%;width:${barW}%;background:${barColor};border-radius:3px;transition:width .4s"></div>
      </div>
      ${s.destinos?.length ? `
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px">
        <div>
          <div style="font-size:11px;font-weight:600;color:var(--text3);text-transform:uppercase;letter-spacing:.06em;margin-bottom:6px">Destinos (ZSD033N)</div>
          <table><thead><tr><th>BP</th><th>Destino</th><th style="text-align:right">Volume</th></tr></thead>
          <tbody>
            ${s.destinos.map(d => `<tr>
              <td style="font-family:var(--font-mono);font-size:11px">${esc(d.bp_cliente)}</td>
              <td>${esc(d.nome_cliente)}</td>
              <td style="text-align:right">${fmtNum(d.volume_saido)} m³</td>
            </tr>`).join('')}
          </tbody></table>
        </div>
        ${s.entrada_por_filial?.length ? `
        <div>
          <div style="font-size:11px;font-weight:600;color:var(--text3);text-transform:uppercase;letter-spacing:.06em;margin-bottom:6px">Entrada por filial (ZCP015)</div>
          <table><thead><tr><th>Filial</th><th style="text-align:right">Volume</th></tr></thead>
          <tbody>
            ${s.entrada_por_filial.map(f => `<tr>
              <td><span class="badge badge-blue">${esc(f.filial||'—')}</span></td>
              <td style="text-align:right">${fmtNum(f.volume)} m³</td>
            </tr>`).join('')}
          </tbody></table>
        </div>` : ''}
      </div>` : '<div class="empty-state text-muted" style="padding:16px">Nenhum romaneio importado para este JUR ainda.</div>'}
    `;
  } catch (e) {
    document.getElementById('modal-box').innerHTML =
      `<div class="empty-state text-muted" style="padding:20px">${esc(e.message)}<br>
       <button class="btn" style="margin-top:10px" data-readonly-ok onclick="closeModal()">Fechar</button></div>`;
  }
};

function _abrirFormJur(c) {
  const forns = window._app.fornecedoresCache || [];
  showModal(`
    <h3 style="margin:0 0 14px;font-size:15px">${c ? 'Editar' : 'Novo'} ContratoJUR</h3>
    <div class="form-grid">
      <div class="form-group">
        <label class="form-label">Nº JUR *</label>
        <input type="text" id="jur-num" value="${esc(c?.numero_jur||'')}" placeholder="ex: N0327" />
      </div>
      <div class="form-group">
        <label class="form-label">Contraparte</label>
        <input type="text" id="jur-fomentado" value="${esc(c?.nome_fomentado||'')}" placeholder="Nome da contraparte" />
      </div>
      <div class="form-group">
        <label class="form-label">Fazenda</label>
        <input type="text" id="jur-faz" value="${esc(c?.fazenda||'')}" placeholder="ex: Fazenda Mano Julio" />
      </div>
      <div class="form-group">
        <label class="form-label">Área (ha) <span id="jur-area-origem" class="text-muted" style="font-weight:400"></span></label>
        <input type="number" id="jur-area" value="${c?.area_hectares||''}" step="0.01" />
      </div>
      <div class="form-group">
        <label class="form-label">Volume estimado (m³) <span id="jur-vol-origem" class="text-muted" style="font-weight:400"></span></label>
        <input type="number" id="jur-vol" value="${c?.volume_estimado_m3||''}" step="0.001" />
      </div>
      <div class="form-group">
        <label class="form-label">Data início</label>
        <input type="date" id="jur-ini" value="${c?.data_inicio||''}" />
      </div>
      <div class="form-group">
        <label class="form-label">Data fim</label>
        <input type="date" id="jur-fim" value="${c?.data_fim||''}" />
      </div>
      <div class="form-group full">
        <label class="form-label">Observações</label>
        <textarea id="jur-obs" rows="2">${esc(c?.observacoes||'')}</textarea>
      </div>
      <div class="form-group">
        <label class="form-label">Projeto no SGF</label>
        <input type="text" id="jur-sgf" list="jur-sgf-lista" maxlength="30" value="${esc(c?.projeto_sgf||'')}"
          placeholder="${esc(c?.projeto_sgf_efetivo || 'ex: AUT3')}" style="text-transform:uppercase" />
        <datalist id="jur-sgf-lista">
          ${(c?.projetos_sgf || []).map(p => `<option value="${esc(p.codigo)}">${esc(p.nome || '')}</option>`).join('')}
        </datalist>
        <div style="font-size:11px;color:var(--text3);margin-top:3px">
          ${c?.projeto_sgf_efetivo
            ? `Transportado vem do SGF: <strong>${esc(c.projeto_sgf_efetivo)}${c.projeto_sgf_nome ? ' – ' + esc(c.projeto_sgf_nome) : ''}</strong>
               ${c.projeto_sgf_origem === 'nome da fazenda' ? '(achado pelo nome da fazenda)' : ''}`
            : 'Vazio: usa o projeto do SGF com o mesmo nome da fazenda.'}
        </div>
      </div>
      <div class="form-group">
        <label class="form-label">Bloqueio de transporte padrão (%)</label>
        ${c
          ? `<input type="number" id="jur-lim-tra" value="${c.limite_transporte_pct ?? ''}" placeholder="—" readonly tabindex="-1"
               title="Alterado no Portal de Campo (Dashboard, linha da fazenda)" style="background:var(--bg2);color:var(--text2);cursor:not-allowed" />`
          : `<input type="number" id="jur-lim-tra" min="1" max="300" step="0.1" value="" placeholder="ex.: 90" />`}
        <div style="font-size:11px;color:var(--text3);margin-top:3px">Ao chegar nesse % transportado, o talhão é bloqueado para apontamento.
          ${c ? 'Alterado no Portal de Campo.' : 'Depois de criado, é alterado no Portal de Campo.'}</div>
      </div>
      <div class="form-group full">
        <div style="display:flex;align-items:center;gap:8px;margin-bottom:6px">
          <label class="form-label" style="margin:0">Inventário da fazenda (por talhão)</label>
          <button type="button" class="btn btn-sm" id="btn-jur-inv-add" style="margin-left:auto">+ Talhão</button>
        </div>
        <div style="font-size:11px;color:var(--text3);margin-bottom:6px">
          Com talhões cadastrados, a área e o volume estimado do JUR passam a ser os totais do inventário.
          <strong>Transportado</strong> = medido na FS Indústria (ZCP015) + medido pelos clientes externos (Medição Clientes) — detalhe em Relatórios → Operação de Colheita ·
          <strong>Conversão</strong> = volume do inventário ÷ transportado ·
          <strong>Limites</strong> vazios usam o padrão do JUR ·
          <strong>Colhido, arrastado, estoque, status e bloqueio</strong> são editados no Portal de Campo e chegam pela ponte;
          aqui ficam o talhão, a área e o volume do inventário. Talhão criado no Portal aparece aqui depois da sincronização.
        </div>
        <div style="max-height:340px;overflow:auto;border:1px solid var(--border);border-radius:var(--radius)">
          <table style="width:100%;border-collapse:collapse;font-size:12px;min-width:1400px">
            <thead style="position:sticky;top:0;background:var(--bg2);z-index:1">
              <tr>
                ${[['Talhão', 'left'], ['Área (ha)'], ['Vol. Inv. (m³/ha)'], ['Vol. Inv. (m³)'], ['Colhido (m³)'],
                   ['Arrastado (m³)'], ['Estoque (m³)'], ['Transportado (m³)'], ['Transp. (m³/ha)'],
                   ['Conversão'], ['Status', 'left'], ['Bloq. transp. (%)'],
                   ['Apontamento', 'left']]
                  .map(([r, al]) => `<th style="padding:5px 6px;text-align:${al || 'right'};font-weight:500;white-space:nowrap">${r}</th>`).join('')}
                <th style="width:28px"></th>
              </tr>
            </thead>
            <tbody id="jur-inv-corpo"></tbody>
            <tfoot id="jur-inv-total"></tfoot>
          </table>
        </div>
      </div>
    </div>
    <div style="display:flex;gap:8px;justify-content:flex-end;margin-top:14px">
      <button class="btn" onclick="closeModal()">Cancelar</button>
      <button class="btn btn-primary" id="btn-salvar-jur">Salvar</button>
    </div>`, { width: '1180px' });

  // ── Inventário por talhão ──────────────────────────────────────────────
  _invTransportado = c?.transportado_por_talhao || {};
  const corpo = document.getElementById('jur-inv-corpo');
  const inpCel = 'width:100%;height:26px;font-size:12px;box-sizing:border-box';
  // Status do talhão: só muda no Portal de Campo (29/11/2026) — aqui é
  // leitura; talhão novo nasce "Em pé".
  const rotuloStatus = (k) => (_STATUS_TALHAO.find(([s]) => s === (k || 'EM_PE')) || [k, k])[1];
  const novaLinha = (t = {}) => {
    const tr = document.createElement('tr');
    tr.className = 'jur-inv-linha';
    const num = (cls, v, w = 80) => `<td style="padding:3px 4px"><input type="number" class="${cls}" step="0.01" min="0" value="${v ?? ''}" style="${inpCel};text-align:right;min-width:${w}px"></td>`;
    // Colhido, arrastado e estoque são editados na aplicação online (quem
    // está no campo) e chegam pela ponte: no talhão que já existe, só leitura.
    // Talhão novo aceita o valor inicial.
    const doCampo = (cls, v, w = 86) => !t.talhao ? num(cls, v, w)
      : `<td style="padding:3px 4px"><input type="number" class="${cls}" value="${v ?? ''}" readonly tabindex="-1"
           title="Editado no Portal de Campo (Dashboard)" placeholder="—"
           style="${inpCel};text-align:right;min-width:${w}px;background:var(--bg2);color:var(--text2);cursor:not-allowed"></td>`;
    const calc = (cls) => `<td style="padding:3px 6px;text-align:right;white-space:nowrap" class="${cls}">—</td>`;
    tr.innerHTML = `
      <td style="padding:3px 4px"><input type="text" class="inv-talhao" maxlength="30" value="${esc(t.talhao || '')}" placeholder="ex: 049" style="${inpCel};min-width:64px"></td>
      ${num('inv-area', t.area_ha, 70)}
      ${num('inv-vol', t.volume_m3_ha, 70)}
      ${calc('inv-total')}
      ${doCampo('inv-colhido', t.colhido_m3)}
      ${doCampo('inv-arrastado', t.arrastado_m3)}
      ${doCampo('inv-estoque', t.estoque_m3)}
      ${calc('inv-transp')}
      ${calc('inv-transp-ha')}
      ${calc('inv-conv')}
      <td style="padding:3px 6px;white-space:nowrap;color:var(--text2);cursor:help;min-width:110px"
          title="O status do talhão é alterado só no Portal de Campo (Operação de Colheita) e chega aqui pela ponte">${esc(rotuloStatus(t.status))}</td>
      ${doCampo('inv-lim-tra', t.limite_transporte_pct, 64)}
      <td style="padding:3px 6px;white-space:nowrap" class="inv-apont">—</td>
      <td style="padding:3px 4px;text-align:center"><button type="button" class="btn btn-sm inv-del" title="Remover talhão" style="padding:0 6px;color:var(--red)">×</button></td>`;
    tr.querySelectorAll('input, select').forEach(i => { i.oninput = _recalcularInventario; i.onchange = _recalcularInventario; });
    tr.querySelector('.inv-del').onclick = () => { tr.remove(); _recalcularInventario(); };
    corpo.appendChild(tr);
    return tr;
  };
  (c?.inventario || []).forEach(t => novaLinha(t));
  // Limite padrão do JUR muda a dica e o bloqueio dos talhões sem limite próprio.
  document.getElementById('jur-lim-tra').oninput = _recalcularInventario;
  document.getElementById('btn-jur-inv-add').onclick = () => {
    novaLinha().querySelector('.inv-talhao').focus();
    _recalcularInventario();
  };
  _recalcularInventario();

  document.getElementById('btn-salvar-jur').onclick = async () => {
    const num = document.getElementById('jur-num').value.trim().toUpperCase();
    if (!num) { toast('Preencha o Nº JUR.', 'error'); return; }
    const inventario = [];
    for (const tr of document.querySelectorAll('.jur-inv-linha')) {
      const talhao = tr.querySelector('.inv-talhao').value.trim().toUpperCase();
      const area   = parseFloat(tr.querySelector('.inv-area').value);
      const vol    = parseFloat(tr.querySelector('.inv-vol').value);
      if (!talhao && isNaN(area) && isNaN(vol)) continue;  // linha em branco
      if (!talhao)           { toast('Inventário: informe o talhão de todas as linhas.', 'error'); return; }
      if (!(area > 0))       { toast(`Talhão ${talhao}: informe a área (ha).`, 'error'); return; }
      if (isNaN(vol) || vol < 0) { toast(`Talhão ${talhao}: informe o volume (m³/ha).`, 'error'); return; }
      if (inventario.some(i => i.talhao === talhao)) { toast(`Talhão ${talhao} repetido.`, 'error'); return; }
      const opc = (cls) => { const v = parseFloat(tr.querySelector(cls).value); return isNaN(v) ? null : v; };
      const colhido = opc('.inv-colhido'), arrastado = opc('.inv-arrastado'), estoque = opc('.inv-estoque');
      if ((colhido ?? 0) < 0 || (arrastado ?? 0) < 0 || (estoque ?? 0) < 0) {
        toast(`Talhão ${talhao}: volume negativo.`, 'error'); return;
      }
      const limTra = opc('.inv-lim-tra');
      if (limTra !== null && (limTra < 1 || limTra > 300)) {
        toast(`Talhão ${talhao}: bloqueio de transporte deve ficar entre 1% e 300%.`, 'error'); return;
      }
      inventario.push({ talhao, area_ha: area, volume_m3_ha: vol, colhido_m3: colhido,
                        arrastado_m3: arrastado, estoque_m3: estoque,
                        limite_transporte_pct: limTra });
    }
    const pctJur = (id) => { const v = parseFloat(document.getElementById(id).value); return isNaN(v) ? null : v; };
    const body = {
      inventario,
      limite_transporte_pct: pctJur('jur-lim-tra'),
      projeto_sgf:        document.getElementById('jur-sgf').value.trim().toUpperCase(),
      numero_jur:         num,
      nome_fomentado:     document.getElementById('jur-fomentado').value.trim() || null,
      fazenda:            document.getElementById('jur-faz').value.trim() || null,
      area_hectares:      parseFloat(document.getElementById('jur-area').value) || null,
      volume_estimado_m3: parseFloat(document.getElementById('jur-vol').value) || null,
      data_inicio:        document.getElementById('jur-ini').value || null,
      data_fim:           document.getElementById('jur-fim').value || null,
      observacoes:        document.getElementById('jur-obs').value.trim() || null,
    };
    try {
      if (c) await api.florestal.jurAtualizar(c.id, body);
      else   await api.florestal.jurCriar(body);
      closeModal();
      toast(c ? 'JUR atualizado.' : 'JUR criado.');
      carregarFlorestal();
    } catch (e) { toast(e.message, 'error'); }
  };
}

// Totais do inventário no modal do JUR. Com algum talhão preenchido, a área e
// o volume estimado do JUR viram os totais (só leitura) — o servidor grava o
// mesmo (core/views/florestal.py::_gravar_inventario).
// Etapas da operação no talhão (core/models.py::InventarioTalhao.STATUS), na
// ordem em que acontecem.
const _STATUS_TALHAO = [
  ['EM_PE', 'Em pé'], ['DERRUBANDO', 'Derrubando'], ['DERRUBADO', 'Derrubado'],
  ['ARRASTANDO', 'Arrastando'], ['ARRASTADO', 'Arrastado'], ['PICANDO', 'Picando'],
  ['TRANSPORTANDO', 'Transportando'], ['FINALIZADO', 'Finalizado'],
];
// {talhão: m³ transportado no SGF} do JUR aberto no modal.
let _invTransportado = {};

function _recalcularInventario() {
  const r2 = (n, c = 2) => Math.round(n * 10 ** c) / 10 ** c;
  const t = { area: 0, vol: 0, colhido: 0, arrastado: 0, estoque: 0, transp: 0, volComTransp: 0, n: 0,
              temColhido: false, temArrastado: false, temEstoque: false };
  document.querySelectorAll('.jur-inv-linha').forEach(tr => {
    const v = (cls) => parseFloat(tr.querySelector(cls).value);
    const a = v('.inv-area'), ha = v('.inv-vol'), colhido = v('.inv-colhido'), arrastado = v('.inv-arrastado');
    const estoque = v('.inv-estoque');
    const talhao = tr.querySelector('.inv-talhao').value.trim().toUpperCase();
    const transp = Number(_invTransportado[talhao] || 0);
    const ok = a > 0 && ha >= 0;
    const volInv = ok ? a * ha : null;
    const set = (cls, txt, cor) => { const el = tr.querySelector(cls); el.textContent = txt; el.style.color = cor || ''; };
    set('.inv-total', ok ? fmtNum(r2(volInv, 3)) : '—');
    set('.inv-transp', transp ? fmtNum(r2(transp, 3)) : '—');
    set('.inv-transp-ha', transp && a > 0 ? fmtNum(r2(transp / a)) : '—');
    set('.inv-conv', transp && ok ? fmtNum(r2(volInv / transp, 4)) : '—');
    // Tolerância: o limite do talhão ou, vazio, o padrão do JUR (dica no campo).
    const padraoTra = document.getElementById('jur-lim-tra')?.value || '';
    tr.querySelector('.inv-lim-tra').placeholder = padraoTra ? `${padraoTra} (JUR)` : '—';
    const limTra = parseFloat(tr.querySelector('.inv-lim-tra').value || padraoTra);
    const apont = tr.querySelector('.inv-apont');
    if (!ok || isNaN(limTra)) {
      apont.innerHTML = '<span style="color:var(--text3)">sem limite</span>';
    } else {
      const teto = volInv * limTra / 100;
      apont.innerHTML = transp >= teto
        ? `<span class="badge badge-red" title="Transportado ${fmtNum(r2(100 * transp / volInv, 1))}% — limite ${fmtNum(limTra)}%">Bloqueado</span>`
        : `<span class="badge badge-green" title="Faltam ${fmtNum(r2(teto - transp, 3))} m³ até o bloqueio (${fmtNum(limTra)}%)">Liberado</span>
           <span style="font-size:11px;color:var(--text3)">${fmtNum(r2(teto - transp, 0))} m³</span>`;
    }
    if (ok) {
      t.area += a; t.vol += volInv; t.n++;
      t.transp += transp;
      if (transp) t.volComTransp += volInv;
    }
    if (!isNaN(colhido)) { t.colhido += colhido; t.temColhido = true; }
    if (!isNaN(arrastado)) { t.arrastado += arrastado; t.temArrastado = true; }
    if (!isNaN(estoque)) { t.estoque += estoque; t.temEstoque = true; }
  });
  const totalEl = document.getElementById('jur-inv-total');
  const areaEl = document.getElementById('jur-area');
  const volEl = document.getElementById('jur-vol');
  if (!totalEl || !areaEl || !volEl) return;
  const area = t.area, vol = t.vol, n = t.n;
  const td = 'padding:5px 6px;text-align:right;font-weight:600;border-top:2px solid var(--border);white-space:nowrap';
  totalEl.innerHTML = n ? `
    <tr>
      <td style="${td};text-align:left">${n} talhão(ões)</td>
      <td style="${td}">${fmtNum(r2(area))}</td>
      <td style="${td}" title="Média ponderada pela área">${fmtNum(r2(vol / area))}</td>
      <td style="${td}">${fmtNum(r2(vol, 3))}</td>
      <td style="${td}">${t.temColhido ? fmtNum(r2(t.colhido, 3)) : '—'}</td>
      <td style="${td}">${t.temArrastado ? fmtNum(r2(t.arrastado, 3)) : '—'}</td>
      <td style="${td}">${t.temEstoque ? fmtNum(r2(t.estoque, 3)) : '—'}</td>
      <td style="${td}">${fmtNum(r2(t.transp, 3))}</td>
      <td style="${td}">${fmtNum(r2(t.transp / area))}</td>
      <td style="${td}" title="Só os talhões que já têm transporte: inventário deles ÷ transportado">${t.transp ? fmtNum(r2(t.volComTransp / t.transp, 4)) : '—'}</td>
      <td colspan="5" style="border-top:2px solid var(--border)"></td>
    </tr>`
    : `<tr><td colspan="15" style="padding:10px;text-align:center;color:var(--text3)">
         Nenhum talhão — área e volume estimado ficam como informados acima.</td></tr>`;
  const doInventario = n > 0;
  [areaEl, volEl].forEach(el => {
    el.readOnly = doInventario;
    el.style.background = doInventario ? 'var(--bg2)' : '';
  });
  if (doInventario) {
    areaEl.value = Math.round(area * 10000) / 10000;
    volEl.value  = Math.round(vol * 1000) / 1000;
  }
  document.getElementById('jur-area-origem').textContent = doInventario ? '(do inventário)' : '';
  document.getElementById('jur-vol-origem').textContent  = doInventario ? '(do inventário)' : '';
}

// ── Exportação de contratos ───────────────────────────────────────────────────

window._toggleExportMenu = (ev) => {
  ev.stopPropagation();
  const menu = document.getElementById('export-menu');
  if (!menu) return;
  menu.style.display = menu.style.display === 'none' ? '' : 'none';
  const close = () => { menu.style.display = 'none'; document.removeEventListener('click', close); };
  if (menu.style.display !== 'none') document.addEventListener('click', close);
};

function _contratosVisiveis() {
  const busca = document.getElementById('busca-contratos')?.value.toLowerCase() || '';
  const jur   = window._jurAtivo;
  const mat   = document.getElementById('mat-filter')?.value || '';
  return _contratosCache.filter(c => {
    const forn   = _fornMapCache[c.fornecedor_id];
    const search = [forn?.nome||'', forn?.bp||'', c.numero_contrato, c.numero_jur||'',
                    c.material_descricao||'', c.material_codigo, c.fazenda||''].join(' ').toLowerCase();
    return (!busca || search.includes(busca))
        && (!jur   || (c.numero_jur||'') === jur)
        && (!mat   || (c.material_codigo||'') === mat);
  });
}

const _HEADERS = [
  'Nº Contrato SAP','Nº JUR','Fornecedor','BP Fornecedor','Fazenda',
  'Status','Tipo','Tipo Fornecimento','Material Código','Material Descrição',
  'Data Início Contrato','Data Fim Contrato','Modalidade Transporte',
  'Preço Material (R$/un)','Alíquota Imposto (%)','Qtd. Contratada','Unidade Medida',
  'Tem Frete','Tem Colheita','Preço Colheita Fixo',
  'Tem Estradas','Preço Estradas Fixo',
  'Tem Bonificação','Tipo Bonificação','Preço Bonificação (R$/m³)','Filiais Bonificação',
  'Tarifa — Filial','Tarifa — Modalidade','Tarifa — Preço (R$/m³)',
  'Tarifa — Data Início','Tarifa — Data Fim',
];

function _contratoRow(c) {
  const forn = _fornMapCache[c.fornecedor_id];
  const n = (v) => v != null ? String(v).replace(',', '.') : '';
  const b = (v) => v ? 'Sim' : 'Não';
  return [
    c.numero_contrato||'',
    c.numero_jur||'',
    forn?.nome||'',
    forn?.bp||'',
    c.fazenda||'',
    c.status_contrato||'',
    c.tipo||'',
    c.tipo_fornecimento||'',
    c.material_codigo||'',
    c.material_descricao||'',
    fmtData(c.data_inicio),
    fmtData(c.data_fim),
    c.modalidade_transporte||'',
    n(c.preco_material),
    n(c.aliquota_imposto != null ? (c.aliquota_imposto*100).toFixed(4) : ''),
    n(c.quantidade_contrato),
    c.unidade_medida||'',
    b(c.tem_frete),
    b(c.tem_colheita),
    n(c.preco_colheita_fixo),
    b(c.tem_estradas),
    n(c.preco_estradas_fixo),
    b(c.tem_bonificacao),
    c.tipo_bonificacao||'',
    n(c.preco_bonificacao),
    c.filiais_bonificacao||'',
  ];
}

window._exportContratos = async (formato) => {
  document.getElementById('export-menu').style.display = 'none';
  const lista = _contratosVisiveis();
  if (!lista.length) { toast('Nenhum contrato visível para exportar.', 'error'); return; }

  const date = new Date().toISOString().slice(0, 10);

  if (formato === 'csv') {
    try {
      const rows = [_HEADERS, ...lista.map(_contratoRow)];
      const csv  = rows.map(r => r.map(v => `"${String(v).replace(/"/g,'""')}"`).join(';')).join('\r\n');
      const blob = new Blob(['﻿' + csv], { type: 'text/csv;charset=utf-8' });
      const salvo = await salvarComoNativo(blob, `contratos_${date}.csv`, 'csv', 'CSV');
      if (salvo) toast(`${lista.length} contratos exportados (CSV).`);
    } catch (e) { toast('Erro ao gerar CSV: ' + e.message, 'error'); }
  } else {
    try {
      const ids = lista.map(c => c.id).join(',');
      const token = getToken();
      const resp = await fetch(`/contratos/exportar-xlsx?ids=${ids}`, {
        headers: token ? { Authorization: `Token ${token}` } : {},
      });
      if (!resp.ok) throw new Error(await resp.text());
      const blob = await resp.blob();
      const salvo = await salvarComoNativo(blob, `contratos_${date}.xlsx`, 'xlsx', 'Excel');
      if (salvo) toast(`${lista.length} contratos exportados (Excel).`);
    } catch (e) { toast('Erro ao gerar Excel: ' + e.message, 'error'); }
  }
};
