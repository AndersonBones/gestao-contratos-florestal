// Canal de eventos entre as JANELAS do app — hoje entre a principal e as
// janelas-espelho do COGS e da Gestão de Custos de Entrada (ver
// projecoes.js::window._abrirEspelho).
//
// Todas são servidas pela mesma origem (o Django local em 127.0.0.1:8765),
// então BroadcastChannel liga uma na outra sem passar pelo backend e sem
// polling. Módulo sem dependências, como state.js, pra não
// criar ciclo de importação com app.js.
//
// Não confundir com as GUIAS: BroadcastChannel nunca entrega a mensagem ao
// próprio contexto que a publicou, então duas guias da MESMA janela não se
// enxergam por aqui — o que não é problema, já que guia nenhuma fica
// editando enquanto a outra está visível.
const NOME_CANAL = 'biomassa';

// null = ainda não tentou abrir; false = ambiente sem BroadcastChannel (não
// tenta de novo a cada publicação).
let _canal = null;

function _obterCanal() {
  if (_canal === null) {
    try { _canal = new BroadcastChannel(NOME_CANAL); } catch { _canal = false; }
  }
  return _canal || null;
}

export function publicar(tipo, dados = {}) {
  try { _obterCanal()?.postMessage({ tipo, ...dados }); } catch { /* canal fechado */ }
}

// Devolve a função que cancela a assinatura.
export function assinar(tipo, callback) {
  const canal = _obterCanal();
  if (!canal) return () => {};
  const handler = (ev) => { if (ev.data?.tipo === tipo) callback(ev.data); };
  canal.addEventListener('message', handler);
  return () => canal.removeEventListener('message', handler);
}

// Eventos usados hoje. Manter os nomes aqui evita string solta nos dois lados.
export const EV_PROJECAO_SALVA = 'projecao-salva';
