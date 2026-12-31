// Indicador GLOBAL de carregamento — vale para todas as telas sem que cada
// uma precise fazer nada.
//
// Como funciona: o window.fetch é embrulhado aqui uma única vez, e toda
// requisição ao backend (req() de api.js, uploads, exportações) entra numa
// contagem. Enquanto houver alguma em andamento, a área da tela fica coberta
// por "Carregando dados…" e não aceita cliques — SÓ na primeira carga de cada
// tela (02/12/2026, pedido do usuário). Depois que a tela ficou pronta,
// gravação (salvar/editar, que pela VPN leva segundos) e releitura mostram só
// a barra fina do topo: a tela não trava a cada alteração. Quando a última
// requisição termina, o app
// espera um instante de silêncio (a tela costuma disparar uma segunda busca
// logo depois da primeira, e ainda precisa montar a tabela) e só então
// declara "Pronto".
//
// Para o RPA (Power Automate Desktop), o WebView2 expõe o id do HTML como
// AutomationId, então há dois sinais estáveis:
//   • #estado-app — texto "Carregando" ou "Pronto" ("Erro" se alguma
//     requisição falhou). Sempre existe; muda no mesmo instante em que a
//     requisição sai, sem atraso.
//   • #carregando-global — a camada "Carregando dados…": aparece só na
//     primeira carga da tela. Para esperar uma gravação, use #estado-app.
// Também ficam em <html data-estado="carregando|pronto|erro"> para outras
// ferramentas.
//
// Ficam de fora o que roda sozinho em segundo plano (health check, progresso
// das importações e da sincronização, aquecimento de cache): senão a tela
// nunca ficaria "pronta".

const IGNORAR = [
  /\/health(\?|$)/,
  /\/progresso(\?|$)/,
  /\/relatorio-fornecedor\/aquecer/,
  /\/suite\/acompanhar(\?|$)/,   // painel da suíte acompanhando a execução (a cada 2 s)
  /\/suite\/status(\?|$)/,       // indicador da suíte no rodapé do menu (todas as telas)
  /\/operacoes\//,               // acompanhando importar/remover na fila de gravação (a cada 1 s)
];

const SILENCIO_MS = 300;  // tempo sem requisição nenhuma antes de dizer "Pronto"

let _leituras = 0;    // GETs da tela atual
let _escritas = 0;    // gravações e uploads — sobrevivem à troca de tela
let _marcas = 0;      // trechos marcados à mão (ex.: montagem da tela)
let _geracao = 0;     // muda a cada troca de tela; GET de tela antiga não conta mais
let _soBarra = 0;     // uploads: a tela já mostra o próprio progresso
let _falhou = false;
let _ocupado = false;
let _telaPronta = false;  // a tela atual já ficou pronta uma vez (não cobre mais)
let _timerPronto = null;

function _url(input) {
  try { return typeof input === 'string' ? input : (input?.url || String(input)); }
  catch { return ''; }
}

function _total() { return _leituras + _escritas + _marcas; }

function _elementos() {
  const main = document.querySelector('.main');
  let estado = document.getElementById('estado-app');
  if (!estado) {
    estado = document.createElement('div');
    estado.id = 'estado-app';
    estado.className = 'sr-only';
    estado.setAttribute('role', 'status');
    estado.textContent = 'Pronto';
    document.body.appendChild(estado);
  }
  let camada = document.getElementById('carregando-global');
  if (!camada && main) {
    camada = document.createElement('div');
    camada.id = 'carregando-global';
    camada.className = 'carregando-global';
    camada.hidden = true;
    camada.setAttribute('aria-busy', 'true');
    camada.innerHTML = '<div class="carregando-global-caixa">'
      + '<span class="carregando-global-spinner" aria-hidden="true"></span>'
      + '<span>Carregando dados…</span></div>';
    main.appendChild(camada);
  }
  let barra = document.getElementById('barra-carregando');
  if (!barra) {
    barra = document.createElement('div');
    barra.id = 'barra-carregando';
    barra.className = 'barra-carregando';
    barra.hidden = true;
    barra.setAttribute('aria-hidden', 'true');
    document.body.appendChild(barra);
  }
  return { estado, camada, barra };
}

function _publicar(estado) {
  const el = _elementos();
  const texto = { carregando: 'Carregando', pronto: 'Pronto', erro: 'Erro' }[estado];
  if (el.estado.textContent !== texto) el.estado.textContent = texto;
  document.documentElement.dataset.estado = estado;
  document.getElementById('screen-root')?.setAttribute('aria-busy', String(estado === 'carregando'));
  const carregando = estado === 'carregando';
  el.barra.hidden = !carregando;
  // A camada cobre a tela só na PRIMEIRA carga (leituras/montagem de uma
  // tela que ainda não ficou pronta). Gravação nunca cobre, nem releitura de
  // tela já montada: só a barra fina no topo.
  const cobrir = carregando && !_telaPronta && (_leituras + _marcas > 0);
  if (el.camada) el.camada.hidden = !cobrir;
}

function _atualizar() {
  if (_total() > 0) {
    clearTimeout(_timerPronto);
    _timerPronto = null;
    if (!_ocupado) { _ocupado = true; _falhou = false; }
    _publicar('carregando');
    return;
  }
  if (!_ocupado || _timerPronto) return;
  _publicar('carregando');  // atualiza a camada (ex.: upload terminou)
  _timerPronto = setTimeout(() => {
    _timerPronto = null;
    if (_total() > 0) return;
    // dois quadros: garante que a tela montada já foi pintada
    requestAnimationFrame(() => requestAnimationFrame(() => {
      if (_total() > 0) return;
      _ocupado = false;
      _telaPronta = true;
      _publicar(_falhou ? 'erro' : 'pronto');
      _avisarEspera();
    }));
  }, SILENCIO_MS);
}

// ── fetch ──────────────────────────────────────────────────────────────────

const _fetchOriginal = window.fetch.bind(window);

window.fetch = function (input, init) {
  const url = _url(input);
  if (IGNORAR.some(r => r.test(url))) return _fetchOriginal(input, init);

  const metodo = String(init?.method || input?.method || 'GET').toUpperCase();
  const escrita = metodo !== 'GET' && metodo !== 'HEAD';
  const upload = typeof FormData !== 'undefined' && init?.body instanceof FormData;
  const geracao = _geracao;

  if (escrita) { _escritas++; if (upload) _soBarra++; }
  else _leituras++;
  _atualizar();

  let fechado = false;
  const fechar = (ok) => {
    if (fechado) return;
    fechado = true;
    if (!ok) _falhou = true;
    if (escrita) { _escritas--; if (upload) _soBarra--; }
    else if (geracao === _geracao) _leituras--;
    _atualizar();
  };

  let p;
  try { p = _fetchOriginal(input, init); }
  catch (e) { fechar(false); throw e; }
  return p.then(
    res => { fechar(res.ok); return res; },
    err => { fechar(false); throw err; },
  );
};

// ── API para o resto do app ────────────────────────────────────────────────

/** Marca um trecho como "carregando" (ex.: importar o módulo da tela e
 *  montá-la). Devolve a função que encerra a marca. */
export function marcarCarregando() {
  const geracao = _geracao;
  _marcas++;
  _atualizar();
  let fim = false;
  return () => {
    if (fim) return;
    fim = true;
    if (geracao === _geracao) _marcas--;  // a troca de tela já zerou as antigas
    _atualizar();
  };
}

/** Troca de tela: buscas e montagem da tela anterior que ainda estejam
 *  pendentes deixam de segurar o "Carregando" da nova (gravações continuam
 *  contando). */
export function novaTela() {
  _geracao++;
  _leituras = 0;
  _marcas = 0;
  _telaPronta = false;
  _atualizar();
}

let _esperando = [];
function _avisarEspera() {
  const fila = _esperando;
  _esperando = [];
  fila.forEach(r => r());
}

/** Promise que resolve quando o app fica pronto (útil em scripts/console). */
export function quandoPronto() {
  if (!_ocupado && _total() === 0) return Promise.resolve();
  return new Promise(r => _esperando.push(r));
}

window.biomassa = Object.assign(window.biomassa || {}, {
  quandoPronto,
  estado: () => document.documentElement.dataset.estado || 'pronto',
});

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', () => _publicar(_ocupado ? 'carregando' : 'pronto'));
} else {
  _publicar(_ocupado ? 'carregando' : 'pronto');
}
