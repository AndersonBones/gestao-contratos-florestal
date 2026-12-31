// Formatação de texto, número, valor e data para todas as telas.
//
// Cada regra de exibição mora aqui, num lugar só: tela nenhuma reimplementa
// estas funções (core/tests.py::FrontendComponentesComunsTests barra cópia
// local). Antes de 27/11/2026 havia 26 cópias de esc, 12 de fmtData (em 8
// versões) e assim por diante — cada mudança de regra pegava só uma tela.
//
// Vazio (null/undefined) vale 0 nos números e '—' nas datas, salvo onde o
// nome diz outra coisa.

// Intl.NumberFormat é caro de criar e barato de usar: um por combinação de
// casas, reaproveitado (as grades formatam milhares de células).
// signDisplay 'negative': o que arredonda para zero sai "0", nunca "-0" (um
// -0,0004 de conta aparecia como "-0", que parece defeito).
const _formatos = new Map();
function _numero(minimo, maximo) {
  const chave = `${minimo}:${maximo}`;
  let f = _formatos.get(chave);
  if (!f) {
    f = new Intl.NumberFormat('pt-BR', {
      minimumFractionDigits: minimo, maximumFractionDigits: maximo, signDisplay: 'negative',
    });
    _formatos.set(chave, f);
  }
  return f;
}

/** Escapa texto para pôr dentro de HTML (conteúdo e atributos). */
export function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g,
    c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

/** Número com até `casas` decimais, sem zeros à direita: 1.234,5. */
export function fmtNum(n, casas = 3) {
  return _numero(0, casas).format(Number(n ?? 0));
}

/** Exatamente 2 decimais, SEM separador de milhar: 1234,50. */
export function fmtDec(n) {
  return Number(n ?? 0).toFixed(2).replace('.', ',');
}

/** Valor com 2 decimais, sem símbolo: 1.234,50. */
export function fmtValor(n) {
  return _numero(2, 2).format(Number(n ?? 0));
}

/** Como fmtValor, mas vazio aparece como '—' (e não como 0,00). */
export function fmtValorOuTraco(n) {
  return n == null ? '—' : fmtValor(n);
}

/** Reais com 2 decimais e o sinal antes do símbolo: -R$ 1.234,50. */
export function fmtRS(n) {
  const v = Number(n ?? 0);
  return (v < 0 ? '-' : '') + 'R$ ' + _numero(2, 2).format(Math.abs(v));
}

/** Reais arredondados para o inteiro (grade da projeção): -R$ 1.235. */
export function fmtRSInteiro(n) {
  const v = Number(n ?? 0);
  return (v < 0 ? '-' : '') + 'R$ ' + _numero(0, 0).format(Math.abs(v));
}

/** 'AAAA-MM-DD' (com ou sem hora) → 'DD/MM/AAAA'. Vazio ou inválido: '—'. */
export function fmtData(s) {
  if (!s) return '—';
  const [a, m, d] = String(s).slice(0, 10).split('-');
  return d ? `${d}/${m}/${a}` : '—';
}

const _dataHora = new Intl.DateTimeFormat('pt-BR', {
  day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit',
});

/** Data e hora ISO → 'DD/MM/AAAA, HH:MM' no fuso da máquina. Vazio ou inválido: '—'. */
export function fmtDataHora(iso) {
  if (!iso) return '—';
  const d = new Date(iso);
  return isNaN(d) ? '—' : _dataHora.format(d);
}

/** Tamanho de arquivo: 512B, 3.4KB, 12.0MB. */
export function fmtBytes(b) {
  if (b < 1024) return b + 'B';
  if (b < 1048576) return (b / 1024).toFixed(1) + 'KB';
  return (b / 1048576).toFixed(1) + 'MB';
}
