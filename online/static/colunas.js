(function () {
'use strict';
// ── Esconder e mostrar colunas de qualquer tabela (12/12/2026, pedido do
// usuário). Liga-se sozinho a toda <table> com <thead> e 4+ colunas — inclusive
// as que a tela redesenha depois — e põe um botão "Colunas" logo acima dela.
//
// - A escolha fica guardada neste computador (localStorage), por tela e por
//   tabela, pelo NOME da coluna: coluna nova ou reordenada não bagunça nada.
// - Célula com colspan (total, cabeçalho agrupado) encolhe junto; some só se
//   todas as colunas dela estiverem escondidas. rowspan é respeitado.
// - Não mexe em dado nem em exportação (o Excel sai com todas as colunas).
// - Tabela que não deve ter o botão: <table data-sem-colunas>.
// - Chave própria (quando o cabeçalho muda muito): <table data-colunas="nome">.
//
// Cópia de frontend/src/lib/colunas.js (app do desktop) como script comum:
// liga-se sozinho ao carregar a página. Mudou lá, muda aqui.

const MIN_COLUNAS = 4;
const PREFIXO = 'colunas:';

function _grade(table) {
  const ocupado = [];
  const itens = [];
  let ncols = 0;
  [...table.rows].forEach((tr, r) => {
    ocupado[r] = ocupado[r] || new Set();
    let c = 0;
    for (const cell of tr.cells) {
      while (ocupado[r].has(c)) c++;
      const span = Number(cell.dataset.colspanOrig || cell.colSpan || 1);
      const rs = cell.rowSpan || 1;
      for (let i = 1; i < rs; i++) {
        ocupado[r + i] = ocupado[r + i] || new Set();
        for (let k = 0; k < span; k++) ocupado[r + i].add(c + k);
      }
      itens.push({ cell, r, start: c, span, cab: tr.parentElement && tr.parentElement.tagName === 'THEAD' });
      c += span;
    }
    ncols = Math.max(ncols, c);
  });
  return { itens, ncols };
}

function _rotulos(g) {
  const nomes = [];
  for (let i = 0; i < g.ncols; i++) {
    const cobrem = g.itens.filter(x => x.cab && x.start <= i && i < x.start + x.span);
    const simples = cobrem.filter(x => x.span === 1);
    const x = (simples.length ? simples : cobrem).slice(-1)[0];
    let nome = x ? (x.cell.textContent || '').replace(/\s+/g, ' ').trim() : '';
    if (x && x.span > 1 && !simples.length) nome = `${nome} (${i - x.start + 1})`;
    nomes.push(nome || `Coluna ${i + 1}`);
  }
  return nomes;
}

function _chave(table, nomes) {
  const tela = location.pathname + (location.hash || '').split('?')[0];
  return PREFIXO + tela + '|' + (table.dataset.colunas || nomes.slice(0, 2).join('|'));
}

function _ler(chave) {
  try { return new Set(JSON.parse(localStorage.getItem(chave) || '[]')); } catch { return new Set(); }
}

function _gravar(chave, ocultas) {
  try {
    if (ocultas.size) localStorage.setItem(chave, JSON.stringify([...ocultas]));
    else localStorage.removeItem(chave);
  } catch { /* sem localStorage: vale só nesta tela */ }
}

function _aplicar(table) {
  const est = table._colunas;
  if (!est) return;
  const g = _grade(table);
  const nomes = _rotulos(g);
  const esconder = new Set(nomes.map((n, i) => (est.ocultas.has(n) ? i : -1)).filter(i => i >= 0));
  for (const x of g.itens) {
    let escondidas = 0;
    for (let k = x.start; k < x.start + x.span; k++) if (esconder.has(k)) escondidas++;
    const visiveis = x.span - escondidas;
    if (x.span > 1) {
      if (!x.cell.dataset.colspanOrig) x.cell.dataset.colspanOrig = String(x.span);
      x.cell.colSpan = Math.max(visiveis, 1);
    }
    if (visiveis === 0) {
      x.cell.style.display = 'none';
      x.cell.dataset.colunaOculta = '1';
    } else if (x.cell.dataset.colunaOculta) {
      x.cell.style.display = '';
      delete x.cell.dataset.colunaOculta;
    }
  }
  const n = [...est.ocultas].filter(o => nomes.includes(o)).length;
  est.botao.textContent = n ? `Colunas (${n} oculta${n > 1 ? 's' : ''})` : 'Colunas';
  est.botao.classList.toggle('colunas-com-ocultas', n > 0);
}

function _menu(table) {
  const est = table._colunas;
  const nomes = _rotulos(_grade(table));
  const m = est.menu;
  m.innerHTML = '';
  const topo = document.createElement('div');
  topo.className = 'colunas-topo';
  const todas = document.createElement('button');
  todas.type = 'button';
  todas.textContent = 'Mostrar todas';
  todas.onclick = () => { est.ocultas.clear(); _gravar(est.chave, est.ocultas); _aplicar(table); _menu(table); };
  topo.appendChild(todas);
  m.appendChild(topo);
  nomes.forEach((nome) => {
    const l = document.createElement('label');
    const cb = document.createElement('input');
    cb.type = 'checkbox';
    cb.checked = !est.ocultas.has(nome);
    cb.onchange = () => {
      if (cb.checked) est.ocultas.delete(nome); else est.ocultas.add(nome);
      _gravar(est.chave, est.ocultas);
      _aplicar(table);
    };
    l.appendChild(cb);
    l.appendChild(document.createTextNode(' ' + nome));
    m.appendChild(l);
  });
}

function _estilo() {
  if (document.getElementById('colunas-estilo')) return;
  const s = document.createElement('style');
  s.id = 'colunas-estilo';
  s.textContent = `
    .colunas-barra{display:flex;justify-content:flex-end;position:relative;margin:0 0 4px}
    .colunas-btn{font:inherit;font-size:11px;padding:2px 8px;border:1px solid var(--border);border-radius:6px;
      background:var(--bg);color:var(--text2,inherit);cursor:pointer}
    .colunas-btn.colunas-com-ocultas{border-color:var(--primary,#1B7754);color:var(--primary,#1B7754)}
    .colunas-menu{position:absolute;top:100%;right:0;z-index:8000;min-width:200px;max-height:60vh;overflow:auto;
      background:var(--card-bg,var(--bg,#fff));border:1px solid var(--border);border-radius:8px;padding:6px 10px;
      box-shadow:0 6px 20px rgba(0,0,0,.18);font-size:12px;text-align:left}
    .colunas-menu label{display:flex;gap:6px;align-items:center;padding:3px 0;white-space:nowrap;cursor:pointer;
      color:var(--text,inherit);font-weight:400}
    .colunas-topo{display:flex;justify-content:flex-end;border-bottom:1px solid var(--border);padding-bottom:4px;margin-bottom:4px}
    .colunas-topo button{font:inherit;font-size:11px;border:0;background:none;color:var(--primary,#1B7754);cursor:pointer;padding:0}
    @media print{.colunas-barra{display:none}}`;
  document.head.appendChild(s);
  // Um só "clique fora fecha" para todas as tabelas.
  document.addEventListener('click', () => {
    document.querySelectorAll('.colunas-menu').forEach((m) => { m.hidden = true; });
  });
}

function _ligar(table) {
  if (table._colunas || table.hasAttribute('data-sem-colunas') || !table.tHead) return;
  if (table.closest('.colunas-menu')) return;
  const g = _grade(table);
  if (g.ncols < MIN_COLUNAS || !g.itens.some(x => x.cab)) return;
  _estilo();
  const nomes = _rotulos(g);
  const barra = document.createElement('div');
  barra.className = 'colunas-barra';
  const botao = document.createElement('button');
  botao.type = 'button';
  botao.className = 'colunas-btn';
  botao.title = 'Esconder ou mostrar colunas desta tabela';
  botao.setAttribute('data-readonly-ok', '');
  const menu = document.createElement('div');
  menu.className = 'colunas-menu';
  menu.hidden = true;
  barra.appendChild(botao);
  barra.appendChild(menu);
  // Acima do contêiner de rolagem, se a tabela estiver sozinha dentro de um.
  const pai = table.parentElement;
  const rola = pai && pai.children.length === 1 && /(auto|scroll)/.test(getComputedStyle(pai).overflow + getComputedStyle(pai).overflowX);
  const alvo = rola ? pai : table;
  // Barra que sobrou de uma tabela que a tela trocou no mesmo lugar (busca,
  // filtro: innerHTML do contêiner de rolagem) sai — senão cada redesenho
  // somava mais um botão "Colunas" (14/12/2026).
  const sobra = alvo.previousElementSibling;
  if (sobra && sobra.classList.contains('colunas-barra') && !(sobra._tabela && sobra._tabela.isConnected)) sobra.remove();
  barra._tabela = table;
  alvo.parentElement.insertBefore(barra, alvo);
  const chave = _chave(table, nomes);
  table._colunas = { chave, ocultas: _ler(chave), botao, menu, barra };
  botao.onclick = (e) => {
    e.stopPropagation();
    const abrir = menu.hidden;
    document.querySelectorAll('.colunas-menu').forEach((m) => { m.hidden = true; });
    if (abrir) { _menu(table); menu.hidden = false; }
  };
  menu.addEventListener('click', e => e.stopPropagation());
  _aplicar(table);
}

let _pendente = false;
function _varrer(raiz) {
  _pendente = false;
  (raiz || document).querySelectorAll('table').forEach((t) => {
    if (!t.isConnected) return;
    if (t._colunas) {
      // A tela trocou linhas da tabela: reaplica (barra que ficou órfã volta).
      if (!t._colunas.barra.isConnected) { delete t._colunas; _ligar(t); } else if (t._colunas.ocultas.size) _aplicar(t);
    } else {
      _ligar(t);
    }
  });
}

function ativarColunas(raiz = document.body) {
  _varrer(raiz);
  new MutationObserver((muts) => {
    if (_pendente) return;
    const dentro = (n) => { const el = n.nodeType === 1 ? n : n.parentElement; return !!(el && el.closest('.colunas-barra')); };
    if (muts.every(m => dentro(m.target))) return;
    _pendente = true;
    requestAnimationFrame(() => _varrer(document));
  }).observe(raiz, { childList: true, subtree: true });
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', () => ativarColunas(document.body));
} else {
  ativarColunas(document.body);
}
})();
