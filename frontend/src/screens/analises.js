import { api }  from '../api.js';
import { toast, isDark, onThemeChange, debounce } from '../app.js';
import { screenState } from '../state.js';
import { assinar, EV_PROJECAO_SALVA } from '../bus.js';
import { esc, fmtNum, fmtDec, fmtRS } from '../lib/formatar.js';

const MESES_LABEL = ['','Jan','Fev','Mar','Abr','Mai','Jun','Jul','Ago','Set','Out','Nov','Dez'];

// Largura do bloco de detalhe do fornecedor: cabeçalho (fornecedor, fazenda,
// contrato, período), cards do topo, tabela e gráficos.
//
// 70% da tela, CENTRALIZADO. O print deste bloco vai para slide, e a margem
// que sobra dos dois lados é onde se escreve a justificativa do desvio, na
// linha de cada elemento. Esticar até a largura toda comeria essa margem.
//
// Percentual, e não pixel fixo: já esteve em 660px e em 50%, e os dois
// apertavam a tabela em tela grande sem necessidade. O `min-width` evita o
// outro extremo — em janela estreita, 70% não comportaria as seis colunas.
//
// `margin-left/right` em vez do atalho `margin`: os blocos trazem o próprio
// `margin-bottom` inline, e o atalho o apagaria.
//
// Os três usam o MESMO valor para as bordas alinharem: num slide, coluna com
// borda irregular salta aos olhos mais que o número.
const _LARG_DETALHE = 'max-width:70%;min-width:620px;margin-left:auto;margin-right:auto';
const ELEMENTOS   = ['MATERIAL','FRETE','COLHEITA','ESTRADAS','OUTROS','BONIFICACAO'];
const ELEM_LABEL  = { MATERIAL:'Material', FRETE:'Frete', COLHEITA:'Colheita', ESTRADAS:'Estradas', OUTROS:'Outros', BONIFICACAO:'Bônus' };
// Paleta categorica dos elementos de custo — harmonizada com a marca FS, NAO
// derivada dela. Serie categorica precisa de matizes distinguiveis entre si, e
// a paleta da FS e' quase toda verde: seis verdes deixariam o grafico empilhado
// ilegivel. Entao MATERIAL (o maior custo) leva o verde da marca e os demais
// abrem em tons que convivem com ele — agua, terra, terracota, cinza e ouro.
// PROJ e' a mesma familia diluida em branco: projetado e realizado do mesmo
// elemento se reconhecem como par.
const ELEM_REAL   = { MATERIAL:'#1B7754', FRETE:'#57BDA3', COLHEITA:'#8E7446', ESTRADAS:'#C4622E', OUTROS:'#5C6062', BONIFICACAO:'#D4A017' };
const ELEM_PROJ   = { MATERIAL:'#9FC6B7', FRETE:'#B8E3D8', COLHEITA:'#D0C5B1', ESTRADAS:'#E6BDA7', OUTROS:'#BBBCBD', BONIFICACAO:'#EDD79E' };

// Cores semanticas do waterfall. Variacao PARA CIMA e' custo subindo (ruim) e
// leva o vermelho de sistema; para baixo e' custo caindo (bom) e leva o
// verde-folha. A barra de total usa o verde-escuro, para nao se confundir com
// as barras de variacao favoravel.
const COR_PIOR    = '#A32D2D';
const COR_MELHOR  = '#79AC2B';
const COR_NEUTRA  = '#A1A5A7';
const COR_TOTAL   = '#103B39';
// Serie "Realizado": e' a linha de base de quase todo grafico da tela, entao
// leva a primaria da marca.
const COR_REALIZADO = '#1B7754';


// Modo espelho: esta janela foi aberta pela tela de Projeção de Compra (ver
// projecoes.js::window._abrirEspelho) e se redesenha sozinha a cada célula
// salva lá. app.js::_tratarAberturaEspelho já traduziu a URL para estas duas
// chaves antes de a tela montar. Mesmo par de chaves do espelho do COGS — são
// por JANELA (sessionStorage), e cada espelho abre a sua.
const _MODO_ESPELHO = (() => {
  try { return sessionStorage.getItem('espelho:aovivo') === '1'; } catch { return false; }
})();
const _ANO_ESPELHO = (() => {
  try { return Number(sessionStorage.getItem('espelho:ano_base')) || 0; } catch { return 0; }
})();

let _periodo   = screenState.get('ana:periodo',   'mes');
let _drill     = null;
let _filial    = screenState.get('ana:filial',    '');
let _material  = screenState.get('ana:material',  '');
let _grupoMaterial = screenState.get('ana:grupoMaterial', '');
// '' | 'INTERCOMPANY' | 'EXTERNO' — Contrato.tipo_fornecimento. Vai ao backend
// como `fornecimento` e recorta os PEDIDOS, igual a filial/grupo/material.
let _fornecimento = screenState.get('ana:fornecimento', '');
// '' | 'CIF' | 'FOB' — Contrato.modalidade_transporte. Vai ao backend como
// `frete`, mesmo recorte de pedidos do `fornecimento`.
let _frete = screenState.get('ana:frete', '');
let _materialEfetivo = ''; // material único detectado nos dados (usado quando _material='')
let _charts    = {};
// Eq. Eucalipto e Consolidado entram LIGADOS: é como a tela é lida no dia a
// dia. Eq. Eucalipto porque em Nativo a coluna mistura kg, TO e m³ e o total
// não fecha na vertical; Consolidado porque a pergunta do usuário é o custo do
// contrato (o JUR), não o de cada filial dele em separado. São só os PADRÕES —
// trocar o toggle continua valendo enquanto o app estiver aberto, igual aos
// demais filtros da topbar.
let _convAtivo = screenState.get('ana:convAtivo', true);
let _modoPreco = screenState.get('ana:modoPreco', 'net');  // 'net' | 'bruto' — no Realizado, "Bruto" é um bruto EQUIVALENTE (net ÷ (1-aliquota)), calculado só p/ exibição — o KOB1 só fornece o valor líquido
let _filtroPeriodo = screenState.get('ana:filtroPeriodo', 'fy');  // 'fy' | 'ytd' | 'ytg' — filtro que troca os campos "FY" pelos de YTD/YTG em toda a tela (ver _aplicarFiltroPeriodo)
let _consolidado = screenState.get('ana:consolidado', true);   // junta as filiais do mesmo contrato numa linha só (ver _consolidarPorContrato)
let _mostrarColheita = screenState.get('ana:mostrarColheita', true);  // card "Volume colheita" no detalhamento do fornecedor
let _mostrarFiscal   = screenState.get('ana:mostrarFiscal', false);   // card "Volume fiscal (ZCP015)" nos totalizadores e no detalhamento
let _unidades  = {};  // material_codigo -> unidade_medida (M3/KG/TO), pra saber a direção da conversão de custo
let _fatores   = {};
let _sortForn  = { key: null, dir: 1 };
let _fornCache = { contratos: null, filial: '' };
let _colsForn  = { forn: true, ident: true, vol: true, custo: true, impacto: true, contrib: true, efeito: true, elems: true, ytd: true };
let _elemLancExp = {};   // { elemento: true/false }

// Cores de eixo/legenda dos gráficos Chart.js só são calculadas na criação
// (isDark()/tc() são lidas uma vez, dentro de chartOpts()) — não reagem à
// CSS var sozinhas quando o usuário troca o tema com esta tela já aberta.
// Registro em nível de módulo (roda uma única vez, já que ES module é
// singleton) — nunca duplica listener entre navegações de tela.
onThemeChange(() => {
  if (document.getElementById('ana-content')) carregar({ reusar: true });
});

function anoBasePadrao() {
  const d = new Date();
  return d.getMonth() + 1 >= 4 ? d.getFullYear() : d.getFullYear() - 1;
}

// Safras oferecidas na multisseleção de Ano fiscal — as mesmas da Projeção de
// Compra (projecoes.js::SAFRAS_SELECT). Substitui o antigo "Total (todos os
// FYs)", que somava tudo o que existisse no KOB1 sem o usuário ter como tirar
// uma safra da conta.
const SAFRAS_FY = [2023, 2024, 2025, 2026, 2027, 2028, 2029, 2030, 2031, 2032];

// Safras marcadas, sempre ordenadas e nunca vazias (o "Aplicar" do seletor não
// deixa fechar sem nenhuma).
let _anosFY = (() => {
  const salvo = screenState.get('ana:anosFY', null);
  return Array.isArray(salvo) && salvo.length ? salvo.map(Number) : [anoBasePadrao()];
})();

function _setAnosFY(anos) {
  _anosFY = [...new Set(anos.map(Number))].sort((a, b) => a - b);
  screenState.set('ana:anosFY', _anosFY);
}

// "2025" -> "25/26"
function _rotuloSafra(a) {
  return `${String(a).slice(2)}/${String(a + 1).slice(2)}`;
}

// Rótulo do recorte: uma safra mantém o texto de antes; várias viram a lista.
function _rotuloAnosFY(anos = _anosFY) {
  if (anos.length === 1) return `FY ${anos[0]}/${anos[0] + 1} (Abr–Mar)`;
  return `FY ${anos.map(_rotuloSafra).join(' + ')}`;
}

// Parâmetros do recorte de Ano fiscal para o backend: `anos` manda; `ano_base`
// segue indo (a safra, ou 0 com várias) porque o backend ainda o exige e o
// payload devolve — com uma safra só, nada muda em relação a antes.
function _paramsFY() {
  return { ano_base: _anosFY.length === 1 ? _anosFY[0] : 0, anos: _anosFY.join(',') };
}

function _htmlSeletorFY() {
  const opcoes = [...new Set([...SAFRAS_FY, ..._anosFY])].sort((a, b) => a - b);
  return `
    <div id="sel-fy-ana" style="position:relative">
      <button type="button" id="btn-fy-multi" data-readonly-ok onclick="window._toggleMenuFY()"
              title="Escolha uma ou mais safras; os valores somam os meses de todas elas"
              style="height:28px;font-size:12px;min-width:185px;max-width:280px;padding:0 8px;text-align:left;
                     border:0.5px solid var(--border2);border-radius:6px;background:var(--bg);color:var(--text);
                     cursor:pointer;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">
        <span id="lbl-fy-multi">${esc(_rotuloAnosFY())}</span> ▾
      </button>
      <div id="menu-fy-multi" style="display:none;position:absolute;top:32px;left:0;z-index:50;min-width:185px;
                                     padding:6px;background:var(--bg);border:0.5px solid var(--border2);
                                     border-radius:6px;box-shadow:0 4px 12px var(--shadow)">
        ${opcoes.map(a => `
          <label style="display:flex;align-items:center;gap:6px;padding:3px 4px;font-size:12px;cursor:pointer">
            <input type="checkbox" data-readonly-ok value="${a}" ${_anosFY.includes(a) ? 'checked' : ''}
                   onchange="window._onCheckFY()">
            FY ${_rotuloSafra(a)}
          </label>`).join('')}
        <div style="display:flex;gap:6px;justify-content:flex-end;margin-top:6px;padding-top:6px;border-top:0.5px solid var(--border2)">
          <button type="button" class="pt-btn" data-readonly-ok onclick="window._marcarTodosFY()">Todos</button>
          <button type="button" class="pt-btn active" id="btn-fy-aplicar" data-readonly-ok onclick="window._aplicarFY()">Aplicar</button>
        </div>
      </div>
    </div>`;
}

function _anosMarcadosNoMenu() {
  return [...document.querySelectorAll('#menu-fy-multi input[type=checkbox]:checked')].map(i => Number(i.value));
}

// Fecha o menu desfazendo as marcações não aplicadas.
function _fecharMenuFY() {
  const menu = document.getElementById('menu-fy-multi');
  if (!menu || menu.style.display === 'none') return;
  menu.style.display = 'none';
  menu.querySelectorAll('input[type=checkbox]').forEach(i => { i.checked = _anosFY.includes(Number(i.value)); });
  document.getElementById('btn-fy-aplicar').disabled = false;
}

window._toggleMenuFY = () => {
  const menu = document.getElementById('menu-fy-multi');
  if (!menu) return;
  if (menu.style.display === 'none') menu.style.display = '';
  else _fecharMenuFY();
};
window._onCheckFY = () => {
  document.getElementById('btn-fy-aplicar').disabled = !_anosMarcadosNoMenu().length;
};
window._marcarTodosFY = () => {
  document.querySelectorAll('#menu-fy-multi input[type=checkbox]').forEach(i => { i.checked = true; });
  window._onCheckFY();
};
window._aplicarFY = () => {
  const anos = _anosMarcadosNoMenu();
  if (!anos.length) return;
  const mudou = anos.join(',') !== _anosFY.join(',');
  _setAnosFY(anos);
  document.getElementById('lbl-fy-multi').textContent = _rotuloAnosFY();
  _fecharMenuFY();
  if (mudou) window._recarregar(true);
};

// Clique fora do seletor fecha o menu sem aplicar. Registrado uma vez (módulo
// ES é singleton), igual ao onThemeChange acima.
document.addEventListener('mousedown', (e) => {
  const wrap = document.getElementById('sel-fy-ana');
  if (wrap && !wrap.contains(e.target)) _fecharMenuFY();
});

export async function renderAnalises() {
  const root = document.getElementById('screen-root');
  _drill = null;
  const mesPadrao = new Date().getMonth() + 1;
  const anoPadrao = new Date().getFullYear();

  const listaMateriais = await api.materiais.entradas().catch(() => []);
  const gruposMateriais = [...new Set(listaMateriais.map(m => m.grupo).filter(Boolean))].sort();

  // Ao entrar na seção, sempre carregar os gráficos com o filtro do mês atual
  // (ignora mês/ano/período salvos de visitas anteriores). No espelho, não: o
  // que se edita na Projeção são os meses FUTUROS de uma safra, que a visão de
  // mês corrente não mostra — então abre direto no Ano fiscal da safra que
  // está selecionada lá.
  _periodo = _MODO_ESPELHO ? 'fy' : 'mes';
  screenState.set('ana:periodo', _periodo);
  const savedMes    = mesPadrao;
  const savedAno    = anoPadrao;
  // O espelho abre na safra que está selecionada na Projeção.
  if (_MODO_ESPELHO && _ANO_ESPELHO) _setAnosFY([_ANO_ESPELHO]);
  screenState.set('ana:mes', mesPadrao);
  screenState.set('ana:ano', anoPadrao);

  root.innerHTML = `
    <div class="topbar" style="flex-wrap:wrap;gap:8px;min-height:auto;padding:8px 20px">
      <h2 id="topbar-titulo" style="flex:none">Gestão de Custos de Entrada — ${_modoPreco === 'bruto' ? 'BRUTO' : 'NET'}</h2>
      ${_MODO_ESPELHO ? `<span title="Esta janela acompanha a Projeção de Compra: cada volume ou custo salvo lá redesenha esta tela. Os filtros abaixo continuam valendo."
        style="flex:none;font-size:10px;font-weight:600;padding:2px 8px;border-radius:10px;
               background:var(--primary);color:var(--on-primary)">● ao vivo</span>` : ''}
      <div style="display:flex;align-items:center;gap:10px;margin-left:auto;flex-wrap:wrap">

        <!-- Recorte principal sempre à vista (período e filial); o resto mora no
             painel "Filtros", como na Projeção de Compra. Os selects mantêm os
             mesmos ids, então _recarregar/carregar não mudam. -->
        <div style="display:flex;align-items:center;gap:6px">
          <div style="display:flex;border:0.5px solid var(--border2);border-radius:6px;overflow:hidden">
            <button class="pt-btn" id="btn-mes" data-readonly-ok onclick="window._setPeriodo('mes')">Mês</button>
            <button class="pt-btn" id="btn-fy" data-readonly-ok  onclick="window._setPeriodo('fy')">Ano fiscal</button>
          </div>
          <select id="sel-mes-ana" style="height:28px;font-size:12px;width:110px">
            ${Array.from({length:12},(_,i)=>`<option value="${i+1}" ${i+1===savedMes?'selected':''}>${MESES_LABEL[i+1]}/${anoPadrao}</option>`).join('')}
          </select>
          <select id="sel-ano-ana" style="height:28px;font-size:12px;width:68px">
            ${[anoPadrao-1,anoPadrao,anoPadrao+1].map(a=>`<option value="${a}" ${a===savedAno?'selected':''}>${a}</option>`).join('')}
          </select>
          ${_htmlSeletorFY()}
          <label style="font-size:11px;color:var(--text2);margin-left:4px">Filial</label>
          <select id="sel-filial-ana" style="height:28px;font-size:12px;width:130px" onchange="window._recarregar()">
            <option value="">Todas</option>
          </select>
          <div style="position:relative">
            <button type="button" class="btn btn-sm" data-readonly-ok style="height:28px"
              onclick="window._toggleAnaMenu('ana-filtros-pop')">
              Filtros<span id="ana-filtros-n"></span> ▾
            </button>
            <div id="ana-filtros-pop" class="ana-pop" data-readonly-ok style="display:none;position:absolute;top:32px;right:0;z-index:60;background:var(--bg);border:0.5px solid var(--border2);border-radius:6px;box-shadow:0 6px 18px var(--shadow);width:380px;padding:12px">
              <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px 12px">
                <label style="font-size:11px;color:var(--text2);display:flex;flex-direction:column;gap:2px">Grupo
                  <select id="sel-grupo-ana" style="height:26px;font-size:12px;width:100%" onchange="window._onGrupoAnaChange()">
                    <option value="">Todos</option>
                    ${gruposMateriais.map(g=>`<option value="${esc(g)}" ${g===_grupoMaterial?'selected':''}>${esc(g)}</option>`).join('')}
                  </select>
                </label>
                <label style="font-size:11px;color:var(--text2);display:flex;flex-direction:column;gap:2px">Material
                  <select id="sel-mat-ana" style="height:26px;font-size:12px;width:100%" onchange="window._recarregar()">
                    <option value="">Todos</option>
                    ${listaMateriais.filter(m=>!_grupoMaterial || m.grupo===_grupoMaterial).map(m=>`<option value="${m.codigo}">${m.descricao}</option>`).join('')}
                  </select>
                </label>
                <label style="font-size:11px;color:var(--text2);display:flex;flex-direction:column;gap:2px" title="Tipo de fornecimento do contrato: INTERCOMPANY (entre empresas do grupo) ou EXTERNO (terceiros).">Tipo de fornecimento
                  <select id="sel-forn-tipo-ana" style="height:26px;font-size:12px;width:100%" onchange="window._recarregar()">
                    <option value="">Todos</option>
                    <option value="INTERCOMPANY" ${_fornecimento === 'INTERCOMPANY' ? 'selected' : ''}>Intercompany</option>
                    <option value="EXTERNO" ${_fornecimento === 'EXTERNO' ? 'selected' : ''}>Externo</option>
                  </select>
                </label>
                <label style="font-size:11px;color:var(--text2);display:flex;flex-direction:column;gap:2px" title="Modalidade de frete do contrato: CIF (frete por conta do fornecedor) ou FOB (frete por nossa conta).">Frete
                  <select id="sel-frete-ana" style="height:26px;font-size:12px;width:100%" onchange="window._recarregar()">
                    <option value="">Todos</option>
                    <option value="CIF" ${_frete === 'CIF' ? 'selected' : ''}>CIF</option>
                    <option value="FOB" ${_frete === 'FOB' ? 'selected' : ''}>FOB</option>
                  </select>
                </label>
              </div>
              <div style="display:flex;justify-content:flex-end;margin-top:10px;padding-top:8px;border-top:0.5px solid var(--border2)">
                <button type="button" class="btn btn-sm" data-readonly-ok onclick="window._limparFiltrosAna()">Limpar filtros</button>
              </div>
            </div>
          </div>
        </div>

        <div style="width:1px;align-self:stretch;background:var(--border2)"></div>

        <!-- Modos de exibição: não mudam quais pedidos entram, só como são lidos. -->
        <div style="display:flex;align-items:center;gap:6px">
          <div style="display:flex;border:0.5px solid var(--border2);border-radius:6px;overflow:hidden">
            <button class="pt-btn" id="btn-conv-nat" data-readonly-ok onclick="window._setConv(false)">Nativo</button>
            <button class="pt-btn" id="btn-conv-eq" data-readonly-ok  onclick="window._setConv(true)">Eq. Eucalipto</button>
          </div>
          <div style="display:flex;border:0.5px solid var(--border2);border-radius:6px;overflow:hidden"
               title="No Realizado, Bruto é um valor estimado (líquido ÷ (1-alíquota)) — o KOB1 só fornece o valor líquido de fato">
            <button class="pt-btn" id="btn-preco-bruto" data-readonly-ok onclick="window._setModoPreco('bruto')">Bruto</button>
            <button class="pt-btn" id="btn-preco-net" data-readonly-ok   onclick="window._setModoPreco('net')">NET</button>
          </div>
          <div style="display:flex;border:0.5px solid var(--border2);border-radius:6px;overflow:hidden"
               title="Filtra cards, tabelas e gráficos para mostrar só o Planejado até o mês corrente (YTD) ou só o que ainda está no futuro (YTG) — Realizado não muda em YTD (já é sempre 'até agora') e fica zerado em YTG (não existe realizado no futuro)">
            <button class="pt-btn" id="btn-periodo-fy"  data-readonly-ok onclick="window._setFiltroPeriodo('fy')">FY</button>
            <button class="pt-btn" id="btn-periodo-ytd" data-readonly-ok onclick="window._setFiltroPeriodo('ytd')">YTD</button>
            <button class="pt-btn" id="btn-periodo-ytg" data-readonly-ok onclick="window._setFiltroPeriodo('ytg')">YTG</button>
          </div>
          <div style="display:flex;border:0.5px solid var(--border2);border-radius:6px;overflow:hidden"
               title="Consolidado junta numa linha só as filiais do mesmo contrato (ex.: F0006 entregue em 1001 e 1002 vira uma linha, com o custo unitário ponderado pelo volume das duas). Vale para a tabela Por fornecedor, o gráfico ao lado dela e o detalhamento. Os cards e os totais não mudam (é o mesmo dinheiro, só reagrupado) e os gráficos Por filial/Por material seguem abertos por filial.">
            <button class="pt-btn" id="btn-cons-filial" data-readonly-ok onclick="window._setConsolidado(false)">Por filial</button>
            <button class="pt-btn" id="btn-cons-contr"  data-readonly-ok onclick="window._setConsolidado(true)">Consolidado</button>
          </div>
        </div>
      </div>
    </div>

    <!-- Filtros ativos do painel, como etiquetas removíveis — some quando não há nenhum. -->
    <div id="ana-chips" style="display:none;padding:8px 20px 0;gap:6px;flex-wrap:wrap;align-items:center"></div>
    <div id="ana-content" style="flex:1;overflow-y:auto;overflow-x:hidden;padding:16px 20px;min-height:0">
      <div class="loading">Carregando...</div>
    </div>`;

  // Popular select de filial (pode estar vazio se cache ainda não carregou)
  await _popularFiltroFilialAna();
  document.getElementById('sel-grupo-ana').value = _grupoMaterial;
  document.getElementById('sel-mat-ana').value = _material;
  document.getElementById('sel-forn-tipo-ana').value = _fornecimento;
  document.getElementById('sel-frete-ana').value = _frete;
  // O handler inline do select roda antes (o evento sobe dele até o painel),
  // então o estado já está atualizado quando as etiquetas são montadas.
  document.getElementById('ana-filtros-pop').addEventListener('change', _renderChipsAna);
  _renderChipsAna();

  // Restaurar estado dos botões de período
  document.getElementById('btn-mes').classList.toggle('active', _periodo === 'mes');
  document.getElementById('btn-fy').classList.toggle('active',  _periodo === 'fy');
  document.getElementById('sel-mes-ana').style.display = _periodo === 'mes' ? '' : 'none';
  document.getElementById('sel-ano-ana').style.display = _periodo === 'mes' ? '' : 'none';
  document.getElementById('sel-fy-ana').style.display  = _periodo === 'fy'  ? '' : 'none';

  // Restaurar botões de conversão
  document.getElementById('btn-conv-nat').classList.toggle('active', !_convAtivo);
  document.getElementById('btn-conv-eq').classList.toggle('active',  _convAtivo);

  // Restaurar botões de modo de preço
  document.getElementById('btn-preco-bruto').classList.toggle('active', _modoPreco === 'bruto');
  document.getElementById('btn-preco-net').classList.toggle('active',   _modoPreco === 'net');

  // Restaurar botões de filtro de período
  document.getElementById('btn-periodo-fy').classList.toggle('active',  _filtroPeriodo === 'fy');
  document.getElementById('btn-periodo-ytd').classList.toggle('active', _filtroPeriodo === 'ytd');
  document.getElementById('btn-periodo-ytg').classList.toggle('active', _filtroPeriodo === 'ytg');

  // Restaurar botões de consolidação
  document.getElementById('btn-cons-filial').classList.toggle('active', !_consolidado);
  document.getElementById('btn-cons-contr').classList.toggle('active',   _consolidado);

  document.getElementById('sel-mes-ana').onchange = () => window._recarregar(true);
  // O rótulo de cada mês embute o ano ("Agosto/2026"): ao trocar o ano, os
  // rótulos acompanham, senão o select de mês continuava dizendo o ano antigo.
  document.getElementById('sel-ano-ana').onchange = (e) => {
    const ano = e.target.value;
    document.querySelectorAll('#sel-mes-ana option').forEach(o => {
      o.textContent = `${MESES_LABEL[Number(o.value)]}/${ano}`;
    });
    window._recarregar(true);
  };

  // Construir fatores de conversão a partir da lista já carregada
  _fatores = Object.fromEntries(
    listaMateriais.filter(m => m.fator_conversao != null).map(m => [m.codigo, m.fator_conversao])
  );
  _unidades = Object.fromEntries(listaMateriais.map(m => [m.codigo, m.unidade_medida]));

  window._setConv = (ativo) => {
    _convAtivo = ativo;
    screenState.set('ana:convAtivo', ativo);
    document.getElementById('btn-conv-nat').classList.toggle('active', !ativo);
    document.getElementById('btn-conv-eq').classList.toggle('active',  ativo);
    carregar({ reusar: true });
  };

  window._setModoPreco = (modo) => {
    _modoPreco = modo;
    screenState.set('ana:modoPreco', modo);
    document.getElementById('btn-preco-bruto').classList.toggle('active', modo === 'bruto');
    document.getElementById('btn-preco-net').classList.toggle('active',   modo === 'net');
    const titulo = document.getElementById('topbar-titulo');
    if (titulo) titulo.textContent = `Gestão de Custos de Entrada — ${modo === 'bruto' ? 'BRUTO' : 'NET'}`;
    carregar({ reusar: true });
  };

  window._setFiltroPeriodo = (p) => {
    _filtroPeriodo = p;
    screenState.set('ana:filtroPeriodo', p);
    document.getElementById('btn-periodo-fy').classList.toggle('active',  p === 'fy');
    document.getElementById('btn-periodo-ytd').classList.toggle('active', p === 'ytd');
    document.getElementById('btn-periodo-ytg').classList.toggle('active', p === 'ytg');
    carregar({ reusar: true });
  };

  // O drill NAO fecha ao trocar: ele tambem segue a consolidacao (o backend
  // recebe ?consolidado=1 e abre o contrato inteiro em vez de uma filial so'),
  // entao o toggle e' um recorte do MESMO fornecedor, nao outro fornecedor.
  window._setConsolidado = (v) => {
    _consolidado = !!v;
    screenState.set('ana:consolidado', _consolidado);
    document.getElementById('btn-cons-filial').classList.toggle('active', !_consolidado);
    document.getElementById('btn-cons-contr').classList.toggle('active',   _consolidado);
    carregar({ reusar: true });
  };

  window._setPeriodo = (p) => {
    // Trocar Mes <-> Ano fiscal NAO sai do detalhamento: o drill e' de um
    // fornecedor, e o periodo e' so' o recorte de tempo dele. Sair obrigava a
    // procurar o fornecedor na lista de novo a cada troca de recorte.
    // `_elemLancExp` zera: os lancamentos KOB1 expandidos sao daquele periodo.
    _periodo = p; _elemLancExp = {};
    screenState.set('ana:periodo', p);
    document.getElementById('btn-mes').classList.toggle('active', p==='mes');
    document.getElementById('btn-fy').classList.toggle('active',  p==='fy');
    document.getElementById('sel-mes-ana').style.display = p==='mes' ? '' : 'none';
    document.getElementById('sel-ano-ana').style.display = p==='mes' ? '' : 'none';
    document.getElementById('sel-fy-ana').style.display  = p==='fy'  ? '' : 'none';
    window._recarregar(true);
  };
  // `manterDrill`: os filtros de TEMPO (mes/ano/FY e o toggle Mes|Ano fiscal)
  // preservam o detalhamento aberto — mudam o recorte, nao o fornecedor. Os
  // filtros de ESCOPO (filial, material, grupo) continuam saindo do drill: eles
  // mudam quais pedidos existem, e o drill nem os envia ao backend (consolida
  // por contrato+filial do proprio pedido).
  window._recarregar = (manterDrill = false) => {
    _filial        = document.getElementById('sel-filial-ana')?.value || '';
    _grupoMaterial  = document.getElementById('sel-grupo-ana')?.value  || '';
    _material       = document.getElementById('sel-mat-ana')?.value    || '';
    _fornecimento   = document.getElementById('sel-forn-tipo-ana')?.value || '';
    screenState.set('ana:fornecimento', _fornecimento);
    _frete          = document.getElementById('sel-frete-ana')?.value || '';
    screenState.set('ana:frete', _frete);
    screenState.set('ana:mes',      document.getElementById('sel-mes-ana')?.value);
    screenState.set('ana:ano',      document.getElementById('sel-ano-ana')?.value);
    screenState.set('ana:filial',        _filial);
    screenState.set('ana:grupoMaterial', _grupoMaterial);
    screenState.set('ana:material',      _material);
    if (!manterDrill) _drill = null;
    _elemLancExp = {};
    carregar();
  };
  window._onGrupoAnaChange = () => {
    _grupoMaterial = document.getElementById('sel-grupo-ana')?.value || '';
    const selMat = document.getElementById('sel-mat-ana');
    const atual  = selMat?.value || '';
    const opcoes = listaMateriais.filter(m => !_grupoMaterial || m.grupo === _grupoMaterial);
    if (selMat) {
      selMat.innerHTML = '<option value="">Todos</option>' +
        opcoes.map(m => `<option value="${m.codigo}">${esc(m.descricao)}</option>`).join('');
      selMat.value = opcoes.some(m => m.codigo === atual) ? atual : '';
    }
    window._recarregar();
  };
  window._drillPedido   = (id) => { _drill = id; _elemLancExp = {}; carregar(); };
  window._voltarGeral   = () => { _drill = null; _elemLancExp = {}; carregar(); };
  window._toggleFornCols = (g) => {
    _colsForn[g] = !_colsForn[g];
    _applyFornColCss();
    document.querySelectorAll('[data-fcg]').forEach(btn => {
      const on = _colsForn[btn.dataset.fcg];
      btn.style.background   = on ? 'var(--blue)' : 'var(--bg2)';
      btn.style.color        = on ? '#fff'         : 'var(--text2)';
      btn.style.borderColor  = on ? 'var(--blue)'  : 'var(--border2)';
    });
  };
  window._toggleFornExpand = () => {
    const btn = document.getElementById('btn-forn-exp');
    if (!btn) return;
    const isExpanded = btn.getAttribute('data-exp') === '1';
    const outer = document.getElementById('forn-scroll');
    if (outer) {
      if (!isExpanded) {
        outer.dataset.mh = outer.style.maxHeight;
        outer.dataset.oy = outer.style.overflowY;
        outer.style.maxHeight = 'none';
        outer.style.overflowY = 'visible';
      } else {
        outer.style.maxHeight = outer.dataset.mh || '';
        outer.style.overflowY = outer.dataset.oy || '';
      }
    }
    document.querySelectorAll('.forn-scroll-group').forEach(el => {
      if (!isExpanded) {
        el.dataset.mh = el.style.maxHeight;
        el.dataset.oy = el.style.overflowY;
        el.style.maxHeight = 'none';
        el.style.overflowY = 'visible';
      } else {
        el.style.maxHeight = el.dataset.mh || '';
        el.style.overflowY = el.dataset.oy || '';
      }
    });
    btn.setAttribute('data-exp', isExpanded ? '0' : '1');
    btn.textContent = isExpanded ? '⊞ Expandir' : '⊟ Recolher';
  };
  window._sortFornBy    = (key) => {
    // Primeiro clique desce (dir = -1): toda coluna ordenável aqui é grandeza
    // (volume, custo, impacto, contribuição), e quem clica está procurando o
    // MAIOR — o maior desvio, quem mais puxou a média. Subir é o segundo
    // clique, para quem quer o outro extremo (a economia, não o estouro).
    if (_sortForn.key === key) { _sortForn.dir *= -1; }
    else { _sortForn.key = key; _sortForn.dir = -1; }
    const wrap = document.getElementById('forn-table-wrap');
    if (wrap && _fornCache.contratos) {
      wrap.innerHTML = _innerFornHtml(_fornCache.contratos, _fornCache.filial);
    }
  };

  if (_MODO_ESPELHO) _ligarAoVivo();
  await carregar();
}

// Espelho: redesenha a tela a cada célula salva na Projeção de Compra (que
// publica EV_PROJECAO_SALVA em outra janela, ver bus.js). Recarrega em vez de
// remontar: os filtros vivem no DOM da topbar (que não é recriada) e o
// drill-down é estado de MÓDULO, então tudo continua exatamente como o
// usuário deixou depois de cada atualização automática.
//
// O debounce cobre a rajada de saves de quem preenche vários meses seguidos:
// cada célula grava sozinha 800 ms depois de digitada, e sem isto uma
// sequência rápida dispararia um recálculo por célula — aqui mais caro que no
// COGS, porque cada carregar() também destrói e recria os gráficos.
let _desassinarAoVivo = null;
function _ligarAoVivo() {
  _desassinarAoVivo?.();
  const recarregar = debounce(() => {
    if (!document.getElementById('ana-content')) { _desassinarAoVivo?.(); return; }
    carregar();
  }, 500);
  _desassinarAoVivo = assinar(EV_PROJECAO_SALVA, (msg) => {
    // Só a visão de Ano fiscal está amarrada a uma safra; na de mês, o filtro
    // é mês/ano solto e um save de outra safra pode perfeitamente mexer no que
    // está na tela. Safra publicada não-numérica (a Projeção manda 'todas'
    // quando está com esse FY, e ali se edita 2026–2028 de uma vez) não diz
    // qual safra mudou — então redesenha, em vez de descartar o aviso.
    const safraSalva = Number(msg.ano_base);
    if (_periodo === 'fy' && Number.isFinite(safraSalva) && safraSalva !== 0 &&
        !_anosFY.includes(safraSalva)) return;
    recarregar();
  });
}

// ── Painel "Filtros" e etiquetas (mesmo desenho da Projeção de Compra) ───────
window._toggleAnaMenu = (id) => {
  const alvo = document.getElementById(id);
  if (!alvo) return;
  const abrir = alvo.style.display === 'none';
  document.querySelectorAll('.ana-pop').forEach(p => { p.style.display = 'none'; });
  if (abrir) alvo.style.display = '';
};

// Clique fora fecha o painel. Registrado uma vez — módulo ES é singleton.
document.addEventListener('mousedown', (e) => {
  if (!document.querySelector('.ana-pop')) return;
  if (e.target.closest('.ana-pop') || e.target.closest('[onclick*="_toggleAnaMenu"]')) return;
  document.querySelectorAll('.ana-pop').forEach(p => { p.style.display = 'none'; });
});

const _FILTROS_PAINEL_ANA = [
  ['sel-grupo-ana', 'Grupo'], ['sel-mat-ana', 'Material'],
  ['sel-forn-tipo-ana', 'Fornecimento'], ['sel-frete-ana', 'Frete'],
];

function _renderChipsAna() {
  const box = document.getElementById('ana-chips');
  const n   = document.getElementById('ana-filtros-n');
  if (!box) return;
  const ativos = _FILTROS_PAINEL_ANA
    .map(([id, nome]) => [document.getElementById(id), nome])
    .filter(([el]) => el?.value);
  if (n) n.textContent = ativos.length ? ` (${ativos.length})` : '';
  box.style.display = ativos.length ? 'flex' : 'none';
  box.innerHTML = '';
  ativos.forEach(([el, nome]) => {
    const chip = document.createElement('span');
    chip.style.cssText = 'display:inline-flex;align-items:center;gap:4px;font-size:11px;padding:2px 4px 2px 8px;'
      + 'border-radius:10px;background:var(--blue-light);color:var(--badge-blue-text);border:0.5px solid var(--blue-mid)';
    chip.textContent = `${nome}: ${el.selectedOptions?.[0]?.textContent?.trim() || el.value}`;
    const x = document.createElement('button');
    x.type = 'button';
    x.setAttribute('data-readonly-ok', '');
    x.title = 'Remover este filtro';
    x.textContent = '×';
    x.style.cssText = 'border:none;background:none;cursor:pointer;color:inherit;font-size:13px;line-height:1;padding:0 2px';
    // O change sobe até o painel, que redesenha as etiquetas.
    x.onclick = () => { el.value = ''; el.dispatchEvent(new Event('change', { bubbles: true })); };
    chip.appendChild(x);
    box.appendChild(chip);
  });
}

// Zera os quatro de uma vez e recarrega UMA vez — disparar o change de cada
// um faria uma requisição por filtro ligado.
window._limparFiltrosAna = () => {
  const els = _FILTROS_PAINEL_ANA.map(([id]) => document.getElementById(id)).filter(Boolean);
  if (!els.some(el => el.value)) return;
  els.forEach(el => { el.value = ''; });
  window._onGrupoAnaChange();   // sem grupo, a lista de material volta completa — e recarrega
  _renderChipsAna();
};

// ── Helpers de filtro ─────────────────────────────────────────────────────────

async function _popularFiltroFilialAna() {
  const sel = document.getElementById('sel-filial-ana');
  if (!sel) return;
  if (!window._app.filiaisCache?.length) {
    try { window._app.filiaisCache = await api.filiais.listar(); } catch {}
  }
  const filiais = (window._app.filiaisCache || []).filter(f => f.ativo !== false);
  sel.innerHTML = '<option value="">Todas</option>' +
    filiais.map(f => `<option value="${f.codigo}" title="${esc(f.nome || '')}">${f.codigo} — ${esc(f.sigla || f.nome || '')}</option>`).join('');
  sel.value = _filial;
}

// ── Modo de preço (Bruto/NET) ─────────────────────────────────────────────────
// Pares [campo NET, campo BRUTO] devolvidos pelo backend (core/views/analises.py)
// em toda estrutura que carrega valor Projetado — pedido, totais gerais,
// por_filial, por_material e evolucao.
const _PARES_BRUTO_PROJ = [
  ['custo_unit_proj', 'custo_unit_proj_bruto'],
  ['preco_unit_proj', 'preco_unit_proj_bruto'],
  ['custo_proj',       'custo_bruto_proj'],
  ['custo_proj_total', 'custo_bruto_proj'],
  ['custo_unit_proj_ytd', 'custo_unit_proj_bruto_ytd'],
  ['preco_unit_proj_ytd', 'preco_unit_proj_bruto_ytd'],
  ['custo_proj_ytd',       'custo_bruto_proj_ytd'],
  ['custo_proj_total_ytd', 'custo_bruto_proj_ytd'],
  ['custo_unit_proj_ytg', 'custo_unit_proj_bruto_ytg'],
  ['preco_unit_proj_ytg', 'preco_unit_proj_bruto_ytg'],
  ['custo_proj_ytg',       'custo_bruto_proj_ytg'],
  ['custo_proj_total_ytg', 'custo_bruto_proj_ytg'],
];
// Idem para o Realizado — aqui "BRUTO" é um bruto EQUIVALENTE (net / (1 -
// aliquota_elemento)), calculado no backend só para exibição: o KOB1 nunca
// fornece um valor bruto de fato, sempre líquido de PIS/COFINS.
const _PARES_BRUTO_REAL = [
  ['custo_unit_real', 'custo_unit_real_bruto'],
  ['preco_unit_real', 'preco_unit_real_bruto'],
  ['custo_real',        'custo_bruto_real'],
  ['custo_real_total',  'custo_bruto_real'],
];
// `valor` so' existe na cascata do drill — o par entra aqui para ela seguir o
// toggle como o resto do payload.
const _PARES_CASCATA = [['valor', 'valor_bruto']];
const _PARES_BRUTO = [...(_PARES_CASCATA), ..._PARES_BRUTO_PROJ, ..._PARES_BRUTO_REAL];

// Troca em cada objeto/array (recursivo) o valor NET pelo BRUTO quando
// _modoPreco==='bruto' — aplicado uma vez, logo após buscar os dados da API,
// pra que todo o resto da tela (gráficos, tabelas, KPIs, incluindo as
// cascatas geral/por grupo) já leia o valor certo sem precisar saber que
// existe um toggle. Isso funciona pro waterfall porque os totais "_bruto"
// são somas dos mesmos "_bruto" por elemento (ver core/views/analises.py) —
// Projetado e Realizado ficam na mesma base em qualquer modo, os deltas
// fecham a conta igual. "cascata" (drill de um pedido) fica de fora de
// propósito: o backend só calcula essa série em NET pra esse endpoint
// específico, sem par "_bruto" — ver analise_pedido em core/views/analises.py.
function _labelModoProj(base) {
  return `${base} ${_modoPreco === 'bruto' ? 'BRUTO' : 'NET'}`;
}

// Descritivo do recorte que a tela está mostrando: Mês ou Ano fiscal, mais o
// filtro FY/YTD/YTG. Os dois juntos, porque sozinhos enganam — "Agosto/2026"
// não diz se o Realizado foi zerado pelo YTG, e "YTD" não diz de qual ano.
//
// O MÊS é montado dos VALORES dos selects, não do texto da opção: o rótulo da
// opção embute o ano (`Agosto/2026`, ver o <select id="sel-mes-ana">) e só é
// reescrito no onchange do select de ano — os valores são a fonte segura. O FY sai das safras marcadas ("FY 2026/2027 (Abr–Mar)",
// "FY 25/26 + 26/27").
function _descritivoPeriodoAna() {
  let recorte;
  if (_periodo === 'mes') {
    const mes = Number(document.getElementById('sel-mes-ana')?.value);
    const ano = document.getElementById('sel-ano-ana')?.value || '';
    recorte = `${MESES_LABEL[mes] || '—'}/${ano}`;
  } else {
    recorte = _rotuloAnosFY();
  }

  // FY não vira badge: é o estado SEM recorte, e exibi-lo confundia o que o
  // período já diz. Em modo Ano fiscal saía "FY 2026/2027 (Abr–Mar) · FY", e
  // em modo Mês saía "Ago/2026 · FY", que se contradiz — mês ou FY?
  // Só YTD e YTG aparecem, porque esses sim são um corte dentro do período.
  const filtros = {
    ytd: ['YTD', 'Year To Date: do início do ano fiscal até o mês corrente, inclusive.'],
    // Vale dizer: em YTG o Realizado é zerado de propósito (ver
    // _CAMPOS_REAL_ZERAR_YTG). Sem esse aviso, as colunas de Realizado
    // zeradas parecem defeito.
    ytg: ['YTG', 'Year To Go: do próximo mês até o fim do ano fiscal. O Realizado aparece zerado — KOB1 só existe para mês já ocorrido.'],
  };
  const [curto, dica] = filtros[_filtroPeriodo] || ['', ''];
  return { recorte, filtro: curto, dica };
}

function _normalizarModoPreco(node) {
  if (node == null || typeof node !== 'object') return node;
  if (Array.isArray(node)) { node.forEach(_normalizarModoPreco); return node; }
  if (_modoPreco !== 'bruto') return node;
  for (const [net, bruto] of _PARES_BRUTO) {
    if (node[net] != null && node[bruto] != null) node[net] = node[bruto];
  }
  for (const k of Object.keys(node)) {
    if (node[k] && typeof node[k] === 'object') _normalizarModoPreco(node[k]);
  }
  return node;
}

// ── Filtro de período (FY / YTD / YTG) ──────────────────────────────────────
// Pares [campo FY, campo YTD, campo YTG] — mesmo mecanismo de
// _normalizarModoPreco (troca em cada objeto, recursivo), aplicado DEPOIS do
// toggle Bruto/NET (então lê o campo _ytd/_ytg já na base bruto/net certa,
// já que _agregar devolve os dois lados espelhados). Só o lado "Projetado"
// tem YTD/YTG de verdade — Realizado (KOB1) só existe pro passado, então em
// YTD ele já É o próprio FY (não troca) e em YTG é sempre zero (zerado
// explicitamente abaixo, ver _CAMPOS_REAL_ZERAR_YTG).
const _PARES_PERIODO_PROJ = [
  ['custo_unit_proj',       'custo_unit_proj_ytd',       'custo_unit_proj_ytg'],
  ['custo_unit_proj_bruto', 'custo_unit_proj_bruto_ytd', 'custo_unit_proj_bruto_ytg'],
  ['preco_unit_proj',       'preco_unit_proj_ytd',       'preco_unit_proj_ytg'],
  ['preco_unit_proj_bruto', 'preco_unit_proj_bruto_ytd', 'preco_unit_proj_bruto_ytg'],
  ['custo_proj',            'custo_proj_ytd',            'custo_proj_ytg'],
  ['custo_bruto_proj',      'custo_bruto_proj_ytd',      'custo_bruto_proj_ytg'],
  ['custo_proj_total',      'custo_proj_total_ytd',      'custo_proj_total_ytg'],
  ['total_vol_proj',        'total_vol_proj_ytd',        'total_vol_proj_ytg'],
  ['vol_proj',               'vol_proj_ytd',              'vol_proj_ytg'],
  ['vol_proj_total',         'vol_proj_total_ytd',        'vol_proj_total_ytg'],
];
const _CAMPOS_REAL_ZERAR_YTG = [
  'custo_unit_real', 'custo_unit_real_bruto', 'preco_unit_real', 'preco_unit_real_bruto',
  'custo_real', 'custo_bruto_real', 'custo_real_total',
  'total_vol_real', 'vol_real', 'vol_real_total',
];
function _aplicarFiltroPeriodo(node) {
  if (node == null || typeof node !== 'object') return node;
  if (Array.isArray(node)) { node.forEach(_aplicarFiltroPeriodo); return node; }
  if (_filtroPeriodo !== 'fy') {
    for (const [fy, ytd, ytg] of _PARES_PERIODO_PROJ) {
      const alvo = _filtroPeriodo === 'ytd' ? ytd : ytg;
      if (node[fy] != null && node[alvo] != null) node[fy] = node[alvo];
    }
    if (_filtroPeriodo === 'ytg') {
      for (const campo of _CAMPOS_REAL_ZERAR_YTG) {
        if (node[campo] != null) node[campo] = 0;
      }
    }
  }
  for (const k of Object.keys(node)) {
    if (k === 'cascata') continue;
    if (node[k] && typeof node[k] === 'object') _aplicarFiltroPeriodo(node[k]);
  }
  return node;
}

// evolucao (série mensal, só em analise_fy) não tem campo _ytd/_ytg — filtra
// os próprios meses da série (mesmo corte: mês corrente entra no YTD).
function _filtrarEvolucaoPeriodo(evolucao) {
  if (_filtroPeriodo === 'fy' || !evolucao) return evolucao;
  const hoje = new Date();
  const hojeMes = new Date(hoje.getFullYear(), hoje.getMonth());
  return evolucao.filter(m => {
    const anterior = new Date(m.ano, m.mes - 1) <= hojeMes;
    return _filtroPeriodo === 'ytd' ? anterior : !anterior;
  });
}

// ── Consolidação por contrato (toggle "Consolidado") ────────────────────────
// Junta numa linha só as linhas do mesmo contrato que estão em filiais
// diferentes: "F0006" entregue em 1001 e 1002 vira uma linha com o custo do
// contrato inteiro. Roda no CLIENTE, sobre `data.pedidos` já normalizado, por
// dois motivos: `data.pedidos` continua por filial para os gráficos "Por
// filial" (que precisam da abertura que esta função justamente apaga), e
// rodando depois de _normalizarModoPreco/_aplicarFiltroPeriodo só há UM par
// de campos por medida para somar — o já resolvido na base (Bruto/NET) e no
// recorte (FY/YTD/YTG) que a tela mostra.
//
// O drill não passa por aqui: ele refaz a mesma consolidação no backend
// (?consolidado=1 → analises.py::_consolidar_por_destino com por_contrato).

// Espelha analises.py::_chave_consolidada — as duas TÊM de agrupar igual, ou o
// drill abriria um conjunto diferente do da linha clicada. JUR e não
// contrato_id porque "F0006" é o que o usuário chama de contrato e um mesmo
// JUR pode estar quebrado em vários Contrato; material junto porque JUR com
// materiais de unidades diferentes não pode somar volume (m³ com TO daria um
// R$/un. sem significado). Sem JUR (SPOT), cai no próprio contrato.
function _chaveConsolidada(c) {
  const jur = (c.numero_jur || '').trim();
  return `${jur || '#' + c.contrato_id}|${c.material_codigo || ''}`;
}

// Só R$ e volume somam. Todo unitário é RECALCULADO da soma (Σ R$ ÷ Σ volume,
// que é a média ponderada) — nunca a média dos unitários das filiais, que
// daria peso igual a uma filial de 200 m³ e a uma de 20 mil.
const _SOMA_LINHA = ['total_vol_proj', 'total_vol_real', 'total_vol_proj_ytd', 'total_vol_proj_ytg',
                     'custo_proj_total', 'custo_real_total', 'custo_proj_total_ytd', 'custo_proj_total_ytg'];
const _SOMA_ELEM  = ['custo_proj', 'custo_real', 'custo_proj_ytd', 'custo_proj_ytg'];

function _consolidarPorContrato(linhas) {
  const grupos = new Map();
  for (const c of (linhas || [])) {
    const k = _chaveConsolidada(c);
    let g = grupos.get(k);
    if (!g) {
      // Cópia: os campos somados são zerados aqui e a linha original continua
      // viva alimentando os gráficos Por filial/Por material.
      g = { ...c, filiais: [], por_elemento: (c.por_elemento || []).map(e => ({ ...e })) };
      _SOMA_LINHA.forEach(f => { g[f] = 0; });
      g.por_elemento.forEach(e => _SOMA_ELEM.forEach(f => { e[f] = 0; }));
      grupos.set(k, g);
    }
    _SOMA_LINHA.forEach(f => { g[f] += c[f] || 0; });
    (c.por_elemento || []).forEach((e, i) => {
      const ge = g.por_elemento[i];
      if (ge) _SOMA_ELEM.forEach(f => { ge[f] += e[f] || 0; });
    });
    if (c.filial && !g.filiais.includes(c.filial)) g.filiais.push(c.filial);
  }

  const un = (rs, vol) => (vol > 0 ? rs / vol : 0);
  return [...grupos.values()].map(g => {
    const vP = g.total_vol_proj, vR = g.total_vol_real;
    const vYtd = g.total_vol_proj_ytd, vYtg = g.total_vol_proj_ytg;
    g.filiais.sort();
    // A coluna "Filial" passa a dizer QUAIS filiais entraram na conta.
    g.filial = g.filiais.join('+');
    g.custo_unit_proj     = un(g.custo_proj_total,     vP);
    g.custo_unit_real     = un(g.custo_real_total,     vR);
    g.custo_unit_proj_ytd = un(g.custo_proj_total_ytd, vYtd);
    g.custo_unit_proj_ytg = un(g.custo_proj_total_ytg, vYtg);
    g.por_elemento.forEach(e => {
      e.preco_unit_proj     = un(e.custo_proj,     vP);
      e.preco_unit_real     = un(e.custo_real,     vR);
      e.preco_unit_proj_ytd = un(e.custo_proj_ytd, vYtd);
      e.preco_unit_proj_ytg = un(e.custo_proj_ytg, vYtg);
    });
    return g;
  });
}

// ── Loader principal ──────────────────────────────────────────────────────────

// Última resposta CRUA do backend (antes de _normalizarModoPreco/
// _aplicarFiltroPeriodo, que reescrevem o payload no lugar). Os toggles
// Eq. Eucalipto, Bruto/NET, FY/YTD/YTG e Consolidado — e a troca de tema — só
// transformam no cliente o MESMO dado: com `reusar`, carregar() refaz essas
// transformações sobre uma cópia em vez de pedir ao backend o payload inteiro
// de novo (em "Total" eram segundos de recálculo a cada clique). A chave é a
// requisição exata, então qualquer filtro, período ou drill diferente busca de
// novo; filtros, espelho (ao vivo) e entrada na tela nunca reaproveitam.
let _ultimaResp = null;   // { chave, data }

async function _buscarAnalise(chave, buscar, reusar) {
  if (reusar && _ultimaResp?.chave === chave) return structuredClone(_ultimaResp.data);
  const data = await buscar();
  _ultimaResp = { chave, data: structuredClone(data) };
  return data;
}

async function carregar({ reusar = false } = {}) {
  destroyCharts();
  const content = document.getElementById('ana-content');
  if (!content) return;
  content.innerHTML = '<div class="loading">Calculando...</div>';

  const filial   = document.getElementById('sel-filial-ana')?.value || '';
  _filial = filial;
  const grupo    = document.getElementById('sel-grupo-ana')?.value  || '';
  _grupoMaterial = grupo;
  const material = document.getElementById('sel-mat-ana')?.value    || '';
  _material = material;

  // No espelho, todo GET leva ao_vivo=1 pra ler do banco de REDE em vez da
  // cópia local (ver core/middleware.py::forcar_leitura_rede) — sem isso a
  // tela redesenharia com o número de ANTES da edição feita na Projeção.
  const base = _MODO_ESPELHO ? { ao_vivo: 1 } : {};

  try {
    if (_drill) {
      const params = { ...base, periodo: _periodo };
      if (_consolidado) params.consolidado = 1;
      if (_periodo === 'mes') {
        params.mes = document.getElementById('sel-mes-ana').value;
        params.ano = document.getElementById('sel-ano-ana').value;
      } else {
        Object.assign(params, _paramsFY());
      }
      const data = await _buscarAnalise(`pedido|${_drill}|${JSON.stringify(params)}`,
                                        () => api.analises.pedido(_drill, params), reusar);
      _normalizarModoPreco(data);
      _aplicarFiltroPeriodo(data);
      renderDrill(data, content);
    } else if (_periodo === 'mes') {
      const params = { ...base,
                       mes: document.getElementById('sel-mes-ana').value,
                       ano: document.getElementById('sel-ano-ana').value };
      if (filial)   params.filial   = filial;
      if (grupo)    params.grupo    = grupo;
      if (material) params.material = material;
      if (_fornecimento) params.fornecimento = _fornecimento;
      if (_frete)        params.frete        = _frete;
      const data = await _buscarAnalise(`mes|${JSON.stringify(params)}`,
                                        () => api.analises.mes(params), reusar);
      _normalizarModoPreco(data);
      _aplicarFiltroPeriodo(data);
      renderGeral(data, content);
    } else {
      const params = { ...base };
      if (filial)   params.filial   = filial;
      if (grupo)    params.grupo    = grupo;
      if (material) params.material = material;
      if (_fornecimento) params.fornecimento = _fornecimento;
      if (_frete)        params.frete        = _frete;
      const { ano_base: anoFY, anos } = _paramsFY();
      params.anos = anos;
      const data = await _buscarAnalise(`fy|${anoFY}|${JSON.stringify(params)}`,
                                        () => api.analises.fy(anoFY, params), reusar);
      _normalizarModoPreco(data);
      _aplicarFiltroPeriodo(data);
      data.evolucao = _filtrarEvolucaoPeriodo(data.evolucao);
      renderGeralFY(data, content);
    }
  } catch (e) {
    content.innerHTML = `<div class="empty-state text-muted">Erro: ${e.message}</div>`;
  }
}

// ── Visão geral — mês ─────────────────────────────────────────────────────────

function _alertaRealizado(totais) {
  if (totais.vol_real_total > 0 || totais.custo_real_total > 0) return '';
  return `<div style="padding:10px 14px;background:var(--amber-light);border:1px solid var(--amber);border-radius:6px;
                      font-size:12px;color:var(--badge-amber-text);margin-bottom:10px;display:flex;align-items:flex-start;gap:8px">
    <span style="font-size:16px;flex-shrink:0">⚠</span>
    <div>
      <strong>Realizado zerado</strong> — O KOB1 não encontrou lançamentos vinculados a estes pedidos.<br>
      Verifique se os pedidos na grade têm <strong>Ordens de Produção SAP</strong> cadastradas
      (tela Contratos → editar pedido → campo "Ordens de produção").
    </div>
  </div>`;
}

function _inferirMaterialEfetivo(data) {
  // Se já há filtro de material, usa ele
  if (_material) { _materialEfetivo = _material; return; }
  // Se todos os contratos têm o mesmo material, usa esse como efetivo
  const mats = [...new Set((data.pedidos || []).map(p => p.material_codigo).filter(Boolean))];
  _materialEfetivo = mats.length === 1 ? mats[0] : '';
}

function renderGeral(data, content) {
  const uAgg = esc(labelUnidadeAgregada());
  _inferirMaterialEfetivo(data);
  const t = data.totais;
  const volsEq = _computeVolsEq(data.por_material);
  // Tabela e gráfico "Por fornecedor" seguem o toggle Consolidado; os demais
  // continuam em `data.pedidos` (por filial) — "Por filial" precisa da
  // abertura que a consolidação apaga, e os cards/totais não mudam com ela
  // (os R$ são os mesmos, só reagrupados).
  const linhasForn = _consolidado ? _consolidarPorContrato(data.pedidos) : data.pedidos;
  content.innerHTML = `
    ${_alertaRealizado(t)}
    ${metricasHtml(t, false, null, volsEq, data.por_material)}
    <!-- Custo por elemento e, abaixo, Por material: empilhadas e centralizadas
         em 70% da largura. -->
    <div style="display:flex;flex-direction:column;gap:10px;width:70%;margin:0 auto 10px">
      <div class="card" style="min-width:0">
        <div class="card-title">Custo por elemento</div>
        <div style="overflow-x:auto">${tabelaElementosSimples(t.por_elemento, data.por_material)}</div>
      </div>
      <div class="card" style="min-width:0">
        <div class="card-title">Por material</div>
        <div style="overflow-x:auto">${tabelaMaterialHtml(data.por_material)}</div>
      </div>
    </div>
    <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-bottom:10px">
      <div class="card">
        <div class="card-title">R$/${uAgg} por elemento (geral)</div>
        <div style="height:185px"><canvas id="chart-bar-geral"></canvas></div>
      </div>
      <div class="card">
        <div class="card-title">${_labelModoProj('Cascata planejado → realizado')} (R$/${uAgg})</div>
        <div style="height:185px"><canvas id="chart-wf-geral"></canvas></div>
      </div>
    </div>
    <div class="card" style="margin-bottom:10px">
      <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:12px">
        <div class="card-title" style="margin-bottom:0">Por fornecedor</div>
        <button id="btn-forn-exp" data-exp="0" data-readonly-ok onclick="window._toggleFornExpand()"
          style="font-size:11px;padding:3px 10px;height:24px;border:1px solid var(--border2);
                 border-radius:var(--radius);background:var(--bg2);color:var(--text2);cursor:pointer">
          ⊞ Expandir
        </button>
      </div>
      ${tabelaContratosHtml(linhasForn, _filial)}
    </div>
    <div class="card" style="margin-bottom:10px">
      <div class="card-title">Custo unitário por fornecedor — R$/${uAgg} (planejado vs real.)</div>
      <div style="height:${linhasForn.length * 50 + 60}px"><canvas id="chart-forn-stack"></canvas></div>
    </div>
    ${data.por_filial?.length > 1 ? grupoCard('Por filial', 'chart-bar-filial', 'chart-wf-filial', labelUnidadeAgregada()) : ''}
    ${data.por_material?.length > 1 ? grupoCard('Por material', 'chart-bar-material', 'chart-wf-material', labelUnidadeAgregada()) : ''}`;

  requestAnimationFrame(() => {
    renderBarElemGeral(t.por_elemento, 'chart-bar-geral', data.por_material);
    renderCascataGeral(t, 'chart-wf-geral', data.por_material);
    renderFornStackHoriz(linhasForn, 'chart-forn-stack');
    if (data.por_filial?.length > 1)    renderGrupoCharts(data.por_filial,   'chart-bar-filial',   'chart-wf-filial',   data.pedidos, 'filial');
    if (data.por_material?.length > 1)  renderGrupoCharts(data.por_material, 'chart-bar-material', 'chart-wf-material', data.pedidos, 'material_codigo');
  });
}

// ── Visão geral — FY ──────────────────────────────────────────────────────────

function renderGeralFY(data, content) {
  const uAgg = esc(labelUnidadeAgregada());
  _inferirMaterialEfetivo(data);
  const t = data.totais;
  const volsEq = _computeVolsEq(data.por_material);
  // Ver renderGeral: só a tabela e o gráfico "Por fornecedor" consolidam.
  const linhasForn = _consolidado ? _consolidarPorContrato(data.pedidos) : data.pedidos;
  // Várias safras marcadas (ano_base 0) trazem dezenas de meses — um ponto por
  // mês vira um pente ilegível. Ali cada ponto passa a ser uma SAFRA; com um FY
  // escolhido, a série continua mensal.
  const porSafra = !data.ano_base;
  // Rótulo das safras que o payload de fato cobre (não o estado do seletor, que
  // pode ter mudado enquanto a resposta vinha).
  const rotuloFY = data.anos?.length ? _rotuloAnosFY(data.anos) : 'Total';
  const serieEv  = porSafra ? _agruparEvolucaoPorFY(data.evolucao) : (data.evolucao || []);
  const rotuloEv = porSafra ? 'Evolução por safra' : 'Evolução mensal';
  content.innerHTML = `
    ${_alertaRealizado(t)}
    ${metricasHtml(t, true, rotuloFY, volsEq, data.por_material)}
    <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-bottom:10px">
      <div class="card">
        <div class="card-title">${rotuloEv} — volume (${_convAtivo && _material ? 'm³ eq.' : 'm³'})</div>
        <div style="height:185px"><canvas id="chart-fy-vol"></canvas></div>
      </div>
      <div class="card">
        <div class="card-title">${rotuloEv} — custo unitário (R$/${uAgg})</div>
        <div style="height:185px"><canvas id="chart-fy-cost"></canvas></div>
      </div>
    </div>
    <!-- Custo por elemento e, abaixo, Por material: empilhadas e centralizadas
         em 70% da largura. -->
    <div style="display:flex;flex-direction:column;gap:10px;width:70%;margin:0 auto 10px">
      <div class="card" style="min-width:0">
        <div class="card-title">Custo por elemento</div>
        <div style="overflow-x:auto">${tabelaElementosSimples(t.por_elemento, data.por_material)}</div>
      </div>
      <div class="card" style="min-width:0">
        <div class="card-title">Por material — acumulado ${esc(rotuloFY)}</div>
        <div style="overflow-x:auto">${tabelaMaterialHtml(data.por_material)}</div>
      </div>
    </div>
    <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-bottom:10px">
      <div class="card">
        <div class="card-title">R$/${uAgg} por elemento (geral)</div>
        <div style="height:185px"><canvas id="chart-bar-geral"></canvas></div>
      </div>
      <div class="card">
        <div class="card-title">${_labelModoProj('Cascata planejado → realizado')} (R$/${uAgg})</div>
        <div style="height:185px"><canvas id="chart-wf-geral"></canvas></div>
      </div>
    </div>
    <div class="card" style="margin-bottom:10px">
      <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:12px">
        <div class="card-title" style="margin-bottom:0">Por fornecedor — acumulado ${esc(rotuloFY)}</div>
        <button id="btn-forn-exp" data-exp="0" data-readonly-ok onclick="window._toggleFornExpand()"
          style="font-size:11px;padding:3px 10px;height:24px;border:1px solid var(--border2);
                 border-radius:var(--radius);background:var(--bg2);color:var(--text2);cursor:pointer">
          ⊞ Expandir
        </button>
      </div>
      ${tabelaContratosHtml(linhasForn, _filial)}
    </div>
    <div class="card" style="margin-bottom:10px">
      <div class="card-title">Custo unitário por fornecedor — R$/${uAgg} (planejado vs real.)</div>
      <div style="height:${linhasForn.length * 50 + 60}px"><canvas id="chart-forn-stack"></canvas></div>
    </div>
    ${data.por_filial?.length > 1 ? grupoCard('Por filial', 'chart-bar-filial', 'chart-wf-filial', labelUnidadeAgregada()) : ''}
    ${data.por_material?.length > 1 ? grupoCard('Por material', 'chart-bar-material', 'chart-wf-material', labelUnidadeAgregada()) : ''}`;

  requestAnimationFrame(() => {
    const fyLabels = serieEv.map(_rotuloPontoEvolucao);
    const fyLegend = { legend: { labels: { color: tc(), font: { size: 11 }, boxWidth: 10 } }, datalabels: {} };
    const gcol = isDark() ? 'rgba(255,255,255,0.06)' : 'rgba(0,0,0,0.06)';
    const dl = (fmt) => ({
      anchor: 'end', align: 'top', display: true,
      color: '#fff', backgroundColor: 'rgba(30,30,30,0.72)',
      borderRadius: 3, padding: { top: 2, bottom: 2, left: 5, right: 5 },
      font: { size: 10, weight: 'bold' },
      formatter: v => v == null ? null : fmt(v),
    });
    const fmtVol  = v => Number(v).toLocaleString('pt-BR', { maximumFractionDigits: 0 });
    const fmtCost = v => 'R$ ' + Number(v).toFixed(2).replace('.', ',');

    const ctx = document.getElementById('chart-fy-vol');
    if (ctx && window.Chart) {
      _charts['fy-vol'] = new window.Chart(ctx, {
        type: 'bar',
        data: { labels: fyLabels,
          datasets: [
            {
              label:'Realizado', type:'bar',
              data: serieEv.map(m => _mesEq(m, 'real').vol),
              backgroundColor:COR_REALIZADO, borderRadius:3,
              datalabels: dl(fmtVol),
            },
            {
              label:'Planejado', type:'line',
              data: serieEv.map(m => _mesEq(m, 'proj').vol),
              borderColor:'#E2813A', backgroundColor:'transparent',
              pointBackgroundColor:'#E2813A', pointRadius:3,
              tension:0.3, borderWidth:2,
              datalabels: dl(fmtVol),
            },
          ]},
        options: { ...chartOpts(), plugins: fyLegend },
        plugins: [window.ChartDataLabels],
      });
    }

    const ctxCost = document.getElementById('chart-fy-cost');
    if (ctxCost && window.Chart) {
      _charts['fy-cost'] = new window.Chart(ctxCost, {
        type: 'bar',
        data: { labels: fyLabels,
          datasets: [
            {
              label:'Realizado', type:'bar',
              data: serieEv.map(m => _mesEq(m, 'real').unit),
              backgroundColor:COR_REALIZADO, borderRadius:3,
              datalabels: dl(fmtCost),
            },
            {
              label:'Planejado', type:'line',
              data: serieEv.map(m => _mesEq(m, 'proj').unit),
              borderColor:'#E2813A', backgroundColor:'transparent',
              pointBackgroundColor:'#E2813A', pointRadius:3,
              tension:0.3, borderWidth:2,
              datalabels: dl(fmtCost),
            },
          ]},
        options: { ...chartOpts(),
          plugins: fyLegend,
          scales: {
            x: { ticks: { color: tc(), font: { size: 10 } }, grid: { color: gcol } },
            y: { ticks: { color: tc(), font: { size: 10 }, callback: v => 'R$ ' + Number(v).toFixed(2).replace('.', ',') }, grid: { color: gcol } },
          },
        },
        plugins: [window.ChartDataLabels],
      });
    }

    renderBarElemGeral(t.por_elemento, 'chart-bar-geral', data.por_material);
    renderCascataGeral(t, 'chart-wf-geral', data.por_material);
    renderFornStackHoriz(linhasForn, 'chart-forn-stack');
    if (data.por_filial?.length > 1)    renderGrupoCharts(data.por_filial,   'chart-bar-filial',   'chart-wf-filial',   data.pedidos, 'filial');
    if (data.por_material?.length > 1)  renderGrupoCharts(data.por_material, 'chart-bar-material', 'chart-wf-material', data.pedidos, 'material_codigo');
  });
}

// ── Drill por contrato ────────────────────────────────────────────────────────

// Linha de cards com cards opcionais (volume colheita / volume fiscal): o
// número de colunas acompanha os cards VISÍVEIS, senão sobra buraco.
function _ajustarColunasCards(row) {
  if (!row) return;
  const n = [...row.children].filter(c => c.style.display !== 'none').length;
  row.style.gridTemplateColumns = `repeat(${n},minmax(0,1fr))`;
}

// Só exibição: esconde o card sem recarregar o drill.
window._toggleVolColheita = (mostrar) => {
  _mostrarColheita = mostrar;
  screenState.set('ana:mostrarColheita', mostrar);
  const card = document.getElementById('card-vol-colheita');
  if (card) card.style.display = mostrar ? '' : 'none';
  _ajustarColunasCards(document.getElementById('drill-metricas'));
};

// Card "Volume fiscal (ZCP015)" — Peso na Nota Fiscal dos mesmos pedidos. Vale
// para os totalizadores E o detalhamento (um estado só); oculto por padrão.
window._toggleVolFiscal = (mostrar) => {
  _mostrarFiscal = mostrar;
  screenState.set('ana:mostrarFiscal', mostrar);
  document.querySelectorAll('.card-vol-fiscal').forEach(c => {
    c.style.display = mostrar ? '' : 'none';
    _ajustarColunasCards(c.parentElement);
  });
  document.querySelectorAll('.chk-vol-fiscal').forEach(chk => { chk.checked = mostrar; });
};

function _chkVolFiscalHtml(estiloExtra = '') {
  return `<label style="display:flex;align-items:center;gap:5px;font-size:12px;color:var(--text2);cursor:pointer;white-space:nowrap;${estiloExtra}"
             title="Mostra ou oculta o card Volume fiscal (ZCP015 · Peso na Nota Fiscal)">
        <input type="checkbox" class="chk-vol-fiscal" data-readonly-ok ${_mostrarFiscal ? 'checked' : ''}
               onchange="window._toggleVolFiscal(this.checked)">
        Mostrar volume fiscal
      </label>`;
}

function renderDrill(data, content) {
  const uMat = esc(labelUnidade(data.material_codigo));
  // Para o drill de fornecedor, o material é sempre específico
  _materialEfetivo = data.material_codigo || _material || '';
  const pct = data.total_vol_proj > 0 ? (data.total_vol_real/data.total_vol_proj*100).toFixed(1) : '—';
  const aliq = (data.aliquota_imposto * 100).toFixed(2);

  content.innerHTML = `
    <div style="display:flex;align-items:center;gap:8px;margin-bottom:20px;${_LARG_DETALHE}">
      <button class="btn btn-sm" data-readonly-ok onclick="window._voltarGeral()">← Voltar</button>
      <div>
        <span style="font-weight:500;font-size:14px">${esc(data.fornecedor_nome)}</span>
        ${data.fazenda ? `<span style="font-weight:400;font-size:13px;color:var(--text2);margin-left:6px">/ ${esc(data.fazenda)}</span>` : ''}
        <span class="badge badge-blue" style="margin-left:6px">${esc(data.filial)}</span>
        <span style="margin-left:6px;font-size:11px;color:var(--text3)">PIS/COFINS ${aliq}%</span>
        ${data.fator_conversao && _convAtivo ? `<span style="margin-left:6px;font-size:11px;background:var(--blue-light);color:var(--badge-blue-text);padding:2px 6px;border-radius:10px" title="Fator de conversão do material (m³ eq. por unidade bruta): em Eq. Eucalipto o volume multiplica por ele e o preço divide, o que preserva o R$">fator ${data.fator_conversao} m³ eq./un.</span>` : ''}
        <div style="font-size:12px;color:var(--text2);margin-top:2px">${esc(data.material_descricao)} · ${esc(data.numero_contrato)}</div>
        ${(() => { const d = _descritivoPeriodoAna(); return `
        <div style="font-size:14px;color:var(--text2);margin-top:5px">
          Período: <strong style="color:var(--text)">${esc(d.recorte)}</strong>
          ${d.filtro ? `· <span class="badge" style="background:var(--bg2);color:var(--text);font-size:13px;font-weight:600"
                  title="${esc(d.dica)}">${esc(d.filtro)}</span>` : ''}
          · <strong style="color:var(--text)"
                    title="Preço na base ${_modoPreco === 'bruto' ? 'BRUTA' : 'NET (sem PIS/COFINS)'}">${_modoPreco === 'bruto' ? 'BRUTO' : 'NET'}</strong>
        </div>`; })()}
      </div>
      <div style="margin-left:auto;align-self:flex-start;margin-top:4px;display:flex;flex-direction:column;gap:4px;align-items:flex-end">
        <label style="display:flex;align-items:center;gap:5px;font-size:12px;color:var(--text2);cursor:pointer;white-space:nowrap"
               title="Mostra ou oculta o card Volume colheita (KOB1 · Serviços agrícolas)">
          <input type="checkbox" id="chk-vol-colheita" data-readonly-ok ${_mostrarColheita ? 'checked' : ''}
                 onchange="window._toggleVolColheita(this.checked)">
          Mostrar volume colheita
        </label>
        ${_chkVolFiscalHtml()}
      </div>
    </div>

    <div id="drill-metricas" class="metric-row" style="margin-bottom:12px;grid-template-columns:repeat(${4 + (_mostrarFiscal ? 1 : 0) + (_mostrarColheita ? 1 : 0)},minmax(0,1fr));${_LARG_DETALHE}">
      <div class="metric"><div class="metric-label">Volume planejado</div><div class="metric-value">${fmtNum(converterVol(data.total_vol_proj, data.material_codigo))} ${labelUnidade(data.material_codigo)}</div></div>
      <div class="metric"><div class="metric-label">Volume realizado (KOB1)</div><div class="metric-value">${fmtNum(converterVol(data.total_vol_real, data.material_codigo))} ${labelUnidade(data.material_codigo)}</div><div class="metric-sub" style="color:${data.total_vol_real>=data.total_vol_proj?'var(--green)':'var(--red)'}">${pct !== '—' ? pct+'%' : '—'}</div></div>
      <div class="metric card-vol-fiscal" style="${_mostrarFiscal ? '' : 'display:none'}" title="Peso na Nota Fiscal da ZCP015 (volume faturado, na escala de m³) dos mesmos pedidos e filiais, pelo mês da pesagem">
        <div class="metric-label">Volume fiscal (ZCP015)</div>
        <div class="metric-value">${fmtNum(converterVol(data.total_vol_fiscal || 0, data.material_codigo))} ${labelUnidade(data.material_codigo)}</div>
        <div class="metric-sub">${data.total_vol_real > 0 ? ((data.total_vol_fiscal || 0) / data.total_vol_real * 100).toFixed(1) + '% do realizado KOB1' : 'Peso na nota fiscal'}</div>
      </div>
      <div class="metric" id="card-vol-colheita" style="${_mostrarColheita ? '' : 'display:none'}" title="Quantidade da classe 40120616 (Serviços agrícolas) no KOB1 — o mesmo volume do Total Geral da abertura do elemento Colheita. Na unidade do KOB1: não muda com o toggle Eq. Eucalipto.">
        <div class="metric-label">Volume colheita</div>
        <div class="metric-value">${data.vol_colheita ? `${fmtNum(data.vol_colheita)} ${esc(data.unidade_colheita === 'M3' ? 'm³' : (data.unidade_colheita || ''))}` : '—'}</div>
        <div class="metric-sub">KOB1 · Serviços agrícolas</div>
      </div>
      <div class="metric">
        <div class="metric-label">${_labelModoProj('Custo unit. planejado')}</div>
        <div class="metric-value">R$ ${fmtDec(aplicarConv(data.custo_unit_proj, data.material_codigo))}/${labelUnidade(data.material_codigo)}</div>
        <div class="metric-sub">${fmtRS(data.custo_proj_total)} ${convInfo(data.material_codigo)}</div>
      </div>
      <div class="metric">
        <div class="metric-label">${_labelModoProj('Custo unit. real.')}</div>
        <div class="metric-value">R$ ${fmtDec(aplicarConv(data.custo_unit_real, data.material_codigo))}/${labelUnidade(data.material_codigo)}</div>
        <div class="metric-sub" style="color:${data.custo_real_total > data.custo_proj_total ? 'var(--red)':'var(--green)'}">
          ${fmtRS(data.custo_real_total)} (${deltaRs(data.custo_real_total, data.custo_proj_total)})
        </div>
      </div>
    </div>

    <div style="background:var(--border);height:0.5px;margin-bottom:12px;${_LARG_DETALHE}"></div>

    <div class="card" style="margin-bottom:10px;${_LARG_DETALHE}">
      <div class="card-title">Detalhe por elemento — R$/${uMat}
        <span style="font-weight:600;font-size:13px;color:var(--text2);margin-left:6px">${(() => {
          const d = _descritivoPeriodoAna();
          const partes = [d.recorte, d.filtro, _modoPreco === 'bruto' ? 'BRUTO' : 'NET'];
          return esc(partes.filter(Boolean).join(' · '));
        })()}</span>
      </div>
      ${tabelaElementosDetalheHtml(data.por_elemento, data.material_codigo)}
    </div>

    <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px;${_LARG_DETALHE}">
      <div class="card">
        <div class="card-title">R$/${uMat} por elemento</div>
        <div class="bar-legend" style="display:flex;gap:10px;margin-bottom:6px;flex-wrap:wrap">
          <div style="display:flex;align-items:center;gap:5px;font-size:11px;color:var(--text2)"><div style="width:10px;height:10px;border-radius:2px;background:#B5D4F4"></div>${_labelModoProj('Planejado')}</div>
          <div style="display:flex;align-items:center;gap:5px;font-size:11px;color:var(--text2)"><div style="width:10px;height:10px;border-radius:2px;background:${COR_REALIZADO}"></div>${_labelModoProj('Realizado')}</div>
        </div>
        <div style="height:185px"><canvas id="chart-bar-elem"></canvas></div>
      </div>
      <div class="card">
        <div class="card-title">Cascata planejado → realizado (R$/${uMat}${_labelModoProj('')})</div>
        <div class="bar-legend" style="display:flex;gap:10px;margin-bottom:6px;flex-wrap:wrap">
          <div style="display:flex;align-items:center;gap:5px;font-size:11px;color:var(--text2)"><div style="width:10px;height:10px;border-radius:2px;background:#B5D4F4"></div>Base</div>
          <div style="display:flex;align-items:center;gap:5px;font-size:11px;color:var(--text2)"><div style="width:10px;height:10px;border-radius:2px;background:${COR_PIOR}"></div>Acima</div>
          <div style="display:flex;align-items:center;gap:5px;font-size:11px;color:var(--text2)"><div style="width:10px;height:10px;border-radius:2px;background:${COR_MELHOR}"></div>Abaixo</div>
        </div>
        <div style="height:185px"><canvas id="chart-cascata"></canvas></div>
      </div>
    </div>
    ${tabelaHistoricoMensalHtml(data, uMat)}`;

  requestAnimationFrame(() => {
    if (!window.Chart) return;
    renderBarElemDrill(data);
    renderCascataDrill(data);
  });
}

// ── Resumo histórico: custo unitário por mês × elemento ──────────────────────
// Os meses vêm de `data.meses`, que o backend monta a partir do MESMO recorte de
// tempo do resto da tela (ver analise_pedido: 1 mês em modo "Mês", os 12 da
// safra em modo "Ano fiscal", todos os que têm movimento em "Total") — então a
// tabela acompanha o filtro sem decidir nada por conta própria.
//
// O payload traz R$ por elemento; o unitário é dividido aqui, cada lado pelo
// SEU volume: o projetado pelo volume projetado do mês, o realizado pelo volume
// do KOB1. Dividir os dois pelo mesmo denominador faria o realizado de um mês
// com volume diferente do projetado aparecer distorcido.
//
// `custo_proj`/`custo_real` já chegam na base certa: _normalizarModoPreco roda
// sobre o payload inteiro (é recursivo) antes daqui, então em modo Bruto eles já
// foram trocados pelos pares `_bruto`.
function tabelaHistoricoMensalHtml(data, uMat) {
  const meses = (data.meses || []).filter(m => m.elementos);
  if (!meses.length) return '';

  // O critério é ter CUSTO, não volume: um mês com volume e custo zero vira uma
  // coluna inteiramente vazia, que não informa nada e ainda empurra as outras
  // para fora da tela com várias safras marcadas.
  const comMovimento = meses.filter(m =>
    Object.values(m.elementos).some(v => v.custo_proj || v.custo_real));
  if (!comMovimento.length) return '';

  const elementosAtivos = ELEMENTOS.filter(e =>
    comMovimento.some(m => (m.elementos[e]?.custo_proj || m.elementos[e]?.custo_real)));
  if (!elementosAtivos.length) return '';

  // A tabela mistura DUAS grandezas de propósito, e é por isso que a célula não
  // é só um número:
  //
  //   com volume  -> R$ por unidade (o custo unitário do mês)
  //   sem volume  -> o MONTANTE em R$ cheio
  //
  // Mês sem volume existe e carrega dinheiro real — colheita de mês sem
  // entrega, frete de acerto, estorno (ver PedidoCustoMensal.valor_total). Não
  // há unitário possível ali (o divisor é zero), e omitir esconderia o valor.
  // O montante vai em itálico e com o "R$" na frente para não ser confundido
  // com um unitário na hora de comparar a linha.
  //
  // R$ é invariante à unidade: `aplicarConv` só entra no unitário.
  const cel = (rs, vol) => {
    if (!rs) return '<span style="color:var(--text3)">—</span>';
    if (vol > 0) return fmtDec(aplicarConv(rs / vol, data.material_codigo));
    return `<span style="font-style:italic;color:var(--text2);cursor:help"
                  title="Montante do mês — sem volume, não há R$/unidade">R$ ${fmtMont(rs)}</span>`;
  };

  const thMeses = comMovimento.map(m =>
    `<th colspan="2" style="text-align:center;border-left:0.5px solid var(--border);
        font-size:10px;color:var(--text3);white-space:nowrap">${MESES_LABEL[m.mes]}/${String(m.ano).slice(2)}</th>`).join('');
  const thSub = comMovimento.map(() =>
    `<th style="text-align:right;border-left:0.5px solid var(--border)">Projet.</th>
     <th style="text-align:right">Realiz.</th>`).join('');

  const linhas = elementosAtivos.map(e => `
    <tr>
      <td style="white-space:nowrap">${ELEM_LABEL[e] || e}</td>
      ${comMovimento.map(m => {
        const v = m.elementos[e] || {};
        return `<td style="text-align:right;border-left:0.5px solid var(--border)">${cel(v.custo_proj, m.vol_proj)}</td>
                <td style="text-align:right">${cel(v.custo_real, m.vol_real)}</td>`;
      }).join('')}
    </tr>`).join('');

  // Total = soma dos elementos daquele mês, cada lado no seu volume — a mesma
  // conta da linha, não uma média das colunas.
  const tds = comMovimento.map(m => {
    const somaP = elementosAtivos.reduce((s, e) => s + (m.elementos[e]?.custo_proj || 0), 0);
    const somaR = elementosAtivos.reduce((s, e) => s + (m.elementos[e]?.custo_real || 0), 0);
    return `<td style="text-align:right;border-left:0.5px solid var(--border)">${cel(somaP, m.vol_proj)}</td>
            <td style="text-align:right">${cel(somaR, m.vol_real)}</td>`;
  }).join('');

  return `
    <div class="card" style="margin-top:10px">
      <div class="card-title">Resumo histórico — R$/${uMat}${_labelModoProj('')}
        <span style="font-size:10px;color:var(--text3);font-weight:400">
          · mês sem volume aparece como montante (R$) em itálico</span></div>
      <div style="overflow-x:auto">
        <table class="tbl-compact">
          <thead>
            <tr>
              <th rowspan="2" style="vertical-align:bottom;padding-bottom:6px">Elemento</th>
              ${thMeses}
            </tr>
            <tr>${thSub}</tr>
          </thead>
          <tbody>${linhas}</tbody>
          <tfoot>
            <tr style="font-weight:500;border-top:0.5px solid var(--border2)">
              <td>Total</td>
              ${tds}
            </tr>
          </tfoot>
        </table>
      </div>
    </div>`;
}

// ── Gráficos gerais ───────────────────────────────────────────────────────────

function grupoCard(titulo, idBar, idWf, unidade = 'm³') {
  return `<div style="display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-bottom:10px">
    <div class="card">
      <div class="card-title">${titulo} — R$/${esc(unidade)} por elemento</div>
      <div style="height:185px"><canvas id="${idBar}"></canvas></div>
    </div>
    <div class="card">
      <div class="card-title">${titulo} — ${_labelModoProj('cascata')} (R$/${esc(unidade)})</div>
      <div style="height:185px"><canvas id="${idWf}"></canvas></div>
    </div>
  </div>`;
}

// Este grafico e' o demonstrativo visual da tabela "Custo por elemento": le a
// MESMA agregacao (_agregarElementosEq), e nao os unitarios crus do backend.
//
// Antes convertia com `matEff = _material || _materialEfetivo`, um fator unico
// — e `_materialEfetivo` so' e' preenchido quando existe UM material. Com
// varios, o fator sumia e o grafico mostrava os totais nativos (36,70 e 34,71)
// enquanto card e tabela ao lado estavam em m3 eq.
function renderBarElemGeral(porElemento, canvasId, porMaterial) {
  const ctx = document.getElementById(canvasId);
  if (!ctx || !window.Chart) return;
  const ativos  = porElemento.filter(e => e.custo_proj > 0 || e.custo_real > 0 || e.elemento === 'OUTROS');
  const eq      = _agregarElementosEq(porMaterial);
  const conv    = (_v, e) => eq[e.elemento] || {};
  _charts[canvasId] = new window.Chart(ctx, {
    type: 'bar',
    data: {
      labels: ativos.map(e => ELEM_LABEL[e.elemento] || e.elemento),
      datasets: [
        { label:'Planejado', data: ativos.map(e => conv(0, e).preco_unit_proj || 0), backgroundColor:'#B5D4F4', borderRadius:3 },
        { label:'Realizado', data: ativos.map(e => conv(0, e).preco_unit_real || 0), backgroundColor:COR_REALIZADO, borderRadius:3 },
      ],
    },
    options: { ...chartOpts(),
      plugins:{ legend:{display:false},
        datalabels:{ anchor:'end', align:'top', color:'#fff', font:{size:10,weight:'bold'},
          backgroundColor:'rgba(30,30,30,0.72)', borderRadius:3,
          padding:{top:2,bottom:2,left:5,right:5},
          formatter: v => fmtDec(v) }}},
    plugins: [window.ChartDataLabels],
  });
}

function renderStackHoriz(porElemento, canvasId) {
  const ctx = document.getElementById(canvasId);
  if (!ctx || !window.Chart) return;
  const ativos = ELEMENTOS.filter(e => {
    const entry = porElemento.find(x => x.elemento === e);
    return entry && (entry.preco_unit_proj > 0 || entry.preco_unit_real > 0);
  });
  const datasets = ativos.map(elem => {
    const entry = porElemento.find(x => x.elemento === elem) || {};
    return {
      label: ELEM_LABEL[elem] || elem,
      data: [entry.preco_unit_proj || 0, entry.preco_unit_real || 0],
      backgroundColor: [ELEM_PROJ[elem], ELEM_REAL[elem]],
      borderRadius: 3,
      stack: 'stack',
    };
  });
  const gcol = isDark() ? 'rgba(255,255,255,0.06)' : 'rgba(0,0,0,0.06)';
  _charts[canvasId] = new window.Chart(ctx, {
    type: 'bar',
    data: { labels: ['Planejado', 'Realizado'], datasets },
    options: {
      indexAxis: 'y',
      responsive: true,
      maintainAspectRatio: false,
      layout: { padding: { right: 20 } },
      plugins: {
        legend: { labels: { color: tc(), font: { size: 10 }, boxWidth: 10 } },
        datalabels: {
          anchor: 'center', align: 'center',
          color: '#fff', font: { size: 9, weight: 'bold' },
          formatter: v => v > 0 ? fmtDec(v) : null,
          display: ctx2 => ctx2.dataset.data[ctx2.dataIndex] > 0,
        },
      },
      scales: {
        x: { stacked: true, ticks: { color: tc(), font: { size: 10 } }, grid: { color: gcol } },
        y: { stacked: true, ticks: { color: tc(), font: { size: 10 } }, grid: { color: gcol } },
      },
    },
    plugins: [window.ChartDataLabels],
  });
}

function renderFornStackHoriz(pedidos, canvasId) {
  const ctx = document.getElementById(canvasId);
  if (!ctx || !window.Chart) return;
  const comDados = pedidos.filter(p =>
    p.por_elemento?.some(e => (e.preco_unit_proj || 0) > 0 || (e.preco_unit_real || 0) > 0)
  );
  const labels = comDados.map(p => p.fazenda || p.fornecedor_nome || p.numero_contrato || '—');
  const gcol = isDark() ? 'rgba(255,255,255,0.06)' : 'rgba(0,0,0,0.06)';

  const projTotals = comDados.map(p =>
    ELEMENTOS.reduce((s, e) => s + aplicarConv(p.por_elemento?.find(x => x.elemento === e)?.preco_unit_proj || 0, p.material_codigo), 0)
  );
  const realTotals = comDados.map(p =>
    ELEMENTOS.reduce((s, e) => s + aplicarConv(p.por_elemento?.find(x => x.elemento === e)?.preco_unit_real || 0, p.material_codigo), 0)
  );
  const totalLabelStyle = totals => ({
    anchor: 'end', align: 'right', offset: 6,
    color: '#E6F1FB', font: { size: 11, weight: 'bold' },
    backgroundColor: COR_REALIZADO,
    borderRadius: 3, padding: { x: 4, y: 2 },
    formatter: (_, c) => totals[c.dataIndex] > 0 ? fmtDec(totals[c.dataIndex]) : null,
    display: c => (totals[c.dataIndex] || 0) > 0,
  });

  const datasets = ELEMENTOS.map((e, idx) => ({
    label: ELEM_LABEL[e],
    data: comDados.map(p => aplicarConv(p.por_elemento?.find(x => x.elemento === e)?.preco_unit_proj || 0, p.material_codigo)),
    backgroundColor: Object.values(ELEM_PROJ)[idx],
    borderRadius: 3,
    stack: 'proj',
  })).concat(ELEMENTOS.map((e, idx) => ({
    label: ELEM_LABEL[e] + ' real.',
    data: comDados.map(p => aplicarConv(p.por_elemento?.find(x => x.elemento === e)?.preco_unit_real || 0, p.material_codigo)),
    backgroundColor: Object.values(ELEM_REAL)[idx],
    borderRadius: 3,
    stack: 'real',
  }))).concat([
    { label: '_tp_', data: comDados.map(() => 0), backgroundColor: 'transparent', borderWidth: 0, stack: 'proj', datalabels: totalLabelStyle(projTotals) },
    { label: '_tr_', data: comDados.map(() => 0), backgroundColor: 'transparent', borderWidth: 0, stack: 'real', datalabels: totalLabelStyle(realTotals) },
  ]);

  _charts[canvasId] = new window.Chart(ctx, {
    type: 'bar',
    data: { labels, datasets },
    options: {
      indexAxis: 'y',
      responsive: true,
      maintainAspectRatio: false,
      layout: { padding: { right: 60 } },
      plugins: {
        legend: { labels: { color: tc(), font: { size: 13 }, boxWidth: 12, filter: item => !item.text.startsWith('_') } },
        datalabels: {
          anchor: 'center', align: 'center',
          color: '#fff', font: { size: 11, weight: 'bold' },
          backgroundColor: 'rgba(0,0,0,0.55)',
          borderRadius: 3,
          padding: { x: 4, y: 2 },
          formatter: v => v > 0 ? fmtDec(v) : null,
          display: ctx2 => ctx2.dataset.data[ctx2.dataIndex] > 0,
        },
      },
      scales: {
        x: { stacked: true, ticks: { color: tc(), font: { size: 10 } }, grid: { color: gcol } },
        y: { stacked: true, ticks: { color: tc(), font: { size: 12, weight: '500' } }, grid: { color: gcol } },
      },
    },
    plugins: [window.ChartDataLabels],
  });
}

// Demonstrativo da mesma tabela "Custo por elemento" — ancoras e barras saem
// da mesma agregacao, entao a cascata fecha por construcao.
function renderCascataGeral(totais, canvasId, porMaterial) {
  const ctx = document.getElementById(canvasId);
  if (!ctx || !window.Chart) return;

  const ativos = totais.por_elemento.filter(e => e.preco_unit_proj > 0 || e.preco_unit_real > 0 || e.elemento === 'OUTROS');
  const eq     = _agregarElementosEq(porMaterial);

  // Ancoras: media ponderada dos materiais, a MESMA do card do topo. Antes
  // vinham de aplicarConv(totais.custo_unit_*, matEff) — fator unico, que
  // sumia com varios materiais e deixava a cascata em base nativa.
  const anchorProj = pondera(porMaterial, 'custo_unit_proj', 'vol_proj');
  const anchorReal = pondera(porMaterial, 'custo_unit_real', 'vol_real');

  const labels  = ['Planejado', ...ativos.map(e=>ELEM_LABEL[e.elemento]||e.elemento), 'Realizado'];
  const bases   = [0]; const vals = [anchorProj];
  const colors  = ['#B5D4F4']; const rawVals = [anchorProj];
  let run = anchorProj;

  for (const e of ativos) {
    const a = eq[e.elemento] || {};
    const v = (a.preco_unit_real || 0) - (a.preco_unit_proj || 0);
    bases.push(v >= 0 ? run : run + v);
    vals.push(Math.abs(v));
    colors.push(v > 0 ? COR_PIOR : (v < 0 ? COR_MELHOR : COR_NEUTRA));
    rawVals.push(v);
    run += v;
  }
  bases.push(0); vals.push(anchorReal);
  colors.push(COR_TOTAL); rawVals.push(anchorReal);

  _charts[canvasId] = buildWaterfallChart(canvasId, labels, bases, vals, colors, rawVals);
}

// Unitarios por grupo reconstruidos a partir dos PEDIDOS, ja' convertidos.
//
// `por_filial` do backend nao carrega material_codigo — uma filial tem varios
// materiais, nao um fator so'. Passar `g.chave` (codigo de filial) para
// aplicarConv devolvia o valor cru em silencio, e os graficos "Por filial"
// ficavam em base nativa enquanto cards e tabelas estavam em eq.
//
// Reconstruindo do pedido, cada unitario e' convertido pelo fator do SEU
// material e ponderado pelo volume convertido — a mesma regra de `pondera`.
// Agrupa a serie `evolucao` por SAFRA (Abr->Mar), devolvendo itens no MESMO
// formato de um mes — inclusive `por_material` — para `_mesEq` continuar valendo
// sem saber a diferenca.
//
// Usado so' com varias safras marcadas: la' a serie cobre dezenas de meses (30 com
// movimento na base atual, de 159 possiveis) e os dois graficos de evolucao
// viram um pente ilegivel. Por safra, cada ponto e' um ano fiscal.
//
// Soma R$ e VOLUME, nunca unitarios: media de media da peso igual a um mes de
// 100 m3 e a um de 40.000. O unitario sai da divisao no fim, dentro de _mesEq —
// a mesma regra de `pondera` e `_agregarElementosEq`.
function _agruparEvolucaoPorFY(evolucao) {
  const porFY = new Map();
  for (const m of (evolucao || [])) {
    const fy = m.mes >= 4 ? m.ano : m.ano - 1;      // safra Abr[fy] -> Mar[fy+1]
    if (!porFY.has(fy)) {
      porFY.set(fy, { _fy: fy, mes: 4, ano: fy,
                      vol_proj: 0, vol_real: null,
                      custo_proj: 0, custo_real: 0,
                      custo_bruto_proj: 0, custo_bruto_real: 0,
                      por_material: new Map() });
    }
    const g = porFY.get(fy);
    g.vol_proj += m.vol_proj || 0;
    // vol_real null = mes sem realizado, que _mesEq transforma em lacuna no
    // grafico. A safra so' fica sem realizado se NENHUM mes dela tiver.
    if (m.vol_real != null) g.vol_real = (g.vol_real || 0) + m.vol_real;
    for (const campo of ['custo_proj', 'custo_real', 'custo_bruto_proj', 'custo_bruto_real']) {
      g[campo] += m[campo] || 0;
    }
    for (const x of (m.por_material || [])) {
      const cod = x.material_codigo;
      if (!g.por_material.has(cod)) {
        g.por_material.set(cod, { material_codigo: cod, vol_proj: 0, vol_real: 0,
                                  custo_proj: 0, custo_real: 0,
                                  custo_bruto_proj: 0, custo_bruto_real: 0 });
      }
      const alvo = g.por_material.get(cod);
      for (const campo of ['vol_proj', 'vol_real', 'custo_proj', 'custo_real',
                           'custo_bruto_proj', 'custo_bruto_real']) {
        alvo[campo] += x[campo] || 0;
      }
    }
  }
  return [...porFY.values()]
    .sort((a, b) => a._fy - b._fy)
    .map(g => ({ ...g, por_material: [...g.por_material.values()] }));
}

// Rotulo de um ponto da serie: "Abr/26" por mes, "25/26" por safra.
function _rotuloPontoEvolucao(m) {
  return m._fy != null
    ? `${String(m._fy).slice(2)}/${String(m._fy + 1).slice(2)}`
    : MESES_LABEL[m.mes] + '/' + String(m.ano).slice(2);
}

// Volume e custo unitario de UM mes da serie de evolucao, na unidade do
// toggle (Nativo ou Eq. eucalipto).
//
// A serie global do backend nao dava para converter: o fator e' por MATERIAL, e
// `custo_unit_real` do mes ja' vem somado entre materiais — nao existe fator
// unico para ele. O frontend chamava aplicarConv(valor, _material), e
// `_material` so' tem valor quando ha' um filtro de material ativo: sem filtro,
// os dois graficos de evolucao ficavam em base nativa (ago/26 mostrava 31,23,
// o valor em m3 bruto) e o volume nao mexia ao trocar o toggle.
//
// Por isso `evolucao[].por_material` existe (ver analise_fy): aqui se converte
// material a material e pondera pelo volume convertido, a mesma regra de
// `pondera`. Soma R$ e volume antes de dividir, como o resto da tela.
function _mesEq(m, lado) {
  const cVol = lado === 'real' ? 'vol_real' : 'vol_proj';
  const cRs  = lado === 'real' ? 'custo_real' : 'custo_proj';
  const cUni = lado === 'real' ? 'custo_unit_real' : 'custo_unit_proj';

  // Mes sem realizado: devolve null para o grafico deixar a lacuna, em vez de
  // desenhar um zero que parece custo zero.
  if (m[cVol] == null) return { unit: null, vol: null };

  const linhas = m.por_material || [];
  if (!linhas.length) {
    return { unit: aplicarConv(m[cUni] ?? 0, _material),
             vol: converterVol(m[cVol] || 0, _material) };
  }
  // Σ R$ ÷ Σ volume convertido (ver pondera). O R$ do material sem volume
  // entra como qualquer outro — não precisa mais do tratamento de "órfão",
  // porque o numerador já é dinheiro e não um unitário a converter.
  let montante = 0, peso = 0;
  for (const x of linhas) {
    montante += x[cRs] || 0;
    peso     += converterVol(x[cVol] || 0, x.material_codigo);
  }
  return { unit: peso > 0 ? montante / peso : 0, vol: peso };
}


// Agrega uma lista de pedidos num conjunto de valores, ja' na unidade do
// toggle. Soma MONTANTE e VOLUME por material e so' entao divide.
//
// A ordem importa: ponderar unitarios ja' divididos da' peso 0 a pedido com
// volume zero, e o R$ dele desaparece. Foram tres sintomas do mesmo bug — o
// total da tabela de elementos, a ancora da cascata por grupo e os totais do
// rodape "Por fornecedor" — todos divergindo do card. Somando primeiro, esse
// R$ cai no numerador do material a que pertence, como o backend ja' faz.
function _agregarMontantes(linhas) {
  const porMat = new Map();
  for (const p of (linhas || [])) {
    const cod = p.material_codigo;
    if (!porMat.has(cod)) {
      porMat.set(cod, { rsP:0, rsR:0, rsYtd:0, vP:0, vR:0, vYtd:0, elem:{} });
    }
    const a = porMat.get(cod);
    a.rsP   += p.custo_proj_total || 0;
    a.rsR   += p.custo_real_total || 0;
    a.rsYtd += p.custo_proj_total_ytd || 0;
    a.vP    += p.total_vol_proj || 0;
    a.vR    += p.total_vol_real || 0;
    a.vYtd  += p.total_vol_proj_ytd || 0;
    for (const ep of (p.por_elemento || [])) {
      const e = a.elem[ep.elemento] || (a.elem[ep.elemento] = { p:0, r:0, ytd:0 });
      e.p   += ep.custo_proj || 0;
      e.r   += ep.custo_real || 0;
      e.ytd += ep.custo_proj_ytd || 0;
    }
  }

  // Numerador = o R$ de verdade (`rsP`/`rsR`/`rsYtd`, já somados por material);
  // denominador = volume convertido do nível. Nunca "unitário × fator", que é
  // o que quebrava o montante em material M3 (ver aplicarConv/pondera).
  //
  // Com isso o caso "órfão" — R$ de material sem volume nenhum — deixa de ser
  // exceção: antes precisava entrar por fora (`oP`), porque não havia unitário
  // para converter; agora o numerador já é dinheiro e ele soma como qualquer
  // outro. Os acumuladores `o*` ficam em zero, mantidos só para não mudar a
  // assinatura de `div` (e o dinheiro continua não sumindo).
  let volP = 0, volR = 0, volYtd = 0;
  let sP = 0, sR = 0, sYtd = 0;
  const oP = 0, oR = 0, oYtd = 0;
  const el = {};
  for (const [cod, a] of porMat) {
    volP   += converterVol(a.vP, cod);
    volR   += converterVol(a.vR, cod);
    volYtd += converterVol(a.vYtd, cod);
    sP   += a.rsP;
    sR   += a.rsR;
    sYtd += a.rsYtd;
    for (const [e, v] of Object.entries(a.elem)) {
      const x = el[e] || (el[e] = { sp:0, sr:0, sy:0, op:0, or:0, oy:0 });
      x.sp += v.p;
      x.sr += v.r;
      x.sy += v.ytd;
    }
  }
  const volYtg = volP - volYtd;
  const div = (soma, orfao, peso) => (peso > 0 ? (soma + orfao) / peso : 0);
  return {
    unitProj: div(sP, oP, volP),
    unitReal: div(sR, oR, volR),
    unitYtd:  div(sYtd, oYtd, volYtd),
    // YTG e' sempre derivado (FY - YTD), nunca acumulado a' parte.
    unitYtg:  volYtg > 0 ? ((sP + oP) - (sYtd + oYtd)) / volYtg : 0,
    volProj: volP, volReal: volR, volYtd, volYtg,
    elem: Object.fromEntries(Object.entries(el).map(([e, x]) => [e, {
      proj: div(x.sp, x.op, volP),
      real: div(x.sr, x.or, volR),
      ytd:  div(x.sy, x.oy, volYtd),
      ytg:  volYtg > 0 ? ((x.sp + x.op) - (x.sy + x.oy)) / volYtg : 0,
    }])),
  };
}


function _gruposEq(pedidos, campo) {
  const grupos = new Map();
  for (const p of (pedidos || [])) {
    const k = p[campo];
    if (!grupos.has(k)) grupos.set(k, []);
    grupos.get(k).push(p);
  }
  const fim = new Map();
  for (const [k, linhas] of grupos) fim.set(k, _agregarMontantes(linhas));
  return fim;
}


function renderGrupoCharts(grupos, idBar, idWf, pedidos, campo) {
  const eq = _gruposEq(pedidos, campo);
  const de = (g) => eq.get(g.chave) ||
    { unitProj: 0, unitReal: 0, volProj: 0, volReal: 0, elem: {} };
  const ctxBar = document.getElementById(idBar);
  const ctxWf  = document.getElementById(idWf);
  if (!window.Chart) return;

  const ELEMS = ['MATERIAL','FRETE','COLHEITA','ESTRADAS','OUTROS'];

  if (ctxBar) {
    const totProj = grupos.map(g => ELEMS.reduce((sm, e) => sm + (de(g).elem[e]?.proj || 0), 0));
    const totReal = grupos.map(g => ELEMS.reduce((sm, e) => sm + (de(g).elem[e]?.real || 0), 0));
    const maiorPilha = Math.max(1, ...totProj, ...totReal);

    // Rotulo DENTRO do segmento, e so' quando ele tem altura para o texto: sao
    // 5 elementos empilhados em 185px, e fatia pequena viraria um borrao de
    // pilulas sobrepostas. O corte e' proporcional a' maior pilha, entao
    // acompanha a escala do grafico em vez de um valor fixo em R$.
    const rotuloSegmento = {
      anchor: 'center', align: 'center',
      color: '#fff', font: { size: 9, weight: 'bold' },
      backgroundColor: 'rgba(0,0,0,0.55)', borderRadius: 3,
      padding: { x: 3, y: 1 },
      formatter: v => (v > 0 ? fmtDec(v) : null),
      display: c => (c.dataset.data[c.dataIndex] || 0) >= maiorPilha * 0.11,
    };
    // Total no topo de cada pilha. Vai num dataset fantasma de valor zero —
    // mesmo padrao de renderFornStackHoriz: o datalabels do plugin so' desenha
    // um rotulo por (dataset, indice), entao nao ha' onde pendurar o total da
    // pilha sem uma serie extra. Fica fora da legenda pelo filtro do "_".
    const rotuloTotal = totais => ({
      anchor: 'end', align: 'top', offset: 2,
      color: tc(), font: { size: 10, weight: 'bold' },
      formatter: (_v, c) => (totais[c.dataIndex] > 0 ? fmtDec(totais[c.dataIndex]) : null),
      display: c => (totais[c.dataIndex] || 0) > 0,
    });

    const datasets = ELEMS.map((e, idx) => ({
      label: ELEM_LABEL[e],
      data:  grupos.map(g => de(g).elem[e]?.proj || 0),
      backgroundColor: Object.values(ELEM_PROJ)[idx],
      borderRadius: 3,
      stack: 'proj',
    })).concat(ELEMS.map((e, idx) => ({
      label: ELEM_LABEL[e] + ' real.',
      data:  grupos.map(g => de(g).elem[e]?.real || 0),
      backgroundColor: Object.values(ELEM_REAL)[idx],
      borderRadius: 3,
      stack: 'real',
    })), [
      { label: '_tp_', data: grupos.map(() => 0), backgroundColor: 'transparent',
        borderWidth: 0, stack: 'proj', datalabels: rotuloTotal(totProj) },
      { label: '_tr_', data: grupos.map(() => 0), backgroundColor: 'transparent',
        borderWidth: 0, stack: 'real', datalabels: rotuloTotal(totReal) },
    ]);

    _charts[idBar] = new window.Chart(ctxBar, {
      type: 'bar',
      data: { labels: grupos.map(g => g.label), datasets },
      options: { ...chartOpts(),
        plugins:{ legend:{labels:{color:tc(),font:{size:10},boxWidth:8,
            filter: item => !item.text.startsWith('_')}},
          datalabels: rotuloSegmento }},
      plugins: [window.ChartDataLabels],
    });
  }

  if (ctxWf) {
    // Segue o toggle Bruto/NET (ver renderCascataGeral): g.custo_unit_proj/real
    // já vêm trocados pra Bruto quando _modoPreco==='bruto'.
    const labels   = ['Planejado', ...grupos.map(g=>g.label), 'Realizado'];
    // Ancoras: media ponderada dos grupos, pelo volume convertido.
    const volP = grupos.reduce((s,g) => s + de(g).volProj, 0);
    const volR = grupos.reduce((s,g) => s + de(g).volReal, 0);
    const unitProj = volP > 0
      ? grupos.reduce((s,g) => s + de(g).unitProj * de(g).volProj, 0) / volP : 0;
    const unitReal = volR > 0
      ? grupos.reduce((s,g) => s + de(g).unitReal * de(g).volReal, 0) / volR : 0;
    // Cada barra e' a CONTRIBUICAO do grupo para a variacao da media, e nao a
    // diferenca crua dos unitarios dele. Soma de diferencas nao ponderadas nao
    // reconstroi a diferenca de duas medias ponderadas: a cascata abria numa
    // ancora e fechava em outra, e uma filial minuscula com desvio grande
    // dominava o grafico. Com a contribuicao, Σ barras == unitReal - unitProj.
    const bases=[0]; const vals=[unitProj]; const colors=['#B5D4F4']; const rawVals=[unitProj];
    let run = unitProj;
    for (const g of grupos) {
      const d = de(g);
      const contrReal = volR > 0 ? d.unitReal * d.volReal / volR : 0;
      const contrProj = volP > 0 ? d.unitProj * d.volProj / volP : 0;
      const v = contrReal - contrProj;
      bases.push(v>=0?run:run+v); vals.push(Math.abs(v));
      colors.push(v>0?COR_PIOR:(v<0?COR_MELHOR:COR_NEUTRA)); rawVals.push(v); run+=v;
    }
    bases.push(0); vals.push(unitReal); colors.push(COR_TOTAL); rawVals.push(unitReal);
    _charts[idWf] = buildWaterfallChart(idWf, labels, bases, vals, colors, rawVals);
  }
}

// ── Gráficos drill ────────────────────────────────────────────────────────────

function renderBarElemDrill(data) {
  const ctx = document.getElementById('chart-bar-elem');
  if (!ctx || !window.Chart) return;
  const ativos = data.por_elemento.filter(e => e.preco_unit_proj > 0 || e.preco_unit_real > 0 || e.elemento === 'OUTROS');
  _charts['bar-elem'] = new window.Chart(ctx, {
    type: 'bar',
    data: {
      labels: ativos.map(e => ELEM_LABEL[e.elemento] || e.elemento),
      datasets: [
        { label:_labelModoProj('Planejado'), data: ativos.map(e=>aplicarConv(e.preco_unit_proj, data.material_codigo)), backgroundColor:'#B5D4F4', borderRadius:3 },
        { label:_labelModoProj('Realizado'), data: ativos.map(e=>aplicarConv(e.preco_unit_real, data.material_codigo)), backgroundColor:COR_REALIZADO, borderRadius:3 },
      ],
    },
    options: { ...chartOpts(),
      plugins:{ legend:{display:false},
        datalabels:{ anchor:'end', align:'top', color:'#fff', font:{size:10,weight:'bold'},
          backgroundColor:'rgba(30,30,30,0.72)', borderRadius:3,
          padding:{top:2,bottom:2,left:5,right:5},
          formatter: v => fmtDec(v) }}},
    plugins: [window.ChartDataLabels],
  });
}

function renderCascataDrill(data) {
  const mat = data.material_codigo;
  const conv = (v) => aplicarConv(v, mat);
  const labels  = data.cascata.map(c => c.label);
  const bases   = []; const vals = []; const colors = []; const rawVals = [];
  let run = 0;
  for (const c of data.cascata) {
    if (c.tipo === 'base') {
      const cv = conv(c.valor);
      bases.push(0); vals.push(cv); colors.push('#B5D4F4');
      if (c.label === 'Realizado') colors[colors.length-1] = COR_REALIZADO;
      rawVals.push(cv); run = cv;
    } else {
      const v = conv(Math.abs(c.valor)) * (c.valor >= 0 ? 1 : -1);
      bases.push(v>=0?run:run+v); vals.push(Math.abs(v));
      colors.push(c.valor>0?COR_PIOR:(c.valor<0?COR_MELHOR:COR_NEUTRA));
      rawVals.push(v); run+=v;
    }
  }
  _charts['cascata'] = buildWaterfallChart('chart-cascata', labels, bases, vals, colors, rawVals);
}

function buildWaterfallChart(canvasId, labels, bases, vals, colors, rawVals) {
  const ctx = document.getElementById(canvasId);
  if (!ctx || !window.Chart) return null;
  return new window.Chart(ctx, {
    type: 'bar',
    data: { labels, datasets: [
      { data: bases, backgroundColor:'transparent', borderColor:'transparent', stack:'wf', datalabels:{display:false} },
      { data: vals,  backgroundColor: colors, borderRadius:3, stack:'wf',
        datalabels:{ anchor:'end', align:'top', color:'#fff', font:{size:10,weight:'bold'},
          backgroundColor:'rgba(30,30,30,0.72)', borderRadius:3,
          padding:{top:2,bottom:2,left:5,right:5},
          formatter:(_,ctx2) => {
            const v = rawVals[ctx2.dataIndex];
            const isEdge = ctx2.dataIndex===0 || ctx2.dataIndex===labels.length-1;
            if (isEdge) return fmtDec(Math.abs(v));
            return v===0?'—':(v>0?'+':'')+fmtDec(Math.abs(v));
          }}},
    ]},
    options: { ...chartOpts(),
      plugins:{ legend:{display:false},
        tooltip:{callbacks:{label:(ctx2)=>{ if(ctx2.datasetIndex===0) return null; const v=rawVals[ctx2.dataIndex]; return ' '+fmtDec(Math.abs(v)); }}},
        datalabels:{}}},
    plugins: [window.ChartDataLabels],
  });
}

// ── HTML helpers ──────────────────────────────────────────────────────────────

function metricasHtml(t, isFY=false, rotuloFY=null, volsEq=null, porMaterial=null) {
  let volProj, volReal, unitVol, upConv, urConv;
  if (_convAtivo && volsEq) {
    // Card de CONSOLIDADO (vários materiais): volume em m³ eq. e unitário =
    // Σ R$ ÷ Σ volume eq. (ver pondera).
    volProj = volsEq.proj;
    volReal = volsEq.real;
    unitVol = labelUnidadeAgregada();
    upConv  = _custoUnitEqAgregado(porMaterial, 'custo_unit_proj', 'vol_proj');
    urConv  = _custoUnitEqAgregado(porMaterial, 'custo_unit_real', 'vol_real');
  } else {
    // Modo Nativo (ou payload sem por_material): os números vêm crus do
    // backend, então o rótulo é a unidade NATIVA — nunca labelUnidade, que
    // segue o toggle e diria "m³ eq." sobre um número não convertido.
    // O filtro de UM material em "Eq. Eucalipto" cai no branch de cima:
    // `pondera` sobre uma lista de um item já é R$ ÷ volume eq.
    volProj = t.vol_proj_total;
    volReal = t.vol_real_total;
    unitVol = _material ? labelUnidadeNativa(_material) : labelUnidadeAgregada();
    upConv  = t.custo_unit_proj ?? 0;
    urConv  = t.custo_unit_real ?? 0;
  }
  // Sobre os MESMOS volumes do card: em Eq. Eucalipto os totais crus misturam
  // kg, TO e m³ (out/2026 mostrava "254,6% do planejado" para 443 mil m³ eq.
  // realizados contra 479 mil planejados — o certo é 92,6%).
  const pct      = volProj > 0 ? (volReal / volProj * 100).toFixed(1) : '—';
  // Volume fiscal (ZCP015, Peso na Nota Fiscal) dos mesmos pedidos/meses, ao
  // lado do realizado do KOB1. Vem aberto por material do backend para seguir
  // o toggle Eq. Eucalipto com o fator de cada material, como o realizado.
  const volFiscal = (_convAtivo && volsEq)
    ? Object.entries(t.vol_fiscal_por_material || {})
        .reduce((acc, [mat, v]) => acc + converterVol(v || 0, mat), 0)
    : (t.vol_fiscal_total || 0);
  const pctFiscal = volReal > 0 ? (volFiscal / volReal * 100).toFixed(1) : '—';
  const periodo  = isFY ? rotuloFY : 'Mês selecionado';
  const dUnit    = urConv - upConv;
  const uLabel   = unitVol;
  // YTD/YTG só do lado projetado (o realizado é sempre 100% YTD -- KOB1 só
  // existe pra mês já ocorrido, ver docstring de _agregar) -- e só faz
  // sentido no modo FY (no modo "Mês selecionado" YTD/YTG seriam triviais:
  // o próprio mês inteiro cai de um lado ou do outro).
  // YTD/YTG: mesma regra dos cards acima. Antes usavam aplicarConv(_material),
  // e `_material` e' vazio quando ha' mais de um material — os dois cards
  // ficavam em base nativa logo abaixo de um card em m3 eq.
  const ytdUnit = (_convAtivo && porMaterial)
    ? pondera(porMaterial, 'custo_unit_proj_ytd', 'vol_proj_ytd')
    : (t.custo_unit_proj_ytd ?? 0);
  const ytdVol = (_convAtivo && porMaterial)
    ? porMaterial.reduce((acc, g) => acc + converterVol(
        g.vol_proj_ytd || 0, g.material_codigo ?? g.chave), 0)
    : (t.vol_proj_total_ytd || 0);
  const ytgVol = (_convAtivo && porMaterial)
    ? porMaterial.reduce((acc, g) => acc + converterVol(
        (g.vol_proj || 0) - (g.vol_proj_ytd || 0), g.material_codigo ?? g.chave), 0)
    : ((t.vol_proj_total || 0) - (t.vol_proj_total_ytd || 0));
  const ytdBlock = (isFY && t.custo_proj_total_ytd != null) ? `
  <div class="metric-row" style="grid-template-columns:repeat(2,minmax(0,1fr));margin-bottom:12px">
    <div class="metric"><div class="metric-label">${_labelModoProj('Custo planejado')} · YTD</div><div class="metric-value">${fmtRS(t.custo_proj_total_ytd)}</div><div class="metric-sub">R$ ${fmtDec(ytdUnit)}/${uLabel} · ${fmtNum(ytdVol)} ${uLabel}</div></div>
    <div class="metric"><div class="metric-label">${_labelModoProj('Custo planejado')} · YTG</div><div class="metric-value">${fmtRS(t.custo_proj_total - t.custo_proj_total_ytd)}</div><div class="metric-sub">${fmtNum(ytgVol)} ${uLabel}</div></div>
  </div>` : '';
  return `<div style="display:flex;justify-content:flex-end;margin:-4px 0 4px">${_chkVolFiscalHtml()}</div>
  <div class="metric-row" style="margin-bottom:12px;grid-template-columns:repeat(${4 + (_mostrarFiscal ? 1 : 0)},minmax(0,1fr))">
    <div class="metric"><div class="metric-label">Volume planejado</div><div class="metric-value">${fmtNum(volProj)} ${uLabel}</div><div class="metric-sub">${periodo}</div></div>
    <div class="metric"><div class="metric-label">Volume realizado (KOB1)</div><div class="metric-value">${fmtNum(volReal)} ${uLabel}</div><div class="metric-sub" style="color:var(--green)">${pct!=='—'?pct+'% do planejado':'—'}</div></div>
    <div class="metric card-vol-fiscal" style="${_mostrarFiscal ? '' : 'display:none'}" title="Peso na Nota Fiscal da ZCP015 (volume faturado, na escala de m³) dos mesmos pedidos e filiais, pelo mês da pesagem"><div class="metric-label">Volume fiscal (ZCP015)</div><div class="metric-value">${fmtNum(volFiscal)} ${uLabel}</div><div class="metric-sub">${pctFiscal!=='—'?pctFiscal+'% do realizado KOB1':'Peso na nota fiscal'}</div></div>
    <div class="metric"><div class="metric-label">${_labelModoProj('Custo planejado')}</div><div class="metric-value">${fmtRS(t.custo_proj_total)}</div><div class="metric-sub">R$ ${fmtDec(upConv)}/${uLabel}${_modoPreco === 'net' ? ` · desc. ${fmtRS(t.desconto_proj)}` : ''}</div></div>
    <div class="metric"><div class="metric-label">${_labelModoProj('Custo realizado (KOB1)')}</div><div class="metric-value">${fmtRS(t.custo_real_total)}</div><div class="metric-sub" style="color:${t.custo_real_total>t.custo_proj_total?'var(--red)':'var(--green)'}">R$ ${fmtDec(urConv)}/${uLabel}</div></div>
  </div>
  <div class="metric-row" style="grid-template-columns:repeat(2,minmax(0,1fr));margin-bottom:12px">
    <div class="metric"><div class="metric-label">${_labelModoProj('Custo unitário planejado')}</div><div class="metric-value">R$ ${fmtDec(upConv)}/${uLabel}</div></div>
    <div class="metric"><div class="metric-label">${_labelModoProj('Custo unitário realizado')}</div><div class="metric-value">R$ ${fmtDec(urConv)}/${uLabel}</div><div class="metric-sub" style="color:${dUnit>0?'var(--red)':dUnit<0?'var(--green)':'var(--text3)'}">${dUnit===0?'—':(dUnit>0?'+':'')+fmtDec(dUnit)} vs. planejado</div></div>
  </div>
  ${ytdBlock}`;
}

// Agrega por_elemento de vários pedidos (potencialmente materiais/unidades
// diferentes) convertendo o preço unitário de CADA PEDIDO pelo fator do seu
// próprio material e ponderando pelo volume BRUTO dele — nunca aplicando um
// único fator "efetivo" (ou nenhum) num agregado que já mistura materiais
// diferentes, senão a tabela de elementos (sempre nativa até aqui) pode
// ficar completamente desconectada do Custo Unit. Eq. Eucalipto do card
// (mesma família de bug de _tfootForn/tabelaMaterialHtml/_custoUnitEqAgregado).
// Bug real: filial com Eucalipto/Teca/Bambu (M3) + Casca de Arroz/Bagaço de
// Cana (KG, fator ~0,002-0,004) — o card mostrava R$106,49/m³eq. enquanto
// "Custo por elemento" somava R$6,76 (a média nativa, dominada pelo volume
// gigante em KG dos dois materiais baratos por quilo).
// Custo unitario por elemento, agregado e ja' convertido.
//
// Agrega sobre POR_MATERIAL, e nao sobre os pedidos. Parece detalhe e nao e':
// pedido com R$ realizado e volume realizado ZERO entra com peso 0 e some da
// conta, enquanto o unitario do material (calculado no backend como
// Σ R$ / Σ volume) ja' carrega esse R$ no numerador. Em agosto/2026, filial
// 1002, eram 4 pedidos somando -R$ 459 mil: a tabela de elementos dava 115,53
// e o card 110,62, porque a tabela descartava dinheiro real.
//
// Como Σ dos elementos de um material == unitario daquele material (o backend
// divide os dois pelo MESMO volume), somar esta agregacao reproduz exatamente
// o total do card e o da tabela por material. E' o que faz os quatro numeros
// da tela fecharem.
function _agregarElementosEq(porMaterial) {
  const acc = {};
  for (const e of ELEMENTOS) acc[e] = { pondProj:0, pesoProj:0, pondReal:0, pesoReal:0, pondYtd:0, pesoYtd:0, pondYtg:0, pesoYtg:0 };
  // Montante do elemento = preço NATIVO × volume NATIVO; peso = volume
  // convertido (ver pondera). O fator nunca multiplica o preço.
  for (const g of (porMaterial || [])) {
    const cod = g.material_codigo ?? g.chave;
    const np = g.vol_proj || 0, nr = g.vol_real || 0;
    const npYtd = g.vol_proj_ytd || 0, npYtg = np - npYtd;
    const vp = converterVol(np, cod);
    const vr = converterVol(nr, cod);
    const vpYtd = converterVol(npYtd, cod);
    const vpYtg = vp - vpYtd;
    for (const ep of (g.por_elemento || [])) {
      const a = acc[ep.elemento];
      if (!a) continue;
      a.pondProj += (ep.preco_unit_proj || 0) * np;         a.pesoProj += vp;
      a.pondReal += (ep.preco_unit_real || 0) * nr;         a.pesoReal += vr;
      a.pondYtd  += (ep.preco_unit_proj_ytd || 0) * npYtd;  a.pesoYtd += vpYtd;
      a.pondYtg  += (ep.preco_unit_proj_ytg || 0) * npYtg;  a.pesoYtg += vpYtg;
    }
  }
  return Object.fromEntries(ELEMENTOS.map(e => {
    const a = acc[e];
    return [e, {
      preco_unit_proj:     a.pesoProj > 0 ? a.pondProj / a.pesoProj : 0,
      preco_unit_real:     a.pesoReal > 0 ? a.pondReal / a.pesoReal : 0,
      preco_unit_proj_ytd: a.pesoYtd  > 0 ? a.pondYtd  / a.pesoYtd  : 0,
      preco_unit_proj_ytg: a.pesoYtg  > 0 ? a.pondYtg  / a.pesoYtg  : 0,
    }];
  }));
}

function tabelaElementosSimples(porElemento, porMaterial) {
  const uEl = esc(labelUnidadeAgregada());
  const ativos = porElemento.filter(e => e.custo_proj > 0 || e.custo_real > 0 || e.elemento === 'OUTROS');
  const temYtd = ativos.some(e => e.preco_unit_proj_ytd != null);
  const eq = _agregarElementosEq(porMaterial);
  const rows = ativos.map(e => {
    const conv = eq[e.elemento] || {};
    const up = conv.preco_unit_proj || 0;
    const ur = conv.preco_unit_real || 0;
    const d  = ur - up;
    // Só YTD do lado projetado: o Realizado é sempre 100% YTD (KOB1 só existe
    // para mês já ocorrido), e o YTG saiu a pedido do usuário (14/10/2026).
    const ytdCols = temYtd ? `
      <td style="text-align:right;border-left:0.5px solid var(--border);color:var(--text3)">${fmtDec(conv.preco_unit_proj_ytd || 0)}</td>` : '';
    return `<tr>
      <td>${ELEM_LABEL[e.elemento]||e.elemento}</td>
      <td style="text-align:right">${fmtDec(up)}</td>
      <td style="text-align:right;color:var(--text2)">${fmtMont(e.custo_proj)}</td>
      <td style="text-align:right">${fmtDec(ur)}</td>
      <td style="text-align:right;color:var(--text2)">${fmtMont(e.custo_real)}</td>
      <td style="text-align:right;color:${d>0?'var(--red)':d<0?'var(--green)':'var(--text3)'}">
        ${d===0?'—':(d>0?'+':'')+fmtDec(d)}
      </td>${ytdCols}
    </tr>`;
  }).join('');
  const tp = ativos.reduce((s,e)=>s+(eq[e.elemento]?.preco_unit_proj||0),0);
  const tr = ativos.reduce((s,e)=>s+(eq[e.elemento]?.preco_unit_real||0),0);
  const dt = tr-tp;
  const tcp = ativos.reduce((s,e)=>s+e.custo_proj,0);
  const tcr = ativos.reduce((s,e)=>s+e.custo_real,0);
  const tpYtd = ativos.reduce((s,e)=>s+(eq[e.elemento]?.preco_unit_proj_ytd||0),0);
  const ytdFoot = temYtd ? `
      <td style="text-align:right;border-left:0.5px solid var(--border)">${fmtDec(tpYtd)}</td>` : '';
  const ytdHead = temYtd ? `
      <th style="text-align:right;border-left:0.5px solid var(--border);color:var(--text3)">Planejado YTD (R$/${uEl})</th>` : '';
  return `<table>
    <thead><tr>
      <th>Elemento</th>
      <th style="text-align:right">${_labelModoProj('Planejado')} (R$/${uEl})</th>
      <th style="text-align:right;color:var(--text2)">${_labelModoProj('Planejado')} (R$)</th>
      <th style="text-align:right">${_labelModoProj('Real.')} (R$/${uEl})</th>
      <th style="text-align:right;color:var(--text2)">${_labelModoProj('Real.')} (R$)</th>
      <th style="text-align:right">Δ R$/${uEl}</th>${ytdHead}
    </tr></thead>
    <tbody>${rows}</tbody>
    <tfoot><tr style="font-weight:500;border-top:0.5px solid var(--border2)">
      <td>Total</td>
      <td style="text-align:right">${fmtDec(tp)}</td>
      <td style="text-align:right;color:var(--text2)">${fmtMont(tcp)}</td>
      <td style="text-align:right">${fmtDec(tr)}</td>
      <td style="text-align:right;color:var(--text2)">${fmtMont(tcr)}</td>
      <td style="text-align:right;color:${dt>0?'var(--red)':dt<0?'var(--green)':'var(--text3)'}">${dt===0?'—':(dt>0?'+':'')+fmtDec(dt)}</td>${ytdFoot}
    </tr></tfoot>
  </table>`;
}

function tabelaElementosDetalheHtml(porElemento, materialCodigo) {
  const uEl = esc(labelUnidade(materialCodigo));
  const ativos = porElemento;
  // Detalhe de um único pedido/contrato — todo elemento aqui é do mesmo
  // material, então dá pra aplicar aplicarConv() direto em cada um (ao
  // contrário de tabelas que somam vários materiais, aqui não tem
  // ponderação/diluição envolvida: 1 material = 1 fator só).
  const up  = e => aplicarConv(e.preco_unit_proj, materialCodigo);
  const ur  = e => aplicarConv(e.preco_unit_real, materialCodigo);

  const totUP = ativos.reduce((s,e)=>s+up(e),0);
  const totUR = ativos.reduce((s,e)=>s+ur(e),0);
  const totCP = ativos.reduce((s,e)=>s+e.custo_proj,0);
  const totCR = ativos.reduce((s,e)=>s+e.custo_real,0);
  const dU = totUR - totUP;
  // Colunas da tabela, para o colspan do painel de lançamentos: Elemento +
  // Planejado (R$/un, Montante) + Realizado (R$/un, Montante) + Δ R$/un.
  const NCOLS = 6;

  const rows = ativos.flatMap(e => {
    const dUnit  = ur(e) - up(e);
    const exp    = _elemLancExp[e.elemento];
    const mainRow = `<tr>
      <td>
        <button onclick="window._toggleElemLanc('${e.elemento}')" data-readonly-ok
          title="Ver top lançamentos"
          style="background:none;border:none;cursor:pointer;padding:0 4px 0 0;font-size:11px;
                 color:var(--blue);line-height:1;vertical-align:middle">${exp ? '▾' : '▸'}</button>
        ${ELEM_LABEL[e.elemento]||e.elemento}
      </td>
      <td style="text-align:right">${fmtDec(up(e))}</td>
      <td style="text-align:right;color:var(--text3)">${fmtRS(e.custo_proj)}</td>
      <td style="text-align:right">${fmtDec(ur(e))}</td>
      <td style="text-align:right;color:var(--text3)">${fmtRS(e.custo_real)}</td>
      <td style="text-align:right;color:${dUnit>0?'var(--red)':dUnit<0?'var(--green)':'var(--text3)'}">
        ${dUnit===0?'—':(dUnit>0?'+':'')+fmtDec(dUnit)}</td>
    </tr>`;
    const panelRow = `<tr id="elem-lanc-row-${e.elemento}" style="display:${exp?'':'none'}">
      <td colspan="${NCOLS}" style="padding:0">
        <div id="elem-lanc-${e.elemento}"
             style="padding:10px 14px;background:#F8FAFC;border-top:1px solid var(--border)">
          <span style="font-size:11px;color:var(--text3)">Carregando...</span>
        </div>
      </td>
    </tr>`;
    return [mainRow, panelRow];
  }).join('');

  return `<div class="tbl-detalhe" style="overflow-x:auto"><table>
    <thead>
      <tr>
        <th rowspan="2" style="vertical-align:bottom;padding-bottom:8px">Elemento</th>
        <th colspan="2" style="text-align:center;border-left:0.5px solid var(--border);font-size:10px;color:var(--text3)">${_labelModoProj('Planejado')}</th>
        <th colspan="2" style="text-align:center;border-left:0.5px solid var(--border);font-size:10px;color:var(--text3)">Realizado (KOB1)</th>
        <th colspan="1" style="text-align:center;border-left:0.5px solid var(--border);font-size:10px;color:var(--text3)">Variação</th>
      </tr>
      <tr>
        <th style="text-align:right;border-left:0.5px solid var(--border)">R$/${uEl}</th><th style="text-align:right">Montante</th>
        <th style="text-align:right;border-left:0.5px solid var(--border)">R$/${uEl}</th><th style="text-align:right">Montante</th>
        <th style="text-align:right;border-left:0.5px solid var(--border)">Δ R$/${uEl}</th>
      </tr>
    </thead>
    <tbody>${rows}</tbody>
    <tfoot><tr style="font-weight:500;border-top:0.5px solid var(--border2)">
      <td>Total</td>
      <td style="text-align:right">${fmtDec(totUP)}</td><td style="text-align:right;color:var(--text3)">${fmtRS(totCP)}</td>
      <td style="text-align:right">${fmtDec(totUR)}</td><td style="text-align:right;color:var(--text3)">${fmtRS(totCR)}</td>
      <td style="text-align:right;color:${dU>0?'var(--red)':dU<0?'var(--green)':'var(--text3)'}">
        ${dU===0?'—':(dU>0?'+':'')+fmtDec(dU)}</td>
    </tr></tfoot>
  </table></div>`;
}

function _periodoParams() {
  if (_periodo === 'mes') {
    return {
      periodo: 'mes',
      mes:     document.getElementById('sel-mes-ana')?.value,
      ano:     document.getElementById('sel-ano-ana')?.value,
    };
  }
  return { periodo: 'fy', ..._paramsFY() };
}

function _lancamentoCard(l, volReal, isTodos) {
  const unitCor = l.custo_unit > 0 ? 'var(--red)' : l.custo_unit < 0 ? 'var(--green)' : 'var(--text3)';
  const data    = l.data_documento ? l.data_documento.slice(0, 7) : '—';
  const denom   = l.denom_objeto || '—';
  const barra   = l.pct_top > 0
    ? `<div style="height:3px;border-radius:2px;background:${l.custo_unit>=0?COR_PIOR:COR_MELHOR};
                   width:${Math.min(l.pct_top,100)}%;margin-top:5px;opacity:0.7"></div>`
    : '';
  return `
    <div style="padding:8px 10px;border-radius:6px;background:white;
                border:0.5px solid var(--border);margin-bottom:6px">
      <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:8px">
        <div style="min-width:0">
          <div style="font-size:12px;font-weight:600;color:var(--text1);white-space:nowrap">
            Ordem ${l.ordem}
            ${l.documento_compras ? `<span style="font-size:10px;font-weight:400;color:var(--text2);margin-left:6px">Doc. Compras ${l.documento_compras}</span>` : ''}
            <span style="font-size:10px;font-weight:400;color:var(--text3);margin-left:6px">${l.tipo_documento} · CC ${l.classe_custo} · ${data}</span>
          </div>
          <div style="font-size:11px;color:var(--text2);margin-top:2px;
                      overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="${esc(denom)}">
            <span style="color:var(--text3)">Denominação:</span> ${esc(denom)}
          </div>
          <div style="font-size:10px;color:var(--text3);margin-top:1px">${esc(l.classe_descricao)}</div>
          ${l.quantidade && l.unidade ? `<div style="font-size:10px;color:var(--text3);margin-top:1px">Volume: ${fmtNum(l.quantidade)} ${esc(l.unidade)}</div>` : ''}
        </div>
        <div style="text-align:right;flex-shrink:0">
          <div style="font-size:12px;font-weight:600;color:var(--text1)">${fmtRS(l.valor_rs)}</div>
          <div style="font-size:11px;color:${unitCor};margin-top:1px">
            ${l.custo_unit >= 0 ? '+' : ''}${fmtDec(l.custo_unit)} R$/${esc(labelUnidadeNativa())}
          </div>
          <div style="font-size:10px;color:var(--text3)">${l.pct_top.toFixed(1)}% do ${isTodos ? 'total' : 'top'}</div>
        </div>
      </div>
      ${barra}
    </div>`;
}

/**
 * Tabela de lançamentos KOB1 agrupada por período.
 * @param {Array}  lancamentos    - array de lançamentos
 * @param {object} opts
 *   subGroup       {string|null}  - campo para sub-agrupamento dentro do período (ex: 'documento_compras')
 *   volClasseFilter{number|null}  - código de classe para calcular volume (null = soma todos)
 */
// `subGroup`: nome do campo a agrupar, ou funcao (l => chave) quando a chave
// util nao e' um campo cru — OUTROS agrupa por classe de custo e o cabecalho
// precisa do codigo E da descricao ("48800106 — Transf. custo"), senao o grupo
// aparece como um numero solto.
function _tabelaLancamentosHtml(lancamentos, { subGroup = null, volClasseFilter = null } = {}) {
  const chaveGrupo = typeof subGroup === 'function'
    ? subGroup
    : (l => l[subGroup] ?? '—');
  // ── helpers de linha ──────────────────────────────────────────────────
  const linhaLanc = l => {
    const volume    = l.quantidade && l.unidade ? `${fmtNum(l.quantidade)} ${l.unidade}` : '—';
    const custoUnit = l.quantidade ? `${fmtDec(l.valor_rs / l.quantidade)} R$/${l.unidade}` : '—';
    const classeTitle = `${l.classe_custo||''} — ${l.classe_descricao||''}`.trim();
    return `<tr>
      <td style="max-width:200px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis"
          title="${esc(classeTitle)}">
        <span style="font-family:var(--font-mono);font-size:10px;color:var(--text3)">${l.classe_custo||''}</span>
        <span style="margin-left:4px;font-size:11px">${esc(l.classe_descricao||'—')}</span>
      </td>
      <td style="text-align:right">${fmtRS(l.valor_rs)}</td>
      <td style="text-align:right">${volume}</td>
      <td style="max-width:220px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap"
          title="${esc(l.denom_objeto||l.nr_doc_referencia||'')}">${esc(l.denom_objeto||l.nr_doc_referencia||'—')}</td>
      <td style="text-align:right">${custoUnit}</td>
    </tr>`;
  };

  const linhaTotal = (rows, label, destaque = false) => {
    const totalValor = rows.reduce((s,l) => s+l.valor_rs, 0);
    const volRows    = volClasseFilter ? rows.filter(l => l.classe_custo === volClasseFilter) : rows;
    const totalVol   = volRows.reduce((s,l) => s+(l.quantidade||0), 0);
    const unidade    = volRows.find(l => l.unidade)?.unidade || '';
    const volStr     = totalVol ? `${fmtNum(totalVol)} ${unidade}` : '—';
    const unitStr    = totalVol ? `${fmtDec(totalValor/totalVol)} R$/${unidade}` : '—';
    const trSty = destaque
      ? 'font-weight:700;border-top:1.5px solid var(--blue);background:var(--bg2)'
      : 'background:#CCE5FF !important';
    const tdSty = `text-align:right${destaque?';font-weight:700;font-size:12px':';font-weight:600;color:var(--badge-blue-text) !important'}`;
    const tdLbl = destaque ? '' : 'color:var(--badge-blue-text) !important;font-weight:600';
    return `<tr style="${trSty}">
      <td style="${tdLbl}"></td>
      <td style="${tdSty}">${fmtRS(totalValor)}</td>
      <td style="${tdSty}">${volStr}</td>
      <td style="${tdLbl}">${esc(label)}</td>
      <td style="${tdSty}">${unitStr}</td>
    </tr>`;
  };

  // ── agrupar por período ───────────────────────────────────────────────
  const porPeriodo = new Map();
  lancamentos.forEach(l => {
    const key = `${l.exercicio}-${String(l.periodo).padStart(2,'0')}`;
    if (!porPeriodo.has(key)) porPeriodo.set(key, []);
    porPeriodo.get(key).push(l);
  });
  const periodosOrd = [...porPeriodo.entries()].sort((a,b) => a[0].localeCompare(b[0]));

  const tabelaPeriodo = (key, periodoRows) => {
    const [exercicio, periodo] = key.split('-').map(Number);
    const label = `${MESES_LABEL[periodo]}/${exercicio}`;

    let corpo;
    if (subGroup) {
      // Sub-agrupar por campo (ex: documento_compras para COLHEITA)
      const grupos = new Map();
      periodoRows.forEach(l => {
        const k = chaveGrupo(l);
        if (!grupos.has(k)) grupos.set(k, []);
        grupos.get(k).push(l);
      });
      const ordenados = [...grupos.entries()].sort((a,b) =>
        b[1].reduce((s,l) => s+Math.abs(l.valor_rs), 0) -
        a[1].reduce((s,l) => s+Math.abs(l.valor_rs), 0)
      );
      corpo = ordenados.map(([gKey, rows]) => {
        const hdr = `<tr><td colspan="5"
          style="font-size:11px;font-weight:600;color:var(--badge-blue-text) !important;padding:5px 10px;
                 letter-spacing:.03em;background:#E6F1FB !important">${esc(gKey)}</td></tr>`;
        const linhas = [...rows].sort((a,b) => Math.abs(b.valor_rs)-Math.abs(a.valor_rs)).map(linhaLanc).join('');
        const sub    = ordenados.length > 1 ? linhaTotal(rows, 'Subtotal') : '';
        return hdr + linhas + sub;
      }).join('');
    } else {
      corpo = [...periodoRows].sort((a,b) => Math.abs(b.valor_rs)-Math.abs(a.valor_rs)).map(linhaLanc).join('');
    }

    return `
      <div style="margin-bottom:8px">
        <div style="font-size:11px;font-weight:600;color:var(--blue);
                    margin-bottom:6px;text-transform:uppercase;letter-spacing:.06em">
          ${esc(label)}
        </div>
        <div style="overflow-x:auto">
          <table class="tbl-compact">
            <thead><tr>
              <th>Classe de custo</th>
              <th style="text-align:right">Valor</th>
              <th style="text-align:right">Volume</th>
              <th>Denominação</th>
              <th style="text-align:right">Custo unitário</th>
            </tr></thead>
            <tbody>${corpo}</tbody>
            <tfoot>${linhaTotal(periodoRows, 'Subtotal')}</tfoot>
          </table>
        </div>
      </div>`;
  };

  return periodosOrd.map(([k, rows]) => tabelaPeriodo(k, rows)).join('') + `
    <div style="margin-top:8px;padding-top:4px;border-top:1px solid var(--border)">
      <div style="overflow-x:auto">
        <table class="tbl-compact">
          <tbody>${linhaTotal(lancamentos, 'Total Geral', true)}</tbody>
        </table>
      </div>
    </div>`;
}

window._toggleElemLanc = async function(elemento) {
  if (!_drill) return;
  const wasOpen = _elemLancExp[elemento];
  _elemLancExp[elemento] = !wasOpen;

  const row = document.getElementById(`elem-lanc-row-${elemento}`);
  const box = document.getElementById(`elem-lanc-${elemento}`);
  const btn = row?.previousElementSibling?.querySelector('button');
  if (!row || !box) return;

  if (wasOpen) {
    row.style.display = 'none';
    if (btn) btn.textContent = '▸';
    return;
  }

  row.style.display = '';
  if (btn) btn.textContent = '▾';
  box.innerHTML = '<span style="font-size:11px;color:var(--text3)">Carregando...</span>';

  try {
    // Mesmo recorte do drill: em Consolidado a linha soma as filiais, e sem
    // mandar o flag a abertura procuraria so' na filial do pedido que carregava
    // o clique — um elemento que so' existe em outra filial vinha vazio.
    const params = { ..._periodoParams(), elemento };
    if (_consolidado) params.consolidado = 1;
    const data = await api.analises.topLancamentos(_drill, params);
    if (!data.lancamentos?.length) {
      box.innerHTML = '<span style="font-size:11px;color:var(--text3)">Nenhum lançamento encontrado.</span>';
      return;
    }
    const header = `
      <div style="font-size:11px;font-weight:600;color:var(--text2);margin-bottom:8px;
                  display:flex;justify-content:space-between">
        <span>Todos os ${data.lancamentos.length} lançamentos · ${ELEM_LABEL[elemento]||elemento}</span>
        <span style="font-weight:400;color:var(--text3)">Volume real: ${fmtNum(data.vol_real)} m³</span>
      </div>`;
    // COLHEITA e MATERIAL: sub-agrupam por documento_compras
    // COLHEITA: filtra volume pela classe 40120616 para evitar double-counting
    // OUTROS: e' o balde largo do plano de contas — 14 classes, contra 2 ou 3
    // de cada outro elemento —, entao aberto ele e' uma lista solta de
    // lancamentos de naturezas que nao se somam (transferencia de custo,
    // depreciacao, consultoria, manutencao). Agrupa por CLASSE DE CUSTO, e nao
    // por documento_compras como os outros dois: nesses lancamentos o
    // documento_compras vem nulo, entao aquele eixo jogaria tudo num grupo "—".
    const optsTabela =
      elemento === 'COLHEITA'  ? { subGroup: 'documento_compras', volClasseFilter: 40120616 } :
      elemento === 'MATERIAL'  ? { subGroup: 'documento_compras' } :
      elemento === 'OUTROS'    ? { subGroup: l => `${l.classe_custo ?? '—'}${l.classe_descricao ? ' — ' + l.classe_descricao : ''}` } :
      {};
    box.innerHTML = header + _tabelaLancamentosHtml(data.lancamentos, optsTabela);
    box.style.maxHeight = '700px';
    box.style.overflowY = 'auto';
  } catch(e) {
    box.innerHTML = `<span style="font-size:11px;color:var(--red)">Erro: ${e.message}</span>`;
  }
};

function tabelaMaterialHtml(porMaterial) {
  if (!porMaterial?.length) return '<div class="empty-state">Sem dados.</div>';

  // LINHAS: na unidade do toggle — em "Eq. Eucalipto", preço ÷ fator e volume
  // × fator (ver aplicarConv/converterVol); em "Nativo", a unidade de cada
  // material, com o rótulo ao lado do nome porque aí a coluna mistura
  // R$/kg com R$/m³.
  // TOTAL: Σ R$ ÷ Σ volume convertido — o mesmo de `pondera`, calculado dos
  // campos CRUS do payload, nunca do que a linha exibe.
  //
  // Em "Eq. Eucalipto" a coluna fecha na vertical: a média das linhas
  // ponderada pelo volume eq. dá exatamente o total. Em "Nativo" não fecha, e
  // não tem como fechar — o que soma ali é o montante (coluna de R$), que é
  // invariante à unidade.
  let totVolProj = 0, totVolReal = 0, totCustoProj = 0, totCustoReal = 0;
  let somaPondUp = 0, pesoProj = 0, somaPondUr = 0, pesoReal = 0;
  let totVolProjYtd = 0, somaPondUpYtd = 0, pesoYtd = 0;
  const temYtd = porMaterial.some(g => g.custo_unit_proj_ytd != null);

  const rows = porMaterial.map(g => {
    const matCod = g.material_codigo ?? g.chave;
    // Exibido na linha: a unidade do toggle (sufixo Ex). Acumulado para o
    // total: montante (R$) no numerador e volume convertido no denominador,
    // sempre dos campos crus.
    const vp = g.vol_proj || 0, vr = g.vol_real || 0;
    totVolProj   += converterVol(vp, matCod);
    totVolReal   += converterVol(vr, matCod);
    totCustoProj += g.custo_proj;
    totCustoReal += g.custo_real;
    const up = g.custo_unit_proj || 0;
    const ur = g.custo_unit_real || 0;
    somaPondUp += up * vp; pesoProj += converterVol(vp, matCod);
    somaPondUr += ur * vr; pesoReal += converterVol(vr, matCod);
    const vpEx = converterVol(vp, matCod), vrEx = converterVol(vr, matCod);
    const upEx = aplicarConv(up, matCod),  urEx = aplicarConv(ur, matCod);
    const desvioUnit = urEx - upEx;
    const dc = desvioUnit > 0 ? 'var(--red)' : desvioUnit < 0 ? 'var(--green)' : 'var(--text3)';
    // Só YTD do lado projetado: o Realizado é sempre 100% YTD, e o YTG saiu a
    // pedido do usuário (14/10/2026).
    let ytdCols = '';
    if (temYtd) {
      const vpYtd  = g.vol_proj_ytd ?? 0;
      const upYtd  = g.custo_unit_proj_ytd ?? 0;
      totVolProjYtd  += converterVol(vpYtd, matCod);
      somaPondUpYtd  += upYtd * vpYtd;   pesoYtd += converterVol(vpYtd, matCod);
      ytdCols = `
      <td style="text-align:right;border-left:0.5px solid var(--border);color:var(--text3)">${fmtDec(aplicarConv(upYtd, matCod))}</td>
      <td style="text-align:right;color:var(--text3)">${fmtNum(converterVol(vpYtd, matCod))}</td>`;
    }
    // Em "Nativo" o rótulo vai ao lado do nome: sem ele a coluna mistura
    // R$/kg com R$/m³ sem avisar. Em "Eq. Eucalipto" todas as linhas estão na
    // mesma unidade e o cabeçalho já diz qual.
    const unNat = labelUnidadeNativa(matCod);
    const selo = _convAtivo ? '' :
      ` <span style="font-size:9px;color:var(--text3)">(${esc(unNat)})</span>`;
    return `<tr>
      <td style="white-space:nowrap">${esc(g.label)}${selo}</td>
      <td style="text-align:right">${fmtDec(upEx)}</td>
      <td style="text-align:right;color:var(--text2)">${fmtMont(g.custo_proj)}</td>
      <td style="text-align:right">${fmtDec(urEx)}</td>
      <td style="text-align:right;color:var(--text2)">${fmtMont(g.custo_real)}</td>
      <td style="text-align:right">${fmtNum(vpEx)}</td>
      <td style="text-align:right">${fmtNum(vrEx)}</td>
      <td style="text-align:right;color:${dc}">${desvioUnit===0?'—':(desvioUnit>0?'+':'')+fmtDec(desvioUnit)}</td>${ytdCols}
    </tr>`;
  }).join('');

  const totUp   = pesoProj > 0 ? somaPondUp / pesoProj : 0;
  const totUr   = pesoReal > 0 ? somaPondUr / pesoReal : 0;
  const dUnitT  = totUr - totUp;
  const S = 'font-weight:600;border-top:1.5px solid var(--border2)';
  const totUpYtd = pesoYtd > 0 ? somaPondUpYtd / pesoYtd : 0;
  const ytdFoot = temYtd ? `
    <td style="text-align:right;border-left:0.5px solid var(--border);${S}">${fmtDec(totUpYtd)}</td>
    <td style="text-align:right;${S}">${fmtNum(totVolProjYtd)}</td>` : '';
  // "un. nativa" em vez de m³: no modo Nativo cada linha está na unidade do
  // seu material (o selo ao lado do nome diz qual), e o rodapé soma volumes de
  // unidades diferentes — foi decisão do Anderson manter esse modo assim.
  const uCol = _convAtivo ? 'm³ eq.' : 'un. nativa';
  const ytdHead = temYtd ? `
        <th style="text-align:right;border-left:0.5px solid var(--border);color:var(--text3)">Planejado YTD (R$/${esc(uCol)})</th>
        <th style="text-align:right;color:var(--text3)">Vol. planejado YTD</th>` : '';
  const tfoot = `<tfoot><tr>
    <td style="${S}">Total</td>
    <td style="text-align:right;${S}">${fmtDec(totUp)}</td>
    <td style="text-align:right;color:var(--text2);${S}">${fmtMont(totCustoProj)}</td>
    <td style="text-align:right;${S}">${fmtDec(totUr)}</td>
    <td style="text-align:right;color:var(--text2);${S}">${fmtMont(totCustoReal)}</td>
    <td style="text-align:right;${S}">${fmtNum(totVolProj)}</td>
    <td style="text-align:right;${S}">${fmtNum(totVolReal)}</td>
    <td style="text-align:right;color:${dUnitT>0?'var(--red)':dUnitT<0?'var(--green)':'var(--text3)'};${S}">${dUnitT===0?'—':(dUnitT>0?'+':'')+fmtDec(dUnitT)}</td>${ytdFoot}
  </tr></tfoot>`;

  return `<table>
      <thead><tr>
        <th style="white-space:nowrap">Material</th>
        <th style="text-align:right">Custo planejado (R$/${esc(uCol)})</th>
        <th style="text-align:right;color:var(--text2)">Planejado (R$)</th>
        <th style="text-align:right">Custo real. (R$/${esc(uCol)})</th>
        <th style="text-align:right;color:var(--text2)">Real. (R$)</th>
        <th style="text-align:right">Vol. planejado (${esc(uCol)})</th>
        <th style="text-align:right">Vol. real. (${esc(uCol)})</th>
        <th style="text-align:right">Desvio (R$/${esc(uCol)})</th>${ytdHead}
      </tr></thead>
      <tbody>${rows}</tbody>
      ${tfoot}
    </table>`;
}

function _theadForn() {
  // "un. nativa" e não "m³": em Nativo cada contrato está na unidade do seu
  // material (kg, TO, m³) e a coluna mistura as três.
  const u = _convAtivo ? 'm³ eq.' : 'un. nativa';
  // `extra`: estilo próprio da coluna (as faixas de cor dos blocos Impacto e
  // Contribuição), que antes obrigava aquelas colunas a serem <th> fixos e,
  // por isso, não ordenáveis.
  const th = (key, label, fg='', extra='', dica='') => {
    const active = _sortForn.key === key;
    const arrow  = active ? (_sortForn.dir === 1 ? ' ↑' : ' ↓') : ' ⇅';
    const ac     = active ? 'color:var(--blue)' : 'color:var(--text3)';
    return `<th ${fg?`data-fg="${fg}"`:''}${dica?` title="${dica}"`:''}
      style="text-align:right;cursor:pointer;user-select:none;white-space:nowrap;${extra}"
      onclick="window._sortFornBy('${key}')">${label}<span style="font-size:10px;${ac}">${arrow}</span></th>`;
  };
  const elemThs = ELEMENTOS.map(e => `
    <th data-fg="elems" style="text-align:right;border-left:0.5px solid var(--border);font-size:10px;white-space:nowrap;background:${ELEM_PROJ[e]};color:#333">${ELEM_LABEL[e]||e} planejado R$/${u}</th>
    <th data-fg="elems" style="text-align:right;font-size:10px;white-space:nowrap;background:${ELEM_REAL[e]};color:#fff">${ELEM_LABEL[e]||e} real. R$/${u}</th>
    <th data-fg="ytd" style="text-align:right;font-size:10px;white-space:nowrap;background:${ELEM_PROJ[e]};color:#333">${ELEM_LABEL[e]||e} planejado YTD (R$/${u})</th>
    <th data-fg="ytd" style="text-align:right;font-size:10px;white-space:nowrap;background:${ELEM_PROJ[e]};color:#333">${ELEM_LABEL[e]||e} planejado YTG (R$/${u})</th>`).join('');

  return `<tr>
    <th data-fg="forn">Fornecedor</th>
    <th data-fg="ident">Fazenda</th>
    <th data-fg="ident">Contrato</th>
    <th data-fg="ident">Filial</th>
    ${th('vol_proj',   `Vol. planejado (${u})`,   'vol')}
    ${th('vol_real',   `Vol. real. (${u})`,   'vol')}
    ${th('custo_proj', `Custo planejado (R$/${u})`, 'custo')}
    ${th('custo_real', `Custo real. (R$/${u})`, 'custo')}
    ${th('desvio',     `Desvio (R$/${u})`,      'custo',  '',
      'Custo unitário realizado menos o planejado. No rodapé é o desvio do grupo — o mesmo número '
    + 'do card Custo unitário realizado do dashboard. Quem decompõe esse número é o bloco Efeito no desvio.')}
    ${th('imp_vol',   'Imp. vol. (R$)',   'impacto', 'border-left:1.5px solid var(--border2);background:rgba(99,102,241,0.12);color:var(--text1)',
      'Quanto o volume fora do plano custou, avaliado ao preço PLANEJADO: '
    + '(vol. realizado − vol. planejado) × R$/un planejado. Em R$ totais.')}
    ${th('imp_preco', 'Imp. preço (R$)',  'impacto', 'background:rgba(99,102,241,0.12);color:var(--text1)',
      'R$ realizado menos o que o plano custaria no volume que de fato entrou. Em R$ totais. '
    + 'Parte do DINHEIRO realizado, e não de unitário × volume — por isso custo lançado SEM volume '
    + 'aparece aqui inteiro, em vez de zerar.')}
    ${th('imp_total', 'Imp. total (R$)',  'impacto', 'background:rgba(99,102,241,0.18);color:var(--text1);font-weight:600',
      'Imp. vol. + Imp. preço = custo realizado − custo planejado, em R$ totais. '
    + 'NÃO compare com a coluna Desvio: um é dinheiro, o outro é preço médio. '
    + 'Quem decompõe o Desvio é o bloco Efeito no desvio.')}
    ${th('contrib',   '% Contrib. média', 'contrib', 'background:rgba(16,185,129,0.10);color:var(--text1)',
      'Participação deste pedido no R$ realizado do grupo. É peso em DINHEIRO, não em volume: '
    + 'um pedido pequeno e caro pode ter % maior que um grande e barato. Fecha em 100%.')}
    ${th('imp_media', `Imp. na média (R$/${u})`, 'contrib', 'background:rgba(16,185,129,0.10);color:var(--text1)',
      'Quanto este pedido puxa a média REALIZADA do grupo. +2,50 significa que sem ele a média '
    + 'seria R$ 2,50 menor. Mede dispersão em torno da média realizada e ignora o plano — por isso '
    + 'a coluna soma zero, e o rodapé mostra um travessão.')}
    ${th('ef_preco', `Ef. preço (R$/${u})`, 'efeito', 'border-left:1.5px solid var(--border2);background:rgba(245,158,11,0.10);color:var(--text1)',
      'Parcela do Desvio que veio de PREÇO: R$ realizado menos o que o plano custaria no volume que '
    + 'entrou, dividido pelo volume do grupo. Custo lançado sem volume entra inteiro aqui.')}
    ${th('ef_mix',   `Ef. mix (R$/${u})`,   'efeito', 'background:rgba(245,158,11,0.10);color:var(--text1)',
      'Parcela do Desvio que veio de MUDANÇA DE PARTICIPAÇÃO, sem ninguém mudar de preço. '
    + 'Quem planejou abaixo da média e não entregou puxa a média para cima; quem entregou mais que '
    + 'o plano ganha peso. Ef. preço + Ef. mix = o Desvio do rodapé.')}
    <th data-fg="ytd" style="text-align:right;white-space:nowrap;border-left:1.5px solid var(--border2);background:var(--bg2);color:var(--blue)">Vol. planejado YTD (${u})</th>
    <th data-fg="ytd" style="text-align:right;white-space:nowrap;background:var(--bg2);color:var(--text2)">Vol. planejado YTG (${u})</th>
    <th data-fg="ytd" style="text-align:right;white-space:nowrap;background:var(--bg2);color:var(--blue)">Custo planejado YTD (R$/${u})</th>
    <th data-fg="ytd" style="text-align:right;white-space:nowrap;background:var(--bg2);color:var(--text2)">Custo planejado YTG (R$/${u})</th>
    ${elemThs}
  </tr>`;
}

// `totais` (de _calcImpTotais) só é necessário para 'imp_media', cujo valor
// depende da média do grupo. As demais chaves são função só da própria linha —
// inclusive 'contrib', que é monotônica em (volume × custo unitário), o
// numerador do percentual.
function _fornSortVal(c, key, totais) {
  const volReal = c.total_vol_real || 0;
  const unitReal = c.custo_unit_real || 0;
  switch (key) {
    case 'vol_proj':   return converterVol(c.total_vol_proj || 0, c.material_codigo);
    case 'vol_real':   return converterVol(volReal, c.material_codigo);
    case 'custo_proj': return aplicarConv(c.custo_unit_proj || 0, c.material_codigo);
    case 'custo_real': return aplicarConv(unitReal, c.material_codigo);
    case 'desvio':     return unitReal - (c.custo_unit_proj || 0);
    // Mesmas fórmulas das células (ver _rowContrato e _calcImpTotais) — se uma
    // mudar, a outra tem de acompanhar, senão a seta ordena por um número que
    // não é o que está escrito na coluna.
    case 'imp_vol':    return (volReal - (c.total_vol_proj || 0)) * (c.custo_unit_proj || 0);
    case 'imp_preco':  return (c.custo_real_total || 0) - (c.custo_unit_proj || 0) * volReal;
    case 'imp_total':  return (volReal - (c.total_vol_proj || 0)) * (c.custo_unit_proj || 0)
                            + (c.custo_real_total || 0) - (c.custo_unit_proj || 0) * volReal;
    case 'contrib':    return c.custo_real_total || 0;
    case 'imp_media': {
      if (!totais?.volReal) return 0;
      const vRc = converterVol(volReal, c.material_codigo);
      return ((c.custo_real_total || 0) - (totais.rsReal / totais.volReal) * vRc) / totais.volReal;
    }
    case 'ef_preco':   return _efeitosUnit(c, totais).preco;
    case 'ef_mix':     return _efeitosUnit(c, totais).mix;
    default: return 0;
  }
}

function _sortarContratos(arr, totais) {
  if (!_sortForn.key) return arr;
  return [...arr].sort((a, b) =>
    (_fornSortVal(a, _sortForn.key, totais) - _fornSortVal(b, _sortForn.key, totais)) * _sortForn.dir
  );
}

function tabelaContratosHtml(contratos, filialFiltro) {
  if (!contratos?.length) return '<div class="empty-state">Sem dados.</div>';
  _fornCache = { contratos, filial: filialFiltro };
  return `<div id="forn-table-wrap">${_innerFornHtml(contratos, filialFiltro)}</div>`;
}

function _innerFornHtml(contratos, filialFiltro) {
  const comDados = contratos.filter(c =>
    (c.custo_unit_proj || 0) > 0 || (c.custo_unit_real || 0) > 0 ||
    Math.abs(c.custo_proj_total || 0) > 0.01 || Math.abs(c.custo_real_total || 0) > 0.01
  );
  // Consolidado não tem mais nível de filial para agrupar (cada linha já é o
  // contrato inteiro) — sobra só a quebra por material, que continua valendo:
  // materiais de unidades diferentes não somam volume na mesma tabela.
  const porFilial = !filialFiltro && !_consolidado;
  const agrupar   = porFilial || _consolidado;

  const _FC_DICA = {
    impacto: 'Decompõe o custo TOTAL (R$): quanto veio de volume fora do plano e quanto veio de '
           + 'preço. As duas colunas somam custo realizado − custo planejado.',
    contrib: 'Peso de cada pedido no R$ do grupo, e quanto cada um desloca a média realizada.',
    efeito:  'Decompõe o DESVIO UNITÁRIO (R$/un) em preço e mix. As duas colunas somam exatamente '
           + 'o Desvio do rodapé — é aqui que o controle fecha.',
  };
  const _fcBtn = (g, label) => {
    const on = _colsForn[g];
    const dica = _FC_DICA[g];
    return `<button data-fcg="${g}" data-readonly-ok onclick="window._toggleFornCols('${g}')"
      ${dica ? `title="${dica}"` : ''}
      style="font-size:11px;padding:2px 9px;height:22px;cursor:pointer;
             border-radius:var(--radius);
             border:1px solid ${on?'var(--blue)':'var(--border2)'};
             background:${on?'var(--blue)':'var(--bg2)'};
             color:${on?'#fff':'var(--text2)'}">${label}</button>`;
  };
  const colToggleBar = `
    <div style="display:flex;gap:5px;flex-wrap:wrap;align-items:center;margin-bottom:8px">
      <span style="font-size:11px;color:var(--text3);margin-right:2px">Colunas:</span>
      ${_fcBtn('forn',     'Fornecedor')}
      ${_fcBtn('ident',    'Identificação')}
      ${_fcBtn('vol',      'Volume')}
      ${_fcBtn('custo',    'Custo unit.')}
      ${_fcBtn('impacto',  'Impacto')}
      ${_fcBtn('contrib',  'Contribuição')}
      ${_fcBtn('efeito',   'Efeito no desvio')}
      ${_fcBtn('elems',    'Elementos')}
      ${_fcBtn('ytd',      'YTD/YTG')}
    </div>
    <!-- São DUAS decomposições diferentes na mesma tabela, e a confusão previsível
         é tentar reconciliar uma com a outra. A nota diz, em uma linha, o que
         cada bloco fecha — o resto do detalhe fica no title de cada coluna. -->
    <div style="font-size:11px;color:var(--text3);margin-bottom:8px;line-height:1.5">
      <strong style="color:var(--text2)">Impacto</strong> soma em <strong>R$</strong> e fecha em
      custo realizado − planejado. <strong style="color:var(--text2)">Efeito no desvio</strong>
      soma em <strong>R$/${_convAtivo ? 'm³ eq.' : 'un. nativa'}</strong> e fecha no
      <strong>Desvio</strong> do rodapé. Não somam entre si. Passe o mouse no cabeçalho de cada
      coluna para o detalhe.
    </div>`;

  if (!agrupar) {
    const totais = _calcImpTotais(comDados);
    const rows = _sortarContratos(comDados, totais).map(c => _rowContrato(c, totais)).join('');
    return `
      ${colToggleBar}
      <div id="forn-scroll" style="overflow-x:auto;max-height:400px;overflow-y:auto">
        <table>
          <thead>${_theadForn()}</thead>
          <tbody>${rows}</tbody>
          ${_tfootForn(contratos)}
        </table>
      </div>
      <p style="font-size:11px;color:var(--text3);margin-top:6px">Clique em um fornecedor para detalhar</p>`;
  }

  // Modo agrupado: Filial → Material → Fornecedores (em Consolidado, só Material)
  const grupos = {};
  comDados.forEach(c => {
    const f = porFilial ? (c.filial || '—') : '*';
    const m = c.material_codigo || '—';
    if (!grupos[f]) grupos[f] = {};
    if (!grupos[f][m]) grupos[f][m] = { descricao: c.material_descricao || m, pedidos: [] };
    grupos[f][m].pedidos.push(c);
  });

  const html = Object.keys(grupos).sort().map(fil => {
    const mats = grupos[fil];
    return `
      <div style="margin-bottom:12px">
        ${porFilial ? `<div style="font-size:11px;font-weight:600;color:var(--blue);
                    margin-bottom:6px;text-transform:uppercase;letter-spacing:.06em">
          Filial ${fil}
        </div>` : ''}
        ${Object.keys(mats).map(mat => {
          const { descricao, pedidos } = mats[mat];
          // Totais ANTES da ordenação: 'imp_media' ordena por um valor que
          // depende da média do grupo.
          const totaisGrupo = _calcImpTotais(pedidos);
          const sorted = _sortarContratos(pedidos, totaisGrupo);
          const rows = sorted.map(c => _rowContrato(c, totaisGrupo)).join('');
          return `
            <div style="margin-bottom:8px">
              <div style="font-size:11px;color:var(--text2);font-weight:500;
                          margin-bottom:4px;padding-left:8px;border-left:2px solid var(--border)">
                ${esc(descricao)}
              </div>
              <div class="forn-scroll-group" style="overflow-x:auto;max-height:300px;overflow-y:auto">
                <table>
                  <thead>${_theadForn()}</thead>
                  <tbody>${rows}</tbody>
                  ${_tfootForn(pedidos)}
                </table>
              </div>
            </div>`;
        }).join('')}
      </div>`;
  }).join('');

  return `${colToggleBar}<div id="forn-scroll" style="max-height:600px;overflow-y:auto">${html}</div>
    <p style="font-size:11px;color:var(--text3);margin-top:6px">Clique em um fornecedor para detalhar</p>`;
}

function _calcImpTotais(arr) {
  return arr.reduce((acc, c) => {
    acc.impVT   += ((c.total_vol_real||0)-(c.total_vol_proj||0))*(c.custo_unit_proj||0);
    // Mesma fórmula de _rowContrato::impP — ver o porquê do dinheiro lá.
    acc.impPT   += (c.custo_real_total||0) - (c.custo_unit_proj||0)*(c.total_vol_real||0);
    // Dinheiro realizado, não unitário × volume: é o mesmo numerador que
    // _agregarMontantes usa no rodapé, e é o que faz rsReal/volReal dar o MESMO
    // custo unitário que o dashboard mostra. Com unitário × volume o custo
    // lançado sem volume sumia daqui e a "média" desta coluna ficava abaixo da
    // do topo da tela, sem nada explicando a diferença.
    acc.rsReal  += (c.custo_real_total||0);
    acc.rsProj  += (c.custo_proj_total||0);
    // Volume CONVERTIDO, como no rodapé (_agregarMontantes): é o que faz
    // rsReal/volReal e os efeitos abaixo saírem na unidade do cabeçalho.
    acc.volReal += converterVol(c.total_vol_real||0, c.material_codigo);
    acc.volProj += converterVol(c.total_vol_proj||0, c.material_codigo);
    return acc;
  }, { impVT: 0, impPT: 0, rsReal: 0, rsProj: 0, volReal: 0, volProj: 0 });
}

// Decomposição do DESVIO UNITÁRIO (realizado − planejado) em duas parcelas, na
// unidade exibida:
//
//   preço = (R$ realizado − o que o plano custaria no volume que entrou) ÷ vol. do grupo
//   mix   = preço planejado × (participação no realizado − participação no plano)
//
// Somadas em todas as linhas dão EXATAMENTE `unitReal − unitProj` do rodapé —
// que é o mesmo número do card "Custo unitário realizado" do dashboard. É por
// isso que o numerador do preço é dinheiro e não `unit × vol`: assim o custo
// lançado sem volume entra na conta em vez de zerar.
//
// O mix responde "quem planejou e não entregou": quem sai do mix tendo preço
// ABAIXO da média puxa a média para cima, mesmo sem ter comprado nada fora do
// preço. É o efeito que nenhuma coluna de R$ mostra, porque em R$ ele aparece
// diluído no Imp. vol.
function _efeitosUnit(c, totais) {
  const vR = converterVol(c.total_vol_real || 0, c.material_codigo);
  const vP = converterVol(c.total_vol_proj || 0, c.material_codigo);
  const up = vP > 0 ? (c.custo_proj_total || 0) / vP : 0;
  const preco = totais?.volReal > 0 ? ((c.custo_real_total || 0) - up * vR) / totais.volReal : 0;
  const mix = up * ((totais?.volReal > 0 ? vR / totais.volReal : 0)
                  - (totais?.volProj > 0 ? vP / totais.volProj : 0));
  return { preco, mix };
}

function _rowContrato(c, totais = { impVT: 0, impPT: 0 }) {
  // Desvio na MESMA unidade das duas colunas de preço da linha (que passam por
  // aplicarConv). impV/impP abaixo continuam em termos nativos de propósito:
  // são R$ de desvio, não preço unitário.
  const desvioUnit = aplicarConv(c.custo_unit_real, c.material_codigo)
                   - aplicarConv(c.custo_unit_proj, c.material_codigo);
  const dc = desvioUnit > 0 ? 'var(--red)' : desvioUnit < 0 ? 'var(--green)' : 'var(--text3)';
  const impV = ((c.total_vol_real || 0) - (c.total_vol_proj || 0)) * (c.custo_unit_proj || 0);
  // Numerador = o R$ REALIZADO de verdade (custo_real_total), menos o que o
  // plano custaria no volume que de fato entrou. Não `(unit_real - unit_proj) ×
  // vol_real`: com volume realizado ZERO aquilo dá zero por maior que seja o
  // lançamento, e some da tela um custo que o dashboard conta. É o mesmo
  // princípio já documentado em _agregarMontantes ("o numerador já é dinheiro"),
  // que é o que faz o custo órfão — R$ lançado sem volume — parar de sumir.
  //
  // Para as linhas normais o valor não muda: custo_real_total = unit × vol.
  const impP = (c.custo_real_total || 0) - (c.custo_unit_proj || 0) * (c.total_vol_real || 0);
  const fmtImp = v => v === 0 ? '—' : (v > 0 ? '+' : '') + v.toLocaleString('pt-BR', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const colImp = v => v > 0 ? 'var(--red)' : v < 0 ? 'var(--green)' : 'var(--text3)';
  const fmtPct = (v, base) => {
    if (!base || Math.abs(base) < 0.01) return '';
    const p = (v / base) * 100;
    return `<div style="font-size:9px;opacity:0.75">${p > 0 ? '+' : ''}${p.toLocaleString('pt-BR',{minimumFractionDigits:1,maximumFractionDigits:1})}%</div>`;
  };
  return `<tr style="cursor:pointer" onclick="window._drillPedido(${c.pedido_filho_id})">
    <td data-fg="forn" style="color:var(--blue)">${esc(c.fornecedor_nome)}</td>
    <td data-fg="ident" style="font-size:11px;max-width:140px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="${esc(c.fazenda||'')}">${esc(c.fazenda||'—')}</td>
    <td data-fg="ident" style="font-size:11px">${esc(c.numero_jur || c.numero_contrato)}</td>
    <td data-fg="ident"><span class="badge badge-blue" style="font-size:10px">${esc(c.filial||'—')}</span></td>
    <td data-fg="vol" style="text-align:right">${fmtNum(converterVol(c.total_vol_proj, c.material_codigo))}</td>
    <td data-fg="vol" style="text-align:right">${fmtNum(converterVol(c.total_vol_real, c.material_codigo))}</td>
    <td data-fg="custo" style="text-align:right">${
      (c.custo_unit_proj||0) > 0
        ? fmtDec(aplicarConv(c.custo_unit_proj, c.material_codigo))
        : Math.abs(c.custo_proj_total||0) > 0.01
          ? `<span style="font-size:10px;color:var(--text3)">R$</span> <span style="font-size:11px;color:var(--text2)">${fmtRS(c.custo_proj_total)}</span>`
          : '—'
    }</td>
    <td data-fg="custo" style="text-align:right">${
      (c.custo_unit_real||0) > 0
        ? fmtDec(aplicarConv(c.custo_unit_real, c.material_codigo))
        : Math.abs(c.custo_real_total||0) > 0.01
          ? `<span style="font-size:10px;color:var(--text3)">R$</span> <span style="font-size:11px;color:${(c.custo_real_total||0)>0?'var(--red)':'var(--green)'};font-weight:500">${fmtRS(c.custo_real_total)}</span>`
          : '—'
    }</td>
    <td data-fg="custo" style="text-align:right;color:${dc}">${desvioUnit===0?'—':(desvioUnit>0?'+':'−')+fmtDec(Math.abs(desvioUnit))}</td>
    <td data-fg="impacto" style="text-align:right;border-left:1.5px solid var(--border2);background:rgba(99,102,241,0.05);color:${colImp(impV)}">${fmtImp(impV)}${fmtPct(impV,totais.impVT)}</td>
    <td data-fg="impacto" style="text-align:right;background:rgba(99,102,241,0.05);color:${colImp(impP)}">${fmtImp(impP)}${fmtPct(impP,totais.impPT)}</td>
    <td data-fg="impacto" style="text-align:right;background:rgba(99,102,241,0.10);color:${colImp(impV+impP)};font-weight:600">${fmtImp(impV+impP)}${fmtPct(impV+impP,totais.impVT+totais.impPT)}</td>
    <td data-fg="contrib" style="text-align:right;background:rgba(16,185,129,0.06)">${(() => {
      const rs = (c.custo_real_total||0);
      const p  = totais.rsReal > 0 ? (rs/totais.rsReal)*100 : 0;
      return p > 0 ? p.toLocaleString('pt-BR',{minimumFractionDigits:1,maximumFractionDigits:1})+'%' : '—';
    })()}</td>
    <td data-fg="contrib" style="text-align:right;background:rgba(16,185,129,0.06)">${(() => {
      if (!totais.volReal) return '—';
      const mediaGeral = totais.rsReal / totais.volReal;
      // (R$ do pedido − o que ele custaria na média) ÷ volume do grupo. O R$ vem
      // de custo_real_total pelo mesmo motivo de impP: com `unit × vol` a linha
      // de custo sem volume dava zero, escondendo justamente quem mais puxa a
      // média. Continua somando zero na coluna — é desvio em torno da média.
      // Volume convertido, como em totais.volReal — misturar nativo com
      // convertido aqui daria um número fora da unidade do cabeçalho.
      const v = ((c.custo_real_total||0)
                 - mediaGeral * converterVol(c.total_vol_real||0, c.material_codigo)) / totais.volReal;
      if (v === 0) return '—';
      const col = v > 0 ? 'color:var(--red)' : 'color:var(--green)';
      return `<span style="${col}">${v > 0 ? '+' : ''}${fmtDec(v)}</span>`;
    })()}</td>
    ${(() => {
      const ef = _efeitosUnit(c, totais);
      const cel = (v, extra='') => {
        const col = v > 0 ? 'color:var(--red)' : v < 0 ? 'color:var(--green)' : 'color:var(--text3)';
        const txt = Math.abs(v) < 0.005 ? '—' : (v > 0 ? '+' : '') + fmtDec(v);
        return `<td data-fg="efeito" style="text-align:right;background:rgba(245,158,11,0.06);${extra};${col}">${txt}</td>`;
      };
      return cel(ef.preco, 'border-left:1.5px solid var(--border2)') + cel(ef.mix);
    })()}
    <td data-fg="ytd" style="text-align:right;border-left:1.5px solid var(--border2);background:var(--bg2)">${c.total_vol_proj_ytd!=null?fmtNum(converterVol(c.total_vol_proj_ytd, c.material_codigo)):'—'}</td>
    <td data-fg="ytd" style="text-align:right;background:var(--bg2)">${c.total_vol_proj_ytd!=null?fmtNum(converterVol((c.total_vol_proj||0)-(c.total_vol_proj_ytd||0), c.material_codigo)):'—'}</td>
    <td data-fg="ytd" style="text-align:right;background:var(--bg2)">${c.custo_unit_proj_ytd!=null?fmtDec(aplicarConv(c.custo_unit_proj_ytd, c.material_codigo)):'—'}</td>
    <td data-fg="ytd" style="text-align:right;background:var(--bg2)">${c.custo_unit_proj_ytg!=null?fmtDec(aplicarConv(c.custo_unit_proj_ytg, c.material_codigo)):'—'}</td>
    ${(c.por_elemento||[]).map(e => {
      const proj = (e.preco_unit_proj||0) > 0
        ? `<span style="font-size:11px;color:var(--text2)">${fmtDec(aplicarConv(e.preco_unit_proj, c.material_codigo))}</span>`
        : Math.abs(e.custo_proj||0) > 0.01
          ? `<span style="font-size:9px;color:var(--text3)">R$ ${fmtRS(e.custo_proj)}</span>`
          : '<span style="color:var(--text3)">—</span>';
      const real = (e.preco_unit_real||0) > 0
        ? `<span style="font-size:11px;color:${ELEM_REAL[e.elemento]||'var(--text3)'};font-weight:500">${fmtDec(aplicarConv(e.preco_unit_real, c.material_codigo))}</span>`
        : Math.abs(e.custo_real||0) > 0.01
          ? `<span style="font-size:9px;color:${(e.custo_real||0)>0?'var(--red)':'var(--green)'};font-weight:500">R$ ${fmtRS(e.custo_real)}</span>`
          : '<span style="color:var(--text3)">—</span>';
      const ytd = e.preco_unit_proj_ytd!=null
        ? `<span style="font-size:10px;color:var(--text3)">${fmtDec(aplicarConv(e.preco_unit_proj_ytd, c.material_codigo))}</span>`
        : '<span style="color:var(--text3)">—</span>';
      const ytg = e.preco_unit_proj_ytg!=null
        ? `<span style="font-size:10px;color:var(--text3)">${fmtDec(aplicarConv(e.preco_unit_proj_ytg, c.material_codigo))}</span>`
        : '<span style="color:var(--text3)">—</span>';
      return `
      <td data-fg="elems" style="text-align:right;border-left:0.5px solid var(--border)">${proj}</td>
      <td data-fg="elems" style="text-align:right">${real}</td>
      <td data-fg="ytd" style="text-align:right">${ytd}</td>
      <td data-fg="ytd" style="text-align:right">${ytg}</td>`;
    }).join('')}
  </tr>`;
}

function _tfootForn(contratos) {
  if (!contratos?.length) return '';
  const fmtImp = v => v === 0 ? '—' : (v > 0 ? '+' : '') + v.toLocaleString('pt-BR', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const colImp = v => v > 0 ? 'var(--red)' : v < 0 ? 'var(--green)' : 'var(--text3)';

  // Mesma agregacao dos cards e das cascatas — e' o que faz o rodape bater com
  // o topo da tela em qualquer modo.
  const ag = _agregarMontantes(contratos);
  const volProjD = ag.volProj, volRealD = ag.volReal;
  const volProjYtd = ag.volYtd, volProjYtg = ag.volYtg;
  const wavProj = ag.unitProj, wavReal = ag.unitReal;
  const wavYtd = ag.unitYtd, wavYtg = ag.unitYtg;
  const desvioT = wavReal - wavProj;
  const dcT     = desvioT > 0 ? 'var(--red)' : desvioT < 0 ? 'var(--green)' : 'var(--text3)';
  const temYtd0 = contratos.some(c => c.total_vol_proj_ytd != null);

  // Impacto volume/preco: decomposicao em termos NATIVOS de proposito — sao
  // R$ de desvio, nao custo unitario, e nao acompanham o toggle de unidade.
  let impVT = 0, impPT = 0;
  contratos.forEach(c => {
    const vp = c.total_vol_proj || 0, vr = c.total_vol_real || 0;
    const up = c.custo_unit_proj || 0, ur = c.custo_unit_real || 0;
    impVT += (vr - vp) * up;
    impPT += (ur - up) * vr;
  });

  const S = 'background:var(--bg2);font-weight:600';
  const elemTdsOut = ELEMENTOS.map(e => {
    // Da mesma agregacao do total, entao as colunas de elemento somam a
    // coluna "Custo proj./real." ao lado.
    const ae = ag.elem[e] || {};
    const wp = ae.proj || 0;
    const wr = ae.real || 0;
    const ytdEl = ae.ytd || 0;
    const ytgEl = ae.ytg || 0;
    return `
      <td data-fg="elems" style="text-align:right;border-left:0.5px solid var(--border);font-size:11px;color:var(--text2);background:var(--bg2)">${fmtDec(wp)}</td>
      <td data-fg="elems" style="text-align:right;font-size:11px;color:${ELEM_REAL[e]||'var(--text3)'};font-weight:500;background:var(--bg2)">${fmtDec(wr)}</td>
      <td data-fg="ytd" style="text-align:right;font-size:11px;color:var(--text3);background:var(--bg2)">${temYtd0?fmtDec(ytdEl):'—'}</td>
      <td data-fg="ytd" style="text-align:right;font-size:11px;color:var(--text3);background:var(--bg2)">${temYtd0?fmtDec(ytgEl):'—'}</td>`;
  }).join('');
  // Ef. preço e Ef. mix também são lidos aqui, pela chave da linha de baixo.
  const _tEf = _calcImpTotais(contratos);
  const efSoma = contratos.reduce((a, c) => {
    const e = _efeitosUnit(c, _tEf);
    a.p += e.preco; a.m += e.mix; return a;
  }, { p: 0, m: 0 });

  // Linha da chave: uma célula vazia por coluna, com o MESMO data-fg da coluna
  // de cima (é o que mantém o alinhamento quando um grupo é escondido), e uma
  // célula de colspan 2 sob Ef. preço + Ef. mix com a chave "{" deitada e o
  // consolidado das duas parcelas — que é o Desvio da coluna de custo.
  const vazia = fg => `<td data-fg="${fg}" style="background:var(--bg2);padding:0"></td>`;
  const efTot = efSoma.p + efSoma.m;
  const efCol = efTot > 0 ? 'var(--red)' : efTot < 0 ? 'var(--green)' : 'var(--text3)';
  const efTxt = Math.abs(efTot) < 0.005 ? '—' : (efTot > 0 ? '+' : '') + fmtDec(efTot);
  const linhaChave = `<tr>
    ${vazia('forn')}${vazia('ident').repeat(3)}${vazia('vol').repeat(2)}${vazia('custo').repeat(3)}
    ${vazia('impacto').repeat(3)}${vazia('contrib').repeat(2)}
    <td data-fg="efeito" colspan="2" style="background:rgba(245,158,11,0.18);padding:0 6px 4px;text-align:center"
        title="Ef. preço + Ef. mix = Desvio (realizado − planejado) do grupo">
      <svg viewBox="0 0 100 12" preserveAspectRatio="none" style="display:block;width:100%;height:12px" aria-hidden="true">
        <path d="M1,1 Q1,6 6,6 L44,6 Q50,6 50,11 Q50,6 56,6 L94,6 Q99,6 99,1"
              fill="none" stroke="currentColor" stroke-width="1.4" vector-effect="non-scaling-stroke"
              style="color:var(--text2)"/>
      </svg>
      <div style="font-size:11px;font-weight:700;color:${efCol};white-space:nowrap">${efTxt}</div>
    </td>
    ${vazia('ytd').repeat(4)}
    ${ELEMENTOS.map(() => vazia('elems').repeat(2) + vazia('ytd').repeat(2)).join('')}
  </tr>`;

  // O sticky fica no <tfoot>, não no <tr>: com duas linhas, cada <tr> grudado
  // em bottom:0 cairia um em cima do outro.
  return `<tfoot style="position:sticky;bottom:0;z-index:2"><tr style="border-top:1.5px solid var(--border2)">
    <td data-fg="forn" style="${S}">Total</td>
    <td data-fg="ident" style="${S}"><span data-total-alt style="display:none">Total</span></td>
    <td data-fg="ident" style="${S}"></td>
    <td data-fg="ident" style="${S}"></td>
    <td data-fg="vol" style="text-align:right;${S}">${fmtNum(volProjD)}</td>
    <td data-fg="vol" style="text-align:right;${S}">${fmtNum(volRealD)}</td>
    <td data-fg="custo" style="text-align:right;${S}">${fmtDec(wavProj)}</td>
    <td data-fg="custo" style="text-align:right;${S}">${fmtDec(wavReal)}</td>
    <td data-fg="custo" style="text-align:right;color:${dcT};${S}">${desvioT===0?'—':(desvioT>0?'+':'−')+fmtDec(Math.abs(desvioT))}</td>
    <td data-fg="impacto" style="text-align:right;border-left:1.5px solid var(--border2);background:rgba(99,102,241,0.12);font-weight:600;color:${colImp(impVT)}">${fmtImp(impVT)}</td>
    <td data-fg="impacto" style="text-align:right;background:rgba(99,102,241,0.12);font-weight:600;color:${colImp(impPT)}">${fmtImp(impPT)}</td>
    <td data-fg="impacto" style="text-align:right;background:rgba(99,102,241,0.20);font-weight:600;color:${colImp(impVT+impPT)}">${fmtImp(impVT+impPT)}</td>
    <td data-fg="contrib" style="text-align:right;background:rgba(16,185,129,0.10);font-weight:600">100,0%</td>
    <td data-fg="contrib" style="text-align:right;background:rgba(16,185,129,0.10);font-weight:600;color:var(--text3)">—</td>
    ${(() => {
      // As duas parcelas somam o Desvio da coluna de custo, à esquerda — é o
      // fechamento do controle: preço + mix = realizado − planejado.
      const soma = efSoma;
      const cel = (v, extra='') => {
        const col = v > 0 ? 'var(--red)' : v < 0 ? 'var(--green)' : 'var(--text3)';
        const txt = Math.abs(v) < 0.005 ? '—' : (v > 0 ? '+' : '') + fmtDec(v);
        return `<td data-fg="efeito" style="text-align:right;font-weight:600;`
             + `background:rgba(245,158,11,0.18);${extra};color:${col}">${txt}</td>`;
      };
      return cel(soma.p, 'border-left:1.5px solid var(--border2)') + cel(soma.m);
    })()}
    <td data-fg="ytd" style="text-align:right;border-left:1.5px solid var(--border2);${S}">${temYtd0?fmtNum(volProjYtd):'—'}</td>
    <td data-fg="ytd" style="text-align:right;${S}">${temYtd0?fmtNum(volProjYtg):'—'}</td>
    <td data-fg="ytd" style="text-align:right;${S}">${temYtd0?fmtDec(wavYtd):'—'}</td>
    <td data-fg="ytd" style="text-align:right;${S}">${temYtd0?fmtDec(wavYtg):'—'}</td>
    ${elemTdsOut}
  </tr>${linhaChave}</tfoot>`;
}

// ── Conversão Eucalipto ───────────────────────────────────────────────────────

function fatorConv(material_codigo) {
  const f = _fatores[material_codigo];
  return (f && f > 0) ? f : null;
}

function _codMat(material_codigo) {
  // Se não há código específico, tenta o material efetivo detectado nos dados
  return material_codigo || _materialEfetivo;
}

// O FATOR NUNCA TOCA O PREÇO UNITÁRIO (decisão do Anderson em 07/09/2026,
// mesma regra de projecoes.js — ver o bloco de conversão no topo daquele
// arquivo). `fator_conversao` é "m³ eq. por unidade bruta": o volume
// multiplica pelo fator (converterVol), e a conversão entra só no
// DENOMINADOR dos níveis que consolidam materiais diferentes:
//
//     unitário do nível = Σ montante ÷ Σ volume_eq
//
// A convenção anterior multiplicava o unitário pelo fator em material M3 e
// dividia em KG/TO. A direção de KG/TO estava certa; a de M3 estava
// invertida — um material que entrega MENOS por m³ que o eucalipto tem de
// custar MAIS por m³ equivalente, e a conta antiga mostrava menos (Serragem
// 104,77 R$/m³ nativo aparecia a 82,77 R$/m³ eq., quando o certo é
// 104,77 ÷ 0,79 = 132,62). O erro passava batido porque o fator de M3 fica
// perto de 1; em KG a direção errada daria 0,0012 R$/m³ e foi pega lá.
//
// A linha de UM MATERIAL (ou de um contrato, que é de um material só) também
// exibe em m³ eq. quando o toggle está em "Eq. Eucalipto" — pedido do Anderson
// em 08/09/2026, para a coluna fechar na vertical: hoje o rodapé dizia
// "m³ eq." e as células mostravam kg. Para um fator constante,
//
//     R$ ÷ volume_eq  ==  unitário nativo ÷ fator
//
// então dividir aqui é a MESMA conta do consolidado, não uma segunda regra —
// e como converterVol multiplica o volume pelo mesmo fator, `preço × volume`
// continua sendo o R$ de verdade.
//
// O que NÃO passa por aqui, de propósito: os acumuladores dos consolidados
// (pondera, _agregarMontantes, _mesEq, _agregarElementosEq), que leem os
// campos CRUS do payload. É isso que garante que a conversão das linhas não
// mova nenhum total — os totais são Σ montante ÷ Σ volume_eq em qualquer modo.
function aplicarConv(valorUnit, material_codigo) {
  if (!_convAtivo) return valorUnit || 0;
  const f = fatorConv(_codMat(material_codigo));
  return f ? (valorUnit || 0) / f : (valorUnit || 0);
}

function converterVol(vol, material_codigo) {
  if (!_convAtivo) return vol;
  const f = fatorConv(_codMat(material_codigo));
  return f ? vol * f : vol;
}

const _UNIDADE_LABEL_AN = { M3: 'm³', TO: 'TO', KG: 'KG' };
// Rótulo de UM material: m³ eq. em "Eq. Eucalipto" (a linha converte, ver
// aplicarConv), a unidade nativa dele em "Nativo". O rótulo de nível que
// consolida materiais diferentes é labelUnidadeAgregada.
function labelUnidade(material_codigo) {
  if (_convAtivo) return 'm³ eq.';
  return labelUnidadeNativa(material_codigo);
}
// A unidade nativa, independente do toggle — para dizer em que grandeza o
// número foi cadastrado/negociado.
function labelUnidadeNativa(material_codigo) {
  const cod = _codMat(material_codigo);
  return _UNIDADE_LABEL_AN[_unidades[cod]] || 'm³';
}
// Rótulo de um nível que consolida materiais diferentes: m³ eq. em modo
// Eq. Eucalipto; em Nativo não há unidade comum (a soma mistura kg/ton/m³).
function labelUnidadeAgregada() {
  return _convAtivo ? 'm³ eq.' : 'un. bruta';
}

function convInfo(material_codigo) {
  if (!_convAtivo) return '';
  const f = fatorConv(material_codigo);
  if (!f) return '<span class="text-muted" style="font-size:10px">(sem fator)</span>';
  return `<span class="text-muted" style="font-size:10px">×${f} eq.</span>`;
}

// Soma volumes convertidos de cada grupo do por_material — fonte única para cards e tabela
function _computeVolsEq(porMaterial) {
  if (!_convAtivo || !porMaterial?.length) return null;
  let proj = 0, real = 0;
  for (const g of porMaterial) {
    const matCod = g.material_codigo ?? g.chave;
    proj += converterVol(g.vol_proj, matCod);
    real += converterVol(g.vol_real, matCod);
  }
  return { proj, real };
}

// Custo unitário agregado de vários materiais, cada um com seu fator/unidade:
//
//     Σ (unitário NATIVO × volume NATIVO)  ÷  Σ volume CONVERTIDO
//     └────────── o montante, em R$ ──────┘     └── denominador do nível ──┘
//
// O numerador é dinheiro e nunca converte; o denominador vira m³ eq. porque é
// a única grandeza somável entre kg, tonelada e m³ (em modo Nativo,
// converterVol é identidade e o denominador é o volume bruto — a soma que
// mistura unidades, que o Anderson decidiu manter nesse modo).
//
// Com isso `unitário × volume = R$` fecha em qualquer nível. A convenção
// anterior era Σ(unit_eq × vol_eq) ÷ Σ vol_eq, com o fator multiplicando o
// preço — em material M3 ele entrava ao quadrado e o montante não fechava
// (ver aplicarConv).
function pondera(itens, campoUnit, campoVol) {
  let montante = 0, peso = 0;
  for (const g of (itens || [])) {
    const matCod = g.material_codigo ?? g.chave;
    const volNat = g[campoVol] || 0;
    if (!volNat) continue;
    montante += (g[campoUnit] || 0) * volNat;
    peso     += converterVol(volNat, matCod);
  }
  return peso > 0 ? montante / peso : 0;
}

// Nome antigo mantido: e' o que os cards e as ancoras da cascata ja' chamam.
const _custoUnitEqAgregado = pondera;

// ── Chart helpers ─────────────────────────────────────────────────────────────

function chartOpts() {
  const gcol = isDark() ? 'rgba(255,255,255,0.06)' : 'rgba(0,0,0,0.06)';
  return {
    responsive:true, maintainAspectRatio:false,
    layout:{ padding:{ top:20 } },
    plugins:{ legend:{ labels:{ color:tc(), font:{size:11}, boxWidth:10 }}, datalabels:{display:false} },
    scales:{
      x:{ ticks:{ color:tc(), font:{size:10} }, grid:{ color:gcol } },
      y:{ ticks:{ color:tc(), font:{size:10} }, grid:{ color:gcol } },
    },
  };
}

function destroyCharts() {
  Object.values(_charts).forEach(c => { try { c.destroy(); } catch {} });
  _charts = {};
}

function _applyFornColCss() {
  const rules = Object.entries(_colsForn)
    .filter(([, v]) => !v)
    .map(([g]) => `[data-fg="${g}"] { display:none !important; }`)
    // Sem a coluna Fornecedor, o rótulo "Total" do rodapé (que mora nela)
    // passa para a primeira célula de Identificação.
    .concat(_colsForn.forn ? [] : ['[data-total-alt] { display:inline !important; }'])
    .join('\n');
  let el = document.getElementById('__forn-col-css');
  if (!el) { el = document.createElement('style'); el.id = '__forn-col-css'; document.head.appendChild(el); }
  el.textContent = rules;
}
function tc()     { return isDark() ? '#c2c0b6' : '#444441'; }

// ── Formatação ────────────────────────────────────────────────────────────────

function fmtMont(n) {
  return Number(n ?? 0).toLocaleString('pt-BR', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}
function deltaRs(r, p) {
  const d = (r ?? 0) - (p ?? 0);
  if (d === 0) return '—';
  return (d > 0 ? '+' : '') + 'R$ ' + Math.abs(d).toLocaleString('pt-BR', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}
