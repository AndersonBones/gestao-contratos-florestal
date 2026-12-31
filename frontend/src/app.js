// Primeiro import: embrulha o fetch antes de qualquer tela buscar dados.
import { marcarCarregando, novaTela } from './carregamento.js';
import { api } from './api.js';
import { getAuth, setAuth, clearAuth } from './auth.js';
import { secaoDaRota, SECAO_DA_ROTA } from './secoes.js';
import { esc } from './lib/formatar.js';
import { iniciarIndicadorSuite } from './lib/indicador_suite.js';
import { ativarColunas } from './lib/colunas.js';
// renderFlorestal moved into contratos.js

// ── Globals ───────────────────────────────────────────────────────────────

window._app = { fornecedoresCache: [] };

// ── Debounce ──────────────────────────────────────────────────────────────
// Utilitário compartilhado pra buscas em telas de listagem — evita disparar
// API + reconstrução completa da tabela a cada tecla digitada.
export function debounce(fn, wait = 300) {
  let timer;
  return function (...args) {
    clearTimeout(timer);
    timer = setTimeout(() => fn.apply(this, args), wait);
  };
}

// ── Salvar arquivo (diálogo nativo "Salvar como") ────────────────────────────
// Abre o diálogo nativo de salvar (plugin dialog do Tauri, injetado como
// window.__TAURI__.dialog por causa de withGlobalTauri em tauri.conf.json —
// sem bundler no frontend, então usa o global em vez de import de pacote npm)
// e escreve o arquivo via comando Rust próprio (save_file, ver
// src-tauri/src/lib.rs). Troca o padrão `<a download>` antigo, que no
// WebView2 do app desktop salva direto numa pasta padrão sem perguntar nada.
// Retorna false se o usuário cancelar o diálogo (nada foi salvo).
export async function salvarComoNativo(blob, nomeSugerido, extensao, nomeFiltro) {
  const path = await window.__TAURI__.dialog.save({
    defaultPath: nomeSugerido,
    filters: [{ name: nomeFiltro, extensions: [extensao] }],
  });
  if (!path) return false;
  await window.__TAURI__.core.invoke('save_file', { path, conteudoBase64: await _base64DoBlob(blob) });
  return true;
}

// Baixa um arquivo do backend e abre o "Salvar como" do Windows. Toda
// exportação passa por aqui ou por salvarComoNativo: NUNCA navegar para a URL
// de download (location.href / <a download>) — no WebView2 o arquivo cai
// direto em Downloads, sem a pessoa escolher a pasta.
export async function baixarComoNativo(url, nomeSugerido, extensao, nomeFiltro) {
  const resp = await fetch(url);
  if (!resp.ok) throw new Error((await resp.text()) || `HTTP ${resp.status}`);
  return salvarComoNativo(await resp.blob(), nomeSugerido, extensao, nomeFiltro);
}

// "Baixar template" de Contratos e Fornecedores.
window._baixarTemplateCadastro = async () => {
  try {
    if (await baixarComoNativo('/download/template-cadastro', 'template_cadastro_biomassa.xlsx', 'xlsx', 'Excel')) {
      toast('Template salvo.');
    }
  } catch (e) {
    toast('Erro ao baixar o template: ' + e.message, 'error');
  }
};

async function _base64DoBlob(blob) {
  const bytes = new Uint8Array(await blob.arrayBuffer());
  let binary = '';
  const CHUNK = 0x8000; // evita "Maximum call stack size exceeded" em arquivos grandes
  for (let i = 0; i < bytes.length; i += CHUNK) {
    binary += String.fromCharCode.apply(null, bytes.subarray(i, i + CHUNK));
  }
  return btoa(binary);
}

// Copia texto puro para a área de transferência.
//
// Caminho 1 — navigator.clipboard.writeText. Funciona no app sem plugin nenhum:
// a página vem de http://127.0.0.1:8765, e 127.0.0.1 é origem confiável pela
// exceção de localhost, então o WebView2 dá isSecureContext=true e expõe a API;
// a permissão clipboard-write é concedida sozinha ao documento ativo (só a
// LEITURA pergunta). Nada disso passa pela ACL do Tauri —
// src-tauri/capabilities/default.json governa `invoke`, e isto é API do
// WebView, não plugin.
//
// Caminho 2 — <textarea> + execCommand, para quando o 1 rejeita de verdade:
// documento sem foco (DevTools destacado, ou a janela-espelho com o foco),
// clipboard do Windows travado por outro processo (gerenciador de clipboard,
// RDP com redirecionamento), ou a tela aberta fora do app pelo IP da rede — aí
// não é contexto seguro e navigator.clipboard nem existe.
//
// O textarea vai para document.body de propósito: dentro de #screen-root o
// MutationObserver de _observarSomenteLeitura o desabilitaria antes do
// select(), e a cópia quebraria justamente no modo somente-leitura, que é o de
// quem mais usa botão de copiar.
//
// Devolve { ok, via, erro } — quem chama AVISA. Cópia que falha calada é o pior
// resultado possível: a pessoa cola adiante o que já estava na área de
// transferência, achando que é o que acabou de copiar.
export async function copiarTexto(texto) {
  let motivo = '';
  if (navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(texto);
      return { ok: true, via: 'clipboard' };
    } catch (e) {
      motivo = `${e.name || 'Erro'}: ${e.message}`;
    }
  } else {
    motivo = 'navigator.clipboard indisponível (contexto não seguro?)';
  }
  const ativo = document.activeElement;
  const ta = document.createElement('textarea');
  ta.value = texto;
  ta.setAttribute('readonly', '');
  ta.style.cssText = 'position:fixed;top:0;left:0;width:1px;height:1px;padding:0;border:0;opacity:0';
  document.body.appendChild(ta);
  try {
    ta.select();
    ta.setSelectionRange(0, texto.length);
    // execCommand devolve FALSE em vez de lançar quando o navegador recusa.
    return document.execCommand('copy')
      ? { ok: true, via: 'execCommand' }
      : { ok: false, erro: motivo || 'execCommand("copy") recusado' };
  } catch (e) {
    return { ok: false, erro: motivo || `${e.name}: ${e.message}` };
  } finally {
    ta.remove();
    if (ativo?.focus) ativo.focus();
  }
}

// ── Toast ─────────────────────────────────────────────────────────────────

let _toastTimer = null;
export function toast(msg, type = 'success') {
  const el = document.getElementById('toast');
  el.textContent = msg;
  el.className = `toast ${type}`;
  clearTimeout(_toastTimer);
  _toastTimer = setTimeout(() => el.classList.add('hidden'), 3200);
}

// ── Modal ─────────────────────────────────────────────────────────────────

export function showModal(html, optsOrClose) {
  const overlay = document.getElementById('modal-overlay');
  const box     = document.getElementById('modal-box');
  // aceita showModal(html, fn) ou showModal(html, { width, onClose })
  const opts    = typeof optsOrClose === 'function' ? { onClose: optsOrClose } : (optsOrClose || {});
  box.innerHTML = html;
  box.style.width    = opts.width || '560px';
  box.style.maxWidth = opts.width || '560px';
  overlay.classList.remove('hidden');
  if (opts.onClose) overlay._onClose = opts.onClose;
  overlay.onclick = (e) => { if (e.target === overlay) closeModal(); };
}

export function closeModal() {
  const overlay = document.getElementById('modal-overlay');
  overlay.classList.add('hidden');
  document.getElementById('modal-box').innerHTML = '';
  if (overlay._onClose) { overlay._onClose(); overlay._onClose = null; }
}

// 17 telas montam o rodape do modal com onclick="closeModal()" inline. Handler
// inline e' avaliado no escopo GLOBAL, e um export de modulo nao esta' la' —
// sem esta linha, todo botao "Cancelar" do app lanca ReferenceError e nao
// fecha nada (so' o clique no overlay funcionava).
window.closeModal = closeModal;

// ── Searchable select ─────────────────────────────────────────────────────
/**
 * Transforma um <select> em um campo pesquisável.
 * Esconde o <select> original (mantido para leitura de valor via .value),
 * insere um input de busca e uma lista flutuante filtrada.
 * Dispara 'change' no <select> ao selecionar uma opção.
 */
export function makeSearchableSelect(selectId, placeholder = 'Buscar...') {
  const sel = document.getElementById(selectId);
  if (!sel) return;

  const opts = Array.from(sel.options);

  // Wrapper posicionado
  const wrap = document.createElement('div');
  wrap.style.cssText = 'position:relative';
  sel.parentNode.insertBefore(wrap, sel);
  sel.style.display = 'none';
  wrap.appendChild(sel);

  // Input de busca
  const inp = document.createElement('input');
  inp.type = 'text';
  inp.placeholder = placeholder;
  inp.autocomplete = 'off';
  inp.style.cssText = 'width:100%;box-sizing:border-box';
  wrap.insertBefore(inp, sel);

  // Lista flutuante
  const list = document.createElement('div');
  list.style.cssText =
    'position:absolute;z-index:1200;background:var(--bg);border:1px solid var(--border);' +
    'border-radius:var(--radius);max-height:220px;overflow-y:auto;width:100%;display:none;' +
    'box-shadow:0 4px 14px var(--shadow);top:calc(100% + 2px);left:0';
  wrap.appendChild(list);

  const _render = (q) => {
    const lq = q.toLowerCase();
    const filtered = opts.filter(o => !o.value || o.text.toLowerCase().includes(lq));
    list.innerHTML = filtered.map(o =>
      `<div data-val="${esc(o.value)}"
        style="padding:6px 10px;font-size:13px;cursor:${o.value ? 'pointer' : 'default'};
               color:${o.value ? 'var(--text)' : 'var(--text3)'};white-space:nowrap;overflow:hidden;text-overflow:ellipsis"
        onmouseover="this.style.background='var(--bg2)'"
        onmouseout="this.style.background=''"
        onmousedown="event.preventDefault()">
        ${esc(o.text)}
      </div>`
    ).join('');
    list.style.display = filtered.length ? '' : 'none';
  };

  const _pick = (val) => {
    sel.value = val;
    sel.dispatchEvent(new Event('change', { bubbles: true }));
    const found = opts.find(o => String(o.value) === String(val));
    inp.value = found && found.value ? found.text : '';
    list.style.display = 'none';
  };

  list.addEventListener('click', e => {
    const item = e.target.closest('[data-val]');
    if (item) _pick(item.dataset.val);
  });

  inp.addEventListener('focus', () => _render(inp.value));
  inp.addEventListener('input', () => _render(inp.value));
  inp.addEventListener('blur',  () => setTimeout(() => { list.style.display = 'none'; }, 160));

  // Sincronizar valor inicial (edição)
  if (sel.value) {
    const cur = opts.find(o => String(o.value) === String(sel.value));
    if (cur) inp.value = cur.text;
  }
}

// ── Confirm dialog ────────────────────────────────────────────────────────

export function confirm(msg) {
  return new Promise(resolve => {
    showModal(`
      <div class="modal-header"><h3>Confirmar</h3></div>
      <div class="modal-body"><p style="font-size:14px">${msg}</p></div>
      <div class="modal-footer">
        <button class="btn" id="conf-no">Cancelar</button>
        <button class="btn btn-danger" id="conf-yes">Confirmar</button>
      </div>
    `);
    document.getElementById('conf-no').onclick  = () => { closeModal(); resolve(false); };
    document.getElementById('conf-yes').onclick = () => { closeModal(); resolve(true);  };
  });
}

// ── Importação em lote (clientes / materiais) ─────────────────────────────
window._importarCadastro = async function(tipo) {
  const { showModal, closeModal } = await import('./app.js');
  const configs = {
    clientes: {
      titulo:  'Importar Clientes',
      instrucao: 'Use o template Excel, aba <strong>Clientes</strong>. Uma linha por cliente.',
      fn:      (a) => api.importar.clientes(a),
      campos:  'BP do Cliente *, Nome do Cliente *, Tipo (INTERNO/EXTERNO), Status',
    },
    materiais: {
      titulo:  'Importar Materiais',
      instrucao: 'Use o template Excel, abas <strong>Materiais Entrada</strong> e <strong>Materiais Venda</strong>.',
      fn:      (a) => api.importar.materiais(a),
      campos:  'Código SAP *, Descrição *',
    },
  };
  const cfg = configs[tipo];
  if (!cfg) return;

  let arquivo = null;
  showModal(`
    <h3 style="margin:0 0 8px;font-size:15px">${cfg.titulo}</h3>
    <p style="font-size:12px;color:var(--text2);margin-bottom:12px;line-height:1.6">
      ${cfg.instrucao}<br>
      <span style="font-size:11px;color:var(--text3)">Colunas: ${cfg.campos}</span>
    </p>
    <div class="drop-zone" id="drop-import-cadastro">
      <p style="font-weight:500;margin-bottom:8px">Arraste o arquivo .xlsx aqui</p>
      <button class="btn btn-sm" onclick="document.getElementById('file-import-cadastro').click()">Selecionar</button>
      <input type="file" id="file-import-cadastro" accept=".xlsx" style="display:none" />
      <div id="fname-import-cadastro" style="font-size:11px;color:var(--text2);margin-top:6px"></div>
    </div>
    <div id="log-import-cadastro" style="margin-top:12px"></div>
    <div style="display:flex;gap:8px;justify-content:flex-end;margin-top:14px">
      <button class="btn" onclick="closeModal()">Fechar</button>
      <button class="btn btn-primary" id="btn-exec-import-cadastro" disabled>Importar</button>
    </div>`, { width: '500px' });

  const drop = document.getElementById('drop-import-cadastro');
  const inp  = document.getElementById('file-import-cadastro');

  const onFile = (f) => {
    if (!f.name.endsWith('.xlsx')) { return; }
    arquivo = f;
    document.getElementById('fname-import-cadastro').textContent = f.name;
    document.getElementById('btn-exec-import-cadastro').disabled = false;
  };

  inp.onchange = (e) => e.target.files[0] && onFile(e.target.files[0]);
  drop.ondragover  = (e) => { e.preventDefault(); drop.classList.add('over'); };
  drop.ondragleave = ()  => drop.classList.remove('over');
  drop.ondrop      = (e) => { e.preventDefault(); drop.classList.remove('over');
    e.dataTransfer.files[0] && onFile(e.dataTransfer.files[0]); };

  document.getElementById('btn-exec-import-cadastro').onclick = async () => {
    if (!arquivo) return;
    const btn = document.getElementById('btn-exec-import-cadastro');
    btn.disabled = true; btn.textContent = 'Importando...';
    const log = document.getElementById('log-import-cadastro');
    try {
      const r = await cfg.fn(arquivo);

      // Formatar resultado — suporta resultado flat ou por chave
      let html = '';
      if (r.resultado) {
        // materiais: resultado.entrada + resultado.venda
        html = Object.entries(r.resultado).map(([k, v]) =>
          `<div><strong>${k}</strong>: ${v.inseridos} inseridos, ${v.atualizados} atualizados
           ${v.erros?.length ? '<br><span style="color:var(--red)">'+v.erros.join('<br>')+'</span>' : ''}</div>`
        ).join('');
      } else {
        html = `${r.inseridos} inseridos, ${r.atualizados} atualizados
          ${r.erros?.length ? '<br><span style="color:var(--red)">'+r.erros.join('<br>')+'</span>' : ''}`;
      }

      log.innerHTML = `<div style="font-size:12px;background:var(--bg2);border-radius:var(--radius);
        padding:10px;line-height:1.8">
        <div style="font-weight:500;color:${r.sucesso?'var(--green)':'var(--amber)'}">
          ${r.sucesso ? '✓ Importação concluída' : '⚠ Concluída com avisos'}
        </div>${html}</div>`;

      // Recarregar a lista da tela atual
      if (typeof window._carregarClientes === 'function') window._carregarClientes();
      if (typeof carregarEntradas === 'function') { carregarEntradas(); carregarVendas(); }
    } catch (e) {
      log.innerHTML = `<div style="color:var(--red);font-size:12px">Erro: ${e.message}</div>`;
    } finally {
      btn.disabled = false; btn.textContent = 'Importar';
    }
  };
};

// ── Screen state persistence ──────────────────────────────────────────────────
export { screenState } from './state.js';

// ── Tabs ──────────────────────────────────────────────────────────────────────

const ROUTE_LABELS = {
  'filiais':                     'Filiais',
  'usuarios':                    'Usuários',
  'fornecedores':                'Parceiros de Negócio',
  'contratos':                   'Contratos',
  'clientes':                    'Clientes',
  'materiais':                   'Materiais',
  'fatores-conversao-florestal': 'Fat. Conversão',
  'contas-contabeis':            'Contas Contábeis',
  'tabela-frete':                'Tabela Frete',
  'prestacao-servico':           'Prest. Serviço',
  'projecoes':                   'Proj. Compra',
  'atualizacao-bases':           'Atualização das bases',
  'kob1':                        'KOB1',
  'zcp015':                      'ZCP015',
  'zsd033n':                     'ZSD033N',
  'fbl1n':                       'FBL1N',
  'zmm172':                      'ZMM172',
  'sgf':                         'SGF',
  'medicao-clientes':            'Medição Clientes',
  'gestao-contratos':            'Gestão Contratos',
  'analises':                    'Custos Entrada',
  'operacao-colheita':           'Op. Colheita',
  'home':                        'Início',
};

let _tabs       = [];   // [{id, route, label}]
let _activeTabId = null;
let _nextTabId   = 1;
const _tabEls    = {};  // id → DOM element

function _renderTabBar() {
  const bar = document.getElementById('tab-bar');
  if (!bar) return;
  bar.innerHTML = _tabs.map(t => `
    <div class="tab-item${t.id === _activeTabId ? ' active' : ''}"
         onclick="window._switchGuia(${t.id})"
         title="${t.label}">
      <span style="max-width:130px;overflow:hidden;text-overflow:ellipsis">${t.label}</span>
      ${_tabs.length > 1
        ? `<button class="tab-close" onclick="event.stopPropagation();window._closeGuia(${t.id})">×</button>`
        : ''}
    </div>`
  ).join('') + `<button class="tab-new-btn" onclick="window._openNovaGuia()" title="Nova guia (ou clique direito no menu)">+</button>`;
}

window._switchGuia = function (id) {
  if (id === _activeTabId) return;

  // Desativar guia atual: renomear id para tc-{id} e ocultar
  if (_activeTabId !== null) {
    const cur = document.getElementById('screen-root');
    if (cur) { cur.id = `tc-${_activeTabId}`; cur.style.display = 'none'; }
  }

  // Ativar nova guia: renomear tc-{id} para screen-root e mostrar
  const next = document.getElementById(`tc-${id}`);
  if (!next) return;
  next.id = 'screen-root';
  next.style.display = 'flex';

  _activeTabId = id;

  // Atualizar destaque no sidebar
  const tab = _tabs.find(t => t.id === id);
  if (tab) {
    document.querySelectorAll('.nav-item').forEach(el =>
      el.classList.toggle('active', el.dataset.route === tab.route));
    // sessionStorage (não localStorage): sobrevive a um F5 na mesma janela
    // (restaura a tela), mas é limpo ao fechar o app — reabrir sempre pousa
    // em "home" sem consultar nada sozinho (ver _bootApp).
    sessionStorage.setItem('route', tab.route);
  }

  _renderTabBar();
};

window._closeGuia = function (id) {
  if (_tabs.length <= 1) return;
  const idx = _tabs.findIndex(t => t.id === id);
  if (idx === -1) return;

  const el = document.getElementById(id === _activeTabId ? 'screen-root' : `tc-${id}`);
  if (el) el.remove();
  delete _tabEls[id];
  _tabs.splice(idx, 1);

  if (id === _activeTabId) {
    _activeTabId = null;
    const next = _tabs[Math.min(idx, _tabs.length - 1)];
    window._switchGuia(next.id);
    _renderRoute(next.route);
  } else {
    _renderTabBar();
  }
};

window._openNovaGuia = function (route) {
  if (_tabs.length >= 8) { toast('Máximo de 8 guias abertas.', 'error'); return; }

  const id = _nextTabId++;
  const r  = route || (_tabs.find(t => t.id === _activeTabId)?.route) || 'fornecedores';
  const label = ROUTE_LABELS[r] || r;

  const div = document.createElement('div');
  div.id = `tc-${id}`;
  div.className = 'tab-content';
  div.style.display = 'none';
  document.querySelector('.main').appendChild(div);
  _tabEls[id] = div;

  _tabs.push({ id, route: r, label });
  window._switchGuia(id);
  navigate(r);
};

// ── Router ────────────────────────────────────────────────────────────────────
// Cada tela só é importada (baixada/interpretada) quando sua rota é
// visitada pela primeira vez — com ~19 telas (~15 mil linhas ao todo), isso
// evita interpretar o app inteiro antes da primeira tela aparecer. O import()
// dinâmico é cacheado pelo próprio runtime de módulos ES a partir da segunda
// visita à mesma rota (não reimporta/reinterpreta o arquivo de novo).

const ROUTE_LOADERS = {
  home:               () => Promise.resolve(renderHome),
  filiais:            () => import('./screens/filiais.js').then(m => m.renderFiliais),
  usuarios:           () => import('./screens/usuarios.js').then(m => m.renderUsuarios),
  fornecedores:       () => import('./screens/fornecedores.js').then(m => m.renderFornecedores),
  contratos:          () => import('./screens/contratos.js').then(m => m.renderContratos),
  projecoes:          () => import('./screens/projecoes.js').then(m => m.renderProjecoes),
  kob1:               () => import('./screens/kob1.js').then(m => m.renderKob1),
  'atualizacao-bases': () => import('./screens/suite_bases.js').then(m => m.renderSuiteBases),
  'gestao-contratos': () => import('./screens/gestao_contratos.js').then(m => m.renderGestaoContratos),
  analises:           () => import('./screens/analises.js').then(m => m.renderAnalises),
  'operacao-colheita': () => import('./screens/colheita.js').then(m => m.renderColheita),
  // florestal tab is now inside contratos
  zcp015:             () => import('./screens/zcp015.js').then(m => m.renderZCP015),
  zsd033n:            () => import('./screens/zsd033n.js').then(m => m.renderZSD033N),
  fbl1n:              () => import('./screens/fbl1n.js').then(m => m.renderFbl1n),
  zmm172:             () => import('./screens/zmm172.js').then(m => m.renderZmm172),
  sgf:                () => import('./screens/sgf.js').then(m => m.renderSgf),
  'medicao-clientes': () => import('./screens/medicao_clientes.js').then(m => m.renderMedicaoClientes),
  clientes:           () => import('./screens/clientes.js').then(m => m.renderClientes),
  materiais:          () => import('./screens/materiais.js').then(m => m.renderMateriais),
  'fatores-conversao-florestal': () => import('./screens/fatores_conversao_florestal.js').then(m => m.renderFatoresConversao),
  'tabela-frete':     () => import('./screens/tabela_frete.js').then(m => m.renderTabelaFrete),
  'contas-contabeis': () => import('./screens/contas_contabeis.js').then(m => m.renderContasContabeis),
  'prestacao-servico': () => import('./screens/prestacao_servico.js').then(m => m.renderPrestacaoServico),
};

// Tela pousada no boot — não busca nada no banco. Cada seção só é consultada
// quando o usuário clica nela no menu (ver _bootApp: o app não restaura mais
// a última rota visitada automaticamente).
async function renderHome() {
  document.getElementById('screen-root').innerHTML = `
    <div class="topbar"><h2>Biomassa — Gestão de Custos</h2></div>
    <div class="content">
      <div class="empty-state" style="padding-top:80px">
        <p style="font-size:14px;font-weight:500">Selecione uma seção no menu ao lado para começar.</p>
      </div>
    </div>`;
}

function stub(title, fase) {
  document.getElementById('screen-root').innerHTML = `
    <div class="topbar"><h2>${title}</h2></div>
    <div class="content">
      <div class="empty-state" style="padding-top:80px">
        <p style="font-size:14px;font-weight:500;margin-bottom:6px">${title}</p>
        <p>Será implementado na ${fase}.</p>
      </div>
    </div>`;
}

// Nível de acesso do usuário logado numa seção — 'EDICAO' se superusuário,
// 'NENHUM' se não há sessão. Duplicado aqui (em vez de importar de auth.js)
// só pra não criar um ciclo de import; a fonte da verdade é getAuth().
function _nivelSecao(secao) {
  if (secao == null) return 'EDICAO';  // rota fora do controle por seção (ex.: Gestão)
  const auth = getAuth();
  if (!auth) return 'NENHUM';
  // Modo "somente leitura" (sem login): VISUALIZACAO em tudo, exceto
  // administracao (lista de usuários não fica visível sem login).
  if (auth.anonimo) return secao === 'administracao' ? 'NENHUM' : 'VISUALIZACAO';
  if (auth.is_superuser) return 'EDICAO';
  return auth.acesso?.[secao] || 'NENHUM';
}

// Trava os controles de edição da tela quando o usuário só tem VISUALIZACAO
// na seção — abordagem central (aplicada uma vez aqui, não em cada tela).
// Grosseira de propósito: desliga TODO input/select/textarea/button dentro
// de #screen-root, exceto os marcados data-readonly-ok (busca, exportar
// etc.) — ajuste fino tela a tela é follow-up, não bloqueante.
function _aplicarSomenteLeitura(root) {
  root.querySelectorAll('input, select, textarea, button').forEach(el => {
    if (el.closest('[data-readonly-ok]') || el.hasAttribute('data-readonly-ok')) return;
    el.disabled = true;
  });
}

// Algumas telas (ex. Projeções) montam parte do conteúdo (grades grandes)
// de forma assíncrona DEPOIS que a tela "terminou" de carregar do ponto de
// vista de _renderRoute — sem isso, esse conteúdo tardio nasceria sem o
// travamento aplicado. O observer reaplica _aplicarSomenteLeitura sempre
// que #screen-root ganha nós novos, enquanto a rota atual estiver em modo
// somente leitura.
let _readonlyObserver = null;

function _observarSomenteLeitura(root) {
  _readonlyObserver?.disconnect();
  _readonlyObserver = new MutationObserver(() => _aplicarSomenteLeitura(root));
  _readonlyObserver.observe(root, { childList: true, subtree: true });
}

async function _renderRoute(route) {
  const loader = ROUTE_LOADERS[route];
  if (!loader) { stub(route, '—'); return; }
  const root = document.getElementById('screen-root');
  _readonlyObserver?.disconnect();

  const secao = secaoDaRota(route);
  const nivelAtual = _nivelSecao(secao);
  if (nivelAtual === 'NENHUM') {
    if (root) root.innerHTML = `
      <div class="topbar"><h2>Acesso restrito</h2></div>
      <div class="content"><div class="empty-state" style="padding-top:80px">
        Seu usuário não tem acesso a esta seção. Fale com um administrador se precisar.
      </div></div>`;
    return;
  }

  if (root) root.innerHTML = '<div class="loading">Carregando...</div>';
  // "Carregando" global (ver carregamento.js) cobre também a importação do
  // módulo da tela e a montagem, não só as requisições.
  novaTela();
  const fimCarregando = marcarCarregando();
  try {
    const render = await loader();
    await render();
    if (nivelAtual === 'VISUALIZACAO' && root) {
      _aplicarSomenteLeitura(root);
      _observarSomenteLeitura(root);
    }
  } catch (e) {
    console.error(`Erro ao carregar tela "${route}":`, e);
    if (root) root.innerHTML = `<div class="empty-state text-muted">Erro ao carregar tela: ${e.message}</div>`;
  } finally {
    fimCarregando();
  }
}

export async function navigate(route) {
  document.getElementById('aviso-dados-novos')?.remove();   // a tela nova já carrega os dados novos
  document.querySelectorAll('.nav-item').forEach(el =>
    el.classList.toggle('active', el.dataset.route === route));
  await _renderRoute(route);
  sessionStorage.setItem('route', route);

  // Atualizar label da guia ativa
  const tab = _tabs.find(t => t.id === _activeTabId);
  if (tab) {
    tab.route = route;
    tab.label = ROUTE_LABELS[route] || route;
    _renderTabBar();
  }
}

// ── Dados novos ───────────────────────────────────────────────────────────
// Quando chegam dados novos (outra máquina gravou, a suíte terminou, a cópia
// local foi refeita), uma faixa no topo oferece atualizar ESTA tela — antes
// era um aviso de 3 s pedindo F5, que recarregava o app inteiro e perdia o que
// estava aberto. A faixa fica até a pessoa atualizar, dispensar ou trocar de tela.
export function avisarDadosNovos(texto) {
  const main = document.querySelector('.main');
  if (!main) return;
  let el = document.getElementById('aviso-dados-novos');
  if (!el) {
    el = document.createElement('div');
    el.id = 'aviso-dados-novos';
    el.className = 'aviso-dados-novos';
    main.prepend(el);
  }
  el.innerHTML = `<span><b>Dados novos disponíveis.</b> ${esc(texto)}</span>
    <button class="btn btn-sm btn-primary" id="aviso-dados-novos-ok">Atualizar esta tela</button>
    <button class="btn btn-sm" id="aviso-dados-novos-x" title="Dispensar">×</button>`;
  el.querySelector('#aviso-dados-novos-ok').onclick = () => {
    const tab = _tabs.find(t => t.id === _activeTabId);
    navigate(tab?.route || sessionStorage.getItem('route') || 'contratos');
  };
  el.querySelector('#aviso-dados-novos-x').onclick = () => el.remove();
}

// ── Health check ──────────────────────────────────────────────────────────

async function checkHealth() {
  const dot   = document.getElementById('api-status');
  const label = document.getElementById('api-status-label');
  if (!dot || !label) return;
  try {
    await api.health();
    dot.className     = 'status-dot ok';
    label.textContent = 'API conectada';
  } catch (e) {
    dot.className     = 'status-dot fail';
    label.textContent = e.message.includes('timeout') ? 'Servidor lento' : 'API offline';
    console.warn('Health check falhou:', e.message);
  }
}

// ── Sidebar toggle ───────────────────────────────────────────────────────

(function _initSidebarToggle() {
  const sidebar = document.querySelector('.sidebar');
  const btn     = document.getElementById('sidebar-toggle');
  if (!sidebar || !btn) return;

  if (localStorage.getItem('sidebarCollapsed') === '1') {
    sidebar.classList.add('collapsed');
  }
  btn.addEventListener('click', () => {
    const collapsed = sidebar.classList.toggle('collapsed');
    localStorage.setItem('sidebarCollapsed', collapsed ? '1' : '0');
  });
})();

// ── Tema (claro/escuro) ──────────────────────────────────────────────────
// A escolha em si já é aplicada de forma síncrona por um script inline no
// <head> de index.html (antes do primeiro paint, pra não piscar claro com
// dark salvo) — este bloco só cuida do BOTÃO (ícone, clique, persistência)
// e notifica quem precisar redesenhar algo dependente de tema em runtime
// (ex.: cores de eixo/legenda dos gráficos Chart.js em analises.js, que só
// são calculadas na criação do gráfico, não reagem a CSS var sozinhas).
const _themeListeners = new Set();
export function isDark() {
  return document.documentElement.getAttribute('data-theme') === 'dark';
}
export function onThemeChange(fn) {
  _themeListeners.add(fn);
  return () => _themeListeners.delete(fn);
}

(function _initThemeToggle() {
  const btn  = document.getElementById('btn-theme-toggle');
  const icon = document.getElementById('theme-toggle-icon');
  if (!btn) return;

  const aplicarIcone = () => { if (icon) icon.textContent = isDark() ? '☀️' : '🌙'; };
  aplicarIcone();

  btn.addEventListener('click', () => {
    const proximo = isDark() ? 'light' : 'dark';
    document.documentElement.setAttribute('data-theme', proximo);
    localStorage.setItem('theme', proximo);
    aplicarIcone();
    _themeListeners.forEach(fn => { try { fn(proximo === 'dark'); } catch (e) { console.warn(e); } });
  });
})();

// ── Zoom universal ────────────────────────────────────────────────────────
// Um nível só para o app inteiro (todas as telas, menu, modais), guardado
// neste computador (localStorage). No app desktop usa o zoom nativo da
// janela (o mesmo do Ctrl + do navegador: o layout se refaz no tamanho
// novo, sem distorcer 100vh nem cabeçalhos fixos); fora do Tauri, cai no
// CSS `zoom` do <html>. Atalhos: Ctrl + roda do mouse, Ctrl +, Ctrl −, Ctrl 0.
const _ZOOM_NIVEIS = [0.5, 0.6, 0.7, 0.8, 0.9, 1, 1.1, 1.25, 1.5, 1.75, 2];
const _ZOOM_CHAVE = 'zoom';

(function _initZoom() {
  let nivel = 1;
  try {
    const v = Number(localStorage.getItem(_ZOOM_CHAVE));
    if (_ZOOM_NIVEIS.includes(v)) nivel = v;
  } catch { /* fica 100% */ }

  let webview = null;
  try { webview = window.__TAURI__?.webview?.getCurrentWebview?.() || null; } catch { webview = null; }
  const rotulo = document.getElementById('zoom-val');

  function aplicarCss() {
    const raiz = document.documentElement;
    raiz.style.zoom = nivel === 1 ? '' : String(nivel);
    raiz.style.setProperty('--zoom-css', String(nivel));
  }

  function aplicar() {
    if (rotulo) rotulo.textContent = `${Math.round(nivel * 100)}%`;
    if (!webview) { aplicarCss(); return; }
    webview.setZoom(nivel).catch(e => {
      // Sem permissão/sem suporte: passa a usar o CSS daqui em diante.
      console.warn('zoom nativo indisponível, usando CSS:', e);
      webview = null;
      aplicarCss();
    });
  }

  // passo: -1 diminui, +1 aumenta, 0 volta para 100%.
  let ultimaMudanca = 0;
  function mudar(passo) {
    const i = _ZOOM_NIVEIS.indexOf(nivel);
    nivel = passo === 0 ? 1
      : _ZOOM_NIVEIS[Math.max(0, Math.min(_ZOOM_NIVEIS.length - 1, (i < 0 ? 5 : i) + passo))];
    ultimaMudanca = Date.now();
    try { localStorage.setItem(_ZOOM_CHAVE, String(nivel)); } catch { /* só não lembra */ }
    aplicar();
  }

  document.getElementById('zoom-ctrl')?.addEventListener('click', e => {
    const b = e.target.closest('[data-zoom]');
    if (b) mudar(Number(b.dataset.zoom));
  });
  window.addEventListener('wheel', e => {
    if (!e.ctrlKey) return;
    e.preventDefault();
    // Touchpad (pinça) dispara dezenas de eventos por gesto: um passo a cada 150 ms.
    if (Date.now() - ultimaMudanca < 150) return;
    mudar(e.deltaY < 0 ? 1 : -1);
  }, { passive: false });
  window.addEventListener('keydown', e => {
    if (!(e.ctrlKey || e.metaKey) || e.altKey) return;
    if (e.key === '+' || e.key === '=') mudar(1);
    else if (e.key === '-') mudar(-1);
    else if (e.key === '0') mudar(0);
    else return;
    e.preventDefault();
  });

  aplicar();
})();

// ── Boot ──────────────────────────────────────────────────────────────────

// Esconde da sidebar as seções em que o usuário logado não tem nenhum
// acesso (NENHUM) — quem tem VISUALIZACAO/EDICAO continua vendo o item
// normalmente (a tela em si decide ler-only via _aplicarSomenteLeitura).
// Também esconde o cabeçalho de seção (.nav-section, ex. "Administração")
// quando TODOS os itens que pertencem a ele ficam ocultos — senão o rótulo
// fica visível, órfão, sem nenhum item embaixo (ex. modo somente leitura,
// onde "usuarios" some mas o cabeçalho "Administração" ficava).
function _aplicarSidebarPorAcesso() {
  document.querySelectorAll('.nav-item').forEach(el => {
    const secao = SECAO_DA_ROTA[el.dataset.route];
    el.style.display = _nivelSecao(secao) === 'NENHUM' ? 'none' : '';
  });
  document.querySelectorAll('.nav-section').forEach(header => {
    let algumVisivel = false;
    let sib = header.nextElementSibling;
    while (sib && sib.classList.contains('nav-item')) {
      if (sib.style.display !== 'none') algumVisivel = true;
      sib = sib.nextElementSibling;
    }
    header.style.display = algumVisivel ? '' : 'none';
  });
}

// ── Sidebar: seções recolhíveis ──────────────────────────────────────────────
// Cada .nav-section vira um dropdown que recolhe/expande os itens até a
// próxima .nav-section (nav-item, nav-subsection e nav-item-sub inclusos —
// uma subseção como "COGS" dentro de "Base de Dados" recolhe junto com o
// grupo pai, não precisa de controle próprio).
const _CHAVE_COLAPSO = 'sidebarColapsado';

function _chaveSecao(header) {
  return header.textContent.trim();
}

function _aplicarColapsoSecao(header, colapsada) {
  header.classList.toggle('collapsed', colapsada);
  let sib = header.nextElementSibling;
  while (sib && !sib.classList.contains('nav-section')) {
    sib.classList.toggle('nav-hidden-collapse', colapsada);
    sib = sib.nextElementSibling;
  }
}

function _restaurarColapsoSidebar() {
  let estado = {};
  try { estado = JSON.parse(localStorage.getItem(_CHAVE_COLAPSO) || '{}'); } catch (e) { /* ignora estado corrompido */ }
  document.querySelectorAll('.nav-section').forEach(header => {
    if (estado[_chaveSecao(header)]) _aplicarColapsoSecao(header, true);
  });
}

function _toggleNavSection(header) {
  const colapsada = !header.classList.contains('collapsed');
  _aplicarColapsoSecao(header, colapsada);
  try {
    const estado = JSON.parse(localStorage.getItem(_CHAVE_COLAPSO) || '{}');
    estado[_chaveSecao(header)] = colapsada;
    localStorage.setItem(_CHAVE_COLAPSO, JSON.stringify(estado));
  } catch (e) { /* localStorage indisponível — só não persiste entre sessões */ }
}

// Barra de progresso da sincronização rede -> cópia local (ver
// core/db_sync.py::progresso_sync) — poll contínuo, não só durante o clique
// em "Atualizar": a MESMA sincronização também dispara sozinha logo depois
// de qualquer escrita bem-sucedida (ver core/middleware.py), sem nenhum
// aviso visual até agora. Intervalo curto o bastante pra parecer fluido
// (a sincronização em si costuma durar poucos segundos numa rede local, mas
// pode levar bem mais numa VPN lenta com o banco de produção).
let _syncPollTimer = null;
// Quantas sincronizações por gravação de OUTRA máquina o backend já fez (ver
// core/db_sync.py::checar_gravacao_externa). null = ainda não leu: a primeira
// leitura só guarda o número, sem avisar.
let _externasVistas = null;
// Com a sincronização por linha, alterações de outra máquina chegam a cada
// ~20 s enquanto alguém edita — o aviso sai no máximo a cada 5 min.
// Faixa, não toast: só atualiza o texto no lugar — 1 min basta de intervalo.
const _AVISO_EXTERNAS_MS = 60_000;
let _ultimoAvisoExternas = 0;
// Cópia inteira em segundo plano depois de uma atualização do app (ver
// core/db_sync.py::migrar_copia_local): o app abriu com os dados da última
// sincronização; ao terminar, avisa para recarregar a tela.
let _copiaBootRodando = false;
function _iniciarPollSync() {
  if (_syncPollTimer) return;
  const caixa  = document.getElementById('sync-progress');
  const fill   = document.getElementById('sync-progress-fill');
  const rotulo = document.getElementById('sync-progress-label');
  if (!caixa || !fill || !rotulo) return;
  _syncPollTimer = setInterval(async () => {
    let p;
    try { p = await api.sincronizarProgresso(); }
    catch { return; } // falha no poll não deve incomodar o usuário — só não atualiza a barra
    if (typeof p.externas === 'number') {
      if (_externasVistas !== null && p.externas > _externasVistas
          && Date.now() - _ultimoAvisoExternas > _AVISO_EXTERNAS_MS) {
        _ultimoAvisoExternas = Date.now();
        avisarDadosNovos('Chegaram alterações feitas em outra máquina.');
      }
      _externasVistas = p.externas;
    }
    if (p.em_andamento && p.paginas_total > 0) {
      const pct = Math.min(100, Math.round((p.paginas_feitas / p.paginas_total) * 100));
      fill.style.width = pct + '%';
      rotulo.textContent = p.motivo === 'externo'
        ? `Trazendo alterações de outra máquina... ${pct}%`
        : p.motivo === 'boot'
          ? `Atualizando os dados depois da atualização do app... ${pct}% (pode usar enquanto isso)`
          : `Sincronizando com o banco principal... ${pct}%`;
      caixa.style.display = '';
      if (p.motivo === 'boot') _copiaBootRodando = true;
    } else {
      if (_copiaBootRodando && !p.em_andamento) {
        _copiaBootRodando = false;
        avisarDadosNovos('Dados atualizados com o banco principal.');
      }
      caixa.style.display = 'none';
      fill.style.width = '0%';
    }
  }, 800);
}

function _bootApp() {
  _aplicarSidebarPorAcesso();
  _restaurarColapsoSidebar();
  document.querySelectorAll('.nav-section').forEach(header => {
    header.addEventListener('click', () => _toggleNavSection(header));
  });

  const auth = getAuth();
  const nomeEl = document.getElementById('usuario-logado');
  if (nomeEl && auth) nomeEl.textContent = auth.anonimo ? 'Somente leitura' : (auth.nome || auth.email || '');
  const logoutBtn = document.getElementById('btn-logout');
  if (logoutBtn) {
    logoutBtn.title = auth?.anonimo ? 'Fazer login' : 'Sair';
    logoutBtn.onclick = async () => {
      if (!auth?.anonimo) {
        try { await api.auth.logout(); } catch { /* token já pode estar inválido — segue o logout local mesmo assim */ }
      }
      clearAuth();
      location.reload();
    };
  }

  document.querySelectorAll('.nav-item').forEach(el => {
    // Clique normal: navega na guia ativa
    el.addEventListener('click', () => navigate(el.dataset.route));
    // Clique direito: abre em nova guia
    el.addEventListener('contextmenu', e => {
      e.preventDefault();
      window._openNovaGuia(el.dataset.route);
    });
  });

  checkHealth();
  setInterval(checkHealth, 30_000);
  _iniciarPollSync();
  iniciarIndicadorSuite({ navigate, toast });
  // Botão "Colunas" em toda tabela (esconder/mostrar colunas), 12/12/2026.
  ativarColunas(document.body);

  const btnAtualizar = document.getElementById('btn-atualizar-global');
  if (btnAtualizar) {
    btnAtualizar.onclick = async () => {
      btnAtualizar.disabled = true;
      try {
        // Puxa cópia fresca do banco de rede pra cópia local (ver
        // core/db_sync.py) — já limpa o cache também, sem precisar chamar
        // api.limparCache() separado (em dev/single-machine é um no-op que
        // só limpa cache, mesmo comportamento de antes).
        await api.sincronizarBanco();
        toast('Dados atualizados — recarregando...');
        location.reload();
      } catch (e) {
        toast(e.message || 'Falha ao atualizar dados', 'error');
        btnAtualizar.disabled = false;
      }
    };
  }

  // Sem preload automático de fornecedores/materiais/filiais no boot — cada
  // tela busca o que precisa quando o usuário efetivamente a abre (algumas já
  // fazem cache-on-demand nesses mesmos objetos, ex. projecoes.js/analises.js).

  // Inicializar sistema de guias com a guia 1 usando o #screen-root existente.
  // sessionStorage (não localStorage) guarda a rota: um F5 mantém a mesma
  // sessão do webview e restaura a tela em que o usuário estava (ação
  // explícita de recarregar); fechar e reabrir o app é uma sessão nova do
  // webview, sessionStorage vem vazio e pousa em "home" — abrir o app não
  // deve disparar sozinho as consultas de uma tela de dados, só o clique do
  // usuário no menu (ou um F5 dentro da mesma sessão) faz isso.
  const inicial = sessionStorage.getItem('route') || 'home';
  (function _initTabs() {
    const screenRoot = document.getElementById('screen-root');
    const id = _nextTabId++;
    screenRoot.id = `tc-${id}`;
    screenRoot.className = 'tab-content';
    _tabEls[id] = screenRoot;
    _tabs.push({ id, route: inicial, label: ROUTE_LABELS[inicial] || inicial });
    _activeTabId = null;
    window._switchGuia(id);
  })();
  navigate(inicial);
}

// Gate de autenticação: sem sessão válida, mostra a tela de login antes de
// montar qualquer coisa do app (sidebar/guias/rotas). Revalida o token salvo
// contra o backend (não só confia no que está em sessionStorage) pra pegar
// nível de acesso atualizado e detectar token revogado/usuário desativado.
// ?boot=1 (ver src-tauri/src/lib.rs::start_backend) só está presente na
// primeira navegação de um processo do app recém-iniciado — sinal mais
// confiável que sessionStorage sozinho (que o WebView2 pode reter entre
// reinícios do processo). Presente: descarta a rota salva e pousa em "home"
// sem consultar nada; ausente (ex.: um F5 normal, que recarrega a URL sem o
// parâmetro): mantém o comportamento normal de restaurar a última rota.
// history.replaceState tira o parâmetro da URL logo em seguida, então um F5
// *depois* deste ponto já recarrega a URL limpa e não repete esse reset.
(function _tratarBootFresco() {
  const params = new URLSearchParams(location.search);
  if (!params.has('boot')) return;
  sessionStorage.removeItem('route');
  params.delete('boot');
  const resto = params.toString();
  history.replaceState(null, '', location.pathname + (resto ? `?${resto}` : ''));
})();

// Janelas-espelho do COGS e da Gestão de Custos de Entrada (ver
// projecoes.js::window._abrirEspelho). Uma segunda janela do app não herda
// NADA do sessionStorage da principal — nem a rota nem a sessão de quem não
// marcou "Lembrar de mim" (que fica só em sessionStorage, ver auth.js). As duas coisas chegam pela URL e são
// consumidas aqui, antes de _iniciarApp() decidir rota e login; em seguida os
// parâmetros somem da barra de endereços pelo mesmo replaceState de
// _tratarBootFresco, pra o token não ficar visível nem sobreviver a um F5.
//
// A URL é local (127.0.0.1) e nunca sai da máquina, mas ainda assim o token
// não é gravado em localStorage: setAuth sem `lembrar` grava onde já estava e,
// com as duas storages vazias numa janela recém-criada, cai em sessionStorage
// — exatamente a política de quem não pediu pra ser lembrado.
(function _tratarAberturaEspelho() {
  const params = new URLSearchParams(location.search);
  const tela = params.get('screen');
  if (!tela && !params.has('auth')) return;

  const authRaw = params.get('auth');
  if (authRaw) {
    try { setAuth(JSON.parse(decodeURIComponent(authRaw))); }
    catch { /* handoff corrompido: segue e cai na tela de login */ }
  }
  if (tela) sessionStorage.setItem('route', tela);
  const anoBase = params.get('ano_base');
  if (anoBase) sessionStorage.setItem('espelho:ano_base', anoBase);
  if (params.get('aovivo') === '1') sessionStorage.setItem('espelho:aovivo', '1');

  ['screen', 'auth', 'ano_base', 'aovivo'].forEach(k => params.delete(k));
  const resto = params.toString();
  history.replaceState(null, '', location.pathname + (resto ? `?${resto}` : ''));
})();

async function _iniciarApp() {
  const authSalvo = getAuth();
  // Modo "somente leitura" não tem token — não faz sentido chamar /auth/me
  // (que agora exige login) pra revalidar uma sessão que nunca existiu.
  if (authSalvo && !authSalvo.anonimo) {
    try {
      const atual = await api.auth.me();
      setAuth({ ...authSalvo, ...atual });
    } catch {
      clearAuth();
    }
  }
  if (!getAuth()) {
    const { renderLogin } = await import('./screens/login.js');
    // Recarrega a página inteira após login: mais simples e robusto que
    // remontar dinamicamente a sidebar/tab-bar estáticas do index.html.
    renderLogin(() => location.reload());
    return;
  }
  _bootApp();
}
_iniciarApp();
