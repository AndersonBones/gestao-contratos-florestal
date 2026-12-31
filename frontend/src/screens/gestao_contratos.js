import { api } from '../api.js';
import { debounce, toast, salvarComoNativo, copiarTexto, showModal, closeModal } from '../app.js';
import { estiloAba } from '../lib/abas.js';
import { esc, fmtNum, fmtData } from '../lib/formatar.js';
import { mostrarFrescor } from '../lib/frescor_bases.js';

const GC_TABS = ['originacao', 'bonificacao', 'recebimento', 'financeiro'];
const _GC_MESES = ['', 'Jan', 'Fev', 'Mar', 'Abr', 'Mai', 'Jun', 'Jul', 'Ago', 'Set', 'Out', 'Nov', 'Dez'];
// Índice = Date.getDay() (0 = domingo), para o cabeçalho de dia do
// Recebimento Diário.
const _GC_DIAS_SEMANA = ['dom', 'seg', 'ter', 'qua', 'qui', 'sex', 'sáb'];
// Aba ativa no momento — usada pelos handlers do subbar compartilhado
// (Acompanhamento de Contratos e Bonificação usam os mesmos filtros/elementos
// cada aba filtra e renderiza sua própria tabela).
let _gcAbaAtiva = 'originacao';

export async function renderGestaoContratos() {
  const root = document.getElementById('screen-root');

  root.innerHTML = `
    <div style="display:flex;border-bottom:1px solid var(--border);padding:0 20px;flex-shrink:0;background:var(--bg)">
      <button id="tab-gc-originacao" style="${estiloAba(true)}"
        onclick="window._gcSwitchTab('originacao')">Acompanhamento de Contratos</button>
      <button id="tab-gc-bonificacao" style="${estiloAba(false)}"
        onclick="window._gcSwitchTab('bonificacao')">Bonificação</button>
      <button id="tab-gc-recebimento" style="${estiloAba(false)}"
        onclick="window._gcSwitchTab('recebimento')">Recebimento Diário</button>
      <button id="tab-gc-financeiro" style="${estiloAba(false)}"
        onclick="window._gcSwitchTab('financeiro')">Financeiro</button>
      <span id="frescor-gc" style="margin:auto 12px auto auto;font-size:11px;color:var(--text2)"></span>
      <button class="btn btn-sm" id="btn-gc-portal-fornecedor" style="margin:auto 0"
        title="Abre o Portal do Fornecedor no navegador (relatórios publicados, assinaturas e contestações)"
        onclick="window._gcAbrirSitePortal()">↗ Portal do Fornecedor</button>
    </div>
    <div id="gc-subbar" style="padding:8px 20px;display:flex;align-items:center;gap:6px;
                                flex-wrap:wrap;border-bottom:1px solid var(--border);
                                background:var(--bg);flex-shrink:0"></div>
    <div id="gc-content-area" style="flex:1;min-height:0;overflow-y:auto;display:flex;flex-direction:column;padding:16px 20px">
      <div class="loading">Carregando...</div>
    </div>`;

  window._gcSwitchTab = (tab) => {
    _gcAbaAtiva = tab;
    GC_TABS.forEach(t => {
      document.getElementById(`tab-gc-${t}`).style.cssText = estiloAba(t === tab);
    });
    // As abas dividem o mesmo container (#gc-content-area) — sempre
    // renderizar a aba de destino, senão o conteúdo da aba anterior fica
    // "preso" na tela ao voltar.
    if (tab === 'originacao') {
      if (_gcOriginacaoCache.length) {
        _gcOriginacaoSubbar();
        window._gcOriginacaoFiltrar();
      } else {
        _gcRenderOriginacao();
      }
    } else if (tab === 'bonificacao') {
      _gcRenderBonificacao();
    } else if (tab === 'recebimento') {
      _gcRenderRecebimento();
    } else if (tab === 'financeiro') {
      _gcRenderFinanceiro();
    }
  };

  mostrarFrescor('frescor-gc', ['ZCP015', 'ZSD033N', 'FBL1N']);
  await _gcRenderOriginacao();
}

// ── Aba: Acompanhamento de Contratos (Contratos de Originação) ──────────────────

let _gcOriginacaoCache   = [];
let _gcMateriaisCache    = [];
// Total geral (todo o período histórico) — usado só na linha do contrato
// pai, que não deve mudar com o filtro de mês/ano (ver _gcTotaisVolume).
// Recorte do mês/ano selecionado no filtro — usado nos pedidos filhos pra
// baixo (linhas, subtotal por filial e o Total do fim da tabela).
let _gcFiliaisCache      = {};   // codigo -> { codigo, nome, sigla, ativo }
let _gcFiltroGrupo       = '';
// Ordenação da tabela de Acompanhamento pelas colunas de volume/faturamento —
// campo é uma chave de _gcTotaisVolume (contrato/entregue/saldo/faturado/
// aFaturar/valorFaturado/valorAFaturar); null = ordem natural (sem ordenar).
// Idem, mas pra tabela de Bonificação (campos próprios, ver
// _gcValorOrdenacaoBonificacao) — estado separado do de Acompanhamento porque
// são tabelas/colunas diferentes.
// Meses selecionados (strings "1".."12") no filtro por Dt. Pesagem Inicial do
// ZCP015. Lista, e nao um valor so': o seletor virou multipla escolha
// (01/10/2026). Vazia = todos os meses.
let _gcPeriodoMeses = [];
// "Só com entrega" na aba Bonificação. Vive aqui, e não só no DOM, porque a
// subbar é redesenhada ao trocar de aba e o select perderia a seleção.
let _gcSoComEntrega = '';
// Filtro de cadências da aba Bonificação (22/12/2026): números como texto
// ("1", "2"; "0" = sem cadência). Vazio = todas. Só recorta os contratos
// "Fim do contrato" e "A cada N m³" — ver core/services/relatorio_bonificacao.py.
let _gcCadencias = [];
// Ids dos contratos que tiveram entrega, vindos do servidor (a aba
// Acompanhamento não baixa o ZCP015, então não tem como decidir sozinha).
// null = ainda não buscado; _gcInvalidarBlocos() zera quando filtro ou
// período mudam.
let _gcOrComEntregaIds = null;
let _gcPeriodoAno = '';
// Geração da requisição de período mais recente — o subbar (com os selects
// de Mês/Ano) renderiza ANTES dos dados carregarem (ver _gcRenderOriginacao),
// então dá pra trocar o filtro enquanto a carga inicial ainda está em
// andamento. Sem essa trava, duas buscas ficam concorrentes e a mais lenta
// pode sobrescrever a mais rápida com dado do período errado (ex.: troca
// pra Agosto enquanto Setembro, da carga inicial, ainda não voltou — se
// Setembro responder depois, o filtro mostra "Agosto" selecionado mas com
// dado de Setembro). Cada chamada de _gcCarregarZcp015Periodo/
// _gcCarregarBonificacaoPeriodo pega um número novo e só aplica o
// resultado se ainda for a mais recente quando a resposta chegar.
let _gcPeriodoRequestId = 0;


// Indexa uma lista vinda da API por numero_pedido (1 item por pedido, ex:
// zcp015VolumesPorPedido) ou agrupa em array (vários itens por pedido, ex:
// transportadoras/notas fiscais) — chave customizável via keyFn.

function _gcGrupoDoMaterial(matCod) {
  return _gcMateriaisCache.find(m => m.codigo === matCod)?.grupo || '';
}

// "1001 – Lucas do Rio Verde" em vez de só o código, quando a filial estiver
// cadastrada; senão mostra só o código (ou "—" se nem isso tiver).
function _gcFilialLabel(codigo) {
  if (!codigo) return '—';
  const f = _gcFiliaisCache[codigo];
  return f ? `${esc(codigo)} – ${esc(f.nome)}` : esc(codigo);
}

// Mesma identificação, mas para TEXTO PURO (o resumo copiado pro WhatsApp): sem
// esc() — um "&" no nome viraria "&amp;" na mensagem — e sem o travessão, que
// ali só gasta caractere. Código vazio é filial não identificada no romaneio
// (ver _gcAgruparRecebimento); vira "Sem filial", porque o "—" de
// _gcFilialLabel não se lê fora de uma tabela.
function _gcFilialLabelTexto(codigo) {
  if (!codigo) return 'Sem filial';
  const f = _gcFiliaisCache[codigo];
  return f ? `${codigo} ${f.nome}` : String(codigo);
}

// Rótulo de exibição da unidade de medida do contrato (Contrato.unidade_medida
// é texto livre, sem choices fixas — M3/TO/KG são os valores usados na prática).
const _GC_UNIDADE_LABEL = { M3: 'm³', TO: 'TON', KG: 'KG' };
function _gcUnidLabel(codigo) {
  const c = (codigo || '').trim().toUpperCase();
  return _GC_UNIDADE_LABEL[c] || c || 'unid.';
}

// Rótulo de unidade pra usar no cabeçalho de uma LISTA de contratos: só dá
// pra mostrar uma unidade específica (ex: "m³") quando todos os contratos
// visíveis usam a mesma — senão cai no genérico "unid.".
function _gcRotuloUnidadeLista(contratos) {
  const unidades = new Set(contratos.map(c => (c.unidade_medida || 'M3').trim().toUpperCase()));
  return unidades.size === 1 ? _gcUnidLabel([...unidades][0]) : 'unid.';
}




// Volume negativo (saldo estourado, faturamento à frente da entrega etc.)
// sinalizado em vermelho.
function fmtVol(n) {
  const txt = fmtNum(n);
  return (n || 0) < 0 ? `<span style="color:var(--red);font-weight:600">${txt}</span>` : txt;
}

// Moeda com separador de milhar (pt-BR) e a mesma sinalização de negativo em vermelho.
function fmtMoeda(n) {
  const txt = Number(n || 0).toLocaleString('pt-BR', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  return (n || 0) < 0 ? `<span style="color:var(--red);font-weight:600">${txt}</span>` : txt;
}

// As 15 colunas da linha do contrato pai (ver cabeçalho de
// _renderOriginacaoTabela) — usadas também nas tabelas de pedidos e de
// transportadoras, aninhadas um e dois níveis abaixo, pra tudo ficar
// alinhado verticalmente entre os três níveis. Nos níveis mais internos,
// as colunas sem correspondência (Volume Contrato, Volume Saldo, Preço,
// Fornecimento, Vigência, Status) ficam em branco na posição certa.


// Subbar de filtros compartilhada entre as abas Acompanhamento e Bonificação
// (mesmos campos/elementos de DOM nas duas — só o que cada onchange dispara
// depois muda, ver window._gcAplicarFiltroAba).
function _gcOriginacaoSubbar() {
  const subbar = document.getElementById('gc-subbar');
  if (!subbar) return;
  const grupos = [...new Set(_gcMateriaisCache.map(m => m.grupo).filter(Boolean))].sort();
  const materiaisDoGrupo = _gcMateriaisCache.filter(m => !_gcFiltroGrupo || m.grupo === _gcFiltroGrupo);
  const fazendas = [...new Set(_gcOriginacaoCache.map(c => c.fazenda).filter(Boolean))].sort();

  subbar.innerHTML = `
    <div style="position:relative">
      <span style="position:absolute;left:8px;top:50%;transform:translateY(-50%);
                   color:var(--text3);pointer-events:none">⌕</span>
      <input id="gc-or-busca" type="text" placeholder="Buscar por fornecedor, fazenda, contrato, material..."
        style="width:260px;padding-left:28px;height:28px;font-size:12px"
        oninput="window._gcAplicarFiltroAbaDebounced()" />
    </div>
    <select id="gc-or-fazenda" style="height:28px;font-size:12px;min-width:140px" onchange="window._gcAplicarFiltroAba()">
      <option value="">Fazenda: Todas</option>
      ${fazendas.map(f => `<option value="${esc(f)}">${esc(f)}</option>`).join('')}
    </select>
    <select id="gc-or-grupo" style="height:28px;font-size:12px;min-width:120px" onchange="window._gcOnGrupoChange()">
      <option value="">Todos os grupos</option>
      ${grupos.map(g => `<option value="${esc(g)}" ${g === _gcFiltroGrupo ? 'selected' : ''}>${esc(g)}</option>`).join('')}
    </select>
    <select id="gc-or-material" style="height:28px;font-size:12px;min-width:150px" onchange="window._gcAplicarFiltroAba()">
      <option value="">Todos os materiais</option>
      ${materiaisDoGrupo.map(m => `<option value="${esc(m.codigo)}">${esc(m.descricao)}</option>`).join('')}
    </select>
    <select id="gc-or-frete" style="height:28px;font-size:12px" onchange="window._gcAplicarFiltroAba()">
      <option value="">Modalidade Frete: Todas</option>
      <option value="CIF">CIF</option>
      <option value="FOB">FOB</option>
    </select>
    <select id="gc-or-modalidade" style="height:28px;font-size:12px" onchange="window._gcAplicarFiltroAba()">
      <option value="">Fornecimento: Todos</option>
      <option value="INTERCOMPANY">Intercompany</option>
      <option value="EXTERNO">Externo</option>
    </select>
    <select id="gc-or-status" style="height:28px;font-size:12px" onchange="window._gcAplicarFiltroAba()">
      <option value="">Status Contrato: Todos</option>
      <option value="ATIVO" selected>Ativo</option>
      <option value="A_INICIAR">A iniciar</option>
      <option value="SUSPENSO">Suspenso</option>
      <option value="ENCERRADO">Encerrado</option>
    </select>
    <select id="gc-or-tipo" style="height:28px;font-size:12px" onchange="window._gcAplicarFiltroAba()">
      <option value="">Tipo Contrato: Todos</option>
      <option value="SPOT">SPOT</option>
      <option value="JURIDICO" selected>JURÍDICO</option>
    </select>
    <select id="gc-or-filial" style="height:28px;font-size:12px;min-width:140px" onchange="window._gcAplicarFiltroAba()">
      <option value="">Filial: Todas</option>
      ${Object.values(_gcFiliaisCache).sort((a, b) => a.sigla.localeCompare(b.sigla)).map(f =>
        `<option value="${esc(f.codigo)}">${esc(f.sigla)} — ${esc(f.nome)}</option>`).join('')}
    </select>
    ${_gcAbaAtiva === 'originacao' ? `
    <select id="gc-or-tem-bonus" style="height:28px;font-size:12px"
            title="Contratos que têm (ou não têm) bonificação cadastrada. Fornecedor que fica sem nenhum contrato some da lista."
            onchange="window._gcAplicarFiltroAba()">
      <option value="">Bonificação: Todos</option>
      <option value="COM">Com bônus</option>
      <option value="SEM">Sem bônus</option>
    </select>` : ''}
    <select id="gc-bon-tipo" style="height:28px;font-size:12px" onchange="window._gcAplicarFiltroAba()"
            title="Restringe aos contratos com esse tipo de bonificação — no Acompanhamento de Contratos isso também esconde os contratos sem bônus.">
      <option value="">Tipo Bonificação: Todos</option>
      ${Object.entries(_GC_TIPO_BONUS_LABEL).map(([v, l]) => `<option value="${v}">${esc(l)}</option>`).join('')}
    </select>
    <select id="gc-or-antecipacao" style="height:28px;font-size:12px;min-width:170px"
            title="Antecipação financeira do cadastro do contrato. 'Com saldo a compensar' traz só quem ainda deve compensação."
            onchange="window._gcAplicarFiltroAba()">
      <option value="">Antecipação: Todas</option>
      <option value="COM">Com antecipação</option>
      <option value="SALDO">Com saldo a compensar</option>
      <option value="QUITADA">Quitada (100% compensada)</option>
      <option value="SEM">Sem antecipação</option>
    </select>
    ${_gcAbaAtiva === 'bonificacao' ? `
    <select id="gc-bon-status" style="height:28px;font-size:12px"
            title="Se o contrato bateu a meta do bônus no período selecionado"
            onchange="window._gcAplicarFiltroAba()">
      <option value="">Status Bônus: Todos</option>
      <option value="ATINGIU">Atingiu</option>
      <option value="NAO_ATINGIU">Não atingiu</option>
    </select>` : ''}
    ${_gcAbaAtiva === 'bonificacao' ? _gcSeletorCadencias() : ''}
    ${_gcAbaAtiva === 'bonificacao' || _gcAbaAtiva === 'originacao' ? `
    <select id="gc-bon-entrega" style="height:28px;font-size:12px"
            title="Esconde os contratos sem nenhuma entrega (ZCP015) no período selecionado"
            onchange="window._gcAplicarFiltroAba()">
      <option value="">Entrega: Todos</option>
      <option value="1" ${_gcSoComEntrega ? 'selected' : ''}>Só com entrega</option>
    </select>` : ''}
    <span style="font-size:11px;color:var(--text2);margin-left:6px" title="Filtra os volumes/valores do ZCP015 (Entregue, Faturado, a Faturar) pela Dt. Pesagem Inicial — não afeta a lista de contratos em si.">Mês/Ano (Pesagem):</span>
    <div style="position:relative;display:inline-block" data-readonly-ok>
      <button id="gc-or-periodo-mes-btn" type="button" onclick="window._gcAbrirMeses(event)"
        style="height:28px;font-size:12px;min-width:132px;text-align:left;
               border:1px solid var(--border);border-radius:4px;background:var(--bg);
               color:var(--text);cursor:pointer;padding:0 8px">${_gcRotuloMeses()}</button>
      <div id="gc-or-periodo-mes-pop" style="display:none;position:absolute;top:30px;left:0;z-index:50;
           background:var(--card-bg,var(--bg));border:1px solid var(--border);border-radius:4px;
           box-shadow:0 4px 16px rgba(0,0,0,.18);padding:8px;min-width:190px">
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:2px 10px">
          ${Array.from({length:12}, (_,i) => i+1).map(m => `
            <label style="font-size:11px;display:flex;align-items:center;gap:4px;cursor:pointer">
              <input type="checkbox" class="gc-chk-mes" value="${m}"
                ${_gcPeriodoMeses.includes(String(m)) ? 'checked' : ''} /> ${_GC_MESES[m]}
            </label>`).join('')}
        </div>
        <div style="display:flex;gap:6px;justify-content:space-between;margin-top:8px;
                    border-top:1px solid var(--border);padding-top:6px">
          <button type="button" class="btn btn-sm" style="font-size:10px"
            onclick="window._gcMesesTodos(false)">Limpar</button>
          <button type="button" class="btn btn-sm btn-primary" style="font-size:10px"
            onclick="window._gcAplicarMeses()">Aplicar</button>
        </div>
      </div>
    </div>
    <select id="gc-or-periodo-ano" style="height:28px;font-size:12px" onchange="window._gcOnPeriodoChange()">
      <option value="">Todos os anos</option>
      ${(() => { const atual = new Date().getFullYear();
        return [atual-2, atual-1, atual, atual+1].map(a =>
          `<option value="${a}" ${String(a) === _gcPeriodoAno ? 'selected' : ''}>${a}</option>`).join('');
      })()}
    </select>
    <button id="gc-btn-exportar" class="btn btn-sm" data-readonly-ok
      style="height:28px;font-size:12px;margin-left:auto;background:var(--primary);color:#fff;
             border:none;border-radius:4px;padding:0 10px;cursor:pointer"
      onclick="window._gcExportarExcel()">↓ Excel</button>
    ${_gcAbaAtiva === 'bonificacao' ? `
    <button id="gc-btn-exportar-pdf" class="btn btn-sm" data-readonly-ok
      title="Um PDF com a bonificação de todos os fornecedores do filtro atual"
      style="height:28px;font-size:12px;background:var(--red);color:#fff;
             border:none;border-radius:4px;padding:0 10px;cursor:pointer"
      onclick="window._gcExportarBonificacaoPdf()">↓ PDF</button>` : ''}`;
}

// Dispara o filtro da aba atualmente ativa — chamado por todos os campos
// do subbar compartilhado (ver _gcOriginacaoSubbar acima).
window._gcAplicarFiltroAba = () => {
  // Guarda a seleção antes de qualquer redesenho da subbar, que recria o
  // <select> e perderia o valor escolhido. Atribuição direta, não `||`:
  // "Entrega: Todos" vale '', e com `||` a escolha de voltar para Todos caía
  // no valor antigo — a subbar redesenhada remarcava "Só com entrega".
  const _elEntrega = document.getElementById('gc-bon-entrega');
  if (_elEntrega) _gcSoComEntrega = _elEntrega.value;
  // Zera aqui, e não só em _gcInvalidarBlocos(): a aba Bonificação retorna
  // logo abaixo sem passar por ele, e os ids ficariam valendo do recorte
  // anterior na volta para Acompanhamento. Este é o funil por onde TODA
  // mudança de filtro passa — _gcOnPeriodoChange termina aqui também.
  _gcOrComEntregaIds = null;
  // Filtro novo => o bloco cacheado no cliente foi montado com outro recorte.
  if (_gcAbaAtiva === 'bonificacao') {
    _gcInvalidarBlocosBonif();
    window._gcBonificacaoFiltrar();
    return;
  }
  _gcInvalidarBlocos();
  window._gcOriginacaoFiltrar();
};
window._gcAplicarFiltroAbaDebounced = debounce(() => window._gcAplicarFiltroAba(), 300);

window._gcOnGrupoChange = () => {
  _gcFiltroGrupo = document.getElementById('gc-or-grupo')?.value || '';
  _gcOriginacaoSubbar();
  window._gcAplicarFiltroAba();
};

function _gcParamsPeriodo() {
  const params = {};
  // Vários meses viram "7,8,9" — o backend aceita os dois formatos
  // (core/views/romaneios.py::meses_do_request), então um mês só continua
  // saindo exatamente como antes.
  if (_gcPeriodoMeses.length) params.periodo = _gcPeriodoMeses.join(',');
  if (_gcPeriodoAno) params.exercicio = _gcPeriodoAno;
  return params;
}

// Rótulo do botão: o mês por extenso quando é um só, a contagem quando são
// vários — "Jul, Ago, Set, Out" não cabe na subbar.
function _gcRotuloMeses() {
  if (!_gcPeriodoMeses.length) return 'Todos os meses';
  if (_gcPeriodoMeses.length === 1) return _GC_MESES[+_gcPeriodoMeses[0]];
  if (_gcPeriodoMeses.length === 2)
    return _gcPeriodoMeses.map(m => _GC_MESES[+m]).join(', ');
  return `${_gcPeriodoMeses.length} meses`;
}

window._gcAbrirMeses = (ev) => {
  ev.stopPropagation();
  const pop = document.getElementById('gc-or-periodo-mes-pop');
  if (!pop) return;
  const abrindo = pop.style.display === 'none';
  pop.style.display = abrindo ? 'block' : 'none';
  if (abrindo) {
    // Fecha ao clicar fora, uma vez só.
    const fora = (e) => {
      if (pop.contains(e.target)) return;
      pop.style.display = 'none';
      document.removeEventListener('click', fora);
    };
    setTimeout(() => document.addEventListener('click', fora), 0);
  }
};

window._gcMesesTodos = (marcar) => {
  document.querySelectorAll('.gc-chk-mes').forEach(c => { c.checked = marcar; });
};

window._gcAplicarMeses = () => {
  _gcPeriodoMeses = [...document.querySelectorAll('.gc-chk-mes:checked')]
    .map(c => c.value);
  const pop = document.getElementById('gc-or-periodo-mes-pop');
  if (pop) pop.style.display = 'none';
  const btn = document.getElementById('gc-or-periodo-mes-btn');
  if (btn) btn.textContent = _gcRotuloMeses();
  window._gcOnPeriodoChange();
};

// Mesmos campos lidos por _gcContratosFiltrados, pra mandar pro backend
// exportar exatamente o que a tela está mostrando com os filtros atuais
// (ver core/views/export_gestao_contratos.py::_contratos_filtrados).
function _gcParamsFiltro() {
  return {
    busca:        document.getElementById('gc-or-busca')?.value.trim() || '',
    fazenda:      document.getElementById('gc-or-fazenda')?.value || '',
    material:     document.getElementById('gc-or-material')?.value || '',
    grupo:        _gcFiltroGrupo,
    frete:        document.getElementById('gc-or-frete')?.value || '',
    fornecimento: document.getElementById('gc-or-modalidade')?.value || '',
    status:       document.getElementById('gc-or-status')?.value || '',
    tipo:         document.getElementById('gc-or-tipo')?.value || '',
    filial:       document.getElementById('gc-or-filial')?.value || '',
    tipo_bonificacao: document.getElementById('gc-bon-tipo')?.value || '',
    antecipacao:  document.getElementById('gc-or-antecipacao')?.value || '',
    // Calculado no servidor: depende do bonus apurado no periodo, que o
    // cliente nao tem (ver _gcStatusBonusIds).
    status_bonus: document.getElementById('gc-bon-status')?.value || '',
    // Tambem calculado no servidor (depende do entregue do periodo), igual ao
    // status do bonus — ver core/services/relatorio_bonificacao.py.
    com_entrega:  document.getElementById('gc-bon-entrega')?.value ?? _gcSoComEntrega,
    tem_bonus:    document.getElementById('gc-or-tem-bonus')?.value || '',
    // Só na Bonificação: as outras abas não têm o seletor nem a regra.
    cadencias:    _gcAbaAtiva === 'bonificacao' ? _gcCadencias.join(',') : '',
  };
}

// ── Filtro de cadências (aba Bonificação) ──────────────────────────────────
// Quantas cadências oferecer: o maior bloco dos "A cada N m³" (quantidade /
// meta) ou o maior nº já cadastrado num pedido de "Fim do contrato"/"A cada N".
function _gcMaxCadencia() {
  let max = 1;
  for (const c of _gcOriginacaoCache) {
    if (!c.tem_bonificacao || !['VOLUME_ACUMULADO', 'FIM_CONTRATO'].includes(c.tipo_bonificacao)) continue;
    if (c.tipo_bonificacao === 'VOLUME_ACUMULADO' && c.meta_volume_bonus > 0 && c.quantidade_contrato > 0)
      max = Math.max(max, Math.ceil(c.quantidade_contrato / c.meta_volume_bonus - 0.0001));
    for (const p of c.pedidos || []) if (p.cadencia_bonus) max = Math.max(max, p.cadencia_bonus);
  }
  return Math.min(max, 50);
}

function _gcRotuloCadencias() {
  if (!_gcCadencias.length) return 'Cadência: Todas';
  const nomes = [..._gcCadencias].sort((a, b) => (+a || 999) - (+b || 999))
    .map(n => n === '0' ? 'Sem cadência' : `${n}ª`);
  return 'Cadência: ' + (nomes.length <= 3 ? nomes.join(', ') : `${nomes.length} escolhidas`);
}

function _gcSeletorCadencias() {
  const opcoes = [...Array.from({ length: _gcMaxCadencia() }, (_, i) => String(i + 1)), '0'];
  return `
    <div style="position:relative;display:inline-block" data-readonly-ok>
      <button id="gc-bon-cad-btn" type="button" onclick="window._gcAbrirCadencias(event)"
        title="Quais cadências considerar nos contratos &quot;Fim do contrato&quot; e &quot;A cada N m³&quot;. Fora do filtro sai da tela, do entregue, do bônus, do status e do Excel/PDF. Cadência mensal não é afetada."
        style="height:28px;font-size:12px;min-width:132px;text-align:left;
               border:1px solid ${_gcCadencias.length ? 'var(--primary)' : 'var(--border)'};border-radius:4px;background:var(--bg);
               color:${_gcCadencias.length ? 'var(--primary)' : 'var(--text)'};cursor:pointer;padding:0 8px">${esc(_gcRotuloCadencias())}</button>
      <div id="gc-bon-cad-pop" style="display:none;position:absolute;top:30px;left:0;z-index:50;
           background:var(--card-bg,var(--bg));border:1px solid var(--border);border-radius:4px;
           box-shadow:0 4px 16px rgba(0,0,0,.18);padding:8px;min-width:200px">
        <div style="font-size:10px;color:var(--text3);margin-bottom:6px">Fim do contrato e A cada N m³</div>
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:2px 10px;max-height:240px;overflow-y:auto">
          ${opcoes.map(n => `
            <label style="font-size:11px;display:flex;align-items:center;gap:4px;cursor:pointer;${n === '0' ? 'grid-column:1 / -1' : ''}">
              <input type="checkbox" class="gc-chk-cad" value="${n}"
                ${_gcCadencias.includes(n) ? 'checked' : ''} /> ${n === '0' ? 'Sem cadência' : `${n}ª cadência`}
            </label>`).join('')}
        </div>
        <div style="display:flex;gap:6px;justify-content:space-between;margin-top:8px;
                    border-top:1px solid var(--border);padding-top:6px">
          <button type="button" class="btn btn-sm" style="font-size:10px"
            onclick="document.querySelectorAll('.gc-chk-cad').forEach(c => { c.checked = false; })">Limpar</button>
          <button type="button" class="btn btn-sm btn-primary" style="font-size:10px"
            onclick="window._gcAplicarCadencias()">Aplicar</button>
        </div>
      </div>
    </div>`;
}

window._gcAbrirCadencias = (ev) => {
  ev.stopPropagation();
  const pop = document.getElementById('gc-bon-cad-pop');
  if (!pop) return;
  const abrindo = pop.style.display === 'none';
  pop.style.display = abrindo ? 'block' : 'none';
  if (abrindo) {
    const fora = (e) => {
      if (pop.contains(e.target)) return;
      pop.style.display = 'none';
      document.removeEventListener('click', fora);
    };
    setTimeout(() => document.addEventListener('click', fora), 0);
  }
};

window._gcAplicarCadencias = () => {
  _gcCadencias = [...document.querySelectorAll('.gc-chk-cad:checked')].map(c => c.value);
  const pop = document.getElementById('gc-bon-cad-pop');
  if (pop) pop.style.display = 'none';
  const btn = document.getElementById('gc-bon-cad-btn');
  if (btn) {
    btn.textContent = _gcRotuloCadencias();
    btn.style.borderColor = _gcCadencias.length ? 'var(--primary)' : 'var(--border)';
    btn.style.color = _gcCadencias.length ? 'var(--primary)' : 'var(--text)';
  }
  window._gcAplicarFiltroAba();
};

// Exporta a tabela da aba ativa (Acompanhamento ou Bonificação) em .xlsx, com
// os mesmos filtros aplicados na tela — Bonificação também manda o período
// (Mês/Ano de Pesagem), que afeta o entregue/bônus calculado; Acompanhamento
// não, porque a linha do contrato ali é sempre histórico completo (ver
// core/views/export_gestao_contratos.py).
window._gcExportarExcel = async function () {
  const btn = document.getElementById('gc-btn-exportar');
  if (btn) { btn.textContent = '…'; btn.disabled = true; }
  try {
    const filtros = _gcParamsFiltro();
    const bonificacao = _gcAbaAtiva === 'bonificacao';
    const params = new URLSearchParams(Object.fromEntries(
      Object.entries(bonificacao ? { ...filtros, ..._gcParamsPeriodo() } : filtros).filter(([, v]) => v)
    ));
    const url  = bonificacao ? `/contratos/exportar-bonificacao-xlsx?${params}` : `/contratos/exportar-faturamento-xlsx?${params}`;
    const nome = bonificacao ? 'bonificacao.xlsx' : 'faturamento.xlsx';
    const resp = await fetch(url);
    if (!resp.ok) throw new Error(await resp.text());
    const blob  = await resp.blob();
    const salvo = await salvarComoNativo(blob, nome, 'xlsx', 'Excel');
    if (salvo) toast('Excel salvo.');
  } catch (e) {
    toast('Erro ao gerar Excel: ' + e.message, 'error');
  } finally {
    if (btn) { btn.textContent = '↓ Excel'; btn.disabled = false; }
  }
};

// PDF unico com todos os fornecedores do filtro — so' na aba Bonificacao. O
// recorte e' o mesmo do botao Excel ao lado: quem manda e' a barra de filtros,
// e o PDF traz na capa sob que filtros foi gerado.
window._gcExportarBonificacaoPdf = async function () {
  // Só os fornecedores marcados na lista; todos marcados = não manda a lista
  // (o servidor pega o filtro inteiro, como antes).
  const marcados = _gcBonifSelecionados();
  if (_gcBonifIdsAtuais.length && !marcados.length) {
    toast('Marque ao menos um fornecedor para o PDF.', 'error');
    return;
  }
  const btn = document.getElementById('gc-btn-exportar-pdf');
  if (btn) { btn.textContent = '…'; btn.disabled = true; }
  try {
    const params = new URLSearchParams(Object.fromEntries(
      Object.entries({ ..._gcParamsFiltro(), ..._gcParamsPeriodo() }).filter(([, v]) => v)
    ));
    if (marcados.length < _gcBonifIdsAtuais.length) params.set('fornecedores', marcados.join(','));
    const resp = await fetch(`/contratos/exportar-bonificacao-pdf?${params}`);
    if (!resp.ok) throw new Error(await resp.text());
    // O nome vem do Content-Disposition, montado no backend junto com o
    // documento (_nome_pdf_bonificacao): montar aqui tambem daria dois nomes
    // que divergem no primeiro ajuste — e e' ESTE que a pessoa ve, porque o
    // dialogo nativo de salvar ignora o cabecalho.
    const cd = resp.headers.get('Content-Disposition') || '';
    const nome = (/filename="?([^";]+)"?/.exec(cd)?.[1] || 'Bonificacao.pdf').trim();
    const blob = await resp.blob();
    const salvo = await salvarComoNativo(blob, nome, 'pdf', 'PDF');
    if (salvo) toast('PDF salvo.');
  } catch (e) {
    toast('Erro ao gerar o PDF: ' + e.message, 'error');
  } finally {
    if (btn) { btn.textContent = '↓ PDF'; btn.disabled = false; }
    _gcAtualizarSelecaoPdf();
  }
};

async function _gcRenderOriginacao() {
  // Mês/ano atual como padrão ao abrir a tela — evita puxar o histórico
  // inteiro de transportadora/nota fiscal (as consultas mais pesadas) só
  // pra exibir a tela; o usuário troca o período se quiser outro mês.
  const hoje = new Date();
  _gcPeriodoMeses = [String(hoje.getMonth() + 1)];
  _gcPeriodoAno = String(hoje.getFullYear());
  _gcOriginacaoSubbar();

  const area = document.getElementById('gc-content-area');
  if (area) area.innerHTML = '<div class="loading">Carregando...</div>';

  try {
    // Sem nenhuma agregacao do ZCP015 aqui: os cards vem do endpoint de
    // totais (uns dez numeros) e cada bloco de fornecedor e' buscado ja'
    // renderizado, sob demanda. Antes esta carga trazia volumes,
    // transportadoras e notas fiscais do periodo inteiro, para todos os
    // fornecedores, mesmo que ninguem expandisse nada.
    const [contratos, fornecedores, materiais, filiais] = await Promise.all([
      api.contratos.listar(), api.fornecedores.listar(),
      api.materiais.entradas(), api.filiais.listar(),
    ]);
    const fornMap = Object.fromEntries(fornecedores.map(f => [f.id, f]));
    _gcOriginacaoCache  = contratos.map(c => ({ ...c, _forn: fornMap[c.fornecedor_id] }));
    _gcMateriaisCache   = materiais;
    _gcFiliaisCache     = Object.fromEntries(filiais.map(f => [f.codigo, f]));
    _gcInvalidarBlocos();
    // O usuário pode ter trocado de aba enquanto esta carga inicial (a mais
    // pesada da tela) ainda estava em voo — sem essa checagem, a resposta
    // tardia reescreveria #gc-subbar/#gc-content-area com Acompanhamento por
    // cima da aba que o usuário já está vendo (mesmo padrão de
    // _gcPeriodoRequestId, mas aqui é a troca de aba, não de filtro).
    if (_gcAbaAtiva === 'originacao') {
      _gcOriginacaoSubbar();
      window._gcOriginacaoFiltrar();
    }
  } catch (e) {
    if (area) area.innerHTML = `<div class="empty-state text-muted">Erro: ${e.message}</div>`;
  }
}

// Filtro de mês/ano (Dt. Pesagem Inicial do ZCP015) — recarrega só os dados
// derivados do ZCP015 (e, na aba Bonificação, o bônus calculado, que também
// depende do período), sem tocar em contratos/fornecedores/etc.
window._gcOnPeriodoChange = async () => {
  _gcPeriodoAno = document.getElementById('gc-or-periodo-ano')?.value || '';

  const area = document.getElementById('gc-content-area');
  if (area) area.innerHTML = '<div class="loading">Carregando...</div>';

  try {
    // As duas abas agora buscam o bloco pronto do backend, entao trocar o
    // periodo so' invalida o HTML ja' baixado — nao ha' mais agregacao a
    // recarregar no cliente.
    if (_gcAbaAtiva === 'bonificacao') _gcInvalidarBlocosBonif();
    else _gcInvalidarBlocos();
    window._gcAplicarFiltroAba();
  } catch (e) {
    if (area) area.innerHTML = `<div class="empty-state text-muted">Erro: ${e.message}</div>`;
  }
};

// Predicado de filtro compartilhado pelo subbar comum (Acompanhamento e
// Bonificação) — lê os mesmos campos de DOM, aplica sobre _gcOriginacaoCache
// (lista de contratos já carregada, comum às duas abas).
// Regra da antecipação num lugar só: o predicado do filtro e o flag da linha
// do fornecedor leem daqui, e o backend espelha isto em
// core/services/relatorio_faturamento.py::_aplicar_filtros. Saldo é sempre
// derivado (antecipado - compensado), nunca lido de um campo próprio.
function _gcAntecipacaoDe(c) {
  const antecipado = Number(c.valor_antecipacao_financeira || 0);
  const compensado = Number(c.valor_compensado || 0);
  return { antecipado, compensado, saldo: antecipado - compensado };
}

function _gcCasaAntecipacao(c, modo) {
  if (!modo) return true;
  const { antecipado, saldo } = _gcAntecipacaoDe(c);
  if (modo === 'SEM')     return antecipado <= 0;
  if (modo === 'COM')     return antecipado > 0;
  if (modo === 'SALDO')   return antecipado > 0 && saldo > 0;
  if (modo === 'QUITADA') return antecipado > 0 && saldo <= 0;
  return true;
}

function _gcContratosFiltrados() {
  const busca      = (document.getElementById('gc-or-busca')?.value || '').trim().toLowerCase();
  const fazenda    = document.getElementById('gc-or-fazenda')?.value || '';
  const material   = document.getElementById('gc-or-material')?.value || '';
  const frete      = document.getElementById('gc-or-frete')?.value || '';
  const modalidade = document.getElementById('gc-or-modalidade')?.value || '';
  const status     = document.getElementById('gc-or-status')?.value || '';
  const tipo       = document.getElementById('gc-or-tipo')?.value || '';
  const filial     = document.getElementById('gc-or-filial')?.value || '';
  const tipoBonus  = document.getElementById('gc-bon-tipo')?.value || '';
  const temBonus   = document.getElementById('gc-or-tem-bonus')?.value || '';
  const antecip    = document.getElementById('gc-or-antecipacao')?.value || '';

  return _gcOriginacaoCache.filter(c => {
    // Os números de PEDIDO entram no alvo junto dos demais campos — mesmo
    // conjunto de core/services/relatorio_faturamento.py::_aplicar_filtros e de
    // export_gestao_contratos.py::_contratos_filtrados. Os três são espelhos e
    // um teste trava que não divirjam.
    if (busca && ![
      c._forn?.nome || '', c._forn?.bp || '', c.fazenda || '', c.numero_contrato || '', c.numero_jur || '',
      c.material_descricao || '', c.material_codigo || '',
      ...(c.pedidos || []).map(p => p.numero_pedido || ''),
    ].join(' ').toLowerCase().includes(busca)) return false;
    if (fazenda && c.fazenda !== fazenda) return false;
    if (material && c.material_codigo !== material) return false;
    if (_gcFiltroGrupo && _gcGrupoDoMaterial(c.material_codigo) !== _gcFiltroGrupo) return false;
    if (frete && c.modalidade_transporte !== frete) return false;
    if (modalidade && c.tipo_fornecimento !== modalidade) return false;
    if (status && c.status_contrato !== status) return false;
    if (tipo && c.tipo !== tipo) return false;
    // Campo de cadastro: o cliente decide sozinho, sem ida ao servidor (ao
    // contrário de "só com entrega", que depende do ZCP015 do período).
    if (temBonus && !!c.tem_bonificacao !== (temBonus === 'COM')) return false;
    if (tipoBonus && c.tipo_bonificacao !== tipoBonus) return false;
    if (!_gcCasaAntecipacao(c, antecip)) return false;
    // Contrato não tem filial própria (é por fornecedor) — cada Pedido
    // (filho) tem a sua; considera o contrato "da filial" se algum pedido
    // dele estiver nessa filial.
    if (filial && !(c.pedidos || []).some(p => p.filial === filial)) return false;
    return true;
  });
}

// ── Renderização da aba ───────────────────────────────────────────────────────
// A aba agrupa por FORNECEDOR. O conteúdo hierárquico de cada um (Tabela 1 de
// totais + Tabelas 2 e 3 por contrato) vem PRONTO do backend ao expandir — o
// mesmo HTML que alimenta a prévia do modal e o corpo do e-mail, de modo que
// tela e documento não têm como divergir (core/services/relatorio_render.py).
//
// Consequência de performance: a tela não baixa mais os três agregados do
// ZCP015 (volumes/transportadoras/notas fiscais) ao abrir. Antes eles vinham
// inteiros, para todos os fornecedores do período, mesmo que ninguém
// expandisse nada — eram as consultas mais pesadas daqui. Agora só os cards
// (uns dez números) carregam de imediato, e cada bloco vem sob demanda.

const _GC_FORNECEDORES_PAGINA = 25;
// Altura mínima da lista rolável abaixo dos cards (Acompanhamento,
// Bonificação e a terceira lista com o mesmo molde). Sem ela, em notebook
// 1366×768 com zoom de 125% no Windows a barra de filtros e os cards ocupavam
// a altura toda e a lista ficava com 0 px — os cards apareciam e a lista não
// (08/12/2026). Com o mínimo, a área inteira (#gc-content-area) passa a rolar
// quando não cabe; em tela grande nada muda.
const _GC_LISTA_ALTURA_MIN = 320;

let _gcTotaisCache = null;
let _gcFornecedoresAbertos = new Set();   // fornecedor_id com o bloco expandido
let _gcBlocosCarregados = new Map();      // fornecedor_id -> html já buscado
let _gcFornecedoresRevelados = _GC_FORNECEDORES_PAGINA;
let _gcBlocoRequestId = 0;
let _gcUltimaListaFornecedores = [];      // todos os do filtro (para "publicar todos")
// Situação no Portal do Fornecedor do mês da tela: { comp, dados: {fornecedor_id: [docs]} }
let _gcPortal = { comp: null, dados: {} };

// Agrupa a lista de contratos já filtrada (client-side) por fornecedor.
// Só o agrupamento é feito aqui: os números de cada fornecedor vêm do backend.
function _gcAgruparPorFornecedor(contratos) {
  const porFornecedor = new Map();
  for (const c of contratos) {
    const id = c.fornecedor_id;
    if (!porFornecedor.has(id)) {
      porFornecedor.set(id, {
        id, nome: c._forn?.nome || c.fornecedor_nome || '—',
        bp: c._forn?.bp || '', email: c._forn?.email || '',
        telefone: c._forn?.telefone || '', contratos: [],
      });
    }
    porFornecedor.get(id).contratos.push(c);
  }
  return [...porFornecedor.values()].sort((a, b) => a.nome.localeCompare(b.nome));
}

window._gcOriginacaoFiltrar = async () => {
  const area = document.getElementById('gc-content-area');
  if (!area) return;

  // "Só com entrega" depende do ZCP015 do período, que esta aba deixou de
  // baixar (ver a nota de performance acima) — quem sabe é o servidor, e
  // `totais` devolve os ids junto com os números dos cards. SÓ o filtro ligado
  // espera por eles: com "Todos" a aba continua renderizando na hora, do cache
  // do cliente, que é o comportamento que ela sempre teve.
  if (_gcSoComEntrega && _gcOrComEntregaIds === null) {
    if (!_gcTotaisCache) area.innerHTML = '<div class="loading">Carregando...</div>';
    try {
      const t = await _gcAtualizarCards();
      if (t === null) return;           // requisição mais nova assumiu
      _gcOrComEntregaIds = new Set(t.contratos || []);
    } catch (e) {
      area.innerHTML = `<div class="empty-state text-muted">Erro: ${esc(e.message)}</div>`;
      return;
    }
  } else {
    // Cards ficam com o último valor conhecido se falharem — a lista não
    // depende deles neste caminho.
    _gcAtualizarCards().catch(() => {});
  }

  let contratos = _gcContratosFiltrados();
  if (_gcSoComEntrega && _gcOrComEntregaIds) {
    contratos = contratos.filter(c => _gcOrComEntregaIds.has(c.id));
  }
  area.innerHTML = _renderOriginacaoTabela(contratos);
  // Situação no Portal do Fornecedor: só busca quando o mês da tela muda.
  _gcCarregarPortal().catch(() => {});
  // Reinjeta os blocos que já estavam abertos, para o filtro não fechar tudo.
  for (const id of _gcFornecedoresAbertos) {
    const alvo = document.getElementById(`gc-bloco-${id}`);
    if (alvo && _gcBlocosCarregados.has(id)) alvo.innerHTML = _gcBlocosCarregados.get(id);
    else if (alvo) _gcCarregarBloco(id);
  }
};

// Cards do topo: um endpoint devolve os números somados, em vez de a tela
// baixar o dataset por pedido só para reduzi-lo no cliente.
// Devolve o payload (o chamador precisa de `contratos` para "só com entrega"),
// ou null quando uma requisição mais nova já assumiu. Quem só quer os cards
// chama com `.catch(() => {})`: falhar aqui não pode derrubar a lista.
async function _gcAtualizarCards() {
  const params = { ..._gcParamsPeriodo(), ..._gcParamsFiltro() };
  const meuId = ++_gcBlocoRequestId;
  const totais = await api.relatorioFornecedor.totais(params);
  if (meuId !== _gcBlocoRequestId) return null;   // filtro trocou no meio
  _gcTotaisCache = totais;
  // Deixa a prévia de envio deste período pronta enquanto a pessoa escolhe o
  // fornecedor. A cada carga dos cards, não uma vez por período: depois de uma
  // importação o cache foi limpo e o mesmo período precisa reaquecer — e com
  // o cache quente a chamada custa milissegundos. Falha aqui não importa.
  api.relatorioFornecedor.aquecer(_gcParamsPeriodo()).catch(() => {});
  const alvo = document.getElementById('gc-or-cards');
  if (alvo) alvo.innerHTML = _renderCards(totais);
  return totais;
}

// Três blocos, separados pela ORIGEM do número: volume/faturamento (ZCP015,
// histórico completo), antecipação financeira (cadastro do contrato) e o
// recorte do Mês/Ano. A antecipação fica em linha própria porque não muda ao
// trocar o mês — numa grade só, ao lado dos volumes, pareceria que deveria.
function _renderCards(t) {
  if (!t) return '<div class="loading" style="padding:8px">Somando...</div>';
  const h = t.historico || {}, p = t.periodo || {};
  return `
    <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin-bottom:10px">
      ${metric('Volume Contrato Total',  fmtVol(h.contrato),      'var(--blue)')}
      ${metric('Volume Entregue Total',  fmtVol(h.entregue),      'var(--green)')}
      ${metric('Volume Saldo Total',     fmtVol(h.saldo),         'var(--text)')}
      ${metric('Volume Faturado Total',  fmtVol(h.faturado),      'var(--green)')}
      ${metric('Volume à Faturar Total', fmtVol(h.aFaturar),      'var(--amber)')}
      ${metric('Valor Faturado Total (R$)',  fmtMoeda(h.valorFaturado), 'var(--green)')}
      ${metric('Valor a Faturar Total (R$)', fmtMoeda(h.valorAFaturar), 'var(--amber)')}
    </div>
    <div style="font-size:10px;color:var(--text3);margin-bottom:4px">Antecipação financeira (cadastro do contrato):</div>
    <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin-bottom:14px">
      ${metric('Antecipação Total (R$)',      fmtMoeda(h.antecipacao),      'var(--blue)')}
      ${metric('Compensado Total (R$)',       fmtMoeda(h.compensado),       'var(--green)')}
      ${metric('Saldo a Compensar (R$)',      fmtMoeda(h.saldoAntecipacao), 'var(--amber)')}
    </div>
    <div style="font-size:10px;color:var(--text3);margin-bottom:4px">No período filtrado (Mês/Ano):</div>
    <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:8px;margin-bottom:16px">
      ${metricPequeno('Volume Entregue',  fmtVol(p.entregue),      'var(--green)')}
      ${metricPequeno('Volume Faturado',  fmtVol(p.faturado),      'var(--green)')}
      ${metricPequeno('Volume à Faturar', fmtVol(p.aFaturar),      'var(--amber)')}
      ${metricPequeno('Valor Faturado (R$)',  fmtMoeda(p.valorFaturado), 'var(--green)')}
      ${metricPequeno('Valor a Faturar (R$)', fmtMoeda(p.valorAFaturar), 'var(--amber)')}
    </div>`;
}

function _renderOriginacaoTabela(contratos) {
  if (!contratos.length) {
    return `<div class="empty-state text-muted">Nenhum contrato de compra encontrado.</div>`;
  }
  const fornecedores = _gcAgruparPorFornecedor(contratos);
  // "Publicar todos no portal" percorre TODOS os do filtro, não só os da página.
  _gcUltimaListaFornecedores = fornecedores;
  // Paginação: só os N primeiros entram no HTML. Os cards do topo somam TODOS
  // os contratos filtrados (vêm do backend), não apenas os renderizados.
  const visiveis = fornecedores.slice(0, _gcFornecedoresRevelados);
  const faltam = fornecedores.length - visiveis.length;

  const linhas = visiveis.map(f => {
    const aberto = _gcFornecedoresAbertos.has(f.id);
    const temContato = !!(f.email || f.telefone);
    // Flag de antecipação: soma só os contratos VISÍVEIS no filtro atual, para
    // não anunciar um saldo que a lista abaixo não explica. Âmbar quando ainda
    // há o que compensar, cinza quando tudo já foi compensado.
    const ant = f.contratos.reduce((acc, c) => {
      const a = _gcAntecipacaoDe(c);
      acc.antecipado += a.antecipado; acc.saldo += a.saldo; return acc;
    }, { antecipado: 0, saldo: 0 });
    const flagAntecipacao = ant.antecipado > 0
      ? (ant.saldo > 0.005
          ? `<span class="badge badge-amber" style="font-size:10px"
               title="Antecipação de R$ ${fmtMoeda(ant.antecipado)} — ainda há saldo a compensar">
               ⚑ A compensar R$ ${fmtMoeda(ant.saldo)}</span>`
          : `<span class="badge badge-gray" style="font-size:10px"
               title="Antecipação de R$ ${fmtMoeda(ant.antecipado)} — totalmente compensada">
               ⚑ Antecipação quitada</span>`)
      : '';
    const envio = temContato
      ? `<button class="btn btn-sm" id="gc-env-${f.id}" onclick="event.stopPropagation();window._gcAbrirEnvio(${f.id})"
           title="Enviar relatório consolidado de ${esc(f.nome)} (${f.contratos.length} contrato(s))"
           style="font-size:11px">✉ Enviar</button>`
      : `<button class="btn btn-sm" disabled title="Fornecedor sem e-mail/telefone cadastrado"
           style="font-size:11px;opacity:.45;cursor:not-allowed">✉ Enviar</button>`;
    // Exportar NÃO depende de contato: é justamente o caminho para quem não
    // tem e-mail cadastrado, ou para arquivar sem mandar nada. Mesmos arquivos
    // que o e-mail anexaria (ver relatorio_fornecedor.py::_montar_anexos).
    // event.stopPropagation() porque a linha inteira é um toggle de expansão.
    const exportar = `<button class="btn btn-sm" id="gc-exp-${f.id}"
           onclick="event.stopPropagation();window._gcExportarRelatorio(${f.id})"
           title="Baixar um PDF único de ${esc(f.nome)}: recebimento e faturamento e, se você escolher, o fechamento de bonificação e o relatório financeiro (FBL1N) com o período de corte. Não envia e-mail."
           style="font-size:11px">↓ Exportar</button>`;
    return `
      <div class="card" style="padding:0;margin-bottom:8px">
        <div onclick="window._gcToggleFornecedor(${f.id})"
             style="display:flex;align-items:center;gap:10px;padding:10px 14px;cursor:pointer;
                    background:${aberto ? 'var(--bg2)' : 'var(--bg)'}">
          <span style="font-size:11px;color:var(--blue);width:14px">${aberto ? '▲' : '▼'}</span>
          <strong style="font-size:13px">${esc(f.nome)}</strong>
          ${f.bp ? `<span class="badge badge-gray" style="font-size:10px">BP ${esc(f.bp)}</span>` : ''}
          ${flagAntecipacao}
          <span style="font-size:11px;color:var(--text2)">${f.contratos.length} contrato(s)</span>
          <span style="flex:1"></span>
          <span id="gc-portal-${f.id}">${_gcBadgePortal(f.id)}</span>
          ${exportar}${envio}
        </div>
        <div id="gc-bloco-${f.id}"
             style="padding:${aberto ? '4px 14px 14px' : '0'};overflow:auto;
                    max-height:${aberto ? '60vh' : '0'}">
          ${aberto ? '<div class="loading">Carregando...</div>' : ''}
        </div>
      </div>`;
  }).join('');

  const maisBtn = faltam > 0
    ? `<div style="text-align:center;margin:10px 0">
         <button class="btn" onclick="window._gcRevelarMaisFornecedores()" style="font-size:12px">
           Carregar mais ${Math.min(faltam, _GC_FORNECEDORES_PAGINA)} de ${faltam} fornecedores
         </button>
       </div>`
    : '';

  // flex-shrink:0 no cabecalho + um unico filho rolavel (flex:1) e' o que
  // mantem os cards fixos no topo e faz a lista rolar dentro da aba. A altura
  // minima (_GC_LISTA_ALTURA_MIN) garante que a lista nunca some em tela
  // pequena: sem espaco, e' a area da aba que rola.
  return `
    <div id="gc-or-cards" style="flex-shrink:0">${_renderCards(_gcTotaisCache)}</div>
    <div style="font-size:12px;color:var(--text2);margin-bottom:8px;flex-shrink:0;
                display:flex;align-items:center;gap:10px;flex-wrap:wrap">
      <span>${fornecedores.length} fornecedor(es) · ${contratos.length} contrato(s)</span>
      <span style="flex:1"></span>
      <span id="gc-portal-resumo" style="font-size:11px"></span>
      ${_gcCompetenciaTela()
        ? `<button class="btn btn-sm" id="gc-portal-todos" style="font-size:11px"
             onclick="window._gcPublicarTodosPortal()"
             title="Publica no Portal do Fornecedor o relatório de ${_gcRotuloMeses()}/${_gcPeriodoAno} de todos os ${fornecedores.length} fornecedores do filtro">⇪ Publicar todos no portal</button>`
        : ''}
    </div>
    <div style="flex:1;min-height:${_GC_LISTA_ALTURA_MIN}px;overflow-y:auto;padding-right:4px">
      ${linhas}${maisBtn}
    </div>`;
}

window._gcRevelarMaisFornecedores = () => {
  _gcFornecedoresRevelados += _GC_FORNECEDORES_PAGINA;
  window._gcOriginacaoFiltrar();
};

window._gcToggleFornecedor = (id) => {
  if (_gcFornecedoresAbertos.has(id)) {
    _gcFornecedoresAbertos.delete(id);
    window._gcOriginacaoFiltrar();
    return;
  }
  _gcFornecedoresAbertos.add(id);
  window._gcOriginacaoFiltrar();   // ja' dispara _gcCarregarBloco do que esta' aberto
};

// Busca o bloco já renderizado. O backend cacheia o HTML por
// (fornecedor, filtros, período), então reabrir o mesmo fornecedor é
// praticamente instantâneo.
async function _gcCarregarBloco(id) {
  const alvo = document.getElementById(`gc-bloco-${id}`);
  if (!alvo) return;
  try {
    const html = await api.relatorioFornecedor.bloco(
      id, { ..._gcParamsPeriodo(), ..._gcParamsFiltro() });
    _gcBlocosCarregados.set(id, html);
    if (_gcFornecedoresAbertos.has(id)) {
      const atual = document.getElementById(`gc-bloco-${id}`);
      if (atual) atual.innerHTML = html;
    }
  } catch (e) {
    const atual = document.getElementById(`gc-bloco-${id}`);
    if (atual) atual.innerHTML = `<div class="empty-state text-muted">Erro: ${esc(e.message)}</div>`;
  }
}

// Troca de filtro/período invalida o HTML já baixado: ele foi renderizado com
// os filtros antigos.
function _gcInvalidarBlocos() {
  _gcBlocosCarregados.clear();
  // Os ids de "só com entrega" saem do mesmo recorte (filtros + período):
  // mudou um, o conjunto anterior não vale mais.
  _gcOrComEntregaIds = null;
}

// ── Envio do relatório ao fornecedor ─────────────────────────────────────────
// Prévia obrigatória: é comunicação para terceiro externo, com preço e volume.
// A revisão humana é a feature — e o rascunho aberto no Outlook é a segunda
// barreira, já que o app prepara mas quem envia é a pessoa.

let _gcEnvioAtual = null;

window._gcAbrirEnvio = async (id) => {
  // Feedback no próprio botão: a 1ª prévia de um período pode levar alguns
  // segundos (agregados globais, ver relatorio_fornecedor.py::aquecer).
  const btn = document.getElementById(`gc-env-${id}`);
  const rotulo = btn ? btn.innerHTML : '';
  if (btn) { btn.disabled = true; btn.innerHTML = 'Montando…'; }
  try {
    const d = await api.relatorioFornecedor.previa(
      id, { ..._gcParamsPeriodo(), ..._gcParamsFiltro() });
    _gcEnvioAtual = d;
    showModal(_renderModalEnvio(d), { width: '860px' });
    window._gcEnvioMsgChange();   // desenha a previa e ajusta o campo de prazo
  } catch (e) {
    toast('Erro ao montar a prévia: ' + e.message, 'error');
  } finally {
    if (btn) { btn.disabled = false; btn.innerHTML = rotulo; }
  }
};

// Linha de "em cópia" das duas modais de envio. Fixa e não editável: a cópia
// interna vai em todo relatório (ver COPIA_INTERNA em
// core/views/relatorio_fornecedor.py). Aparece mesmo assim porque quem envia
// precisa saber quem mais recebe antes de clicar — e ainda pode tirar no
// rascunho do Outlook, que é onde o envio de fato acontece.
function _renderCopiaInterna(d) {
  if (!(d.copia || []).length) return '';
  return `
    <div style="font-size:11px;color:var(--text2);margin:-4px 0 10px">
      Em cópia: ${d.copia.map(e => esc(e)).join(' · ')}
    </div>`;
}

function _renderModalEnvio(d) {
  const emails = d.emails.map((e, i) => `
    <label style="display:flex;align-items:center;gap:6px;font-size:12px">
      <input type="checkbox" class="gc-env-email" value="${esc(e)}" checked
             onchange="window._gcAtualizarPreviaEmail()"> ${esc(e)}
    </label>`).join('') || '<span class="text-muted" style="font-size:12px">Nenhum e-mail cadastrado</span>';

  const tels = d.telefones.map((t, i) => t.e164
    ? `<label style="display:flex;align-items:center;gap:6px;font-size:12px">
         <input type="radio" name="gc-env-tel" value="${esc(t.e164)}" ${i === 0 ? 'checked' : ''}> ${esc(t.bruto)}
       </label>`
    : `<label style="display:flex;align-items:center;gap:6px;font-size:12px;opacity:.5"
              title="${esc(t.motivo)}">
         <input type="radio" disabled> ${esc(t.bruto)} <span style="font-size:10px">(${esc(t.motivo)})</span>
       </label>`).join('') || '<span class="text-muted" style="font-size:12px">Nenhum telefone cadastrado</span>';

  const avisos = (d.avisos || []).map(a =>
    `<div style="background:var(--amber-light);color:var(--badge-amber-text);
                 border:0.5px solid var(--amber);border-radius:4px;padding:6px 8px;
                 font-size:11px;margin-bottom:4px">⚠ ${esc(a)}</div>`).join('');

  const dup = d.ultimo_envio ? `
    <div style="background:var(--amber-light);color:var(--badge-amber-text);
                border-radius:4px;padding:6px 8px;font-size:11px;margin-bottom:8px">
      Já enviado em ${new Date(d.ultimo_envio.quando).toLocaleString('pt-BR')}
      por ${esc(d.ultimo_envio.usuario || '—')}${d.ultimo_envio.mesmo_conteudo ? ', com os mesmos números' : ''}.
    </div>` : '';

  const temEmail = d.emails.length > 0;
  const temTel = d.telefones.some(t => t.e164);
  const rotuloEnviar = d.ultimo_envio?.mesmo_conteudo ? 'Enviar mesmo assim' : 'Preparar e-mail no Outlook';

  return `
    <h3 style="margin:0 0 4px;font-size:15px">${esc(d.fornecedor.nome)}</h3>
    <div class="text-muted" style="font-size:11px;margin-bottom:10px">
      BP ${esc(d.fornecedor.bp)} · ${d.qtd_contratos} contrato(s) · período: ${esc(d.periodo_rotulo)}
    </div>
    ${avisos}${dup}
    <div style="display:grid;grid-template-columns:1fr 1fr;gap:14px;margin-bottom:10px">
      <div>
        <div class="form-label" style="margin-bottom:4px">Enviar e-mail para</div>
        ${emails}
        ${_renderCopiaInterna(d)}
      </div>
      <div>
        <div class="form-label" style="margin-bottom:4px">WhatsApp</div>
        ${tels}
      </div>
    </div>
    <div style="display:flex;align-items:flex-end;gap:10px;margin-bottom:10px">
      <div style="flex:1">
        <div class="form-label" style="margin-bottom:4px">Mensagem do e-mail</div>
        <select id="gc-env-msg" style="width:100%;height:30px;font-size:12px"
                onchange="window._gcEnvioMsgChange()">
          ${(d.modelos_mensagem || []).map(m =>
            `<option value="${esc(m.id)}" data-prazo="${m.exige_prazo ? 1 : 0}">${esc(m.rotulo)}</option>`
          ).join('')}
        </select>
      </div>
      <div id="gc-env-prazo-campo" style="display:none">
        <div class="form-label" style="margin-bottom:4px">Devolver assinado até</div>
        <input type="date" id="gc-env-prazo" style="height:30px;font-size:12px"
               onchange="window._gcAtualizarPreviaEmail()" />
      </div>
      <div id="gc-env-pagamento-campo" style="display:none"
           title="Opcional — sem data, a frase do prazo de pagamento não entra no e-mail">
        <div class="form-label" style="margin-bottom:4px">Prazo de pagamento até</div>
        <input type="date" id="gc-env-pagamento" style="height:30px;font-size:12px"
               onchange="window._gcAtualizarPreviaEmail()" />
      </div>
    </div>
    ${_renderOpcaoBonificacao(d)}
    ${_renderOpcaoFbl1n(d)}
    <div class="form-label" style="margin-bottom:4px">Prévia do e-mail</div>
    <div id="gc-env-previa"
         style="border:1px solid var(--border);border-radius:6px;margin-bottom:12px;
                background:var(--bg);font-size:12px"></div>
    <div class="form-label" style="margin-bottom:4px">Relatório que será anexado (PDF e Excel)</div>
    <div style="border:1px solid var(--border);border-radius:6px;padding:10px;
                max-height:46vh;overflow:auto;background:#fff">${d.html}</div>
    <div style="display:flex;gap:8px;justify-content:flex-end;margin-top:14px">
      <button class="btn" onclick="closeModal()">Cancelar</button>
      <button class="btn" id="gc-env-portal" ${_gcCompetenciaTela() ? '' : 'disabled'}
        title="${_gcCompetenciaTela()
          ? 'Publica estes PDFs no Portal do Fornecedor (faturamento pede assinatura digital)'
          : 'Para publicar no portal, escolha UM mês no período da tela'}"
        onclick="window._gcPublicarPortal(${d.fornecedor.id})">Publicar no portal</button>
      <button class="btn" id="gc-env-wpp" ${temTel ? '' : 'disabled'}
        onclick="window._gcEnviarWhatsapp(${d.fornecedor.id})">Abrir no WhatsApp</button>
      <button class="btn btn-primary" id="gc-env-mail" ${temEmail ? '' : 'disabled'}
        onclick="window._gcEnviarEmail(${d.fornecedor.id})">${rotuloEnviar}</button>
    </div>`;
}

// Anexa o fechamento de bonificacao ao mesmo e-mail. Desabilitado (com o
// motivo escrito) quando nao ha' o que anexar: um checkbox cinza sem explicacao
// faz o usuario achar que o sistema esta' quebrado.
// `opts` (modal de export): rótulo próprio e já marcado.
function _renderOpcaoBonificacao(d, opts = {}) {
  const semContrato = !d.tem_bonificacao;
  const marcado = opts.marcado && !semContrato;
  const semValor = d.tem_bonificacao && !d.bonus_no_periodo;
  const nota = semContrato
    ? '<span style="color:var(--text3)">— fornecedor sem contrato com bonificação neste filtro</span>'
    : semValor
      ? `<span style="color:var(--badge-amber-text)">⚠ nenhum bônus apurado em ${esc(d.periodo_rotulo)} — o anexo sairia zerado</span>`
      : `<span style="color:var(--text2)">${d.qtd_contratos_bonificacao} contrato(s) · ${fmtMoeda(d.bonus_no_periodo)} de bônus</span>`;

  return `
    <label style="display:flex;align-items:center;gap:8px;font-size:12px;
                  border:1px solid var(--border);border-radius:6px;padding:8px 10px;
                  margin-bottom:10px;${semContrato ? 'opacity:.55' : 'cursor:pointer'}">
      <input type="checkbox" id="gc-env-bonus" ${semContrato ? 'disabled' : ''} ${marcado ? 'checked' : ''}
             onchange="window._gcAtualizarPreviaEmail()">
      <span>${esc(opts.rotulo || 'Enviar também o fechamento de bonificação')}</span>
      ${nota}
    </label>`;
}

function _gcIncluirBonus() {
  const el = document.getElementById('gc-env-bonus');
  return !!(el && el.checked && !el.disabled);
}

// Anexa o Relatório Financeiro em PDF (notas FBL1N do fornecedor, com Pago /
// A pagar / Vencido — o mesmo documento do botão da aba Financeiro).
//
// PERÍODO DE CORTE próprio: o financeiro não precisa seguir o mês fechado do
// recebimento/faturamento (ex.: faturamento de outubro, posição financeira até
// hoje). Vem sugerido com o período do faturamento; trocar as datas reconsulta
// o resumo no backend. Os dois campos vazios = sem corte (histórico inteiro).
//
// Só fica desabilitado sem BP numérico: zero notas no período sugerido não
// impede, porque outro corte pode ter notas.
// `opts` (modal de export): rótulo próprio e já marcado (com o corte à mostra).
function _renderOpcaoFbl1n(d, opts = {}) {
  const f = d.fbl1n || {};
  const rotulo = esc(opts.rotulo || 'Anexar também o relatório financeiro (FBL1N)');
  if (!f.bp_valido) {
    return `
      <label style="display:flex;align-items:center;gap:8px;font-size:12px;
                    border:1px solid var(--border);border-radius:6px;padding:8px 10px;
                    margin-bottom:10px;opacity:.55">
        <input type="checkbox" id="gc-env-fbl1n" disabled>
        <span>${rotulo}</span>
        <span style="color:var(--text3)">— fornecedor sem BP numérico para casar com o FBL1N</span>
      </label>`;
  }
  return `
    <div style="border:1px solid var(--border);border-radius:6px;padding:8px 10px;
                margin-bottom:10px;font-size:12px">
      <label style="display:flex;align-items:center;gap:8px;cursor:pointer">
        <input type="checkbox" id="gc-env-fbl1n" ${opts.marcado ? 'checked' : ''}
               onchange="window._gcFbl1nToggle()">
        <span>${rotulo}</span>
        <span id="gc-env-fin-resumo" style="color:var(--text2)">${_gcResumoFinanceiro(f)}</span>
      </label>
      <div id="gc-env-fin-corte" style="display:${opts.marcado ? 'flex' : 'none'};align-items:center;gap:8px;
                                        flex-wrap:wrap;margin:8px 0 0 24px">
        <span style="color:var(--text2)">Período de corte (data de lançamento):</span>
        <input type="date" id="gc-env-fin-inicio" value="${esc(f.data_inicio || '')}"
               style="height:28px;font-size:12px" onchange="window._gcFinCorteMudou()" />
        <span style="color:var(--text2)">a</span>
        <input type="date" id="gc-env-fin-fim" value="${esc(f.data_fim || '')}"
               style="height:28px;font-size:12px" onchange="window._gcFinCorteMudou()" />
        <button class="btn btn-sm" style="font-size:11px" title="Data final = hoje"
                onclick="event.preventDefault();window._gcFinCorteAteHoje()">até hoje</button>
      </div>
    </div>`;
}

function _gcResumoFinanceiro(f) {
  if (!f.qtd_notas) {
    return `<span style="color:var(--amber)">— nenhuma nota FBL1N em ${esc(f.rotulo_corte || '')}</span>`;
  }
  return `— ${fmtNum(f.qtd_notas)} nota(s) em PDF, ${esc(f.rotulo_corte || '')} · `
    + `pago R$ ${fmtMoeda(f.pago || 0)} · a pagar R$ ${fmtMoeda(f.a_pagar || 0)} · `
    + `vencido R$ ${fmtMoeda(f.vencido || 0)}`;
}

// Corte como vai para o backend: datas escolhidas, ou "sem corte" explícito
// quando as duas foram apagadas (vazio sozinho o backend lê como "padrão").
function _gcParamsCorteFinanceiro() {
  const ini = document.getElementById('gc-env-fin-inicio')?.value || '';
  const fim = document.getElementById('gc-env-fin-fim')?.value || '';
  if (!ini && !fim) return { fin_sem_corte: '1' };
  return { ...(ini ? { fin_inicio: ini } : {}), ...(fim ? { fin_fim: fim } : {}) };
}

window._gcFbl1nToggle = () => {
  const corte = document.getElementById('gc-env-fin-corte');
  if (corte) corte.style.display = _gcIncluirFbl1n() ? 'flex' : 'none';
  _gcAtualizarPreviaEmail();
};

window._gcFinCorteAteHoje = () => {
  const fim = document.getElementById('gc-env-fin-fim');
  if (!fim) return;
  const h = new Date();
  fim.value = `${h.getFullYear()}-${String(h.getMonth() + 1).padStart(2, '0')}-${String(h.getDate()).padStart(2, '0')}`;
  window._gcFinCorteMudou();
};

let _gcFinCorteReq = 0;
window._gcFinCorteMudou = async () => {
  const d = _gcEnvioAtual;
  const alvo = document.getElementById('gc-env-fin-resumo');
  if (!d || !alvo) return;
  const meu = ++_gcFinCorteReq;
  alvo.innerHTML = '— recalculando…';
  try {
    const r = await api.relatorioFornecedor.previaFinanceiro(
      d.fornecedor.id, { ..._gcParamsPeriodo(), ..._gcParamsFiltro(),
                         ..._gcParamsCorteFinanceiro() });
    if (meu !== _gcFinCorteReq) return;     // outra data chegou no meio
    Object.assign(d.fbl1n, r);
    alvo.innerHTML = _gcResumoFinanceiro(d.fbl1n);
  } catch (e) {
    if (meu !== _gcFinCorteReq) return;
    alvo.innerHTML = `<span style="color:var(--red)">— ${esc(e.message)}</span>`;
  }
};

function _gcIncluirFbl1n() {
  const el = document.getElementById('gc-env-fbl1n');
  return !!(el && el.checked && !el.disabled);
}

// Espelho de _renderOpcaoBonificacao, no sentido contrário: anexa o relatório
// de recebimento ao e-mail de bonificação. Desabilitado com o motivo escrito
// quando não há o que anexar — checkbox cinza sem explicação faz o usuário
// achar que o sistema está quebrado.
function _renderOpcaoRecebimento(d) {
  const semContrato = !d.qtd_contratos_faturamento;
  const nota = semContrato
    ? '<span style="color:var(--text3)">— fornecedor sem contrato neste filtro</span>'
    : `<span style="color:var(--text2)">${d.qtd_contratos_faturamento} contrato(s) · ${fmtMoeda(d.a_faturar_no_periodo)} a faturar</span>`;

  return `
    <label style="display:flex;align-items:center;gap:8px;font-size:12px;
                  border:1px solid var(--border);border-radius:6px;padding:8px 10px;
                  margin-bottom:10px;${semContrato ? 'opacity:.55' : 'cursor:pointer'}">
      <input type="checkbox" id="gc-envb-receb" ${semContrato ? 'disabled' : ''}
             onchange="window._gcAtualizarPreviaEmailBonus()">
      <span>Anexar também o relatório de recebimento</span>
      ${nota}
    </label>`;
}

function _gcIncluirFaturamento() {
  const el = document.getElementById('gc-envb-receb');
  return !!(el && el.checked && !el.disabled);
}

// O campo de prazo so' aparece no modelo que o usa. Sem isso, o texto sairia
// com o placeholder no meio — num e-mail para fornecedor.
window._gcEnvioMsgChange = () => {
  const sel = document.getElementById('gc-env-msg');
  const opt = sel?.selectedOptions?.[0];
  const campo = document.getElementById('gc-env-prazo-campo');
  if (campo) campo.style.display = opt?.dataset.prazo === '1' ? '' : 'none';
  _gcAtualizarPreviaEmail();
};

// Corpo da mensagem como ele vai sair. O texto vem pronto do backend (com o
// periodo ja' preenchido); aqui so' entram a data escolhida e o paragrafo de
// bonificacao nos lugares dos marcadores {prazo} e {bonus} — as mesmas
// substituicoes que montar_texto_email faz no servidor. Os textos em si nunca
// sao escritos aqui: vem do backend, para previa e envio nao divergirem.
function _gcCorpoSelecionado() {
  const sel = document.getElementById('gc-env-msg');
  const modelo = (_gcEnvioAtual?.modelos_mensagem || [])
    .find(m => m.id === (sel?.value || 'nenhuma'));
  if (!modelo?.texto) return '';
  const prazo = document.getElementById('gc-env-prazo')?.value || '';
  const [a, m, d] = prazo ? prazo.split('-') : [];
  const pagamento = document.getElementById('gc-env-pagamento')?.value || '';
  const bonus = _gcIncluirBonus()
    ? `${_gcEnvioAtual?.texto_bonificacao || ''}\n\n`
      + _gcFrasePagamento(_gcEnvioAtual?.texto_pagamento_bonus, pagamento)
    : '';
  return modelo.texto
    .replace('{prazo}', prazo ? `${d}/${m}` : '____')
    .replace('{bonus}', bonus);
}

window._gcAtualizarPreviaEmail = () => {
  const alvo = document.getElementById('gc-env-previa');
  if (!alvo || !_gcEnvioAtual) return;
  const d = _gcEnvioAtual;
  // A data de pagamento só tem onde entrar com a bonificação marcada e um
  // modelo de mensagem escolhido (o "Sem mensagem" não leva texto nenhum).
  const pagCampo = document.getElementById('gc-env-pagamento-campo');
  const temTexto = !!(d.modelos_mensagem || []).find(
    m => m.id === document.getElementById('gc-env-msg')?.value)?.texto;
  if (pagCampo) pagCampo.style.display = _gcIncluirBonus() && temTexto ? '' : 'none';
  const para = [...document.querySelectorAll('.gc-env-email:checked')].map(i => i.value);
  const corpo = _gcCorpoSelecionado();
  // Assunto e nomes de arquivo vem prontos do backend nas duas variantes (ver
  // _assunto_e_anexos): a previa escolhe qual mostrar, nunca monta o nome.
  const comBonus = _gcIncluirBonus();
  // Com o relatorio financeiro o assunto cita "+ Relatorio Financeiro" —
  // variantes prontas do backend, como as de bonificacao.
  const fin = _gcIncluirFbl1n() ? d.fbl1n : null;
  const assunto = comBonus ? (fin ? fin.assunto_bonificacao : d.assunto_bonificacao)
                           : (fin ? fin.assunto : d.assunto);
  const anexos = [...((comBonus ? d.anexos_bonificacao : d.anexos) || []),
                  ...(_gcIncluirFbl1n() && d.fbl1n?.anexo ? [d.fbl1n.anexo] : [])];
  const linha = 'padding:5px 10px;border-bottom:1px solid var(--border);display:flex;gap:8px';
  const rot = 'color:var(--text2);min-width:64px;flex-shrink:0';

  alvo.innerHTML = `
    <div style="${linha}"><span style="${rot}">De</span>
      <span style="color:var(--text2)">sua conta do Outlook nesta máquina</span></div>
    <div style="${linha}"><span style="${rot}">Para</span>
      <span>${para.length ? esc(para.join('; ')) : '<span style="color:var(--red)">nenhum destinatário selecionado</span>'}</span></div>
    <div style="${linha}"><span style="${rot}">Assunto</span>
      <strong>${esc(assunto || '')}</strong></div>
    <div style="${linha}"><span style="${rot}">Anexos</span>
      <span>${anexos.map(a => `📎 ${esc(a)}`).join(' &nbsp; ')}</span></div>
    <div style="padding:10px;white-space:pre-wrap;line-height:1.5;${comBonus ? '' : 'min-height:52px'}">${
      corpo ? esc(corpo)
            : `<span style="color:var(--text3)">${comBonus
                ? '(sem mensagem — o corpo leva o fechamento abaixo, e você escreve acima dele no Outlook)'
                : '(corpo em branco — você escreve no Outlook antes de enviar)'}</span>`
    }</div>
    ${comBonus ? `<div style="padding:0 10px 10px">${d.html_corpo_bonificacao || ''}</div>` : ''}`;
};

// Exporta o relatório do fornecedor em PDF, sem passar pelo e-mail. Usa os
// mesmos filtros e período da tela, como o envio faz. Desde 07/12/2026 é um
// PDF único (core/views/relatorio_fornecedor.py::exportar): recebimento e
// faturamento + o que for escolhido no modal — fechamento de bonificação e
// relatório financeiro (FBL1N) com o período de corte dele. O modal usa a
// mesma prévia e os mesmos blocos de opção do modal de envio
// (_renderOpcaoBonificacao/_renderOpcaoFbl1n), então resumo, avisos e corte
// são os mesmos.
const _GC_PARTES_EXPORT = {
  faturamento: 'recebimento e faturamento',
  bonificacao: 'bonificação',
  financeiro: 'financeiro',
};

window._gcExportarRelatorio = async (id) => {
  const btn = document.getElementById(`gc-exp-${id}`);
  const rotulo = btn ? btn.innerHTML : '';
  if (btn) { btn.disabled = true; btn.innerHTML = 'Montando…'; }
  try {
    const d = await api.relatorioFornecedor.previa(
      id, { ..._gcParamsPeriodo(), ..._gcParamsFiltro() });
    _gcEnvioAtual = d;
    showModal(_renderModalExportar(d), { width: '720px' });
  } catch (e) {
    toast('Erro ao montar o export: ' + e.message, 'error');
  } finally {
    if (btn) { btn.disabled = false; btn.innerHTML = rotulo; }
  }
};

function _renderModalExportar(d) {
  // Já vem marcado o que tem conteúdo: bônus apurado no período e notas FBL1N
  // no corte sugerido. Contrato com bônus mas sem valor fica desmarcado (o
  // aviso diz que sairia zerado), como no envio.
  const comBonus = !!(d.tem_bonificacao && d.bonus_no_periodo);
  const comFin = !!(d.fbl1n?.bp_valido && d.fbl1n?.qtd_notas);
  return `
    <h3 style="margin:0 0 4px;font-size:15px">Exportar PDF · ${esc(d.fornecedor.nome)}</h3>
    <div class="text-muted" style="font-size:11px;margin-bottom:12px">
      BP ${esc(d.fornecedor.bp)} · ${d.qtd_contratos} contrato(s) · período: ${esc(d.periodo_rotulo)}
      · um PDF só, na ordem abaixo
    </div>
    <label style="display:flex;align-items:center;gap:8px;font-size:12px;
                  border:1px solid var(--border);border-radius:6px;padding:8px 10px;
                  margin-bottom:10px;opacity:.85">
      <input type="checkbox" checked disabled>
      <span>Relatório de recebimento e faturamento</span>
      <span style="color:var(--text2)">— sempre vai · R$ ${fmtMoeda(d.valor_a_faturar)} a faturar</span>
    </label>
    ${_renderOpcaoBonificacao(d, { rotulo: 'Incluir o fechamento de bonificação', marcado: comBonus })}
    ${_renderOpcaoFbl1n(d, { rotulo: 'Incluir o relatório financeiro (FBL1N)', marcado: comFin })}
    <div style="display:flex;gap:8px;justify-content:flex-end;margin-top:14px">
      <button class="btn" onclick="closeModal()">Cancelar</button>
      <button class="btn btn-primary" id="gc-exp-confirmar"
        onclick="window._gcConfirmarExportar(${d.fornecedor.id})">↓ Exportar PDF</button>
    </div>`;
}

window._gcConfirmarExportar = async (id) => {
  const btn = document.getElementById('gc-exp-confirmar');
  const comBonus = _gcIncluirBonus();
  const comFin = _gcIncluirFbl1n();
  if (btn) { btn.disabled = true; btn.textContent = 'Gerando…'; }
  try {
    const { blob, nome, partes } = await api.relatorioFornecedor.exportar(id, {
      ..._gcParamsPeriodo(), ..._gcParamsFiltro(),
      bonus: comBonus ? '1' : '0',
      financeiro: comFin ? '1' : '0',
      ...(comFin ? _gcParamsCorteFinanceiro() : {}),
    });
    const salvou = await salvarComoNativo(blob, nome, 'pdf', 'PDF');
    if (salvou) {
      closeModal();
      const lista = partes.map(p => _GC_PARTES_EXPORT[p] || p);
      toast(`PDF exportado: ${lista.join(' + ')}.`);
    }
  } catch (e) {
    // O backend responde JSON com "detail" (filtro sem contrato, parte pedida
    // sem conteúdo, corte inválido) — mostrar isso em vez do JSON cru.
    let msg = e.message;
    try { msg = JSON.parse(msg).detail || msg; } catch { }
    toast('Erro ao exportar: ' + msg, 'error');
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = '↓ Exportar PDF'; }
  }
};

window._gcEnviarEmail = async (id) => {
  const btn = document.getElementById('gc-env-mail');
  const emails = [...document.querySelectorAll('.gc-env-email:checked')].map(i => i.value);
  if (!emails.length) return toast('Selecione ao menos um e-mail.', 'error');

  const sel = document.getElementById('gc-env-msg');
  const mensagem = sel?.value || 'nenhuma';
  const exigePrazo = sel?.selectedOptions?.[0]?.dataset.prazo === '1';
  const prazo = document.getElementById('gc-env-prazo')?.value || '';
  if (exigePrazo && !prazo) {
    return toast('Informe a data de devolução do relatório assinado.', 'error');
  }

  if (btn) { btn.disabled = true; btn.textContent = 'Preparando...'; }
  try {
    const r = await api.relatorioFornecedor.email(
      id, { emails, mensagem, prazo, incluir_bonificacao: _gcIncluirBonus(),
            pagamento: document.getElementById('gc-env-pagamento')?.value || '',
            incluir_fbl1n: _gcIncluirFbl1n(),
            ...(_gcIncluirFbl1n() ? _gcParamsCorteFinanceiro() : {}),
            ..._gcParamsPeriodo(), ..._gcParamsFiltro() });
    closeModal();
    if (r.status === 'salvo') {
      toast(r.detail, 'error');
    } else {
      // "Rascunho preparado", nunca "enviado": quem clica em Enviar é a pessoa,
      // no Outlook dela — o app não tem como saber se isso aconteceu.
      toast('Rascunho aberto no Outlook — revise os números e clique em Enviar.');
      _gcPerguntarSeEnviou(r.envio_id);
    }
  } catch (e) {
    toast('Erro: ' + e.message, 'error');
    if (btn) { btn.disabled = false; btn.textContent = 'Preparar e-mail no Outlook'; }
  }
};

// ── Portal do Fornecedor ─────────────────────────────────────────────────────
// Publica os MESMOS PDFs do e-mail (core/views/portal_fornecedor.py) no portal
// (portal_fornecedor/), onde o fornecedor abre, assina com certificado digital
// ou contesta. A situação de lá volta pela ponte e aparece em cada fornecedor.

// 'AAAA-MM' quando a tela está em UM mês; null caso contrário (publicar exige).
function _gcCompetenciaTela() {
  if (_gcPeriodoMeses.length !== 1 || !_gcPeriodoAno) return null;
  return `${_gcPeriodoAno}-${String(_gcPeriodoMeses[0]).padStart(2, '0')}`;
}

// Situação resumida de um fornecedor no mês — a pior pendência manda.
function _gcEstadoPortal(docs) {
  if (!docs || !docs.length) return { cls: 'badge-gray', txt: 'Portal: não publicado' };
  const tem = (f) => docs.some(f);
  if (tem(d => d.situacao === 'CONTESTADO')) return { cls: 'badge-red', txt: 'Portal: contestado' };
  if (tem(d => d.situacao === 'EM_ANALISE')) return { cls: 'badge-blue', txt: 'Portal: assinatura em análise' };
  if (tem(d => d.situacao === 'DISPONIVEL')) return { cls: 'badge-amber', txt: 'Portal: não aberto' };
  if (tem(d => d.exige_assinatura && d.situacao === 'VISTO')) return { cls: 'badge-amber', txt: 'Portal: falta assinar' };
  return { cls: 'badge-green', txt: 'Portal: assinado' };
}

function _gcBadgePortal(fid) {
  if (!_gcPortal.comp || _gcPortal.comp !== _gcCompetenciaTela() || _gcPortal.desligado) return '';
  const e = _gcEstadoPortal(_gcPortal.dados[fid]);
  return `<span class="badge ${e.cls}" style="font-size:10px;cursor:pointer"
            title="Ver a situação no Portal do Fornecedor"
            onclick="event.stopPropagation();window._gcAbrirPortal(${fid})">${esc(e.txt)}</span>`;
}

function _gcPintarPortal() {
  for (const f of _gcUltimaListaFornecedores) {
    const alvo = document.getElementById(`gc-portal-${f.id}`);
    if (alvo) alvo.innerHTML = _gcBadgePortal(f.id);
  }
  const resumo = document.getElementById('gc-portal-resumo');
  if (!resumo) return;
  if (!_gcPortal.comp || _gcPortal.desligado) { resumo.innerHTML = ''; return; }
  const ids = _gcUltimaListaFornecedores.map(f => f.id);
  const estados = ids.map(id => _gcEstadoPortal(_gcPortal.dados[id]).txt);
  const n = (t) => estados.filter(e => e === t).length;
  resumo.innerHTML = `<span style="color:var(--text2)">Portal: ${n('Portal: assinado')} assinado(s) ·
    ${n('Portal: falta assinar') + n('Portal: não aberto')} pendente(s) · ${n('Portal: contestado')} contestado(s) ·
    ${n('Portal: não publicado')} não publicado(s)</span>${_gcPortal.aviso
      ? ` <span style="color:var(--badge-amber-text)" title="${esc(_gcPortal.aviso)}">⚠</span>` : ''}
    <button class="btn btn-sm" style="font-size:11px;padding:0 6px" title="Buscar agora a situação no portal"
            onclick="window._gcAtualizarPortal(this)">↻</button>`;
}

async function _gcCarregarPortal(forcar = false) {
  const comp = _gcCompetenciaTela();
  if (!comp) { _gcPortal = { comp: null, dados: {} }; _gcPintarPortal(); return; }
  if (!forcar && _gcPortal.comp === comp) { _gcPintarPortal(); return; }
  try {
    const r = await api.relatorioFornecedor.situacaoPortal({ competencia: comp });
    if (comp !== _gcCompetenciaTela()) return;          // mês trocou no meio
    _gcPortal = { comp, dados: r.fornecedores || {}, aviso: r.aviso || '',
                  desligado: !!r.desligado, url: r.url || '' };
  } catch (e) {
    _gcPortal = { comp, dados: {}, aviso: e.message };
  }
  _gcPintarPortal();
}

window._gcAtualizarPortal = async (btn) => {
  if (btn) btn.disabled = true;
  await _gcCarregarPortal(true).catch(() => {});
};

function _gcMsgErro(e) {
  let msg = e.message;
  try { msg = JSON.parse(msg).detail || msg; } catch { }
  return msg;
}

window._gcPublicarPortal = async (id) => {
  const btn = document.getElementById('gc-env-portal');
  if (btn) { btn.disabled = true; btn.textContent = 'Publicando…'; }
  try {
    const r = await api.relatorioFornecedor.publicarPortal(id, {
      incluir_bonificacao: _gcIncluirBonus() ? '1' : '',
      incluir_fbl1n: _gcIncluirFbl1n() ? '1' : '0',
      ...(_gcIncluirFbl1n() ? _gcParamsCorteFinanceiro() : {}),
      ..._gcParamsPeriodo(), ..._gcParamsFiltro() });
    closeModal();
    _gcPortal.dados[id] = r.portal || [];
    _gcPintarPortal();
    const txt = r.novos
      ? `Publicado no portal: ${r.novos} documento(s)` + (r.iguais ? `, ${r.iguais} sem mudança` : '') + '.'
      : 'Nada mudou: o portal já tinha estes mesmos documentos.';
    if ((r.avisos || []).length) {
      showModal(`
        <h3 style="margin:0 0 8px;font-size:15px">${esc(txt)}</h3>
        ${r.avisos.map(a => `<div style="background:var(--amber-light);color:var(--badge-amber-text);
            border:0.5px solid var(--amber);border-radius:4px;padding:6px 8px;font-size:12px;margin-bottom:6px">⚠ ${esc(a)}</div>`).join('')}
        <div style="display:flex;justify-content:flex-end;gap:8px;margin-top:12px">
          ${r.tem_usuario ? '' : `<button class="btn" onclick="window._gcAbrirPortal(${id})">Enviar convite</button>`}
          <button class="btn btn-primary" onclick="closeModal()">OK</button>
        </div>`, { width: '560px' });
    } else {
      toast(txt);
    }
  } catch (e) {
    toast('Portal: ' + _gcMsgErro(e), 'error');
    if (btn) { btn.disabled = false; btn.textContent = 'Publicar no portal'; }
  }
};

const _GC_SITUACAO_PORTAL = {
  DISPONIVEL: 'Não aberto', VISTO: 'Visto', EM_ANALISE: 'Assinatura em análise',
  ASSINADO: 'Assinado', CONTESTADO: 'Contestado', SUBSTITUIDO: 'Substituído',
};

// Detalhe do fornecedor no portal + convite de primeiro acesso.
window._gcAbrirPortal = (id) => {
  const f = _gcUltimaListaFornecedores.find(x => x.id === id) || { id, nome: '', email: '' };
  const docs = _gcPortal.dados[id] || [];
  const dt = (v) => v ? new Date(v).toLocaleString('pt-BR') : '—';
  const linhas = docs.map(d => {
    const sit = (!d.exige_assinatura && d.situacao === 'VISTO') ? 'Ciente' : (_GC_SITUACAO_PORTAL[d.situacao] || d.situacao);
    return `<tr>
      <td>${esc(d.tipo_rotulo)}${d.recorte ? ` · ${esc(d.recorte)}` : ''}${d.versao > 1 ? ` <span class="text-muted">v${d.versao}</span>` : ''}</td>
      <td>${esc(sit)}</td><td>${dt(d.visto_em)}</td>
      <td>${d.signatario ? esc(d.signatario) : '—'}${d.arquivo_assinado
        ? `<div style="font-size:10px;color:var(--text3)" title="${esc(d.arquivo_assinado)}">arquivado na rede</div>` : ''}</td>
    </tr>${d.contestacao ? `<tr><td colspan="4" style="font-size:11px;color:var(--red);white-space:pre-wrap">${esc(d.contestacao)}</td></tr>` : ''}`;
  }).join('');
  const emails = (f.email || '').split(',').map(e => e.trim()).filter(Boolean);
  showModal(`
    <h3 style="margin:0 0 4px;font-size:15px">${esc(f.nome)} — Portal do Fornecedor</h3>
    <div class="text-muted" style="font-size:11px;margin-bottom:10px">${esc(_gcRotuloMeses())}/${esc(String(_gcPeriodoAno))}
      ${_gcPortal.url ? ` · <a href="#" onclick="event.preventDefault();window._gcAbrirSitePortal()">abrir o portal</a>` : ''}</div>
    ${docs.length ? `<table class="table" style="font-size:12px;width:100%">
      <thead><tr><th>Documento</th><th>Situação</th><th>Aberto em</th><th>Assinado por</th></tr></thead>
      <tbody>${linhas}</tbody></table>`
      : '<div class="text-muted" style="font-size:12px">Nada publicado neste mês.</div>'}
    <div style="border-top:1px solid var(--border);margin-top:12px;padding-top:10px">
      <div class="form-label" style="margin-bottom:4px">Convidar para o portal (primeiro acesso ou nova senha)</div>
      <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
        <input id="gc-conv-email" list="gc-conv-emails" placeholder="e-mail" value="${esc(emails[0] || '')}"
               style="flex:1;min-width:200px;height:30px;font-size:12px">
        <datalist id="gc-conv-emails">${emails.map(e => `<option value="${esc(e)}">`).join('')}</datalist>
        <input id="gc-conv-nome" placeholder="nome da pessoa" style="flex:1;min-width:160px;height:30px;font-size:12px">
        <button class="btn btn-primary" id="gc-conv-btn" onclick="window._gcConvidarPortal(${id})"
          title="O portal manda o e-mail com o link de acesso para a pessoa">Enviar convite</button>
      </div>
      <div id="gc-conv-res" style="font-size:11px;margin-top:6px;word-break:break-all"></div>
    </div>
    <div style="display:flex;justify-content:flex-end;margin-top:12px">
      <button class="btn" onclick="closeModal()">Fechar</button></div>`, { width: '760px' });
};

window._gcAbrirSitePortal = async () => {
  try {
    const r = await api.relatorioFornecedor.abrirPortal();
    if (r.aberto) toast('Portal do Fornecedor aberto no navegador.');
    else window.open(r.url, '_blank', 'noopener');
  } catch (e) {
    toast(_gcMsgErro(e), 'error');
  }
};

window._gcConvidarPortal = async (id) => {
  const btn = document.getElementById('gc-conv-btn');
  const email = document.getElementById('gc-conv-email')?.value.trim();
  const nome = document.getElementById('gc-conv-nome')?.value.trim();
  if (!email) return toast('Informe o e-mail.', 'error');
  if (btn) { btn.disabled = true; btn.textContent = 'Enviando…'; }
  try {
    const r = await api.relatorioFornecedor.convitePortal(id, { email, nome });
    const res = document.getElementById('gc-conv-res');
    // 01/12/2026: quem manda o e-mail é o portal. Outlook/link só se lá falhar.
    const motivo = r.erro_envio ? ` (o portal não enviou: ${esc(r.erro_envio)})` : '';
    if (res) res.innerHTML = r.enviado
      ? `<span style="color:var(--green)">✓ Convite enviado por e-mail para <b>${esc(r.email)}</b>.</span>`
      : r.rascunho
        ? `E-mail com o link aberto no Outlook — revise e envie${motivo}.`
        : `Não abriu o Outlook${motivo}. Copie o link e envie: <b>${esc(r.url)}</b>`;
    toast(r.enviado ? 'Convite enviado.' : 'Convite gerado.');
  } catch (e) {
    toast('Convite: ' + _gcMsgErro(e), 'error');
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = 'Enviar convite'; }
  }
};

// Publica o mês de TODOS os fornecedores do filtro, um por vez. Sem a prévia
// individual: vão os mesmos PDFs do e-mail, com bonificação quando houver bônus
// apurado e o financeiro do período. Republicar sem mudança não cria versão.
window._gcPublicarTodosPortal = async () => {
  const lista = [..._gcUltimaListaFornecedores];
  const comp = _gcCompetenciaTela();
  if (!comp || !lista.length) return;
  const filtros = Object.keys(_gcParamsFiltro()).filter(k => !['busca'].includes(k));
  const msg = `Publicar no Portal do Fornecedor o relatório de ${_gcRotuloMeses()}/${_gcPeriodoAno} `
    + `de ${lista.length} fornecedor(es)?\n\n`
    + '• Recebimento e Faturamento (pede assinatura), Financeiro do mês e, se houver bônus, a Bonificação.\n'
    + '• Quem já tem o mesmo conteúdo publicado não muda; conteúdo diferente vira versão nova.'
    + (filtros.length ? `\n\nFiltros ativos que mudam o conteúdo: ${filtros.join(', ')}.` : '');
  if (!confirm(msg)) return;
  const btn = document.getElementById('gc-portal-todos');
  const params = { incluir_bonificacao: 'auto', incluir_fbl1n: '1',
                   ..._gcParamsPeriodo(), ..._gcParamsFiltro() };
  let novos = 0, iguais = 0;
  const erros = [], avisos = [];
  for (let i = 0; i < lista.length; i++) {
    const f = lista[i];
    if (btn) { btn.disabled = true; btn.textContent = `Publicando ${i + 1}/${lista.length}…`; }
    try {
      const r = await api.relatorioFornecedor.publicarPortal(f.id, params);
      novos += r.novos ? 1 : 0;
      iguais += r.novos ? 0 : 1;
      _gcPortal.dados[f.id] = r.portal || [];
      if (_gcPortal.comp !== comp) _gcPortal.comp = comp;
      for (const a of (r.avisos || [])) avisos.push(`${f.nome}: ${a}`);
      const alvo = document.getElementById(`gc-portal-${f.id}`);
      if (alvo) alvo.innerHTML = _gcBadgePortal(f.id);
    } catch (e) {
      const m = _gcMsgErro(e);
      erros.push(`${f.nome}: ${m}`);
      // Portal fora do ar ou sem configuração: não adianta seguir os outros.
      if (/não configurado|sem conexão|HTTP 5/i.test(m)) break;
    }
  }
  if (btn) { btn.disabled = false; btn.textContent = '⇪ Publicar todos no portal'; }
  _gcPintarPortal();
  const semConvite = avisos.filter(a => a.includes('convite')).length;
  const outros = avisos.filter(a => !a.includes('convite'));
  showModal(`
    <h3 style="margin:0 0 8px;font-size:15px">Portal do Fornecedor — ${esc(_gcRotuloMeses())}/${esc(String(_gcPeriodoAno))}</h3>
    <div style="font-size:13px;margin-bottom:8px">${novos} publicado(s) com documento novo · ${iguais} sem mudança
      · ${erros.length} com erro${semConvite ? ` · ${semConvite} ainda sem acesso ao portal (envie o convite)` : ''}</div>
    ${erros.length ? `<div class="form-label">Erros</div><div style="font-size:11px;color:var(--red);max-height:22vh;overflow:auto;margin-bottom:8px">${erros.map(esc).join('<br>')}</div>` : ''}
    ${outros.length ? `<div class="form-label">Avisos</div><div style="font-size:11px;max-height:30vh;overflow:auto">${outros.map(esc).join('<br>')}</div>` : ''}
    <div style="display:flex;justify-content:flex-end;margin-top:12px"><button class="btn btn-primary" onclick="closeModal()">OK</button></div>`,
    { width: '720px' });
};

// Exporta o fechamento de bonificacao de UM fornecedor em PDF, sem passar
// pelo e-mail. Usa os mesmos filtros e período da tela, como o envio faz.
window._gcExportarBonifFornecedor = async (id) => {
  const btn = document.getElementById(`gc-expb-${id}`);
  const rotulo = btn ? btn.innerHTML : '';
  if (btn) { btn.disabled = true; btn.innerHTML = '…'; }
  try {
    const { blob, nome } = await api.relatorioFornecedor.exportarBonificacao(
      id, { ..._gcParamsPeriodo(), ..._gcParamsFiltro() });
    const salvou = await salvarComoNativo(blob, nome, 'pdf', 'PDF');
    if (salvou) toast('Fechamento de bonificação exportado em PDF.');
  } catch (e) {
    // O backend responde JSON com "detail" quando o filtro não seleciona
    // contrato com bônus — mostrar isso em vez do JSON cru.
    let msg = e.message;
    try { msg = JSON.parse(msg).detail || msg; } catch { }
    toast('Erro ao exportar: ' + msg, 'error');
  } finally {
    if (btn) { btn.disabled = false; btn.innerHTML = rotulo; }
  }
};

window._gcEnviarWhatsapp = async (id) => {
  const sel = document.querySelector('input[name="gc-env-tel"]:checked');
  if (!sel) return toast('Selecione um telefone.', 'error');
  try {
    const r = await api.relatorioFornecedor.whatsapp(
      id, { telefone: sel.value, ..._gcParamsPeriodo(), ..._gcParamsFiltro() });
    closeModal();
    toast('WhatsApp aberto com o resumo — confira antes de enviar.');
    _gcPerguntarSeEnviou(r.envio_id);
  } catch (e) {
    toast('Erro: ' + e.message, 'error');
  }
};

// O log fica em PREPARADO até alguém dizer o contrário — é a informação
// honesta. Este toast só oferece a confirmação; ignorá-lo é uma resposta
// válida.
function _gcPerguntarSeEnviou(envioId) {
  if (!envioId) return;
  const el = document.getElementById('toast');
  if (!el) return;
  el.innerHTML = `Você chegou a enviar?
    <button class="btn btn-sm" style="margin-left:8px"
      onclick="window._gcConfirmarEnvio(${envioId},'CONFIRMADO')">Sim</button>
    <button class="btn btn-sm" style="margin-left:4px"
      onclick="window._gcConfirmarEnvio(${envioId},'CANCELADO')">Não</button>`;
  el.className = 'toast';
  el.classList.remove('hidden');
}

window._gcConfirmarEnvio = async (envioId, status) => {
  try { await api.relatorioFornecedor.confirmar(envioId, status); } catch { /* log é best-effort */ }
  document.getElementById('toast')?.classList.add('hidden');
};


// ── Aba: Bonificação ─────────────────────────────────────────────────────────
// Mesma lista de contratos/filtros da aba Acompanhamento (_gcOriginacaoCache),
// restrita a contratos com bonificação — mostra a configuração do bônus e o
// "Bônus Calculado": preço × volume REALMENTE ENTREGUE (ZCP015/romaneio) no
// período filtrado (Mês/Ano do subbar — sem filtro, histórico completo),
// independente de Projeção de Compra/KOB1 (lá é o bônus dinâmico/projetado
// — ver core/views/bonus_engine.py::calcular_bonus_calculado vs.
// montar_bonus_map). Fim de Contrato sempre mostra o cálculo corrente,
// mesmo sem ter atingido a quantidade do contrato ainda.


const _GC_TIPO_BONUS_LABEL = {
  MENSAL: 'Cadência mensal',
  VOLUME_ACUMULADO: 'A cada N m³ acumulados',
  FIM_CONTRATO: 'Fim de contrato',
};


// Busca volumes por pedido (período filtrado) + bônus calculado (mesmo
// período) + a quebra por mês dos dois (pra abertura por mês da tabela) —
// as únicas coisas que mudam ao trocar o filtro de Mês/Ano nesta aba (ver
// window._gcOnPeriodoChange).
// Estado da aba: quais fornecedores estao expandidos e o HTML ja' buscado.
// Mesmo desenho da aba Acompanhamento — o bloco vem pronto do backend, entao aqui
// nao ha' mais mapa de volumes, bonus por contrato nem bonus por mes.
let _gcBonifAbertos = new Set();
let _gcBonifBlocos = new Map();
let _gcBonifRevelados = _GC_FORNECEDORES_PAGINA;
let _gcBonifTotais = null;
// Seleção para o PDF consolidado (23/12/2026): guarda quem foi DESMARCADO, e
// não quem está marcado — fornecedor que aparece depois (outro filtro, "carregar
// mais") já entra marcado. Ids de todos os fornecedores da lista atual, inclusive
// os ainda não revelados, para "Selecionar todos" e o botão saberem o total.
let _gcBonifDesmarcados = new Set();
let _gcBonifIdsAtuais = [];

async function _gcRenderBonificacao() {
  const area = document.getElementById('gc-content-area');
  if (area) area.innerHTML = '<div class="loading">Carregando...</div>';

  try {
    // A lista de contratos/fornecedores e' a mesma da aba Acompanhamento — so'
    // carrega se o usuario abriu Bonificacao sem ter passado por la'.
    if (!_gcOriginacaoCache.length) {
      const [contratos, fornecedores, materiais, filiais] = await Promise.all([
        api.contratos.listar(), api.fornecedores.listar(),
        api.materiais.entradas(), api.filiais.listar(),
      ]);
      const fornMap = Object.fromEntries(fornecedores.map(f => [f.id, f]));
      _gcOriginacaoCache = contratos.map(c => ({ ...c, _forn: fornMap[c.fornecedor_id] }));
      _gcMateriaisCache = materiais;
      _gcFiliaisCache = Object.fromEntries(filiais.map(f => [f.codigo, f]));
    }
    _gcInvalidarBlocosBonif();
    if (_gcAbaAtiva === 'bonificacao') {
      _gcOriginacaoSubbar();
      window._gcBonificacaoFiltrar();
    }
  } catch (e) {
    if (area) area.innerHTML = `<div class="empty-state text-muted">Erro: ${esc(e.message)}</div>`;
  }
}

window._gcBonificacaoFiltrar = async () => {
  const area = document.getElementById('gc-content-area');
  if (!area) return;
  if (_gcBonifModo === 'fechamentos') { _gcRenderFechamentos(area); return; }

  // "Atingiu / Nao atingiu" nao e' coluna do banco: depende do bonus apurado no
  // periodo. O cliente nao tem esse numero, entao quem decide e' o servidor —
  // `totaisBonificacao` devolve os ids que sobraram junto com os totais, e a
  // lista espera por eles. Sem isso o filtro valeria no bloco expandido e nao
  // na lista de fornecedores, que e' o pior dos mundos.
  const meuId = ++_gcPeriodoRequestId;
  const params = { ..._gcParamsPeriodo(), ..._gcParamsFiltro() };
  if (!_gcBonifTotais) area.innerHTML = '<div class="loading">Carregando...</div>';
  try {
    // Os selos de "Fechado" vêm junto, em paralelo (ver _gcFechSelo).
    const [t] = await Promise.all([
      api.relatorioFornecedor.totaisBonificacao(params),
      _gcFechDoPeriodo ? null : _gcCarregarFechDoPeriodo(),
    ]);
    if (meuId !== _gcPeriodoRequestId) return;   // filtro mudou no meio
    _gcBonifTotais = t;
  } catch (e) {
    area.innerHTML = `<div class="empty-state text-muted">Erro: ${esc(e.message)}</div>`;
    return;
  }

  const permitidos = new Set(_gcBonifTotais.contratos || []);
  const contratos = _gcContratosFiltrados()
    .filter(c => c.tem_bonificacao && permitidos.has(c.id));
  area.innerHTML = _renderBonificacaoTabela(contratos);
  _gcAtualizarSelecaoPdf();
  for (const id of _gcBonifAbertos) {
    const alvo = document.getElementById(`gc-bonif-bloco-${id}`);
    if (alvo && _gcBonifBlocos.has(id)) alvo.innerHTML = _gcBonifBlocos.get(id);
    else if (alvo) _gcCarregarBlocoBonif(id);
  }
};

function _renderCardsBonif(t) {
  if (!t) return '<div class="loading" style="padding:8px">Somando...</div>';
  return `
    <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:10px;margin-bottom:16px">
      ${metric('Contratos com Bonificação', String(t.qtd_contratos ?? 0), 'var(--blue)')}
      ${metric('Volume Entregue Total', fmtVol(t.entregue), 'var(--green)')}
      ${metric('Bônus Calculado Total (R$)', fmtMoeda(t.bonus), 'var(--badge-purple-text)')}
      ${metric('Bônus NET Total (R$)', fmtMoeda(t.bonus_net), 'var(--text2)')}
    </div>`;
}

function _renderBonificacaoTabela(contratos) {
  if (!contratos.length) {
    return _gcFechModoToggle() + `<div class="empty-state text-muted">Nenhum contrato com bonificação encontrado.</div>`;
  }
  const fornecedores = _gcAgruparPorFornecedor(contratos);
  _gcBonifIdsAtuais = fornecedores.map(f => f.id);
  const visiveis = fornecedores.slice(0, _gcBonifRevelados);
  const faltam = fornecedores.length - visiveis.length;

  const linhas = visiveis.map(f => {
    const aberto = _gcBonifAbertos.has(f.id);
    // So' e-mail nesta aba: o resumo de bônus por filial/pedido nao cabe numa
    // mensagem de WhatsApp sem virar texto truncado.
    const envio = f.email
      ? `<button class="btn btn-sm" onclick="event.stopPropagation();window._gcAbrirEnvioBonif(${f.id})"
           title="Enviar fechamento de bonificação de ${esc(f.nome)} e solicitar as notas fiscais"
           style="font-size:11px">✉ Enviar</button>`
      : `<button class="btn btn-sm" disabled title="Fornecedor sem e-mail cadastrado"
           style="font-size:11px;opacity:.45;cursor:not-allowed">✉ Enviar</button>`;
    // Exportar NÃO depende de e-mail, ao contrário do Enviar: é justamente o
    // caminho para o fornecedor sem e-mail cadastrado, ou para arquivar sem
    // mandar nada. Mesmo PDF que o e-mail anexaria. Mesma decisão da aba de
    // Acompanhamento (ver _gcExportarRelatorio).
    // event.stopPropagation() porque a linha inteira é um toggle de expansão.
    const exportar = `<button class="btn btn-sm" id="gc-expb-${f.id}"
           onclick="event.stopPropagation();window._gcExportarBonifFornecedor(${f.id})"
           title="Baixar o fechamento de bonificação de ${esc(f.nome)} em PDF, sem enviar e-mail"
           style="font-size:11px">↓ Exportar</button>`;
    return `
      <div class="card" style="padding:0;margin-bottom:8px">
        <div onclick="window._gcToggleFornecedorBonif(${f.id})"
             style="display:flex;align-items:center;gap:10px;padding:10px 14px;cursor:pointer;
                    background:${aberto ? 'var(--bg2)' : 'var(--bg)'}">
          <input type="checkbox" class="gc-bonif-pdf" data-readonly-ok
            ${_gcBonifDesmarcados.has(f.id) ? '' : 'checked'}
            title="Entra no PDF consolidado (botão ↓ PDF)"
            onclick="event.stopPropagation()"
            onchange="window._gcMarcarPdf(${f.id}, this.checked)"
            style="margin:0;cursor:pointer" />
          <span style="font-size:11px;color:var(--blue);width:14px">${aberto ? '▲' : '▼'}</span>
          <strong style="font-size:13px">${esc(f.nome)}</strong>
          ${f.bp ? `<span class="badge badge-gray" style="font-size:10px">BP ${esc(f.bp)}</span>` : ''}
          <span style="font-size:11px;color:var(--text2)">
            ${f.contratos.length} contrato(s) com bonificação</span>
          ${_gcFechSelo(f.id)}
          <span style="margin-left:auto;display:flex;gap:6px">${_gcFechBotao(f)}${exportar}${envio}</span>
        </div>
        <div id="gc-bonif-bloco-${f.id}"
             style="padding:${aberto ? '4px 14px 14px' : '0'};overflow:auto;
                    max-height:${aberto ? '60vh' : '0'}">
          ${aberto ? '<div class="loading">Carregando...</div>' : ''}
        </div>
      </div>`;
  }).join('');

  const maisBtn = faltam > 0
    ? `<div style="text-align:center;margin:10px 0">
         <button class="btn" onclick="window._gcRevelarMaisFornecedoresBonif()" style="font-size:12px">
           Carregar mais ${Math.min(faltam, _GC_FORNECEDORES_PAGINA)} de ${faltam} fornecedores
         </button>
       </div>`
    : '';

  // Mesma estrutura de rolagem da aba Acompanhamento: cabecalho fixo e um unico
  // filho rolavel — #gc-content-area e' flex com overflow:hidden, entao sem
  // isso o conteudo e' cortado em vez de rolar.
  return _gcFechModoToggle() + `
    <div id="gc-bonif-cards" style="flex-shrink:0">${_renderCardsBonif(_gcBonifTotais)}</div>
    <div style="font-size:12px;color:var(--text2);margin-bottom:8px;flex-shrink:0;display:flex;align-items:center;gap:12px">
      <label style="display:flex;align-items:center;gap:6px;cursor:pointer;margin-left:14px" data-readonly-ok
             title="Marca ou desmarca todos os fornecedores da lista para o PDF consolidado">
        <input type="checkbox" id="gc-bonif-pdf-todos" data-readonly-ok style="margin:0;cursor:pointer"
          onchange="window._gcMarcarPdfTodos(this.checked)" />
        Selecionar todos
      </label>
      <span>${fornecedores.length} fornecedor(es) · ${contratos.length} contrato(s) com bonificação</span>
      <span id="gc-bonif-pdf-qtd" style="color:var(--text3)"></span>
    </div>
    <div style="flex:1;min-height:${_GC_LISTA_ALTURA_MIN}px;overflow-y:auto;padding-right:4px">
      ${linhas}${maisBtn}
    </div>`;
}

// Quantos fornecedores marcados para o PDF consolidado.
function _gcBonifSelecionados() {
  return _gcBonifIdsAtuais.filter(id => !_gcBonifDesmarcados.has(id));
}

function _gcAtualizarSelecaoPdf() {
  const total = _gcBonifIdsAtuais.length;
  const n = _gcBonifSelecionados().length;
  const todos = document.getElementById('gc-bonif-pdf-todos');
  if (todos) {
    todos.checked = total > 0 && n === total;
    todos.indeterminate = n > 0 && n < total;
  }
  const qtd = document.getElementById('gc-bonif-pdf-qtd');
  if (qtd) qtd.textContent = n === total ? '' : `· ${n} marcado(s) para o PDF`;
  const btn = document.getElementById('gc-btn-exportar-pdf');
  if (btn && !btn.disabled) btn.textContent = n === total ? '↓ PDF' : `↓ PDF (${n} de ${total})`;
}

window._gcMarcarPdf = (id, marcado) => {
  if (marcado) _gcBonifDesmarcados.delete(id);
  else _gcBonifDesmarcados.add(id);
  _gcAtualizarSelecaoPdf();
};

window._gcMarcarPdfTodos = (marcado) => {
  if (marcado) _gcBonifDesmarcados.clear();
  else _gcBonifIdsAtuais.forEach(id => _gcBonifDesmarcados.add(id));
  document.querySelectorAll('.gc-bonif-pdf').forEach(c => { c.checked = marcado; });
  _gcAtualizarSelecaoPdf();
};

window._gcRevelarMaisFornecedoresBonif = () => {
  _gcBonifRevelados += _GC_FORNECEDORES_PAGINA;
  window._gcBonificacaoFiltrar();
};

window._gcToggleFornecedorBonif = (id) => {
  if (_gcBonifAbertos.has(id)) _gcBonifAbertos.delete(id);
  else _gcBonifAbertos.add(id);
  window._gcBonificacaoFiltrar();
};

async function _gcCarregarBlocoBonif(id) {
  const alvo = document.getElementById(`gc-bonif-bloco-${id}`);
  if (!alvo) return;
  try {
    const html = await api.relatorioFornecedor.blocoBonificacao(
      id, { ..._gcParamsPeriodo(), ..._gcParamsFiltro() });
    _gcBonifBlocos.set(id, html);
    if (_gcBonifAbertos.has(id)) {
      const atual = document.getElementById(`gc-bonif-bloco-${id}`);
      if (atual) atual.innerHTML = html;
    }
  } catch (e) {
    const atual = document.getElementById(`gc-bonif-bloco-${id}`);
    if (atual) atual.innerHTML = `<div class="empty-state text-muted">Erro: ${esc(e.message)}</div>`;
  }
}

// Trocar filtro/periodo invalida o HTML ja' baixado: ele foi renderizado com
// os filtros antigos, e o backend cacheia por (fornecedor, filtros, periodo).
function _gcInvalidarBlocosBonif() {
  _gcBonifBlocos.clear();
  _gcBonifTotais = null;
  // Selos de fechamento dependem do período; a lista de fechamentos só
  // quando ela está presa ao período da tela (a busca filtra no cliente).
  _gcFechDoPeriodo = null;
  if (_gcFechSoPeriodo) _gcFechCache = null;
}


// ── Fechamento de bonificação ─────────────────────────────────────────────────
// Do bônus apurado até a nota fiscal recebida (ver
// core/services/fechamento_bonificacao.py). Decisões do usuário (12/11/2026):
// fecha por botão próprio, o fornecedor emite UMA NOTA POR PEDIDO, diferença de
// até R$ 1,00 passa sem justificativa, e a importação da ZCP015 só SUGERE a
// nota — quem confirma é a pessoa.
//
// A aba ganha dois modos: "Apuração" (a lista de fornecedores de sempre, com o
// botão Fechar) e "Fechamentos" (o acompanhamento das notas).
let _gcBonifModo = 'apuracao';
// Fechamentos que se sobrepõem ao período da tela, por fornecedor — para o
// selo na linha do fornecedor. null = ainda não buscado.
let _gcFechDoPeriodo = null;
let _gcFechStatus = 'PENDENTE';
let _gcFechSoPeriodo = false;
let _gcFechAbertos = new Set();
let _gcFechCache = null;
let _gcFechPrevia = null;
let _gcFechCandidatas = null;

const _GC_FECH_BADGE = {
  AGUARDANDO_NF: 'badge-amber', NF_SUGERIDA: 'badge-blue',
  CONCLUIDO: 'badge-green', CANCELADO: 'badge-gray',
};

function _gcFechModoToggle() {
  const b = (modo, rot) => `<button class="btn btn-sm${_gcBonifModo === modo ? ' btn-primary' : ''}"
      data-readonly-ok style="font-size:12px" onclick="window._gcBonifSetModo('${modo}')">${rot}</button>`;
  return `<div style="display:flex;gap:6px;margin-bottom:10px;flex-shrink:0">
      ${b('apuracao', 'Apuração')}${b('fechamentos', 'Fechamentos e notas fiscais')}
    </div>`;
}

window._gcBonifSetModo = (modo) => {
  _gcBonifModo = modo;
  window._gcBonificacaoFiltrar();
};

// Busca os fechamentos do período da tela (para os selos). Sem ano não há
// período que se feche — não busca nada.
async function _gcCarregarFechDoPeriodo() {
  const per = _gcParamsPeriodo();
  if (!per.exercicio) { _gcFechDoPeriodo = new Map(); return; }
  try {
    const d = await api.fechamentosBonif.listar({ exercicio: per.exercicio, periodo: per.periodo || '' });
    const mapa = new Map();
    for (const f of d.fechamentos) {
      if (f.status === 'CANCELADO') continue;
      if (!mapa.has(f.fornecedor_id)) mapa.set(f.fornecedor_id, []);
      mapa.get(f.fornecedor_id).push(f);
    }
    _gcFechDoPeriodo = mapa;
  } catch (e) {
    _gcFechDoPeriodo = new Map();
  }
}

// Selo na linha do fornecedor: fechado / quantas notas faltam.
function _gcFechSelo(fornecedorId) {
  const fs = _gcFechDoPeriodo?.get(fornecedorId);
  if (!fs || !fs.length) return '';
  const total = fs.reduce((a, f) => a + f.qtd_pedidos, 0);
  const ok = fs.reduce((a, f) => a + f.qtd_concluidos, 0);
  const sug = fs.reduce((a, f) => a + f.qtd_sugeridos, 0);
  const cls = ok === total ? 'badge-green' : 'badge-amber';
  const txt = ok === total ? '✔ Fechado · NF recebida'
    : `Fechado · ${ok}/${total} NF${sug ? ` · ${sug} sugerida(s)` : ''}`;
  return `<span class="badge ${cls}" style="font-size:10px"
    title="Fechamento(s) de bonificação deste fornecedor no período da tela">${txt}</span>`;
}

// Botão "Fechar" da linha do fornecedor.
function _gcFechBotao(f) {
  const per = _gcParamsPeriodo();
  if (!per.exercicio) {
    return `<button class="btn btn-sm" disabled style="font-size:11px;opacity:.45;cursor:not-allowed"
      title="Selecione o ano (e o mês) no filtro Mês/Ano para fechar a bonificação">🔒 Fechar</button>`;
  }
  return `<button class="btn btn-sm" onclick="event.stopPropagation();window._gcAbrirFechamento(${f.id})"
      title="Fechar a bonificação de ${esc(f.nome)} no período selecionado — escolhendo a nota fiscal (ZCP015 + FBL1N) de cada pedido"
      style="font-size:11px">🔒 Fechar</button>`;
}

// ── Modal de fechamento ──
// Todos os pedidos do período entram no fechamento; cada um com a sua nota
// (ZCP015 + FBL1N) ou, sem nota lançada, com justificativa — 16/11/2026.
function _gcFechOpcaoNota(n) {
  const dif = n.diferenca === 0 ? '' : ` (${n.diferenca > 0 ? '+' : ''}${fmtMoeda(n.diferenca)})`;
  const fat = n.fbl1n_em_aberto ? 'FBL1N em aberto' : 'FBL1N compensada';
  return `NF ${n.nf_numero}${n.nf_serie ? '/' + n.nf_serie : ''} · ${fmtData(n.nf_data)} · R$ ${fmtMoeda(n.nf_valor)}${dif} · ${fat}`;
}

// Período/recorte do modal: os da tela ou, na reabertura, os do fechamento
// reaberto. `_gcFechPresel` = notas e justificativas que já estavam escolhidas.
let _gcFechParams = null;
let _gcFechPresel = {};

window._gcAbrirFechamento = async (fornecedorId, opcoes = {}) => {
  _gcFechParams = opcoes.params || { ..._gcParamsPeriodo(), ..._gcParamsFiltro() };
  _gcFechPresel = opcoes.preselecao || {};
  showModal(`<div class="modal-header"><h3>Fechar bonificação</h3></div>
    <div class="modal-body"><div class="loading">Apurando e procurando as notas (ZCP015 + FBL1N)...</div></div>`, { width: '1100px' });
  try {
    _gcFechPrevia = await api.fechamentosBonif.previa(
      { fornecedor_id: fornecedorId, ..._gcFechParams });
  } catch (e) {
    document.querySelector('#modal-box .modal-body').innerHTML =
      `<div class="empty-state text-muted">Erro: ${esc(e.message)}</div>`;
    return;
  }
  const d = _gcFechPrevia;
  const tol = d.tolerancia ?? 1;
  const abertos = d.itens.filter(it => !it.ja_fechado);
  const linhas = d.itens.map((it, i) => {
    const bloqueado = !!it.ja_fechado;
    const cands = it.candidatas || [];
    const pre = _gcFechPresel[it.numero_pedido];
    // na reabertura vale a nota que estava escolhida, se ainda for candidata
    const sug = (pre?.nf_numero && cands.some(n => n.nf_numero === pre.nf_numero))
      ? { nf_numero: pre.nf_numero, nf_serie: cands.find(n => n.nf_numero === pre.nf_numero).nf_serie }
      : it.nf_sugerida;
    let nfCell;
    if (bloqueado) {
      nfCell = '<span style="color:var(--text2)">—</span>';
    } else {
      const opts = cands.map((n, k) => {
        const sel = sug && sug.nf_numero === n.nf_numero && sug.nf_serie === n.nf_serie;
        return `<option value="${k}" ${sel ? 'selected' : ''}>${esc(_gcFechOpcaoNota(n))}</option>`;
      }).join('');
      nfCell = (cands.length
        ? `<select class="gc-fech-nf" data-i="${i}" style="font-size:11px;max-width:380px"
              onchange="window._gcFechEscolha(${i})">
              <option value="">— escolha a NF (${cands.length} candidata${cands.length > 1 ? 's' : ''}) —</option>${opts}
            </select>`
        : `<span class="badge badge-amber" style="font-size:10px">Sem NF lançada</span>
           <span style="font-size:10px;color:var(--text2)">ainda não está na ZCP015 + FBL1N</span>`)
        + `<input type="text" class="gc-fech-just" data-i="${i}" placeholder="Justificativa da diferença (obrigatória)"
             oninput="window._gcFechTotal()" value="${esc(pre?.justificativa || '')}"
             style="display:none;font-size:11px;width:100%;max-width:380px;margin-top:4px" />
           <input type="text" class="gc-fech-semnf" data-i="${i}"
             placeholder="Sem NF lançada: justificativa para fechar assim (obrigatória)"
             oninput="window._gcFechTotal()" value="${esc(pre?.justificativa_sem_nf || '')}"
             style="font-size:11px;width:100%;max-width:380px;margin-top:4px;border-color:var(--amber, #b45309)" />`;
    }
    return `<tr style="${bloqueado ? 'opacity:.55' : ''}">
      <td>${esc(it.numero_jur || '—')}<br><span style="color:var(--text2);font-size:10px">${esc(it.numero_contrato)}</span></td>
      <td>${esc(it.numero_pedido)}</td>
      <td>${esc(it.filial)}</td>
      <td style="text-align:right">${fmtVol(it.entregue)}</td>
      <td style="text-align:right"><strong>${fmtMoeda(it.valor_bruto)}</strong>
        <div style="font-size:10px;color:var(--text2)">NET ${fmtMoeda(it.valor_net)}</div></td>
      <td>${nfCell}</td>
      <td>${bloqueado
        ? `<span class="badge badge-gray" style="font-size:10px">Já fechado (nº ${it.ja_fechado.fechamento_id}, ${esc(it.ja_fechado.periodo)})</span>
           <button class="btn btn-sm" style="font-size:10px;margin-top:3px"
             onclick="window._gcFechReabrir(${it.ja_fechado.fechamento_id})">↺ Reabrir</button>`
        : (it.atingiu ? '<span class="badge badge-green" style="font-size:10px">Atingiu</span>'
                      : '<span class="badge badge-amber" style="font-size:10px">Não atingiu</span>')}</td>
    </tr>`;
  }).join('');
  document.getElementById('modal-box').innerHTML = `
    <div class="modal-header"><h3>Fechar bonificação — ${esc(d.fornecedor)} · ${esc(d.periodo_rotulo)}</h3></div>
    <div class="modal-body">
      ${abertos.length ? `
      <p style="font-size:12px;color:var(--text2);margin:0 0 10px">
        Um pedido por linha: o fornecedor emite <strong>uma nota por pedido</strong>, no valor <strong>bruto</strong>.
        <strong>Todos os pedidos do período entram no fechamento</strong>, cada um com a sua nota — notas de bônus do
        pedido (só de valor, quantidade até 1) emitidas a partir de <strong>${fmtData(d.notas_desde)}</strong> que estão
        na <strong>ZCP015 e na FBL1N</strong>, das mais próximas do valor para as mais distantes.
        Diferença acima de R$ ${fmtMoeda(tol)} pede justificativa. Pedido sem nota lançada só entra
        <strong>com justificativa</strong> e fica "Aguardando NF".</p>
      <div class="table-wrap" style="max-height:50vh;overflow:auto">
        <table class="tbl-compact">
          <thead><tr><th>JUR / Contrato</th><th>Pedido</th><th>Filial</th>
            <th style="text-align:right">Entregue</th><th style="text-align:right">Bônus bruto (R$)</th>
            <th>Nota fiscal (ZCP015 + FBL1N)</th><th>Status</th></tr></thead>
          <tbody>${linhas}</tbody>
        </table>
      </div>
      <div style="display:flex;justify-content:flex-end;align-items:center;gap:16px;margin:10px 0;font-size:13px">
        <span id="gc-fech-aviso" style="color:var(--amber, #b45309);font-size:12px;margin-right:auto"></span>
        <span>Pedidos: <strong id="gc-fech-qtd">0</strong> (<span id="gc-fech-qtd-nf">0</span> com NF)</span>
        <span>Total bruto: <strong id="gc-fech-total">0,00</strong></span>
        <span>Total NF: <strong id="gc-fech-total-nf">0,00</strong></span>
      </div>
      <label style="font-size:12px">Observações (opcional)</label>
      <textarea id="gc-fech-obs" rows="2" style="width:100%;font-size:12px"></textarea>`
      : (d.itens.length
        ? `<div class="empty-state text-muted">Todos os pedidos com bônus deste período já estão fechados.</div>`
        : `<div class="empty-state text-muted">Nenhum pedido com bônus neste período e filtro.</div>`)}
    </div>
    <div class="modal-footer">
      <button class="btn" onclick="closeModal()">Cancelar</button>
      ${abertos.length ? `<button class="btn btn-primary" id="gc-fech-confirmar"
        onclick="window._gcConfirmarFechamento()">🔒 Fechar</button>` : ''}
    </div>`;
  d.itens.forEach((it, i) => { if (!it.ja_fechado) window._gcFechEscolha(i, true); });
  window._gcFechTotal();
};

// Nota escolhida na linha i (ou null).
function _gcFechNota(i) {
  const sel = document.querySelector(`.gc-fech-nf[data-i="${i}"]`);
  if (!sel || sel.value === '') return null;
  return (_gcFechPrevia.itens[i].candidatas || [])[+sel.value] || null;
}

function _gcFechPrecisaJust(n) {
  return !!n && Math.abs(n.diferenca) > (_gcFechPrevia.tolerancia ?? 1);
}

// Com NF: some a justificativa de "sem NF" e aparece a da diferença, se
// precisar. Sem NF: o contrário.
window._gcFechEscolha = (i, inicial = false) => {
  const n = _gcFechNota(i);
  const just = document.querySelector(`.gc-fech-just[data-i="${i}"]`);
  if (just) just.style.display = _gcFechPrecisaJust(n) ? '' : 'none';
  const semNf = document.querySelector(`.gc-fech-semnf[data-i="${i}"]`);
  if (semNf) semNf.style.display = n ? 'none' : '';
  if (!inicial) window._gcFechTotal();
};

// Todos os pedidos ainda não fechados — o fechamento leva todos.
function _gcFechSelecionados() {
  return _gcFechPrevia.itens.map((it, i) => ({ it, i })).filter(({ it }) => !it.ja_fechado)
    .map(({ it, i }) => ({
      it, nota: _gcFechNota(i),
      justificativa: (document.querySelector(`.gc-fech-just[data-i="${i}"]`)?.value || '').trim(),
      semNf: (document.querySelector(`.gc-fech-semnf[data-i="${i}"]`)?.value || '').trim(),
    }));
}

window._gcFechTotal = () => {
  const sel = _gcFechSelecionados();
  const faltaNf = sel.filter(s => !s.nota && !s.semNf);
  const semJust = sel.filter(s => s.nota && _gcFechPrecisaJust(s.nota) && !s.justificativa);
  const comNf = sel.filter(s => s.nota);
  const set = (id, v) => { const el = document.getElementById(id); if (el) el.innerHTML = v; };
  set('gc-fech-qtd', sel.length);
  set('gc-fech-qtd-nf', comNf.length);
  set('gc-fech-total', fmtMoeda(sel.reduce((a, s) => a + s.it.valor_bruto, 0)));
  set('gc-fech-total-nf', fmtMoeda(comNf.reduce((a, s) => a + s.nota.nf_valor, 0)));
  const aviso = document.getElementById('gc-fech-aviso');
  if (aviso) {
    aviso.textContent = faltaNf.length
      ? `Pedido(s) ${faltaNf.map(s => s.it.numero_pedido).join(', ')}: escolha a NF ou justifique o fechamento sem ela.`
      : (semJust.length ? `Justifique a diferença do(s) pedido(s) ${semJust.map(s => s.it.numero_pedido).join(', ')}.` : '');
  }
  const b = document.getElementById('gc-fech-confirmar');
  if (b) {
    b.disabled = !sel.length || faltaNf.length > 0 || semJust.length > 0;
    b.textContent = comNf.length === sel.length ? '🔒 Fechar com NF' : '🔒 Fechar (com justificativa)';
  }
};

window._gcConfirmarFechamento = async () => {
  const sel = _gcFechSelecionados();
  if (!sel.length || sel.some(s => !s.nota && !s.semNf)) return;
  const btn = document.getElementById('gc-fech-confirmar');
  const rotulo = btn?.textContent;
  if (btn) { btn.disabled = true; btn.textContent = 'Fechando...'; }
  try {
    const f = await api.fechamentosBonif.fechar({
      fornecedor_id: _gcFechPrevia.fornecedor_id, ..._gcFechParams,
      itens: sel.map(s => ({ contrato_id: s.it.contrato_id, numero_pedido: s.it.numero_pedido,
                             nf_numero: s.nota?.nf_numero || '', nf_serie: s.nota?.nf_serie || '',
                             justificativa: s.justificativa,
                             justificativa_sem_nf: s.nota ? '' : s.semNf })),
      observacoes: document.getElementById('gc-fech-obs')?.value || '',
    });
    closeModal();
    const falta = f.qtd_pedidos - f.qtd_concluidos;
    toast(`Fechamento nº ${f.id}: ${f.qtd_concluidos} pedido(s) com NF`
          + (falta ? `, ${falta} aguardando NF (justificado)` : '') + `, R$ ${fmtMoeda(f.total_bruto)}.`);
    _gcFechDoPeriodo = null;
    _gcFechCache = null;
    _gcBonifBlocos.clear();
    window._gcBonificacaoFiltrar();
  } catch (e) {
    toast(e.message, 'error');
    if (btn) { btn.disabled = false; btn.textContent = rotulo; }
  }
};

// ── Modo "Fechamentos" ──
async function _gcRenderFechamentos(area) {
  if (!_gcFechCache) {
    area.innerHTML = _gcFechModoToggle() + '<div class="loading">Carregando...</div>';
    const params = { status: _gcFechStatus };
    if (_gcFechSoPeriodo) {
      const per = _gcParamsPeriodo();
      if (per.exercicio) { params.exercicio = per.exercicio; params.periodo = per.periodo || ''; }
    }
    try {
      _gcFechCache = await api.fechamentosBonif.listar(params);
    } catch (e) {
      area.innerHTML = _gcFechModoToggle() + `<div class="empty-state text-muted">Erro: ${esc(e.message)}</div>`;
      return;
    }
  }
  if (_gcBonifModo !== 'fechamentos') return;
  const { fechamentos, totais } = _gcFechCache;
  const busca = (document.getElementById('gc-or-busca')?.value || '').trim().toLowerCase();
  const lista = busca
    ? fechamentos.filter(f => [f.fornecedor, f.fornecedor_bp, ...f.pedidos.flatMap(p =>
        [p.numero_pedido, p.numero_contrato, p.numero_jur, p.nf_numero])].join(' ').toLowerCase().includes(busca))
    : fechamentos;

  const filtros = `
    <div style="display:flex;gap:8px;align-items:center;margin-bottom:10px;flex-wrap:wrap;flex-shrink:0" data-readonly-ok>
      <select id="gc-fech-status" style="height:28px;font-size:12px" onchange="window._gcFechFiltro()">
        ${[['PENDENTE', 'Aguardando NF'], ['CONCLUIDO', 'Concluídos'], ['CANCELADO', 'Cancelados'], ['', 'Todos']]
          .map(([v, r]) => `<option value="${v}" ${v === _gcFechStatus ? 'selected' : ''}>${r}</option>`).join('')}
      </select>
      <label style="font-size:12px;display:flex;align-items:center;gap:4px">
        <input type="checkbox" id="gc-fech-soper" ${_gcFechSoPeriodo ? 'checked' : ''}
          onchange="window._gcFechFiltro()" /> Só o período do filtro Mês/Ano</label>
      <span style="font-size:11px;color:var(--text2)">A busca do topo também filtra (fornecedor, pedido, NF).</span>
      <button class="btn btn-sm" style="margin-left:auto;font-size:12px" onclick="window._gcFechSugerir()"
        title="Procura as notas dos pedidos JÁ FECHADOS que estão aguardando NF — a nota precisa estar na ZCP015 e na FBL1N (também roda sozinho a cada importação da ZCP015 e da FBL1N)">
        🔍 Procurar notas (ZCP015 + FBL1N)</button>
    </div>`;

  const cards = `
    <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:10px;margin-bottom:12px;flex-shrink:0">
      ${metric('Bônus fechado (R$)', fmtMoeda(totais.fechado), 'var(--blue)')}
      ${metric('Com NF recebida (R$)', fmtMoeda(totais.concluido), 'var(--green)')}
      ${metric('Aguardando NF (R$)', fmtMoeda(totais.pendente), 'var(--amber, #b7791f)')}
      ${metric('NFs sugeridas p/ confirmar', String(totais.qtd_sugeridos || 0), 'var(--badge-purple-text)')}
    </div>`;

  const blocos = lista.map(f => {
    const aberto = _gcFechAbertos.has(f.id);
    const cancelado = f.status === 'CANCELADO';
    return `<div class="card" style="padding:0;margin-bottom:8px">
      <div onclick="window._gcFechToggle(${f.id})" style="display:flex;align-items:center;gap:10px;
           padding:10px 14px;cursor:pointer;background:${aberto ? 'var(--bg2)' : 'var(--bg)'};flex-wrap:wrap">
        <span style="font-size:11px;color:var(--blue);width:14px">${aberto ? '▲' : '▼'}</span>
        <strong style="font-size:13px">${esc(f.fornecedor)}</strong>
        <span class="badge badge-gray" style="font-size:10px">nº ${f.id} · ${esc(f.periodo_rotulo)}</span>
        <span class="badge ${_GC_FECH_BADGE[f.status] || 'badge-gray'}" style="font-size:10px">${esc(f.status_label)}</span>
        <span style="font-size:11px;color:var(--text2)">${f.qtd_concluidos}/${f.qtd_pedidos} NF
          ${f.qtd_sugeridos ? `· <span style="color:var(--blue)">${f.qtd_sugeridos} sugerida(s)</span>` : ''}</span>
        <span style="margin-left:auto;font-size:12px">R$ <strong>${fmtMoeda(f.total_bruto)}</strong></span>
        <span style="font-size:10px;color:var(--text3)">${esc(f.fechado_por || '')} · ${fmtData((f.fechado_em || '').slice(0, 10))}</span>
      </div>
      ${aberto ? `<div style="padding:4px 14px 14px">
        ${cancelado ? `<div style="font-size:12px;color:var(--red);margin:6px 0">${f.reaberto ? 'Reaberto' : 'Cancelado'} por
          ${esc(f.cancelado_por || '—')} em ${fmtData((f.cancelado_em || '').slice(0, 10))}: ${esc(f.motivo_cancelamento)}</div>` : ''}
        ${f.observacoes ? `<div style="font-size:12px;color:var(--text2);margin:6px 0">Obs.: ${esc(f.observacoes)}</div>` : ''}
        ${_gcFechTabelaPedidos(f)}
        ${cancelado ? '' : `<div style="text-align:right;margin-top:8px;display:flex;gap:6px;justify-content:flex-end">
          <button class="btn btn-sm" style="font-size:11px"
            title="Desfaz este fechamento e abre o fechamento do mesmo período de novo, com as notas que estavam escolhidas"
            onclick="window._gcFechReabrir(${f.id})">↺ Reabrir</button>
          <button class="btn btn-sm" style="font-size:11px;color:var(--red)"
            onclick="window._gcFechCancelar(${f.id})">Cancelar fechamento</button></div>`}
      </div>` : ''}
    </div>`;
  }).join('');

  area.innerHTML = _gcFechModoToggle() + filtros + cards + `
    <div style="flex:1;min-height:${_GC_LISTA_ALTURA_MIN}px;overflow-y:auto;padding-right:4px">
      ${blocos || '<div class="empty-state text-muted">Nenhum fechamento neste filtro.</div>'}
    </div>`;
}

function _gcFechTabelaPedidos(f) {
  const cancelado = f.status === 'CANCELADO';
  const linhas = f.pedidos.map(p => {
    let nf = '—', acao = '';
    if (p.status === 'CONCLUIDO') {
      const dif = p.nf_diferenca || 0;
      nf = `NF ${esc(p.nf_numero)}${p.nf_serie ? '-' + esc(p.nf_serie) : ''} · ${fmtData(p.nf_data)} ·
        R$ ${fmtMoeda(p.nf_valor)}${Math.abs(dif) > 0.004 ? ` <span style="color:${Math.abs(dif) > 1 ? 'var(--red)' : 'var(--text3)'}">(${dif > 0 ? '+' : ''}${fmtMoeda(dif)})</span>` : ''}
        ${p.justificativa ? `<br><span style="font-size:10px;color:var(--text2)">Justificativa: ${esc(p.justificativa)}</span>` : ''}`;
      if (!cancelado) acao = `<button class="btn btn-sm" style="font-size:10px" onclick="window._gcFechDesvincular(${p.id})">Desvincular</button>`;
    } else if (p.status === 'NF_SUGERIDA') {
      nf = `<span style="color:var(--blue)">Sugerida: NF ${esc(p.sug_nf_numero)}${p.sug_nf_serie ? '-' + esc(p.sug_nf_serie) : ''} ·
        ${fmtData(p.sug_nf_data)} · R$ ${fmtMoeda(p.sug_nf_valor)}</span>`;
      if (!cancelado) acao = `<button class="btn btn-sm btn-primary" style="font-size:10px"
          onclick="window._gcFechConfirmarSug(${p.id}, '${esc(p.sug_nf_numero)}', '${esc(p.sug_nf_serie)}')">✔ Confirmar</button>
        <button class="btn btn-sm" style="font-size:10px" onclick="window._gcFechAbrirVincular(${p.id})">Outra NF</button>`;
    } else if (!cancelado) {
      acao = `<button class="btn btn-sm" style="font-size:10px" onclick="window._gcFechAbrirVincular(${p.id})">Vincular NF</button>`;
    }
    if (p.justificativa_sem_nf) {
      nf += `<br><span style="font-size:10px;color:var(--amber, #b45309)">Fechado sem NF: ${esc(p.justificativa_sem_nf)}</span>`;
    }
    return `<tr>
      <td>${esc(p.numero_jur || '—')}<br><span style="color:var(--text2);font-size:10px">${esc(p.numero_contrato)}</span></td>
      <td>${esc(p.numero_pedido)}</td><td>${esc(p.filial)}</td>
      <td style="text-align:right">${fmtVol(p.entregue)}</td>
      <td style="text-align:right"><strong>${fmtMoeda(p.valor_bruto)}</strong></td>
      <td><span class="badge ${_GC_FECH_BADGE[p.status] || 'badge-gray'}" style="font-size:10px">${esc(p.status_label)}</span></td>
      <td style="font-size:11px">${nf}</td>
      <td style="white-space:nowrap">${acao}</td>
    </tr>`;
  }).join('');
  return `<div class="table-wrap"><table class="tbl-compact">
    <thead><tr><th>JUR / Contrato</th><th>Pedido</th><th>Filial</th><th style="text-align:right">Entregue</th>
      <th style="text-align:right">Valor NF esperado (bruto)</th><th>Status</th><th>Nota fiscal</th><th></th></tr></thead>
    <tbody>${linhas}</tbody></table></div>`;
}

function _gcFechRecarregar() {
  _gcFechCache = null;
  _gcFechDoPeriodo = null;
  // o relatório de bônus mostra a NF lançada na linha do pedido
  _gcBonifBlocos.clear();
  window._gcBonificacaoFiltrar();
}

window._gcFechFiltro = () => {
  _gcFechStatus = document.getElementById('gc-fech-status')?.value ?? 'PENDENTE';
  _gcFechSoPeriodo = !!document.getElementById('gc-fech-soper')?.checked;
  _gcFechRecarregar();
};

window._gcFechToggle = (id) => {
  if (_gcFechAbertos.has(id)) _gcFechAbertos.delete(id); else _gcFechAbertos.add(id);
  window._gcBonificacaoFiltrar();
};

window._gcFechSugerir = async () => {
  try {
    const r = await api.fechamentosBonif.sugerir();
    toast(r.sugeridos ? `${r.sugeridos} nota(s) sugerida(s) para confirmar.`
      : 'Nenhuma nota nova com valor exato (só procura nos pedidos já fechados e aguardando NF).');
    _gcFechRecarregar();
  } catch (e) { toast(e.message, 'error'); }
};

window._gcFechCancelar = (id) => {
  showModal(`<div class="modal-header"><h3>Cancelar fechamento nº ${id}</h3></div>
    <div class="modal-body">
      <p style="font-size:12px;color:var(--text2);margin-top:0">O fechamento fica no histórico como cancelado e os
        pedidos ficam livres para um novo fechamento do mesmo período.</p>
      <label style="font-size:12px">Motivo *</label>
      <textarea id="gc-fech-motivo" rows="3" style="width:100%;font-size:12px"></textarea>
    </div>
    <div class="modal-footer">
      <button class="btn" onclick="closeModal()">Voltar</button>
      <button class="btn btn-primary" style="background:var(--red);border-color:var(--red)"
        onclick="window._gcFechConfirmarCancelar(${id})">Cancelar fechamento</button>
    </div>`, { width: '480px' });
};

// ── Reabrir ──
// Reabrir = cancelar marcando a reabertura (o histórico fica) e abrir o
// fechamento do mesmo período e recorte de novo, com as notas que estavam
// escolhidas. Ver fechamento_bonificacao.reabrir.
window._gcFechReabrir = (id) => {
  showModal(`<div class="modal-header"><h3>Reabrir fechamento nº ${id}</h3></div>
    <div class="modal-body">
      <p style="font-size:12px;color:var(--text2);margin-top:0">O fechamento fica no histórico como
        <strong>reaberto</strong>, os pedidos e as notas ficam livres e o fechamento do mesmo período abre de novo,
        com as notas que estavam escolhidas, para você corrigir e fechar.</p>
      <label style="font-size:12px">Motivo *</label>
      <textarea id="gc-fech-motivo" rows="3" style="width:100%;font-size:12px"></textarea>
    </div>
    <div class="modal-footer">
      <button class="btn" onclick="closeModal()">Voltar</button>
      <button class="btn btn-primary" onclick="window._gcFechConfirmarReabrir(${id})">↺ Reabrir</button>
    </div>`, { width: '480px' });
};

window._gcFechConfirmarReabrir = async (id) => {
  const motivo = document.getElementById('gc-fech-motivo')?.value.trim();
  if (!motivo) { toast('Informe o motivo.', 'error'); return; }
  let f;
  try {
    f = await api.fechamentosBonif.reabrir(id, motivo);
  } catch (e) { toast(e.message, 'error'); return; }
  closeModal();
  toast(`Fechamento nº ${id} reaberto.`);
  _gcFechCache = null;
  _gcFechDoPeriodo = null;
  _gcBonifBlocos.clear();
  window._gcBonificacaoFiltrar();
  const preselecao = Object.fromEntries((f.pedidos || []).map(p => [p.numero_pedido, {
    nf_numero: p.status === 'CONCLUIDO' ? p.nf_numero : '',
    justificativa: p.justificativa, justificativa_sem_nf: p.justificativa_sem_nf }]));
  window._gcAbrirFechamento(f.fornecedor_id, {
    params: { exercicio: f.exercicio, periodo: f.meses || '', ...(f.filtros || {}) }, preselecao });
};

window._gcFechConfirmarCancelar = async (id) => {
  const motivo = document.getElementById('gc-fech-motivo')?.value.trim();
  if (!motivo) { toast('Informe o motivo.', 'error'); return; }
  try {
    await api.fechamentosBonif.cancelar(id, motivo);
    closeModal();
    toast(`Fechamento nº ${id} cancelado.`);
    _gcFechRecarregar();
  } catch (e) { toast(e.message, 'error'); }
};

window._gcFechDesvincular = async (itemId) => {
  try {
    await api.fechamentosBonif.desvincular(itemId);
    toast('Nota desvinculada.');
    _gcFechRecarregar();
  } catch (e) { toast(e.message, 'error'); }
};

window._gcFechConfirmarSug = async (itemId, nf, serie) => {
  try {
    await api.fechamentosBonif.vincular(itemId, { nf_numero: nf, nf_serie: serie });
    toast(`NF ${nf} vinculada.`);
    _gcFechRecarregar();
  } catch (e) { toast(e.message, 'error'); }
};

// ── Modal de vínculo da nota ──
window._gcFechAbrirVincular = async (itemId) => {
  showModal(`<div class="modal-header"><h3>Vincular nota fiscal</h3></div>
    <div class="modal-body"><div class="loading">Buscando notas na ZCP015...</div></div>`, { width: '820px' });
  try {
    _gcFechCandidatas = await api.fechamentosBonif.candidatas(itemId);
  } catch (e) {
    document.querySelector('#modal-box .modal-body').innerHTML =
      `<div class="empty-state text-muted">Erro: ${esc(e.message)}</div>`;
    return;
  }
  const { item, candidatas, tolerancia } = _gcFechCandidatas;
  const linhas = candidatas.map((n, i) => `<tr>
      <td style="text-align:center"><input type="radio" name="gc-fech-nf" value="${i}"
        ${i === 0 && n.exata ? 'checked' : ''} onchange="window._gcFechNfEscolhida()" /></td>
      <td>${esc(n.nf_numero)}${n.nf_serie ? '-' + esc(n.nf_serie) : ''}</td>
      <td>${fmtData(n.nf_data)}</td>
      <td style="text-align:right">${fmtMoeda(n.nf_valor)}</td>
      <td style="text-align:right;color:${n.exata ? 'var(--green)' : 'var(--text)'}">${n.diferenca > 0 ? '+' : ''}${fmtMoeda(n.diferenca)}
        ${n.dif_pct != null ? `<span style="color:var(--text3);font-size:10px">(${n.dif_pct > 0 ? '+' : ''}${n.dif_pct.toLocaleString('pt-BR')}%)</span>` : ''}</td>
      <td>${n.exata ? '<span class="badge badge-green" style="font-size:10px">Exata</span>' : ''}
          ${n.sem_pesagem ? '<span class="badge badge-blue" style="font-size:10px" title="Nota só de valor (romaneio 0, sem volume) — formato típico da nota de bônus">Sem pesagem</span>' : ''}</td>
      <td style="text-align:right;color:var(--text2)">${fmtVol(n.volume)}</td>
      <td style="font-size:11px;white-space:nowrap" title="Partida da FBL1N (contas a pagar do fornecedor)${n.fbl1n_tipo ? ' · tipo ' + esc(n.fbl1n_tipo) : ''}">
        ${esc(n.fbl1n_documento ?? '')} · ${fmtData(n.fbl1n_data)}
        ${n.fbl1n_em_aberto ? '<span class="badge badge-amber" style="font-size:10px">Em aberto</span>'
                            : `<span class="badge badge-green" style="font-size:10px">Compensada${n.fbl1n_compensada_em ? ' ' + fmtData(n.fbl1n_compensada_em) : ''}</span>`}</td>
    </tr>`).join('');
  document.getElementById('modal-box').innerHTML = `
    <div class="modal-header"><h3>Vincular NF — pedido ${esc(item.numero_pedido)} (${esc(item.numero_jur || item.numero_contrato)})</h3></div>
    <div class="modal-body">
      <p style="font-size:12px;margin:0 0 10px">Valor esperado na nota (bruto):
        <strong>R$ ${fmtMoeda(item.valor_bruto)}</strong>. Notas deste pedido emitidas desde o início do período
        que estão na <strong>ZCP015</strong> (entrada) <strong>e na FBL1N</strong> (fatura lançada no contas a pagar),
        das mais próximas do valor para as mais distantes. Diferença acima de R$ ${fmtMoeda(tolerancia)} pede justificativa.</p>
      ${candidatas.length ? `<div class="table-wrap" style="max-height:40vh;overflow:auto"><table class="tbl-compact">
        <thead><tr><th></th><th>NF</th><th>Data</th><th style="text-align:right">Valor (R$)</th>
          <th style="text-align:right">Diferença</th><th></th><th style="text-align:right">Volume</th>
          <th>FBL1N (fatura)</th></tr></thead>
        <tbody>${linhas}</tbody></table></div>
      <div id="gc-fech-just-wrap" style="margin-top:10px;display:none">
        <label style="font-size:12px">Justificativa da diferença *</label>
        <textarea id="gc-fech-just" rows="2" style="width:100%;font-size:12px"></textarea>
      </div>`
      : '<div class="empty-state text-muted">Nenhuma nota deste pedido na ZCP015 e na FBL1N desde o início do período. A nota precisa estar nas duas: importe a ZCP015 e a FBL1N mais recentes e tente de novo.</div>'}
    </div>
    <div class="modal-footer">
      <button class="btn" onclick="closeModal()">Cancelar</button>
      ${candidatas.length ? `<button class="btn btn-primary" id="gc-fech-vinc-btn"
        onclick="window._gcFechConfirmarVinculo(${item.id})">Vincular nota</button>` : ''}
    </div>`;
  window._gcFechNfEscolhida();
};

function _gcFechNfSel() {
  const el = document.querySelector('input[name="gc-fech-nf"]:checked');
  return el ? _gcFechCandidatas.candidatas[+el.value] : null;
}

window._gcFechNfEscolhida = () => {
  const n = _gcFechNfSel();
  const wrap = document.getElementById('gc-fech-just-wrap');
  if (wrap) wrap.style.display = n && Math.abs(n.diferenca) > _gcFechCandidatas.tolerancia ? '' : 'none';
  const b = document.getElementById('gc-fech-vinc-btn');
  if (b) b.disabled = !n;
};

window._gcFechConfirmarVinculo = async (itemId) => {
  const n = _gcFechNfSel();
  if (!n) return;
  const justificativa = document.getElementById('gc-fech-just')?.value.trim() || '';
  if (Math.abs(n.diferenca) > _gcFechCandidatas.tolerancia && !justificativa) {
    toast('Informe a justificativa da diferença.', 'error');
    return;
  }
  try {
    await api.fechamentosBonif.vincular(itemId, { nf_numero: n.nf_numero, nf_serie: n.nf_serie, justificativa });
    closeModal();
    toast(`NF ${n.nf_numero} vinculada.`);
    _gcFechRecarregar();
  } catch (e) { toast(e.message, 'error'); }
};


// ── Aba: Recebimento Diário ────────────────────────────────────────────────────
// Pivot Filial > Material > Fornecedor com uma coluna por dia do mês — visão
// operacional do que chegou fisicamente em cada filial dia a dia (ZCP015,
// Dt. Pesagem Inicial), diferente do foco contratual de Acompanhamento de
// Contratos/Bonificação. Por isso tem subbar próprio, em vez de
// reusar _gcOriginacaoSubbar — só precisa de Grupo/Material/Filial/Mês/Ano,
// e Mês/Ano aqui sempre apontam pra um mês específico (as colunas de dia não
// fazem sentido em "todos os meses").
let _gcRecebimentoCache   = [];  // linhas flat do backend: {filial, material, fornecedor, fazenda, dia, volume}
// Projeção do mês, na mesma chave de linha MENOS o dia:
// {filial, material, fornecedor, fazenda, volume}. Vem separada porque
// projeção é mensal — não existe projeção por dia (ver core/models.py
// ::Projecao, chaveada por pedido_filho/ano/mes).
let _gcRecebimentoProj    = [];
let _gcRecebimentoMes     = '';
let _gcRecebimentoAno     = '';
let _gcRecebimentoGrupo   = '';
let _gcRecebimentoUnidade = 'eq';  // 'bruta' | 'eq' — só troca a exibição das colunas de dia
// Janela de dias desenhada: 's1'..'s5' (semanas de 7 dias, ver
// _gcSemanasDoMes), 'q1'/'q2' (quinzenas, ver _gcQuinzenasDoMes) ou 'mes'
// (tudo). O padrão é a QUINZENA — é o recorte com que a operação fecha
// período. A semana continua à mão por causa do print: é o recorte mais
// estreito, o que menos perde na redução para os 1.600px do WhatsApp (ver
// _gcLarguraTabela e o title do seletor "Dias", que mostram a largura atual);
// a quinzena já passa bem do limite e o mês inteiro volta a rolar.
// '' = decide pela data (ver _gcJanelaAtual).
let _gcRecebimentoJanela  = '';

// Larguras fixas (px) das 5 colunas "congeladas" (rótulo + 2 de projeção + 2
// totais entregues) — usadas tanto no colgroup quanto nos offsets de
// position:sticky, pra travar essas colunas e deixar o scroll horizontal
// restrito às colunas de dia. A janela de SEMANA é a que chega mais perto dos
// 1.600px que o WhatsApp aceita numa foto sem redimensionar — é isso que faz o
// print sair legível sem comprimir coluna nem escurecer linha (tentou-se as
// duas coisas antes; o recorte por semana resolve sozinho). Desligar as duas
// colunas de Und. Bruta no seletor derruba a largura o bastante para a semana
// sair SEM redução nenhuma. O número sai de _gcLarguraTabela, não daqui.

// Volume sem casa decimal, só para esta tabela. Aqui TODO número é volume, e
// as até 3 casas que a ZCP015 traz (e o fmtVol global mostra) só poluem — o
// print vai para o WhatsApp e é lido no celular. Mantém o negativo em
// vermelho, como o fmtVol.
//
// O arredondamento é de EXIBIÇÃO: os totais continuam somados sobre os valores
// cheios e só depois arredondados, então uma coluna de dias pode não fechar
// exatamente com o total exibido (dois dias de 0,4 mostram "0" e somam "1").
// Arredondar antes de somar é que estragaria o total.
// Sem o realce de negativo — para quem desenha em cima da cor da filial, onde
// o vermelho fica ilegível (ver _GC_RD_COR_FILIAL e a linha de Total Geral).
function _gcFmtVolIntSemCor(n) {
  return Math.round(Number(n) || 0).toLocaleString('pt-BR');
}

function _gcFmtVolInt(n) {
  const txt = _gcFmtVolIntSemCor(n);
  return (n || 0) < 0 ? `<span style="color:var(--red);font-weight:600">${txt}</span>` : txt;
}

// Cor de identidade de cada filial: cada bloco da tabela sai na cor da sua
// unidade, pro print no WhatsApp ser reconhecido de relance sem ler o
// cabeçalho. Hex fixo, e não token semântico, de propósito — é dado de
// domínio da unidade (não papel de UI) e não muda entre tema claro e escuro.
// 1001 é o mesmo verde da marca (--fs-verde-medio).
const _GC_RD_COR_FILIAL = {
  '1001': '#1B7754',  // Lucas do Rio Verde
  '1002': '#FFC000',  // Sorriso
  '2003': '#114E69',  // Primavera do Leste
  '2005': '#C15714',  // Campo Novo
};
// Filial sem cor definida (hoje só 1004 / Nova Ubiratã) cai no cinza da marca
// (--fs-cinza-escuro): neutro e não colide com nenhuma das quatro acima — no
// verde ficaria indistinguível de 1001.
const _GC_RD_COR_FILIAL_PADRAO = '#5C6062';

// Os dois extremos de texto usados sobre a cor da filial. Não dá para usar
// --on-primary aqui: esse token acompanha o TEMA, e a cor de fundo destas
// linhas acompanha a FILIAL — o amarelo de Sorriso pede texto escuro nos dois
// temas, o azul de Primavera pede branco nos dois.
const _GC_RD_TEXTO_CLARO  = '#ffffff';
const _GC_RD_TEXTO_ESCURO = '#103B39';  // = --fs-verde-escuro

// Luminância relativa (WCAG 2.1) de um '#RRGGBB'.
function _gcLuminancia(hex) {
  const canais = [1, 3, 5]
    .map(i => parseInt(hex.substr(i, 2), 16) / 255)
    .map(x => x <= 0.03928 ? x / 12.92 : Math.pow((x + 0.055) / 1.055, 2.4));
  return 0.2126 * canais[0] + 0.7152 * canais[1] + 0.0722 * canais[2];
}

// Dos dois extremos, o que tiver MAIOR contraste sobre `fundo`. Escolher por
// cálculo (e não uma cor de texto fixa por filial na mão) é o que mantém
// legível qualquer cor nova que entre em _GC_RD_COR_FILIAL depois — inclusive
// a que falta para 1004.
function _gcCorTextoSobre(fundo) {
  const contraste = (a, b) => {
    const la = _gcLuminancia(a), lb = _gcLuminancia(b);
    return (Math.max(la, lb) + 0.05) / (Math.min(la, lb) + 0.05);
  };
  return contraste(fundo, _GC_RD_TEXTO_CLARO) >= contraste(fundo, _GC_RD_TEXTO_ESCURO)
    ? _GC_RD_TEXTO_CLARO
    : _GC_RD_TEXTO_ESCURO;
}

// Colunas congeladas do Recebimento Diário, na ordem de leitura: primeiro o
// que era esperado (PLANO), depois o que chegou (REALIZADO), depois os
// indicadores. Cada uma se oculta por conta própria; só os DIAS são um grupo
// (são 28 a 31 colunas, não faz sentido uma por uma).
//
// Mesma ideia do seletor de colunas da tabela "Por fornecedor" de Gestão de
// Custos (analises.js::_colsForn), com uma diferença de mecânica: lá o toggle
// esconde por CSS (display:none em [data-fg]); aqui ele REDESENHA a tabela.
// Esta é table-layout:fixed com <colgroup> e colunas congeladas por
// position:sticky — esconder um <td> por CSS deixaria o <col> ocupando largura
// e os offsets do sticky apontando para colunas que não estão mais lá.
//
// `pendente: true` marca coluna que existe mas ainda NÃO tem cálculo: sai como
// "—" apagado, com o title dizendo isso. É proposital — a coluna entra agora
// para a tela já nascer no formato final, e o cálculo entra depois sem mexer
// no layout.
const _GC_RD_COLS = [
  { k: 'plano_und',  label: 'Plano Und.',  dim: true, titulo: 'PLANO<br>Und. Bruta',
    dica: 'Volume do PLANO para o mês (Projeção de Compra), somado por fornecedor/fazenda — respeita os filtros da tela' },
  { k: 'plano_eq',   label: 'Plano Eq.',   dim: true, titulo: 'PLANO<br>Eq. Eucalipto',
    dica: 'Mesmo plano convertido em m³ equivalente de eucalipto, pelo fator do material' },
  { k: 'real_und',   label: 'Real. Und.',  titulo: 'REALIZADO<br>Und. Bruta',
    dica: 'Volume efetivamente recebido no mês (ZCP015, Dt. Pesagem Inicial) — a soma das colunas de dia do mês inteiro, não só da janela exibida' },
  { k: 'real_eq',    label: 'Real. Eq.',   titulo: 'REALIZADO<br>Eq. Eucalipto',
    dica: 'Mesmo realizado convertido em m³ equivalente de eucalipto, pelo fator do material' },
  { k: 'plano_mtd',   label: 'Plano até hoje', titulo: 'PLANO<br>até Hoje',
    dica: 'Plano mensal rateado até hoje (MTD): plano do mês × dias corridos ÷ dias do mês. É a régua contra a qual o realizado é comparado.' },
  { k: 'desvio_mtd',  label: 'Desvio até hoje', titulo: 'DESVIO<br>até Hoje',
    dica: 'Realizado até hoje − Plano até hoje. Negativo (vermelho) é atraso em relação ao plano; positivo é adiantamento.' },
  { k: 'projecao',    label: 'Projeção',   titulo: 'PROJEÇÃO<br>de Fechamento',
    dica: 'A "Projeção de fechamento" digitada na Projeção de Compra (linha do contrato). Linha sem projeção digitada fica "—"; os totais somam só o que foi digitado.' },
  { k: 'dif_mes',     label: 'Desvio proj.', titulo: 'DESVIO<br>Projetado',
    dica: 'Projeção de fechamento digitada − Plano do mês. NEGATIVO (vermelho) = fecha abaixo do plano. Sem projeção digitada, "—".' },
  { k: 'ritmo_atual', label: 'Ritmo realiz.', titulo: 'RITMO<br>Realizado',
    dica: 'Realizado até hoje ÷ dias corridos — a média diária, em m³/dia, que a operação vem entregando.' },
  { k: 'ritmo_plano', label: 'Ritmo plano', titulo: 'RITMO<br>do Plano',
    dica: 'Plano do mês ÷ dias do mês — a média diária, em m³/dia, que o plano pressupõe.' },
  { k: 'ritmo_nec',   label: 'Ritmo nec.', titulo: 'RITMO<br>Necessário',
    dica: '(Plano do mês − Realizado até hoje) ÷ dias restantes — quanto por dia falta entregar, em m³/dia, para fechar o mês no plano.' },
  { k: 'soe_dia',    label: 'S&OE Dia',    pendente: true, titulo: 'S&amp;OE<br>Dia' },
  { k: 'sop_dia',    label: 'S&OP Dia',    pendente: true, titulo: 'S&amp;OP<br>Dia' },
];
// Os botões da barra: uma coluna cada, mais o grupo dos dias no fim.
const _GC_RD_BOTOES = [..._GC_RD_COLS.map(c => ({ k: c.k, label: c.label })),
                       { k: 'dias', label: 'Dias' }];

// Colunas que existem mas nascem DESMARCADAS: os três de ritmo e as duas ainda
// sem cálculo (S&OE/S&OP). Plano MTD e Desvio MTD ficam ligados — são a leitura
// de aderência ao plano que se quer de relance; os de ritmo entram por botão
// quando alguém vai analisar a fundo, e só atrapalhariam a largura do print.
const _GC_RD_COLS_OFF = ['projecao', 'dif_mes',
                         'ritmo_atual', 'ritmo_plano', 'ritmo_nec',
                         'soe_dia', 'sop_dia'];
let _gcRdCols = Object.fromEntries(_GC_RD_BOTOES.map(b => [b.k, !_GC_RD_COLS_OFF.includes(b.k)]));

window._gcToggleRdCol = (g) => {
  _gcRdCols[g] = !_gcRdCols[g];
  const area = document.getElementById('gc-content-area');
  if (area) area.innerHTML = _renderRecebimentoTabela();
};

const _GC_RD_LARGURA_LABEL = 272;
const _GC_RD_LARGURA_TOTAL = 124;
const _GC_RD_LARGURA_DIA   = 80;

// Fonte da tabela, em UM lugar: cabeçalho, agregados e linhas de fornecedor
// usam todos este valor. Subiu 11 → 13 → 15 → 17 a
// pedido (08, 09 e 15/10/2026) e voltou a 14 (05/11/2026, tabela larga
// demais). As larguras acima acompanham na mesma proporção (17 → 14 = ×0,82),
// senão o número não cabe na coluna de dia — ou sobra espaço à toa.
const _GC_RD_FONTE = 14;

// Largura total da tabela, em px CSS, para N colunas de dia.
//
// Existe porque o número estava escrito à MÃO em cinco comentários e num
// title — e já estava errado: diziam "1.244px na semana", valor de quando
// havia 4 colunas fixas. Com as 6 de hoje a semana dava 1.484px, e ninguém
// percebeu. Depende das colunas FIX visíveis, então acompanha o seletor.
function _gcLarguraTabela(nDias) {
  const fixas = _GC_RD_COLS.filter(c => _gcRdCols[c.k]).length;
  return _GC_RD_LARGURA_LABEL + fixas * _GC_RD_LARGURA_TOTAL
       + nDias * _GC_RD_LARGURA_DIA;
}

// "1.388" — para enfiar a largura num texto de tooltip.
function _gcLarguraTxt(nDias) {
  return _gcLarguraTabela(nDias).toLocaleString('pt-BR');
}

// ── Recorte por semana ──────────────────────────────────────────────────
// Blocos fixos de 7 dias a partir do dia 1 (01–07, 08–14, 15–21, 22–28,
// 29–fim), não semana de calendário: segunda-a-domingo deixaria a primeira e a
// última fatia com 1 ou 2 dias conforme o dia em que o mês cai (agosto/2026
// começa num sábado — a primeira "semana" teria 2 dias). Bloco fixo dá sempre
// 7 colunas, o que é o que faz o print ter largura previsível.
//
// É esse recorte que resolve a qualidade do print: com 7 dias a redução para
// os 1.600px do WhatsApp fica em poucos por cento, contra mais de 2× no mês.
const _GC_RD_DIAS_SEMANA_JANELA = 7;

// Faixas [primeiro, ultimo] de cada semana do mês.
function _gcSemanasDoMes(diasNoMes) {
  const faixas = [];
  for (let d = 1; d <= diasNoMes; d += _GC_RD_DIAS_SEMANA_JANELA) {
    faixas.push([d, Math.min(d + _GC_RD_DIAS_SEMANA_JANELA - 1, diasNoMes)]);
  }
  return faixas;
}

// Quinzena = corte no dia 15, o recorte com que a operação fecha período —
// não são 15 dias corridos a partir de qualquer dia. Sempre 2 faixas: 01–15 e
// 16 até o fim do mês (que dá 13 dias em fevereiro e 16 nos meses de 31).
const _GC_RD_DIAS_QUINZENA = 15;

// Faixas [primeiro, ultimo] das duas quinzenas do mês.
function _gcQuinzenasDoMes(diasNoMes) {
  return [
    [1, Math.min(_GC_RD_DIAS_QUINZENA, diasNoMes)],
    [_GC_RD_DIAS_QUINZENA + 1, diasNoMes],
  ].filter(([a, b]) => a <= b);
}

function _gcDiasNoMes() {
  return new Date(Number(_gcRecebimentoAno), Number(_gcRecebimentoMes), 0).getDate();
}

function _gcJanelaAtual() {
  if (_gcRecebimentoJanela) return _gcRecebimentoJanela;
  // Sem escolha explícita, abre na quinzena de hoje quando o filtro está no mês
  // corrente — quem abre a tela dia 20 quer ver a 2ª quinzena, não a 1ª. Mês
  // que não é o corrente cai na 1ª: sem "hoje" dentro dele não há quinzena
  // corrente, e manter a mesma granularidade evita o padrão alternar entre
  // semana e quinzena conforme o mês escolhido.
  const hoje = new Date();
  const mesmoMes = Number(_gcRecebimentoMes) === hoje.getMonth() + 1
                && Number(_gcRecebimentoAno) === hoje.getFullYear();
  if (!mesmoMes) return 'q1';
  return hoje.getDate() <= _GC_RD_DIAS_QUINZENA ? 'q1' : 'q2';
}

function _gcJanelaDias(diasNoMes) {
  const todos = Array.from({ length: diasNoMes }, (_, i) => i + 1);
  const janela = _gcJanelaAtual();
  if (janela === 'mes') return todos;
  // O prefixo diz de qual lista de faixas vem o recorte ('q2' = 2ª quinzena,
  // 's3' = 3ª semana) e o número diz qual faixa dessa lista.
  const faixas = String(janela).startsWith('q')
    ? _gcQuinzenasDoMes(diasNoMes)
    : _gcSemanasDoMes(diasNoMes);
  const faixa = faixas[Number(String(janela).slice(1)) - 1];
  // Faixa que não existe no mês filtrado (ex.: s5 num mês de 28 dias, depois
  // de trocar de mês sem trocar a semana): cai na primeira semana.
  if (!faixa) return todos.filter(d => d <= _GC_RD_DIAS_SEMANA_JANELA);
  return todos.filter(d => d >= faixa[0] && d <= faixa[1]);
}

function _gcRecebimentoSubbar() {
  const subbar = document.getElementById('gc-subbar');
  if (!subbar) return;
  const grupos = [...new Set(_gcMateriaisCache.map(m => m.grupo).filter(Boolean))].sort();
  const materiaisDoGrupo = _gcMateriaisCache.filter(m => !_gcRecebimentoGrupo || m.grupo === _gcRecebimentoGrupo);

  subbar.innerHTML = `
    <select id="gc-rd-grupo" style="height:28px;font-size:12px;min-width:120px" onchange="window._gcRecebimentoOnGrupoChange()">
      <option value="">Todos os grupos</option>
      ${grupos.map(g => `<option value="${esc(g)}" ${g === _gcRecebimentoGrupo ? 'selected' : ''}>${esc(g)}</option>`).join('')}
    </select>
    <select id="gc-rd-material" style="height:28px;font-size:12px;min-width:150px" onchange="window._gcRecebimentoCarregar()">
      <option value="">Todos os materiais</option>
      ${materiaisDoGrupo.map(m => `<option value="${esc(m.codigo)}">${esc(m.descricao)}</option>`).join('')}
    </select>
    <select id="gc-rd-filial" style="height:28px;font-size:12px;min-width:160px" onchange="window._gcRecebimentoCarregar()">
      <option value="">Todas as Filiais</option>
      ${Object.values(_gcFiliaisCache).sort((a, b) => a.sigla.localeCompare(b.sigla)).map(f =>
        `<option value="${esc(f.codigo)}">${esc(f.sigla)} — ${esc(f.nome)}</option>`).join('')}
    </select>
    <span style="font-size:11px;color:var(--text2);margin-left:6px">Mês/Ano (Pesagem):</span>
    <select id="gc-rd-mes" style="height:28px;font-size:12px" onchange="window._gcRecebimentoCarregar()">
      ${Array.from({length:12}, (_,i) => i+1).map(m =>
        `<option value="${m}" ${String(m) === _gcRecebimentoMes ? 'selected' : ''}>${_GC_MESES[m]}</option>`).join('')}
    </select>
    <select id="gc-rd-ano" style="height:28px;font-size:12px" onchange="window._gcRecebimentoCarregar()">
      ${(() => { const atual = new Date().getFullYear();
        return [atual-2, atual-1, atual, atual+1].map(a =>
          `<option value="${a}" ${String(a) === _gcRecebimentoAno ? 'selected' : ''}>${a}</option>`).join('');
      })()}
    </select>
    <span style="font-size:11px;color:var(--text2);margin-left:6px" title="Quantos dias a tabela desenha de uma vez. Com as colunas marcadas agora: semana = ${_gcLarguraTxt(7)}px, quinzena = ${_gcLarguraTxt(15)}px, mês = ${_gcLarguraTxt(_gcDiasNoMes())}px. Até 1.600px o WhatsApp aceita a foto sem redimensionar; acima disso o print é reduzido e a fonte encolhe junto. PLANO e REALIZADO são sempre do MÊS inteiro, independente da janela.">Dias:</span>
    <select id="gc-rd-janela" style="height:28px;font-size:12px;min-width:140px" onchange="window._gcRecebimentoOnJanelaChange()">
      ${_gcSemanasDoMes(_gcDiasNoMes()).map(([a, b], i) => {
        const v = `s${i + 1}`;
        const dd = (n) => String(n).padStart(2, '0');
        return `<option value="${v}" ${_gcJanelaAtual() === v ? 'selected' : ''}>`
             + `Semana ${i + 1} (${dd(a)}–${dd(b)})</option>`;
      }).join('')}
      ${_gcQuinzenasDoMes(_gcDiasNoMes()).map(([a, b], i) => {
        const v = `q${i + 1}`;
        const dd = (n) => String(n).padStart(2, '0');
        return `<option value="${v}" ${_gcJanelaAtual() === v ? 'selected' : ''}>`
             + `${i + 1}ª Quinzena (${dd(a)}–${dd(b)})</option>`;
      }).join('')}
      <option value="mes" ${_gcJanelaAtual() === 'mes' ? 'selected' : ''}>Mês inteiro</option>
    </select>
    <span style="font-size:11px;color:var(--text2);margin-left:6px" title="Só muda o que as colunas de dia mostram — PLANO e REALIZADO continuam sempre com as duas unidades.">Colunas de dia em:</span>
    <select id="gc-rd-unidade" style="height:28px;font-size:12px" onchange="window._gcRecebimentoOnUnidadeChange()">
      <option value="bruta" ${_gcRecebimentoUnidade === 'bruta' ? 'selected' : ''}>Und. Bruta</option>
      <option value="eq" ${_gcRecebimentoUnidade === 'eq' ? 'selected' : ''}>Eq. Eucalipto</option>
    </select>
    <button class="btn btn-sm" id="gc-rd-print" data-readonly-ok
      style="margin-left:6px;font-size:12px;height:28px"
      title="Salva em C:\\Temp\\Recebimento_diario o card como está na tela (respeita o filtro Dias, filial, material e mês), em dois arquivos que substituem os anteriores: Recebimento_Diario.pdf (vetorial, nítido em qualquer zoom) e Recebimento_Diario.png (imagem em alta resolução, 288 dpi, para dar zoom sem borrar). No WhatsApp, mande como documento: como foto ele reduz a imagem."
      onclick="window._gcRecebimentoPrint(this)">📷 Print</button>
    <button class="btn btn-sm" id="gc-rd-copiar" data-readonly-ok
      style="margin-left:6px;font-size:12px;height:28px"
      title="Copia um resumo em texto, consolidado por filial, pronto para colar no WhatsApp. Mostra as COLUNAS que estiverem marcadas acima, e respeita grupo, material, filial e mês/ano. NÃO segue o filtro Dias: o resumo é sempre do mês inteiro."
      onclick="window._gcRecebimentoCopiarResumo(this)">📋 Copiar resumo</button>
    <button class="btn btn-sm" id="gc-rd-excel" data-readonly-ok
      style="margin-left:6px;font-size:12px;height:28px"
      title="Excel do mês inteiro, pronto: aba Recebimento (filial, material e fornecedor, com plano, realizado, indicadores até hoje e uma coluna por dia) e aba Contratos na base (cada pedido dos contratos vigentes no mês, se está projetado e quanto entrou). Respeita grupo, material, filial, mês/ano e a unidade das colunas de dia; NÃO segue o filtro Dias."
      onclick="window._gcRecebimentoExcel(this)">↓ Excel</button>`;
}

// Excel do mês (ver core/views/export_recebimento_diario.py). Mesmo recorte
// da tela, menos a janela de dias: o arquivo sai sempre com o mês inteiro.
window._gcRecebimentoExcel = async (btn) => {
  if (btn) { btn.disabled = true; btn.textContent = '…'; }
  try {
    const params = new URLSearchParams(Object.fromEntries(Object.entries({
      periodo: _gcRecebimentoMes, exercicio: _gcRecebimentoAno,
      grupo: _gcRecebimentoGrupo,
      material: document.getElementById('gc-rd-material')?.value || '',
      filial: document.getElementById('gc-rd-filial')?.value || '',
      unidade: _gcRecebimentoUnidade,
    }).filter(([, v]) => v)));
    const resp = await fetch(`/romaneios/zcp015/recebimento-diario/excel?${params}`);
    if (!resp.ok) throw new Error(await resp.text());
    const cd = resp.headers.get('Content-Disposition') || '';
    const nome = (/filename="?([^";]+)"?/.exec(cd)?.[1] || 'Recebimento_Diario.xlsx').trim();
    const salvo = await salvarComoNativo(await resp.blob(), nome, 'xlsx', 'Excel');
    if (salvo) toast('Excel salvo.');
  } catch (e) {
    toast('Erro ao gerar o Excel: ' + e.message, 'error');
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = '↓ Excel'; }
  }
};

window._gcRecebimentoOnGrupoChange = () => {
  _gcRecebimentoGrupo = document.getElementById('gc-rd-grupo')?.value || '';
  _gcRecebimentoSubbar();
  window._gcRecebimentoCarregar();
};

// Trocar de recorte (semana, quinzena ou mês) só muda quais colunas de dia
// são desenhadas — os dados do mês inteiro já estão em memória, não precisa
// buscar de novo.
window._gcRecebimentoOnJanelaChange = () => {
  _gcRecebimentoJanela = document.getElementById('gc-rd-janela')?.value || 'q1';
  const area = document.getElementById('gc-content-area');
  if (area) area.innerHTML = _renderRecebimentoTabela();
};

// Só muda a exibição das colunas de dia (bruta x equivalente) — não precisa
// buscar de novo no backend, o fator de conversão já está em _gcMateriaisCache.
window._gcRecebimentoOnUnidadeChange = () => {
  _gcRecebimentoUnidade = document.getElementById('gc-rd-unidade')?.value || 'eq';
  const area = document.getElementById('gc-content-area');
  if (area) area.innerHTML = _renderRecebimentoTabela();
};

// Print da tabela para mandar no WhatsApp — PDF VETORIAL.
//
// Respeita o que está na tela: filtro "Dias" (semana ou mês inteiro), mês/ano,
// filial, material, grupo e colunas ligadas. Em vez de fotografar a tela
// (html2canvas, como era até 11/2026 — PDF de alguns MB, texto que borrava no
// zoom), usa a função "imprimir em PDF" do WebView2 (print_pdf em
// src-tauri/src/lib.rs): texto e cores como VETOR, arquivo de poucas centenas
// de KB, nítido em qualquer zoom. O WhatsApp manda PDF sempre como documento,
// sem recomprimir.
//
// Como funciona: uma CÓPIA do relatório (#gc-rd-captura: cards + tabelas) vai
// para um contêiner próprio no fim do <body>, "esticada":
//   - sem position:sticky — as colunas congeladas só existem por causa da
//     rolagem; sem ela, o sticky empilharia essas colunas sobre as de dia;
//   - sem overflow/max-height, que cortariam a tabela na área visível.
// O contêiner fica fora da tela; na mídia de impressão (classe rd-imprimindo no
// <html>, ver styles.css) só ele aparece. A página do PDF sai do tamanho exato
// da cópia. A tela de verdade não é tocada — nem rolagem, nem estado.
//
// Limite de página do PDF: 200 pol (14.400 pt). Relatório maior encolhe por
// `escala`, mantendo a proporção — e continua vetorial.
const _GC_RD_PDF_MAX_POL = 199;

window._gcRecebimentoPrint = async (btn) => {
  if (!_gcRecebimentoCache.length && !_gcRecebimentoProj.length) {
    toast('Nada para imprimir no período filtrado', 'error');
    return;
  }
  if (!window.__TAURI__?.core) {
    toast('Print só funciona no app desktop (o navegador não grava arquivo em C:\\Temp)', 'error');
    return;
  }
  const alvo = document.getElementById('gc-rd-captura');
  if (!alvo) { toast('Nada para imprimir na tela', 'error'); return; }

  const rotuloOriginal = btn ? btn.innerHTML : '';
  if (btn) { btn.disabled = true; btn.innerHTML = 'Gerando...'; }

  const caixa = document.createElement('div');
  caixa.id = 'rd-impressao';
  try {
    const copia = alvo.cloneNode(true);
    // Sem ids duplicados: getElementById da tela continua achando o original.
    copia.removeAttribute('id');
    copia.querySelectorAll('[id]').forEach(el => el.removeAttribute('id'));
    copia.querySelectorAll('[style*="position:sticky"]').forEach(el => { el.style.position = 'static'; });
    copia.querySelectorAll('[style*="overflow"]').forEach(el => { el.style.overflow = 'visible'; });
    copia.querySelectorAll('[style*="max-height"]').forEach(el => { el.style.maxHeight = 'none'; });
    // Os cards são fit-content com max-width:100% para caber na janela; na
    // cópia vale a largura inteira da tabela.
    copia.style.width = 'max-content';
    copia.style.maxWidth = 'none';
    copia.querySelectorAll('.card').forEach(c => { c.style.maxWidth = 'none'; });
    caixa.appendChild(copia);
    document.body.appendChild(caixa);
    document.documentElement.classList.add('rd-imprimindo');
    // Dois quadros: a cópia precisa estar diagramada antes de medir.
    await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));

    // px CSS → polegadas (96 px/pol). A folga evita que um arredondamento
    // jogue a última linha numa segunda página.
    let largPol = Math.ceil(caixa.scrollWidth) / 96 + 0.05;
    let altPol  = Math.ceil(caixa.scrollHeight) / 96 + 0.1;
    const escala = Math.min(1, _GC_RD_PDF_MAX_POL / Math.max(largPol, altPol));
    largPol *= escala;
    altPol  *= escala;

    // Nome FIXO, sobrescrito a cada geração: o robô (Power Automate) que manda
    // o PDF no WhatsApp pega sempre o mesmo arquivo, no mesmo caminho.
    const nome = 'Recebimento_Diario.pdf';

    // Direto em C:\Temp\Recebimento_diario (criada se faltar), sem "Salvar
    // como" e sem abrir janela.
    const caminho = await window.__TAURI__.core.invoke('print_pdf', {
      nome, larguraPol: largPol, alturaPol: altPol, escala,
    });
    // A imagem é o próprio PDF rasterizado em alta resolução (03/12/2026):
    // os dois saem iguais. Se só a imagem falhar, o PDF continua valendo.
    if (btn) btn.innerHTML = 'Gerando imagem...';
    try {
      const img = await api.romaneios.zcp015RecebimentoImagem();
      toast(`Print salvo em C:\\Temp\\Recebimento_diario (substitui os anteriores): `
          + `PDF vetorial e imagem PNG de ${img.largura}×${img.altura} px (${img.dpi} dpi). `
          + `No WhatsApp, mande como documento.`);
    } catch (e) {
      toast(`PDF salvo em ${caminho}, mas a imagem não saiu: ${e?.message || e}`, 'error');
    }
  } catch (e) {
    // Arquivo aberto num leitor de PDF fica travado no Windows e não pode ser
    // sobrescrito — o motivo mais provável de falha agora que o nome é fixo.
    toast(`Erro ao gerar o PDF: ${e?.message || e}. Se o Recebimento_Diario.pdf `
        + `estiver aberto num leitor de PDF, feche-o e tente de novo.`, 'error');
  } finally {
    document.documentElement.classList.remove('rd-imprimindo');
    caixa.remove();
    if (btn) { btn.disabled = false; btn.innerHTML = rotuloOriginal; }
  }
};

// ── Resumo por filial para colar no WhatsApp ────────────────────────────────
// O irmão em texto do 📷 Print: quando basta um recado no grupo, não o painel
// inteiro. Consolidado por filial (sem material, sem fornecedor, sem total
// geral) e com o conteúdo DIRIGIDO PELAS COLUNAS SELECIONADAS — é literalmente
// a linha "Total Geral" de cada card, com os rótulos das colunas.

// Cabeçalho do resumo. A data do título é a do MÊS FILTRADO, não a de hoje: em
// setembro dá para estar revisando agosto, e "24/09" em cima de números de
// agosto vira erro de leitura do outro lado. Hoje entra só como o corte do MTD.
//
// A linha de Filtro só sai quando há filtro ativo: grupo e material somem num
// resumo por filial, e sem esse aviso alguém cola um recorte achando que é o
// total da operação.
function _gcResumoRecebimentoCtx(per) {
  const dd = (n) => String(n).padStart(2, '0');
  const mesAno = `${_GC_MESES[per.mes]}/${per.ano}`;
  const fase = per.ehFuturo ? 'futuro' : (per.ehMesCorrente ? 'corrente' : 'passado');
  const titulo = fase === 'corrente' ? `${mesAno} (ate ${dd(per.hoje.getDate())}/${dd(per.mes)})`
               : fase === 'passado'  ? `${mesAno} (mes fechado)`
               :                       `${mesAno} (mes futuro — so plano)`;

  // Em Und. Bruta cada material vem na unidade dele, e a soma da filial pode
  // misturar m³ com TON. A tabela já faz essa soma, mas lá dá pra ver os
  // materiais; no texto, não — então o texto declara a mistura.
  let subtitulo = 'Indicadores em Eq. Eucalipto';
  if (_gcRecebimentoUnidade !== 'eq') {
    const unidades = [...new Set([..._gcRecebimentoCache, ..._gcRecebimentoProj]
      .map(l => _gcMateriaisCache.find(m => m.codigo === l.material)?.unidade_medida)
      .filter(Boolean))].map(u => _gcUnidLabel(u));
    subtitulo = unidades.length <= 1
      ? `Indicadores em Und. Bruta (${unidades[0] || 'unid.'})`
      : `Indicadores em Und. Bruta (${unidades.join(' + ')} — soma de unidades diferentes)`;
  }

  const filtros = [];
  if (_gcRecebimentoGrupo) filtros.push(`grupo ${_gcRecebimentoGrupo}`);
  const mat = document.getElementById('gc-rd-material')?.value || '';
  if (mat) filtros.push(`material ${_gcMaterialLabel(mat)}`);
  const fil = document.getElementById('gc-rd-filial')?.value || '';
  if (fil) filtros.push(`filial ${_gcFilialLabelTexto(fil)}`);

  return { titulo, subtitulo, fase, filtro: filtros.join(' · ') };
}

// Monta o texto. PURA de propósito — só os argumentos, nada de DOM, de estado de
// módulo nem de Date: é o que permite conferir o formato por fora do app, já que
// o projeto não tem runner de JS (a suíte é Python).
//
// `cols` são as colunas fixas selecionadas, na ordem da tela; `itens` traz um
// objeto por filial com `rotulo`, os `vals` já formatados em texto puro e o
// `desvio` numérico (só para o semáforo).
function _gcResumoRecebimentoTexto(itens, cols, ctx) {
  const linhas = [`📊 *RECEBIMENTO DIARIO* — ${ctx.titulo}`, `_${ctx.subtitulo}_`];
  if (ctx.filtro) linhas.push(`_Filtro: ${ctx.filtro}_`);
  // O semáforo é o SINAL do desvio MTD: sem essa coluna à vista ele não tem
  // sobre o que falar, e um farol colorido do lado de números que não o
  // explicam confunde mais do que ajuda.
  const temDesvio = cols.some(c => c.k === 'desvio_mtd');
  for (const it of itens) {
    // O consolidado leva 📦 em vez de semáforo: quem lê varre a coluna de
    // emoji, e um ícone diferente diz "esta entrada não é uma filial, é a soma".
    const farol = it.total ? '📦'
                : !temDesvio ? '🏭'
                : (it.desvio === null ? '⚪' : (it.desvio < 0 ? '🔴' : '🟢'));
    // Colunas sem valor no período (MTD em mês futuro, plano ausente) saem da
    // mensagem em vez de virar uma fila de travessões.
    const partes = cols.map(c => [c.label, it.vals[c.k]])
                       .filter(([, v]) => v && v !== '—')
                       .map(([rot, v]) => `${rot}: ${v}`);
    linhas.push('', `${farol} *${it.rotulo}*`);
    if (!partes.length) { linhas.push('sem dados no periodo'); continue; }
    // Duas métricas por linha: uma por linha vira uma lista longa demais pro
    // celular, e tudo numa só quebra feio quando há muitas colunas ligadas.
    for (let i = 0; i < partes.length; i += 2) {
      linhas.push(partes.slice(i, i + 2).join(' · '));
    }
  }
  return linhas.join('\n');
}

let _gcCopiarResumoTimer = null;

// Lê o MESMO cache e os MESMOS totais da tabela (_gcTotaisFilial), então
// respeita grupo/material/filial/mês — que são filtros do backend, ver
// window._gcRecebimentoCarregar — e a unidade escolhida. NÃO respeita o filtro
// "Dias": o resumo é do mês, igual às colunas PLANO e REALIZADO.
window._gcRecebimentoCopiarResumo = async (btn) => {
  if (!_gcRecebimentoMes || !_gcRecebimentoAno) {
    return toast('Selecione um mês e ano específicos.', 'error');
  }
  if (!_gcRecebimentoCache.length && !_gcRecebimentoProj.length) {
    return toast('Nenhum recebimento nem projeção no período filtrado.', 'error');
  }
  // O grupo de DIAS fica de fora: são 28 a 31 colunas de valor diário, que não
  // cabem num consolidado por filial. As pendentes (S&OE/S&OP) também, porque
  // ainda não têm cálculo e sairiam como travessão.
  const cols = _GC_RD_COLS.filter(c => _gcRdCols[c.k] && !c.pendente);
  if (!cols.length) {
    return toast('Marque ao menos uma coluna para o resumo.', 'error');
  }

  const per = _gcPeriodoRd();
  const eq = _gcRecebimentoUnidade === 'eq';
  const porFilial = _gcAgruparRecebimento(_gcRecebimentoCache, _gcRecebimentoProj);

  // Uma entrada por filial a partir de `tot`, e o consolidado a partir da soma
  // dos mesmos `tot` — por isso `tot` viaja junto no item.
  const entrada = (rotulo, tot, extra = {}) => {
    const plano = eq ? tot.planoEq : tot.plano;
    const mtd   = eq ? tot.mtdEq   : tot.mtd;
    const planoMtd = per.diasNoMes ? plano * per.diasCorridos / per.diasNoMes : 0;
    return {
      rotulo, tot,
      vals: _gcValsTotalGeral(tot, per, eq, true),
      // null = não há base de comparação (mês futuro, sem plano): o farol
      // branco diz "não dá para julgar" em vez de mentir um verde.
      desvio: (!per.diasCorridos || !plano) ? null : mtd - planoMtd,
      ...extra,
    };
  };

  // Mesma chave de ordenação do render: a ordem do texto tem de bater com a
  // ordem dos cards na tela.
  const itens = [...porFilial.keys()]
    .sort((a, b) => _gcFilialLabel(a).localeCompare(_gcFilialLabel(b)))
    .map(filial => entrada(_gcFilialLabelTexto(filial), _gcTotaisFilial(porFilial.get(filial), per)));

  // Consolidado de todas as filiais — SÓ no texto copiado; a tabela na tela
  // continua sendo um card por filial, sem bloco de soma.
  //
  // Entra apenas com o filtro em "Todas as filiais" e mais de uma filial no
  // resultado: filtrada numa só, o consolidado repetiria a entrada anterior
  // palavra por palavra.
  const filtroFilial = document.getElementById('gc-rd-filial')?.value || '';
  if (!filtroFilial && itens.length > 1) {
    itens.push(entrada('TOTAL GERAL', _gcSomaFiliais(itens.map(it => it.tot)),
                       { total: true }));
  }

  const texto = _gcResumoRecebimentoTexto(itens, cols, _gcResumoRecebimentoCtx(per));
  if (btn) btn.disabled = true;
  try {
    const r = await copiarTexto(texto);
    if (!r.ok) {
      toast(`Não deu para copiar (${r.erro}) — clique na janela do app e tente de novo.`, 'error');
      return;
    }
    // porFilial.size, e não itens.length: o consolidado é uma entrada a mais na
    // mensagem, mas não é uma filial.
    const n = porFilial.size;
    toast(`Resumo de ${n} ${n > 1 ? 'filiais' : 'filial'} copiado — cole no WhatsApp.`);
    // O toast some em 3,2s e aparece longe do botão; a troca do rótulo é o
    // retorno que fica onde o olho está. Sem ele o usuário clica duas vezes.
    if (btn) {
      btn.textContent = '✅ Copiado!';
      clearTimeout(_gcCopiarResumoTimer);
      _gcCopiarResumoTimer = setTimeout(() => {
        if (btn) btn.textContent = '📋 Copiar resumo';
      }, 1800);
    }
  } finally {
    if (btn) btn.disabled = false;
  }
};

async function _gcRenderRecebimento() {
  const hoje = new Date();
  if (!_gcRecebimentoMes) _gcRecebimentoMes = String(hoje.getMonth() + 1);
  if (!_gcRecebimentoAno) _gcRecebimentoAno = String(hoje.getFullYear());
  // Resolve a janela padrão UMA vez, no estado: o subbar só é remontado ao
  // trocar de grupo, então deixar o padrão ser recalculado a cada render faria
  // o seletor dizer "Quinzena 2" enquanto a tabela desenha a 1ª (é o que
  // acontece ao trocar do mês corrente para um mês passado).
  if (!_gcRecebimentoJanela) _gcRecebimentoJanela = _gcJanelaAtual();
  _gcRecebimentoSubbar();
  await window._gcRecebimentoCarregar();
}

window._gcRecebimentoCarregar = async () => {
  _gcRecebimentoMes = document.getElementById('gc-rd-mes')?.value || _gcRecebimentoMes;
  _gcRecebimentoAno = document.getElementById('gc-rd-ano')?.value || _gcRecebimentoAno;
  const minhaRequisicao = ++_gcPeriodoRequestId;
  const area = document.getElementById('gc-content-area');
  if (area) area.innerHTML = '<div class="loading">Carregando...</div>';
  try {
    const params = {
      periodo: _gcRecebimentoMes, exercicio: _gcRecebimentoAno,
      grupo: _gcRecebimentoGrupo,
      material: document.getElementById('gc-rd-material')?.value || '',
      filial: document.getElementById('gc-rd-filial')?.value || '',
    };
    const data = await api.romaneios.zcp015RecebimentoDiario(params);
    // Filtro trocado de novo enquanto esperava — descarta resposta desatualizada
    // (mesmo padrão de _gcPeriodoRequestId em _gcCarregarBonificacaoPeriodo).
    if (minhaRequisicao !== _gcPeriodoRequestId) return;
    _gcRecebimentoCache = data?.linhas || [];
    _gcRecebimentoProj  = data?.projecao || [];
    if (area) area.innerHTML = _renderRecebimentoTabela();
  } catch (e) {
    if (area) area.innerHTML = `<div class="empty-state text-muted">Erro: ${e.message}</div>`;
  }
};

// Agrupa as linhas flat em Filial > Material > (Fornecedor+Fazenda+SemCadastro)
// -> {dias: {dia: volume}, proj} (mesmo padrão de Map aninhado de
// _renderBonificacaoPedidos).
// Fornecedor e fazenda formam uma chave composta porque o mesmo fornecedor
// pode entregar de fazendas diferentes (pedidos diferentes) — cada combinação
// vira sua própria linha, daí a fazenda entrar no rótulo (ver
// _renderRecebimentoTabela). sem_cadastro também entra na chave: um pedido
// cadastrado com fazenda em branco cairia na mesma fazenda='' de um pedido
// sem cadastro nenhum, misturando os dois na mesma linha sem isso.
//
// A projeção entra na MESMA chave, sempre com sem_cadastro=0 (projeção só
// existe onde há PedidoFilho cadastrado — sem cadastro não há de onde vir).
// Fornecedor projetado que não entregou nada no mês NÃO tem linha em `linhas`,
// então o nó é criado aqui com `dias` vazio: é justamente o caso que ficava
// invisível antes desta coluna existir.
function _gcAgruparRecebimento(linhas, projecao) {
  const porFilial = new Map();
  const no = (filial, material, chaveForn, fornecedor, fazenda, semCadastro) => {
    if (!porFilial.has(filial)) porFilial.set(filial, new Map());
    const porMaterial = porFilial.get(filial);
    if (!porMaterial.has(material)) porMaterial.set(material, new Map());
    const porFornecedor = porMaterial.get(material);
    if (!porFornecedor.has(chaveForn)) {
      porFornecedor.set(chaveForn, { fornecedor, fazenda, semCadastro, dias: {}, proj: 0, fech: null });
    }
    return porFornecedor.get(chaveForn);
  };
  for (const r of linhas) {
    const alvo = no(r.filial || '', r.material,
                    `${r.fornecedor}|${r.fazenda || ''}|${r.sem_cadastro ? 1 : 0}`,
                    r.fornecedor, r.fazenda || '', !!r.sem_cadastro);
    alvo.dias[r.dia] = (alvo.dias[r.dia] || 0) + r.volume;
  }
  for (const r of (projecao || [])) {
    const alvo = no(r.filial || '', r.material,
                    `${r.fornecedor}|${r.fazenda || ''}|0`,
                    r.fornecedor, r.fazenda || '', false);
    alvo.proj += r.volume || 0;
    if (r.fechamento != null) alvo.fech = (alvo.fech || 0) + r.fechamento;
  }
  return porFilial;
}

function _gcMaterialLabel(codigo) {
  const m = _gcMateriaisCache.find(x => x.codigo === codigo);
  return (m && (m.label || m.descricao)) || codigo || '—';
}

// Volume "bruto" (unidade original do material) sempre multiplica pelo
// fator pra virar equivalente Eucalipto — mesma regra de
// core/views/export_projecoes.py (_vexib): direção do fator é só pra custo
// unitário, volume sempre multiplica.
function _gcMaterialFator(codigo) {
  const m = _gcMateriaisCache.find(x => x.codigo === codigo);
  return (m && m.fator_conversao) || 1;
}

// Fundo verde levemente transparente, proporcional ao valor em relação ao
// maior valor de célula de fornecedor da filial (heatmap) — só nas linhas de
// fornecedor; linhas de material/total já têm cor própria de nível.
function _gcRecebimentoHeat(valor, max) {
  if (!valor || !max) return '';
  const alpha = 0.06 + 0.34 * Math.min(1, valor / max);
  return `background:rgba(22,163,74,${alpha.toFixed(3)})`;
}

// ── Números do Recebimento diário, fora do render ───────────────────────────
// Estes quatro helpers eram locais a _renderRecebimentoTabela. Subiram porque o
// resumo copiado para o WhatsApp (window._gcRecebimentoCopiarResumo) mostra
// EXATAMENTE os mesmos números da linha "Total Geral" de cada card: dois
// cálculos separados divergiriam no primeiro ajuste de regra, e em silêncio —
// ninguém confere print contra texto colado. Mesma regra que
// core/views/relatorio_fornecedor.py defende para o relatório do fornecedor.

// DIAS CORRIDOS do mês exibido — a base de todo o bloco MTD/Ritmo.
// Decide pelo calendário, não pelo dado: mês passado conta o mês inteiro,
// mês futuro conta zero, e o mês corrente conta até hoje. Usar "o último dia
// com recebimento" faria o ritmo subir sozinho num fim de semana sem entrega.
//
// Independe da JANELA (semana/quinzena/mês): estas colunas falam do mês,
// igual a PLANO e REALIZADO ao lado — trocar de semana não pode mexer
// nelas.
function _gcPeriodoRd() {
  const mes = Number(_gcRecebimentoMes), ano = Number(_gcRecebimentoAno);
  const diasNoMes = new Date(ano, mes, 0).getDate();
  const diasMes = Array.from({ length: diasNoMes }, (_, i) => i + 1);
  const hoje = new Date();
  const ehMesCorrente = hoje.getFullYear() === ano && (hoje.getMonth() + 1) === mes;
  const ehFuturo = ano > hoje.getFullYear()
                || (ano === hoje.getFullYear() && mes > hoje.getMonth() + 1);
  const diasCorridos = ehFuturo ? 0 : (ehMesCorrente ? hoje.getDate() : diasNoMes);
  return {
    mes, ano, hoje, diasNoMes, diasMes, ehMesCorrente, ehFuturo, diasCorridos,
    diasRestantes: diasNoMes - diasCorridos,
    diasAteHoje:   diasMes.filter(d => d <= diasCorridos),
  };
}

// Volume por dia com 1 casa: ritmo é média diária e arredondar para inteiro
// esconde a diferença entre 0,4 e 1,4 mil/dia em filial pequena.
function _gcFmtRitmoSemCor(n) {
  return (Number(n) || 0).toLocaleString('pt-BR', { minimumFractionDigits: 1, maximumFractionDigits: 1 });
}
function _gcFmtRitmo(n) {
  const txt = _gcFmtRitmoSemCor(n);
  return (n || 0) < 0 ? `<span style="color:var(--red);font-weight:600">${txt}</span>` : txt;
}

// MAPE da filial: |plano até hoje − realizado até hoje| ÷ plano até hoje.
//
// SEM SINAL (pedido do usuário, 09/10/2026): é o TAMANHO do erro, não a
// direção. Entregar 10% a mais e 10% a menos erram o plano igual, e é isso que
// a métrica mede. Com isso ela também fica mais perto do MAPE do livro, que é
// erro absoluto — a diferença que resta é o livro usar MÉDIA de VÁRIOS
// períodos e o realizado no denominador, não o plano.
//
// A DIREÇÃO não se perde: quem a carrega é o Desvio até Hoje, ao lado, que tem
// sinal. E a COR aqui segue o desvio — vermelho quando ficou abaixo do plano,
// verde quando passou —, então um "2,8%" verde lê-se "errou 2,8%, para cima".
// Sem isso, todo valor seria vermelho e a cor não diria nada.
//
// Sem plano até hoje não há percentual: devolve null, que vira "—". Dividir
// por zero daria Infinity, e um "∞%" num card é pior que um travessão honesto.
function _gcMape(planoMtd, realMtd) {
  return planoMtd ? Math.abs(planoMtd - realMtd) / planoMtd : null;
}

// `abaixo`: ficou abaixo do plano. É quem decide a cor, já que o valor em si
// não tem mais sinal.
function _gcFmtMape(v, semCor = false, abaixo = false) {
  if (v === null || v === undefined) return '—';
  const txt = (v * 100).toLocaleString('pt-BR',
    { minimumFractionDigits: 1, maximumFractionDigits: 1 }) + '%';
  return (!semCor && abaixo) ? `<span style="color:var(--red);font-weight:600">${txt}</span>` : txt;
}

// Os indicadores de uma linha, a partir do plano e do realizado MTD já
// NA UNIDADE EXIBIDA (bruta ou eq. — a conversão é de quem chama, porque o
// fator é por material e a linha de Total Geral soma materiais diferentes).
//
// `semCor`: a linha de Total Geral é desenhada sobre a cor da filial (verde,
// azul, laranja — ver _GC_RD_COR_FILIAL), e o vermelho de um desvio negativo
// em cima desse fundo é ilegível. Lá o sinal "-" já basta para distinguir, que
// é o mesmo motivo de ele ser explícito logo abaixo. O resumo em texto usa o
// mesmo caminho, porque lá <span> nenhum pode aparecer.
// `projDigitada`: a "Projeção de fechamento" digitada na Projeção de Compra
// (04/12/2026) — na linha, a dela; num total, a soma das linhas digitadas.
// null/undefined = nada digitado: a coluna mostra "—" (não há mais conta).
function _gcIndicadores(plano, realMtd, per, semCor = false, projDigitada = null) {
  const fmtVol   = semCor ? _gcFmtVolIntSemCor : _gcFmtVolInt;
  const fmtRitmo = semCor ? _gcFmtRitmoSemCor  : _gcFmtRitmo;
  const { diasNoMes, diasCorridos, diasRestantes } = per;
  const planoMtd = diasNoMes ? plano * diasCorridos / diasNoMes : 0;
  const desvio   = realMtd - planoMtd;
  const falta    = plano - realMtd;
  return {
    plano_mtd:   diasCorridos && planoMtd ? fmtVol(planoMtd) : '—',
    // Sinal explícito: sem ele "1.200" e "-1.200" só se distinguem pela cor,
    // e o print desta tela circula no WhatsApp em escala de cinza.
    desvio_mtd:  diasCorridos && (planoMtd || realMtd)
                   ? (desvio > 0 ? '+' : '') + fmtVol(desvio) : '—',
    ritmo_atual: diasCorridos ? fmtRitmo(realMtd / diasCorridos) : '—',
    ritmo_plano: diasNoMes && plano ? fmtRitmo(plano / diasNoMes) : '—',
    // Mês encerrado não tem "necessário"; plano já batido mostra 0 em vez de
    // um número negativo, que não se lê como ritmo.
    // SÓ a projeção DIGITADA (Projeção de Compra → "Projeção de fechamento").
    // Até 04/12/2026 era a conta (plano − plano até hoje + realizado); com a
    // conta misturada à digitação, o total não batia com o que foi digitado.
    projecao:    projDigitada != null ? fmtVol(projDigitada) : '—',
    // Sinal explícito, como no desvio: o print vai para o WhatsApp e lá "1.200"
    // e "-1.200" só se distinguiriam pela cor.
    // Projeção digitada − plano do mês. Sem projeção digitada, "—".
    // Menos de meia unidade é arredondamento: "0", não "-0".
    dif_mes:     projDigitada == null ? '—'
                 : Math.abs(projDigitada - plano) < 0.5 ? fmtVol(0)
                 : (projDigitada - plano > 0 ? '+' : '') + fmtVol(projDigitada - plano),
    ritmo_nec:   diasRestantes <= 0 ? '—'
                 : (!plano ? '—' : fmtRitmo(Math.max(0, falta) / diasRestantes)),
    // Sai do MESMO planoMtd e do MESMO realMtd do desvio acima: calcular por
    // fora deixaria o MAPE e o Desvio contando histórias diferentes do mesmo
    // mês. Não há mais COLUNA de MAPE (saiu em 13/10/2026), mas o card do topo
    // lê esta chave — por isso ela fica.
    mape:        diasCorridos
                 ? _gcFmtMape(_gcMape(planoMtd, realMtd), semCor, desvio < 0) : '—',
  };
}

// Totais do MÊS de uma filial, nas duas unidades — os mesmos seis números da
// linha "Total Geral". `eq` soma material a material porque o fator de conversão
// é POR material; somar bruto e multiplicar no fim daria outro número. `mtd` usa
// só os dias até hoje: em mês fechado dá o mês inteiro, em mês futuro dá zero.
function _gcTotaisFilial(porMaterial, per) {
  const t = { plano: 0, planoEq: 0, real: 0, realEq: 0, mtd: 0, mtdEq: 0,
              fechSoma: 0, fechSomaEq: 0, fechLinhas: 0 };
  for (const [material, porFornecedor] of porMaterial) {
    const fator = _gcMaterialFator(material);
    for (const g of porFornecedor.values()) {
      const real = per.diasMes.reduce((s, d) => s + (g.dias[d] || 0), 0);
      const mtd  = per.diasAteHoje.reduce((s, d) => s + (g.dias[d] || 0), 0);
      const proj = g.proj || 0;
      t.plano += proj; t.planoEq += proj * fator;
      t.real  += real; t.realEq  += real * fator;
      t.mtd   += mtd;  t.mtdEq   += mtd  * fator;
      // Projeção de fechamento digitada: soma só as linhas que têm.
      if (g.fech != null) {
        t.fechSoma += g.fech; t.fechSomaEq += g.fech * fator; t.fechLinhas += 1;
      }
    }
  }
  return t;
}

// Soma dos totais de TODAS as filiais do recorte. Existia inline dentro do
// resumo copiado; subiu para os cards do topo usarem exatamente a mesma conta
// — card e texto colado divergindo é o que ninguém confere.
function _gcSomaFiliais(totais) {
  return totais.reduce((acc, t) => {
    for (const k of Object.keys(acc)) acc[k] += t[k];
    return acc;
  }, { plano: 0, planoEq: 0, real: 0, realEq: 0, mtd: 0, mtdEq: 0,
       fechSoma: 0, fechSomaEq: 0, fechLinhas: 0 });
}

// Projeção de um total: a soma das linhas com projeção digitada; nenhuma, null.
function _gcProjDigitada(soma, linhas) {
  return linhas ? soma : null;
}

// Cards totalizadores do topo da aba: o consolidado de todas as filiais do
// filtro, SEMPRE em equivalente eucalipto.
//
// Sempre em equivalente, mesmo com a tabela em unidade bruta: aqui se somam
// filiais E materiais diferentes, e somar tonelada com m³ daria um número que
// não significa nada. Na tabela a unidade bruta é legítima porque cada linha
// é de um material só. Por isso os dois primeiros cards dizem "Eq. Eucalipto"
// no rótulo e os demais herdam a mesma base.
// `porFilial` com uma filial só = os cards DAQUELA filial (vão dentro do card
// da tabela dela, ver _renderRecebimentoTabela); com várias, o consolidado do
// topo. `legenda` diz qual dos dois é.
function _renderCardsRecebimento(porFilial, per,
                                 legenda = 'Consolidado de todas as filiais do filtro') {
  const tot = _gcSomaFiliais(
    [...porFilial.values()].map(pm => _gcTotaisFilial(pm, per)));

  // Texto puro (semCor): a cor de cada card vem do `metric`, não de um <span>
  // dentro do valor.
  const ind = _gcIndicadores(tot.planoEq, tot.mtdEq, per, true, _gcProjDigitada(tot.fechSomaEq, tot.fechLinhas));

  // Os mesmos números, crus, só para decidir a COR — refazer a conta aqui é
  // de propósito barato e fica ao lado da fonte: ind.* já saiu formatado.
  const planoMtd = per.diasNoMes ? tot.planoEq * per.diasCorridos / per.diasNoMes : 0;
  const desvio   = tot.mtdEq - planoMtd;
  const mape     = _gcMape(planoMtd, tot.mtdEq);

  const corDesvio = !per.diasCorridos || !tot.planoEq ? 'var(--text2)'
                  : (desvio < 0 ? 'var(--red)' : 'var(--green)');
  // Sem projeção digitada, Dif Mês É o desvio (ver _gcIndicadores) e a cor é a
  // mesma; com projeção digitada, a cor sai dela − o plano.
  const projDig = _gcProjDigitada(tot.fechSomaEq, tot.fechLinhas);
  const corDif    = projDig == null ? 'var(--text2)'
                  : (projDig - tot.planoEq < 0 ? 'var(--red)' : 'var(--green)');
  // O MAPE não tem mais sinal, então a cor sai do DESVIO: vermelho se ficou
  // abaixo do plano, verde se passou (ver _gcMape).
  const corMape   = mape === null ? 'var(--text2)'
                  : (desvio < 0 ? 'var(--red)' : 'var(--green)');

  // Cada card é a versão consolidada de UMA coluna, e só aparece quando a
  // coluna está ligada (pedido do usuário, 08/10/2026): o seletor de colunas
  // passa a ser o controle único do que a aba mostra, em vez de existirem dois
  // lugares dizendo coisas diferentes sobre o mesmo indicador.
  //
  // EXCEÇÃO: o MAPE perdeu a coluna em 13/10/2026 e ficou só como card — por
  // isso entra com chave `null`, que o filtro abaixo deixa passar sempre. É a
  // única métrica da faixa sem coluna correspondente.
  //
  // `plano_und` e `real_und` não têm card de propósito: o consolidado soma
  // filiais E materiais, e em unidade bruta isso somaria tonelada com m³.
  const cards = [
    ['plano_eq',    'Plano do Mês',              _gcFmtVolIntSemCor(tot.planoEq), 'var(--blue)'],
    ['real_eq',     'Realizado do Mês',          _gcFmtVolIntSemCor(tot.realEq),  'var(--green)'],
    ['plano_mtd',   'Plano até Hoje',            ind.plano_mtd,   'var(--text)'],
    ['desvio_mtd',  'Desvio até Hoje',           ind.desvio_mtd,  corDesvio],
    ['projecao',    'Projeção de Fechamento',    ind.projecao,    'var(--blue)'],
    ['dif_mes',     'Desvio Projetado',          ind.dif_mes,     corDif],
    ['ritmo_atual', 'Ritmo Realizado (m³/dia)',  ind.ritmo_atual, 'var(--text)'],
    ['ritmo_plano', 'Ritmo do Plano (m³/dia)',   ind.ritmo_plano, 'var(--text2)'],
    ['ritmo_nec',   'Ritmo Necessário (m³/dia)', ind.ritmo_nec,   'var(--amber)'],
    [null,          'MAPE da filial',            ind.mape,        corMape],
  ].filter(([k]) => k === null || _gcRdCols[k]);

  // Todas as colunas desligadas: nem a faixa nem a legenda órfã.
  if (!cards.length) return '';

  // A unidade vive na legenda, e não no rótulo de cada card: os dez diriam
  // "Eq. Eucalipto" para dizer a mesma coisa.
  return `
    <div style="font-size:10px;color:var(--text3);margin-bottom:4px">
      ${legenda} · Eq. Eucalipto
    </div>
    <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));
                gap:10px;margin:0 0 14px">
      ${cards.map(([, rotulo, valor, cor]) => metric(rotulo, valor, cor)).join('')}
    </div>`;
}

// O objeto chaveado por _GC_RD_COLS[].k da linha "Total Geral" de uma filial.
// `texto = true` devolve tudo em texto puro (nenhum <span>), que é o que o
// resumo do WhatsApp precisa. É esta função que faz tela e texto não divergirem.
function _gcValsTotalGeral(tot, per, eq, texto = false) {
  const fmtVol = texto ? _gcFmtVolIntSemCor : _gcFmtVolInt;
  return {
    plano_und: tot.plano   ? fmtVol(tot.plano)   : '—',
    plano_eq:  tot.planoEq ? fmtVol(tot.planoEq) : '—',
    real_und:  fmtVol(tot.real),
    real_eq:   fmtVol(tot.realEq),
    // semCor sempre: na tela o fundo é a cor da filial, no texto não pode HTML.
    ..._gcIndicadores(eq ? tot.planoEq : tot.plano, eq ? tot.mtdEq : tot.mtd, per, true,
                      _gcProjDigitada(eq ? tot.fechSomaEq : tot.fechSoma, tot.fechLinhas)),
  };
}

function _renderRecebimentoTabela() {
  if (!_gcRecebimentoMes || !_gcRecebimentoAno) {
    return `<div class="empty-state text-muted">Selecione um mês e ano específicos para ver o recebimento diário.</div>`;
  }
  // Projeção sozinha já é motivo para desenhar: mês com projeção e zero
  // recebimento é exatamente o que a coluna nova existe para mostrar.
  if (!_gcRecebimentoCache.length && !_gcRecebimentoProj.length) {
    return `<div class="empty-state text-muted">Nenhum recebimento nem projeção no período filtrado.</div>`;
  }
  const per = _gcPeriodoRd();
  const { diasNoMes, diasMes, diasCorridos, diasAteHoje } = per;
  // Só os dias da janela (semana ou mês inteiro, ver _gcJanelaDias). As
  // colunas PLANO/REALIZADO TOTAL NÃO seguem a janela: somam o mês, por
  // isso os totais são calculados a partir de `dias` só nas células de dia e
  // dos acumuladores mensais nas colunas congeladas (ver abaixo).
  const dias = _gcJanelaDias(diasNoMes);

  const porFilial = _gcAgruparRecebimento(_gcRecebimentoCache, _gcRecebimentoProj);
  const filiais = [...porFilial.keys()].sort((a, b) => _gcFilialLabel(a).localeCompare(_gcFilialLabel(b)));
  const unidadeEq = _gcRecebimentoUnidade === 'eq';

  const COLS_FIX = _GC_RD_COLS.filter(c => _gcRdCols[c.k]);

  // Offsets do position:sticky, recalculados a cada render porque dependem de
  // QUAIS colunas estão visíveis. A borda direita do bloco congelado fica
  // sempre na última coluna visível — no rótulo, se todas forem ocultadas.
  const lefts = COLS_FIX.map((_, i) => _GC_RD_LARGURA_LABEL + i * _GC_RD_LARGURA_TOTAL);
  const sticky       = (left, fundo) => `position:sticky;left:${left}px;background:${fundo};z-index:1`;
  const stickyBorda  = (left, fundo) => `${sticky(left, fundo)};border-right:2px solid var(--border)`;
  const ultimaFix    = COLS_FIX.length - 1;
  const estiloFix    = (i, fundo) => (i === ultimaFix ? stickyBorda : sticky)(lefts[i], fundo);
  const rotuloSticky = (fundo) => (COLS_FIX.length ? sticky : stickyBorda)(0, fundo);

  // Células congeladas de uma linha. `vals` é chaveado por COLS_FIX[].k; o que
  // não vier preenchido (as colunas pendentes) sai como "—".
  const celsFix = (vals, estilo, fundo, prefixo = '', atenuar = false) =>
    COLS_FIX.map((c, i) => {
      const cor = c.pendente ? ';color:var(--text3)'
                : (atenuar && c.dim) ? ';color:var(--text2)' : '';
      const t = c.pendente ? ' title="Coluna ainda sem cálculo"' : '';
      return `<td style="${prefixo}${estilo};${estiloFix(i, fundo)}${cor}"${t}>${vals[c.k] ?? '—'}</td>`;
    }).join('');

  const diasVis = _gcRdCols.dias ? dias : [];

  // Fonte: a tabela inteira em _GC_RD_FONTE. A hierarquia vem do PESO e do
  // FUNDO, não do tamanho: agregado é 600/700 sobre a cor da filial ou --bg2,
  // fornecedor é peso normal sobre --bg.
  const f       = `font-size:${_GC_RD_FONTE}px`;
  const th      = `padding:6px 6px;font-weight:600;${f};color:var(--text2);white-space:nowrap;border-bottom:1px solid var(--border);text-align:right`;
  const thLabel = `padding:6px 6px;font-weight:700;${f};color:var(--text);white-space:nowrap;border-bottom:1px solid var(--border);text-align:left`;
  const td      = `padding:4px 6px;text-align:right;${f};white-space:nowrap`;
  const tdLabel = `padding:4px 6px;${f};white-space:nowrap`;

  // Hierarquia de fundo em 3 níveis: cabeçalho e Total Geral na COR DA FILIAL
  // (ver _GC_RD_COR_FILIAL, resolvida por bloco lá embaixo), linha de Material
  // no cinza --bg2, fornecedor no fundo do card --bg. Só os dois primeiros
  // mudam de filial para filial; estes dois valem para a tabela inteira.
  const thMat      = `${th};color:var(--text)`;
  const thLabelMat = `${thLabel};color:var(--text)`;

  const colgroup = `
    <colgroup>
      <col style="width:${_GC_RD_LARGURA_LABEL}px">
      ${COLS_FIX.map(() => `<col style="width:${_GC_RD_LARGURA_TOTAL}px">`).join('')}
      ${diasVis.map(() => `<col style="width:${_GC_RD_LARGURA_DIA}px">`).join('')}
    </colgroup>`;

  // Barra de colunas, igual à de Gestão de Custos (analises.js::_fcBtn).
  const barraCols = `
    <div style="display:flex;gap:5px;flex-wrap:wrap;align-items:center;margin-bottom:10px">
      <span style="font-size:11px;color:var(--text3);margin-right:2px">Colunas:</span>
      ${_GC_RD_BOTOES.map(g => {
        const on = _gcRdCols[g.k];
        return `<button data-rdg="${g.k}" data-readonly-ok onclick="window._gcToggleRdCol('${g.k}')"
          style="font-size:11px;padding:2px 9px;height:22px;cursor:pointer;border-radius:var(--radius);
                 border:1px solid ${on ? 'var(--blue)' : 'var(--border2)'};
                 background:${on ? 'var(--blue)' : 'var(--bg2)'};
                 color:${on ? '#fff' : 'var(--text2)'}">${g.label}</button>`;
      }).join('')}
    </div>`;

  const blocos = filiais.map(filial => {
    // Cor desta filial e a cor de texto que passa contraste sobre ela — ver
    // _gcCorTextoSobre. Medido: branco sobre 1001 dá 5,5:1, sobre 2003 9,1:1
    // e sobre 2005 4,5:1; já o amarelo de 1002 dá 1,64:1 com branco e 7,5:1
    // com o escuro, e é por isso que a cor do texto é calculada.
    const corFilial  = _GC_RD_COR_FILIAL[filial] || _GC_RD_COR_FILIAL_PADRAO;
    const corTexto   = _gcCorTextoSobre(corFilial);
    const thFil      = `${th};color:${corTexto}`;
    const thLabelFil = `${thLabel};color:${corTexto}`;

    const porMaterial = porFilial.get(filial);
    const materiais = [...porMaterial.keys()].sort((a, b) => _gcMaterialLabel(a).localeCompare(_gcMaterialLabel(b)));

    // Primeira passada: monta os valores por fornecedor/material (já no
    // formato exibido — bruta ou eq, conforme o filtro) e descobre o maior
    // valor de célula de fornecedor da filial, pra escalar o heatmap.
    let maxCelula = 0;
    const materiaisCalc = materiais.map(material => {
      const porFornecedor = porMaterial.get(material);
      const fator = _gcMaterialFator(material);
      const fornecedoresCalc = [...porFornecedor.values()]
        .sort((a, b) => a.fornecedor.localeCompare(b.fornecedor))
        .map(grupo => {
          // `porDia` é só o que a JANELA desenha; `totalBruta` soma o MÊS
          // inteiro (diasMes) — trocar de semana não pode mexer no total.
          const porDia = dias.map(d => grupo.dias[d] || 0);
          porDia.forEach(v => {
            const exibido = unidadeEq ? v * fator : v;
            if (exibido > maxCelula) maxCelula = exibido;
          });
          return {
            fornecedor: grupo.fornecedor, fazenda: grupo.fazenda,
            semCadastro: grupo.semCadastro, porDia,
            totalBruta: diasMes.reduce((s, d) => s + (grupo.dias[d] || 0), 0),
            // Só até o dia corrente — é o que se compara com o Plano MTD.
            // Em mês passado dá o mesmo que totalBruta (diasAteHoje é o mês
            // inteiro); em mês futuro dá zero.
            totalMtd: diasAteHoje.reduce((s, d) => s + (grupo.dias[d] || 0), 0),
            // Projeção do mês desta linha. NÃO entra no maxCelula do heatmap
            // acima: é um total mensal e achataria a escala das células de dia.
            proj: grupo.proj || 0,
            fech: grupo.fech,
          };
        });
      const totalDiaMaterial = dias.map((_, i) => fornecedoresCalc.reduce((s, f) => s + f.porDia[i], 0));
      return {
        material, fator, fornecedoresCalc, totalDiaMaterial,
        // Mensal: soma o total de cada fornecedor (que já é do mês), nunca as
        // células visíveis.
        totalBrutaMaterial: fornecedoresCalc.reduce((s, f) => s + f.totalBruta, 0),
        totalMtdMaterial:   fornecedoresCalc.reduce((s, f) => s + f.totalMtd, 0),
        projMaterial: fornecedoresCalc.reduce((s, f) => s + f.proj, 0),
        // Soma das linhas com projeção digitada (ver _gcProjDigitada).
        fechSomaMaterial: fornecedoresCalc.reduce((s, f) => s + (f.fech != null ? f.fech : 0), 0),
        fechLinhasMaterial: fornecedoresCalc.filter(f => f.fech != null).length,
      };
    });

    const totalDiaGeralBruta = dias.map((_, i) => materiaisCalc.reduce((s, m) => s + m.totalDiaMaterial[i], 0));
    // Os seis totais do mês saem de _gcTotaisFilial, e não de materiaisCalc: é a
    // MESMA função que o resumo copiado para o WhatsApp usa. Aqui ficam só os
    // valores de JANELA (célula de dia), que são preocupação exclusiva da tabela.
    const totGeral = _gcTotaisFilial(porMaterial, per);
    const celulaGeral = (i) => unidadeEq
      ? materiaisCalc.reduce((s, m) => s + m.totalDiaMaterial[i] * m.fator, 0)
      : totalDiaGeralBruta[i];

    // Linha de Total Geral — pedida no topo E no fim da tabela (mesmo conteúdo).
    const linhaTotalGeral = (bordaTopo) => {
      const bt = bordaTopo ? 'border-top:2px solid var(--border);' : '';
      return `
      <tr style="background:${corFilial};font-weight:700">
        <td style="${bt}${thLabelFil};${rotuloSticky(corFilial)}">Total Geral</td>
        ${celsFix(_gcValsTotalGeral(totGeral, per, unidadeEq), thFil, corFilial, bt)}
        ${diasVis.map((d, i) => `<td style="${bt}${thFil};font-weight:700">${celulaGeral(i) ? _gcFmtVolInt(celulaGeral(i)) : '—'}</td>`).join('')}
      </tr>`;
    };

    const linhasMaterial = materiaisCalc.map(({ material, fator, fornecedoresCalc, totalDiaMaterial, totalBrutaMaterial, totalMtdMaterial, projMaterial, fechSomaMaterial, fechLinhasMaterial }) => {
      const linhasFornecedor = fornecedoresCalc.map(({ fornecedor, fazenda, semCadastro, porDia, totalBruta, totalMtd, proj, fech }) => {
        // Nome do fornecedor em destaque (var(--text), texto principal) —
        // fazenda como qualificador secundário (var(--text2), mais apagado).
        const rotulo = `<span style="color:var(--text);font-weight:500">${esc(fornecedor)}</span>`
          + (fazenda ? ` <span style="color:var(--text2)">/ ${esc(fazenda)}</span>` : '');
        // Pedido do ZCP015 sem PedidoFilho cadastrado em Contratos (ver
        // core/views/romaneios.py::zcp015_recebimento_diario) — sinaliza a
        // linha pro usuário ir cadastrar o pedido/contrato faltante.
        const aviso = semCadastro
          ? ` <span class="badge" style="background:var(--red-light);color:var(--badge-red-text);border:0.5px solid var(--red);font-size:9px" title="Pedido na ZCP015 sem contrato/pedido cadastrado em Gestão de Contratos">sem cadastro</span>`
          : '';
        const fundo = semCadastro ? 'var(--red-light)' : 'var(--bg)';
        const celulasDia = (_gcRdCols.dias ? porDia : []).map(v => {
          const exibido = unidadeEq ? v * fator : v;
          return `<td style="${td};${_gcRecebimentoHeat(exibido, maxCelula)}">${exibido ? _gcFmtVolInt(exibido) : '—'}</td>`;
        }).join('');
        return `
        <tr${semCadastro ? ` style="background:${fundo}"` : ''}>
          <td style="${tdLabel};${rotuloSticky(fundo)};padding-left:24px">${rotulo}${aviso}</td>
          ${celsFix({
            plano_und: proj ? _gcFmtVolInt(proj) : '—',
            plano_eq:  proj ? _gcFmtVolInt(proj * fator) : '—',
            real_und:  totalBruta ? _gcFmtVolInt(totalBruta) : '—',
            real_eq:   totalBruta ? _gcFmtVolInt(totalBruta * fator) : '—',
            ..._gcIndicadores(unidadeEq ? proj * fator : proj,
                              unidadeEq ? totalMtd * fator : totalMtd, per, false,
                              fech == null ? null : (unidadeEq ? fech * fator : fech)),
          }, td, fundo, '', true)}
          ${celulasDia}
        </tr>`;
      }).join('');

      const celulasDiaMaterial = diasVis.map((d, i) => {
        const exibido = unidadeEq ? totalDiaMaterial[i] * fator : totalDiaMaterial[i];
        return `<td style="${thMat};font-weight:700">${exibido ? _gcFmtVolInt(exibido) : '—'}</td>`;
      }).join('');

      return `
      <tr style="background:var(--bg2)">
        <td style="${thLabelMat};${rotuloSticky('var(--bg2)')}">${esc(_gcMaterialLabel(material))}</td>
        ${celsFix({
          plano_und: projMaterial ? _gcFmtVolInt(projMaterial) : '—',
          plano_eq:  projMaterial ? _gcFmtVolInt(projMaterial * fator) : '—',
          real_und:  _gcFmtVolInt(totalBrutaMaterial),
          real_eq:   _gcFmtVolInt(totalBrutaMaterial * fator),
          ..._gcIndicadores(unidadeEq ? projMaterial * fator : projMaterial,
                            unidadeEq ? totalMtdMaterial * fator : totalMtdMaterial, per, false,
                            _gcProjDigitada(unidadeEq ? fechSomaMaterial * fator : fechSomaMaterial,
                                            fechLinhasMaterial)),
        }, thMat, 'var(--bg2)')}
        ${celulasDiaMaterial}
      </tr>
      ${linhasFornecedor}`;
    }).join('');

    // Largura EXPLÍCITA = soma das colunas visíveis. Sem ela vale o
    // `table { width:100% }` do styles.css, e o table-layout:fixed ESTICA as
    // colunas até a largura do card: ocultar colunas (ou ver só a semana) não
    // estreitava nada. O card abraça a tabela (fit-content) e só rola quando
    // ela passa da tela; o print mede o card, então também sai mais estreito.
    // Com mais de uma filial na tela, cada uma traz os PRÓPRIOS cards acima da
    // tabela — só o consolidado do topo não diz como cada filial está. Mesma
    // trava de largura do topo (width:0 + min-width:100%): os cards seguem a
    // tabela e não alargam o card.
    const cardsFilial = filiais.length > 1
      ? `<div style="width:0;min-width:100%">${_renderCardsRecebimento(
          new Map([[filial, porFilial.get(filial)]]), per,
          `Filial ${_gcFilialLabel(filial)}`)}</div>`
      : '';
    return `
    <div class="card" style="padding:14px 18px;margin-bottom:16px;width:fit-content;max-width:100%;box-sizing:border-box">
      ${cardsFilial}
      <div style="overflow-x:auto">
        <table style="width:${_gcLarguraTabela(diasVis.length)}px;border-collapse:separate;border-spacing:0;table-layout:fixed">
          ${colgroup}
          <thead>
            <tr style="background:${corFilial}">
              <th style="${thLabelFil};${rotuloSticky(corFilial)};z-index:2">FILIAL ${_gcFilialLabel(filial)}</th>
              ${COLS_FIX.map((c, i) => `
              <th style="${thFil};${estiloFix(i, corFilial)};z-index:2"
                  title="${c.dica || 'Coluna ainda sem cálculo'}">${c.titulo}</th>`).join('')}
              ${diasVis.map(d => {
                // Dia da semana embaixo da data, menor e apagado: ajuda a ler
                // uma queda de recebimento (fim de semana) sem virar ruído.
                const dow = _GC_DIAS_SEMANA[
                  new Date(Number(_gcRecebimentoAno), Number(_gcRecebimentoMes) - 1, d).getDay()];
                return `<th style="${thFil}">${String(d).padStart(2, '0')}/${String(_gcRecebimentoMes).padStart(2, '0')}`
                     + `<br><span style="font-weight:400;font-size:${_GC_RD_FONTE - 2}px;color:${corTexto}">${dow}</span></th>`;
              }).join('')}
            </tr>
          </thead>
          <tbody>
            ${linhaTotalGeral(false)}
            ${linhasMaterial}
            ${linhaTotalGeral(true)}
          </tbody>
        </table>
      </div>
    </div>`;
  }).join('');

  // #gc-rd-captura delimita o que entra no print: os cards totalizadores e as
  // tabelas por filial. A barra de colunas fica de fora de propósito — é
  // controle da tela, não conteúdo do relatório.
  //
  // Os cards seguem a largura da tabela: o #gc-rd-captura abraça a tabela mais
  // larga (fit-content) e os cards ocupam 100% dele SEM entrar na conta dessa
  // largura (width:0 + min-width:100%) — senão o grid auto-fit poria todos os
  // cards numa linha só e alargaria o bloco além da tabela.
  return `<div style="overflow-y:auto;flex:1;min-height:0">
    <div style="padding:0 18px">${barraCols}</div>
    <div id="gc-rd-captura" style="width:fit-content;max-width:100%">
      <div style="padding:0 18px;width:0;min-width:100%;box-sizing:border-box">${_renderCardsRecebimento(porFilial, per)}</div>
      ${blocos}
    </div></div>`;
}

// ── Aba: Financeiro ──────────────────────────────────────────────────────────
//
// Notas fiscais do FBL1N agrupadas por FORNECEDOR, cada uma com o status
// PAGO / A PAGAR / VENCIDO, mais os cards do topo — os mesmos três estados do
// Relatório Financeiro que cada linha monta e envia por e-mail (regra única em
// core/services/relatorio_financeiro.py).
//
// Os pagamentos (ZP/KZ) não entram como linha: são o outro lado da
// compensação, e a data deles já aparece como "Dt. pagamento" da nota.
//
// SINAL: valores do ponto de vista do fornecedor — nota a receber positiva
// (no SAP o crédito ao fornecedor vem negativo). Estorno sai negativo.

let _gcFinTotais    = null;
let _gcFinForn      = [];
let _gcFinAbertos   = new Set();    // conta expandida
let _gcFinNotas     = new Map();    // conta -> notas já buscadas
let _gcFinRequestId = 0;

const GC_FIN_STATUS = {
  PAGO:    { rotulo: 'Pago',    cor: 'var(--green)', badge: 'background:var(--green-light);color:var(--badge-green-text)' },
  A_PAGAR: { rotulo: 'A pagar', cor: 'var(--amber)', badge: 'background:var(--amber-light);color:var(--badge-amber-text)' },
  VENCIDO: { rotulo: 'Vencido', cor: 'var(--red)',   badge: 'background:var(--red-light);color:var(--badge-red-text)' },
};

function _gcFinParams() {
  const p = {};
  const ex = document.getElementById('gc-fin-exercicio')?.value;
  const pe = document.getElementById('gc-fin-periodo')?.value;
  const si = document.getElementById('gc-fin-situacao')?.value;
  const bu = document.getElementById('gc-fin-busca')?.value.trim();
  if (ex) p.exercicio = ex;
  if (pe) p.periodo   = pe;
  if (si) p.situacao  = si;
  if (bu) p.busca     = bu;
  return p;
}

function _gcFinSubbar() {
  const subbar = document.getElementById('gc-subbar');
  if (!subbar) return;
  const atual = new Date().getFullYear();
  const anos = [atual - 1, atual, atual + 1];
  subbar.innerHTML = `
    <div style="position:relative">
      <span style="position:absolute;left:8px;top:50%;transform:translateY(-50%);
                   color:var(--text3);pointer-events:none">⌕</span>
      <input id="gc-fin-busca" type="text" placeholder="Fornecedor, NF, pedido, material…"
        style="width:280px;padding-left:28px;height:28px;font-size:12px"
        oninput="window._gcFinFiltrarDebounced()" />
    </div>
    <select id="gc-fin-situacao" style="height:28px;font-size:12px;min-width:150px"
            title="PAGO: nota compensada no SAP. A PAGAR: em aberto, no prazo. VENCIDO: em aberto e já passou do vencimento líquido."
            onchange="window._gcFinFiltrar()">
      <option value="">Status: Todos</option>
      <option value="PAGO">Pago</option>
      <option value="A_PAGAR">A pagar</option>
      <option value="VENCIDO">Vencido</option>
    </select>
    <select id="gc-fin-exercicio" style="height:28px;font-size:12px;width:100px"
            onchange="window._gcFinFiltrar()">
      <option value="">Exercício</option>
      ${anos.map(a => `<option value="${a}">${a}</option>`).join('')}
    </select>
    <select id="gc-fin-periodo" style="height:28px;font-size:12px;width:100px"
            onchange="window._gcFinFiltrar()">
      <option value="">Período</option>
      ${Array.from({ length: 12 }, (_, i) => `<option value="${i + 1}">${String(i + 1).padStart(2, '0')}</option>`).join('')}
    </select>`;
}

async function _gcRenderFinanceiro() {
  _gcFinSubbar();
  await window._gcFinFiltrar();
}

window._gcFinFiltrar = async () => {
  const area = document.getElementById('gc-content-area');
  if (!area) return;
  const meu = ++_gcFinRequestId;
  if (!_gcFinTotais) area.innerHTML = '<div class="loading">Carregando...</div>';
  try {
    const d = await api.fbl1n.financeiro(_gcFinParams());
    if (meu !== _gcFinRequestId) return;   // filtro mudou no meio do caminho
    _gcFinTotais = d.totais;
    _gcFinForn   = d.fornecedores || [];
    // Recorte novo: as notas já baixadas são de outro filtro.
    _gcFinNotas.clear();
  } catch (e) {
    area.innerHTML = `<div class="empty-state text-muted">Erro: ${esc(e.message)}</div>`;
    return;
  }
  if (_gcAbaAtiva !== 'financeiro') return;
  area.innerHTML = _gcFinRender();
  _gcFinReinjetar();
};
window._gcFinFiltrarDebounced = debounce(() => window._gcFinFiltrar(), 300);

// Reinjeta as notas dos fornecedores que estavam expandidos — o redesenho da
// lista zera o conteúdo das linhas filhas (mesmo padrão das outras abas).
function _gcFinReinjetar() {
  for (const conta of _gcFinAbertos) {
    if (document.getElementById(`gc-fin-notas-${conta}`)) {
      window._gcFinCarregarNotas(conta);
    }
  }
}

function _gcFinRender() {
  const cards = `<div style="padding:0 18px">${_gcFinCards()}</div>`;
  if (!_gcFinForn.length) {
    return `<div style="overflow-y:auto;flex:1;min-height:0">${cards}
      <div class="empty-state text-muted">Nenhuma nota fiscal FBL1N neste filtro.
      Se a base estiver vazia, importe o relatório em Base de Dados → FBL1N.</div></div>`;
  }
  return `
    <div style="overflow-y:auto;flex:1;min-height:0">
      ${cards}
      <div style="padding:0 18px 18px">
        ${_gcFinForn.map(_gcFinLinha).join('')}
      </div>
    </div>`;
}

// Card principal: valor em destaque, quantidade de notas embaixo e a fatia do
// total — os três somam 100%, porque cada nota tem um status só.
function _gcFinCard(rotulo, valor, qtd, total, cor) {
  const pct = total ? Math.round((valor / total) * 100) : 0;
  return `
    <div class="card" style="padding:12px 16px;border-top:3px solid ${cor}">
      <div style="font-size:11px;color:var(--text2);margin-bottom:4px">${rotulo}</div>
      <div style="font-size:20px;font-weight:700;color:${cor}">R$ ${fmtMoeda(valor || 0)}</div>
      <div style="font-size:11px;color:var(--text2);margin-top:2px">
        ${fmtNum(qtd)} nota(s) · ${pct}% do total
      </div>
    </div>`;
}

function _gcFinCards() {
  const t = _gcFinTotais;
  if (!t) return '<div class="loading" style="padding:8px">Somando...</div>';
  const total = (t.v_pago || 0) + (t.v_a_pagar || 0) + (t.v_vencido || 0);
  return `
    <div style="display:grid;grid-template-columns:repeat(3,1fr);gap:10px;margin:0 0 6px">
      ${_gcFinCard('Pago',    t.v_pago,    t.qtd_pago,    total, GC_FIN_STATUS.PAGO.cor)}
      ${_gcFinCard('A pagar', t.v_a_pagar, t.qtd_a_pagar, total, GC_FIN_STATUS.A_PAGAR.cor)}
      ${_gcFinCard('Vencido', t.v_vencido, t.qtd_vencido, total, t.qtd_vencido ? GC_FIN_STATUS.VENCIDO.cor : 'var(--text2)')}
    </div>
    <div style="font-size:10px;color:var(--text3);margin:0 0 12px">
      ${fmtNum(t.qtd_fornecedores)} fornecedor(es) · ${fmtNum(t.qtd_notas)} nota(s) fiscal(is) ·
      FBL1N, valores do ponto de vista do fornecedor (pagamentos não entram como nota)
    </div>`;
}

function _gcFinLinha(f) {
  const aberto = _gcFinAbertos.has(f.conta);
  const semCadastro = f.sem_cadastro
    ? ` <span class="badge" style="background:var(--amber-light);color:var(--badge-amber-text);font-size:9px" title="Conta do FBL1N sem Fornecedor cadastrado com este BP — o nome vem do SAP, truncado em 34 caracteres pelo export">sem cadastro</span>`
    : '';
  const valor = (rot, v, cor) => `
    <div style="text-align:right;min-width:110px">
      <div style="font-size:10px;color:var(--text3)">${rot}</div>
      <div style="font-size:12px;font-weight:600;color:${v ? cor : 'var(--text3)'}">${v ? fmtMoeda(v) : '—'}</div>
    </div>`;
  // event.stopPropagation(): a linha inteira é o toggle de expansão.
  const botao = `<button class="btn btn-sm" id="gc-fin-env-${f.conta}"
      onclick="event.stopPropagation();window._gcFinAbrirRelatorio(${f.conta})"
      title="Montar o relatório financeiro de ${esc(f.nome_exibido)} e enviar por e-mail"
      style="font-size:11px;white-space:nowrap">✉ Relatório</button>`;
  return `
    <div class="card" style="padding:0;margin-bottom:8px">
      <div onclick="window._gcFinToggle(${f.conta})"
           style="display:flex;align-items:center;gap:14px;padding:10px 14px;cursor:pointer;
                  background:${aberto ? 'var(--bg2)' : 'var(--bg)'}">
        <span style="font-size:11px;color:var(--blue);width:14px">${aberto ? '▲' : '▼'}</span>
        <div style="flex:1;min-width:0">
          <strong style="font-size:13px">${esc(f.nome_exibido)}</strong>${semCadastro}
          <div style="font-size:11px;color:var(--text2)">
            BP ${f.conta} · ${fmtNum(f.qtd_notas)} nota(s)
            ${f.qtd_vencido ? ` · <span style="color:var(--red);font-weight:600">${fmtNum(f.qtd_vencido)} vencida(s)</span>` : ''}
            ${f.proximo_venc ? ` · próx. venc. ${fmtData(f.proximo_venc)}` : ''}
          </div>
        </div>
        ${valor('Pago', f.v_pago, GC_FIN_STATUS.PAGO.cor)}
        ${valor('A pagar', f.v_a_pagar, GC_FIN_STATUS.A_PAGAR.cor)}
        ${valor('Vencido', f.v_vencido, GC_FIN_STATUS.VENCIDO.cor)}
        ${botao}
      </div>
      <div id="gc-fin-notas-${f.conta}" style="display:${aberto ? '' : 'none'}"></div>
    </div>`;
}

window._gcFinToggle = (conta) => {
  if (_gcFinAbertos.has(conta)) _gcFinAbertos.delete(conta);
  else _gcFinAbertos.add(conta);
  const area = document.getElementById('gc-content-area');
  if (area) area.innerHTML = _gcFinRender();
  _gcFinReinjetar();
};

window._gcFinCarregarNotas = async (conta) => {
  const alvo = document.getElementById(`gc-fin-notas-${conta}`);
  if (!alvo) return;
  if (_gcFinNotas.has(conta)) {
    alvo.innerHTML = _gcFinTabelaNotas(_gcFinNotas.get(conta));
    return;
  }
  alvo.innerHTML = '<div class="loading" style="padding:10px">Carregando notas...</div>';
  try {
    const d = await api.fbl1n.financeiroNotas(conta, _gcFinParams());
    _gcFinNotas.set(conta, d.notas || []);
    alvo.innerHTML = _gcFinTabelaNotas(d.notas || []);
  } catch (e) {
    alvo.innerHTML = `<div class="empty-state text-muted" style="padding:10px">Erro: ${esc(e.message)}</div>`;
  }
};

function _gcFinStatus(n) {
  const s = GC_FIN_STATUS[n.status] || GC_FIN_STATUS.A_PAGAR;
  const dica = n.status === 'VENCIDO' ? ` title="Vencida há ${n.dias_vencida} dia(s)"` : '';
  return `<span class="badge" style="${s.badge}"${dica}>${s.rotulo}</span>`;
}

function _gcFinTabelaNotas(notas) {
  if (!notas.length) {
    return '<div class="empty-state text-muted" style="padding:10px">Sem notas neste filtro.</div>';
  }
  const th = 'padding:5px 8px;font-size:11px;font-weight:600;color:var(--text2);white-space:nowrap;border-bottom:1px solid var(--border)';
  const td = 'padding:4px 8px;font-size:12px;border-bottom:1px solid var(--border);white-space:nowrap';
  return `
    <div style="padding:6px 14px 12px 38px;overflow-x:auto">
      <table style="width:100%;border-collapse:collapse">
        <thead><tr>
          <th style="${th};text-align:left">NFe</th>
          <th style="${th};text-align:left">Doc. compras</th>
          <th style="${th};text-align:left">Material</th>
          <th style="${th};text-align:left">Dt. lançamento</th>
          <th style="${th};text-align:left">Vencimento</th>
          <th style="${th};text-align:left">Dt. pagamento</th>
          <th style="${th};text-align:right">Valor (R$)</th>
          <th style="${th};text-align:left">Status</th>
          <th style="${th};text-align:left">Texto</th>
        </tr></thead>
        <tbody>
          ${notas.map(n => `
            <tr>
              <td style="${td};font-weight:500">${esc(n.referencia || '—')}</td>
              <td style="${td};color:var(--text2)">${n.documento_compras ?? '—'}</td>
              <td style="${td};color:var(--text2)" title="${esc(n.denom_material || '')}">${esc((n.denom_material || '—').slice(0, 28))}</td>
              <td style="${td}">${fmtData(n.data_lancamento)}</td>
              <td style="${td}${n.status === 'VENCIDO' ? ';color:var(--red);font-weight:600' : ''}">${fmtData(n.vencimento_liquido)}</td>
              <td style="${td};color:var(--text2)">${fmtData(n.data_pagamento)}</td>
              <td style="${td};text-align:right;font-weight:500${n.valor < 0 ? ';color:var(--red)' : ''}">${fmtMoeda(n.valor)}</td>
              <td style="${td}">${_gcFinStatus(n)}</td>
              <td style="${td};color:var(--text2);white-space:normal;min-width:180px">${esc(n.texto || '')}</td>
            </tr>`).join('')}
        </tbody>
      </table>
    </div>`;
}

// ── Relatório Financeiro: montagem e envio por e-mail ────────────────────────
// Mesmo rito dos outros envios a fornecedor: prévia do relatório (o mesmo
// conteúdo do PDF anexo), rascunho no Outlook com o PDF e a cópia interna no
// Cc. O relatório é só PDF, sem planilha. O recorte é o da barra de filtros.

let _gcFinEnvioAtual = null;

window._gcFinAbrirRelatorio = async (conta) => {
  const btn = document.getElementById(`gc-fin-env-${conta}`);
  if (btn) { btn.disabled = true; btn.textContent = '…'; }
  try {
    const d = await api.fbl1n.financeiroPrevia(conta, _gcFinParams());
    _gcFinEnvioAtual = d;
    showModal(_gcFinRenderModal(d), { width: '960px' });
    window._gcFinAtualizarPrevia();
  } catch (e) {
    toast('Erro ao montar o relatório: ' + e.message, 'error');
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = '✉ Relatório'; }
  }
};

function _gcFinRenderModal(d) {
  const emails = d.emails.map(e => `
    <label style="display:flex;align-items:center;gap:6px;font-size:12px">
      <input type="checkbox" class="gc-fin-email" value="${esc(e)}" checked
             onchange="window._gcFinAtualizarPrevia()"> ${esc(e)}
    </label>`).join('');
  // Sem e-mail cadastrado (ou conta sem cadastro) o envio não trava: a pessoa
  // digita o endereço aqui mesmo.
  const extra = `
    <input id="gc-fin-email-extra" type="text" placeholder="Outros e-mails, separados por vírgula"
           style="width:100%;height:28px;font-size:12px;margin-top:4px"
           oninput="window._gcFinAtualizarPrevia()" />`;
  return `
    <h3 style="margin:0 0 4px;font-size:15px">Relatório Financeiro · ${esc(d.fornecedor.nome)}</h3>
    <div class="text-muted" style="font-size:11px;margin-bottom:10px">
      BP ${d.conta} · ${d.qtd_notas} nota(s) · período: ${esc(d.periodo_rotulo)}
    </div>
    <div style="margin-bottom:10px">
      <div class="form-label" style="margin-bottom:4px">Enviar e-mail para</div>
      ${emails || '<span class="text-muted" style="font-size:12px">Nenhum e-mail cadastrado</span>'}
      ${extra}
      <div style="margin-top:6px">${_renderCopiaInterna(d)}</div>
    </div>
    <div style="margin-bottom:10px">
      <div class="form-label" style="margin-bottom:4px">Mensagem do e-mail</div>
      <select id="gc-fin-msg" style="width:100%;height:30px;font-size:12px"
              onchange="window._gcFinAtualizarPrevia()">
        ${(d.modelos_mensagem || []).map(m =>
          `<option value="${esc(m.id)}">${esc(m.rotulo)}</option>`).join('')}
      </select>
    </div>
    <div class="form-label" style="margin-bottom:4px">Prévia do e-mail</div>
    <div id="gc-fin-previa"
         style="border:1px solid var(--border);border-radius:6px;margin-bottom:12px;
                background:var(--bg);font-size:12px"></div>
    <div class="form-label" style="margin-bottom:4px">Relatório que será anexado (PDF)</div>
    <div style="border:1px solid var(--border);border-radius:6px;padding:10px;
                max-height:40vh;overflow:auto;background:#fff">${d.html}</div>
    <div style="display:flex;gap:8px;justify-content:flex-end;margin-top:14px">
      <button class="btn" onclick="closeModal()">Cancelar</button>
      <button class="btn" id="gc-fin-pdf" ${d.qtd_notas ? '' : 'disabled'}
        onclick="window._gcFinExportar(${d.conta})">↓ Baixar PDF</button>
      <button class="btn btn-primary" id="gc-fin-mail" ${d.qtd_notas ? '' : 'disabled'}
        onclick="window._gcFinEnviarEmail(${d.conta})">Preparar e-mail no Outlook</button>
    </div>`;
}

function _gcFinDestinatarios() {
  const marcados = [...document.querySelectorAll('.gc-fin-email:checked')].map(i => i.value);
  const extra = (document.getElementById('gc-fin-email-extra')?.value || '')
    .split(/[,;\s]+/).map(e => e.trim()).filter(e => e.includes('@'));
  return [...new Set([...marcados, ...extra])];
}

window._gcFinAtualizarPrevia = () => {
  const alvo = document.getElementById('gc-fin-previa');
  const d = _gcFinEnvioAtual;
  if (!alvo || !d) return;
  const para = _gcFinDestinatarios();
  const id = document.getElementById('gc-fin-msg')?.value;
  const corpo = (d.modelos_mensagem || []).find(m => m.id === id)?.texto || '';
  const linha = 'padding:5px 10px;border-bottom:1px solid var(--border);display:flex;gap:8px';
  const rot = 'color:var(--text2);min-width:64px;flex-shrink:0';
  alvo.innerHTML = `
    <div style="${linha}"><span style="${rot}">De</span>
      <span style="color:var(--text2)">sua conta do Outlook nesta máquina</span></div>
    <div style="${linha}"><span style="${rot}">Para</span>
      <span>${para.length ? esc(para.join('; ')) : '<span style="color:var(--red)">nenhum destinatário</span>'}</span></div>
    <div style="${linha}"><span style="${rot}">Assunto</span>
      <strong>${esc(d.assunto || '')}</strong></div>
    <div style="${linha}"><span style="${rot}">Anexos</span>
      <span>${(d.anexos || []).map(a => `📎 ${esc(a)}`).join(' &nbsp; ')}</span></div>
    <div style="padding:10px;white-space:pre-wrap;line-height:1.5">${
      corpo ? esc(corpo)
            : '<span style="color:var(--text3)">(corpo em branco — você escreve no Outlook antes de enviar)</span>'
    }</div>`;
};

window._gcFinExportar = async (conta) => {
  const btn = document.getElementById('gc-fin-pdf');
  if (btn) { btn.disabled = true; btn.textContent = 'Gerando...'; }
  try {
    const { blob, nome } = await api.fbl1n.financeiroExportar(conta, _gcFinParams());
    const salvou = await salvarComoNativo(blob, nome, 'pdf', 'PDF');
    if (salvou) toast('Relatório financeiro exportado em PDF.');
  } catch (e) {
    let msg = e.message;
    try { msg = JSON.parse(msg).detail || msg; } catch { }
    toast('Erro ao exportar: ' + msg, 'error');
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = '↓ Baixar PDF'; }
  }
};

window._gcFinEnviarEmail = async (conta) => {
  const emails = _gcFinDestinatarios();
  if (!emails.length) return toast('Informe ao menos um e-mail.', 'error');
  const btn = document.getElementById('gc-fin-mail');
  if (btn) { btn.disabled = true; btn.textContent = 'Preparando...'; }
  try {
    const r = await api.fbl1n.financeiroEmail(conta, _gcFinParams(), {
      emails, mensagem: document.getElementById('gc-fin-msg')?.value || 'nenhuma',
    });
    closeModal();
    if (r.status === 'salvo') toast(r.detail, 'error');
    else toast('Rascunho aberto no Outlook — revise e clique em Enviar.');
  } catch (e) {
    toast('Erro: ' + e.message, 'error');
    if (btn) { btn.disabled = false; btn.textContent = 'Preparar e-mail no Outlook'; }
  }
};

function metric(label, value, color) {
  return `
    <div class="card" style="padding:14px 18px">
      <div style="font-size:11px;color:var(--text2);margin-bottom:4px">${label}</div>
      <div style="font-size:20px;font-weight:600;color:${color}">${value}</div>
    </div>`;
}

// Versão menor de metric() — usada na 2ª linha de cards (recorte de
// período), pra ficar visualmente subordinada à linha principal de totais.
function metricPequeno(label, value, color) {
  return `
    <div class="card" style="padding:8px 12px">
      <div style="font-size:10px;color:var(--text2);margin-bottom:2px">${label}</div>
      <div style="font-size:15px;font-weight:600;color:${color}">${value}</div>
    </div>`;
}

// ── Envio do fechamento de bonificação ───────────────────────────────────────
// Rota separada da de Acompanhamento: outro documento, outro assunto e outro
// pedido (aqui não se pede devolução assinada — a nota fiscal emitida é o
// aceite). O recorte é o da barra de filtros, inclusive "Tipo Bonificação"; o
// backend avisa na prévia quando entram tipos ainda não homologados.

let _gcEnvioBonusAtual = null;

window._gcAbrirEnvioBonif = async (id) => {
  try {
    const d = await api.relatorioFornecedor.previaBonificacao(
      id, { ..._gcParamsPeriodo(), ..._gcParamsFiltro() });
    _gcEnvioBonusAtual = d;
    showModal(_renderModalEnvioBonif(d), { width: '860px' });
    window._gcEnvioBonusMsgChange();   // desenha a previa e ajusta o prazo
  } catch (e) {
    toast('Erro ao montar a prévia: ' + e.message, 'error');
  }
};

function _renderModalEnvioBonif(d) {
  const emails = d.emails.map(e => `
    <label style="display:flex;align-items:center;gap:6px;font-size:12px">
      <input type="checkbox" class="gc-envb-email" value="${esc(e)}" checked
             onchange="window._gcAtualizarPreviaEmailBonus()"> ${esc(e)}
    </label>`).join('')
    || '<span class="text-muted" style="font-size:12px">Nenhum e-mail cadastrado</span>';

  const avisos = (d.avisos || []).map(a =>
    `<div style="background:var(--amber-light);color:var(--badge-amber-text);
                 border:0.5px solid var(--amber);border-radius:4px;padding:6px 8px;
                 font-size:11px;margin-bottom:4px">⚠ ${esc(a)}</div>`).join('');

  const dup = d.ultimo_envio ? `
    <div style="background:var(--amber-light);color:var(--badge-amber-text);
                border-radius:4px;padding:6px 8px;font-size:11px;margin-bottom:8px">
      Bonificação já enviada em ${new Date(d.ultimo_envio.quando).toLocaleString('pt-BR')}
      por ${esc(d.ultimo_envio.usuario || '—')}${d.ultimo_envio.mesmo_conteudo ? ', com os mesmos valores' : ''}.
    </div>` : '';

  const rotuloEnviar = d.ultimo_envio?.mesmo_conteudo
    ? 'Enviar mesmo assim' : 'Preparar e-mail no Outlook';

  return `
    <h3 style="margin:0 0 4px;font-size:15px">Fechamento de bonificação · ${esc(d.fornecedor.nome)}</h3>
    <div class="text-muted" style="font-size:11px;margin-bottom:10px">
      BP ${esc(d.fornecedor.bp)} · ${d.qtd_contratos} contrato(s) ·
      ${esc((d.tipos || []).join(', '))} · período: ${esc(d.periodo_rotulo)} ·
      bônus: <strong>${fmtMoeda(d.bonus)}</strong>
    </div>
    ${avisos}${dup}
    <div style="margin-bottom:10px">
      <div class="form-label" style="margin-bottom:4px">Enviar e-mail para</div>
      ${emails}
      ${_renderCopiaInterna(d)}
    </div>
    <div style="display:flex;align-items:flex-end;gap:10px;margin-bottom:10px">
      <div style="flex:1">
        <div class="form-label" style="margin-bottom:4px">Mensagem do e-mail</div>
        <select id="gc-envb-msg" style="width:100%;height:30px;font-size:12px"
                onchange="window._gcEnvioBonusMsgChange()">
          ${(d.modelos_mensagem || []).map(m =>
            `<option value="${esc(m.id)}" data-prazo="${m.exige_prazo ? 1 : 0}"
                     data-pagamento="${m.aceita_pagamento ? 1 : 0}">${esc(m.rotulo)}</option>`
          ).join('')}
        </select>
      </div>
      <div id="gc-envb-prazo-campo" style="display:none">
        <div class="form-label" style="margin-bottom:4px">Emitir as notas até</div>
        <input type="date" id="gc-envb-prazo" style="height:30px;font-size:12px"
               onchange="window._gcAtualizarPreviaEmailBonus()" />
      </div>
      <div id="gc-envb-pagamento-campo" style="display:none"
           title="Opcional — sem data, a frase do prazo de pagamento não entra no e-mail">
        <div class="form-label" style="margin-bottom:4px">Prazo de pagamento até</div>
        <input type="date" id="gc-envb-pagamento" style="height:30px;font-size:12px"
               onchange="window._gcAtualizarPreviaEmailBonus()" />
      </div>
    </div>
    ${_renderOpcaoRecebimento(d)}
    <div class="form-label" style="margin-bottom:4px">Prévia do e-mail</div>
    <div id="gc-envb-previa"
         style="border:1px solid var(--border);border-radius:6px;margin-bottom:12px;
                background:var(--bg);font-size:12px"></div>
    <div class="form-label" style="margin-bottom:4px">Relatório que será anexado (PDF e Excel)</div>
    <div style="border:1px solid var(--border);border-radius:6px;padding:10px;
                max-height:40vh;overflow:auto;background:#fff">${d.html}</div>
    <div style="display:flex;gap:8px;justify-content:flex-end;margin-top:14px">
      <button class="btn" onclick="closeModal()">Cancelar</button>
      <button class="btn btn-primary" id="gc-envb-mail" ${d.emails.length ? '' : 'disabled'}
        onclick="window._gcEnviarEmailBonif(${d.fornecedor.id})">${rotuloEnviar}</button>
    </div>`;
}

window._gcEnvioBonusMsgChange = () => {
  const opt = document.getElementById('gc-envb-msg')?.selectedOptions?.[0];
  const campo = document.getElementById('gc-envb-prazo-campo');
  if (campo) campo.style.display = opt?.dataset.prazo === '1' ? '' : 'none';
  const pag = document.getElementById('gc-envb-pagamento-campo');
  if (pag) pag.style.display = opt?.dataset.pagamento === '1' ? '' : 'none';
  window._gcAtualizarPreviaEmailBonus();
};

// Frase da data de pagamento do bônus como o backend a monta
// (relatorio_render.py::frase_pagamento_bonus): o texto vem da prévia, aqui só
// entra a data. Sem data, nada — nem a linha em branco.
function _gcFrasePagamento(texto, iso) {
  if (!texto || !iso) return '';
  const [a, m, d] = iso.split('-');
  return texto.replace('{data}', `${d}/${m}/${a}`) + '\n\n';
}

// Mesma regra do envio de Acompanhamento: o texto vem pronto do backend e aqui so'
// entram as datas no lugar de {prazo} e {pagamento}, para previa e envio nao
// divergirem.
function _gcCorpoSelecionadoBonus() {
  const sel = document.getElementById('gc-envb-msg');
  const modelo = (_gcEnvioBonusAtual?.modelos_mensagem || [])
    .find(m => m.id === (sel?.value || 'nenhuma'));
  if (!modelo?.texto) return '';
  const prazo = document.getElementById('gc-envb-prazo')?.value || '';
  const [a, m, d] = prazo ? prazo.split('-') : [];
  const pagamento = document.getElementById('gc-envb-pagamento')?.value || '';
  return modelo.texto
    .replace('{prazo}', prazo ? `${d}/${m}` : '____')
    .replace('{pagamento}',
             _gcFrasePagamento(_gcEnvioBonusAtual?.texto_pagamento_bonus, pagamento));
}

window._gcAtualizarPreviaEmailBonus = () => {
  const alvo = document.getElementById('gc-envb-previa');
  if (!alvo || !_gcEnvioBonusAtual) return;
  const d = _gcEnvioBonusAtual;
  const para = [...document.querySelectorAll('.gc-envb-email:checked')].map(i => i.value);
  const corpo = _gcCorpoSelecionadoBonus();
  const linha = 'padding:5px 10px;border-bottom:1px solid var(--border);display:flex;gap:8px';
  const rot = 'color:var(--text2);min-width:64px;flex-shrink:0';

  alvo.innerHTML = `
    <div style="${linha}"><span style="${rot}">De</span>
      <span style="color:var(--text2)">sua conta do Outlook nesta máquina</span></div>
    <div style="${linha}"><span style="${rot}">Para</span>
      <span>${para.length ? esc(para.join('; ')) : '<span style="color:var(--red)">nenhum destinatário selecionado</span>'}</span></div>
    <div style="${linha}"><span style="${rot}">Assunto</span>
      <strong>${esc(d.assunto || '')}</strong></div>
    <div style="${linha}"><span style="${rot}">Anexos</span>
      <span>${(d.anexos || []).map(a => `📎 ${esc(a)}`).join(' &nbsp; ')}</span></div>
    <div style="padding:10px;white-space:pre-wrap;line-height:1.5">${
      corpo ? esc(corpo)
            : '<span style="color:var(--text3)">(sem mensagem — o corpo leva o fechamento abaixo, e você escreve acima dele no Outlook)</span>'
    }</div>
    <div style="padding:0 10px 10px">${d.html_corpo || ''}</div>`;
};

window._gcEnviarEmailBonif = async (id) => {
  const btn = document.getElementById('gc-envb-mail');
  const emails = [...document.querySelectorAll('.gc-envb-email:checked')].map(i => i.value);
  if (!emails.length) return toast('Selecione ao menos um e-mail.', 'error');

  const sel = document.getElementById('gc-envb-msg');
  const mensagem = sel?.value || 'nenhuma';
  const exigePrazo = sel?.selectedOptions?.[0]?.dataset.prazo === '1';
  const prazo = document.getElementById('gc-envb-prazo')?.value || '';
  if (exigePrazo && !prazo) {
    return toast('Informe a data limite para emissão das notas fiscais.', 'error');
  }

  if (btn) { btn.disabled = true; btn.textContent = 'Preparando...'; }
  try {
    const r = await api.relatorioFornecedor.emailBonificacao(
      id, { emails, mensagem, prazo,
            pagamento: document.getElementById('gc-envb-pagamento')?.value || '',
            incluir_faturamento: _gcIncluirFaturamento(),
            ..._gcParamsPeriodo(), ..._gcParamsFiltro() });
    closeModal();
    if (r.status === 'salvo') {
      toast(r.detail, 'error');
    } else {
      toast('Rascunho aberto no Outlook — revise os valores e clique em Enviar.');
      _gcPerguntarSeEnviou(r.envio_id);
    }
  } catch (e) {
    toast('Erro: ' + e.message, 'error');
    if (btn) { btn.disabled = false; btn.textContent = 'Preparar e-mail no Outlook'; }
  }
};
