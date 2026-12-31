// ── Tooltip flutuante genérico — um único elemento reaproveitado por toda a
// tela, posicionado em `fixed` e com flip automático quando encostaria na
// borda da janela.
//
// A mecânica é a mesma de projecoes.js::_freteTipShow/_freteTipMove (tooltip
// de tarifas de frete e de realizado por pedido), que continua com a cópia
// local dele: aquela tela já está validada e migrá-la não fazia parte do
// pedido que originou este módulo. Tela nova usa este aqui; a unificação de
// projecoes.js fica como limpeza futura.
//
// Conteúdo é HTML (as duas telas renderizam tabelinha), então quem chama é
// responsável por escapar o que vier de dado.

let _el = null;

function _garantir() {
  if (_el) return _el;
  _el = document.createElement('div');
  // Só variáveis de CSS: o tooltip acompanha o tema sozinho, sem precisar de
  // onThemeChange (nada de cor calculada em JS aqui).
  _el.style.cssText = 'position:fixed;z-index:9000;display:none;'
    + 'background:var(--card-bg,var(--bg,#fff));border:1px solid var(--border);'
    + 'border-radius:6px;padding:8px 10px;font-size:11px;color:var(--text);'
    + 'pointer-events:none;box-shadow:0 4px 16px rgba(0,0,0,.18);max-width:420px';
  document.body.appendChild(_el);
  return _el;
}

export function mostrar(ev, html) {
  if (!html) return;
  const el = _garantir();
  el.innerHTML = html;
  el.style.display = 'block';
  mover(ev);
}

export function mover(ev) {
  if (!_el || _el.style.display === 'none') return;
  const x = ev.clientX + 14, y = ev.clientY + 14;
  const W = _el.offsetWidth, H = _el.offsetHeight;
  _el.style.left = (x + W > window.innerWidth  ? ev.clientX - W - 14 : x) + 'px';
  _el.style.top  = (y + H > window.innerHeight ? ev.clientY - H - 14 : y) + 'px';
}

export function esconder() {
  if (_el) _el.style.display = 'none';
}
