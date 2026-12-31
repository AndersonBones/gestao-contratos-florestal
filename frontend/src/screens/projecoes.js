import { api } from '../api.js';
import { toast, showModal, closeModal, debounce, salvarComoNativo } from '../app.js';
import { screenState } from '../state.js';
import { publicar, EV_PROJECAO_SALVA } from '../bus.js';
import { getAuth } from '../auth.js';
import { esc, fmtNum, fmtDec, fmtRSInteiro } from '../lib/formatar.js';
import { mostrarFrescor } from '../lib/frescor_bases.js';

const MESES_NOME = ['', 'Jan', 'Fev', 'Mar', 'Abr', 'Mai', 'Jun', 'Jul', 'Ago', 'Set', 'Out', 'Nov', 'Dez'];
const ELEM_LABEL = {
  MATERIAL:          'Material',
  FRETE:             'Frete',
  FRETE_REVERSA:     'Fr. Reversa',
  FRETE_DEDICADO:    'Fr. Dedicado',
  FRETE_BIO_PIRANHA: 'Bio Piranha',
  COLHEITA:          'Colheita',
  ESTRADAS:          'Estradas',
  OUTROS:            'Outros',
};
const ELEMS_FRETE = ['FRETE', 'FRETE_REVERSA', 'FRETE_DEDICADO', 'FRETE_BIO_PIRANHA'];
const ELEMS_EDIT  = ['COLHEITA', 'ESTRADAS', 'OUTROS'];
const ALIQUOTA = 0.0925;

// Safras oferecidas no seletor "FY". 2023 a 2025 (safras 23/24, 24/25 e 25/26)
// são HISTÓRICAS: estão aqui para lançar projeção retroativa de mês que ficou
// sem projeção — o modal "Adicionar realizados" precisa da safra selecionada
// para achar no KOB1 os meses com realizado.
const SAFRAS_SELECT = [2023, 2024, 2025, 2026, 2027, 2028, 2029, 2030, 2031, 2032];

// "Todas" consolida só as safras corrente e futuras — as históricas (23/24 a
// 25/26) ficam de fora por serem passadas.
//
// Tem de ficar igual a core/views/export_projecoes.py::SAFRAS_TODAS: as duas
// listas definem o mesmo "Todas", uma para a tela e outra para o XLSX, e se
// divergirem o export sai com menos safras que a tela sem avisar ninguém.
const SAFRAS_CONSOLIDADO = [2026, 2027, 2028, 2029, 2030, 2031, 2032];

// "2026" -> "26/27" — rótulo de ano fiscal (safra Abr[anoBase]→Mar[anoBase+1]).
// Com 25/26 e 26/27 lado a lado no seletor,
// mostrar só "2026" deixaria ambíguo se é o ano civil ou a safra que começa
// nele.
function _rotuloFY(anoBase) {
  return `${String(anoBase).slice(2)}/${String(anoBase + 1).slice(2)}`;
}

// MATERIAL usa a alíquota efetiva (com desconto de crédito PIS/COFINS, quando
// configurado no contrato); os demais elementos usam a alíquota cheia.
function aliqElem(p, elem) {
  return elem === 'MATERIAL' ? (p.aliquota_efetiva ?? p.aliquota ?? ALIQUOTA) : (p.aliquota ?? ALIQUOTA);
}

// O backend SEMPRE armazena/recebe volume_m3 e preço na unidade bruta (nativa)
// do material. `fator_conversao` é sempre "m³ eq. por unidade bruta" — o VOLUME
// multiplica pelo fator, nunca divide, para qualquer unidade de medida
// (confirmado com dados reais: 141.129 kg × 0,00496 = 700,00 m³ eq., um número
// redondo; e a antiga conciliação da S&OP com o KKML0, onde abr/26 na 1002
// dava 184.713 nos dois, com o KKML0 convertido por × fator).
//
// ── Onde a conversão acontece (decisão do Anderson em 08/09/2026) ───────────
// Em "Eq. Eucalipto" TODO nível exibe em m³ eq. — pedido, material, grupo,
// filial e TOTAL GERAL. O que muda por nível é de ONDE sai o unitário:
//
//   * nível de UM material (linha de pedido, linha de material): o fator é
//     constante, então  R$ ÷ volume_eq  ==  unitário nativo ÷ fator. As duas
//     contas dão o mesmo número, e é por isso que a conversão da linha pode
//     ser um seam de exibição (÷ fator no preço, × fator no volume).
//   * nível que CONSOLIDA materiais diferentes (grupo, filial, TOTAL GERAL):
//     não existe fator único, então o unitário é sempre
//
//         unitário do nível = Σ montante ÷ Σ volume_eq
//
//     lido do R$ e do volume CRUS dos filhos — nunca do número exibido na
//     linha de baixo. É isso que faz a linha do material converter "só
//     visualmente": mudar o que ela exibe não move consolidado nenhum.
//
// O montante (preço nativo × volume nativo) nunca é convertido, e o fator nunca
// multiplica o preço unitário. Como o volume multiplica e o preço divide pelo
// mesmo fator, `unitário × volume = R$` vale em TODO nível e nos dois modos.
//
// A convenção anterior fazia `unit × fator` para M3 e `unit ÷ fator` para
// KG/TO. A direção do KG/TO estava certa (é o custo por m³ eq. de verdade); a
// do M3 estava invertida, e o próprio comentário antigo admitia a consequência
// ("que ela não conserve o montante em materiais M3 é conhecido e aceito"): o
// fator entrava ao quadrado no par unit_eq × vol_eq, o que obrigava a tela a
// carregar um acumulador `montanteEq` que não era dinheiro nenhum. O erro
// passava desapercebido em M3 porque o fator fica perto de 1 (Serragem 0,79
// mostrava 82,77 onde o custo por m³ eq. é 104,77 ÷ 0,79 = 132,62); em KG a
// direção errada daria 0,0012 R$/m³ e por isso foi pega lá.
//
// Estas funções são o costurão entre o valor do backend e o valor exibido /
// gravado: o ponto ÚNICO da conversão de exibição e da desconversão ao salvar
// (ver _salvar, _flat e a guarda de blur em _salvar). O fator do pedido serve
// para os dois sentidos porque a linha é de um material só.
function _fatorPed(p)       { return _modoVol === 'eq' ? (p?.fator_conversao || 1.0) : 1.0; }
function _volExibir(p, v)   { return (v || 0) * _fatorPed(p); }   // bruto -> exibição
function _volBruto(p, v)    { return (v || 0) / _fatorPed(p); }   // exibição -> bruto
function _custoExibir(p, v) { return (v || 0) / _fatorPed(p); }   // R$/un. nativa -> R$/m³ eq.
function _custoBruto(p, v)  { return (v || 0) * _fatorPed(p); }

// Texto de um input EDITÁVEL de custo — e `_custoInpParaBruto`, a volta dele.
// Os dois são simétricos de propósito: o que a célula mostra é exatamente o que
// _salvar / _recalcNet / _recalcFornTotais / _flat leem de volta. Mexer em um
// sem mexer no outro faz o valor digitado ser gravado com outra grandeza.
//
// O toggle Bruto/NET vale aqui também: com Material, Frete, Bônus e Total
// exibidos em NET ao lado, deixar Colheita/Estradas/Outros sempre em bruto
// fazia a MESMA linha misturar duas grandezas. O banco continua guardando
// BRUTO — quem digita com o toggle em NET tem o valor convertido na volta.
//
// Arredonda em 4 casas: em "Eq. Eucalipto" o preço convertido é dízima
// (179,2115 ÷ 0,92 = 194,795108695...) e netar produz o mesmo efeito, então sem
// isso a célula despejaria 16 dígitos. A guarda de _salvar (compara TEXTO com
// data-orig) é que impede esse arredondamento de virar gravação quando ninguém
// editou nada.
function _custoInpTxt(p, elem, v) {
  if (!v) return '';
  // isLocked=false: campo editável só existe em mês ABERTO, e mês aberto não
  // tem elemento congelado (ver _bloqueio_mes_fechado no backend e o
  // descongelamento em salvar_campo).
  const x = _custoExibir(p, _pvElem(p, elem, v, false));
  return String(Math.round(x * 1e4) / 1e4);
}

// Valor digitado numa célula de custo -> BRUTO na unidade nativa, que é o que
// o backend grava. Desfaz, na ordem inversa, o que _custoInpTxt aplicou.
function _custoInpParaBruto(p, elem, digitado) {
  const nativo = _custoBruto(p, digitado || 0);
  if (_modoPreco !== 'net') return nativo;
  const aliq = aliqElem(p, elem);
  return aliq < 1 ? Math.round((nativo / (1 - aliq)) * 1e4) / 1e4 : nativo;
}

// O mesmo par para a célula de MONTANTE (custo do mês em R$ cheio, mês sem
// volume). R$ é invariante à unidade — nenhum fator de conversão o toca —, mas
// o toggle de preço vale igual: sem isto, a mesma linha mostraria o preço por
// m³ em NET e o montante em bruto. Duas casas, que é a precisão de um R$.
function _montInpTxt(p, elem, v) {
  if (v == null) return '';
  return String(Math.round(_pvElem(p, elem, v, false) * 1e2) / 1e2);
}

function _montInpParaBruto(p, elem, digitado) {
  const v = digitado || 0;
  if (_modoPreco !== 'net') return v;
  const aliq = aliqElem(p, elem);
  return aliq < 1 ? Math.round((v / (1 - aliq)) * 1e2) / 1e2 : v;
}

// Toggle "Preço" (bruto/NET) — escolhe qual dos dois valores já calculados
// (bruto ou NET) deve ser exibido nas colunas somente-leitura de custo/valor.
// Os campos EDITÁVEIS (Colheita/Estradas/Outros) continuam sempre em bruto,
// que é o que fica gravado no banco — não passam por este helper.
function _pv(vBruto, vNet) { return _modoPreco === 'bruto' ? vBruto : vNet; }
function _labelPreco() { return _modoPreco === 'bruto' ? 'Bruto' : 'NET'; }

// Valor "bruto equivalente" de exibição para 1 elemento de custo num mês: se
// o elemento está travado ao realizado (Fechar Mês — isLocked), vRaw já é o
// NET do KOB1 — devolve o bruto equivalente (net / (1 - aliquota)), só para
// exibição; senão, vRaw já é bruto de cadastro, devolve como está. Mesma
// fórmula/guarda de core/views/projecoes.py::_grossup.
function _brutoExib(p, elem, vRaw, isLocked) {
  if (!isLocked) return vRaw || 0;
  const aliq = aliqElem(p, elem);
  return aliq < 1 ? (vRaw || 0) / (1 - aliq) : (vRaw || 0);
}
// Valor NET de exibição para 1 elemento: se travado, vRaw já é NET (não
// netar de novo); senão, desconta a alíquota normalmente.
function _netExib(p, elem, vRaw, isLocked) {
  if (isLocked) return vRaw || 0;
  return (vRaw || 0) * (1 - aliqElem(p, elem));
}
// Escolhe bruto-exib ou net-exib conforme o toggle _modoPreco, para 1
// elemento — decisão sempre baseada em fechado_elementos (isLocked), nunca
// em "mês passado"/data.
function _pvElem(p, elem, vRaw, isLocked) {
  return _modoPreco === 'bruto' ? _brutoExib(p, elem, vRaw, isLocked) : _netExib(p, elem, vRaw, isLocked);
}

// ── Custo do mês em valor cheio ───────────────────────────────────────────
// Mês sem volume de material não tem preço por m³: o custo entra em R$ cheio
// (PedidoCustoMensal.valor_total no backend). Esse montante NÃO passa pelo
// volume, então soma por fora do produto volume × unitário — inclusive quando o
// volume efetivo do mês passado troca para vol_real, que escalaria o valor.
// R$ também é invariante à unidade: nenhum fator de conversão o toca.
function _valorMes(md) {
  return _pv(md?.valor_mes_bruto_exib || 0, md?.valor_mes_net || 0);
}

// Unitário NET do mês só da parte que é preço × volume — tira o montante antes
// de dividir, senão ele seria escalado de novo ao multiplicar pelo volume
// efetivo.
function _unitNetMes(md) {
  const vol = md?.volume_m3 || 0;
  return vol > 0 ? ((md.total_net_rs || 0) - (md.valor_mes_net || 0)) / vol : 0;
}

let _anoBase         = screenState.get('proj:anoBase',         _anoAtual());
let _filial          = screenState.get('proj:filial',          '');
let _material        = screenState.get('proj:material',        '');
let _grupoMaterial   = screenState.get('proj:grupoMaterial',    '');
let _modoVol         = screenState.get('proj:modoVol',         'bruto');
let _modoPreco        = screenState.get('proj:modoPreco',       'net');
let _modalidadeFrete = screenState.get('proj:modalidadeFrete', '');
let _tipoContrato    = screenState.get('proj:tipoContrato',    '');
let _statusContrato  = screenState.get('proj:statusContrato',  '');
let _tipoFornecimento = screenState.get('proj:tipoFornecimento', '');
let _tipoBonificacao = screenState.get('proj:tipoBonificacao', '');
let _custosFiltro = new Set(screenState.get('proj:custosFiltro', []));
// Visão compacta: esconde as linhas de custo por elemento (Material, os
// Fretes, Colheita, Estradas e Outros) de cada pedido e deixa só o resultado
// — Volume, Entregue, Bônus e a linha "Total". Não filtra nem recalcula nada:
// os valores continuam entrando no Total e em todos os subtotais, só deixam
// de ser desenhados. Persiste como os outros modos de exibição.
//
// Desde 26/10/2026 é o PADRÃO, e cada pedido pode ser aberto sozinho (▸) sem
// ligar a visão completa da tela inteira — `_pedidosAbertos`. Nos dois modos,
// as linhas de custo zeradas no FY inteiro (Colheita, Estradas e Outros num
// contrato que não os tem, um frete sem tarifa) ficam escondidas atrás de um
// "mostrar linhas sem valor" por pedido — `_pedidosComZerados` —, porque as de
// Colheita/Estradas/Outros são editáveis e alguém pode precisar lançar nelas.
let _visaoCompacta = screenState.get('proj:visaoCompactaV2', true);
let _pedidosAbertos    = new Set();
let _pedidosComZerados = new Set();
let _busca           = screenState.get('proj:busca',           '');
let _data = null;

// ── Volume efetivo ───────────────────────────────────────────────────────
// Nota: "o mês está fechado" (algum pedido da grade fechado nele) só existe
// para o CABEÇALHO da grade, que oferece "Fechar Mês"/"Reabrir" — operações de
// mês. Tudo que decide sobre o dado de um pedido usa o flag do próprio
// pedido/mês; ver a nota em _volEfetivo.

// Volume efetivo de um mês — a base de TODA agregação da tela (cards, Subtotal
// Material/Filial, TOTAL GERAL, YTD/YTG/FY e o recálculo em memória depois de
// salvar). Só pedido/mês FECHADO troca o projetado pelo realizado do KOB1.
//
// O critério já foi o calendário, o que quebrava o mês vencido ainda não
// fechado: ele é projeção (o KOB1 dele está incompleto), mas a agregação usava
// vol_real — editar o volume de ago/2026 movia a célula e não movia o total.
//
// Depois passou a ser o mês da grade inteira, o que tinha o mesmo vício
// numa escala menor: `fechar_mes` pula o pedido sem volume e sem custo, então
// num mês com 90 pedidos fechados e 29 abertos os 29 ABERTOS também tinham a
// projeção trocada pelo realizado na soma. Agora quem decide é o flag do
// PRÓPRIO pedido/mês — mesma unidade de recalcular_realizados e da trava de
// edição.
function _volEfetivo(md, mes, ano) {
  return md?.fechado ? (md?.vol_real ?? md?.volume_m3 ?? 0) : (md?.volume_m3 || 0);
}

let _selecionados = new Set();  // carregado do banco via /projecoes/grade
let _volumesPorPedido = {};     // numero_pedido -> { volume_entregue, peso_faturado } (base ZCP015)
let _entreguePorContrato = {};  // numero_contrato -> soma de volume_entregue de TODOS os pedidos filhos (todas as filiais)
let _projecaoFuturaPorContrato = {};  // numero_contrato -> soma de volume_m3 já projetado nos meses futuros (todas as filiais)
let _pedidosPorContratoGlobal = new Map();  // numero_contrato -> nº de pedidos na grade (TODAS as filiais/materiais, sem filtro de período)
let _collapsed = new Set();
// Chaves (grupoKey/accKey) já vistas em algum render — usado só pra decidir
// o estado inicial (colapsado por padrão, economiza montar as linhas de
// material/fornecedor na primeira carga); depois que a chave é vista uma
// vez, o usuário controla via _toggleForn normalmente.
let _collapsedVistos = new Set();
// 'abrir' | 'fechar' só durante o render pedido por "Expandir/Recolher
// subtotais" (menu Ações) — força o estado de TODAS as chaves de grupo e de
// material, inclusive as de grupos ainda fechados, que só aparecem no render.
let _forcarSubtotais = null;

// Decide se a linha de subtotal (grupo ou material) está aberta.
function _subtotalAberto(chave) {
  if (_forcarSubtotais === 'abrir') _collapsed.delete(chave);
  else if (_forcarSubtotais === 'fechar') _collapsed.add(chave);
  else if (!_collapsedVistos.has(chave)) _collapsed.add(chave);  // fechado por padrão
  _collapsedVistos.add(chave);
  return !_collapsed.has(chave);
}
// accKey (mesma chave do toggle de Material) -> quantos pedidos revelados na
// grade. Default (ausente no Map) = _PEDIDOS_PAGINA. Paginação é só de
// renderização — os subtotais já são calculados a partir de TODOS os pedidos
// antes deste laço (ver _calcMatTotais), então não são afetados.
let _pedidosRevelados = new Map();
const _PEDIDOS_PAGINA = 10;
let _timers = {};

function _anoAtual() {
  const m = new Date().getMonth() + 1;
  return m >= 4 ? new Date().getFullYear() : new Date().getFullYear() - 1;
}

// A explicação da unidade era uma faixa fixa sob a barra, ocupando uma linha
// o tempo todo; hoje é a dica (title) do alternador de Volume.
function _atualizarBannerVol() {
  const el = document.getElementById('seg-modo-vol');
  if (!el) return;
  el.title = _modoVol === 'eq'
    ? 'Tudo em m³ equivalente de eucalipto: R$ ÷ volume convertido, em toda linha. '
      + 'Nas linhas de pedido e de material o preço na unidade original aparece pequeno '
      + 'embaixo, e o valor digitado é desconvertido ao salvar — o banco guarda sempre a unidade original.'
    : 'Tudo na unidade bruta de cada material, sem conversão — o que mistura kg, tonelada '
      + 'e m³ nos consolidados. Use "Eq. Eucalipto" para eles ficarem comparáveis.';
}

// ── Barra superior: alternadores, menus e filtros ativos ─────────────────────
// Os alternadores só trocam o valor do select escondido e disparam o change
// dele — quem decide o que redesenhar continua sendo o handler de sempre.
window._setModoProj = (selId, valor) => {
  const sel = document.getElementById(selId);
  if (!sel || sel.value === valor) return;
  sel.value = valor;
  sel.dispatchEvent(new Event('change'));
  _sincronizarAlternadores();
};

window._setVisaoProj = (compacta) => {
  if (_visaoCompacta === compacta) return;
  _visaoCompacta = compacta;
  screenState.set('proj:visaoCompactaV2', _visaoCompacta);
  _sincronizarAlternadores();
  // Só a grade muda — os totais agregados são os mesmos nas duas visões.
  renderGrade();
};

function _sincronizarAlternadores() {
  const marca = (id, atual) => document.querySelectorAll(`#${id} .pt-btn`)
    .forEach(b => b.classList.toggle('active', b.dataset.v === String(atual)));
  marca('seg-modo-vol', _modoVol);
  marca('seg-modo-preco', _modoPreco);
  marca('seg-visao', _visaoCompacta ? '1' : '0');
}

window._toggleProjMenu = (id) => {
  const alvo = document.getElementById(id);
  if (!alvo) return;
  const abrir = alvo.style.display === 'none';
  document.querySelectorAll('.proj-pop').forEach(p => { p.style.display = 'none'; });
  if (abrir) alvo.style.display = '';
};

// Clique fora fecha os menus; clique num item de menu (Ações, Ao vivo) também.
// Registrado uma vez — módulo ES é singleton.
document.addEventListener('mousedown', (e) => {
  if (!document.querySelector('.proj-pop')) return;
  if (e.target.closest('.proj-pop') || e.target.closest('[onclick*="_toggleProjMenu"]')) return;
  document.querySelectorAll('.proj-pop').forEach(p => { p.style.display = 'none'; });
});
document.addEventListener('click', (e) => {
  if (e.target.closest('.proj-pop-item')) {
    document.querySelectorAll('.proj-pop').forEach(p => { p.style.display = 'none'; });
  }
});

// Filtros do painel que estão ativos agora — [{rotulo, limpar}].
function _filtrosAtivosProj() {
  const ativos = [];
  const sel = (id, nome) => {
    const el = document.getElementById(id);
    if (!el || !el.value) return;
    const txt = el.selectedOptions?.[0]?.textContent?.trim() || el.value;
    ativos.push({ rotulo: `${nome}: ${txt}`, limpar: () => {
      el.value = ''; el.dispatchEvent(new Event('change', { bubbles: true }));
    } });
  };
  sel('sel-material', 'Material');
  sel('sel-grupo-material', 'Grupo');
  sel('sel-modalidade-frete', 'Frete');
  sel('sel-tipo-contrato', 'Contrato');
  sel('sel-status-contrato', 'Status');
  sel('sel-tipo-fornecimento', 'Fornecimento');
  sel('sel-tipo-bonificacao', 'Bônus');
  document.querySelectorAll('.chk-custo:checked').forEach(chk => {
    ativos.push({ rotulo: `Com custo: ${chk.parentElement.textContent.trim()}`, limpar: () => {
      chk.checked = false; chk.dispatchEvent(new Event('change', { bubbles: true }));
    } });
  });
  return ativos;
}

function _renderChipsFiltros() {
  const box = document.getElementById('proj-chips');
  const n   = document.getElementById('proj-filtros-n');
  if (!box) return;
  const ativos = _filtrosAtivosProj();
  if (n) n.textContent = ativos.length ? ` (${ativos.length})` : '';
  box.style.display = ativos.length ? 'flex' : 'none';
  box.innerHTML = '';
  ativos.forEach(a => {
    const chip = document.createElement('span');
    chip.style.cssText = 'display:inline-flex;align-items:center;gap:4px;font-size:11px;padding:2px 4px 2px 8px;'
      + 'border-radius:10px;background:var(--blue-light);color:var(--badge-blue-text);border:0.5px solid var(--blue-mid)';
    chip.textContent = a.rotulo;
    const x = document.createElement('button');
    x.type = 'button';
    x.setAttribute('data-readonly-ok', '');
    x.title = 'Remover este filtro';
    x.textContent = '×';
    x.style.cssText = 'border:none;background:none;cursor:pointer;color:inherit;font-size:13px;line-height:1;padding:0 2px';
    x.onclick = () => { a.limpar(); _renderChipsFiltros(); };
    chip.appendChild(x);
    box.appendChild(chip);
  });
}

// Zera tudo de uma vez e redesenha UMA vez. Disparar o change de cada filtro
// (como a etiqueta × faz, com um só) redesenharia totais e grade inteira uma
// vez por filtro ligado.
window._limparFiltrosProj = () => {
  if (!_filtrosAtivosProj().length) return;
  _material = ''; _grupoMaterial = ''; _modalidadeFrete = ''; _tipoContrato = '';
  _statusContrato = ''; _tipoFornecimento = ''; _tipoBonificacao = '';
  _custosFiltro.clear();
  for (const k of ['material', 'grupoMaterial', 'modalidadeFrete', 'tipoContrato',
                   'statusContrato', 'tipoFornecimento', 'tipoBonificacao']) {
    screenState.set(`proj:${k}`, '');
  }
  screenState.set('proj:custosFiltro', []);
  for (const id of ['sel-grupo-material', 'sel-modalidade-frete', 'sel-tipo-contrato',
                    'sel-status-contrato', 'sel-tipo-fornecimento', 'sel-tipo-bonificacao']) {
    const el = document.getElementById(id);
    if (el) el.value = '';
  }
  document.querySelectorAll('.chk-custo').forEach(c => { c.checked = false; });
  _popularFiltroMaterial();   // sem grupo, a lista de material volta a ser completa
  renderTotais(); renderGrade();
  _renderChipsFiltros();
};

// ══════════════════════════════════════════════════════════════════════════════
export async function renderProjecoes() {
  const root = document.getElementById('screen-root');
  root.innerHTML = `
    <div class="topbar" style="flex-wrap:wrap;gap:8px;min-height:auto;padding:8px 20px">
      <h2 style="flex:none">Projeção de Compra</h2>
      <span id="frescor-proj" style="font-size:11px;color:var(--text2)"></span>
      <div style="position:relative;width:280px;margin-left:20px">
        <input type="text" id="inp-busca-proj"
          placeholder="Buscar fornecedor, fazenda, N° JUR, pedido..."
          style="width:100%;height:28px;font-size:12px;padding-left:26px;box-sizing:border-box" data-readonly-ok />
        <span style="position:absolute;left:8px;top:50%;transform:translateY(-50%);
                     color:var(--text3);pointer-events:none">⌕</span>
      </div>
      <div style="display:flex;align-items:center;gap:10px;margin-left:auto;flex-wrap:wrap">

        <!-- Filtros principais sempre à vista; o resto mora no painel "Filtros".
             Os controles do painel mantêm os mesmos ids, então os handlers
             abaixo (e o Excel, que lê o mesmo estado) não mudam. -->
        <div style="display:flex;align-items:center;gap:6px" data-readonly-ok>
          <label style="font-size:11px;color:var(--text2)">FY</label>
          <select id="sel-ano" style="height:28px;font-size:12px;width:80px">
                ${SAFRAS_SELECT.map(y =>
        `<option value="${y}" ${y === _anoBase ? 'selected' : ''}>${_rotuloFY(y)}</option>`).join('')}
                <option value="todas" ${_anoBase === 'todas' ? 'selected' : ''}>Todas</option>
              </select>
          <label style="font-size:11px;color:var(--text2);margin-left:4px">Filial</label>
          <select id="sel-filial" style="height:28px;font-size:12px;width:130px">
                <option value="">Todas</option>
                ${(window._app?.filiaisCache||[]).filter(f=>f.ativo!==false).map(f=>`<option value="${f.codigo}" ${_filial===f.codigo?'selected':''}>${f.codigo} — ${f.sigla}</option>`).join('')}
              </select>
          <div style="position:relative">
            <button type="button" id="btn-proj-filtros" class="btn btn-sm" data-readonly-ok
              style="height:28px" onclick="window._toggleProjMenu('proj-filtros-pop')">
              Filtros<span id="proj-filtros-n"></span> ▾
            </button>
            <div id="proj-filtros-pop" class="proj-pop" data-readonly-ok style="display:none;position:absolute;top:32px;right:0;z-index:60;padding:4px;background:var(--bg);border:0.5px solid var(--border2);border-radius:6px;box-shadow:0 6px 18px var(--shadow);width:420px;padding:12px">
              <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px 12px">
                <label style="font-size:11px;color:var(--text2);display:flex;flex-direction:column;gap:2px">Material
                  <select id="sel-material" style="height:26px;font-size:12px;width:100%">
                <option value="">Todos</option>
              </select>
                </label>
                <label style="font-size:11px;color:var(--text2);display:flex;flex-direction:column;gap:2px">Grupo
                  <select id="sel-grupo-material" style="height:26px;font-size:12px;width:100%">
                <option value="">Todos</option>
              </select>
                </label>
                <label style="font-size:11px;color:var(--text2);display:flex;flex-direction:column;gap:2px">Frete
                  <select id="sel-modalidade-frete" style="height:26px;font-size:12px;width:100%">
                <option value="" ${_modalidadeFrete === '' ? 'selected' : ''}>Todos</option>
                <option value="FOB" ${_modalidadeFrete === 'FOB' ? 'selected' : ''}>FOB</option>
                <option value="CIF" ${_modalidadeFrete === 'CIF' ? 'selected' : ''}>CIF</option>
              </select>
                </label>
                <label style="font-size:11px;color:var(--text2);display:flex;flex-direction:column;gap:2px">Tipo de contrato
                  <select id="sel-tipo-contrato" style="height:26px;font-size:12px;width:100%">
                <option value="" ${_tipoContrato === '' ? 'selected' : ''}>Todos</option>
                <option value="SPOT" ${_tipoContrato === 'SPOT' ? 'selected' : ''}>SPOT</option>
                <option value="JURIDICO" ${_tipoContrato === 'JURIDICO' ? 'selected' : ''}>Jurídico</option>
              </select>
                </label>
                <label style="font-size:11px;color:var(--text2);display:flex;flex-direction:column;gap:2px">Status
                  <select id="sel-status-contrato" style="height:26px;font-size:12px;width:100%">
                <option value="" ${_statusContrato === '' ? 'selected' : ''}>Todos</option>
                <option value="ATIVO" ${_statusContrato === 'ATIVO' ? 'selected' : ''}>Ativo</option>
                <option value="ENCERRADO" ${_statusContrato === 'ENCERRADO' ? 'selected' : ''}>Encerrado</option>
                <option value="A_INICIAR" ${_statusContrato === 'A_INICIAR' ? 'selected' : ''}>A iniciar</option>
                <option value="SUSPENSO" ${_statusContrato === 'SUSPENSO' ? 'selected' : ''}>Suspenso</option>
              </select>
                </label>
                <label style="font-size:11px;color:var(--text2);display:flex;flex-direction:column;gap:2px">Tipo de fornecimento
                  <select id="sel-tipo-fornecimento" style="height:26px;font-size:12px;width:100%">
                <option value="" ${_tipoFornecimento === '' ? 'selected' : ''}>Todos</option>
                <option value="INTERCOMPANY" ${_tipoFornecimento === 'INTERCOMPANY' ? 'selected' : ''}>Intercompany</option>
                <option value="EXTERNO" ${_tipoFornecimento === 'EXTERNO' ? 'selected' : ''}>Externo</option>
              </select>
                </label>
                <label style="font-size:11px;color:var(--text2);display:flex;flex-direction:column;gap:2px">Tipo de bônus
                  <select id="sel-tipo-bonificacao" style="height:26px;font-size:12px;width:100%">
                <option value="" ${_tipoBonificacao === '' ? 'selected' : ''}>Todos</option>
                <option value="MENSAL" ${_tipoBonificacao === 'MENSAL' ? 'selected' : ''}>Cadência mensal</option>
                <option value="VOLUME_ACUMULADO" ${_tipoBonificacao === 'VOLUME_ACUMULADO' ? 'selected' : ''}>A cada N m³ acumulados</option>
                <option value="FIM_CONTRATO" ${_tipoBonificacao === 'FIM_CONTRATO' ? 'selected' : ''}>Fim do contrato</option>
              </select>
                </label>
              </div>
              <div style="margin-top:10px;margin-bottom:4px;font-size:11px;color:var(--text2)">Só contratos com o custo:</div>
              <div style="display:flex;gap:8px;flex-wrap:wrap">
                <label style="font-size:11px;display:flex;align-items:center;gap:3px;cursor:pointer">
                  <input type="checkbox" class="chk-custo" data-elem="COLHEITA" ${_custosFiltro.has('COLHEITA') ? 'checked' : ''} style="cursor:pointer" /> Colheita
                </label>
                <label style="font-size:11px;display:flex;align-items:center;gap:3px;cursor:pointer">
                  <input type="checkbox" class="chk-custo" data-elem="ESTRADAS" ${_custosFiltro.has('ESTRADAS') ? 'checked' : ''} style="cursor:pointer" /> Estradas
                </label>
                <label style="font-size:11px;display:flex;align-items:center;gap:3px;cursor:pointer">
                  <input type="checkbox" class="chk-custo" data-elem="BONIFICACAO" ${_custosFiltro.has('BONIFICACAO') ? 'checked' : ''} style="cursor:pointer" /> Bônus
                </label>
                <label style="font-size:11px;display:flex;align-items:center;gap:3px;cursor:pointer">
                  <input type="checkbox" class="chk-custo" data-elem="FRETE" ${_custosFiltro.has('FRETE') ? 'checked' : ''} style="cursor:pointer" /> Frete
                </label>
              </div>
              <div style="display:flex;justify-content:flex-end;margin-top:10px;padding-top:8px;border-top:0.5px solid var(--border2)">
                <button type="button" class="btn btn-sm" data-readonly-ok onclick="window._limparFiltrosProj()">Limpar filtros</button>
              </div>
            </div>
          </div>
        </div>

        <div style="width:1px;align-self:stretch;background:var(--border2)"></div>

        <!-- Modos de exibição: alternadores, como na Gestão de Custos. Os selects
             originais continuam escondidos e são eles que disparam os handlers. -->
        <div style="display:flex;align-items:center;gap:6px" data-readonly-ok>
          <select id="sel-modo-vol" style="display:none">
            <option value="bruto" ${_modoVol === 'bruto' ? 'selected' : ''}>Unid. bruta</option>
            <option value="eq" ${_modoVol === 'eq' ? 'selected' : ''}>Eq. Eucalipto</option>
          </select>
          <select id="sel-modo-preco" style="display:none">
            <option value="net" ${_modoPreco === 'net' ? 'selected' : ''}>NET</option>
            <option value="bruto" ${_modoPreco === 'bruto' ? 'selected' : ''}>Bruto</option>
          </select>
          <div id="seg-modo-vol" style="display:flex;border:0.5px solid var(--border2);border-radius:6px;overflow:hidden">
            <button type="button" class="pt-btn" data-readonly-ok data-v="bruto" onclick="window._setModoProj('sel-modo-vol','bruto')">Unid. bruta</button>
            <button type="button" class="pt-btn" data-readonly-ok data-v="eq" onclick="window._setModoProj('sel-modo-vol','eq')">Eq. Eucalipto</button>
          </div>
          <div id="seg-modo-preco" style="display:flex;border:0.5px solid var(--border2);border-radius:6px;overflow:hidden">
            <button type="button" class="pt-btn" data-readonly-ok data-v="net" onclick="window._setModoProj('sel-modo-preco','net')">NET</button>
            <button type="button" class="pt-btn" data-readonly-ok data-v="bruto" onclick="window._setModoProj('sel-modo-preco','bruto')">Bruto</button>
          </div>
          <div id="seg-visao" style="display:flex;border:0.5px solid var(--border2);border-radius:6px;overflow:hidden"
               title="Compacta esconde, em cada pedido, as linhas de custo por elemento (Material, Fretes, Colheita, Estradas e Outros) e deixa Volume, Entregue, Bônus e Total. Use ▸ no pedido para abrir só ele. Os valores continuam contando no Total e nos subtotais.">
            <button type="button" class="pt-btn" data-readonly-ok data-v="1" onclick="window._setVisaoProj(true)">Compacta</button>
            <button type="button" class="pt-btn" data-readonly-ok data-v="0" onclick="window._setVisaoProj(false)">Completa</button>
          </div>
        </div>

        <div style="width:1px;align-self:stretch;background:var(--border2)"></div>

        <!-- Ações: uma em destaque, o resto em menus e em cor neutra. -->
        <div style="display:flex;align-items:center;gap:6px">
          <button class="btn btn-primary btn-sm" style="height:28px" onclick="window._abrirAddProjecao()">
            + Adicionar projeção
          </button>
          <div style="position:relative">
            <button type="button" class="btn btn-sm" data-readonly-ok style="height:28px"
              onclick="window._toggleProjMenu('proj-acoes-pop')">Ações ▾</button>
            <div id="proj-acoes-pop" class="proj-pop" style="display:none;position:absolute;top:32px;right:0;z-index:60;padding:4px;background:var(--bg);border:0.5px solid var(--border2);border-radius:6px;box-shadow:0 6px 18px var(--shadow);min-width:230px">
              <button class="btn btn-sm proj-pop-item" onclick="window._abrirRealizados()"
                title="Traz para a grade contratos com realizado no KOB1 e sem projeção no mês">+ Proj. Retroativa</button>
              <button id="btn-recalcular" class="btn btn-sm proj-pop-item" data-readonly-ok
                title="Re-lê o KOB1 e atualiza o volume dos meses já FECHADOS. Mês vencido e ainda não fechado continua como projeção — use Fechar Mês."
                onclick="window._recalcularRealizados()">↺ Atualizar</button>
              <button id="btn-atualizar-bonus" class="btn btn-sm proj-pop-item" data-readonly-ok
                onclick="window._atualizarBonus()">🎁 Atualizar Bônus</button>
              <div style="height:1px;margin:4px 2px;background:var(--border2)"></div>
              <button class="btn btn-sm proj-pop-item" data-readonly-ok
                title="Abre todos os subtotais de todas as filiais: grupos (mostra os materiais) e materiais (mostra os fornecedores)."
                onclick="window._expandirSubtotais(true)">⊞ Expandir subtotais</button>
              <button class="btn btn-sm proj-pop-item" data-readonly-ok
                title="Fecha todos os grupos e materiais, deixando só os subtotais de cada filial e grupo."
                onclick="window._expandirSubtotais(false)">⊟ Recolher subtotais</button>
            </div>
          </div>
          <div style="position:relative">
            <button type="button" class="btn btn-sm" data-readonly-ok style="height:28px"
              onclick="window._toggleProjMenu('proj-vivo-pop')">Ao vivo ▾</button>
            <div id="proj-vivo-pop" class="proj-pop" style="display:none;position:absolute;top:32px;right:0;z-index:60;padding:4px;background:var(--bg);border:0.5px solid var(--border2);border-radius:6px;box-shadow:0 6px 18px var(--shadow);min-width:230px">
              <button id="btn-custos-espelho" class="btn btn-sm proj-pop-item" data-readonly-ok
                title="Abre a Gestão de Custos de Entrada numa segunda janela (pode ir para outro monitor). Enquanto ela estiver aberta, cada volume ou custo salvo aqui redesenha os gráficos lá — os filtros de lá continuam valendo."
                onclick="window._abrirEspelho('analises')">⧉ Custos ao vivo</button>
            </div>
          </div>
          <button id="btn-exportar-excel" class="btn btn-sm" data-readonly-ok style="height:28px"
            title="Escolhe as linhas e os subtotais e gera o Excel"
            onclick="window._dialogoExportarProjecoes()">↓ Excel</button>
        </div>
      </div>
    </div>

    <!-- Filtros ativos do painel, como etiquetas removíveis — some quando não há
         nenhum. Toma o lugar do aviso fixo de unidade, que agora é o title do
         alternador de Volume (ver _atualizarBannerVol). -->
    <div id="proj-chips" style="display:none;padding:6px 20px 0;gap:6px;flex-wrap:wrap;align-items:center"></div>

    <!-- Totalizadores (só dos selecionados) -->
    <div id="totais-filial" style="padding:10px 20px 0;background:var(--bg)"></div>

    <!-- Área de conteúdo com scroll completo -->
    <div style="flex:1;overflow:auto;padding:0 20px 20px;min-height:0" id="proj-scroll">
      <div id="proj-container">
        <div class="empty-state" style="padding:40px">
          Clique em <strong>+ Adicionar projeção</strong> para selecionar contratos.
        </div>
      </div>
    </div>`;
  mostrarFrescor('frescor-proj', ['ZCP015']);

  document.getElementById('sel-ano').onchange = e => {
    _anoBase = e.target.value === 'todas' ? 'todas' : +e.target.value;
    screenState.set('proj:anoBase', _anoBase); _data = null; recarregar();
  };
  document.getElementById('sel-filial').onchange = e => {
    _filial = e.target.value; screenState.set('proj:filial', _filial); _data = null; recarregar();
  };
  document.getElementById('sel-material').onchange = e => {
    _material = e.target.value; screenState.set('proj:material', _material); renderTotais(); renderGrade();
  };
  document.getElementById('sel-grupo-material').onchange = e => {
    _grupoMaterial = e.target.value; screenState.set('proj:grupoMaterial', _grupoMaterial);
    _popularFiltroMaterial();
    renderTotais(); renderGrade();
  };
  document.getElementById('sel-modalidade-frete').onchange = e => {
    _modalidadeFrete = e.target.value; screenState.set('proj:modalidadeFrete', _modalidadeFrete); renderTotais(); renderGrade();
  };
  document.getElementById('sel-tipo-contrato').onchange = e => {
    _tipoContrato = e.target.value; screenState.set('proj:tipoContrato', _tipoContrato); renderTotais(); renderGrade();
  };
  document.getElementById('sel-status-contrato').onchange = e => {
    _statusContrato = e.target.value; screenState.set('proj:statusContrato', _statusContrato); renderTotais(); renderGrade();
  };
  document.getElementById('sel-tipo-fornecimento').onchange = e => {
    _tipoFornecimento = e.target.value; screenState.set('proj:tipoFornecimento', _tipoFornecimento); renderTotais(); renderGrade();
  };
  document.getElementById('sel-tipo-bonificacao').onchange = e => {
    _tipoBonificacao = e.target.value; screenState.set('proj:tipoBonificacao', _tipoBonificacao); renderTotais(); renderGrade();
  };
  document.querySelectorAll('.chk-custo').forEach(chk => {
    chk.onchange = () => {
      if (chk.checked) _custosFiltro.add(chk.dataset.elem); else _custosFiltro.delete(chk.dataset.elem);
      screenState.set('proj:custosFiltro', [..._custosFiltro]);
      renderTotais(); renderGrade();
    };
  });
  document.getElementById('sel-modo-vol').onchange = e => {
    _modoVol = e.target.value; screenState.set('proj:modoVol', _modoVol);
    _atualizarBannerVol(); renderTotais(); renderGrade();
  };
  _atualizarBannerVol();
  document.getElementById('sel-modo-preco').onchange = e => {
    _modoPreco = e.target.value; screenState.set('proj:modoPreco', _modoPreco);
    renderTotais(); renderGrade();
  };
  // Qualquer mudança dentro do painel de filtros redesenha as etiquetas. O
  // handler do próprio controle roda antes (o evento sobe do select até aqui),
  // então o estado já está atualizado quando as etiquetas são montadas.
  document.getElementById('proj-filtros-pop').addEventListener('change', _renderChipsFiltros);
  _sincronizarAlternadores();
  _renderChipsFiltros();
  const inpBusca = document.getElementById('inp-busca-proj');
  inpBusca.value = _busca;
  const _renderBuscaDebounced = debounce(() => { renderTotais(); renderGrade(); }, 250);
  inpBusca.oninput = e => {
    _busca = e.target.value.trim();
    screenState.set('proj:busca', _busca);
    _renderBuscaDebounced();
  };

  await _popularFiltroFilial();
  if (_data) {
    _atualizarBannerVol();
    _popularFiltroMaterial();
    _popularFiltroGrupoMaterial();
    renderTotais();
    renderGrade();
  } else {
    await recarregar();
  }
}

// ── Tarifas de Frete (atalho inline) ─────────────────────────────────────────
const _MODS_FRETE = [
  { key: 'REVERSA',     label: 'Frete Reversa'  },
  { key: 'BIO_PIRANHA', label: 'Bio de Piranha' },
  { key: 'DEDICADO',    label: 'Dedicado'        },
];
const _filialLabel = (cod) => {
  const f = (window._app?.filiaisCache||[]).find(x=>x.codigo===String(cod));
  return f?.sigla || String(cod);
};

function _fmtDataFrete(s) {
  if (!s) return '—';
  const [y, m, d] = s.split('-');
  return `${d}/${m}/${y}`;
}

// Formato compacto para as colunas de resumo (Dt. Início/Dt. Fim): MMM/AA.
function _fmtMesAno(s) {
  if (!s) return '—';
  const [y, m] = s.split('-');
  return `${MESES_NOME[+m]}/${y.slice(2)}`;
}

// ── Mini-tabela de resumo (JUR / vigência / quantidades / antecipação) ─────
// Usada nas linhas de resumo (fornecedor, grupo, material, filial, total)
// para alinhar os badges de totais em colunas com cabeçalho, em vez de texto
// solto — sempre antes das colunas de mês. `colunas`: [{label, value, cor}].
function _resumoCols(colunas, corLabel, corValor) {
  const cel = (txt, extra) => `<td style="padding:0 6px 1px 0;border:none;white-space:nowrap;${extra}">${txt}</td>`;
  return `<table style="border-collapse:collapse;width:auto;align-self:flex-start;margin-top:3px">
    <tr>${colunas.map(c => cel(c.label,
      `font-size:8px;font-weight:600;text-transform:uppercase;letter-spacing:.02em;color:${c.corLabel || corLabel}`)).join('')}</tr>
    <tr>${colunas.map(c => cel(c.value, `font-size:11px;font-weight:700;color:${c.cor || corValor || corLabel}`)).join('')}</tr>
  </table>`;
}

// Linha "Volume" (Grupo/Material/Subtotal Filial/TOTAL GERAL) — mesmo padrão
// da linha "Volume" do pedido (renderPedidoRows), só que agregada e somente
// leitura. `segCalc` é o mesmo array já calculado pra linha combinada de
// antes (usa só os campos *Vol). `opts`: { bg, bgYtd, bgYtg, bgFy, color }.
function _renderVolumeRow(label, unidLabel, mesesFY, vols, segCalc, opts) {
  const { bg, bgYtd, bgYtg, bgFy, color } = opts;
  return `<tr style="background:${bg}">
    <td style="${TD_LABEL};font-weight:600;padding:5px 10px;font-size:11px;color:${color};background:${bg}">${label}${unidLabel ? ` <span style="font-size:9px;color:${color}">${unidLabel}</span>` : ''}</td>
    ${mesesFY.map((_, i) => `
    <td style="${TD};background:${bg};text-align:right"><span style="font-size:11px;color:${color}">${vols[i] > 0 ? fmtVol(vols[i]) : '—'}</span></td>`).join('')}
    ${segCalc.map(seg => `
    <td style="${TD};background:${bgYtd};text-align:right"><span style="font-size:11px;color:${color}">${seg.ytdVol > 0 ? fmtVol(seg.ytdVol) : '—'}</span></td>
    <td style="${TD};background:${bgYtg};text-align:right"><span style="font-size:11px;color:${color}">${seg.ytgVol > 0 ? fmtVol(seg.ytgVol) : '—'}</span></td>
    <td style="${TD};background:${bgFy};text-align:right"><span style="font-size:11px;color:${color};font-weight:600">${seg.fyVol > 0 ? fmtVol(seg.fyVol) : '—'}</span></td>`).join('')}
    <td style="${TD};background:${bg}"></td>
  </tr>`;
}

// Linha "Total NET/Bruto" (Grupo/Material/Subtotal Filial/TOTAL GERAL) —
// preço unitário + R$ (sem volume), mesmo padrão do "Total NET" do pedido
// (renderPedidoRows/netRow). `nets`/`rsArr` já calculados pra linha combinada
// de antes. `opts`: { bg, bgYtd, bgYtg, bgFy, colorNet, colorRs }.
//
// `unidLabel` é obrigatório de fato, mesmo com default: em "Unid. bruta" os
// níveis desta tela não estão todos na mesma grandeza (cada material na sua
// unidade, consolidado somando kg com m³), então o rótulo é o único jeito de o
// leitor saber que R$/TO e R$/m³ não se comparam.
//
// `sub` é o segundo número, pequeno, com o MESMO R$ dividido por outro volume:
// `{ vols, key: 'Nat'|'Eq', label }`. Em "Eq. Eucalipto" a linha de um material
// (ou de um grupo homogêneo) mostra o m³ eq. como número principal e o preço na
// unidade original embaixo — o `key` diz qual volume do segCalc usar nos
// recortes YTD/YTG/FY, que já carregam as duas somas.
function _renderTotalRow(mesesFY, nets, rsArr, segCalc, opts, unidLabel = 'm³', sub = null) {
  const { bg, bgYtd, bgYtg, bgFy, colorNet, colorRs } = opts;
  const unid = unidLabel || 'un';
  const subNum = (rs, v) => (sub && v > 0 && rs > 0)
    ? `<div style="font-size:9px;color:var(--text3);font-weight:400" title="Mesmo R$ na unidade original do material (R$/${esc(sub.label)})">${fmtDec(rs / v)} ${esc(sub.label)}</div>`
    : '';
  return `<tr style="background:${bg}">
    <td style="${TD_LABEL};font-weight:600;padding:5px 10px;font-size:11px;color:${colorNet};background:${bg}">Total ${_labelPreco()}<br><span style="font-size:9px;color:${colorNet}">R$/${esc(unid)} | R$${sub ? ` | R$/${esc(sub.label)}` : ''}</span></td>
    ${mesesFY.map((_, i) => {
      const net = nets[i] || 0, rs = rsArr[i] || 0;
      return `<td style="${TD};background:${bg};text-align:right">
        <div style="font-size:11px;color:${colorNet};font-weight:600">${net > 0 ? fmtDec(net) : '—'}</div>
        ${rs > 0 ? `<div style="font-size:11px;color:${colorRs};font-weight:600">${fmtRSInteiro(rs)}</div>` : ''}
        ${subNum(rs, sub ? (sub.vols[i] || 0) : 0)}
      </td>`;
    }).join('')}
    ${segCalc.map(seg => `
    <td style="${TD};background:${bgYtd};text-align:right">
      <div style="font-size:11px;color:${colorNet};font-weight:600">${seg.ytdVol > 0 ? fmtDec(seg.ytdUnit) : ''}</div>
      <div style="font-size:11px;color:${colorRs};font-weight:600">${seg.ytdRS > 0 ? fmtRSInteiro(seg.ytdRS) : ''}</div>
      ${subNum(seg.ytdRS, sub ? (seg[`ytdVol${sub.key}`] || 0) : 0)}
    </td>
    <td style="${TD};background:${bgYtg};text-align:right">
      <div style="font-size:11px;color:${colorNet};font-weight:600">${seg.ytgVol > 0 ? fmtDec(seg.ytgUnit) : ''}</div>
      <div style="font-size:11px;color:${colorRs};font-weight:600">${seg.ytgRS > 0 ? fmtRSInteiro(seg.ytgRS) : ''}</div>
      ${subNum(seg.ytgRS, sub ? (seg[`ytgVol${sub.key}`] || 0) : 0)}
    </td>
    <td style="${TD};background:${bgFy};text-align:right">
      <div style="font-size:11px;color:${colorNet};font-weight:600">${seg.fyVol > 0 ? fmtDec(seg.fyUnit) : ''}</div>
      <div style="font-size:11px;color:${colorRs};font-weight:600">${seg.fyRS > 0 ? fmtRSInteiro(seg.fyRS) : ''}</div>
      ${subNum(seg.fyRS, sub ? (seg[`fyVol${sub.key}`] || 0) : 0)}
    </td>`).join('')}
    <td style="${TD};background:${bg}"></td>
  </tr>`;
}

function _renderListaTarifas(list, contratoId, filial, fornNome, fazenda) {
  if (!list.length) {
    return `<p style="color:var(--text3);font-size:12px;margin:0;padding:6px 0">
      Nenhuma tarifa cadastrada para esta filial.
    </p>`;
  }
  return `<table style="width:100%;border-collapse:collapse;font-size:12px">
    <thead>
      <tr style="border-bottom:1px solid var(--border)">
        <th style="text-align:left;padding:4px 6px;font-weight:600;color:var(--text2)">Modalidade</th>
        <th style="text-align:right;padding:4px 6px;font-weight:600;color:var(--text2)">R$/m³</th>
        <th style="padding:4px 6px;font-weight:600;color:var(--text2)">Vigência</th>
        <th></th>
      </tr>
    </thead>
    <tbody>
      ${list.map(t => `
        <tr id="tf-row-${t.id}" style="border-bottom:1px solid var(--border)">
          <td style="padding:5px 6px">${t.modalidade_label}</td>
          <td style="text-align:right;padding:5px 6px;font-weight:500;font-variant-numeric:tabular-nums">
            ${t.preco.toLocaleString('pt-BR', { minimumFractionDigits: 2 })}
          </td>
          <td style="padding:5px 6px;white-space:nowrap;color:var(--text2)">
            ${_fmtDataFrete(t.data_inicio)} → ${_fmtDataFrete(t.data_fim)}
          </td>
          <td style="padding:5px 6px;white-space:nowrap">
            <button class="btn btn-sm"
              onclick='window._freteEditRow(${t.id},${contratoId},${JSON.stringify(filial)},${JSON.stringify(fornNome)},${JSON.stringify(fazenda)})'
              style="font-size:10px">✏</button>
            <button class="btn btn-sm"
              onclick='window._freteDelRow(${t.id},${contratoId},${JSON.stringify(filial)},${JSON.stringify(fornNome)},${JSON.stringify(fazenda)})'
              style="font-size:10px;margin-left:3px;color:var(--red);border-color:var(--red)">✕</button>
          </td>
        </tr>`).join('')}
    </tbody>
  </table>`;
}

window._abrirFretePedido = async (contratoId, filial, fornNome, fazenda) => {
  let tarifas = [];
  try {
    const todas = await api.tarifaFrete.listar({ contrato_id: contratoId });
    tarifas = todas.filter(t => t.filial === String(filial));
  } catch (e) {
    toast('Erro ao carregar tarifas: ' + e.message, 'error');
    return;
  }

  const titulo = fazenda ? `${fornNome} / ${fazenda}` : fornNome;
  const filLabel = _filialLabel(filial);

  // Coletar números de pedido do contrato+filial
  const numsPedido = [];
  Object.values(_data?.hierarquia || {}).forEach(mats =>
    Object.values(mats).forEach(mat =>
      mat.pedidos.forEach(p => {
        if (p.contrato_id === contratoId && p.filial === String(filial) && p.numero_pedido)
          numsPedido.push(p.numero_pedido);
      })
    )
  );
  const pedidosBadges = numsPedido.length
    ? numsPedido.map(n =>
        `<span style="font-size:9px;font-family:var(--font-mono);background:var(--bg2);
                      border:0.5px solid var(--border);border-radius:3px;padding:1px 5px">
          ${esc(n)}
        </span>`).join(' ')
    : '';

  showModal(`
    <div class="modal-header">
      <div>
        <h3 style="margin:0;font-size:14px">Tarifas de Frete</h3>
        <div style="font-size:11px;color:var(--text2);margin-top:2px;display:flex;align-items:center;gap:6px;flex-wrap:wrap">
          ${esc(titulo)} &nbsp;·&nbsp; Filial ${filial} — ${filLabel}
          ${pedidosBadges}
        </div>
      </div>
    </div>
    <div class="modal-body" style="display:flex;flex-direction:column;gap:16px">

      <div id="lista-tarifas-inline">
        ${_renderListaTarifas(tarifas, contratoId, filial, fornNome, fazenda)}
      </div>

      <div style="border-top:1px solid var(--border);padding-top:14px">
        <div style="font-size:11px;font-weight:600;color:var(--text2);text-transform:uppercase;
                    letter-spacing:.05em;margin-bottom:10px">Nova tarifa</div>
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px">
          <div class="form-group" style="margin:0">
            <label class="form-label">Modalidade *</label>
            <select id="nova-tf-mod" style="width:100%">
              ${_MODS_FRETE.map(m => `<option value="${m.key}">${m.label}</option>`).join('')}
            </select>
          </div>
          <div class="form-group" style="margin:0">
            <label class="form-label">Preço (R$/m³) *</label>
            <input type="number" id="nova-tf-preco" step="0.01" min="0"
              placeholder="0,00" style="width:100%" />
          </div>
          <div class="form-group" style="margin:0">
            <label class="form-label">Data início *</label>
            <input type="date" id="nova-tf-ini" style="width:100%" />
          </div>
          <div class="form-group" style="margin:0">
            <label class="form-label">Data fim *</label>
            <input type="date" id="nova-tf-fim" style="width:100%" />
          </div>
        </div>
        <div style="text-align:right;margin-top:10px">
          <button class="btn btn-primary btn-sm" id="btn-nova-tf">+ Adicionar</button>
        </div>
      </div>

    </div>
    <div class="modal-footer">
      <button class="btn" id="btn-fechar-frete">Fechar</button>
    </div>`,
    { width: '540px' }
  );

  document.getElementById('btn-fechar-frete').onclick = () => closeModal();
  document.getElementById('btn-nova-tf').onclick = async () => {
    const mod   = document.getElementById('nova-tf-mod').value;
    const preco = parseFloat(document.getElementById('nova-tf-preco').value);
    const ini   = document.getElementById('nova-tf-ini').value;
    const fim   = document.getElementById('nova-tf-fim').value;

    if (!mod || isNaN(preco) || preco <= 0 || !ini || !fim) {
      toast('Preencha todos os campos.', 'error'); return;
    }
    if (fim < ini) { toast('Data fim deve ser posterior à data início.', 'error'); return; }

    const btn = document.getElementById('btn-nova-tf');
    btn.disabled = true; btn.textContent = 'Salvando...';
    try {
      await api.tarifaFrete.criar({ contrato_id: contratoId, filial, modalidade: mod, preco, data_inicio: ini, data_fim: fim });
      toast('Tarifa adicionada.');
      const atualizadas = (await api.tarifaFrete.listar({ contrato_id: contratoId })).filter(t => t.filial === String(filial));
      document.getElementById('lista-tarifas-inline').innerHTML =
        _renderListaTarifas(atualizadas, contratoId, filial, fornNome, fazenda);
      document.getElementById('nova-tf-preco').value = '';
      document.getElementById('nova-tf-ini').value   = '';
      document.getElementById('nova-tf-fim').value   = '';
    } catch (e) {
      toast(e.message, 'error');
    } finally {
      btn.disabled = false; btn.textContent = '+ Adicionar';
    }
  };
};

window._freteEditRow = (id, contratoId, filial, fornNome, fazenda) => {
  const row = document.getElementById(`tf-row-${id}`);
  if (!row) return;
  // Pega valores atuais da linha para pré-preencher
  const cells = row.querySelectorAll('td');
  const precoTxt = cells[1]?.textContent.trim().replace(',', '.').replace(/\./g, '').replace(',', '.') || '';
  // Extrai datas da forma DD/MM/AAAA → AAAA-MM-DD
  const toIso = s => { if (!s || s === '—') return ''; const [d,m,y] = s.split('/'); return `${y}-${m}-${d}`; };
  const vigencia = cells[2]?.textContent.trim().split('→').map(s => toIso(s.trim()));
  const ini = vigencia?.[0] || '';
  const fim = vigencia?.[1] || '';

  row.innerHTML = `
    <td colspan="2" style="padding:4px 6px">
      <input type="number" id="edit-tf-preco-${id}" step="0.01" min="0"
        value="${parseFloat(cells[1]?.textContent.replace(/\./g,'').replace(',','.')) || ''}"
        style="width:100%;height:26px;font-size:12px" />
    </td>
    <td style="padding:4px 6px;white-space:nowrap">
      <input type="date" id="edit-tf-ini-${id}" value="${ini}"
        style="width:110px;height:26px;font-size:11px" />
      →
      <input type="date" id="edit-tf-fim-${id}" value="${fim}"
        style="width:110px;height:26px;font-size:11px" />
    </td>
    <td style="padding:4px 6px;white-space:nowrap">
      <button class="btn btn-sm btn-primary"
        onclick='window._freteEditSave(${id},${contratoId},${JSON.stringify(filial)},${JSON.stringify(fornNome)},${JSON.stringify(fazenda)})'
        style="font-size:10px">✓ Salvar</button>
      <button class="btn btn-sm"
        onclick='window._abrirFretePedido(${contratoId},${JSON.stringify(filial)},${JSON.stringify(fornNome)},${JSON.stringify(fazenda)})'
        style="font-size:10px;margin-left:3px">✕</button>
    </td>`;
};

window._freteEditSave = async (id, contratoId, filial, fornNome, fazenda) => {
  const preco = parseFloat(document.getElementById(`edit-tf-preco-${id}`)?.value);
  const ini   = document.getElementById(`edit-tf-ini-${id}`)?.value;
  const fim   = document.getElementById(`edit-tf-fim-${id}`)?.value;

  if (isNaN(preco) || preco <= 0 || !ini || !fim) { toast('Preencha todos os campos.', 'error'); return; }
  if (fim < ini) { toast('Data fim deve ser posterior à data início.', 'error'); return; }

  try {
    await api.tarifaFrete.atualizar(id, { preco, data_inicio: ini, data_fim: fim });
    toast('Tarifa atualizada.');
  } catch (e) { toast(e.message, 'error'); return; }

  closeModal();
  window._abrirFretePedido(contratoId, filial, fornNome, fazenda);
};

window._freteDelRow = async (id, contratoId, filial, fornNome, fazenda) => {
  if (!confirm('Excluir esta tarifa?')) return;
  try {
    await api.tarifaFrete.excluir(id);
    toast('Tarifa excluída.');
  } catch (e) { toast(e.message, 'error'); return; }

  closeModal();
  window._abrirFretePedido(contratoId, filial, fornNome, fazenda);
};

// ── Exportar Excel ────────────────────────────────────────────────────────────
// Mesmas chaves de core/views/export_projecoes.py::LINHAS_EXPORT/SUBTOTAIS_EXPORT.
const _EXP_LINHAS = [
  ['saldo', 'Saldo', 'Saldo do contrato distribuído pela vigência (cadência teórica)'],
  ['volume', 'Volume KOB1 | Projeção', 'Volume realizado (KOB1) e projetado'],
  ['entregue', 'Entregue ZCP015', 'Volume recebido no romaneio de entrada'],
  ['elementos', 'Custos por elemento', 'Uma linha por elemento de custo, e a abertura por elemento no Subtotal Filial e no Total Geral'],
  ['custo_unit', 'Custo unitário (R$/un)', 'Total NET/Bruto por unidade'],
  ['total_rs', 'Total (R$)', 'Total NET/Bruto em reais'],
];
const _EXP_SUBTOTAIS = [
  ['material', 'Subtotal por material'],
  ['grupo', 'Subtotal por grupo de material'],
  ['filial', 'Subtotal por filial'],
  ['geral', 'Total geral'],
];
const _EXP_CHAVE = 'proj:exportOpcoes';

function _expOpcoesSalvas() {
  const tudo = { linhas: _EXP_LINHAS.map(([k]) => k), subtotais: _EXP_SUBTOTAIS.map(([k]) => k) };
  try {
    const v = JSON.parse(localStorage.getItem(_EXP_CHAVE) || 'null');
    if (v && Array.isArray(v.linhas) && Array.isArray(v.subtotais)) return v;
  } catch { /* sem armazenamento: vale o padrão */ }
  return tudo;
}

window._dialogoExportarProjecoes = function () {
  const op = _expOpcoesSalvas();
  const caixa = (grupo, [k, rot, dica], marcados) => `
    <label style="display:flex;gap:8px;align-items:flex-start;padding:3px 0;cursor:pointer;font-size:13px"${dica ? ` title="${dica}"` : ''}>
      <input type="checkbox" class="exp-${grupo}" value="${k}" ${marcados.includes(k) ? 'checked' : ''} style="margin-top:2px">
      <span>${rot}</span>
    </label>`;
  showModal(`
    <div class="modal-header"><h3>Exportar Excel</h3></div>
    <div class="modal-body" style="display:flex;gap:28px;flex-wrap:wrap">
      <div style="flex:1;min-width:210px">
        <div style="font-weight:600;font-size:12px;color:var(--text2);margin-bottom:6px">Linhas</div>
        ${_EXP_LINHAS.map(l => caixa('linha', l, op.linhas)).join('')}
      </div>
      <div style="flex:1;min-width:210px">
        <div style="font-weight:600;font-size:12px;color:var(--text2);margin-bottom:6px">Subtotais</div>
        ${_EXP_SUBTOTAIS.map(s => caixa('sub', s, op.subtotais)).join('')}
        <div class="text-muted" style="font-size:11px;margin-top:8px;line-height:1.35">
          Os subtotais somam todos os contratos, mesmo com linhas desmarcadas.</div>
        <label style="display:flex;gap:8px;align-items:flex-start;padding:10px 0 0;cursor:pointer;font-size:13px"
          title="A grade abre com grupos e materiais recolhidos. Marcado, o que estiver recolhido sai só com o subtotal, sem as linhas dos contratos.">
          <input type="checkbox" id="exp-recolhidos" ${op.recolhidos ? 'checked' : ''} style="margin-top:2px">
          <span>Copiar o recolhido da grade<br><span class="text-muted" style="font-size:11px">grupo/material recolhido sai só com o subtotal</span></span>
        </label>
      </div>
    </div>
    <div class="modal-footer">
      <button class="btn btn-sm" id="exp-tudo" data-readonly-ok style="margin-right:auto">Marcar tudo</button>
      <button class="btn" onclick="closeModal()" data-readonly-ok>Cancelar</button>
      <button class="btn btn-primary" id="exp-confirmar" data-readonly-ok>↓ Exportar</button>
    </div>`, { width: '560px' });

  const marcados = (grupo) => [...document.querySelectorAll(`.exp-${grupo}:checked`)].map(c => c.value);
  const btn = document.getElementById('exp-confirmar');
  const atualizar = () => {
    const nenhuma = !marcados('linha').length;
    btn.disabled = nenhuma;
    btn.title = nenhuma ? 'Escolha pelo menos uma linha' : '';
  };
  document.querySelectorAll('.exp-linha, .exp-sub').forEach(c => { c.onchange = atualizar; });
  document.getElementById('exp-tudo').onclick = () => {
    document.querySelectorAll('.exp-linha, .exp-sub').forEach(c => { c.checked = true; });
    document.getElementById('exp-recolhidos').checked = false;
    atualizar();
  };
  btn.onclick = () => {
    const escolha = { linhas: marcados('linha'), subtotais: marcados('sub'),
                      recolhidos: document.getElementById('exp-recolhidos').checked };
    try { localStorage.setItem(_EXP_CHAVE, JSON.stringify(escolha)); } catch { /* só não lembra */ }
    closeModal();
    window._exportarProjecoes(escolha);
  };
  atualizar();
};

window._exportarProjecoes = async function (escolha) {
  const btn = document.getElementById('btn-exportar-excel');
  if (btn) { btn.textContent = '…'; btn.disabled = true; }
  try {
    const params = new URLSearchParams();
    if (_filial)          params.set('filial', _filial);
    if (_material)        params.set('material', _material);
    if (_grupoMaterial)   params.set('grupo', _grupoMaterial);
    if (_modalidadeFrete) params.set('modalidade_frete', _modalidadeFrete);
    if (_tipoContrato) params.set('tipo_contrato', _tipoContrato);
    if (_tipoBonificacao) params.set('tipo_bonificacao', _tipoBonificacao);
    if (_statusContrato) params.set('status_contrato', _statusContrato);
    if (_tipoFornecimento) params.set('tipo_fornecimento', _tipoFornecimento);
    if (_custosFiltro.size) params.set('custos', [..._custosFiltro].join(','));
    if (_busca)           params.set('busca', _busca);
    if (_modoVol === 'eq') params.set('modo_vol', 'eq');
    if (_modoPreco === 'bruto') params.set('modo_preco', 'bruto');
    // Espelha o que está colapsado na grade agora — material/grupo colapsado
    // (▲ Ocultar) sai do Excel só com o subtotal, sem as linhas de contrato.
    // Pelo diálogo, só quando pedido ("Copiar o recolhido da grade"): a grade
    // ABRE recolhida, e exportar sem expandir saía sem nenhum contrato.
    const copiaRecolhido = !escolha || escolha.recolhidos;
    if (copiaRecolhido && _collapsed.size) params.set('colapsados', JSON.stringify([..._collapsed]));
    // Sem escolha (chamada antiga) o servidor exporta tudo.
    if (escolha) {
      params.set('linhas', escolha.linhas.join(','));
      params.set('subtotais', escolha.subtotais.join(','));
    }
    const url = `/projecoes/export/fy/${_anoBase}${params.toString() ? '?' + params : ''}`;
    const resp = await fetch(url);
    if (!resp.ok) throw new Error(await resp.text());
    const blob = await resp.blob();
    const todas = _anoBase === 'todas';
    const nome  = todas ? 'projecoes_todas.xlsx' : `projecoes_fy${_anoBase}_${_anoBase + 1}.xlsx`;
    const salvo = await salvarComoNativo(blob, nome, 'xlsx', 'Excel');
    if (salvo) toast('Excel salvo.');
  } catch (e) {
    toast('Erro ao gerar Excel: ' + e.message, 'error');
  } finally {
    if (btn) { btn.textContent = '↓ Excel'; btn.disabled = false; }
  }
};

// ── Tooltip de tarifas de frete ──────────────────────────────────────────────
let _ftip = null;
window._freteTipShow = function (e, tarifas, precoBruto, aliq) {
  if (!_ftip) {
    _ftip = document.createElement('div');
    _ftip.style.cssText = 'position:fixed;z-index:9000;background:var(--card-bg,var(--bg,#fff));border:1px solid var(--border);border-radius:6px;padding:10px 12px;font-size:11px;pointer-events:none;box-shadow:0 4px 16px rgba(0,0,0,.18);max-width:380px';
    document.body.appendChild(_ftip);
  }
  if (!tarifas || !tarifas.length) {
    _ftip.innerHTML = '<span style="color:var(--text3)">Sem tarifas cadastradas para este mês.</span>';
  } else {
    _ftip.innerHTML = `
      <div style="font-weight:600;margin-bottom:6px;color:var(--text)">Tarifas ativas</div>
      <table style="border-collapse:collapse;width:100%">
        <thead><tr>
          <th style="text-align:left;padding:2px 6px 4px 0;color:var(--text2);white-space:nowrap">Modalidade</th>
          <th style="text-align:right;padding:2px 0 4px 8px;color:var(--text2);white-space:nowrap">R$/m³ bruto</th>
          <th style="text-align:left;padding:2px 0 4px 8px;color:var(--text2)">Vigência</th>
        </tr></thead>
        <tbody>
          ${tarifas.map(t => `<tr>
            <td style="padding:2px 6px 2px 0;white-space:nowrap">${esc(t.modalidade)}</td>
            <td style="padding:2px 0 2px 8px;text-align:right;font-family:var(--font-mono,monospace)">${fmtDec(t.preco)}</td>
            <td style="padding:2px 0 2px 8px;color:var(--text2)">${esc(t.data_inicio)} – ${esc(t.data_fim)}</td>
          </tr>`).join('')}
        </tbody>
      </table>
      ${precoBruto > 0 ? `<div style="margin-top:6px;font-size:10px;border-top:1px solid var(--border);padding-top:5px;display:flex;flex-direction:column;gap:2px">
        <div style="color:var(--text2)">Média bruta: <b>${fmtDec(precoBruto)}</b> R$/m³</div>
        <div style="color:var(--text2)">Média net: <b>${fmtDec(precoBruto * (1 - (aliq ?? 0)))}</b> R$/m³</div>
      </div>` : ''}`;
  }
  _ftip.style.display = 'block';
  window._freteTipMove(e);
};
window._freteTipMove = function (e) {
  if (!_ftip || _ftip.style.display === 'none') return;
  const x = e.clientX + 14, y = e.clientY + 14;
  const W = _ftip.offsetWidth, H = _ftip.offsetHeight;
  _ftip.style.left = (x + W > window.innerWidth  ? e.clientX - W - 14 : x) + 'px';
  _ftip.style.top  = (y + H > window.innerHeight ? e.clientY - H - 14 : y) + 'px';
};
window._freteTipHide = function () {
  if (_ftip) _ftip.style.display = 'none';
};

// ── Tooltip de realizado por pedido (mês fechado) ────────────────────────────
window._realTipShow = function (e, itens) {
  if (!_ftip) {
    _ftip = document.createElement('div');
    _ftip.style.cssText = 'position:fixed;z-index:9000;background:var(--card-bg,var(--bg,#fff));border:1px solid var(--border);border-radius:6px;padding:10px 12px;font-size:11px;pointer-events:none;box-shadow:0 4px 16px rgba(0,0,0,.18);max-width:380px';
    document.body.appendChild(_ftip);
  }
  if (!itens || !itens.length) {
    _ftip.innerHTML = '<span style="color:var(--text3)">Sem realizado neste mês.</span>';
  } else {
    const total = itens.reduce((s, it) => s + (it.vol_real || 0), 0);
    _ftip.innerHTML = `
      <div style="font-weight:600;margin-bottom:6px;color:var(--text)">Realizado por pedido</div>
      <table style="border-collapse:collapse;width:100%">
        <thead><tr>
          <th style="text-align:left;padding:2px 6px 4px 0;color:var(--text2);white-space:nowrap">Pedido</th>
          <th style="text-align:right;padding:2px 0 4px 8px;color:var(--text2);white-space:nowrap">Vol. realizado</th>
        </tr></thead>
        <tbody>
          ${itens.map(it => `<tr>
            <td style="padding:2px 6px 2px 0;white-space:nowrap;font-family:var(--font-mono,monospace)">${esc(it.numero_pedido || '—')}</td>
            <td style="padding:2px 0 2px 8px;text-align:right;font-family:var(--font-mono,monospace)">${it.vol_real != null ? fmtVol(it.vol_real) : '—'}</td>
          </tr>`).join('')}
        </tbody>
      </table>
      ${itens.length > 1 ? `<div style="margin-top:6px;font-size:10px;border-top:1px solid var(--border);padding-top:5px;color:var(--text2)">Total: <b>${fmtVol(total)}</b></div>` : ''}`;
  }
  _ftip.style.display = 'block';
  window._freteTipMove(e);
};

// ── Fechar mês: iguala o volume projetado ao realizado ───────────────────────
window._fecharMes = function (mes, ano) {
  const label = `${MESES_NOME[mes]}/${ano}`;
  const ELEMENTOS_FM = [
    ['MATERIAL', 'Material'], ['FRETE', 'Frete'],
    ['COLHEITA', 'Colheita'], ['ESTRADAS', 'Estradas'], ['OUTROS', 'Outros'],
  ];

  const overlay = document.createElement('div');
  overlay.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,.45);z-index:9999;display:flex;align-items:center;justify-content:center';
  overlay.innerHTML = `
    <div style="background:var(--card-bg,var(--bg,#fff));border-radius:8px;padding:24px;min-width:320px;max-width:420px;box-shadow:0 8px 32px rgba(0,0,0,.25)">
      <div style="font-size:15px;font-weight:600;margin-bottom:6px">Fechar ${esc(label)}</div>
      <div style="font-size:12px;color:var(--text2);margin-bottom:14px">O volume planejado será igualado ao realizado (KOB1) em todos os pedidos da grade e travado para edição.</div>
      <div style="font-size:12px;color:var(--text2);margin-bottom:6px">Além do volume, também igualar ao realizado (opcional):</div>
      <div style="display:flex;flex-direction:column;gap:4px;margin-bottom:8px">
        ${ELEMENTOS_FM.map(([v, l]) => `
          <label class="checkbox-row">
            <input type="checkbox" class="_fm-elem" value="${v}" /> ${esc(l)}
          </label>`).join('')}
      </div>
      <div style="font-size:11px;color:var(--text3);margin-bottom:20px">Sem marcar nada, só o volume é igualado — os custos continuam vindo do cadastro. Marcando qualquer elemento, o mês vira retrato do realizado: os elementos <b>não marcados</b> zeram. Marcando Material, Bonificação é automaticamente zerada (o bônus pago já está embutido no realizado de Material no SAP).</div>
      <div style="display:flex;gap:8px;justify-content:flex-end">
        <button id="_fm-cancel" class="btn btn-sm">Cancelar</button>
        <button id="_fm-ok" class="btn btn-sm btn-primary">Confirmar</button>
      </div>
    </div>`;
  document.body.appendChild(overlay);

  overlay.querySelector('#_fm-cancel').onclick = () => overlay.remove();

  overlay.querySelector('#_fm-ok').onclick = async () => {
    const elementos = [...overlay.querySelectorAll('._fm-elem:checked')].map(el => el.value);
    overlay.remove();
    try {
      const r = await api.projecoes.fecharMes(mes, ano, elementos);
      const custosMsg = r.custos ? ` (${r.custos} custos igualados ao realizado)` : '';
      toast(`${label} fechado: ${r.volumes} volumes igualados ao realizado${custosMsg}.`);
      await recarregar();
    } catch (e) {
      toast('Erro ao fechar mês: ' + e.message, 'error');
    }
  };
};

window._reabrirMes = async function (mes, ano, ev) {
  ev?.stopPropagation();
  const label = `${MESES_NOME[mes]}/${ano}`;
  if (!confirm(`Reabrir ${label}? Isso libera o volume do mês para edição e DESFAZ os custos gravados pelo fechamento — cada elemento volta a custar pelo cadastro. O volume continua sendo o realizado.`)) return;
  try {
    await api.projecoes.reabrirMes(mes, ano);
    toast(`${label} reaberto — volume liberado para edição`);
    await recarregar();
  } catch (e) {
    toast('Erro ao reabrir mês: ' + e.message, 'error');
  }
};

// Telas que podem virar janela-espelho desta aqui: consomem o que a Projeção
// grava (a Gestão de Custos de Entrada, pelo projetado vs. realizado), então
// fazem sentido abertas num segundo monitor enquanto se digita aqui. `label` é
// a identidade da janela no Tauri — distinta por tela. (O COGS também tinha
// espelho; a tela foi removida em 14/11/2026.)
const _ESPELHOS = {
  analises: {
    label:  'custos-entrada-espelho',
    screen: 'analises',
    titulo: 'Gestão de Custos de Entrada — ao vivo',
    nome:   'Gestão de Custos de Entrada',
  },
};

// Abre uma dessas telas numa segunda janela do app, já logada e já na safra
// que está selecionada aqui. A janela nova não herda sessionStorage nenhum da
// principal, então rota, sessão e ano viajam pela URL e são consumidos em
// app.js::_tratarAberturaEspelho, que limpa a barra de endereços em seguida.
//
// `aovivo=1` faz duas coisas do outro lado: liga o listener que redesenha a
// tela a cada save daqui (analises.js) e manda o endpoint ler do
// banco de REDE em vez da cópia local (core/middleware.py::
// forcar_leitura_rede), sem o que o espelho mostraria o número de antes da
// edição enquanto o backup da cópia local não termina.
window._abrirEspelho = async function (qual) {
  const alvo = _ESPELHOS[qual];
  if (!alvo) return;
  const params = new URLSearchParams({
    screen: alvo.screen,
    aovivo: '1',
    ano_base: String(_anoBase),
  });
  // Só faz sentido repassar a sessão quando ela existe e não é o modo
  // anônimo (somente leitura), que não tem token pra repassar.
  const auth = getAuth();
  if (auth && !auth.anonimo) params.set('auth', encodeURIComponent(JSON.stringify(auth)));
  const url = `${location.pathname}?${params.toString()}`;

  const API = window.__TAURI__?.webviewWindow;
  if (!API) {
    // Fora do Tauri (app aberto no navegador em dev): uma aba comum resolve —
    // mesma origem, então o canal entre as janelas funciona igual.
    window.open(url, alvo.label);
    return;
  }
  try {
    // Já aberta: traz pra frente em vez de criar outra.
    const existente = await API.WebviewWindow.getByLabel(alvo.label);
    if (existente) { await existente.setFocus(); return; }
    const janela = new API.WebviewWindow(alvo.label, {
      url,
      title: alvo.titulo,
      width: 1400, height: 900, resizable: true, maximized: true,
    });
    janela.once('tauri://error', (e) => toast(`Não foi possível abrir a janela de ${alvo.nome}: ${e?.payload || 'erro desconhecido'}`, 'error'));
  } catch (e) {
    toast(`Não foi possível abrir a janela de ${alvo.nome}: ${e.message}`, 'error');
  }
};

window._recalcularRealizados = async function () {
  if (_anoBase === 'todas') {
    toast('Selecione uma safra específica (não "Todas") para recalcular.', 'error');
    return;
  }
  const btn = document.getElementById('btn-recalcular');
  if (btn) { btn.disabled = true; btn.textContent = 'Recalculando...'; }
  try {
    const r = await api.projecoes.recalcularRealizados(_anoBase);
    toast(`Recalculado: ${r.volumes} volumes atualizados.`);
    await recarregar();
  } catch (e) {
    toast('Erro ao recalcular: ' + e.message, 'error');
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = '↺ Atualizar'; }
  }
};

window._atualizarBonus = async function () {
  const btn = document.getElementById('btn-atualizar-bonus');
  if (btn) { btn.disabled = true; btn.textContent = 'Atualizando...'; }
  try {
    await recarregar();
    toast('Bônus atualizado em todos os contratos.');
  } catch (e) {
    toast('Erro ao atualizar bônus: ' + e.message, 'error');
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = '🎁 Atualizar Bônus'; }
  }
};

// Um "mês vazio" — usado para preencher a lacuna quando um pedido aparece
// numa safra do modo "Todas" mas não na outra (ex.: contrato cuja vigência
// não alcança aquele FY). Mantém a célula existente/editável, só sem dado.
const _MES_VAZIO = {
  volume_m3: 0, vol_real: null, entregue_zcp015: 0, custos: {}, custos_bruto_exib: {},
  frete_sem_cadastro: false, cadencia_alerta: false, custo_unit_bruto: 0, custo_unit_bruto_exib: 0,
  custo_unit_net: 0, total_net_rs: 0, custo_material_puro: 0, bonus_unitario: 0,
  tarifas_frete: [], fechado: false, fechado_elementos: [],
};

// Mescla 1+ respostas de fiscal_year (uma por safra) num único _data —
// concatena meses_fy e, por pedido, concatena os arrays de meses (preenchendo
// com _MES_VAZIO onde o pedido não aparece numa das safras). Com 1 item só,
// isso é exatamente o modo normal (1 segmento); com 2, é o modo "Todas".
function _mesclarFyData(fyDataArr) {
  const meses_fy = fyDataArr.flatMap(d => d.meses_fy);
  const segmentos = [];
  let offset = 0;
  fyDataArr.forEach(d => {
    segmentos.push({ inicio: offset, fim: offset + d.meses_fy.length - 1, anoBase: d.ano_base });
    offset += d.meses_fy.length;
  });

  const filiais = new Set();
  fyDataArr.forEach(d => Object.keys(d.hierarquia || {}).forEach(f => filiais.add(f)));

  const hierarquia = {};
  filiais.forEach(fil => {
    const matCods = new Set();
    fyDataArr.forEach(d => Object.keys(d.hierarquia?.[fil] || {}).forEach(m => matCods.add(m)));
    hierarquia[fil] = {};
    matCods.forEach(matCod => {
      const matRef = fyDataArr.map(d => d.hierarquia?.[fil]?.[matCod]).find(Boolean);
      const porPedido = new Map();  // pedido_filho_id -> { pedido, porSegmento: [meses[]|null, ...] }
      fyDataArr.forEach((d, si) => {
        (d.hierarquia?.[fil]?.[matCod]?.pedidos || []).forEach(p => {
          if (!porPedido.has(p.pedido_filho_id)) {
            porPedido.set(p.pedido_filho_id, { pedido: p, porSegmento: fyDataArr.map(() => null) });
          }
          porPedido.get(p.pedido_filho_id).porSegmento[si] = p.meses;
        });
      });
      const pedidos = [...porPedido.values()].map(({ pedido, porSegmento }) => ({
        ...pedido,
        meses: porSegmento.flatMap((meses, si) =>
          meses || fyDataArr[si].meses_fy.map(() => ({ ..._MES_VAZIO }))),
      }));
      hierarquia[fil][matCod] = { descricao: matRef?.descricao, fator_conversao: matRef?.fator_conversao, pedidos };
    });
  });

  return { meses_fy, segmentos, hierarquia };
}

// ── Recarregar ────────────────────────────────────────────────────────────────
async function recarregar() {
  document.getElementById('proj-container').innerHTML = '<div class="loading">Carregando...</div>';
  try {
    const params = {};
    if (_filial) params.filial = _filial;
    const safras = _anoBase === 'todas' ? SAFRAS_CONSOLIDADO : [_anoBase];
    const anoBaseVolFuturo = safras[0];
    // Carregar grade salva + dados do FY + volumes ZCP015 por pedido, tudo em
    // paralelo (+ garantir select de filial populado).
    //
    // As safras vão numa requisição só (fy-multi). Uma por safra fazia o
    // backend repetir a parte cara — hidratar os PedidoFilho — uma vez por
    // safra, e no modo "Todas" isso são 7. Ver core/views/projecoes.py::
    // fiscal_year_multi; o formato de cada item é o mesmo de fy(), então
    // _mesclarFyData não muda.
    const [gradeResp, fyResp, volumesPedido, volumesContrato, projecaoFuturaContrato] = await Promise.all([
      api.projecoes.grade(),
      api.projecoes.fyMulti(safras, params),
      api.romaneios.zcp015VolumesPorPedido(),
      api.romaneios.zcp015VolumesPorContrato(),
      api.projecoes.volumesFuturosPorContrato(anoBaseVolFuturo),
      _popularFiltroFilial(),
      _garantirMateriaisCache(),
    ]);
    // Restaurar selecionados do banco
    _selecionados = new Set(gradeResp.ids || []);
    _data = _mesclarFyData(fyResp.safras);
    // Para dividir a Saldo de um contrato igualmente entre seus
    // pedidos filhos é preciso saber TODOS os pedidos do contrato NA GRADE —
    // mesma regra de distribuir_saldo_projetado/export (core/views/grade.py,
    // pedidos_por_contrato: contagem pura, sem filtro de período/safra/filial;
    // derivar de _data.hierarquia seria errado, pois ela só contém pedidos
    // cujo período se sobrepõe à(s) safra(s) carregada(s) no momento).
    _pedidosPorContratoGlobal = new Map(Object.entries(gradeResp.pedidos_por_contrato || {}));
    _volumesPorPedido = Object.fromEntries(
      (volumesPedido || []).filter(v => v.numero_pedido).map(v => [v.numero_pedido, v])
    );
    // Entregue por contrato = soma de TODOS os pedidos filhos daquele contrato, em
    // qualquer filial (Saldo do contrato não é por filial) — vem pronto do backend
    // para não depender de _data.hierarquia, que fica restrito à filial filtrada.
    _entreguePorContrato = volumesContrato || {};
    // Qtde já projetada (meses ainda não decorridos) por contrato, mesma lógica —
    // baseline do servidor; ajustado ao vivo por pedido conforme o usuário edita
    // (ver _recalcFornTotais).
    _projecaoFuturaPorContrato = projecaoFuturaContrato || {};
    _popularFiltroMaterial();
    _popularFiltroGrupoMaterial();
    renderTotais();
    renderGrade();
  } catch (e) {
    document.getElementById('proj-container').innerHTML =
      `<div class="empty-state text-muted">Erro: ${e.message}</div>`;
  }
}

async function _popularFiltroFilial() {
  const sel = document.getElementById('sel-filial');
  if (!sel) return;
  if (!window._app.filiaisCache?.length) {
    try { window._app.filiaisCache = await api.filiais.listar(); } catch {}
  }
  const filiais = (window._app.filiaisCache || []).filter(f => f.ativo !== false);
  sel.innerHTML = '<option value="">Todas</option>' +
    filiais.map(f =>
      `<option value="${f.codigo}" ${_filial === f.codigo ? 'selected' : ''}>${f.codigo} — ${f.sigla}</option>`
    ).join('');
}

function _popularFiltroMaterial() {
  const sel = document.getElementById('sel-material');
  if (!sel || !_data?.hierarquia) return;
  const mats = new Map();
  Object.values(_data.hierarquia).forEach(filMats =>
    Object.entries(filMats).forEach(([cod, m]) => {
      if (!_grupoMaterial || _grupoDoMaterial(cod) === _grupoMaterial) mats.set(cod, m.descricao);
    })
  );
  if (_material && !mats.has(_material)) {
    _material = ''; screenState.set('proj:material', _material);
  }
  sel.innerHTML = '<option value="">Todos</option>' +
    [...mats.entries()].map(([cod, desc]) =>
      `<option value="${cod}" ${cod === _material ? 'selected' : ''}>${esc(desc)}</option>`
    ).join('');
  _renderChipsFiltros();   // a etiqueta usa o texto da opção, que só existe agora
}

// Sem preload global no boot (ver app.js::_bootApp) — cada tela que precisa
// do grupo do material garante seu próprio cache antes de usá-lo.
async function _garantirMateriaisCache() {
  if (!window._app.materiaisCache?.length) {
    try { window._app.materiaisCache = await api.materiais.entradas(); } catch {}
  }
}

// ── Unidade nativa, pelo CADASTRO ─────────────────────────────────
// Em "Eq. Eucalipto" todo nível exibe m³ eq. (ver o bloco de conversão no
// topo); estes helpers respondem pela unidade NATIVA, usada no modo "Unid.
// bruta" e no sub-número que acompanha a linha convertida.
//
// A unidade de um grupo sai do CADASTRO — de todos os materiais daquele grupo,
// nunca dos que por acaso têm projeção na safra carregada. Se dependesse do que
// está visível, o rótulo mudaria sozinho no dia em que alguém projetasse um
// material novo. Grupo que mistura unidades devolve '': não existe unidade
// nativa comum (kg + m³), e nesse caso o sub-número nativo também não aparece.
// Hoje o cadastro dá "Outros" (KG+M3+TO) e "Pó de Serra" (M3 + TO) mistos;
// Bambu, Eucalipto e Resíduo Florestal homogêneos.
const _UNIDADE_LABEL = { M3: 'm³', TO: 'TO', KG: 'KG' };
function _materiaisDoGrupoCad(grupo) {
  return (window._app?.materiaisCache || []).filter(m => (m.grupo || 'Sem Grupo') === grupo);
}
function _unidadeLabelGrupo(grupo) {
  const uns = [...new Set(_materiaisDoGrupoCad(grupo).map(m => m.unidade_medida))];
  return uns.length === 1 ? (_UNIDADE_LABEL[uns[0]] || uns[0]) : '';
}
// Unidade nativa do material, do cadastro. Não usar Contrato.unidade_medida
// (texto livre) nem mat.unidade_medida do payload — _mesclarFyData não propaga
// esse campo para o nó de material, então ele chega undefined.
function _unidadeLabelMaterial(matCod) {
  const m = (window._app?.materiaisCache || []).find(x => x.codigo === matCod);
  return m ? (_UNIDADE_LABEL[m.unidade_medida] || m.unidade_medida || 'm³') : 'm³';
}

function _grupoDoMaterial(matCod) {
  const m = (window._app?.materiaisCache || []).find(x => x.codigo === matCod);
  return m?.grupo || '';
}

function _popularFiltroGrupoMaterial() {
  const sel = document.getElementById('sel-grupo-material');
  if (!sel || !_data?.hierarquia) return;
  const grupos = new Set();
  Object.values(_data.hierarquia).forEach(filMats =>
    Object.keys(filMats).forEach(cod => {
      const g = _grupoDoMaterial(cod);
      if (g) grupos.add(g);
    })
  );
  sel.innerHTML = '<option value="">Todos</option>' +
    [...grupos].sort().map(g =>
      `<option value="${esc(g)}" ${g === _grupoMaterial ? 'selected' : ''}>${esc(g)}</option>`
    ).join('');
  _renderChipsFiltros();
}

// ── Totalizadores (respeita os filtros ativos: material, frete, busca) ────────
function _pedidoVisivel(p) {
  return _selecionados.has(p.pedido_filho_id) &&
    (!_modalidadeFrete || (p.modalidade_transporte || '') === _modalidadeFrete) &&
    (!_tipoContrato || (p.tipo_contrato || '') === _tipoContrato) &&
    (!_statusContrato || (p.status_contrato || '') === _statusContrato) &&
    (!_tipoFornecimento || (p.tipo_fornecimento || '') === _tipoFornecimento) &&
    (!_tipoBonificacao || (p.tipo_bonificacao || '') === _tipoBonificacao) &&
    (_custosFiltro.size === 0 || [..._custosFiltro].every(e => (p.elementos || []).includes(e))) &&
    _matchBusca(p);
}

function renderTotais() {
  const el = document.getElementById('totais-filial');
  if (!el || !_data?.hierarquia) return;

  const filiais = [...new Set(
    Object.entries(_data.hierarquia).flatMap(([fil, mats]) =>
      Object.entries(mats)
        .filter(([matCod]) => (!_material || matCod === _material) && (!_grupoMaterial || _grupoDoMaterial(matCod) === _grupoMaterial))
        .flatMap(([, mat]) =>
          mat.pedidos.filter(_pedidoVisivel).map(() => fil)
        )
    )
  )].sort();

  if (!filiais.length) { el.innerHTML = ''; return; }

  // Em "Unid. bruta", materiais com unidade_medida diferente (ex: KG, TO) não podem
  // ser somados junto com m³ — agrupamos os totais por (filial, unidade). Em
  // "Eq. Eucalipto" tudo é convertido para m³ eq., então fica num grupo único.
  const UNIT_LABEL  = { EQ: 'm³ eq.', M3: 'm³', TO: 'TO', KG: 'KG' };
  const PRICE_UNIT  = { EQ: 'm³', M3: 'm³', TO: 'TO', KG: 'KG' };

  const by = {};   // by[fil][unidade] = { vol, rs }
  filiais.forEach(f => { by[f] = {}; });
  // Volume efetivo de _volEfetivo (só mês fechado usa o realizado) — e o R$
  // (bruto/net) é recalculado sobre esse mesmo volume, nunca reaproveitando
  // total_net_rs/volume_m3 puro do backend, pra não descasar numerador e
  // denominador da média ponderada.
  const _efetivoMes = (m, mes, ano) => {
    const vol = _volEfetivo(m, mes, ano);
    const custoUnitNet = _unitNetMes(m);
    return {
      vol,
      rsBruto: vol * (m.custo_unit_bruto_exib || 0) + (m.valor_mes_bruto_exib || 0),
      rsNet:   vol * custoUnitNet + (m.valor_mes_net || 0),
    };
  };
  const mesesFY = _data.meses_fy;
  Object.entries(_data.hierarquia).forEach(([fil, mats]) => {
    if (!by[fil]) return;
    Object.entries(mats)
      .filter(([matCod]) => (!_material || matCod === _material) && (!_grupoMaterial || _grupoDoMaterial(matCod) === _grupoMaterial))
      .forEach(([, mat]) => {
        const visiveis = mat.pedidos.filter(_pedidoVisivel);
        if (!visiveis.length) return;
        // Unidade do primeiro pedido VISÍVEL, não de mat.pedidos[0]: se um
        // filtro esconder o primeiro, a unidade dele ainda decidiria a direção
        // do fator (× para M3, ÷ para KG/TO) de um material que não está na tela.
        const unidadeMat = visiveis[0]?.unidade_medida || 'M3';
        // O card é um consolidado de filial, então sempre converte em
        // "Eq. Eucalipto"; em "Unid. bruta" soma o volume nativo e por isso
        // separa os buckets por unidade (ver UNIT_LABEL acima).
        const fatorVol = _modoVol === 'eq' ? (mat.fator_conversao || 1.0) : 1.0;
        const unidade  = _modoVol === 'eq' ? 'EQ' : unidadeMat;
        visiveis.forEach(p => {
          if (!by[fil][unidade]) by[fil][unidade] = { vol: 0, rs: 0 };
          p.meses.forEach((m, i) => {
            const [mes, ano] = mesesFY[i];
            const { vol: rawVol, rsBruto, rsNet } = _efetivoMes(m, mes, ano);
            // Volume no denominador do nível; o R$ é o montante real e nunca
            // converte — o unitário sai da divisão dos dois (ver o bloco de
            // conversão no topo do arquivo). O custo do mês em valor cheio já
            // está dentro de rsBruto/rsNet, via _efetivoMes.
            by[fil][unidade].vol += rawVol * fatorVol;
            by[fil][unidade].rs  += _pv(rsBruto, rsNet);
          });
        });
      });
  });

  el.innerHTML = `<div style="display:flex;gap:10px;flex-wrap:wrap;margin-bottom:10px">
    ${filiais.flatMap(f => Object.entries(by[f]).map(([unidade, t]) => {
    const unit = t.vol > 0 ? t.rs / t.vol : 0;
    return `<div class="metric" style="min-width:160px">
        <div class="metric-label">Filial ${f}</div>
        <div class="metric-value">${fmtVol(t.vol)} <span style="font-size:12px;font-weight:400">${UNIT_LABEL[unidade] || unidade}</span></div>
        ${unit > 0 ? `<div style="margin-top:4px;padding-top:4px;border-top:1px solid var(--border)">
          <div style="font-size:12px;font-weight:500">${fmtDec(unit)} <span style="font-size:10px;color:var(--text3)">R$/${PRICE_UNIT[unidade] || unidade} ${_labelPreco()}</span></div>
          <div style="font-size:11px;color:var(--text3)">${fmtRSInteiro(t.rs)}</div>
        </div>` : ''}
      </div>`;
  })).join('')}
  </div>`;
}

// ── Modal: adicionar projeção ─────────────────────────────────────────────────

// "Custo a cadastrar": elementos de custo do contrato sem cadastro em algum
// mês aberto do corrente em diante (backend: projecoes.py::custos_faltando).
// Na linha do contrato da grade e no modal de adicionar (02/12/2026).
function _seloCustoACadastrar(pend, fonte = 11) {
  const elems = Object.keys(pend || {});
  if (!elems.length) return '';
  const nomes = elems.map(e => ELEM_LABEL[e] || e);
  const dica = elems.map(e => {
    const ms = pend[e];
    return `${ELEM_LABEL[e] || e}: ${ms.slice(0, 6).join(', ')}${ms.length > 6 ? ` e mais ${ms.length - 6}` : ''}`;
  }).join(' | ');
  return `<span class="badge" title="Sem custo cadastrado — ${esc(dica)}"
    style="font-size:${fonte}px;background:var(--amber-light);color:var(--badge-amber-text);border:0.5px solid var(--amber);white-space:${fonte >= 11 ? 'nowrap' : 'normal'}">Custo a cadastrar: ${esc(nomes.join(', '))}</span>`;
}

// Status do Nº JUR na linha do modal: já projetado na grade (por qual contrato
// e filial) ou ainda não. Contrato sem JUR não leva status.
// Três casos: JUR ainda não projetado (verde); o MESMO contrato já na grade em
// outra filial (azul, informativo); o JUR já projetado por OUTRO contrato
// (âmbar: risco de projetar o mesmo projeto florestal duas vezes).
function _statusJur(d) {
  if (d.jur_na_grade == null) return '';
  const pill = (fundo, cor, txt, dica = '') =>
    `<div style="margin-top:3px"><span ${dica ? `title="${esc(dica)}"` : ''}
       style="display:inline-block;font-size:9px;background:${fundo};color:${cor};border-radius:3px;padding:1px 5px">${txt}</span></div>`;
  const ja = d.jur_na_grade;
  if (!ja.length) return pill('var(--green-light)', 'var(--badge-green-text)', 'JUR ainda não projetado');
  const meu = d.numero_contrato || d.bp;
  const outros = ja.filter(x => x.ctr !== meu);
  const dica = 'Na grade de projeções: ' + ja.map(x => x.rot).join(' | ');
  if (!outros.length) {
    return pill('var(--blue-light)', 'var(--badge-blue-text)',
                `Mesmo contrato já na grade: filial ${esc(ja.map(x => x.fil).join(', '))}`, dica);
  }
  const resumo = outros.slice(0, 2).map(x => x.rot).join(', ') + (outros.length > 2 ? ` +${outros.length - 2}` : '');
  return pill('var(--amber-light)', 'var(--badge-amber-text)', `JUR já projetado em outro contrato: ${esc(resumo)}`, dica);
}
window._abrirAddProjecao = function () {
  if (!_data?.hierarquia) { toast('Aguarde o carregamento.', 'error'); return; }

  // Nº JUR que já está na grade (a lista de contratos a projetar): o mesmo
  // projeto florestal já projetado por outro contrato ou filial. O modal mostra
  // o status em cada linha para não projetar o JUR duas vezes (02/12/2026).
  const _chaveJur = j => String(j || '').trim().toUpperCase();
  const jurNaGrade = new Map();   // JUR -> [{ctr, fil, rot}, ...]
  Object.entries(_data.hierarquia).forEach(([fil, mats]) =>
    Object.values(mats).forEach(mat => mat.pedidos.forEach(p => {
      if (!p.numero_jur || !_selecionados.has(p.pedido_filho_id)) return;
      const k = _chaveJur(p.numero_jur);
      const rot = `${p.numero_contrato ? `Ctr ${p.numero_contrato}` : p.fornecedor_nome} · ${fil}`;
      if (!jurNaGrade.has(k)) jurNaGrade.set(k, []);
      if (!jurNaGrade.get(k).some(x => x.rot === rot))
        jurNaGrade.get(k).push({ ctr: p.numero_contrato || p.fornecedor_bp, fil, rot });
    })));

  // Agrupar por (filial, material, contrato) — um item por filial do contrato
  const disponiveis = [];
  Object.entries(_data.hierarquia).forEach(([fil, mats]) =>
    Object.entries(mats).forEach(([matCod, mat]) => {
      const porContrato = new Map();
      mat.pedidos
        .filter(p => p.status_contrato !== 'ENCERRADO')
        .forEach(p => {
          const chave = `${p.numero_contrato || p.fornecedor_bp}`;
          if (!porContrato.has(chave)) porContrato.set(chave, []);
          porContrato.get(chave).push(p);
        });

      porContrato.forEach(pedidos => {
        const jaEstaoTodos = pedidos.every(p => _selecionados.has(p.pedido_filho_id));
        if (jaEstaoTodos) return;

        const ref = pedidos[0];
        // null = contrato sem JUR (sem status); [] = JUR ainda não projetado.
        const jurGrade = ref.numero_jur ? (jurNaGrade.get(_chaveJur(ref.numero_jur)) || []) : null;
        disponiveis.push({
          ids:          pedidos.map(p => p.pedido_filho_id),
          fornecedor:   ref.fornecedor_nome,
          bp:           ref.fornecedor_bp,
          numero_contrato: ref.numero_contrato || '',
          material:     mat.descricao,
          filial:       fil,
          numero_jur:   ref.numero_jur || '',
          fazenda:      ref.fazenda    || '',
          modalidade:   ref.modalidade_transporte || '',
          a_iniciar:    ref.status_contrato === 'A_INICIAR',
          jur_na_grade: jurGrade,
          // Contrato com várias linhas (filiais): junta o que falta em todas.
          custos_a_cadastrar: pedidos.reduce((acc, p) => {
            Object.entries(p.custos_a_cadastrar || {}).forEach(([e, ms]) =>
              acc[e] = [...new Set([...(acc[e] || []), ...ms])]);
            return acc;
          }, {}),
          search: `${ref.fornecedor_nome} ${ref.numero_jur || ''} ${ref.fazenda || ''} ${mat.descricao} ${fil} `
                + (jurGrade == null ? '' : !jurGrade.length ? 'jur não projetado'
                   : jurGrade.some(x => x.ctr !== (ref.numero_contrato || ref.fornecedor_bp)) ? 'jur já projetado outro contrato'
                   : 'mesmo contrato já na grade'),
        });
      });
    })
  );

  if (!disponiveis.length) { toast('Todos os contratos já estão na grade.'); return; }

  let selectedIdx = null;

  const renderLinhas = (lista) => lista.length === 0
    ? `<tr><td colspan="5" style="text-align:center;padding:16px;color:var(--text3);font-size:12px">Nenhum contrato encontrado.</td></tr>`
    : lista.map(({ d, i }) => {
        const jur = d.numero_jur ? `JUR ${esc(d.numero_jur)}` : '—';
        const mod = d.modalidade
          ? `<span style="font-size:9px;background:${d.modalidade === 'FOB' ? 'var(--green-light)' : 'var(--blue-light)'};
               color:${d.modalidade === 'FOB' ? 'var(--badge-green-text)' : 'var(--badge-blue-text)'};
               border:0.5px solid ${d.modalidade === 'FOB' ? '#D8EFC0' : '#B8E3D8'};
               border-radius:3px;padding:1px 4px">${esc(d.modalidade)}</span>`
          : '';
        return `<tr class="pc-add-row" data-idx="${i}" style="cursor:pointer"
            onclick="window._pcAddSelecionar(${i}, this)">
          <td style="padding:7px 10px;font-size:12px">
            <div style="font-weight:500">${esc(d.fornecedor)}</div>
            <div style="font-size:10px;color:var(--text3)">BP ${esc(d.bp)}${d.numero_contrato ? ` · Ctr ${esc(d.numero_contrato)}` : ''}</div>
          </td>
          <td style="padding:7px 10px;font-size:11px;color:var(--text2)">${esc(d.material)}</td>
          <td style="padding:7px 10px;font-size:11px;text-align:center">
            <span style="font-size:9px;background:var(--blue-light);color:var(--badge-blue-text);border:0.5px solid #B8E3D8;border-radius:3px;padding:2px 5px">${esc(d.filial)}</span>
            ${mod}
          </td>
          <td style="padding:7px 10px;font-size:11px;color:var(--blue)">
            <div style="font-weight:600">${jur}</div>
            ${d.fazenda ? `<div style="font-size:10px;color:var(--text3)">${esc(d.fazenda)}</div>` : ''}
            ${_statusJur(d)}
          </td>
          <td style="padding:7px 10px;font-size:10px;color:var(--text3);white-space:nowrap">
            ${d.a_iniciar ? '<span style="background:var(--amber-light);color:var(--badge-amber-text);border-radius:3px;padding:1px 4px">A iniciar</span>' : ''}
            ${Object.keys(d.custos_a_cadastrar).length ? `<div style="margin-top:3px;white-space:normal;max-width:150px">${_seloCustoACadastrar(d.custos_a_cadastrar, 9)}</div>` : ''}
          </td>
        </tr>`;
      }).join('');

  const listaInicial = disponiveis.map((d, i) => ({ d, i }));

  showModal(`
    <div class="modal-header"><h3>Adicionar contrato à grade de projeções</h3></div>
    <div class="modal-body">
      <div style="margin-bottom:10px">
        <input type="text" id="busca-add-pid"
          placeholder="Buscar por fornecedor, fazenda, N° JUR, material, “não projetado” ou “outro contrato”..."
          style="width:100%;height:30px;font-size:12px;padding:0 8px" />
      </div>
      <div style="max-height:340px;overflow-y:auto;border:1px solid var(--border);border-radius:var(--radius)">
        <table style="width:100%;border-collapse:collapse">
          <thead style="position:sticky;top:0;background:var(--bg2);z-index:1">
            <tr>
              <th style="padding:6px 10px;font-size:10px;font-weight:600;text-align:left;color:var(--text2);border-bottom:1px solid var(--border)">Fornecedor</th>
              <th style="padding:6px 10px;font-size:10px;font-weight:600;text-align:left;color:var(--text2);border-bottom:1px solid var(--border)">Material</th>
              <th style="padding:6px 10px;font-size:10px;font-weight:600;text-align:center;color:var(--text2);border-bottom:1px solid var(--border)">Filial</th>
              <th style="padding:6px 10px;font-size:10px;font-weight:600;text-align:left;color:var(--text2);border-bottom:1px solid var(--border)">Projeto Florestal</th>
              <th style="padding:6px 10px;font-size:10px;font-weight:600;color:var(--text2);border-bottom:1px solid var(--border)"></th>
            </tr>
          </thead>
          <tbody id="pc-add-lista">${renderLinhas(listaInicial)}</tbody>
        </table>
      </div>
      <div id="pc-add-selecionado" style="display:none;margin-top:10px;padding:8px 12px;
        background:var(--blue-light);border-radius:var(--radius);font-size:12px;color:var(--badge-blue-text);font-weight:500">
      </div>
    </div>
    <div class="modal-footer">
      <button class="btn" onclick="closeModal()">Cancelar</button>
      <button class="btn btn-primary" id="btn-confirmar-add" disabled>Adicionar</button>
    </div>`, { width: '900px' });

  document.getElementById('busca-add-pid').oninput = function () {
    const q = this.value.toLowerCase().trim();
    const filtrados = q
      ? disponiveis.map((d, i) => ({ d, i })).filter(({ d }) => d.search.includes(q))
      : disponiveis.map((d, i) => ({ d, i }));
    document.getElementById('pc-add-lista').innerHTML = renderLinhas(filtrados);
  };

  window._pcAddSelecionar = function (idx, row) {
    document.querySelectorAll('.pc-add-row').forEach(r => r.style.background = '');
    row.style.background = 'var(--blue-light)';
    selectedIdx = idx;
    const d = disponiveis[idx];
    const info = document.getElementById('pc-add-selecionado');
    info.style.display = 'block';
    const outros = (d.jur_na_grade || []).filter(x => x.ctr !== (d.numero_contrato || d.bp));
    info.textContent = `✓ Selecionado: ${d.fornecedor} — ${d.material} — Filial ${d.filial}`
      + (outros.length ? ` · Atenção: JUR ${d.numero_jur} já projetado em ${outros.map(x => x.rot).join(', ')}` : '');
    document.getElementById('btn-confirmar-add').disabled = false;
  };

  document.getElementById('btn-confirmar-add').onclick = async () => {
    if (selectedIdx === null || !disponiveis[selectedIdx]) { toast('Selecione um contrato.', 'error'); return; }

    const grupo = disponiveis[selectedIdx];
    try {
      for (const pid of grupo.ids) {
        await api.projecoes.gradeAdd(pid);
        _selecionados.add(pid);
      }
    } catch (e) { toast('Erro ao salvar: ' + e.message, 'error'); return; }
    closeModal();
    renderTotais();
    renderGrade();

    const primeiroPid = grupo.ids[0];
    setTimeout(() => {
      document.querySelector(`[data-fornrow="${primeiroPid}"]`)
        ?.scrollIntoView({ behavior: 'smooth', block: 'center' });
    }, 200);
  };
};

// ── Modal: importar realizados ────────────────────────────────────────────────
window._abrirRealizados = function () {
  const hoje     = new Date();
  const mesPad   = hoje.getMonth() === 0 ? 12 : hoje.getMonth();        // mês anterior
  const anoPad   = hoje.getMonth() === 0 ? hoje.getFullYear() - 1 : hoje.getFullYear();
  const mesAtual = hoje.getMonth() + 1;
  const anoAtual = hoje.getFullYear();

  const MESES_OPT = Array.from({ length: 12 }, (_, i) => {
    const m = i + 1;
    return `<option value="${m}" ${m === mesPad ? 'selected' : ''}>${MESES_NOME[m]}</option>`;
  }).join('');

  let _rlDados    = [];   // dados da última busca
  let _rlSel      = new Set();

  const _fmtDetalhe = (detalhe) => {
    if (!detalhe?.length) return '<span style="color:var(--text3)">—</span>';
    return detalhe.map(it => {
      const label = ELEM_LABEL[it.elemento] || it.elemento;
      const partes = [];
      if (it.vol_m3 > 0) partes.push(`${fmtVol(it.vol_m3)} m³`);
      if (it.valor_rs > 0) partes.push(fmtRSInteiro(it.valor_rs));
      return `<div style="white-space:nowrap"><span style="color:var(--text2);font-weight:500">${label}:</span> ${partes.join(' · ') || '—'}</div>`;
    }).join('');
  };

  const renderLinhasRealizados = (lista) => {
    if (!lista.length)
      return `<tr><td colspan="9" style="text-align:center;padding:20px;color:var(--text3);font-size:12px">
        Nenhum contrato encontrado para o período selecionado.</td></tr>`;
    return lista.map(d => {
      // ── Ordem sem contrato cadastrado (informativo, não selecionável) ──
      if (d.sem_contrato) {
        return `<tr style="background:var(--amber-light)">
          <td style="padding:6px 10px;text-align:center">
            <span title="Sem contrato cadastrado" style="font-size:14px;color:var(--amber)">⚠</span>
          </td>
          <td style="padding:6px 10px;font-size:11px;color:var(--badge-amber-text)" colspan="2">
            <div style="font-weight:600">Ordem ${esc(String(d.ordem))} — sem contrato cadastrado</div>
            ${d.denom_objeto ? `<div style="font-size:10px;color:var(--text3)">${esc(d.denom_objeto)}</div>` : ''}
          </td>
          <td style="padding:6px 10px;font-size:11px;text-align:center;color:var(--text3)">—</td>
          <td style="padding:6px 10px;font-size:11px;color:var(--text3)">—</td>
          <td style="padding:6px 10px;font-size:11px;color:var(--text3)">—</td>
          <td style="padding:6px 10px;font-size:11px;text-align:right;color:var(--badge-amber-text);font-weight:500">
            ${d.vol_mes > 0 ? fmtVol(d.vol_mes) : '—'}
          </td>
          <td style="padding:6px 10px;font-size:11px;color:var(--text3)">
            ${_fmtDetalhe(d.realizado_detalhe)}
          </td>
          <td style="padding:6px 10px;font-size:11px;text-align:center;color:var(--text3)">—</td>
        </tr>`;
      }

      // ── Ordem com contrato cadastrado ──
      const jur    = d.numero_jur ? `JUR ${esc(d.numero_jur)}` : '—';
      const chk    = _rlSel.has(d.pedido_filho_id) ? 'checked' : '';
      const naGrade = d.ja_na_grade
        ? `<span style="font-size:9px;background:var(--green-light);color:var(--badge-green-text);border:0.5px solid #AFCFC3;
               border-radius:3px;padding:1px 4px;margin-left:4px">na grade</span>`
        : '';
      return `<tr class="rl-row" style="cursor:pointer"
          onclick="window._rlToggle(${d.pedido_filho_id}, this)">
        <td style="padding:6px 10px;text-align:center">
          <input type="checkbox" ${chk} onclick="event.stopPropagation();window._rlToggle(${d.pedido_filho_id}, this.closest('tr'))" />
        </td>
        <td style="padding:6px 10px;font-size:12px">
          <div style="font-weight:500">${esc(d.fornecedor_nome)}${naGrade}</div>
          <div style="font-size:10px;color:var(--text3)">BP ${esc(d.fornecedor_bp)}</div>
        </td>
        <td style="padding:6px 10px;font-size:11px;color:var(--text2)">${esc(d.material_desc)}</td>
        <td style="padding:6px 10px;font-size:11px;text-align:center">
          <span style="font-size:9px;background:var(--blue-light);color:var(--badge-blue-text);border:0.5px solid #B8E3D8;border-radius:3px;padding:2px 5px">${esc(d.filial)}</span>
        </td>
        <td style="padding:6px 10px;font-size:11px;color:var(--blue)">
          <div style="font-weight:600">${jur}</div>
          ${d.fazenda ? `<div style="font-size:10px;color:var(--text3)">${esc(d.fazenda)}</div>` : ''}
        </td>
        <td style="padding:6px 10px;font-size:11px;font-family:var(--font-mono);color:var(--text2)">${esc(d.numero_pedido) || '—'}</td>
        <td style="padding:6px 10px;font-size:11px;text-align:right;font-weight:500">
          ${d.vol_mes > 0 ? fmtVol(d.vol_mes) : '—'}
        </td>
        <td style="padding:6px 10px;font-size:11px">
          ${_fmtDetalhe(d.realizado_detalhe)}
        </td>
        <td style="padding:6px 10px;font-size:11px;text-align:center;color:var(--text3)">
          ${d.meses_realizados.length + (d.meses_valores?.length || 0)}
          ${d.meses_valores?.length ? `<div style="font-size:9px;color:var(--badge-amber-text)"
               title="Mês com custo realizado e sem volume de material — entra na projeção como R$ do mês">
            ${d.meses_valores.length} só custo</div>` : ''}
        </td>
      </tr>`;
    }).join('');
  };

  showModal(`
    <div class="modal-header"><h3>Adicionar Projeção Retroativa</h3></div>
    <div class="modal-body">

      <div style="display:flex;align-items:center;gap:8px;margin-bottom:12px;flex-wrap:wrap">
        <label style="font-size:12px;color:var(--text2)">Mês</label>
        <select id="rl-sel-mes" style="height:28px;font-size:12px;width:90px">${MESES_OPT}</select>
        <label style="font-size:12px;color:var(--text2)">Ano</label>
        <select id="rl-sel-ano" style="height:28px;font-size:12px;width:80px">
          ${[anoPad - 1, anoPad, anoAtual].map(a =>
            `<option value="${a}" ${a === anoPad ? 'selected' : ''}>${a}</option>`).join('')}
        </select>
        <button class="btn btn-primary btn-sm" id="rl-btn-buscar">Buscar</button>
        <span id="rl-loading" style="font-size:11px;color:var(--text3);display:none">Buscando…</span>
        <div style="margin-left:auto">
          <input type="text" id="rl-busca"
            placeholder="Filtrar por fornecedor, fazenda ou JUR…"
            style="height:28px;font-size:12px;width:220px;padding:0 8px" />
        </div>
      </div>

      <div id="rl-info" style="font-size:11px;color:var(--text3);margin-bottom:6px"></div>

      <div style="max-height:360px;overflow-y:auto;border:1px solid var(--border);border-radius:var(--radius)">
        <table style="width:100%;border-collapse:collapse;table-layout:fixed">
          <thead style="position:sticky;top:0;background:var(--bg2);z-index:1">
            <tr>
              <th style="padding:6px 10px;width:32px">
                <input type="checkbox" id="rl-chk-all" title="Selecionar todos"
                  onclick="window._rlToggleAll(this.checked)" />
              </th>
              <th style="padding:6px 10px;font-size:10px;font-weight:600;text-align:left;color:var(--text2);border-bottom:1px solid var(--border)">Fornecedor</th>
              <th style="padding:6px 10px;font-size:10px;font-weight:600;text-align:left;color:var(--text2);border-bottom:1px solid var(--border)">Material</th>
              <th style="padding:6px 10px;font-size:10px;font-weight:600;text-align:center;color:var(--text2);border-bottom:1px solid var(--border)">Filial</th>
              <th style="padding:6px 10px;font-size:10px;font-weight:600;text-align:left;color:var(--text2);border-bottom:1px solid var(--border)">Projeto Florestal</th>
              <th style="padding:6px 10px;font-size:10px;font-weight:600;text-align:left;color:var(--text2);border-bottom:1px solid var(--border)">N° Pedido</th>
              <th style="padding:6px 10px;font-size:10px;font-weight:600;text-align:right;color:var(--text2);border-bottom:1px solid var(--border)">Vol. realizado</th>
              <th style="padding:6px 10px;font-size:10px;font-weight:600;text-align:left;color:var(--text2);border-bottom:1px solid var(--border)">Custos KOB1 (mês)</th>
              <th style="padding:6px 10px;font-size:10px;font-weight:600;text-align:center;color:var(--text2);border-bottom:1px solid var(--border)">Meses c/ dados</th>
            </tr>
          </thead>
          <tbody id="rl-lista">
            <tr><td colspan="9" style="padding:20px;text-align:center;font-size:12px;color:var(--text3)">
              Selecione um mês e clique em Buscar.
            </td></tr>
          </tbody>
        </table>
      </div>

      <div id="rl-selecionado" style="display:none;margin-top:10px;padding:8px 12px;
        background:var(--blue-light);border-radius:var(--radius);font-size:12px;color:var(--badge-blue-text);font-weight:500">
      </div>

    </div>
    <div class="modal-footer">
      <button class="btn" onclick="closeModal()">Cancelar</button>
      <button class="btn btn-primary" id="rl-btn-add" disabled>Adicionar selecionados</button>
    </div>`, { width: '1100px' });

  const _atualizarInfo = () => {
    const n = _rlSel.size;
    const info = document.getElementById('rl-selecionado');
    const btn  = document.getElementById('rl-btn-add');
    if (n > 0) {
      info.style.display = 'block';
      info.textContent = `✓ ${n} contrato${n > 1 ? 's' : ''} selecionado${n > 1 ? 's' : ''}`;
      btn.disabled = false;
    } else {
      info.style.display = 'none';
      btn.disabled = true;
    }
    const chkAll = document.getElementById('rl-chk-all');
    const selecionaveis = _rlDados.filter(d => !d.sem_contrato).length;
    if (chkAll && selecionaveis > 0) {
      chkAll.checked = _rlSel.size === selecionaveis;
      chkAll.indeterminate = _rlSel.size > 0 && _rlSel.size < selecionaveis;
    }
  };

  window._rlToggle = (pid, row) => {
    if (_rlSel.has(pid)) {
      _rlSel.delete(pid);
      row.style.background = '';
      const chk = row.querySelector('input[type=checkbox]');
      if (chk) chk.checked = false;
    } else {
      _rlSel.add(pid);
      row.style.background = 'var(--blue-light)';
      const chk = row.querySelector('input[type=checkbox]');
      if (chk) chk.checked = true;
    }
    _atualizarInfo();
  };

  window._rlToggleAll = (checked) => {
    _rlSel.clear();
    if (checked) _rlDados.filter(d => !d.sem_contrato).forEach(d => _rlSel.add(d.pedido_filho_id));
    document.querySelectorAll('.rl-row').forEach(row => {
      row.style.background = checked ? 'var(--blue-light)' : '';
      const chk = row.querySelector('input[type=checkbox]');
      if (chk) chk.checked = checked;
    });
    _atualizarInfo();
  };

  const _buscar = async () => {
    const mes    = +document.getElementById('rl-sel-mes').value;
    const ano    = +document.getElementById('rl-sel-ano').value;
    const load   = document.getElementById('rl-loading');
    const btn    = document.getElementById('rl-btn-buscar');
    load.style.display = 'inline'; btn.disabled = true;
    _rlSel.clear();
    try {
      // Se a tela estiver no modo "Todas as safras", usa a safra que contém
      // o mês/ano escolhido aqui (o endpoint espera uma safra concreta).
      const anoBaseCtx = _anoBase === 'todas' ? (mes >= 4 ? ano : ano - 1) : _anoBase;
      _rlDados = await api.projecoes.realizadosNaoProjetados(mes, ano, anoBaseCtx);
      const info = document.getElementById('rl-info');
      const soCusto = _rlDados.reduce((s, d) => s + (d.meses_valores?.length || 0), 0);
      info.textContent = _rlDados.length
        ? `${_rlDados.length} contrato${_rlDados.length > 1 ? 's' : ''} com realizados em ${MESES_NOME[mes]}/${ano} pendentes de projeção`
          + (soCusto ? ` — ${soCusto} mês/es só com custo, que entram como R$ do mês.` : '.')
        : '';
      document.getElementById('rl-lista').innerHTML = renderLinhasRealizados(_rlDados);
    } catch (e) {
      toast('Erro ao buscar: ' + e.message, 'error');
    } finally {
      load.style.display = 'none'; btn.disabled = false;
    }
    _atualizarInfo();
  };

  document.getElementById('rl-btn-buscar').onclick = _buscar;

  document.getElementById('rl-busca').oninput = function () {
    const q = this.value.toLowerCase().trim();
    const filtrado = q
      ? _rlDados.filter(d =>
          [d.fornecedor_nome, d.fazenda, d.numero_jur, d.material_desc]
            .filter(Boolean).join(' ').toLowerCase().includes(q))
      : _rlDados;
    document.getElementById('rl-lista').innerHTML = renderLinhasRealizados(filtrado);
  };

  document.getElementById('rl-btn-add').onclick = async () => {
    if (!_rlSel.size) return;
    const btn = document.getElementById('rl-btn-add');
    btn.disabled = true; btn.textContent = 'Salvando…';

    const selecionados = _rlDados.filter(d => _rlSel.has(d.pedido_filho_id));
    let primeiroPid = null;
    try {
      for (const item of selecionados) {
        if (!primeiroPid) primeiroPid = item.pedido_filho_id;
        // Cada pedido do grupo (pode ser >1 por contrato+filial) é tratado separadamente
        for (const pg of (item.pedidos_grupo || [{ pid: item.pedido_filho_id, ja_na_grade: item.ja_na_grade, meses_realizados: item.meses_realizados, meses_valores: item.meses_valores }])) {
          if (!pg.ja_na_grade) {
            await api.projecoes.gradeAdd(pg.pid);
          }
          _selecionados.add(pg.pid);
          const itens = [];
          // Retroativa é sempre de mês ABERTO (o backend não oferece pedido/mês
          // fechado). Mês aberto é projeção: os campos nascem preenchidos com o
          // realizado, já que ninguém digitou, mas como cadastro comum — sem
          // `congelar`, que marcava Projecao.custos_fechados e, num mês aberto,
          // travava a edição e suprimia a TarifaFrete. O backend já manda os
          // números em BRUTO equivalente, prontos para serem netados na leitura.
          //
          // Mês COM volume: volume + preço por m³ de Colheita/Estradas/Outros.
          // Material segue do contrato e Frete da tarifa, como em mês normal.
          for (const m of (pg.meses_realizados || [])) {
            itens.push({
              mes: m.mes, ano: m.ano, volume_m3: m.vol_m3,
              custos: Object.entries(m.custos || {})
                .map(([tipo_custo, preco]) => ({ tipo_custo, preco })),
            });
          }
          // Mês SEM volume: não existe preço por m³ que produza R$, então o
          // custo do mês entra em valor cheio (PedidoCustoMensal.valor_total).
          for (const m of (pg.meses_valores || [])) {
            itens.push({
              mes: m.mes, ano: m.ano,
              valores: Object.entries(m.valores || {})
                .map(([tipo_custo, valor_total]) => ({ tipo_custo, valor_total })),
            });
          }
          if (itens.length) await api.projecoes.bulk(pg.pid, itens);
        }
      }
    } catch (e) {
      toast('Erro ao salvar: ' + e.message, 'error');
      btn.disabled = false; btn.textContent = 'Adicionar selecionados';
      return;
    }

    closeModal();
    await recarregar();
    if (primeiroPid) {
      setTimeout(() => {
        document.querySelector(`[data-fornrow="${primeiroPid}"]`)
          ?.scrollIntoView({ behavior: 'smooth', block: 'center' });
      }, 300);
    }
  };
};

// ── Filtro de pesquisa ────────────────────────────────────────────────────────
function _matchBusca(p) {
  if (!_busca) return true;
  const q = _busca.toLowerCase();
  return (p.fornecedor_nome  || '').toLowerCase().includes(q)
      || (p.fazenda          || '').toLowerCase().includes(q)
      || (p.numero_jur       || '').toLowerCase().includes(q)
      || String(p.pedido_filho_id).includes(q);
}

// ── Agrupamento de pedidos por contrato ──────────────────────────────────────
function _agruparPorContrato(pedidos) {
  const map = new Map();
  pedidos.forEach(p => {
    const chave = p.numero_contrato || `${p.fornecedor_bp}_sem_contrato`;
    if (!map.has(chave)) map.set(chave, []);
    map.get(chave).push(p);
  });
  return [...map.values()];
}

function _consolidarGrupo(grupo, mesesFY) {
  if (grupo.length === 1) {
    return {
      ...grupo[0],
      pidsGrupo:      [grupo[0].pedido_filho_id],
      numerosPedido:  [grupo[0].numero_pedido].filter(Boolean),
    };
  }
  const base = grupo[0];
  const meses = mesesFY.map((_, i) => {
    const volTotal  = grupo.reduce((s, p) => s + (p.meses[i]?.volume_m3 || 0), 0);
    const entregueZcp015Total = grupo.reduce((s, p) => s + (p.meses[i]?.entregue_zcp015 || 0), 0);
    const rsTotal   = grupo.reduce((s, p) => s + (p.meses[i]?.total_net_rs || 0), 0);
    const rsTotalBruto = grupo.reduce((s, p) => s + (p.meses[i]?.volume_m3 || 0) * (p.meses[i]?.custo_unit_bruto || 0), 0);
    const rsTotalBrutoExib = grupo.reduce((s, p) => s + (p.meses[i]?.volume_m3 || 0) * (p.meses[i]?.custo_unit_bruto_exib || 0), 0);
    // Montante é R$: soma direto, nunca média ponderada por volume.
    const vmNet   = grupo.reduce((s, p) => s + (p.meses[i]?.valor_mes_net || 0), 0);
    const vmBruto = grupo.reduce((s, p) => s + (p.meses[i]?.valor_mes_bruto_exib || 0), 0);
    const valoresGrupo = {}, valoresGrupoBruto = {};
    grupo.forEach(p => {
      Object.entries(p.meses[i]?.valores || {}).forEach(([e, v]) => {
        valoresGrupo[e] = (valoresGrupo[e] || 0) + (v || 0);
      });
      Object.entries(p.meses[i]?.valores_bruto_exib || {}).forEach(([e, v]) => {
        valoresGrupoBruto[e] = (valoresGrupoBruto[e] || 0) + (v || 0);
      });
    });
    const anyReal   = grupo.some(p => p.meses[i]?.vol_real != null);
    const realTotal = anyReal ? grupo.reduce((s, p) => s + (p.meses[i]?.vol_real || 0), 0) : null;
    const baseMes   = base.meses[i] || {};

    const realPorPedido = grupo
      .map(p => ({ numero_pedido: p.numero_pedido, vol_real: p.meses[i]?.vol_real }))
      .filter(it => it.numero_pedido);

    const fechs = grupo.map(p => p.meses[i]?.projecao_fechamento).filter(v => v != null);
    return {
      ...baseMes,
      projecao_fechamento: fechs.length ? fechs.reduce((s, v) => s + v, 0) : null,
      volume_m3:      volTotal,
      vol_real:       realTotal,
      entregue_zcp015: entregueZcp015Total,
      total_net_rs:   rsTotal,
      valores:              valoresGrupo,
      valores_bruto_exib:   valoresGrupoBruto,
      valor_mes_net:        vmNet,
      valor_mes_bruto_exib: vmBruto,
      // O unitário do grupo é só da parte por m³ — o montante sai do numerador
      // antes de dividir (ver _unitNetMes).
      custo_unit_net: volTotal > 0 ? (rsTotal - vmNet) / volTotal : (baseMes.custo_unit_net || 0),
      custo_unit_bruto: volTotal > 0 ? rsTotalBruto / volTotal : (baseMes.custo_unit_bruto || 0),
      custo_unit_bruto_exib: volTotal > 0 ? rsTotalBrutoExib / volTotal : (baseMes.custo_unit_bruto_exib || 0),
      realPorPedido,
    };
  });
  // "Custo a cadastrar" de todos os pedidos do grupo, não só do primeiro.
  const custosACadastrar = {};
  grupo.forEach(p => Object.entries(p.custos_a_cadastrar || {}).forEach(([e, ms]) => {
    custosACadastrar[e] = [...new Set([...(custosACadastrar[e] || []), ...ms])];
  }));
  return {
    ...base,
    meses,
    custos_a_cadastrar: custosACadastrar,
    pidsGrupo:     grupo.map(p => p.pedido_filho_id),
    numerosPedido: grupo.map(p => p.numero_pedido).filter(Boolean),
  };
}

// ── Grade principal — UMA SÓ TABELA com thead sticky ─────────────────────────
function renderGrade() {
  const el = document.getElementById('proj-container');
  if (!el || !_data?.hierarquia) return;

  const hier = _data.hierarquia;
  const mesesFY = _data.meses_fy;
  const filiais = Object.keys(hier).sort();

  if (!filiais.length) {
    const msg = _filial
      ? `Nenhum contrato cadastrado para a filial ${esc(_filial)}.`
      : 'Nenhum contrato cadastrado.';
    el.innerHTML = `<div class="empty-state" style="padding:40px">${msg}</div>`;
    return;
  }

  if (_selecionados.size === 0) {
    el.innerHTML = `<div class="empty-state" style="padding:40px">
      Clique em <strong>+ Adicionar projeção</strong> para selecionar contratos.
    </div>`;
    return;
  }

  window._grupoMap = {};   // pid-representante → [todos os pids do grupo]

  // Segmentos = 1 por safra dentro de mesesFY (ver _mesclarFyData) — no modo
  // normal é 1 só (o de sempre); no modo "Todas" são 2, cada um com seu
  // próprio bloco de colunas YTD/YTG/FY.
  const segmentos = _data.segmentos || [{ inicio: 0, fim: mesesFY.length - 1, anoBase: _anoBase }];
  const idxAtual = _idxAtual(mesesFY);
  const hoje = new Date();

  // Calcular meses fechados para cor do header
  const fechadoSet = new Set();
  for (const filObj of Object.values(hier)) {
    for (const matObj of Object.values(filObj)) {
      for (const ped of (matObj.pedidos || [])) {
        mesesFY.forEach(([m, a], i) => {
          if (ped.meses[i]?.fechado) fechadoSet.add(`${m}-${a}`);
        });
      }
    }
  }

  // Montar THEAD (único, sticky)
  const _mesAtualStartHead = new Date(hoje.getFullYear(), hoje.getMonth());
  const theadMeses = mesesFY.map(([m, a], i) => {
    const isPast = new Date(a, m - 1) < _mesAtualStartHead;
    const btnIgualar = isPast
      ? `<button onclick="window._fecharMes(${m},${a},event)" title="Igualar o volume planejado ao realizado deste mês"
           style="display:block;margin:0 auto 3px;padding:3px 8px;font-size:10px;font-weight:600;line-height:1.3;
                  border:none;border-radius:4px;background:var(--blue);
                  color:#fff;cursor:pointer;box-shadow:0 1px 2px rgba(0,0,0,.15)">Fechar Mês</button>`
      : '';
    const isThisFechado = fechadoSet.has(`${m}-${a}`);
    const fechadoBg = isThisFechado ? 'background:rgba(74,107,27,0.15);' : '';
    const btnReabrir = isThisFechado && isPast
      ? `<button onclick="window._reabrirMes(${m},${a},event)" title="Reabrir este mês"
           style="display:block;margin:0 auto 3px;padding:3px 8px;font-size:10px;font-weight:600;line-height:1.3;
                  border:none;border-radius:4px;background:var(--text3);
                  color:#fff;cursor:pointer;box-shadow:0 1px 2px rgba(0,0,0,.15)">Reabrir</button>`
      : '';
    // Divisória visual entre safras no modo "Todas".
    const inicioSegmento = segmentos.length > 1 && segmentos.some((s, si) => si > 0 && s.inicio === i);
    const borda = inicioSegmento ? 'border-left:3px solid var(--blue);' : '';
    return `<th style="${TH};${fechadoBg}${borda}">${btnIgualar}${btnReabrir}${MESES_NOME[m]}<br><span style="font-size:9px;color:var(--text3)">${a}</span></th>`;
  }).join('');

  const theadResumo = segmentos.map((seg, si) => `
      <th style="${TH};background:var(--bg2);color:var(--blue);${si > 0 ? 'border-left:3px solid var(--blue);' : ''}">${_labelSegmento('YTD', seg, segmentos)}</th>
      <th style="${TH};background:var(--bg2);color:var(--text2)">${_labelSegmento('YTG', seg, segmentos)}</th>
      <th style="${TH};background:var(--blue-light);color:var(--badge-blue-text)">${_labelSegmento('FY', seg, segmentos)}</th>`).join('');

  const thead = `<thead style="position:sticky;top:0;z-index:10;background:var(--bg)">
    <tr>
      <th style="${TH_LABEL}">Elemento</th>
      ${theadMeses}
      ${theadResumo}
      <th style="${TH}">Flat</th>
    </tr>
  </thead>`;

  // Montar TBODY (todos os grupos na mesma tabela)
  let tbody = '<tbody>';

  // Acumuladores do TOTAL GERAL (todas as filiais), igual à linha TOTAL GERAL
  // do Excel exportado. Volume/R$ somam livremente entre filiais (cada pedido
  // pertence a uma única filial). Qtde Ctr/Entregue/Saldo/Saldo Projetado/
  // Antecipação são por CONTRATO — um contrato com PedidoFilho em mais de uma
  // filial não pode ser somado por filial (duplicaria); por isso usamos um
  // dedup global por contrato (mesmo padrão de `contratos_globais` em
  // core/views/export_projecoes.py), populado uma única vez por contrato, na
  // primeira filial em que ele aparece.
  // Volume nativo e convertido andam separados em todos os níveis: o nativo é
  // o que a linha de material mostra, o convertido é o denominador dos
  // consolidados. Não há mais "montanteEq" — o numerador é o R$ de verdade
  // (ver o bloco de conversão no topo do arquivo).
  const gerVolsNat = new Array(mesesFY.length).fill(0);
  const gerVolsEq  = new Array(mesesFY.length).fill(0);
  const gerFech = new Array(mesesFY.length).fill(0);
  const gerFechEq = new Array(mesesFY.length).fill(0);
  const gerRS   = new Array(mesesFY.length).fill(0);
  const gerSaldoMensal = new Array(mesesFY.length).fill(0);
  const gerSaldoMensalEq = new Array(mesesFY.length).fill(0);
  const gerEntregueZcp015Mensal = new Array(mesesFY.length).fill(0);
  const gerEntregueZcp015MensalEq = new Array(mesesFY.length).fill(0);
  let gerTotalCadencia = 0, gerTotalCadenciaEq = 0;  // total "real" da Saldo, sem o corte do período exibido
  const filSegCalcList = [];  // um segCalc (array por segmento) por filial, combinado no TOTAL GERAL ao final
  const contratosGerais = new Map();  // numero_contrato -> { qtdeCtr, entregue, qtdeProjecao, dataIni, dataFim, antecipacao, compensado }

  filiais.forEach(filial => {
    const mats = hier[filial];
    const matKeys = Object.keys(mats)
      .filter(k => (!_material || k === _material) && (!_grupoMaterial || _grupoDoMaterial(k) === _grupoMaterial))
      .filter(k => mats[k].pedidos.some(p => _selecionados.has(p.pedido_filho_id)))
      .sort();
    if (!matKeys.length) return;

    const ncols = mesesFY.length + 3 * segmentos.length + 2;

    // Separador de filial — 1ª célula real (não colspan) pra coluna "Elemento"
    // ter a largura correta e os meses começarem sempre no mesmo lugar.
    tbody += `<tr style="background:var(--blue-light)">
      <td style="${TD_LABEL};font-weight:600;font-size:12px;color:var(--badge-blue-text);background:var(--blue-light)">Filial ${filial}</td>
      <td colspan="${ncols - 1}" style="background:var(--blue-light)"></td>
    </tr>`;

    // Preparar cada material (pedidos filtrados + totais já calculados)
    const materiaisPreparados = matKeys.map(matCod => {
      const mat = mats[matCod];
      const pedidos = mat.pedidos.filter(p =>
        _selecionados.has(p.pedido_filho_id) &&
        (!_modalidadeFrete || (p.modalidade_transporte || '') === _modalidadeFrete) &&
        (!_tipoContrato || (p.tipo_contrato || '') === _tipoContrato) &&
        (!_statusContrato || (p.status_contrato || '') === _statusContrato) &&
        (!_tipoFornecimento || (p.tipo_fornecimento || '') === _tipoFornecimento) &&
    (!_tipoBonificacao || (p.tipo_bonificacao || '') === _tipoBonificacao) &&
        (_custosFiltro.size === 0 || [..._custosFiltro].every(e => (p.elementos || []).includes(e))) &&
        _matchBusca(p)
      );
      if (!pedidos.length) return null;
      const totais = _calcMatTotais(pedidos, mesesFY, segmentos, idxAtual, mat.fator_conversao || 1.0, pedidos[0]?.unidade_medida);
      return { matCod, mat, pedidos, totais };
    }).filter(Boolean);

    // Dedup global por contrato para o TOTAL GERAL (ver comentário acima) —
    // mesmo fator de conversão (fVol) que _calcMatTotais já aplica por material.
    materiaisPreparados.forEach(({ mat, pedidos }) => {
      const fVolG = _modoVol === 'eq' ? (mat.fator_conversao || 1.0) : 1.0;
      pedidos.forEach(p => {
        const chave = p.numero_contrato || `${p.fornecedor_bp}_sem_contrato`;
        if (contratosGerais.has(chave)) return;
        const qtdeCtrG = (p.quantidade_contrato || 0) * fVolG;
        const entregueG = (p.numero_contrato ? (_entreguePorContrato[p.numero_contrato] || 0) : 0) * fVolG;
        const qtdeProjecaoG = _qtdeProjecaoContrato(p, mesesFY) * fVolG;
        // Saldo/Saldo Projetado JÁ zerados por contrato aqui — somados assim
        // (não "soma bruta e zera só no final") mais abaixo.
        //
        // O clamp FICA nos agregados, ao contrário da linha do contrato (ver
        // renderPedidoRows): aqui a soma responde "quanto ainda dá para
        // projetar nesta filial/material", e um contrato estourado não pode
        // abater o saldo real de outro. Lá o negativo é a informação; aqui
        // seria um erro de leitura.
        const saldoG = Math.max(0, qtdeCtrG - entregueG);
        contratosGerais.set(chave, {
          qtdeCtr: qtdeCtrG, entregue: entregueG, qtdeProjecao: qtdeProjecaoG,
          saldo: saldoG, saldoProjetado: Math.max(0, saldoG - qtdeProjecaoG),
          dataIni:      p.data_inicio_contrato,
          dataFim:      p.data_fim_contrato,
          antecipacao:  p.valor_antecipacao_financeira || 0,
          compensado:   p.valor_compensado || 0,
        });
      });
    });

    // Agrupar por Grupo de Material (mesmo critério do Excel)
    const gruposMap = new Map();
    materiaisPreparados.forEach(item => {
      const g = _grupoDoMaterial(item.matCod) || 'Sem Grupo';
      if (!gruposMap.has(g)) gruposMap.set(g, []);
      gruposMap.get(g).push(item);
    });

    // Subtotal da filial — soma dos subtotais de cada grupo de material
    const filVolsNat = new Array(mesesFY.length).fill(0);
    const filVolsEq  = new Array(mesesFY.length).fill(0);
    const filFech = new Array(mesesFY.length).fill(0);
    const filFechEq = new Array(mesesFY.length).fill(0);
    const filRS   = new Array(mesesFY.length).fill(0);
    const filSaldoMensal = new Array(mesesFY.length).fill(0);
    const filSaldoMensalEq = new Array(mesesFY.length).fill(0);
    const filEntregueZcp015Mensal = new Array(mesesFY.length).fill(0);
    const filEntregueZcp015MensalEq = new Array(mesesFY.length).fill(0);
    let filTotalCadencia = 0, filTotalCadenciaEq = 0;
    let filSaldoSum = 0, filSaldoSumEq = 0;  // saldos JÁ zerados por contrato
    let filSaldoProjetado = 0, filSaldoProjetadoEq = 0;
    let filQtdeCtr = 0, filEntregue = 0, filDataIni = null, filDataFim = null;
    let filQtdeCtrEq = 0, filEntregueEq = 0;
    let filAntecipacao = 0, filCompensado = 0;
    const grpSegCalcList = [];  // um segCalc por grupo, combinado no subtotal da filial ao final

    [...gruposMap.keys()].sort().forEach(grupoNome => {
      const itensGrupo = gruposMap.get(grupoNome);

      // Subtotal do grupo — soma dos totais já calculados por material.
      // Unitário = Σ R$ ÷ Σ volume do nível, lido do R$ e do volume crus dos
      // materiais (nunca do unitário exibido na linha deles).
      const grpConverte = _modoVol === 'eq';
      const grpVolsNat = new Array(mesesFY.length).fill(0);
      const grpVolsEq  = new Array(mesesFY.length).fill(0);
      const grpFech = new Array(mesesFY.length).fill(0);
      const grpFechEq = new Array(mesesFY.length).fill(0);
      const grpRS   = new Array(mesesFY.length).fill(0);
      const grpSaldoMensal = new Array(mesesFY.length).fill(0);
      const grpEntregueZcp015Mensal = new Array(mesesFY.length).fill(0);
      const grpSaldoMensalEq = new Array(mesesFY.length).fill(0);
      const grpEntregueZcp015MensalEq = new Array(mesesFY.length).fill(0);
      let grpTotalCadencia = 0, grpTotalCadenciaEq = 0;
      let grpSaldoSum = 0, grpSaldoSumEq = 0;  // saldos JÁ zerados por contrato (não max(0, soma-soma))
      let grpSaldoProjetado = 0, grpSaldoProjetadoEq = 0;
      let grpQtdeCtr = 0, grpEntregue = 0, grpDataIni = null, grpDataFim = null;
      let grpQtdeCtrEq = 0, grpEntregueEq = 0;
      let grpAntecipacao = 0, grpCompensado = 0;
      itensGrupo.forEach(({ totais }) => {
        mesesFY.forEach((_, i) => {
          grpVolsNat[i] += totais.vols[i];
          grpVolsEq[i]  += totais.volsEq[i];
          grpFech[i]    += totais.fech[i];
          grpFechEq[i]  += totais.fechEq[i];
          grpRS[i]      += totais.rsArr[i];
          grpSaldoMensal[i] += totais.saldoMensal[i];
          grpSaldoMensalEq[i] += totais.eq.saldoMensal[i];
          grpEntregueZcp015Mensal[i] += totais.entregueZcp015Mensal[i];
          grpEntregueZcp015MensalEq[i] += totais.eq.entregueZcp015Mensal[i];
        });
        grpTotalCadencia += totais.totalCadencia;   grpTotalCadenciaEq += totais.eq.totalCadencia;
        grpSaldoSum += totais.saldo;                grpSaldoSumEq += totais.eq.saldo;
        grpSaldoProjetado += totais.saldoProjetado; grpSaldoProjetadoEq += totais.eq.saldoProjetado;
        grpQtdeCtr  += totais.qtdeCtr;              grpQtdeCtrEq  += totais.eq.qtdeCtr;
        grpEntregue += totais.entregue;             grpEntregueEq += totais.eq.entregue;
        if (totais.dataIni && (!grpDataIni || totais.dataIni < grpDataIni)) grpDataIni = totais.dataIni;
        if (totais.dataFim && (!grpDataFim || totais.dataFim > grpDataFim)) grpDataFim = totais.dataFim;
        grpAntecipacao += totais.antecipacao; grpCompensado += totais.compensado;
      });
      // O que a LINHA do grupo exibe (nativo ou eq., conforme grpConverte).
      const grpSaldoMensalExib = grpConverte ? grpSaldoMensalEq : grpSaldoMensal;
      const grpEntregueZcp015MensalExib = grpConverte ? grpEntregueZcp015MensalEq : grpEntregueZcp015Mensal;
      const grpTotalCadenciaExib = grpConverte ? grpTotalCadenciaEq : grpTotalCadencia;
      const grpQtdeCtrExib = grpConverte ? grpQtdeCtrEq : grpQtdeCtr;
      const grpEntregueExib = grpConverte ? grpEntregueEq : grpEntregue;
      const grpSaldoProjetadoExib = grpConverte ? grpSaldoProjetadoEq : grpSaldoProjetado;
      const grpSegCalc = _combinarSegmentos(itensGrupo.map(({ totais }) => totais.segCalc), segmentos, grpConverte);
      grpSegCalcList.push(grpSegCalc);
      const grpSegCalcSaldo = _calcSegmentosSaldo(grpSaldoMensalExib, segmentos, idxAtual);
      const grpSegCalcEntregueZcp015 = _calcSegmentosSaldo(grpEntregueZcp015MensalExib, segmentos, idxAtual);
      mesesFY.forEach((_, i) => {
        filVolsNat[i] += grpVolsNat[i];
        filVolsEq[i]  += grpVolsEq[i];
        filFech[i]    += grpFech[i];
        filFechEq[i]  += grpFechEq[i];
        filRS[i]      += grpRS[i];
        filSaldoMensal[i] += grpSaldoMensal[i];
        filSaldoMensalEq[i] += grpSaldoMensalEq[i];
        filEntregueZcp015Mensal[i] += grpEntregueZcp015Mensal[i];
        filEntregueZcp015MensalEq[i] += grpEntregueZcp015MensalEq[i];
      });
      // Filial e TOTAL GERAL consolidam materiais de unidades diferentes, então
      // recebem as duas versões e escolhem pelo modo de Volume.
      filTotalCadencia += grpTotalCadencia;   filTotalCadenciaEq += grpTotalCadenciaEq;
      filSaldoSum += grpSaldoSum;             filSaldoSumEq += grpSaldoSumEq;
      filSaldoProjetado += grpSaldoProjetado; filSaldoProjetadoEq += grpSaldoProjetadoEq;
      filQtdeCtr  += grpQtdeCtr;              filQtdeCtrEq  += grpQtdeCtrEq;
      filEntregue += grpEntregue;             filEntregueEq += grpEntregueEq;
      if (grpDataIni && (!filDataIni || grpDataIni < filDataIni)) filDataIni = grpDataIni;
      if (grpDataFim && (!filDataFim || grpDataFim > filDataFim)) filDataFim = grpDataFim;
      filAntecipacao += grpAntecipacao; filCompensado += grpCompensado;
      const grpSaldo = grpSaldoSum;

      const grupoKey    = `${filial}::grp::${grupoNome}`;
      const grupoAberto = _subtotalAberto(grupoKey);

      // Linha de identificação do grupo (nome + toggle + resumo) — sem dado
      // mensal, mesmo padrão da linha do fornecedor (informações primeiro).
      tbody += `<tr style="background:var(--blue-light)">
        <td style="${TD_LABEL};padding:5px 10px;font-weight:700;background:var(--blue-light)">
          <div style="display:flex;flex-direction:column;gap:3px">
            <div style="display:flex;align-items:center;gap:5px">
              <span style="font-size:13px;color:var(--badge-blue-text)">Grupo: ${esc(grupoNome)}</span>
              <button onclick="window._toggleForn('${grupoKey}')" data-readonly-ok
                style="font-size:10px;color:var(--badge-blue-text);background:none;
                       border:1px solid var(--badge-blue-text);border-radius:4px;
                       padding:1px 5px;cursor:pointer;flex-shrink:0">
                ${grupoAberto ? '▲ Ocultar' : '▼ Materiais'}
              </button>
            </div>
            ${(grpQtdeCtrExib || grpAntecipacao) ? _resumoCols([
              { label: 'Dt. Início',     value: _fmtMesAno(grpDataIni) },
              { label: 'Dt. Fim',        value: _fmtMesAno(grpDataFim) },
              { label: 'Qtde. Ctr',      value: fmtVol(grpQtdeCtrExib) },
              { label: 'Qtde. Entregue', value: fmtVol(grpEntregueExib) },
              { label: 'Saldo',          value: fmtVol(grpSaldo) },
              { label: 'Saldo á Projetar', value: fmtVol(grpSaldoProjetadoExib) },
            ], 'var(--badge-blue-text)', 'var(--badge-blue-text)') : ''}
          </div>
        </td>
        <td colspan="${ncols - 1}" style="background:var(--blue-light)"></td>
      </tr>`;

      // Linha "Saldo" do grupo de material
      tbody += `<tr style="background:var(--blue-light)">
        <td style="${TD_LABEL};font-weight:600;padding:5px 10px;font-size:11px;color:var(--badge-blue-text);background:var(--blue-light)">Saldo — Total: ${fmtVol(grpTotalCadenciaExib)}</td>
        ${mesesFY.map((_, i) => `
        <td style="${TD};background:var(--blue-light);text-align:right"><span style="font-size:11px;color:var(--badge-blue-text)">${fmtVol(grpSaldoMensalExib[i])}</span></td>`).join('')}
        ${grpSegCalcSaldo.map(seg => `
        <td style="${TD};background:var(--blue-light);text-align:right"><span style="font-size:11px;color:var(--badge-blue-text)">${fmtVol(seg.ytd)}</span></td>
        <td style="${TD};background:var(--blue-light);text-align:right"><span style="font-size:11px;color:var(--badge-blue-text)">${fmtVol(seg.ytg)}</span></td>
        <td style="${TD};background:var(--blue-light);text-align:right"><span style="font-size:11px;color:var(--badge-blue-text);font-weight:600">${fmtVol(seg.fy)}</span></td>`).join('')}
        <td style="${TD};background:var(--blue-light)"></td>
      </tr>`;

      // Linha "Volume" do grupo de material. O rótulo tem de dizer a unidade
      // da LINHA: em "Unid. bruta" um grupo que mistura unidades não tem
      // unidade nenhuma (_unidadeLabelGrupo devolve ''), e sem o rótulo a
      // coluna misturaria R$/TO com R$/m³ sem avisar.
      const grpUnidNativa = _unidadeLabelGrupo(grupoNome);
      const grpUnidLabel = grpConverte ? 'm³ eq.' : grpUnidNativa;
      const grpPaletaVol   = { bg: 'var(--blue-light)', bgYtd: 'var(--blue-light)', bgYtg: 'var(--blue-light)', bgFy: 'var(--blue-light)', color: 'var(--badge-blue-text)' };
      const grpPaletaTotal = { bg: 'var(--blue-light)', bgYtd: 'var(--blue-light)', bgYtg: 'var(--blue-light)', bgFy: 'var(--blue-light)', colorNet: 'var(--badge-blue-text)', colorRs: 'var(--badge-green-text)' };
      const grpVolsExib = grpConverte ? grpVolsEq : grpVolsNat;
      const grpNets = mesesFY.map((_, i) => grpVolsExib[i] > 0 ? grpRS[i] / grpVolsExib[i] : 0);
      tbody += _renderVolumeRow('Volume KOB1 | Planejado', grpUnidLabel, mesesFY, grpVolsExib, grpSegCalc, grpPaletaVol);
      tbody += _renderFechamentoRow(grpUnidLabel, mesesFY, grpConverte ? grpFechEq : grpFech, segmentos, idxAtual,
                                    { bg: 'var(--blue-light)', bgFy: 'var(--blue-light)', color: 'var(--badge-purple-text)' });

      // Linha "Entregue (ZCP015)" do grupo de material — volume efetivamente
      // recebido (romaneio de entrada), por destino/mês, já filtrado.
      tbody += `<tr style="background:rgba(5,150,105,0.08)">
        <td style="${TD_LABEL};font-weight:600;padding:5px 10px;font-size:11px;color:var(--badge-green-text);background:rgba(5,150,105,0.08)">Entregue (ZCP015)</td>
        ${mesesFY.map((_, i) => `
        <td style="${TD};background:rgba(5,150,105,0.08);text-align:right"><span style="font-size:11px;color:var(--badge-green-text)">${fmtVol(grpEntregueZcp015MensalExib[i])}</span></td>`).join('')}
        ${grpSegCalcEntregueZcp015.map(seg => `
        <td style="${TD};background:var(--green-light);text-align:right"><span style="font-size:11px;color:var(--badge-green-text)">${fmtVol(seg.ytd)}</span></td>
        <td style="${TD};background:var(--green-light);text-align:right"><span style="font-size:11px;color:var(--badge-green-text)">${fmtVol(seg.ytg)}</span></td>
        <td style="${TD};background:var(--green-light);text-align:right"><span style="font-size:11px;color:var(--badge-green-text);font-weight:600">${fmtVol(seg.fy)}</span></td>`).join('')}
        <td style="${TD};background:var(--green-light)"></td>
      </tr>`;

      // Linha "Total NET/Bruto" do grupo de material. O sub-número na unidade
      // original só existe em grupo HOMOGÊNEO: num grupo que mistura kg com m³
      // o "preço nativo" seria R$ ÷ (kg + m³), que não é número nenhum.
      const grpSub = (grpConverte && grpUnidNativa)
        ? { vols: grpVolsNat, key: 'Nat', label: grpUnidNativa } : null;
      tbody += _renderTotalRow(mesesFY, grpNets, grpRS, grpSegCalc, grpPaletaTotal, grpUnidLabel, grpSub);

      if (!grupoAberto) return;

      itensGrupo.forEach(({ matCod, mat, pedidos, totais }) => {
        const accKey = `${filial}-${matCod}`;
        const aberto = _subtotalAberto(accKey);

        // Linha de identificação do material (nome + toggles + resumo) — sem
        // dado mensal, mesmo padrão da linha do fornecedor.
        tbody += `<tr style="background:var(--bg2)">
          <td style="${TD_LABEL};padding:5px 10px;font-weight:600;background:var(--bg2)">
            <div style="display:flex;flex-direction:column;gap:3px">
              <div style="display:flex;align-items:center;gap:5px">
                <span style="font-size:11px">${esc(mat.descricao)}</span>
                <button onclick="window._toggleForn('${accKey}')" data-readonly-ok
                  style="font-size:10px;color:var(--blue);background:none;
                         border:1px solid var(--blue);border-radius:4px;
                         padding:1px 5px;cursor:pointer;flex-shrink:0">
                  ${aberto ? '▲ Ocultar' : '▼ Fornecedores'}
                </button>
                <button onclick="window._abrirAddProjecao()"
                  style="font-size:10px;color:var(--text3);background:none;
                         border:1px solid var(--border);border-radius:4px;
                         padding:1px 5px;cursor:pointer">+</button>
              </div>
              ${(totais.qtdeCtr || totais.antecipacao) ? _resumoCols([
                { label: 'Dt. Início',     value: _fmtMesAno(totais.dataIni) },
                { label: 'Dt. Fim',        value: _fmtMesAno(totais.dataFim) },
                { label: 'Qtde. Ctr',      value: fmtVol(totais.exib.qtdeCtr) },
                { label: 'Qtde. Entregue', value: fmtVol(totais.exib.entregue) },
                { label: 'Saldo',          value: fmtVol(totais.exib.saldo) },
                { label: 'Saldo á Projetar', value: fmtVol(totais.exib.saldoProjetado) },
              ], 'var(--text2)', 'var(--text)') : ''}
            </div>
          </td>
          <td colspan="${ncols - 1}" style="background:var(--bg2)"></td>
        </tr>`;

        // Linha "Saldo" do material — soma a cadência de
        // todos os contratos deste material/filial (ver _calcMatTotais).
        tbody += `<tr style="background:rgba(124,58,237,0.05)">
          <td style="${TD_LABEL};font-size:11px;padding:5px 10px">Saldo — Total: ${fmtVol(totais.exib.totalCadencia)}</td>
          ${mesesFY.map((_, i) => `
          <td style="${TD};text-align:right"><span style="font-size:11px;color:var(--text3)">${fmtVol(totais.exib.saldoMensal[i])}</span></td>`).join('')}
          ${totais.segCalcSaldo.map(seg => `
          <td style="${TD};background:var(--bg2);text-align:right"><span style="font-size:11px">${fmtVol(seg.ytd)}</span></td>
          <td style="${TD};background:var(--bg2);text-align:right"><span style="font-size:11px;color:var(--text2)">${fmtVol(seg.ytg)}</span></td>
          <td style="${TD};background:var(--blue-light);text-align:right"><span style="font-size:11px;color:var(--badge-blue-text);font-weight:500">${fmtVol(seg.fy)}</span></td>`).join('')}
          <td style="${TD}"></td>
        </tr>`;

        // Linha "Volume" do material — na unidade do toggle (ver o bloco de
        // conversão no topo do arquivo).
        const matUnidNativa = _unidadeLabelMaterial(matCod);
        const matUnidLabel = _modoVol === 'eq' ? 'm³ eq.' : matUnidNativa;
        tbody += _renderVolumeRow('Volume KOB1 | Planejado', matUnidLabel, mesesFY, totais.volsExib, totais.segCalc,
          { bg: 'var(--bg2)', bgYtd: 'var(--bg2)', bgYtg: 'var(--bg2)', bgFy: 'var(--blue-light)', color: 'var(--text)' });
        tbody += _renderFechamentoRow(matUnidLabel, mesesFY, _modoVol === 'eq' ? totais.fechEq : totais.fech,
          segmentos, idxAtual, { bg: 'var(--bg2)', bgFy: 'var(--blue-light)', color: 'var(--badge-purple-text)' });

        // Linha "Entregue (ZCP015)" do material — soma do volume recebido de
        // todos os pedidos deste material/filial (ver _calcMatTotais).
        tbody += `<tr style="background:rgba(5,150,105,0.05)">
          <td style="${TD_LABEL};font-size:11px;padding:5px 10px;color:var(--badge-green-text)">Entregue (ZCP015)</td>
          ${mesesFY.map((_, i) => `
          <td style="${TD};text-align:right"><span style="font-size:11px;color:var(--badge-green-text)">${fmtVol(totais.exib.entregueZcp015Mensal[i])}</span></td>`).join('')}
          ${totais.segCalcEntregueZcp015.map(seg => `
          <td style="${TD};background:var(--bg2);text-align:right"><span style="font-size:11px;color:var(--badge-green-text)">${fmtVol(seg.ytd)}</span></td>
          <td style="${TD};background:var(--bg2);text-align:right"><span style="font-size:11px;color:var(--badge-green-text)">${fmtVol(seg.ytg)}</span></td>
          <td style="${TD};background:var(--blue-light);text-align:right"><span style="font-size:11px;color:var(--badge-green-text);font-weight:500">${fmtVol(seg.fy)}</span></td>`).join('')}
          <td style="${TD}"></td>
        </tr>`;

        // Linha "Total NET/Bruto" do material — em "Eq. Eucalipto" o principal é
        // R$/m³ eq. (o mesmo R$ ÷ volume convertido que soma para o Subtotal
        // Filial) e o preço na unidade original vai como sub-número, para não
        // perder de vista o número que se digita e se negocia. Só aparece
        // quando o fator muda algo: em material fator 1,00 os dois são iguais.
        const matSub = (_modoVol === 'eq' && Math.abs((mat.fator_conversao || 1.0) - 1.0) > 1e-9)
          ? { vols: totais.vols, key: 'Nat', label: matUnidNativa } : null;
        tbody += _renderTotalRow(mesesFY, totais.nets, totais.rsArr, totais.segCalc,
          { bg: 'var(--bg2)', bgYtd: 'var(--bg2)', bgYtg: 'var(--bg2)', bgFy: 'var(--blue-light)', colorNet: 'var(--badge-blue-text)', colorRs: 'var(--badge-green-text)' },
          matUnidLabel, matSub);

        // Linhas dos fornecedores (se aberto) — um grupo por contrato, paginado
        // por Material (ver _pedidosRevelados): só as N primeiras linhas de
        // pedido entram no HTML por padrão — os subtotais acima já somam
        // TODOS os pedidos, então isso não afeta nenhum total.
        if (aberto) {
          const gruposContrato = _agruparPorContrato(pedidos);
          const revelados = _pedidosRevelados.get(accKey) || _PEDIDOS_PAGINA;
          gruposContrato.slice(0, revelados).forEach(grupo => {
            const virt = _consolidarGrupo(grupo, mesesFY);
            window._grupoMap[virt.pedido_filho_id] = virt.pidsGrupo;
            tbody += renderPedidoRows(virt, mesesFY, segmentos, idxAtual);
            tbody += `<tr><td colspan="${ncols}" style="height:8px;padding:0;border:none;background:var(--bg2)"></td></tr>`;
          });
          const faltam = gruposContrato.length - revelados;
          if (faltam > 0) {
            // O botão vai num wrapper `position:sticky;left:0`, igual ao que
            // TD_LABEL faz nas demais linhas largas. Antes era um colspan com
            // `text-align:center`, o que centraliza na LARGURA ROLÁVEL inteira
            // — e essa tabela é larguíssima: ncols = meses + 3×segmentos + 2,
            // ou seja 17 colunas numa safra (~1.400 px, o centro ainda cai na
            // tela) mas 107 no modo "Todas" com 7 safras (~8.500 px, centro a
            // ~4.200 px). Scroll à esquerda, que é onde se lê, o botão ficava
            // fora da tela: era o "às vezes o botão não aparece".
            tbody += `<tr>
              <td colspan="${ncols}" style="padding:0;background:var(--bg2)">
                <div style="position:sticky;left:0;display:inline-block;padding:6px 10px">
                  <button onclick="window._revelarMaisPedidos('${accKey}')" data-readonly-ok
                    style="font-size:11px;color:var(--blue);background:none;
                           border:1px solid var(--blue);border-radius:4px;
                           padding:3px 10px;cursor:pointer">
                    ▼ Carregar mais ${Math.min(_PEDIDOS_PAGINA, faltam)} (faltam ${faltam})
                  </button>
                </div>
              </td>
            </tr>`;
          }
        }
      });
    });

    // Acumular no TOTAL GERAL (soma direta — volume/R$ não têm risco de
    // duplicar entre filiais, diferente do bloco de contrato acima).
    mesesFY.forEach((_, i) => {
      gerVolsNat[i] += filVolsNat[i];
      gerFech[i]    += filFech[i];
      gerFechEq[i]  += filFechEq[i];
      gerVolsEq[i]  += filVolsEq[i];
      gerRS[i]      += filRS[i];
      gerSaldoMensal[i] += filSaldoMensal[i];
      gerSaldoMensalEq[i] += filSaldoMensalEq[i];
      gerEntregueZcp015Mensal[i] += filEntregueZcp015Mensal[i];
      gerEntregueZcp015MensalEq[i] += filEntregueZcp015MensalEq[i];
    });
    gerTotalCadencia += filTotalCadencia;
    gerTotalCadenciaEq += filTotalCadenciaEq;
    // A linha da filial está sempre em m³ eq. no modo "Eq. Eucalipto".
    const filConverte = _modoVol === 'eq';
    const filSaldoMensalExib = filConverte ? filSaldoMensalEq : filSaldoMensal;
    const filEntregueZcp015MensalExib = filConverte ? filEntregueZcp015MensalEq : filEntregueZcp015Mensal;
    const filTotalCadenciaExib = filConverte ? filTotalCadenciaEq : filTotalCadencia;
    const filQtdeCtrExib = filConverte ? filQtdeCtrEq : filQtdeCtr;
    const filEntregueExib = filConverte ? filEntregueEq : filEntregue;
    const filSaldoProjetadoExib = filConverte ? filSaldoProjetadoEq : filSaldoProjetado;
    const filSaldoExib = filConverte ? filSaldoSumEq : filSaldoSum;
    // Filial e TOTAL GERAL consolidam materiais de unidades diferentes por
    // definição: em "Eq. Eucalipto" convertem sempre, sem teste de mistura.
    const filSegCalc = _combinarSegmentos(grpSegCalcList, segmentos, _modoVol === 'eq');
    filSegCalcList.push(filSegCalc);
    const filSegCalcSaldo = _calcSegmentosSaldo(filSaldoMensal, segmentos, idxAtual);
    const filSegCalcEntregueZcp015 = _calcSegmentosSaldo(filEntregueZcp015Mensal, segmentos, idxAtual);

    // Linha de identificação da filial (nome + resumo) — sem dado mensal,
    // mesmo padrão da linha do fornecedor.
    const filSaldo = filSaldoSum;
    tbody += `<tr style="background:#1B7754">
      <td style="${TD_LABEL};padding:5px 10px;font-weight:700;color:#fff;background:#1B7754">
        <div style="display:flex;flex-direction:column;gap:3px">
          <span>Subtotal Filial ${esc(filial)}</span>
          ${(filQtdeCtrExib || filAntecipacao) ? _resumoCols([
            { label: 'Dt. Início',     value: _fmtMesAno(filDataIni) },
            { label: 'Dt. Fim',        value: _fmtMesAno(filDataFim) },
            { label: 'Qtde. Ctr',      value: fmtVol(filQtdeCtrExib) },
            { label: 'Qtde. Entregue', value: fmtVol(filEntregueExib) },
            { label: 'Saldo',          value: fmtVol(filSaldo) },
            { label: 'Saldo á Projetar', value: fmtVol(filSaldoProjetadoExib) },
          ], '#B8E3D8', '#fff') : ''}
        </div>
      </td>
      <td colspan="${ncols - 1}" style="background:#1B7754"></td>
    </tr>`;

    // Linha "Saldo" da filial
    tbody += `<tr style="background:#155F44">
      <td style="${TD_LABEL};font-weight:600;padding:5px 10px;font-size:11px;color:#fff;background:#155F44">Saldo — Total: ${fmtVol(filTotalCadenciaExib)}</td>
      ${mesesFY.map((_, i) => `
      <td style="${TD};background:#155F44;text-align:right"><span style="font-size:11px;color:#fff">${fmtVol(filSaldoMensalExib[i])}</span></td>`).join('')}
      ${filSegCalcSaldo.map(seg => `
      <td style="${TD};background:#1B7754;text-align:right"><span style="font-size:11px;color:#fff">${fmtVol(seg.ytd)}</span></td>
      <td style="${TD};background:#1B7754;text-align:right"><span style="font-size:11px;color:#B8E3D8">${fmtVol(seg.ytg)}</span></td>
      <td style="${TD};background:#1B7754;text-align:right"><span style="font-size:11px;color:#fff;font-weight:600">${fmtVol(seg.fy)}</span></td>`).join('')}
      <td style="${TD};background:#1B7754"></td>
    </tr>`;

    // Linha "Volume" da filial
    const filUnidLabel = _modoVol === 'eq' ? 'm³ eq.' : '';
    const filVolsExib = _modoVol === 'eq' ? filVolsEq : filVolsNat;
    const filNets = mesesFY.map((_, i) => filVolsExib[i] > 0 ? filRS[i] / filVolsExib[i] : 0);
    tbody += _renderVolumeRow('Volume KOB1 | Planejado', filUnidLabel, mesesFY, filVolsExib, filSegCalc,
      { bg: '#1B7754', bgYtd: '#1B7754', bgYtg: '#1B7754', bgFy: '#1B7754', color: '#fff' });
    tbody += _renderFechamentoRow(filUnidLabel, mesesFY, _modoVol === 'eq' ? filFechEq : filFech, segmentos, idxAtual,
      { bg: '#1B7754', bgFy: '#1B7754', color: '#fff' });

    // Linha "Entregue (ZCP015)" da filial
    tbody += `<tr style="background:#4A6B1B">
      <td style="${TD_LABEL};font-weight:600;padding:5px 10px;font-size:11px;color:#fff;background:#4A6B1B">Entregue (ZCP015)</td>
      ${mesesFY.map((_, i) => `
      <td style="${TD};background:#4A6B1B;text-align:right"><span style="font-size:11px;color:#fff">${fmtVol(filEntregueZcp015MensalExib[i])}</span></td>`).join('')}
      ${filSegCalcEntregueZcp015.map(seg => `
      <td style="${TD};background:#3A5514;text-align:right"><span style="font-size:11px;color:#fff">${fmtVol(seg.ytd)}</span></td>
      <td style="${TD};background:#3A5514;text-align:right"><span style="font-size:11px;color:#D8EFC0">${fmtVol(seg.ytg)}</span></td>
      <td style="${TD};background:#3A5514;text-align:right"><span style="font-size:11px;color:#fff;font-weight:600">${fmtVol(seg.fy)}</span></td>`).join('')}
      <td style="${TD};background:#3A5514"></td>
    </tr>`;

    // Linha "Total NET/Bruto" da filial
    tbody += _renderTotalRow(mesesFY, filNets, filRS, filSegCalc,
      { bg: '#1B7754', bgYtd: '#1B7754', bgYtg: '#1B7754', bgFy: '#1B7754', colorNet: '#B8E3D8', colorRs: '#D8EFC0' },
      filUnidLabel);
  });

  // Linha TOTAL GERAL (todas as filiais) — mesmo layout do "Subtotal Filial",
  // mesma cor quase-preta usada no Excel exportado (_TOT_FILL).
  let gerQtdeCtr = 0, gerEntregue = 0, gerQtdeProjecao = 0, gerAntecipacao = 0, gerCompensado = 0;
  let gerDataIni = null, gerDataFim = null;
  let gerSaldoSum = 0, gerSaldoProjetadoSum = 0;
  contratosGerais.forEach(c => {
    gerQtdeCtr += c.qtdeCtr; gerEntregue += c.entregue; gerQtdeProjecao += c.qtdeProjecao;
    gerSaldoSum += c.saldo; gerSaldoProjetadoSum += c.saldoProjetado;
    gerAntecipacao += c.antecipacao; gerCompensado += c.compensado;
    if (c.dataIni && (!gerDataIni || c.dataIni < gerDataIni)) gerDataIni = c.dataIni;
    if (c.dataFim && (!gerDataFim || c.dataFim > gerDataFim)) gerDataFim = c.dataFim;
  });
  const gerSaldo = gerSaldoSum;
  const gerSaldoProjetado = gerSaldoProjetadoSum;
  const gerSegCalc = _combinarSegmentos(filSegCalcList, segmentos, _modoVol === 'eq');
  // TOTAL GERAL consolida tudo: em "Eq. Eucalipto" os volumes auxiliares também
  // vão para m³ eq., senão a linha somaria kg com m³ (ver _calcMatTotais::eq).
  const gerConverte = _modoVol === 'eq';
  const gerSaldoMensalExib = gerConverte ? gerSaldoMensalEq : gerSaldoMensal;
  const gerEntregueZcp015MensalExib = gerConverte ? gerEntregueZcp015MensalEq : gerEntregueZcp015Mensal;
  const gerTotalCadenciaExib = gerConverte ? gerTotalCadenciaEq : gerTotalCadencia;
  const gerSegCalcSaldo = _calcSegmentosSaldo(gerSaldoMensalExib, segmentos, idxAtual);
  const gerSegCalcEntregueZcp015 = _calcSegmentosSaldo(gerEntregueZcp015MensalExib, segmentos, idxAtual);

  const gerNcols = mesesFY.length + 3 * segmentos.length + 2;

  // Linha de identificação do TOTAL GERAL — sem dado mensal, mesmo padrão da
  // linha do fornecedor.
  tbody += `<tr style="background:#103B39">
    <td style="${TD_LABEL};padding:5px 10px;font-weight:700;color:#fff;background:#103B39">
      <div style="display:flex;flex-direction:column;gap:3px">
        <span>TOTAL GERAL</span>
        ${(gerQtdeCtr || gerAntecipacao) ? _resumoCols([
          { label: 'Dt. Início',       value: _fmtMesAno(gerDataIni) },
          { label: 'Dt. Fim',         value: _fmtMesAno(gerDataFim) },
          { label: 'Qtde. Ctr',       value: fmtVol(gerQtdeCtr) },
          { label: 'Qtde. Entregue',  value: fmtVol(gerEntregue) },
          { label: 'Saldo',           value: fmtVol(gerSaldo) },
          { label: 'Saldo á Projetar', value: fmtVol(gerSaldoProjetado) },
        ], '#CBD5E1', '#fff') : ''}
      </div>
    </td>
    <td colspan="${gerNcols - 1}" style="background:#103B39"></td>
  </tr>`;

  // Linha "Saldo" geral
  tbody += `<tr style="background:#1E5A4A">
    <td style="${TD_LABEL};font-weight:600;padding:5px 10px;font-size:11px;color:#fff;background:#1E5A4A">Saldo — Total: ${fmtVol(gerTotalCadenciaExib)}</td>
    ${mesesFY.map((_, i) => `
    <td style="${TD};background:#1E5A4A;text-align:right"><span style="font-size:11px;color:#fff">${fmtVol(gerSaldoMensalExib[i])}</span></td>`).join('')}
    ${gerSegCalcSaldo.map(seg => `
    <td style="${TD};background:#103B39;text-align:right"><span style="font-size:11px;color:#fff">${fmtVol(seg.ytd)}</span></td>
    <td style="${TD};background:#103B39;text-align:right"><span style="font-size:11px;color:#8FD8C4">${fmtVol(seg.ytg)}</span></td>
    <td style="${TD};background:#103B39;text-align:right"><span style="font-size:11px;color:#fff;font-weight:600">${fmtVol(seg.fy)}</span></td>`).join('')}
    <td style="${TD};background:#103B39"></td>
  </tr>`;

  // Linha "Volume" geral
  const gerUnidLabel = _modoVol === 'eq' ? 'm³ eq.' : '';
  const gerVolsExib = _modoVol === 'eq' ? gerVolsEq : gerVolsNat;
  const gerNets = mesesFY.map((_, i) => gerVolsExib[i] > 0 ? gerRS[i] / gerVolsExib[i] : 0);
  tbody += _renderVolumeRow('Volume KOB1 | Planejado', gerUnidLabel, mesesFY, gerVolsExib, gerSegCalc,
    { bg: '#103B39', bgYtd: '#103B39', bgYtg: '#103B39', bgFy: '#103B39', color: '#fff' });
  tbody += _renderFechamentoRow(gerUnidLabel, mesesFY, _modoVol === 'eq' ? gerFechEq : gerFech, segmentos, idxAtual,
    { bg: '#103B39', bgFy: '#103B39', color: '#fff' });

  // Linha "Entregue (ZCP015)" geral
  tbody += `<tr style="background:#3A5514">
    <td style="${TD_LABEL};font-weight:600;padding:5px 10px;font-size:11px;color:#fff;background:#3A5514">Entregue (ZCP015)</td>
    ${mesesFY.map((_, i) => `
    <td style="${TD};background:#3A5514;text-align:right"><span style="font-size:11px;color:#fff">${fmtVol(gerEntregueZcp015MensalExib[i])}</span></td>`).join('')}
    ${gerSegCalcEntregueZcp015.map(seg => `
    <td style="${TD};background:#26380D;text-align:right"><span style="font-size:11px;color:#fff">${fmtVol(seg.ytd)}</span></td>
    <td style="${TD};background:#26380D;text-align:right"><span style="font-size:11px;color:#AFCFC3">${fmtVol(seg.ytg)}</span></td>
    <td style="${TD};background:#26380D;text-align:right"><span style="font-size:11px;color:#fff;font-weight:600">${fmtVol(seg.fy)}</span></td>`).join('')}
    <td style="${TD};background:#26380D"></td>
  </tr>`;

  // Linha "Total NET/Bruto" geral
  tbody += _renderTotalRow(mesesFY, gerNets, gerRS, gerSegCalc,
    { bg: '#103B39', bgYtd: '#103B39', bgYtg: '#103B39', bgFy: '#103B39', colorNet: '#8FD8C4', colorRs: '#C4E8A8' },
    gerUnidLabel);

  tbody += '</tbody>';

  el.innerHTML = `<table style="border-collapse:collapse;width:100%;min-width:900px">
    ${thead}${tbody}
  </table>`;
}

window._toggleForn = function (accKey) {
  if (_collapsed.has(accKey)) _collapsed.delete(accKey);
  else _collapsed.add(accKey);
  renderGrade();
};

// Menu Ações: abre (ou fecha) de uma vez todos os grupos e materiais de todas
// as filiais em tela.
window._expandirSubtotais = function (abrir) {
  _forcarSubtotais = abrir ? 'abrir' : 'fechar';
  try { renderGrade(); }
  finally { _forcarSubtotais = null; }
};

window._revelarMaisPedidos = function (accKey) {
  const atual = _pedidosRevelados.get(accKey) || _PEDIDOS_PAGINA;
  _pedidosRevelados.set(accKey, atual + _PEDIDOS_PAGINA);
  renderGrade();
};

// ── YTD / YTG / FY por segmento (1 segmento = modo normal; 2 = "Todas") ────────
// Um "segmento" é uma safra dentro de mesesFY (ver _mesclarFyData). YTG (Year
// To Go) = FY − YTD, sempre derivado (nunca acumulado à parte) para nunca
// divergir por arredondamento. idxAtual é o índice (em mesesFY, 0-based) do
// mês corrente (incluindo o próprio mês em andamento no YTD — YTG é só o que
// ainda está estritamente no futuro, nunca o mês corrente) — mesmo corte
// usado no resto da tela — calculado UMA vez sobre a série completa (meses
// são cronológicos mesmo concatenados entre safras), e cada segmento só soma
// dentro do seu próprio intervalo.
function _idxAtual(mesesFY) {
  const hoje = new Date();
  const idxMesAtual = mesesFY.reduce((last, [m, a], i) =>
    new Date(a, m - 1) <= hoje ? i : last, -1);
  return idxMesAtual;
}

// Para séries "cruas" (volume + R$) de UM material, como em _calcMatTotais.
//
// `converte` diz o que a LINHA exibe: em "Eq. Eucalipto" o denominador é o
// volume convertido (`Σ R$ ÷ Σ vol_eq`), em "Unid. bruta" é o nativo. As duas
// somas viajam SEMPRE nos campos `*VolNat`/`*VolEq`/`*RS`, independentes da
// flag, porque é delas que os níveis de cima se servem (_combinarSegmentos) —
// é o que garante que converter a linha do material não mova consolidado
// nenhum (ver o bloco de conversão no topo do arquivo).
function _calcSegmentos(vols, rsArr, volsEq, segmentos, idxAtual, converte = false) {
  return segmentos.map(seg => {
    let ytdVolNat = 0, ytdRS = 0, ytdVolEq = 0, fyVolNat = 0, fyRS = 0, fyVolEq = 0;
    for (let i = seg.inicio; i <= seg.fim; i++) {
      const v = vols[i] || 0, rs = rsArr[i] || 0, ve = volsEq[i] || 0;
      fyVolNat += v; fyRS += rs; fyVolEq += ve;
      if (i <= idxAtual) { ytdVolNat += v; ytdRS += rs; ytdVolEq += ve; }
    }
    const ytgRS = fyRS - ytdRS;
    const ytgVolNat = fyVolNat - ytdVolNat, ytgVolEq = fyVolEq - ytdVolEq;
    const ytdVol = converte ? ytdVolEq : ytdVolNat;
    const ytgVol = converte ? ytgVolEq : ytgVolNat;
    const fyVol  = converte ? fyVolEq  : fyVolNat;
    return {
      anoBase: seg.anoBase,
      ytdVol, ytdVolNat, ytdVolEq, ytdRS, ytdUnit: ytdVol > 0 ? ytdRS / ytdVol : 0,
      ytgVol, ytgVolNat, ytgVolEq, ytgRS, ytgUnit: ytgVol > 0 ? ytgRS / ytgVol : 0,
      fyVol,  fyVolNat,  fyVolEq,  fyRS,  fyUnit:  fyVol  > 0 ? fyRS  / fyVol  : 0,
    };
  });
}

// Para combinar segCalc's já calculados de vários itens (materiais → grupo,
// grupos → filial, filiais → TOTAL GERAL — chamada de forma hierárquica, cada
// nível combinando a saída já combinada do nível anterior).
//
// Soma só grandezas ADITIVAS — R$, volume nativo e volume eq. — e deriva o
// unitário no fim: `Σ R$ ÷ Σ volume do nível`. `converte` diz qual volume é o
// denominador (e o exibido): eq. em "Eq. Eucalipto", nativo em "Unid. bruta".
// Nunca lê o unitário já exibido no filho, só R$ e volume — ver o bloco de
// conversão no topo.
//
// Não existe mais acumulador de "montante_eq" (unitário × volume convertido):
// o numerador é o dinheiro de verdade, que já vem somado em ytdRS/fyRS. É isso
// que faz `unitário × volume = R$` fechar em qualquer nível.
function _combinarSegmentos(segCalcsList, segmentos, converte) {
  return segmentos.map((seg, si) => {
    let ytdRS = 0, ytdVolNat = 0, ytdVolEq = 0, fyRS = 0, fyVolNat = 0, fyVolEq = 0;
    segCalcsList.forEach(segCalcs => {
      const s = segCalcs[si];
      ytdRS += s.ytdRS; ytdVolNat += s.ytdVolNat || 0; ytdVolEq += s.ytdVolEq || 0;
      fyRS  += s.fyRS;  fyVolNat  += s.fyVolNat  || 0; fyVolEq  += s.fyVolEq  || 0;
    });
    const ytgRS = fyRS - ytdRS;
    const ytgVolNat = fyVolNat - ytdVolNat, ytgVolEq = fyVolEq - ytdVolEq;
    const ytdVol = converte ? ytdVolEq : ytdVolNat;
    const ytgVol = converte ? ytgVolEq : ytgVolNat;
    const fyVol  = converte ? fyVolEq  : fyVolNat;
    return {
      anoBase: seg.anoBase,
      ytdVol, ytdVolNat, ytdVolEq, ytdRS, ytdUnit: ytdVol > 0 ? ytdRS / ytdVol : 0,
      ytgVol, ytgVolNat, ytgVolEq, ytgRS, ytgUnit: ytgVol > 0 ? ytgRS / ytgVol : 0,
      fyVol,  fyVolNat,  fyVolEq,  fyRS,  fyUnit:  fyVol  > 0 ? fyRS  / fyVol  : 0,
    };
  });
}

// Rótulo de coluna — só mostra a safra quando há mais de um segmento (modo
// "Todas"), pra não poluir o cabeçalho no modo normal.
function _labelSegmento(base, seg, segmentos) {
  return segmentos.length > 1 ? `${base} ${seg.anoBase}/${seg.anoBase + 1 - 2000}` : base;
}

// ── Linha "Saldo" (cadência de referência do contrato) ────────
// Mesma janela de distribuir_saldo_projetado (core/views/projecoes.py): do mês
// SEGUINTE ao atual (inclusive) até data_fim do contrato, ou 6 meses a partir
// do mês seguinte se já vencido. Nunca distribui no mês corrente. Portado
// para JS para exibir a evolução sem gravar nada.
function _mesesIntervalo(anoIni, mesIni, anoFim, mesFim) {
  const out = [];
  let m = mesIni, a = anoIni;
  while (a < anoFim || (a === anoFim && m <= mesFim)) {
    out.push([m, a]);
    m += 1;
    if (m > 12) { m = 1; a += 1; }
  }
  return out;
}
function _mesMaisN(ano, mes, n) {
  const total = ano * 12 + (mes - 1) + n;
  return [total % 12 + 1, Math.floor(total / 12)];
}

// Cadência constante = saldoLinha ÷ nº de meses da janela; TODO mês dentro da
// janela mostra esse mesmo valor constante (não uma reta decrescente); fora
// da janela (antes ou depois), 0. Não desconta o que está digitado em
// "Volume" — é só a cadência de referência, repetida. Nunca inclui o mês
// corrente — começa sempre no mês seguinte, a não ser que o contrato ainda
// não tenha começado (data_inicio no futuro), caso em que a janela só
// começa no mês de início — não faz sentido cadência antes do contrato existir.
function _saldoMensal(saldoLinha, dataInicioContratoISO, dataFimContratoISO, mesesFY) {
  if (!saldoLinha || saldoLinha <= 0 || !dataFimContratoISO) return mesesFY.map(() => 0);
  const hoje = new Date();
  const anoAtual = hoje.getFullYear(), mesAtual = hoje.getMonth() + 1;
  const [anoFimC, mesFimC] = dataFimContratoISO.split('-').map(Number);
  const vencido = (anoFimC < anoAtual) || (anoFimC === anoAtual && mesFimC < mesAtual);
  const [mesSeguinte, anoSeguinte] = _mesMaisN(anoAtual, mesAtual, 1);
  const [fimMes, fimAno] = vencido ? _mesMaisN(anoSeguinte, mesSeguinte, 5) : [mesFimC, anoFimC];
  let inicioMes = mesSeguinte, inicioAno = anoSeguinte;
  if (!vencido && dataInicioContratoISO) {
    const [anoIniC, mesIniC] = dataInicioContratoISO.split('-').map(Number);
    if (anoIniC > anoSeguinte || (anoIniC === anoSeguinte && mesIniC > mesSeguinte)) {
      inicioMes = mesIniC; inicioAno = anoIniC;
    }
  }
  const janela = _mesesIntervalo(inicioAno, inicioMes, fimAno, fimMes);
  if (!janela.length) return mesesFY.map(() => 0);
  const cadencia = saldoLinha / janela.length;
  const janelaSet = new Set(janela.map(([m, a]) => `${m}-${a}`));
  return mesesFY.map(([m, a]) => janelaSet.has(`${m}-${a}`) ? cadencia : 0);
}

// Cadência é um valor constante repetido — comportamento de fluxo, igual a
// Volume: YTD/FY somam os meses do segmento (YTD até idxAtual, FY o
// segmento inteiro); YTG = FY − YTD (sempre derivado).
function _calcSegmentosSaldo(valores, segmentos, idxAtual) {
  return segmentos.map(seg => {
    let ytd = 0, fy = 0;
    for (let i = seg.inicio; i <= seg.fim; i++) {
      const v = valores[i] || 0;
      fy += v;
      if (i <= idxAtual) ytd += v;
    }
    return { ytd, ytg: fy - ytd, fy };
  });
}

// ── Totais do material ────────────────────────────────────────────────────────
function _calcMatTotais(pedidos, mesesFY, segmentos, idxAtual, fator = 1.0, unidadeMedida) {
  // `converte` governa só o que a LINHA do material EXIBE: em "Eq. Eucalipto"
  // ela mostra volume × fator e R$ ÷ volume convertido. O retorno leva sempre
  // as duas séries de volume (`vols` nativa e `volsEq`) e o R$ cru, que é o
  // que grupo/filial/TOTAL GERAL somam — por isso mudar a exibição da linha
  // não move consolidado nenhum (ver o bloco de conversão no topo).
  const vols = new Array(mesesFY.length).fill(0);
  const volsEq = new Array(mesesFY.length).fill(0);
  const rsArr = new Array(mesesFY.length).fill(0);
  const entregueZcp015Mensal = new Array(mesesFY.length).fill(0);
  const fech = new Array(mesesFY.length).fill(0);
  const fechEq = new Array(mesesFY.length).fill(0);
  // Volume efetivo de _volEfetivo (só mês fechado usa o realizado) — e o R$ é
  // recalculado sobre esse mesmo volume, não sobre total_net_rs/volume_m3 puro
  // do backend, pra "nets[i] = rsArr[i]/vols[i]" nunca descasar numerador e
  // denominador.
  pedidos.forEach(p => p.meses.forEach((md, i) => {
    const [mes, ano] = mesesFY[i];
    const rawVol = _volEfetivo(md, mes, ano);
    const custoUnitNet = _unitNetMes(md);
    const rsBruto = rawVol * (md.custo_unit_bruto_exib || 0) + (md.valor_mes_bruto_exib || 0);
    const rs = _pv(rsBruto, rawVol * custoUnitNet + (md.valor_mes_net || 0));
    vols[i] += rawVol; volsEq[i] += rawVol * fator; rsArr[i] += rs;
    entregueZcp015Mensal[i] += (md.entregue_zcp015 || 0);
    // "Projeção de fechamento" (só acompanhamento): soma do digitado.
    const f = md.projecao_fechamento || 0;
    fech[i] += f; fechEq[i] += f * fator;
  }));

  // Unitário exibido = montante ÷ volume exibido, então `unitário × volume`
  // reproduz o R$ da linha nos dois modos. `unidadeMedida` chega só para o
  // rótulo; não decide direção de fator nenhuma.
  const converte = _modoVol === 'eq';
  const volsExib = converte ? volsEq : vols;
  const nets = mesesFY.map((_, i) => volsExib[i] > 0 ? rsArr[i] / volsExib[i] : 0);
  const segCalc = _calcSegmentos(vols, rsArr, volsEq, segmentos, idxAtual, converte);

  // Qtde Ctr/Entregue/Saldo/Vigência são valores por CONTRATO, não por pedido —
  // deduplicar por numero_contrato antes de somar, senão um contrato com vários
  // PedidoFilho neste material/filial seria contado múltiplas vezes.
  let qtdeCtr = 0, entregue = 0, dataIni = null, dataFim = null;
  let antecipacao = 0, compensado = 0;
  // Saldo somado JÁ zerado por contrato (nunca "soma bruta e zera só no
  // final") — contrato com entregue > qtde_ctr não pode abater o saldo de
  // outro contrato diferente (mesma correção do export_projecoes.py).
  let saldoSum = 0;
  // Saldo Projetado — mesma regra do dedup do TOTAL GERAL (contratosGerais):
  // saldo do contrato já descontando o volume projetado nos meses futuros.
  let saldoProjetadoSum = 0;
  const contratosVistos = new Set();
  pedidos.forEach(p => {
    const chave = p.numero_contrato || `${p.fornecedor_bp}_sem_contrato`;
    if (contratosVistos.has(chave)) return;
    contratosVistos.add(chave);
    const qtdeCtrC = p.quantidade_contrato || 0;
    const entregueC = p.numero_contrato ? (_entreguePorContrato[p.numero_contrato] || 0) : 0;
    qtdeCtr  += qtdeCtrC;
    entregue += entregueC;
    const saldoC = Math.max(0, qtdeCtrC - entregueC);
    saldoSum += saldoC;
    // Clamp por contrato ANTES de somar (ver contratosGerais acima): agregado
    // é "quanto ainda dá para projetar", não a soma algébrica dos excessos.
    saldoProjetadoSum += Math.max(0, saldoC - _qtdeProjecaoContrato(p, mesesFY));
    if (p.data_inicio_contrato && (!dataIni || p.data_inicio_contrato < dataIni)) dataIni = p.data_inicio_contrato;
    if (p.data_fim_contrato && (!dataFim || p.data_fim_contrato > dataFim)) dataFim = p.data_fim_contrato;
    antecipacao += p.valor_antecipacao_financeira || 0;
    compensado  += p.valor_compensado || 0;
  });

  // Linha "Saldo": para cada contrato distinto neste material/filial, divide
  // o saldo do contrato igualmente entre TODOS os seus pedidos filhos na
  // grade (mesma regra de distribuir_saldo_projetado) e soma a evolução
  // mensal teórica só da fração correspondente aos pedidos DESTE bucket.
  const gruposContrato = new Map();
  pedidos.forEach(p => {
    const chave = p.numero_contrato || `${p.fornecedor_bp}_sem_contrato`;
    if (!gruposContrato.has(chave)) gruposContrato.set(chave, []);
    gruposContrato.get(chave).push(p);
  });
  const saldoMensal = new Array(mesesFY.length).fill(0);
  // Total "real" da Saldo deste bucket — soma de saldoLinhaC
  // SEM o corte do período exibido (diferente de somar saldoMensal, que fica
  // truncado quando a vigência do contrato passa do último mês exibido).
  let totalCadencia = 0;
  gruposContrato.forEach(grupoPedidos => {
    const ref = grupoPedidos[0];
    if (!ref.numero_contrato) return;
    const saldoContratoC = Math.max(0, (ref.quantidade_contrato || 0) - (_entreguePorContrato[ref.numero_contrato] || 0));
    const nPedidosLinha = grupoPedidos.length;
    const nPedidosContrato = _pedidosPorContratoGlobal.get(ref.numero_contrato) || nPedidosLinha;
    const saldoLinhaC = saldoContratoC * nPedidosLinha / nPedidosContrato;
    totalCadencia += saldoLinhaC;
    _saldoMensal(saldoLinhaC, ref.data_inicio_contrato, ref.data_fim_contrato, mesesFY).forEach((v, i) => { saldoMensal[i] += v; });
  });

  // Saldo, Entregue ZCP015 e Qtde Ctr/Entregue/Saldo são VOLUMES e seguem a
  // linha de Volume do nível. As três versões viajam juntas: a nativa e a `eq`
  // (que os níveis de cima somam) e o bloco `exib`, já escolhido pelo modo —
  // que é só o que a linha do material renderiza.
  const _eq = v => v * fator;
  const eq = {
    saldoMensal: saldoMensal.map(_eq),
    entregueZcp015Mensal: entregueZcp015Mensal.map(_eq),
    totalCadencia: _eq(totalCadencia),
    qtdeCtr: _eq(qtdeCtr), entregue: _eq(entregue),
    saldo: _eq(saldoSum), saldoProjetado: _eq(saldoProjetadoSum),
  };
  const nat = {
    saldoMensal, entregueZcp015Mensal, totalCadencia,
    qtdeCtr, entregue, saldo: saldoSum, saldoProjetado: saldoProjetadoSum,
  };
  const exib = converte ? eq : nat;
  return {
    vols, volsEq, volsExib, nets, rsArr, segCalc, saldoMensal, totalCadencia,
    entregueZcp015Mensal,
    segCalcSaldo: _calcSegmentosSaldo(exib.saldoMensal, segmentos, idxAtual),
    segCalcEntregueZcp015: _calcSegmentosSaldo(exib.entregueZcp015Mensal, segmentos, idxAtual),
    qtdeCtr, entregue, saldo: saldoSum, dataIni, dataFim,
    saldoProjetado: saldoProjetadoSum,
    antecipacao, compensado, saldoAntecipacao: antecipacao - compensado,
    eq, exib,
    fech, fechEq,
  };
}

// Linha "Projeção de fechamento" dos subtotais (material, grupo, filial, total
// geral): soma do que foi digitado nas linhas dos contratos. Só acompanhamento,
// como a do contrato — não entra em conta nenhuma.
function _renderFechamentoRow(unidLabel, mesesFY, vals, segmentos, idxAtual, opts) {
  const { bg, bgFy, color } = opts;
  const segs = _calcSegmentosSaldo(vals, segmentos, idxAtual);
  const n = v => v > 0 ? fmtVol(v) : '—';
  return `<tr style="background:${bg}">
    <td style="${TD_LABEL};font-weight:600;padding:5px 10px;font-size:11px;color:${color};background:${bg}" title="Soma da Projeção de fechamento digitada nos contratos. Só acompanhamento.">Projeção de fechamento${unidLabel ? ` <span style="font-size:9px;color:${color}">${unidLabel}</span>` : ''}</td>
    ${mesesFY.map((_, i) => `
    <td style="${TD};background:${bg};text-align:right"><span style="font-size:11px;color:${color}">${n(vals[i])}</span></td>`).join('')}
    ${segs.map(seg => `
    <td style="${TD};background:${bg};text-align:right"><span style="font-size:11px;color:${color}">${n(seg.ytd)}</span></td>
    <td style="${TD};background:${bg};text-align:right"><span style="font-size:11px;color:${color}">${n(seg.ytg)}</span></td>
    <td style="${TD};background:${bgFy};text-align:right"><span style="font-size:11px;color:${color};font-weight:600">${n(seg.fy)}</span></td>`).join('')}
    <td style="${TD};background:${bg}"></td>
  </tr>`;
}

// ── Qtde já projetada (meses futuros) por pedido / contrato ───────────────────
// "Futuro" = mês atual em diante, mesmo corte usado no resto da tela (_isAnterior).
function _mesEhFuturo(mes, ano) {
  const d = new Date();
  return new Date(ano, mes - 1) >= new Date(d.getFullYear(), d.getMonth());
}

// Soma bruta dos meses futuros DESTE pedido, lendo o valor já digitado (ainda não
// salvo) na tela quando houver, senão o último volume_m3 carregado do servidor.
// Parcela desta LINHA dentro da projeção futura do contrato, nas duas versões
// que _qtdeProjecaoContrato precisa: `baseline` (o que o servidor mandou) e
// `bruto` (o que está digitado agora, ainda não salvo).
//
// As duas são calculadas sobre o MESMO conjunto de pedidos, e é isso que as faz
// se cancelarem exatamente quando nada foi digitado — a propriedade de que
// depende o Saldo á Projetar ser sempre do CONTRATO INTEIRO, e não da filial.
//
// O conjunto é o que o input do DOM representa, e por isso é decidido pela
// EXISTÊNCIA do input, nunca por p.pidsGrupo: numa linha consolidada o input
// carrega a SOMA do grupo (ver _consolidarGrupo e window._grupoMap), então a
// baseline tem de somar o grupo inteiro. Sem input — acordeão fechado, ou um `p`
// que não é o representante do grupo — o conjunto é só o próprio pedido, e somar
// o grupo ali criaria o descasamento no sentido oposto.
//
// Antes disto as duas somas eram funções separadas, cada uma decidindo o escopo
// por conta própria; quem passava um pedido REAL de uma linha consolidada
// (_recalcFornTotais e os dois agregados) subtraía a parcela de um pedido e
// somava a do grupo, inflando a projeção e deflacionando o saldo.
function _parcelaPropria(p, mesesFY) {
  const pidsGrupo = window._grupoMap?.[p.pedido_filho_id];
  let baseline = 0, bruto = 0;
  mesesFY.forEach(([mes, ano], i) => {
    if (!_mesEhFuturo(mes, ano)) return;
    const inp = document.querySelector(
      `.proj-inp[data-pid="${p.pedido_filho_id}"][data-tipo="VOLUME"][data-mes="${mes}"][data-ano="${ano}"]`);
    if (inp) {
      // O input existe: ele fala pelo grupo que esta linha representa, então a
      // baseline soma esse mesmo grupo.
      baseline += (pidsGrupo || [p.pedido_filho_id]).reduce(
        (s, pid) => s + (_volFuturoServidor(pid, i) ?? 0), 0);
      bruto += _volBruto(p, parseFloat(inp.value.replace(/\./g, '').replace(',', '.')) || 0);
    } else {
      const v = p.meses[i]?.volume_m3 || 0;
      baseline += v;
      bruto    += v;
    }
  });
  return { baseline, bruto };
}

// Volume projetado que o SERVIDOR mandou para um pedido real, no índice `i` de
// mesesFY. Lê de _data.hierarquia (a fonte não-consolidada), porque o `p` que
// chega em _parcelaPropria pode ser o nó consolidado e não conhece os irmãos.
function _volFuturoServidor(pid, i) {
  const p = _getPedido(String(pid));
  return p ? (p.meses[i]?.volume_m3 || 0) : 0;
}

// Qtde projetada do CONTRATO inteiro (todas as filiais), ao vivo: baseline do
// servidor − parcela original desta linha + parcela ao vivo (com o que está
// digitado agora, ainda não salvo). Ver _parcelaPropria.
function _qtdeProjecaoContrato(p, mesesFY) {
  if (!p.numero_contrato) return 0;
  const baseline = _projecaoFuturaPorContrato[p.numero_contrato] || 0;
  const propria = _parcelaPropria(p, mesesFY);
  return Math.max(0, baseline - propria.baseline + propria.bruto);
}

// ── Linhas do fornecedor ──────────────────────────────────────────────────────
function renderPedidoRows(p, mesesFY, segmentos, idxAtual) {
  const pid = p.pedido_filho_id;
  const editElems = p.elementos.filter(e => ELEMS_EDIT.includes(e));

  const _fVol = v => _volExibir(p, v);
  const _mesAtualStart = (() => { const d = new Date(); return new Date(d.getFullYear(), d.getMonth()); })();
  const _isAnterior = (mes, ano) => new Date(ano, mes - 1) < _mesAtualStart;
  // Volume efetivo de _volEfetivo (só mês fechado usa o realizado) — e o R$
  // (bruto/net) é recalculado sobre esse mesmo volume, não sobre
  // total_net_rs/volume_m3 puro do backend, pra aggVol e aggNet nunca
  // descasarem entre si nem contra o card totalizador (mesma regra de lá).
  const _efetivoMes = (m, mes, ano) => {
    const vol = _volEfetivo(m, mes, ano);
    const custoUnitNet = _unitNetMes(m);
    return {
      vol,
      rsBruto: vol * (m.custo_unit_bruto_exib || 0) + (m.valor_mes_bruto_exib || 0),
      rsNet:   vol * custoUnitNet + (m.valor_mes_net || 0),
    };
  };

  // Cada agg* devolve um ARRAY, um item {ytd,ytg,fy} por segmento (1 no modo
  // normal, 2 no modo "Todas") — YTG sempre derivado (fy − ytd) a partir de
  // somas cruas, nunca por subtração de duas médias já calculadas.
  const aggVol = () => segmentos.map(seg => {
    let ytd = 0, fy = 0;
    for (let i = seg.inicio; i <= seg.fim; i++) {
      const [mes, ano] = mesesFY[i];
      const v = _fVol(_efetivoMes(p.meses[i], mes, ano).vol);
      if (i <= idxAtual) ytd += v;
      fy += v;
    }
    return { ytd, ytg: fy - ytd, fy };
  });
  // Custo unitário do elemento por recorte — média PONDERADA pelo volume do
  // mês (na base exibida) e YTG derivado de FY − YTD, como todo o resto da tela
  // e como Gestão de Custos (analises.js::_agregarMontantes, campo `elem`).
  //
  // Antes era média ARITMÉTICA dos meses com valor > 0, com o YTG somado à
  // parte. Um mês de 100 m³ pesava igual a um de 40.000, e as três colunas do
  // elemento não somavam a linha "Total" da própria tela — nem batiam com a
  // tabela de elementos de Gestão de Custos.
  const aggElem = elem => {
    // Elemento travado ao realizado (Fechar Mês) — decide sempre por
    // fechado_elementos, nunca por "mês passado"/data (ver _pvElem).
    const getVal = m => {
      const raw      = m.custos?.[elem] || 0;
      // _unit: aqui o número é sempre preço por m³, e num elemento com montante
      // o congelamento vale para o montante, não para ele (ver a linha de Frete).
      const isLocked = (m.fechado_elementos_unit ?? m.fechado_elementos ?? []).includes(elem);
      return _custoExibir(p, _pvElem(p, elem, raw, isLocked));
    };
    return segmentos.map(seg => {
      let ytdMont = 0, ytdVol = 0, fyMont = 0, fyVol = 0;
      for (let i = seg.inicio; i <= seg.fim; i++) {
        const [mes, ano] = mesesFY[i];
        const v = _fVol(_efetivoMes(p.meses[i], mes, ano).vol);
        if (!v) continue;
        const mont = getVal(p.meses[i]) * v;
        fyMont += mont; fyVol += v;
        if (i <= idxAtual) { ytdMont += mont; ytdVol += v; }
      }
      const ytgMont = fyMont - ytdMont, ytgVol = fyVol - ytdVol;
      return {
        ytd: ytdVol > 0 ? ytdMont / ytdVol : 0,
        ytg: ytgVol > 0 ? ytgMont / ytgVol : 0,
        fy:  fyVol  > 0 ? fyMont  / fyVol  : 0,
      };
    });
  };
  const aggNet = () => {
    return segmentos.map(seg => {
      let yv = 0, fv = 0, yr = 0, fr = 0, yrB = 0, frB = 0;
      for (let i = seg.inicio; i <= seg.fim; i++) {
        const [mes, ano] = mesesFY[i];
        const { vol: vBruto, rsBruto: rsB, rsNet: rs } = _efetivoMes(p.meses[i], mes, ano);
        const v = _fVol(vBruto);
        if (i <= idxAtual) { yv += v; yr += rs; yrB += rsB; }
        fv += v; fr += rs; frB += rsB;
      }
      const yrExib = _pv(yrB, yr), frExib = _pv(frB, fr);
      const gv = fv - yv, grExib = frExib - yrExib;
      // Montante ÷ volume EXIBIDO (o mesmo de aggVol, convertido em
      // "Eq. Eucalipto"), então unitário × volume = R$ nos dois modos. O R$
      // nunca converte — ver o bloco de conversão no topo do arquivo.
      return {
        yu: yv > 0 ? yrExib / yv : 0, yr: yrExib,
        gu: gv > 0 ? grExib / gv : 0, gr: grExib,
        fu: fv > 0 ? frExib / fv : 0, fr: frExib,
      };
    });
  };

  // Markup padrão das 3 colunas (YTD/YTG/FY) usado por Material/Frete/Colheita
  // etc. — todas com o mesmo estilo (cinza, bg2/blue-light).
  const _aggTds = aggArr => aggArr.map(seg => `
    <td style="${TD};background:var(--bg2);text-align:right;font-size:11px;color:var(--text3)">${seg.ytd > 0 ? fmtDec(seg.ytd) : '—'}</td>
    <td style="${TD};background:var(--bg2);text-align:right;font-size:11px;color:var(--text3)">${seg.ytg > 0 ? fmtDec(seg.ytg) : '—'}</td>
    <td style="${TD};background:var(--blue-light);text-align:right;font-size:11px;color:var(--text3)">${seg.fy > 0 ? fmtDec(seg.fy) : '—'}</td>`).join('');

  const va = aggVol(), net = aggNet();

  const encerrado = p.status_contrato === 'ENCERRADO';
  const lastVolIdx = encerrado
    ? p.meses.reduce((last, m, i) => (m.volume_m3 || 0) > 0 ? i : last, -1)
    : Infinity;

  // Qtde do contrato x entregue (ZCP015, somando TODOS os pedidos filhos do
  // contrato em TODAS as filiais — não só os desta linha/filial) x saldo.
  const qtdeContrato = _fVol(p.quantidade_contrato || 0);
  const qtdeEntregue = _fVol(p.numero_contrato ? (_entreguePorContrato[p.numero_contrato] || 0) : 0);
  const saldoContrato = Math.max(0, qtdeContrato - qtdeEntregue);
  // Saldo Projetado = saldo do contrato já descontando o que está projetado
  // (meses futuros) na grade — recalcula ao vivo conforme o usuário edita
  // volume (ver _recalcFornTotais).
  //
  // SEM Math.max(0, ...) aqui, de propósito: projetar além do saldo é um erro
  // operacional real e comum, e o clamp o escondia — o campo ficava preso em 0
  // e parecia travado, sem dizer QUANTO havia de excesso nem quanto era
  // preciso remover para voltar ao limite do contrato. Nos AGREGADOS (filial,
  // material, TOTAL GERAL) o clamp continua: lá a soma responde "quanto ainda
  // dá para projetar", e um contrato estourado não pode comer o saldo real de
  // outro.
  const qtdeProjecao = _fVol(_qtdeProjecaoContrato(p, mesesFY));
  const saldoProjetado = saldoContrato - qtdeProjecao;

  const valorAntecipacao = p.valor_antecipacao_financeira || 0;

  const resumoContratoCols = (qtdeContrato || valorAntecipacao) ? _resumoCols([
    { label: 'Dt. Início',      value: _fmtMesAno(p.data_inicio_contrato) },
    { label: 'Dt. Fim',         value: _fmtMesAno(p.data_fim_contrato) },
    { label: 'Qtde. Ctr',       value: fmtVol(qtdeContrato) },
    { label: 'Qtde. Entregue',  value: fmtVol(qtdeEntregue) },
    { label: 'Saldo',           value: fmtVol(saldoContrato) },
    { label: 'Saldo á Projetar',
      value: `<span id="saldo-proj-${pid}">${_fmtSaldoProjetar(saldoProjetado, p.projecao_em_revisao)}</span>` },
  ], 'var(--text2)', 'var(--text)') : '';

  const fornNcols = mesesFY.length + 3 * segmentos.length + 2;
  const fornRow = `<tr data-fornrow="${pid}">
    <td style="${TD_LABEL};padding:4px 10px;font-size:13px;background:var(--bg);border-bottom:1px solid var(--border)">
      <div style="display:flex;flex-direction:column;gap:1px">
        <div style="display:flex;align-items:center;gap:6px">
          ${encerrado ? '<span class="badge" style="background:var(--red-light);color:var(--badge-red-text);border:0.5px solid var(--red);font-size:11px">Encerrado</span>' : ''}
          ${p.status_contrato === 'A_INICIAR' ? '<span class="badge" style="background:var(--amber-light);color:var(--badge-amber-text);border:0.5px solid var(--amber);font-size:11px">A iniciar</span>' : ''}
          ${p.status_contrato === 'SUSPENSO' ? '<span class="badge" style="background:var(--badge-purple-bg);color:var(--badge-purple-text);border:0.5px solid var(--badge-purple-text);font-size:11px">Suspenso</span>' : ''}
          ${_visaoCompacta ? `<button type="button" data-readonly-ok onclick="window._abrirPedidoProj(${pid})"
              title="${_pedidosAbertos.has(pid) ? 'Esconder' : 'Mostrar'} as linhas de custo deste pedido"
              style="border:none;background:none;cursor:pointer;padding:0 2px;color:var(--text3);font-size:12px">${_pedidosAbertos.has(pid) ? '▾' : '▸'}</button>` : ''}
          <strong>${esc(p.fornecedor_nome)}</strong>
          ${p.fazenda ? `<span style="font-size:13px;color:var(--text2)">/ ${esc(p.fazenda)}</span>` : ''}
          <span style="color:var(--text3);font-size:12px">BP ${esc(p.fornecedor_bp)}</span>
          ${p.numero_contrato ? `<span class="badge badge-gray" style="font-size:11px;font-family:var(--font-mono)">Ctr ${esc(p.numero_contrato)}</span>` : ''}
          ${p.numero_jur ? `<span class="badge badge-blue" style="font-size:11px">${esc(p.numero_jur)}</span>` : ''}
          ${_seloCustoACadastrar(p.custos_a_cadastrar, 11)}
          ${p.modalidade_transporte ? `<span class="badge" style="font-size:11px;background:${p.modalidade_transporte === 'FOB' ? 'var(--green-light)' : 'var(--blue-light)'};color:${p.modalidade_transporte === 'FOB' ? 'var(--badge-green-text)' : 'var(--badge-blue-text)'};border:0.5px solid ${p.modalidade_transporte === 'FOB' ? '#D8EFC0' : '#B8E3D8'}">${esc(p.modalidade_transporte)}</span>` : ''}
          <span id="status-${pid}" style="font-size:12px;color:var(--green)"></span>
        </div>
        ${resumoContratoCols}
      </div>
    </td>
    <td colspan="${fornNcols - 1}" style="background:var(--bg);border-bottom:1px solid var(--border)">
      <div style="display:flex;align-items:center;justify-content:flex-end;gap:5px">
        ${p.modalidade_transporte === 'FOB' ? `
          <button class="btn btn-sm"
            onclick='window._abrirFretePedido(${p.contrato_id},${JSON.stringify(p.filial)},${JSON.stringify(p.fornecedor_nome)},${JSON.stringify(p.fazenda||"")})'
            style="font-size:10px;color:var(--badge-blue-text);border-color:var(--blue-mid)">
            ⇌ Tarifas de Frete
          </button>` : ''}
        <button class="btn btn-sm" onclick="window._remover(${pid})"
          style="font-size:10px;color:var(--red);border-color:var(--red)">
          ✕ Remover
        </button>
      </div>
    </td>
  </tr>`;

  const unidLabel = _modoVol === 'eq' ? 'm³ eq.' : esc(p.unidade_medida);

  // Linha "Saldo": cadência de referência (constante = saldo do
  // contrato ÷ meses da janela) — mesma regra de distribuir_saldo_projetado,
  // com o saldo do contrato dividido igualmente entre seus pedidos filhos na
  // grade. Não desconta o que está digitado em "Volume".
  const nPedidosLinha = (p.pidsGrupo || [pid]).length;
  const nPedidosContrato = (p.numero_contrato && _pedidosPorContratoGlobal.get(p.numero_contrato)) || nPedidosLinha;
  const saldoLinha = saldoContrato * nPedidosLinha / nPedidosContrato;
  const valoresSaldo = _saldoMensal(saldoLinha, p.data_inicio_contrato, p.data_fim_contrato, mesesFY);
  const segSaldo = _calcSegmentosSaldo(valoresSaldo, segmentos, idxAtual);
  const saldoRow = `<tr style="background:rgba(124,58,237,0.05)">
    <td style="${TD_LABEL}">Saldo — Total: <b>${fmtVol(saldoLinha)}</b>
      <br><span style="font-size:9px;color:var(--text3)">${unidLabel}</span></td>
    ${mesesFY.map((_, i) => `
    <td style="${TD};text-align:right"><span style="font-size:11px;color:var(--text3)">${fmtVol(valoresSaldo[i])}</span></td>`).join('')}
    ${segSaldo.map(seg => `
    <td style="${TD};background:var(--bg2);text-align:right"><span style="font-size:11px">${fmtVol(seg.ytd)}</span></td>
    <td style="${TD};background:var(--bg2);text-align:right"><span style="font-size:11px;color:var(--text2)">${fmtVol(seg.ytg)}</span></td>
    <td style="${TD};background:var(--blue-light);text-align:right"><span style="font-size:11px;color:var(--badge-blue-text);font-weight:500">${fmtVol(seg.fy)}</span></td>`).join('')}
    <td style="${TD}"></td>
  </tr>`;

  // Linha "Entregue (ZCP015)": volume efetivamente recebido (romaneio de
  // entrada) por mês, específico deste destino/pedido filho — distinto do
  // badge "Entregue" acima, que é o total do contrato em todas as filiais.
  const valoresEntregueZcp015 = mesesFY.map((_, i) => _fVol(p.meses[i]?.entregue_zcp015 || 0));
  const segEntregueZcp015 = _calcSegmentosSaldo(valoresEntregueZcp015, segmentos, idxAtual);
  const entregueZcp015Row = `<tr style="background:rgba(5,150,105,0.05)">
    <td style="${TD_LABEL}">Entregue (ZCP015)
      <br><span style="font-size:9px;color:var(--text3)">${unidLabel}</span></td>
    ${mesesFY.map((_, i) => `
    <td style="${TD};text-align:right"><span style="font-size:11px;color:var(--badge-green-text)">${fmtVol(valoresEntregueZcp015[i])}</span></td>`).join('')}
    ${segEntregueZcp015.map(seg => `
    <td style="${TD};background:var(--bg2);text-align:right"><span style="font-size:11px;color:var(--badge-green-text)">${fmtVol(seg.ytd)}</span></td>
    <td style="${TD};background:var(--bg2);text-align:right"><span style="font-size:11px;color:var(--badge-green-text)">${fmtVol(seg.ytg)}</span></td>
    <td style="${TD};background:var(--blue-light);text-align:right"><span style="font-size:11px;color:var(--badge-green-text);font-weight:500">${fmtVol(seg.fy)}</span></td>`).join('')}
    <td style="${TD}"></td>
  </tr>`;

  const volCells = mesesFY.map(([mes, ano], i) => {
    const v = p.meses[i]?.volume_m3 || 0, r = p.meses[i]?.vol_real;
    // Texto renderizado, repetido em data-orig: é com ele que _salvar decide
    // se houve edição de verdade (ver a guarda lá).
    const volTxt = v ? fmtNum(_fVol(v)) : '';
    const bloqueado = encerrado && i > lastVolIdx;
    const bgF = p.meses[i]?.fechado ? 'background:rgba(74,107,27,0.09);' : '';
    const cadenciaAlerta = p.meses[i]?.cadencia_alerta;
    const cadenciaTitle = cadenciaAlerta
      ? `title="Volume (${fmtVol(_fVol(v))}) desvia mais de 20% da cadência mensal contratada (${fmtVol(_fVol(p.cadencia_mensal_m3))} ${unidLabel})"`
      : '';
    const bgCadencia = cadenciaAlerta ? 'background:var(--amber-light);' : '';
    if (bloqueado)
      return `<td style="${TD};background:var(--bg2);${bgF}opacity:0.45" title="Contrato encerrado"></td>`;
    // Só o FECHAMENTO trava, e sem depender da data: mês fechado é imutável até
    // ser reaberto (o backend recusa a gravação com 409), e mês vencido ainda
    // aberto é projeção, que se edita normalmente. Condicionar a `isPast`
    // deixava passar a edição de um mês corrente/futuro que estivesse fechado.
    if (p.meses[i]?.fechado) {
      // O input mostra o VOLUME PROJETADO (volume_m3) e o realizado do KOB1 vai
      // no número verde abaixo — mesma composição da célula de mês futuro.
      //
      // Antes o input mostrava `vol_real ?? volume_m3`, e isso fazia a edição de
      // mês passado não fechado parecer perdida: o valor era gravado no banco e
      // o re-render exibia o realizado de novo por cima. Medido em ago/2026 na
      // filial 1002, onde 36 pedidos têm realizado: salvar 777 gravava 777 e a
      // célula voltava a mostrar 106. Pior, dar blur sem mexer sobrescrevia a
      // projeção com o realizado em silêncio.
      const realTipAttrs = (() => {
        const itens = (p.meses[i]?.realPorPedido
          || [{ numero_pedido: p.numerosPedido?.[0] || p.numero_pedido, vol_real: r }])
          .map(it => ({ numero_pedido: it.numero_pedido, vol_real: it.vol_real != null ? _fVol(it.vol_real) : null }));
        const json = JSON.stringify(itens).replace(/"/g, '&quot;');
        return `data-real="${json}"
          onmouseenter="window._realTipShow(event,JSON.parse(this.dataset.real))"
          onmousemove="window._freteTipMove(event)" onmouseleave="window._freteTipHide()"`;
      })();
      return `<td style="${TD};background:${cadenciaAlerta ? 'var(--amber-light)' : 'var(--bg2)'};${bgF}position:relative" ${cadenciaTitle} ${realTipAttrs}>
          <input type="text" class="proj-inp" inputmode="numeric"
            data-pid="${pid}" data-tipo="VOLUME" data-mes="${mes}" data-ano="${ano}"
            value="${volTxt}" data-orig="${volTxt}" placeholder="0" style="${INP};color:var(--text2);cursor:not-allowed"
            disabled />
          ${cadenciaAlerta ? `<span style="position:absolute;top:2px;left:3px;font-size:10px;color:var(--badge-amber-text)">⚠</span>` : ''}
          ${r != null ? `<div style="font-size:9px;color:var(--green);text-align:right">${fmtVol(_fVol(r))}</div>` : ''}
        </td>`;
    }
    return `<td style="${TD};${bgCadencia}${bgF}position:relative" ${cadenciaTitle}>
        <input type="text" class="proj-inp" inputmode="numeric"
          data-pid="${pid}" data-tipo="VOLUME" data-mes="${mes}" data-ano="${ano}"
          value="${volTxt}" data-orig="${volTxt}" placeholder="0" style="${INP}"
          oninput="window._debounce(this)"
          onblur="window._fmtVol(this)" />
        ${cadenciaAlerta ? `<span style="position:absolute;top:2px;left:3px;font-size:10px;color:var(--badge-amber-text)">⚠</span>` : ''}
        ${r != null ? `<div style="font-size:9px;color:var(--green);text-align:right">${fmtVol(_fVol(r))}</div>` : ''}
      </td>`;
  }).join('');

  const volRow = `<tr>
    <td style="${TD_LABEL}">Volume KOB1 | Planejado <span style="font-size:9px;color:var(--text3)">${unidLabel}</span></td>
    ${volCells}
    ${va.map((seg, si) => `
    <td id="forn-ytd-vol-${pid}-${si}" style="${TD};background:var(--bg2);text-align:right"><span style="font-size:11px">${fmtVol(seg.ytd)}</span></td>
    <td id="forn-ytg-vol-${pid}-${si}" style="${TD};background:var(--bg2);text-align:right"><span style="font-size:11px;color:var(--text2)">${fmtVol(seg.ytg)}</span></td>
    <td id="forn-fy-vol-${pid}-${si}"  style="${TD};background:var(--blue-light);text-align:right"><span style="font-size:11px;color:var(--badge-blue-text);font-weight:500">${fmtVol(seg.fy)}</span></td>`).join('')}
    <td style="${TD};text-align:center">
      <button class="btn btn-sm" style="padding:1px 5px;font-size:10px;color:var(--blue)"
        onclick="window._flat('${pid}','VOLUME',event)">→</button>
    </td>
  </tr>`;

  const eaMat = aggElem('MATERIAL');
  const materialRow = (() => {
    const cells = mesesFY.map(([mes, ano], i) => {
      const vol        = p.meses[i]?.volume_m3 || 0;
      const raw        = p.meses[i]?.custos?.MATERIAL || 0;
      const isLocked   = (p.meses[i]?.fechado_elementos || []).includes('MATERIAL');
      const vExib = _custoExibir(p, _pvElem(p, 'MATERIAL', raw, isLocked));
      const bgF = p.meses[i]?.fechado ? 'background:rgba(74,107,27,0.09);' : '';
      return `<td style="${TD};background:var(--bg2);${bgF}text-align:right">
        <span style="font-size:11px;color:var(--text2);opacity:${vol > 0 ? '1' : '0.35'}">${vExib > 0 ? fmtDec(vExib) : '—'}</span>
      </td>`;
    }).join('');
    return `<tr>
      <td style="${TD_LABEL}">${ELEM_LABEL.MATERIAL} <span style="font-size:9px;color:var(--text3)">R$/m³ ${_labelPreco()}</span></td>
      ${cells}
      ${_aggTds(eaMat)}
      <td style="${TD}"></td>
    </tr>`;
  })();

  // Linha de custo sem nenhum valor no FY (nem preço, nem R$ do mês) sai do
  // desenho, a não ser que o usuário peça para ver neste pedido. Material fica
  // sempre: é o custo central e a primeira linha que se procura.
  const temValor = elem => p.meses.some(m =>
    (m?.custos?.[elem] || 0) !== 0 || (m?.valores?.[elem] || 0) !== 0);
  const verZerados = _pedidosComZerados.has(pid);
  const zerados = [...p.elementos.filter(e => ELEMS_FRETE.includes(e)), ...editElems]
    .filter(e => !temValor(e));
  const visivel = elem => verZerados || !zerados.includes(elem);

  const freteElems = p.elementos.filter(e => ELEMS_FRETE.includes(e)).filter(visivel);
  const freteRows = freteElems.map(elem => {
    const ea = aggElem(elem);
    const _aliqFr = p.aliquota ?? ALIQUOTA;
    const cells = mesesFY.map(([mes, ano], i) => {
      const precoBruto = p.meses[i]?.custos?.[elem] || 0;
      // fechado_elementos_unit, não fechado_elementos: num mês aberto com frete
      // gravado em R$ cheio, o elemento está congelado pelo MONTANTE, mas este
      // R$/m³ é a tarifa vigente — bruta. Travá-lo aqui mostraria o bruto como
      // se fosse NET.
      const isLocked   = (p.meses[i]?.fechado_elementos_unit
                          ?? p.meses[i]?.fechado_elementos ?? []).includes(elem);
      const vExib = _custoExibir(p, _pvElem(p, elem, precoBruto, isLocked));
      const vol = p.meses[i]?.volume_m3 || 0;
      const semCadastro = elem === 'FRETE' && p.modalidade_transporte === 'FOB'
        && vol > 0 && p.meses[i]?.frete_sem_cadastro;
      const tarifasJson = JSON.stringify(p.meses[i]?.tarifas_frete || []).replace(/"/g, '&quot;');
      const bgF = p.meses[i]?.fechado ? 'background:rgba(74,107,27,0.09);' : '';
      const tipAttrs = `data-tarifas="${tarifasJson}" data-preco="${precoBruto}" data-aliq="${_aliqFr}"
        onmouseenter="window._freteTipShow(event,JSON.parse(this.dataset.tarifas),+this.dataset.preco,+this.dataset.aliq)"
        onmousemove="window._freteTipMove(event)" onmouseleave="window._freteTipHide()"`;
      if (semCadastro) {
        return `<td style="${TD};background:var(--amber-light);${bgF}text-align:right;cursor:default" ${tipAttrs}>
          <span style="font-size:11px;color:var(--badge-amber-text);font-weight:600">⚠ ${vExib > 0 ? fmtDec(vExib) : '—'}</span>
        </td>`;
      }
      return `<td style="${TD};background:var(--bg2);${bgF}text-align:right;cursor:default" ${tipAttrs}>
        <span style="font-size:11px;color:var(--text2);opacity:${vol > 0 ? '1' : '0.35'}">${vExib > 0 ? fmtDec(vExib) : '—'}</span>
      </td>`;
    }).join('');
    return `<tr title="Valor calculado pela Tabela de Frete — não editável">
      <td style="${TD_LABEL}">${ELEM_LABEL[elem]} <span style="font-size:9px;color:var(--text3)">R$/${unidLabel} ${_labelPreco()}</span></td>
      ${cells}
      ${_aggTds(ea)}
      <td style="${TD}"></td>
    </tr>`;
  }).join('');

  const elemRows = editElems.filter(visivel).map(elem => {
    const ea = aggElem(elem);
    const _aliqEl = p.aliquota ?? ALIQUOTA;
    const cells = mesesFY.map(([mes, ano], i) => {
      const v    = p.meses[i]?.custos?.[elem] || 0;
      const vol  = p.meses[i]?.volume_m3 || 0;
      const isPastElem = _isAnterior(mes, ano);
      const semVol    = vol === 0;
      const bloqueado = (encerrado && i > lastVolIdx) || semVol;
      const bgF = p.meses[i]?.fechado ? 'background:rgba(74,107,27,0.09);' : '';

      // Preço vindo do cadastro de Prestação de Serviço: a célula vira EXATAMENTE
      // a de Frete — um span, não um input, esmaecido quando não há volume no
      // planejado. Não é só estética: a tabela vence o PedidoCustoMensal em mês
      // aberto (ver projecoes.py::_custo_mes_pedido), então o que fosse digitado
      // aqui seria descartado sem aviso.
      //
      // Como em Material e Frete, o R$ do mês só existe com volume projetado —
      // o backend faz volume × unitário, então mês sem volume não projeta nada,
      // e o preço aparece apagado só como referência do que está cadastrado.
      //
      // Vale por MÊS: contrato sem prestação naquele mês continua editável.
      const daPrestacao = (p.meses[i]?.prestacao_elementos || []).includes(elem);
      if (daPrestacao && !p.meses[i]?.fechado) {
        const d = p.meses[i]?.prestacao_detalhe?.[elem];
        // Mais de um contrato de prestação no mês: o preço é a MÉDIA SIMPLES
        // deles (ver projecoes.py::_prestacao_map) — lista cada um no tooltip.
        const varios = (d?.contratos || []).length > 1;
        const tip = !d
          ? 'Preço vindo do cadastro de Prestação de Serviço — não editável'
          : (varios
              ? `${ELEM_LABEL[elem]}: média de ${d.contratos.length} contratos · R$ ${Number(d.preco).toFixed(2)}/m³\n`
                + d.contratos.map(k =>
                    `• ${k.prestador}${k.numero_contrato ? ' (' + k.numero_contrato + ')' : ''}`
                    + ` · R$ ${Number(k.preco).toFixed(2)}/m³ · ${k.data_inicio} a ${k.data_fim}`).join('\n')
                + '\n'
              : `${ELEM_LABEL[elem]} de ${d.prestador}${d.numero_contrato ? ' (' + d.numero_contrato + ')' : ''}`
                + ` · R$ ${Number(d.preco).toFixed(2)}/m³ · vigência ${d.data_inicio} a ${d.data_fim}`)
            + ' — cadastrado em Prestação de Serviço, não editável'
            + (semVol ? ' · sem volume planejado, não projeta R$ neste mês' : '');
        // Os DOIS toggles valem aqui, na mesma ordem da linha de Frete:
        // _pvElem resolve Bruto|NET e _custoExibir resolve un. nativa|m³ eq.
        // O valor da tabela é BRUTO (como qualquer cadastro), então em NET ele
        // neta — `isLocked` só seria verdadeiro num elemento congelado, que já
        // vem NET, e esse nem chega neste ramo (o backend não o marca como
        // vindo da tabela quando o congelado vence).
        const isLockedPS = (p.meses[i]?.fechado_elementos_unit
                            ?? p.meses[i]?.fechado_elementos ?? []).includes(elem);
        const vExib = _custoExibir(p, _pvElem(p, elem, v, isLockedPS));
        return `<td style="${TD};background:var(--bg2);${bgF}text-align:right;cursor:default" title="${esc(tip)}">
          <span style="font-size:11px;color:var(--text2);opacity:${semVol ? '0.35' : '1'}">${vExib > 0 ? fmtDec(vExib) : '—'}</span>
        </td>`;
      }

      // Só o FECHAMENTO trava, e sem depender da data: mês fechado é imutável
      // até ser reaberto — sem lápis, sem exceção por elemento (o backend
      // recusa com 409 de qualquer forma). Mês vencido ainda aberto é projeção
      // e se edita normalmente. Antes, o gatilho era o calendário, e isso
      // obrigava a destravar célula por célula um custo que ninguém fechou.
      if (p.meses[i]?.fechado) {
        const fechadoElems = p.meses[i]?.fechado_elementos || [];
        const isLocked     = fechadoElems.includes(elem);
        // Mês passado SEM volume: não existe preço por m³ que produza R$ (o
        // backend faz volume × unitário). A célula passa a editar o custo do
        // mês em R$ cheio — mesma célula, outra grandeza, marcada em itálico e
        // no title. R$ não converte por unidade, então não passa por
        // _custoExibir.
        const usaValor     = semVol;
        const vMont        = p.meses[i]?.valores?.[elem];
        const displayVal   = usaValor
          ? (vMont != null ? _pvElem(p, elem, vMont, isLocked) : null)
          : _custoExibir(p, _pvElem(p, elem, v, isLocked));
        const custoTxt     = displayVal ? displayVal.toFixed(2) : '';
        return `<td style="${TD};background:var(--bg2);${bgF}position:relative" class="past-cost-cell"
             title="Mês fechado — reabra o mês para editar${usaValor ? ` (custo em R$ cheio: ${ELEM_LABEL[elem]} do mês)` : ''}">
          <input type="number" disabled value="${custoTxt}" data-orig="${custoTxt}"
            placeholder="${usaValor ? 'R$ do mês' : '0.00'}"
            style="${INP};color:var(--text2);cursor:not-allowed${usaValor ? ';font-style:italic' : ''}"
            data-pid="${pid}" data-tipo="${elem}" data-mes="${mes}" data-ano="${ano}" data-aliq="${_aliqEl}"
            ${usaValor ? 'data-modo="VALOR"' : ''} />
        </td>`;
      }

      // Mês passado ABERTO e sem volume: não existe preço por m³ que produza R$
      // (o backend faz volume × unitário), então a célula edita o custo do mês
      // em R$ cheio — a mesma grandeza que o modo travado acima exibe, agora
      // direto. Sem este ramo a célula cairia no `bloqueado` por semVol e um
      // montante já gravado (PedidoCustoMensal.valor_total) sumiria da tela,
      // apesar de continuar somando no total do mês.
      if (isPastElem && semVol && !(encerrado && i > lastVolIdx)) {
        // Segue o toggle Bruto/NET como o resto da linha; o banco continua
        // guardando BRUTO e a volta é feita por _montInpParaBruto. Sem `min`:
        // montante de acerto/estorno é negativo com frequência.
        const vMont   = p.meses[i]?.valores?.[elem];
        const montTxt = _montInpTxt(p, elem, vMont);
        return `<td style="${TD};${bgF}position:relative"
             title="Mês sem volume — custo em R$ cheio (${ELEM_LABEL[elem]} do mês, ${_labelPreco()})">
          <input type="number" class="proj-inp" step="0.01"
            data-pid="${pid}" data-tipo="${elem}" data-mes="${mes}" data-ano="${ano}"
            data-aliq="${_aliqEl}" data-modo="VALOR"
            value="${montTxt}" data-orig="${montTxt}" placeholder="R$ do mês"
            style="${INP};font-style:italic"
            oninput="window._debounce(this)"
            onblur="window._blurCusto(this)" /></td>`;
      }

      const custoTxt = _custoInpTxt(p, elem, v);
      return bloqueado
        ? `<td style="${TD};background:var(--bg2);${bgF}opacity:${semVol ? '0.25' : '0.45'}"
              title="${semVol ? 'Sem volume planejado' : 'Contrato encerrado'}"></td>`
        : `<td style="${TD};${bgF}"><input type="number" class="proj-inp" min="0" step="0.01"
            data-pid="${pid}" data-tipo="${elem}" data-mes="${mes}" data-ano="${ano}"
            value="${custoTxt}" data-orig="${custoTxt}" placeholder="0.00" style="${INP}"
            oninput="window._debounce(this)"
            onblur="window._blurCusto(this)" /></td>`;
    }).join('');
    return `<tr>
      <td style="${TD_LABEL}">${ELEM_LABEL[elem]} <span style="font-size:9px;color:var(--text3)">R$/${unidLabel} ${_labelPreco()}</span></td>
      ${cells}
      ${_aggTds(ea)}
      <td style="${TD};text-align:center">
        <button class="btn btn-sm" style="padding:1px 5px;font-size:10px;color:var(--blue)"
          onclick="window._flat('${pid}','${elem}',event)">→</button>
      </td>
    </tr>`;
  }).join('');

  const hasBonus = p.elementos.includes('BONIFICACAO');
  const _aliqBon = p.aliquota ?? ALIQUOTA;
  const bonusRow = hasBonus ? `<tr style="background:var(--amber-light)">
    <td style="${TD_LABEL};color:var(--badge-amber-text);font-size:11px">Bônus <span style="font-size:9px">calc. ${_labelPreco()}</span></td>
    ${mesesFY.map(([m, a], i) => {
    const bonusBruto = p.meses[i]?.bonus_unitario || 0;
    const b = _custoExibir(p, _pv(bonusBruto, bonusBruto * (1 - _aliqBon)));
    const bgF = p.meses[i]?.fechado ? 'background:rgba(74,107,27,0.09);' : '';
    return `<td style="${TD};background:var(--amber-light);${bgF}text-align:right">
        <span style="font-size:11px;color:var(--badge-amber-text)">${b > 0 ? fmtDec(b) : '—'}</span></td>`;
  }).join('')}
    <td style="${TD};background:var(--amber-light)" colspan="${3 * segmentos.length}"></td>
  </tr>`: '';

  const netCells = mesesFY.map(([m, a], i) => {
    const md = p.meses[i];
    // Volume efetivo (realizado só em mês FECHADO), o mesmo de aggNet e de
    // _calcMatTotais. Antes esta célula usava md.volume_m3 cru e por isso
    // divergia dessas duas em mês fechado.
    const volEfet = _volEfetivo(md, m, a);
    const hasVol = volEfet > 0;
    const bgF = md?.fechado ? 'background:rgba(74,107,27,0.09);' : '';
    const unitExib  = hasVol
      ? _custoExibir(p, _pv(md?.custo_unit_bruto_exib || 0, _unitNetMes(md))) : 0;
    // R$ do mês inclui o custo em valor cheio, que não passa pelo volume — mês
    // sem volume tem R$ e ficava com a célula vazia (o dinheiro do SAP não
    // aparecia em lugar nenhum da tela).
    const vmExib    = _valorMes(md);
    const totalExib = _pv(volEfet * (md?.custo_unit_bruto_exib || 0) + vmExib,
                          volEfet * _unitNetMes(md) + (md?.valor_mes_net || 0));
    return `<td style="${TD};background:var(--bg2);${bgF}" id="net-${pid}-${m}-${a}"
         ${vmExib ? `title="Inclui R$ ${fmtRSInteiro(vmExib)} de custo em valor do mês (sem volume)"` : ''}>
      <div style="font-size:11px;font-weight:500;text-align:right">${hasVol ? fmtDec(unitExib) : '—'}</div>
      <div style="font-size:9px;color:var(--text3);text-align:right">${totalExib ? fmtRSInteiro(totalExib) : ''}</div>
    </td>`;
  }).join('');

  const netRow = `<tr>
    <td style="${TD_LABEL};font-weight:500;border-bottom:2px solid var(--blue-light)">
      Total ${_labelPreco()}<br><span style="font-size:9px;color:var(--text3)">R$/m³ | R$</span></td>
    ${netCells}
    ${net.map((seg, si) => `
    <td id="forn-ytd-net-${pid}-${si}" style="${TD};background:var(--bg2);border-bottom:2px solid var(--blue-light)">
      <div style="font-size:11px;font-weight:500;text-align:right">${fmtDec(seg.yu)}</div>
      <div style="font-size:9px;color:var(--text3);text-align:right">${fmtRSInteiro(seg.yr)}</div>
    </td>
    <td id="forn-ytg-net-${pid}-${si}" style="${TD};background:var(--bg2);border-bottom:2px solid var(--blue-light)">
      <div style="font-size:11px;font-weight:500;text-align:right">${fmtDec(seg.gu)}</div>
      <div style="font-size:9px;color:var(--text3);text-align:right">${fmtRSInteiro(seg.gr)}</div>
    </td>
    <td id="forn-fy-net-${pid}-${si}" style="${TD};background:var(--blue-light);border-bottom:2px solid var(--blue-light)">
      <div style="font-size:11px;font-weight:500;text-align:right;color:var(--badge-blue-text)">${fmtDec(seg.fu)}</div>
      <div style="font-size:9px;color:var(--text3);text-align:right">${fmtRSInteiro(seg.fr)}</div>
    </td>`).join('')}
    <td style="${TD};background:var(--bg2);border-bottom:2px solid var(--blue-light)"></td>
  </tr>`;

  // Atalho para as linhas zeradas escondidas acima (ou para escondê-las de novo).
  const linhaZerados = zerados.length ? `<tr>
    <td style="${TD_LABEL};padding:2px 10px">
      <button type="button" data-readonly-ok onclick="window._mostrarZeradosProj(${pid})"
        style="border:none;background:none;cursor:pointer;padding:0;font-size:10px;color:var(--blue)">
        ${verZerados ? '− esconder linhas sem valor' : `＋ ${zerados.length} sem valor no FY`}
      </button>
    </td>
    <td colspan="${fornNcols - 1}" style="${TD};font-size:10px;color:var(--text3)">
      ${verZerados ? '' : esc(zerados.map(e => ELEM_LABEL[e] || e).join(', '))}
    </td>
  </tr>` : '';

  // Visão compacta: sai tudo que é custo POR ELEMENTO, fica o que é resultado —
  // a não ser no pedido aberto pelo ▸. netRow ("Total") continua vindo de
  // _data, então mostra a mesma soma de sempre — nada é excluído da conta, só
  // do desenho.
  const abertoAqui = !_visaoCompacta || _pedidosAbertos.has(pid);
  const linhasDeCusto = abertoAqui ? (materialRow + freteRows + elemRows + linhaZerados) : '';
  // "Projeção de fechamento" (04/12/2026): digitada, só para projetar como o
  // mês vai fechar. Não entra em conta nenhuma (R$, saldo, bônus, totais).
  const fechCells = mesesFY.map(([mes, ano], i) => {
    const v = p.meses[i]?.projecao_fechamento;
    const txt = v ? fmtNum(_fVol(v)) : '';
    if (encerrado && i > lastVolIdx)
      return `<td style="${TD};background:var(--bg2);opacity:0.45" title="Contrato encerrado"></td>`;
    if (p.meses[i]?.fechado)
      return `<td style="${TD};background:var(--bg2);text-align:right" title="Mês fechado"><span style="font-size:11px;color:var(--text2)">${txt || '—'}</span></td>`;
    return `<td style="${TD}">
        <input type="text" class="proj-inp" inputmode="numeric"
          data-pid="${pid}" data-tipo="FECHAMENTO" data-mes="${mes}" data-ano="${ano}"
          value="${txt}" data-orig="${txt}" placeholder="—" style="${INP};color:var(--badge-purple-text)"
          oninput="window._debounce(this)" onblur="window._fmtFech(this)" />
      </td>`;
  }).join('');
  const fechRow = `<tr>
    <td style="${TD_LABEL}" title="Digitada: quanto se espera fechar no mês. Só acompanhamento — não muda custos, saldo nem totais.">Projeção de fechamento <span style="font-size:9px;color:var(--text3)">${unidLabel}</span></td>
    ${fechCells}
    ${va.map(() => `<td style="${TD};background:var(--bg2)"></td><td style="${TD};background:var(--bg2)"></td><td style="${TD};background:var(--blue-light)"></td>`).join('')}
    <td style="${TD}"></td>
  </tr>`;

  return fornRow + saldoRow + volRow + fechRow + entregueZcp015Row + linhasDeCusto + bonusRow + netRow;
}

window._abrirPedidoProj = function (pid) {
  if (_pedidosAbertos.has(pid)) _pedidosAbertos.delete(pid); else _pedidosAbertos.add(pid);
  renderGrade();
};
window._mostrarZeradosProj = function (pid) {
  if (_pedidosComZerados.has(pid)) _pedidosComZerados.delete(pid); else _pedidosComZerados.add(pid);
  renderGrade();
};

window._remover = async function (pid) {
  const pids = window._grupoMap?.[pid] || [pid];
  for (const p of pids) {
    try { await api.projecoes.gradeRem(p); } catch { }
    _selecionados.delete(p);
  }
  renderTotais(); renderGrade();
};

// ── Estilos ───────────────────────────────────────────────────────────────────
const TH = 'padding:5px 6px;font-size:11px;font-weight:500;text-align:center;color:var(--text2);white-space:nowrap;border-right:1px solid var(--border);border-bottom:2px solid var(--border)';
// Coluna "Elemento" fixa (sticky) na horizontal — sempre visível enquanto só
// os meses rolam. z-index alto (13) pra ficar acima do thead sticky (10) e da
// coluna sticky do corpo (2) no canto superior-esquerdo.
const TH_LABEL = 'padding:5px 10px;font-size:11px;font-weight:500;text-align:left;color:var(--text2);white-space:nowrap;border-right:1px solid var(--border);border-bottom:2px solid var(--border);min-width:110px;width:110px;position:sticky;left:0;z-index:13;background:var(--bg)';
const TD = 'padding:1px 5px;border-bottom:1px solid var(--border);border-right:1px solid var(--border)';
// TD_LABEL embute background:var(--bg) (branco) pra célula sticky nunca ficar
// transparente durante o scroll horizontal. Qualquer <tr> com background
// colorido PRECISA redeclarar esse mesmo background na própria <td> (ex:
// `${TD_LABEL};...;background:#1B7754`), senão o branco da constante vence
// silenciosamente e o texto (geralmente claro, pensado pro fundo colorido)
// fica ilegível — foi exatamente esse bug nas linhas de Subtotal Filial/TOTAL
// GERAL/Saldo/Entregue.
const TD_LABEL = 'padding:1px 10px;font-size:11px;color:var(--text2);border-bottom:1px solid var(--border);border-right:1px solid var(--border);white-space:nowrap;min-width:110px;width:110px;position:sticky;left:0;z-index:2;background:var(--bg)';
const INP = 'width:68px;text-align:right;font-size:12px;border:none;background:transparent;padding:0 4px;outline:none';

// ── Auto-save ─────────────────────────────────────────────────────────────────
// Campos com debounce em andamento (digitados, ainda não persistidos) — ver
// _renderGradeReaplicandoPendentes: sem isso, redesenhar a grade ao concluir
// o save de UMA célula apaga o que o usuário já digitou em OUTRA célula cujo
// próprio ciclo de 800ms ainda não terminou.
const _pendentes = new Map();  // key -> {pid,tipo,mes,ano,value}

window._debounce = function (input) {
  const key = `${input.dataset.pid}-${input.dataset.tipo}-${input.dataset.mes}-${input.dataset.ano}`;
  clearTimeout(_timers[key]);
  input.style.background = 'var(--amber-light)';
  _pendentes.set(key, {
    pid: input.dataset.pid, tipo: input.dataset.tipo,
    mes: input.dataset.mes, ano: input.dataset.ano, value: input.value,
  });
  _timers[key] = setTimeout(() => _salvar(input), 800);
};

window._fmtVol = function (inp) {
  const raw = parseFloat(inp.value.replace(/\./g, '').replace(',', '.')) || 0;
  inp.value = raw > 0 ? fmtNum(raw) : '';
  const { pid, mes, ano } = inp.dataset;
  if (pid && mes && ano) {
    _recalcNet(pid, +mes, +ano);
    _recalcFornTotais(pid);
  }
};

window._blurCusto = function (inp) {
  const { pid, mes, ano } = inp.dataset;
  if (pid && mes && ano) {
    _recalcNet(pid, +mes, +ano);
    _recalcFornTotais(pid);
  }
};

function _recalcFornTotais(pid) {
  const mesesFY   = _data?.meses_fy || [];
  const segmentos = _data?.segmentos || [{ inicio: 0, fim: mesesFY.length - 1 }];
  const idxAtual  = _idxAtual(mesesFY);
  const p = _getPedido(String(pid));
  if (!p) return;
  const aliqMat   = aliqElem(p, 'MATERIAL');
  const aliqResto = p.aliquota ?? ALIQUOTA;

  const vols = new Array(mesesFY.length).fill(0);
  const volsEq = new Array(mesesFY.length).fill(0);
  const rsArr = new Array(mesesFY.length).fill(0);

  mesesFY.forEach(([mes, ano], i) => {
    const md = p.meses[i] || {};

    // Volume: input editável (mostra a unidade de exibição atual) ou dado do
    // pedido (célula bloqueada, sem input — precisa converter manualmente).
    const volInp = document.querySelector(
      `.proj-inp[data-pid="${pid}"][data-tipo="VOLUME"][data-mes="${mes}"][data-ano="${ano}"]`);
    const volExib = volInp
      ? (parseFloat(volInp.value.replace(/\./g, '').replace(',', '.')) || 0)
      : _volExibir(p, _volEfetivo(md, mes, ano));
    const volBruto = _volBruto(p, volExib);

    if (!volExib) return;

    // Custo bruto: MATERIAL (alíquota efetiva) + FRETE/COLHEITA/ESTRADAS/OUTROS (alíquota cheia)
    const brutoMat = md.custos?.MATERIAL || 0;
    let brutoResto = 0;
    ELEMS_FRETE.forEach(k => { brutoResto += md.custos?.[k] || 0; });
    brutoResto += md.custos?.BONIFICACAO || 0;
    ['COLHEITA', 'ESTRADAS', 'OUTROS'].forEach(elem => {
      const inp = document.querySelector(
        `.proj-inp[data-pid="${pid}"][data-tipo="${elem}"][data-mes="${mes}"][data-ano="${ano}"]`);
      brutoResto += inp ? _custoInpParaBruto(p, elem, parseFloat(inp.value) || 0)
                        : (md.custos?.[elem] || 0);
    });

    // custoUnit é R$ por m³ BRUTO (custos nunca são convertidos); o R$ total
    // precisa do volume bruto. _pv escolhe bruto ou NET conforme o toggle.
    // (Esta é a linha "Total" do pedido — mesma fórmula do backend
    // _custo_mes_pedido, que não distingue mês passado/futuro; não mexer
    // aqui deixaria essa prévia divergente do valor autoritativo pós-save.)
    const custoBrutoUnit = brutoMat + brutoResto;
    const custoNetUnit   = brutoMat * (1 - aliqMat) + brutoResto * (1 - aliqResto);
    const custoUnit = _pv(custoBrutoUnit, custoNetUnit);
    vols[i] = volBruto; volsEq[i] = volBruto * (p.fator_conversao || 1.0);
    rsArr[i] = volBruto * custoUnit;
  });

  // Prévia da linha do pedido: mesma base de aggNet/aggVol — montante ÷ volume
  // EXIBIDO, convertido em "Eq. Eucalipto".
  const segCalc = _calcSegmentos(vols, rsArr, volsEq, segmentos, idxAtual, _modoVol === 'eq');

  const $s = (id, html) => { const el = document.getElementById(id); if (el) el.innerHTML = html; };
  segCalc.forEach((seg, si) => {
    $s(`forn-ytd-vol-${pid}-${si}`, `<span style="font-size:11px">${seg.ytdVol > 0 ? fmtVol(seg.ytdVol) : '—'}</span>`);
    $s(`forn-ytg-vol-${pid}-${si}`, `<span style="font-size:11px;color:var(--text2)">${seg.ytgVol > 0 ? fmtVol(seg.ytgVol) : '—'}</span>`);
    $s(`forn-fy-vol-${pid}-${si}`,  `<span style="font-size:11px;color:var(--badge-blue-text);font-weight:500">${seg.fyVol > 0 ? fmtVol(seg.fyVol) : '—'}</span>`);
    $s(`forn-ytd-net-${pid}-${si}`,
      `<div style="font-size:11px;font-weight:500;text-align:right">${seg.ytdVol > 0 ? fmtDec(seg.ytdUnit) : '—'}</div>
       <div style="font-size:9px;color:var(--text3);text-align:right">${seg.ytdRS > 0 ? fmtRSInteiro(seg.ytdRS) : ''}</div>`);
    $s(`forn-ytg-net-${pid}-${si}`,
      `<div style="font-size:11px;font-weight:500;text-align:right">${seg.ytgVol > 0 ? fmtDec(seg.ytgUnit) : '—'}</div>
       <div style="font-size:9px;color:var(--text3);text-align:right">${seg.ytgRS > 0 ? fmtRSInteiro(seg.ytgRS) : ''}</div>`);
    $s(`forn-fy-net-${pid}-${si}`,
      `<div style="font-size:11px;font-weight:500;text-align:right;color:var(--badge-blue-text)">${seg.fyVol > 0 ? fmtDec(seg.fyUnit) : '—'}</div>
       <div style="font-size:9px;color:var(--text3);text-align:right">${seg.fyRS > 0 ? fmtRSInteiro(seg.fyRS) : ''}</div>`);
  });

  // Saldo Projetado = Qtde Ctr − Entregue − Qtde já projetada (meses futuros,
  // contrato inteiro) — recalcula ao vivo com o que está digitado agora.
  const _fVolP = v => _volExibir(p, v);
  const qtdeContratoP = _fVolP(p.quantidade_contrato || 0);
  const qtdeEntregueP = _fVolP(p.numero_contrato ? (_entreguePorContrato[p.numero_contrato] || 0) : 0);
  const saldoContratoP = Math.max(0, qtdeContratoP - qtdeEntregueP);
  // Sem clamp, igual à renderização inicial (ver renderPedidoRows): é o que
  // faz o número continuar se mexendo quando o contrato já está estourado.
  const qtdeProjecaoP = _fVolP(_qtdeProjecaoContrato(p, mesesFY));
  const saldoProjetadoP = saldoContratoP - qtdeProjecaoP;
  $s(`saldo-proj-${pid}`, _fmtSaldoProjetar(saldoProjetadoP, p.projecao_em_revisao));
}

// "Projeção de fechamento": grava na tabela própria (só acompanhamento). Numa
// linha agrupada (vários pedidos do contrato), o total fica no primeiro pedido
// e os outros são zerados — a linha mostra a soma.
window._fmtFech = function (inp) {
  const raw = parseFloat(inp.value.replace(/\./g, '').replace(',', '.')) || 0;
  inp.value = raw > 0 ? fmtNum(raw) : '';
};
async function _salvarFechamento(input, pid, mes, ano, val, key, st) {
  const pids = window._grupoMap?.[pid] || [pid];
  const bruto = val > 0 ? _volBruto(_getPedido(pid), val) : 0;
  try {
    for (const [i, p] of pids.entries()) {
      const valor = i === 0 ? bruto : 0;
      await api.projecoes.salvarFechamento(p, { mes, ano, valor });
      const ped = _getPedido(String(p));
      const idx = (_data?.meses_fy || []).findIndex(([m, a]) => m === mes && a === ano);
      if (ped && idx >= 0 && ped.meses[idx]) ped.meses[idx].projecao_fechamento = valor > 0 ? valor : null;
    }
    const virt = _getPedido(pid);
    const idx = (_data?.meses_fy || []).findIndex(([m, a]) => m === mes && a === ano);
    if (virt && idx >= 0 && virt.meses[idx]) virt.meses[idx].projecao_fechamento = bruto > 0 ? bruto : null;
    input.dataset.orig = input.value;
    _pendentes.delete(key);
    input.style.background = 'transparent';
    if (st) { st.textContent = '✓ salvo'; setTimeout(() => { if (st) st.textContent = ''; }, 1500); }
    // Os subtotais somam a projeção de fechamento: redesenha para acompanharem.
    _renderGradeReaplicandoPendentes();
  } catch (e) { input.style.background = 'var(--red-light)'; toast(`Erro: ${e.message}`, 'error'); }
}

async function _salvar(input) {
  const pid = input.dataset.pid, tipo = input.dataset.tipo;
  const mes = +input.dataset.mes, ano = +input.dataset.ano;
  const key = `${pid}-${tipo}-${input.dataset.mes}-${input.dataset.ano}`;

  // Guarda: nunca gravar o que não foi editado. Um blur sem digitação já chega
  // aqui, e em "Eq. Eucalipto" a célula mostra o valor CONVERTIDO e arredondado
  // — desconverter o texto da tela devolve um nativo um pouco diferente do que
  // está gravado. Medido no FY 2026: 159 das 780 células de volume derivam
  // nesse round-trip, pior caso 180.680 kg → "896,173" eq. → 180.680,04 (o
  // fator 0,00496 amplifica a 3ª casa). Sem a guarda, entrar e sair de uma
  // célula gravaria essa diferença em silêncio — mesma família do bug de 07/09,
  // em que o blur sobrescrevia a projeção com o realizado. Comparar TEXTO (e
  // não número) é o que torna a guarda exata: nada é convertido antes dela.
  const orig = input.dataset.orig;
  if (orig != null && input.value.trim() === orig.trim()) {
    _pendentes.delete(key);
    input.style.background = 'transparent';
    return;
  }

  const val = input.type === 'text'
    ? parseFloat(input.value.replace(/\./g, '').replace(',', '.')) || 0
    : parseFloat(input.value) || 0;
  const st = document.getElementById(`status-${pid}`);
  // O input mostra o valor na unidade de exibição atual (bruta ou eq.);
  // o backend sempre espera volume_m3/preço em unidade bruta — desconverter antes de enviar.
  // VOLUME numa linha agrupada (vários pedidos do mesmo contrato): o valor
  // exibido/digitado é o TOTAL do grupo — _distribuirVolumeGrupo devolve o
  // novo volume de CADA pedido do grupo (não só o representante, ver seu
  // comentário). Custo (COLHEITA/ESTRADAS/OUTROS): mesmo valor pra todos os
  // pedidos do grupo, sempre foi assim.
  // modo VALOR: o campo é R$ do mês, invariante à unidade — não desconverter.
  if (tipo === 'FECHAMENTO') { await _salvarFechamento(input, pid, mes, ano, val, key, st); return; }
  const modo = input.dataset.modo || 'PRECO';
  let alvos;
  if (tipo === 'VOLUME') {
    const valorDesejado = _volBruto(_getPedido(pid), val);
    alvos = _distribuirVolumeGrupo(pid, mes, ano, valorDesejado);
  } else if (modo === 'VALOR') {
    const montBruto = _montInpParaBruto(_getPedido(pid), tipo, val);
    alvos = (window._grupoMap?.[pid] || [pid]).map(p => ({ pid: p, valor: montBruto }));
  } else {
    // `tipo` é o elemento (COLHEITA/ESTRADAS/OUTROS) — a alíquota da volta é a
    // dele, não uma média (ver aliqElem).
    const valorBruto = _custoInpParaBruto(_getPedido(pid), tipo, val);
    alvos = (window._grupoMap?.[pid] || [pid]).map(p => ({ pid: p, valor: valorBruto }));
  }
  try {
    const ajustes = [];
    for (const { pid: p, valor } of alvos) {
      const r = await api.projecoes.salvarCampo(p, { mes, ano, tipo, valor, modo });
      _atualizarDataAposSalvar(p, tipo, mes, ano, valor, modo);
      // Na ordem de cada gravação: a seguinte pode regravar a mesma célula.
      _aplicarAjustesSaldo(r?.ajustes);
      if (r?.ajustes?.length) ajustes.push(...r.ajustes);
    }
    _avisarAjustesSaldo(ajustes);
    _pendentes.delete(key);
    input.style.background = 'transparent';
    if (st) { st.textContent = '✓ salvo'; setTimeout(() => { if (st) st.textContent = ''; }, 1500); }
    // Bônus depende do volume acumulado do CONTRATO inteiro — em vez de recarregar
    // a grade a cada edição, o usuário atualiza quando quiser no botão
    // "🎁 Atualizar Bônus" (window._atualizarBonus).
    // _data já reflete o novo valor (ver _atualizarDataAposSalvar) — precisa
    // redesenhar a grade inteira porque as linhas "Total Bruto/NET" de
    // Material/Grupo/Filial/TOTAL GERAL são agregados calculados a partir de
    // _data (_calcMatTotais) e não têm patch pontual de DOM como a linha do
    // próprio pedido (_recalcNet); sem isso, esses totais só atualizavam
    // depois de um recarregar() completo (troca de Ano/Filial).
    _renderGradeReaplicandoPendentes();
    // Avisa as janelas-espelho (se houver alguma aberta) que o número que
    // elas consomem mudou. Publicar aqui, e não no _debounce, é de propósito:
    // o espelho lê do BANCO, então só faz sentido redesenhar depois que a
    // gravação foi confirmada. Quem não tem espelho aberto não paga nada.
    publicar(EV_PROJECAO_SALVA, { ano_base: _anoBase });
  } catch (e) { input.style.background = 'var(--red-light)'; toast(`Erro: ${e.message}`, 'error'); }
}

// Redesenha a grade (necessário para os totais agregados, ver acima) sem
// perder edições em andamento em OUTRAS células. Sem isso: ao preencher vários
// meses/campos em sequência, o save de uma célula (800ms de debounce) conclui
// e recria o innerHTML da grade enquanto outra célula ainda não terminou seu
// próprio ciclo de auto-save — o input dela é substituído por um novo, lido
// de _data (que ainda não tem o valor recém-digitado), e a edição em
// andamento parece "reverter para o valor anterior". Reaplicamos aqui o valor
// de qualquer campo ainda pendente (_pendentes) no DOM recriado.
function _renderGradeReaplicandoPendentes() {
  const ae = document.activeElement;
  const foco = (ae && ae.classList?.contains('proj-inp'))
    ? { pid: ae.dataset.pid, tipo: ae.dataset.tipo, mes: ae.dataset.mes, ano: ae.dataset.ano,
        selStart: ae.selectionStart, selEnd: ae.selectionEnd }
    : null;

  renderTotais();
  renderGrade();

  _pendentes.forEach(p => {
    const el = document.querySelector(
      `.proj-inp[data-pid="${p.pid}"][data-tipo="${p.tipo}"][data-mes="${p.mes}"][data-ano="${p.ano}"]`);
    if (el) { el.value = p.value; el.style.background = 'var(--amber-light)'; }
  });
  if (foco) {
    const novo = document.querySelector(
      `.proj-inp[data-pid="${foco.pid}"][data-tipo="${foco.tipo}"][data-mes="${foco.mes}"][data-ano="${foco.ano}"]`);
    if (novo) {
      novo.focus();
      try { novo.setSelectionRange(foco.selStart, foco.selEnd); } catch { }
    }
  }
}

// Saldo á Projetar nunca negativo: o backend corta o excesso do último mês
// projetado (core/services/saldo_projecao.py) e devolve em `ajustes` cada
// Projecao que mudou — inclusive de pedidos/meses fora da grade aberta (outra
// filial, outra safra), que só mexem no total do contrato.
function _aplicarAjustesSaldo(ajustes) {
  for (const a of ajustes || []) {
    const noGrid = _getPedido(a.pedido_filho_id)
      && (_data?.meses_fy || []).some(([m, an]) => m === a.mes && an === a.ano);
    if (noGrid) {
      _atualizarDataAposSalvar(String(a.pedido_filho_id), 'VOLUME', a.mes, a.ano, a.volume_m3);
    } else if (a.numero_contrato) {
      _projecaoFuturaPorContrato[a.numero_contrato] = Math.max(0,
        (_projecaoFuturaPorContrato[a.numero_contrato] || 0) - (a.volume_anterior - a.volume_m3));
    }
  }
}

function _avisarAjustesSaldo(ajustes) {
  if (!ajustes?.length) return;
  const meses = [...new Set(ajustes.map(a => `${String(a.mes).padStart(2, '0')}/${a.ano}`))];
  toast(`Projeção reduzida em ${meses.join(', ')} para o Saldo á Projetar não ficar negativo.`);
}

// Mantém _data consistente com o que acabou de ser gravado no backend, para
// que as linhas de Total agregadas (Material/Grupo/Filial/TOTAL GERAL), que
// são sempre recalculadas a partir de _data, reflitam o novo valor sem
// precisar de um recarregar() completo. Espelha o cálculo de
// core/views/projecoes.py::_custo_mes_pedido (custo_bruto = soma dos
// elementos; custo_net = soma de cada elemento líquido de sua alíquota,
// exceto os elementos em fechado_elementos — congelados ao realizado do
// KOB1, que já vem NET, então entram em custo_net sem desconto de novo;
// total_net_rs = volume × custo_net).
function _atualizarDataAposSalvar(pid, tipo, mes, ano, valorBruto, modo = 'PRECO') {
  const p = _getPedido(pid);
  if (!p) return;
  const idx = (_data?.meses_fy || []).findIndex(([m, a]) => m === mes && a === ano);
  if (idx < 0) return;
  const md = p.meses[idx];
  if (tipo === 'VOLUME') {
    // _projecaoFuturaPorContrato é o total já projetado do CONTRATO inteiro
    // (todas as filiais) e vem do servidor UMA vez, no load — não é
    // recarregado a cada save. _qtdeProjecaoContrato subtrai dele a parcela
    // original desta linha (_parcelaPropria.baseline, que lê md.volume_m3) e
    // soma a parcela ao vivo lida da tela. Mexer em md.volume_m3 aqui sem
    // mover o total do contrato junto faz os dois se cancelarem: o "Saldo á
    // Projetar" muda no blur e VOLTA ao valor anterior assim que o save
    // conclui e a grade redesenha (_salvar → _renderGradeReaplicandoPendentes).
    // Por isso o mesmo delta vai também para o total do contrato — só em mês
    // futuro, o único que essa soma conta (ver _mesEhFuturo).
    if (p.numero_contrato && _mesEhFuturo(mes, ano)) {
      const delta = valorBruto - (md.volume_m3 || 0);
      _projecaoFuturaPorContrato[p.numero_contrato] =
        Math.max(0, (_projecaoFuturaPorContrato[p.numero_contrato] || 0) + delta);
    }
    md.volume_m3 = valorBruto;
  } else if (modo === 'VALOR') {
    // Editado à mão deixa de ser congelado ao realizado (o backend faz o mesmo
    // em salvar_campo) — o valor digitado é bruto como qualquer cadastro.
    md.valores = { ...(md.valores || {}), [tipo]: valorBruto };
    md.fechado_elementos = (md.fechado_elementos || []).filter(e => e !== tipo);
  } else {
    md.custos = { ...(md.custos || {}), [tipo]: valorBruto };
  }
  const custos = md.custos || {};
  // Dois conjuntos, como no backend (_custo_mes_pedido): `fechados` trava o
  // montante (já NET do KOB1), `fechadosUnit` trava o preço por m³. Só diferem
  // no elemento que tem os dois — frete de mês aberto com R$ cheio gravado, cujo
  // unitário é a tarifa vigente, bruta.
  const fechados = new Set(md.fechado_elementos || []);
  const fechadosUnit = new Set(md.fechado_elementos_unit ?? md.fechado_elementos ?? []);
  const custoBruto = Object.values(custos).reduce((s, v) => s + (v || 0), 0);
  const custoNet = Object.entries(custos).reduce(
    (s, [elem, v]) => s + (fechadosUnit.has(elem) ? (v || 0) : (v || 0) * (1 - aliqElem(p, elem))), 0);
  const custosBrutoExib = Object.fromEntries(
    Object.entries(custos).map(([elem, v]) => [elem, _brutoExib(p, elem, v, fechadosUnit.has(elem))]));
  md.custos_bruto_exib = custosBrutoExib;
  md.custo_unit_bruto = custoBruto;
  md.custo_unit_bruto_exib = Object.values(custosBrutoExib).reduce((s, v) => s + (v || 0), 0);
  md.custo_unit_net = custoNet;

  const valores = md.valores || {};
  const valoresBrutoExib = Object.fromEntries(
    Object.entries(valores).map(([elem, v]) => [elem, _brutoExib(p, elem, v, fechados.has(elem))]));
  md.valores_bruto_exib = valoresBrutoExib;
  md.valor_mes_net = Object.entries(valores).reduce(
    (s, [elem, v]) => s + (fechados.has(elem) ? (v || 0) : (v || 0) * (1 - aliqElem(p, elem))), 0);
  md.valor_mes_bruto_exib = Object.values(valoresBrutoExib).reduce((s, v) => s + (v || 0), 0);
  // Mesma conta do backend: volume × unitário + custo em valor cheio.
  md.total_net_rs = (md.volume_m3 || 0) * custoNet + md.valor_mes_net;
}

function _recalcNet(pid, mes, ano) {
  const inputs = document.querySelectorAll(`.proj-inp[data-pid="${pid}"][data-mes="${mes}"][data-ano="${ano}"]`);
  const p = _getPedido(pid);
  let volExib = 0, brutoMat = 0, brutoResto = 0, netMat = 0, netResto = 0;
  // Quais elementos vieram da tela — o que não veio é lido de _data logo
  // abaixo, senão sumiria da conta (ver a nota sobre a visão compacta).
  const lidosDaTela = new Set();
  inputs.forEach(inp => {
    const raw = inp.type === 'text'
      ? parseFloat(inp.value.replace(/\./g, '').replace(',', '.')) || 0
      : parseFloat(inp.value) || 0;
    // Célula de valor cheio não é preço por m³ — fora da conta do unitário.
    if (inp.dataset.modo === 'VALOR') return;
    lidosDaTela.add(inp.dataset.tipo);
    if (inp.dataset.tipo === 'VOLUME') volExib = raw;
    else brutoResto += _custoInpParaBruto(p, inp.dataset.tipo, raw);
  });
  if (p) {
    const idx = (_data?.meses_fy || []).findIndex(([m, a]) => m === mes && a === ano);
    if (idx >= 0) {
      if (!volExib) volExib = _volExibir(p, _volEfetivo(p.meses[idx], mes, ano));
      const custos = p.meses[idx]?.custos || {};
      // Elementos travados ao realizado (Fechar Mês) já vêm NET do KOB1 — somam
      // direto em netMat/netResto, sem passar pela alíquota de novo.
      const fechados = new Set(p.meses[idx]?.fechado_elementos || []);
      if (fechados.has('MATERIAL')) netMat += custos.MATERIAL || 0;
      else brutoMat += custos.MATERIAL || 0;
      ELEMS_FRETE.forEach(k => {
        if (fechados.has(k)) netResto += custos[k] || 0;
        else brutoResto += custos[k] || 0;
      });
      if (fechados.has('BONIFICACAO')) netResto += custos.BONIFICACAO || 0;
      else brutoResto += custos.BONIFICACAO || 0;
      // COLHEITA/ESTRADAS/OUTROS normalmente vêm dos inputs acima. Na visão
      // compacta essas linhas não são desenhadas, então não há input para ler
      // — sem este fallback o "Total" perderia esses elementos assim que o
      // usuário editasse o volume, até o save redesenhar a grade a partir de
      // _data. Só entra aqui o que NÃO veio da tela, para não somar duas vezes.
      ELEMS_EDIT.forEach(k => {
        if (lidosDaTela.has(k)) return;
        if (fechados.has(k)) netResto += custos[k] || 0;
        else brutoResto += custos[k] || 0;
      });
    }
  }
  const aliqMat   = p ? aliqElem(p, 'MATERIAL') : ALIQUOTA;
  const aliqResto = p?.aliquota ?? ALIQUOTA;
  // netBruto é R$ por unidade NATIVA (bruto ou NET conforme o toggle "Preço");
  // a célula exibe na unidade do toggle de Volume (_custoExibir), igual a
  // netCells, e o R$ do mês é volume BRUTO × unitário bruto — invariante à
  // unidade. netMat/netResto já são NET (realizado travado) — no modo Bruto,
  // mostram o bruto equivalente (_brutoExib), não o próprio NET sem gross-up.
  const custoBrutoUnit = brutoMat + brutoResto
    + _brutoExib(p, 'MATERIAL', netMat, true)
    + _brutoExib(p, 'FRETE', netResto, true);
  const custoNetUnit   = brutoMat * (1 - aliqMat) + brutoResto * (1 - aliqResto) + netMat + netResto;
  const netBruto = _pv(custoBrutoUnit, custoNetUnit);
  const volBruto = _volBruto(p, volExib);
  const cell = document.getElementById(`net-${pid}-${mes}-${ano}`);
  if (cell) cell.innerHTML = volExib > 0
    ? `<div style="font-size:11px;font-weight:500;text-align:right">${fmtDec(_custoExibir(p, netBruto))}</div>
       <div style="font-size:9px;color:var(--text3);text-align:right">${fmtRSInteiro(volBruto * netBruto)}</div>`
    : `<div style="font-size:11px;font-weight:500;text-align:right">—</div>`;
}

function _getPedido(pid) {
  for (const mats of Object.values(_data?.hierarquia || {}))
    for (const mat of Object.values(mats))
      for (const p of mat.pedidos)
        if (String(p.pedido_filho_id) === String(pid)) return p;
  return null;
}

// Quando vários pedidos do mesmo contrato são consolidados numa única linha,
// o volume exibido/editado é a SOMA do grupo. Redistribui o TOTAL desejado
// entre os pedidos reais do grupo para aquele mês: se o novo total é MAIOR
// que o atual, a sobra vai inteira para o representante (o pedido da linha,
// "pid"); se é MENOR, corta primeiro do representante e, se não bastar,
// segue cortando dos demais pedidos do grupo na ordem.
//
// Versão anterior só ajustava o representante e travava em 0 (nunca
// negativo) sem tocar nos outros — se os outros pedidos do grupo já
// somassem, sozinhos, mais que o total digitado, a edição não tinha efeito
// nenhum (o total exibido permanecia o mesmo, dando a impressão de que o
// volume "não muda"/"volta pro anterior"). Retorna [{pid, valor}] com o novo
// volume bruto de CADA pedido do grupo (mesmo os que não mudaram).
function _distribuirVolumeGrupo(pid, mes, ano, valorDesejado) {
  const grupo = window._grupoMap?.[pid] || [pid];
  const idx = (_data?.meses_fy || []).findIndex(([m, a]) => m === mes && a === ano);
  const atuais = grupo.map(gpid => ({
    pid: gpid,
    vol: (idx >= 0 ? _getPedido(gpid)?.meses[idx]?.volume_m3 : 0) || 0,
  }));
  const totalAtual = atuais.reduce((s, x) => s + x.vol, 0);
  const delta = valorDesejado - totalAtual;
  if (delta >= 0) {
    const rep = atuais.find(x => String(x.pid) === String(pid)) || atuais[0];
    rep.vol += delta;
  } else {
    let falta = -delta;
    const ordem = [...atuais].sort((a, b) =>
      (String(a.pid) === String(pid) ? -1 : String(b.pid) === String(pid) ? 1 : 0));
    for (const item of ordem) {
      if (falta <= 0) break;
      const corte = Math.min(item.vol, falta);
      item.vol -= corte;
      falta -= corte;
    }
  }
  return atuais.map(x => ({ pid: x.pid, valor: x.vol }));
}

// ── Flat ──────────────────────────────────────────────────────────────────────
window._flat = async function (pid, tipo, event) {
  const row = event.target.closest('tr'); if (!row) return;
  // Replicar um montante entre meses nunca faz sentido: é o R$ daquele mês.
  // `:not(:disabled)` exclui as células de mês FECHADO: a de Volume continua
  // sendo `.proj-inp` mesmo travada, então sem isso o "→" replicava por cima de
  // um mês fechado — que o backend recusa com 409, deixando a tela mentindo.
  const inputs = [...row.querySelectorAll(
    `.proj-inp[data-pid="${pid}"][data-tipo="${tipo}"]:not([data-modo="VALOR"]):not(:disabled)`)];
  const focused = row.querySelector('.proj-inp:focus');
  let base = null, start = 0;
  if (focused && focused.dataset.pid == pid && focused.dataset.tipo === tipo) {
    base = parseFloat(focused.value) || 0; start = inputs.indexOf(focused) + 1;
  } else {
    for (let i = 0; i < inputs.length; i++) {
      if (parseFloat(inputs[i].value) > 0) { base = parseFloat(inputs[i].value); start = i + 1; break; }
    }
  }
  if (base === null || start >= inputs.length) { toast('Digite um valor e clique →', 'error'); return; }

  const alvo = inputs.slice(start);
  if (!alvo.length) return;

  alvo.forEach(inp => { inp.value = base; inp.style.background = 'var(--amber-light)'; });

  // "base" está na unidade e no modo de preço da exibição atual; volume_m3 e
  // preço no backend são sempre brutos e em unidade nativa.
  const baseBruto = tipo === 'VOLUME'
    ? _volBruto(_getPedido(pid), base)
    : _custoInpParaBruto(_getPedido(pid), tipo, base);

  // Numa linha agrupada (vários pedidos do mesmo contrato), gravar só no
  // representante ("pid") deixava os demais pedidos do grupo intocados:
  // Volume não conseguia baixar do que já estava nos outros (mesmo bug do
  // _salvar, ver _distribuirVolumeGrupo) e Custo nunca chegava nos outros
  // pedidos (a média ponderada do grupo ficava presa no valor antigo deles).
  // Monta um corpo de `bulk` por pedido do grupo — cada um com os meses/
  // valores que lhe cabem — e envia um bulk por pedido.
  const porPedido = new Map();  // pid -> [{mes, ano, volume_m3}] ou [{mes, ano, custos}]
  const addItem = (gpid, item) => {
    if (!porPedido.has(gpid)) porPedido.set(gpid, []);
    porPedido.get(gpid).push(item);
  };
  if (tipo === 'VOLUME') {
    alvo.forEach(inp => {
      const mes = +inp.dataset.mes, ano = +inp.dataset.ano;
      _distribuirVolumeGrupo(pid, mes, ano, baseBruto).forEach(({ pid: gpid, valor }) =>
        addItem(gpid, { mes, ano, volume_m3: valor }));
    });
  } else {
    const grupo = window._grupoMap?.[pid] || [pid];
    alvo.forEach(inp => {
      const mes = +inp.dataset.mes, ano = +inp.dataset.ano;
      grupo.forEach(gpid => addItem(gpid, { mes, ano, custos: [{ tipo_custo: tipo, preco: baseBruto }] }));
    });
  }

  try {
    const ajustes = [];
    for (const [gpid, body] of porPedido) {
      const r = await api.projecoes.bulk(gpid, body);
      body.forEach(item => _atualizarDataAposSalvar(
        gpid, tipo, item.mes, item.ano, tipo === 'VOLUME' ? item.volume_m3 : baseBruto));
      _aplicarAjustesSaldo(r?.ajustes);
      if (r?.ajustes?.length) ajustes.push(...r.ajustes);
    }
    _avisarAjustesSaldo(ajustes);
    alvo.forEach(inp => { inp.style.background = 'transparent'; });
    toast(`Flat: ${fmtDec(base)} em ${alvo.length} meses`);
    _renderGradeReaplicandoPendentes();
  } catch (e) {
    alvo.forEach(inp => { inp.style.background = 'var(--red-light)'; });
    toast(`Erro ao salvar: ${e.message}`, 'error');
  }
};

// ── Helpers ───────────────────────────────────────────────────────────────────
// fmtNum (lib/formatar.js): precisão completa (até 3 casas) — usado só onde o valor formatado
// alimenta um input editável (ou é reformatado nele), pra não arredondar o que
// será salvo. Para exibição de volume (totais, badges, colunas de resumo),
// usar fmtVol (sem casas decimais).
// fmtVol: volume/quantidade para exibição — sem casas decimais.
function fmtVol(n) { return Math.round(Number(n ?? 0)).toLocaleString('pt-BR'); }

// "Saldo á Projetar" da linha do contrato. Negativo = projetado ALÉM do saldo;
// sai em vermelho com o rótulo do excedente, porque o número sozinho seria lido
// como saldo disponível. Zero exato é o caso bom (saldo todo distribuído) e fica
// neutro, para não confundir "fechou certinho" com "estourou".
// Contrato com a projeção em revisão (cadastro do contrato) fica fora do
// corte automático: o negativo sai em âmbar, "em revisão", não "excedido".
function _fmtSaldoProjetar(v, emRevisao) {
  // Math.max(0, v) na faixa neutra: sem isso um -0,3 de arredondamento sai
  // como "-0", que parece defeito.
  if (v >= -0.5) return fmtVol(Math.max(0, v));
  const [cor, rotulo] = emRevisao ? ['var(--amber)', 'em revisão'] : ['var(--red)', 'excedido'];
  return `<span style="color:${cor}">${fmtVol(v)}</span>`
       + `<span style="font-size:9px;color:${cor};font-weight:600"> ${rotulo}</span>`;
}
// fmtRS: montante em R$ para exibição — sem casas decimais.
