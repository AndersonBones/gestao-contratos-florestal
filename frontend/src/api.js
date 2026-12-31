import { getToken, clearAuth } from './auth.js';

const BASE = "";  // Django serve na mesma origem

// Endpoints de upload (FormData) usam fetch() cru em vez de req() (não dá
// pra JSON.stringify um arquivo) — mas ainda precisam do token, senão o
// backend trata como anônimo e nega qualquer escrita (ver
// core/permissoes_secao.py::secao_view, _METODOS_ESCRITA nunca libera sem
// login). Sem isso, TODO upload dava 401 mesmo logado.
function _authHeaders() {
  const token = getToken();
  return token ? { Authorization: `Token ${token}`, [CAB_OPERACAO]: 'segundo-plano' }
               : { [CAB_OPERACAO]: 'segundo-plano' };
}

// ── Fila de gravação (core/services/operacoes.py) ──────────────────────────
// Importar e remover das bases rodam em segundo plano, um de cada vez em todas
// as máquinas: o servidor responde 202 {operacao} na hora e esta função
// acompanha até terminar, devolvendo o MESMO resultado de antes (ou o erro).
// Quem chama não muda nada: o botão fica em "Importando..."/"Removendo..." até
// o fim de verdade, sem o tempo limite da requisição (antes, a tela desistia
// aos 15 s e o servidor seguia apagando — 08/12/2026). Cada consulta avisa o
// indicador do menu (evento biomassa:operacao), que mostra a fila e o andamento.
const CAB_OPERACAO = 'X-Operacao';

async function _aguardarOperacao(op) {
  let falhas = 0;
  for (;;) {
    window.dispatchEvent(new CustomEvent('biomassa:operacao', { detail: op }));
    if (op.situacao === 'ok') return op.resultado;
    if (op.situacao === 'erro') throw new Error(op.erro || 'A operação falhou.');
    await new Promise(r => setTimeout(r, 1000));
    try {
      const res = await fetch(`${BASE}/operacoes/${encodeURIComponent(op.id)}`, { headers: _authHeaders() });
      const corpo = await res.json().catch(() => ({}));
      if (res.status === 404) {
        window.dispatchEvent(new CustomEvent('biomassa:operacao', { detail: { ...op, situacao: 'erro' } }));
        throw new Error(corpo.detail || 'A operação se perdeu.');
      }
      if (res.ok) { op = corpo; falhas = 0; }
      else if (++falhas > 30) throw new Error(corpo.detail || res.statusText);
    } catch (e) {
      if (e.message && !/fetch|network/i.test(e.message)) throw e;
      if (++falhas > 30) throw new Error('Sem resposta do app ao acompanhar a operação.');
    }
  }
}

// Para os uploads (fetch cru): 202 vira espera pela operação; o resto, JSON.
async function _resultado(res) {
  const corpo = await res.json();
  return res.status === 202 && corpo && corpo.operacao ? _aguardarOperacao(corpo.operacao) : corpo;
}

async function _enviarZles018(etapa, arquivo) {
  const form = new FormData();
  form.append("arquivo", arquivo);
  const res = await fetch(`${BASE}/tabela-frete/zles018/${etapa}`, { method: "POST", body: form, headers: _authHeaders() });
  if (!res.ok) throw new Error((await res.json().catch(() => ({detail: res.statusText}))).detail);
  return _resultado(res);
}

const _METODOS_ESCRITA = new Set(["POST", "PUT", "PATCH", "DELETE"]);

// Aviso de demora — dispara só se um request passar de ~4s (ex.: 1ª carga
// sem cache ainda, ou PC acessando o banco de rede via VPN); não usa o
// toast() de app.js pra evitar import circular (app.js importa `api` daqui).
// Requests normais nunca chegam nem perto de 4s, então isso não aparece
// pra eles. Mensagem diferente pra escrita (POST/PUT/PATCH/DELETE): quem
// salva algo precisa entender que está esperando o banco de REDE confirmar
// (leitura já é sempre da cópia local, rápida — só escrita depende de VPN).
// Um aviso por vez: várias consultas lentas juntas (banco ocupado) faziam o
// aviso piscar sem parar. Depois de mostrado, só volta 20 s depois.
let _avisoLentoEm = 0;
function _avisarCarregandoLento(ehEscrita) {
  const el = document.getElementById('toast');
  if (!el) return;
  if (Date.now() - _avisoLentoEm < 20000) return;
  _avisoLentoEm = Date.now();
  el.textContent = ehEscrita
    ? 'Salvando no banco principal... pode demorar mais em conexões VPN.'
    : 'Ainda carregando dados... pode demorar mais na primeira vez ou em conexões VPN.';
  el.className = 'toast';
  el.classList.remove('hidden');
  setTimeout(() => el.classList.add('hidden'), 6000);
}

// Faixa fixa de MODO OFFLINE: o backend responde com X-Biomassa-Offline: 1
// quando o banco de rede está fora do ar (VPN caída) e o app está lendo só a
// cópia local, sem gravar (ver core/rede_status.py). Some sozinha na primeira
// resposta com "0" — a rede voltou.
function _atualizarAvisoOffline(offline) {
  let el = document.getElementById('aviso-offline');
  if (!offline) { if (el) el.remove(); return; }
  if (el) return;
  el = document.createElement('div');
  el.id = 'aviso-offline';
  el.className = 'aviso-offline';
  el.textContent = 'Sem conexão com o banco da rede (VPN) — modo somente leitura, '
    + 'com os dados da última sincronização. Gravações ficam bloqueadas até a conexão voltar.';
  document.body.prepend(el);
}

// `silencioso`: sem o aviso de demora — para chamadas de segundo plano
// (aquecimento de cache) e para as que já mostram o próprio "carregando" no
// botão; ali o aviso de "conexão VPN" só confunde.
async function req(method, path, body = null, { timeoutMs = 15000, silencioso = false } = {}) {
  const opts = { method, headers: {} };
  if (body) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  const token = getToken();
  if (token) opts.headers["Authorization"] = `Token ${token}`;
  opts.headers[CAB_OPERACAO] = 'segundo-plano';
  // Timeout configurável por chamada — default de 15s pra maioria das rotas
  // (evita pendurar em "Conectando..."), mais alto pras agregações pesadas
  // (KOB1/ZCP015/Projeção de Compra), que num banco de rede/VPN lento podem
  // legitimamente passar de 15s mesmo com cache quente na maior parte das
  // vezes — ver core/views/projecoes.py e scripts/server_entry.py.
  const controller = new AbortController();
  const timer      = setTimeout(() => controller.abort(), timeoutMs);
  const avisoTimer = silencioso ? null
    : setTimeout(() => _avisarCarregandoLento(_METODOS_ESCRITA.has(method)), 4000);
  opts.signal      = controller.signal;
  try {
    const res = await fetch(`${BASE}${path}`, opts);
    clearTimeout(timer);
    clearTimeout(avisoTimer);
    const offline = res.headers.get('X-Biomassa-Offline');
    if (offline !== null) _atualizarAvisoOffline(offline === '1');
    if (!res.ok) {
      // Token inválido/expirado (ex.: revogado por um admin) — limpa a
      // sessão e força novo login. 403 (sem permissão de seção/nível) NÃO
      // entra aqui: cada tela já trata erro normalmente via toast.
      if (res.status === 401 && path !== "/auth/login") {
        clearAuth();
        location.reload();
        return new Promise(() => {});  // trava a promise — a página já está recarregando
      }
      const err = await res.json().catch(() => ({ detail: res.statusText }));
      if (err.detail) throw new Error(err.detail);
      // DRF field errors: { field: ["msg", ...], ... }
      const msgs = Object.entries(err)
        .map(([k, v]) => `${k}: ${Array.isArray(v) ? v.join('; ') : v}`)
        .join(' | ');
      throw new Error(msgs || res.statusText);
    }
    if (res.status === 204) return null;
    const corpo = await res.json();
    if (res.status === 202 && corpo && corpo.operacao) return await _aguardarOperacao(corpo.operacao);
    return corpo;
  } catch (e) {
    clearTimeout(timer);
    clearTimeout(avisoTimer);
    if (e.name === "AbortError") throw new Error("Servidor não respondeu (timeout)");
    throw e;
  }
}

// Timeout estendido (2min) pras rotas de agregação pesada sobre KOB1/ZCP015 —
// mesmas identificadas no diagnóstico de performance (ver server_entry.py::
// _aquecer_cache_projecao e projecoes.py). Num banco de rede/VPN lento, a
// 1ª carga sem cache pode legitimamente passar dos 15s padrão; travar aqui
// derrubava a tela inteira ("não carrega de jeito nenhum") mesmo quando o
// backend ia responder, só que mais devagar.
const TIMEOUT_PESADO = { timeoutMs: 120000 };

// Remoção de dados das bases: grava no banco da REDE e, pela VPN, apagar um
// mês inteiro passa fácil dos 15 s padrão. Com o timeout curto, a tela
// desistia, o botão voltava para "Sim, remover" e o servidor seguia
// apagando — quem clicava de novo achava que não tinha funcionado
// (08/12/2026). Silenciosa porque o botão já mostra "Removendo...".
const REMOCAO = { timeoutMs: 600000, silencioso: true };

export const api = {
  // Filiais
  filiais: {
    listar:   ()           => req("GET",    "/filiais"),
    criar:    (body)       => req("POST",   "/filiais", body),
    atualizar:(codigo,body)=> req("PATCH",  `/filiais/${codigo}`, body),
    deletar:  (codigo)     => req("DELETE", `/filiais/${codigo}`),
  },
  // Usuários (cadastro + atribuição de acesso por filial)
  usuarios: {
    listar:   ()        => req("GET",    "/usuarios"),
    criar:    (body)    => req("POST",   "/usuarios", body),
    atualizar:(id, body) => req("PATCH",  `/usuarios/${id}`, body),
    deletar:  (id)       => req("DELETE", `/usuarios/${id}`),
  },
  // Fornecedores
  fornecedores: {
    listar:   (params = {}) => req("GET",    "/fornecedores?" + new URLSearchParams(params)),
    obter:    (id)          => req("GET",    `/fornecedores/${id}`),
    criar:    (body)        => req("POST",   "/fornecedores", body),
    atualizar:(id, body)    => req("PATCH",  `/fornecedores/${id}`, body),
    deletar:  (id)          => req("DELETE", `/fornecedores/${id}`),
    nomesSgf: ()            => req("GET",    "/fornecedores/nomes-sgf"),
    async importar(arquivo) {
      const form = new FormData();
      form.append("arquivo", arquivo);
      const res = await fetch(`${BASE}/fornecedores/importar-planilha`, { method: "POST", body: form, headers: _authHeaders() });
      if (!res.ok) throw new Error((await res.json().catch(() => ({ detail: res.statusText }))).detail);
      return res.json();
    },
  },

  // Contratos
  contratos: {
    listar:   (params = {}) => req("GET",    "/contratos?" + new URLSearchParams(params)),
    listarTipo:(tipo)       => req("GET",    `/contratos?tipo_fornecimento=${tipo}`),
    detalhe:  (id)          => req("GET",    `/contratos/${id}`),
    criar:    (body)        => req("POST",   "/contratos", body),
    atualizar:(id, body)    => req("PATCH",  `/contratos/${id}`, body),
    excluir:  (id)          => req("DELETE", `/contratos/${id}`),
    bonusCalculado: (params = {}) => req("GET", "/contratos/bonus-calculado?" + new URLSearchParams(params), null, TIMEOUT_PESADO),
    bonusCalculadoPorMes: (params = {}) => req("GET", "/contratos/bonus-calculado-por-mes?" + new URLSearchParams(params), null, TIMEOUT_PESADO),
  },

  // Relatório de Faturamento por fornecedor — o bloco HTML é renderizado no
  // backend e injetado na tela; a mesma função que o gera monta a prévia do
  // modal e o corpo do e-mail, então tela e documento não podem divergir (ver
  // core/services/relatorio_render.py::montar_html).
  relatorioFornecedor: {
    // Devolve HTML, não JSON: req() não serve aqui.
    bloco: async (id, params = {}) => {
      const resp = await fetch(
        `/contratos/relatorio-fornecedor/${id}/bloco?` + new URLSearchParams(params),
        { headers: _authHeaders() });
      if (!resp.ok) throw new Error(await resp.text());
      return resp.text();
    },
    totais:   (params = {}) => req("GET", "/contratos/relatorio-fornecedor/totais?" + new URLSearchParams(params), null, TIMEOUT_PESADO),
    // Segundo plano: deixa a prévia de envio do período pronta no cache.
    aquecer:  (params = {}) => req("GET", "/contratos/relatorio-fornecedor/aquecer?" + new URLSearchParams(params), null, { ...TIMEOUT_PESADO, silencioso: true }),
    // Devolve o PDF, não JSON — daí o fetch direto como em bloco(). O nome do
    // arquivo vem no Content-Disposition, montado pelo backend com a mesma
    // regra do anexo do e-mail.
    exportar: async (id, params = {}) => {
      const resp = await fetch(
        `/contratos/relatorio-fornecedor/${id}/exportar?` + new URLSearchParams(params),
        { headers: _authHeaders() });
      if (!resp.ok) throw new Error(await resp.text());
      const cd = resp.headers.get('content-disposition') || '';
      const m = /filename="([^"]+)"/.exec(cd);
      // Partes que entraram no PDF único (faturamento, bonificacao, financeiro).
      const partes = (resp.headers.get('x-relatorio-partes') || 'faturamento').split(',');
      return { blob: await resp.blob(), nome: m ? m[1] : 'relatorio.pdf', partes };
    },
    totaisBonificacao: (params = {}) => req("GET", "/contratos/relatorio-fornecedor/totais-bonificacao?" + new URLSearchParams(params), null, TIMEOUT_PESADO),
    blocoBonificacao: async (id, params = {}) => {
      const resp = await fetch(
        `/contratos/relatorio-fornecedor/${id}/bloco-bonificacao?` + new URLSearchParams(params),
        { headers: _authHeaders() });
      if (!resp.ok) throw new Error(await resp.text());
      return resp.text();
    },
    // Silenciosa: o botão "✉ Enviar" mostra o próprio "Montando…".
    previa:   (id, params = {}) => req("GET", `/contratos/relatorio-fornecedor/${id}/previa?` + new URLSearchParams(params), null, { ...TIMEOUT_PESADO, silencioso: true }),
    // Resumo do relatorio financeiro anexo quando o periodo de corte muda no modal.
    previaFinanceiro: (id, params = {}) => req("GET", `/contratos/relatorio-fornecedor/${id}/previa-financeiro?` + new URLSearchParams(params), null, TIMEOUT_PESADO),
    email:    (id, body) => req("POST", `/contratos/relatorio-fornecedor/${id}/email`, body, TIMEOUT_PESADO),
    // Envio autonomo da aba Bonificacao — documento e rito proprios.
    previaBonificacao: (id, params = {}) => req("GET", `/contratos/relatorio-fornecedor/${id}/previa-bonificacao?` + new URLSearchParams(params), null, TIMEOUT_PESADO),
    // PDF do fechamento de bonificacao de UM fornecedor (o consolidado de todos
    // e' api.contratos.exportarBonificacaoPdf). Mesmo formato de exportar().
    exportarBonificacao: async (id, params = {}) => {
      const resp = await fetch(
        `/contratos/relatorio-fornecedor/${id}/exportar-bonificacao?` + new URLSearchParams(params),
        { headers: _authHeaders() });
      if (!resp.ok) throw new Error(await resp.text());
      const cd = resp.headers.get('content-disposition') || '';
      const m = /filename="([^"]+)"/.exec(cd);
      return { blob: await resp.blob(), nome: m ? m[1] : 'bonificacao.pdf' };
    },
    emailBonificacao:  (id, body) => req("POST", `/contratos/relatorio-fornecedor/${id}/email-bonificacao`, body, TIMEOUT_PESADO),
    whatsapp: (id, body) => req("POST", `/contratos/relatorio-fornecedor/${id}/whatsapp`, body, TIMEOUT_PESADO),
    confirmar:(envioId, status) => req("PATCH", `/contratos/relatorio-fornecedor/envios/${envioId}`, { status }),
    // Portal do Fornecedor (core/views/portal_fornecedor.py): publicar o mês,
    // a situação de cada fornecedor lá e o convite de primeiro acesso.
    publicarPortal: (id, body) => req("POST", `/contratos/relatorio-fornecedor/${id}/publicar-portal`, body, TIMEOUT_PESADO),
    convitePortal:  (id, body) => req("POST", `/contratos/relatorio-fornecedor/${id}/convite-portal`, body, TIMEOUT_PESADO),
    abrirPortal:    () => req("POST", `/contratos/portal-fornecedor/abrir`, {}),
    situacaoPortal: (params = {}) => req("GET", `/contratos/portal-fornecedor/situacao?` + new URLSearchParams(params), null, { ...TIMEOUT_PESADO, silencioso: true }),
  },

  // Fechamento de bonificação (aba Bonificação) — ver
  // core/services/fechamento_bonificacao.py.
  fechamentosBonif: {
    listar:      (params = {}) => req("GET", "/contratos/bonificacao-fechamentos?" + new URLSearchParams(params)),
    previa:      (params = {}) => req("GET", "/contratos/bonificacao-fechamentos/previa?" + new URLSearchParams(params), null, TIMEOUT_PESADO),
    fechar:      (body) => req("POST", "/contratos/bonificacao-fechamentos", body, TIMEOUT_PESADO),
    cancelar:    (id, motivo) => req("POST", `/contratos/bonificacao-fechamentos/${id}/cancelar`, { motivo }),
    reabrir:     (id, motivo) => req("POST", `/contratos/bonificacao-fechamentos/${id}/reabrir`, { motivo }),
    candidatas:  (itemId) => req("GET", `/contratos/bonificacao-fechamentos/pedidos/${itemId}/candidatas`),
    vincular:    (itemId, body) => req("POST", `/contratos/bonificacao-fechamentos/pedidos/${itemId}/vincular`, body),
    desvincular: (itemId) => req("POST", `/contratos/bonificacao-fechamentos/pedidos/${itemId}/desvincular`, {}),
    sugerir:     () => req("POST", "/contratos/bonificacao-fechamentos/sugerir", {}, TIMEOUT_PESADO),
  },

  // Custos mensais
  custosMensais: {
    listar:   (params = {}) => req("GET", "/custos-mensais?" + new URLSearchParams(params)),
    criar:    (body)        => req("POST", "/custos-mensais", body),
    atualizar:(id, body)    => req("PATCH", `/custos-mensais/${id}`, body),
    deletar:  (id)          => req("DELETE", `/custos-mensais/${id}`),
  },

  // Pedidos filhos
  pedidos: {
    listar:        (params = {})     => req("GET",    "/pedidos?" + new URLSearchParams(params)),
    criar:         (body)            => req("POST",   "/pedidos", body),
    detalhe:       (id)              => req("GET",    `/pedidos/${id}`),
    atualizar:     (id, body)        => req("PATCH",  `/pedidos/${id}`, body),
    excluir:       (id)              => req("DELETE", `/pedidos/${id}`),
    adicionarOrdem:(id, body)        => req("POST",   `/pedidos/${id}/ordens`, body),
    removerOrdem:  (id, ordemId)     => req("DELETE", `/pedidos/${id}/ordens/${ordemId}`),
  },

  // Projeções
  projecoes: {
    listar:        (params = {})          => req("GET",   "/projecoes?" + new URLSearchParams(params)),
    salvar:        (body)                 => req("POST",  "/projecoes", body),
    atualizar:     (id, body)             => req("PATCH", `/projecoes/${id}`, body),
    bulk:          (pedidoId, itens)      => req("POST",  `/projecoes/${pedidoId}/bulk`, itens),
    fy:            (anoBase, params = {}) => req("GET",   `/projecoes/fy/${anoBase}?` + new URLSearchParams(params), null, TIMEOUT_PESADO),
    // Modo "Todas": N safras num round trip. Devolve { safras: [...] }, cada
    // item idêntico ao payload de fy() — é a mesma montagem no backend.
    fyMulti:       (safras, params = {}) => req("GET",   "/projecoes/fy-multi?" + new URLSearchParams({ ...params, safras: safras.join(",") }), null, TIMEOUT_PESADO),
    volumesFuturosPorContrato: (anoBase)  => req("GET",   `/projecoes/volumes-futuros-por-contrato/${anoBase}`),
    salvarCampo:   (pedidoId, body)      => req("POST",  `/projecoes/${pedidoId}/salvar-campo`, body),
    // Linha "Projeção de fechamento" (só acompanhamento): {mes, ano, valor}.
    salvarFechamento: (pedidoId, body)   => req("POST",  `/projecoes/${pedidoId}/fechamento`, body),
    grade:         ()                    => req("GET",   "/projecoes/grade"),
    gradeAdd:               (pid)                    => req("POST",  "/projecoes/grade/adicionar", { pedido_filho_id: pid }),
    gradeRem:               (pid)                    => req("DELETE",`/projecoes/grade/${pid}`),
    realizadosNaoProjetados:(mes, ano, anoBase)      => req("GET",   `/projecoes/kob1-nao-projetados?mes=${mes}&ano=${ano}&ano_base=${anoBase}`),
    recalcularRealizados:   (anoBase)                => req("POST",  `/projecoes/recalcular-realizados`, { ano_base: anoBase }),
    fecharMes:              (mes, ano, elementos = []) => req("POST",  `/projecoes/fechar-mes`, { mes, ano, elementos }),
    reabrirMes:             (mes, ano)                 => req("POST",  `/projecoes/reabrir-mes`, { mes, ano }),
    distribuirSaldoProjetado: (dryRun = true)  => req("POST",  `/projecoes/distribuir-saldo-projetado`, { dry_run: dryRun }),
  },

  // KOB1
  kob1: {
    historico:            ()            => req("GET",    "/kob1/historico"),
    dados:                (params = {}) => req("GET",    "/kob1/dados?" + new URLSearchParams(params), null, TIMEOUT_PESADO),
    classesNaoMapeadas:   ()            => req("GET",    "/kob1/classes-nao-mapeadas"),
    ordensNaoCadastradas: (params = {}) => req("GET",    "/kob1/ordens-nao-cadastradas?" + new URLSearchParams(params)),
    valoresNegativos:     ()            => req("GET",    "/kob1/valores-negativos"),
    limpar:               (params={})   => req("DELETE", "/kob1/limpar?" + new URLSearchParams(params), null, REMOCAO),
    previaOrdens:         (ordens)      => req("GET",    "/kob1/previa-ordens?" + new URLSearchParams({ ordens })),
    async importar(arquivo) {
      const form = new FormData();
      form.append("arquivo", arquivo);
      const res = await fetch(`${BASE}/kob1/importar`, { method: "POST", body: form, headers: _authHeaders() });
      if (!res.ok) throw new Error((await res.json().catch(() => ({detail: res.statusText}))).detail);
      return _resultado(res);
    },
  },

  fbl1n: {
    historico: ()            => req("GET",    "/fbl1n/historico"),
    // Aba Financeiro de Gestão de Contratos — mesma base, agrupada por fornecedor.
    financeiro:      (params = {}) => req("GET", "/fbl1n/financeiro?" + new URLSearchParams(params), null, TIMEOUT_PESADO),
    financeiroNotas: (conta, params = {}) => req("GET", `/fbl1n/financeiro/${conta}?` + new URLSearchParams(params), null, TIMEOUT_PESADO),
    // Relatorio Financeiro de UM fornecedor: previa do modal, PDF e rascunho no
    // Outlook. O POST leva os filtros na query string, como os GETs, para o
    // recorte sair da mesma funcao no backend.
    financeiroPrevia: (conta, params = {}) => req("GET", `/fbl1n/financeiro/${conta}/previa?` + new URLSearchParams(params), null, TIMEOUT_PESADO),
    financeiroEmail:  (conta, params, body) => req("POST", `/fbl1n/financeiro/${conta}/email?` + new URLSearchParams(params), body, TIMEOUT_PESADO),
    financeiroExportar: async (conta, params = {}) => {
      const resp = await fetch(`${BASE}/fbl1n/financeiro/${conta}/exportar?` + new URLSearchParams(params),
                               { headers: _authHeaders() });
      if (!resp.ok) throw new Error(await resp.text());
      const cd = resp.headers.get('content-disposition') || '';
      const m = /filename="([^"]+)"/.exec(cd);
      return { blob: await resp.blob(), nome: m ? m[1] : 'financeiro.pdf' };
    },
    dados:     (params = {}) => req("GET",    "/fbl1n/dados?" + new URLSearchParams(params), null, TIMEOUT_PESADO),
    limpar:    (params = {}) => req("DELETE", "/fbl1n/limpar?" + new URLSearchParams(params), null, REMOCAO),
    async importar(arquivo) {
      const form = new FormData();
      form.append("arquivo", arquivo);
      const res = await fetch(`${BASE}/fbl1n/importar`, { method: "POST", body: form, headers: _authHeaders() });
      if (!res.ok) throw new Error((await res.json().catch(() => ({detail: res.statusText}))).detail);
      return _resultado(res);
    },
  },

  // ZMM172 — contratos de compra × pedidos (fotografia da posição no SAP)
  zmm172: {
    historico: ()            => req("GET",    "/zmm172/historico"),
    dados:     (params = {}) => req("GET",    "/zmm172/dados?" + new URLSearchParams(params), null, TIMEOUT_PESADO),
    limpar:    ()            => req("DELETE", "/zmm172/limpar", null, REMOCAO),
    // Cadastro a partir da ZMM172 (pedidos sem cadastro, ordens pela KOB1 e
    // divergências do cadastro) — ver core/services/zmm172_cadastro.py.
    pendentes:         (historico) => req("GET",  "/zmm172/pendentes?" + new URLSearchParams(historico ? { historico: 1 } : {}), null, TIMEOUT_PESADO),
    cadastrar:         (itens)     => req("POST", "/zmm172/cadastrar", { itens }, TIMEOUT_PESADO),
    vincularOrdens:    ()          => req("POST", "/zmm172/vincular-ordens", {}, TIMEOUT_PESADO),
    divergencias:      ()          => req("GET",  "/zmm172/divergencias", null, TIMEOUT_PESADO),
    aplicarDivergencias: (itens)   => req("POST", "/zmm172/divergencias/aplicar", { itens }, TIMEOUT_PESADO),
    async importar(arquivo) {
      const form = new FormData();
      form.append("arquivo", arquivo);
      const res = await fetch(`${BASE}/zmm172/importar`, { method: "POST", body: form, headers: _authHeaders() });
      if (!res.ok) throw new Error((await res.json().catch(() => ({detail: res.statusText}))).detail);
      return _resultado(res);
    },
  },

  // Medição Clientes (volume medido pelos clientes externos) — ver core/views/medicao_clientes.py
  medicaoClientes: {
    historico: ()            => req("GET",    "/medicao-clientes/historico"),
    dados:     (params = {}) => req("GET",    "/medicao-clientes/dados?" + new URLSearchParams(params), null, TIMEOUT_PESADO),
    limpar:    ()            => req("DELETE", "/medicao-clientes/limpar", null, REMOCAO),
    async importar(arquivo) {
      const form = new FormData();
      form.append("arquivo", arquivo);
      const res = await fetch(`${BASE}/medicao-clientes/importar`, { method: "POST", body: form, headers: _authHeaders() });
      if (!res.ok) throw new Error((await res.json().catch(() => ({detail: res.statusText}))).detail);
      return _resultado(res);
    },
  },

  // Romaneios do SGF (talhão de cada carga) — ver core/views/sgf.py
  // Painel "Atualização das bases" (core/views/suite_bases.py)
  // Fila de gravação: quando cada base foi importada (frescor nas telas).
  operacoes: {
    bases: () => req("GET", "/operacoes/bases", null, { silencioso: true }),
  },
  suite: {
    painel:      ()      => req("GET",  "/suite/"),
    // Leve e silencioso: chamado a cada 2 s enquanto roda (sem o Agendador).
    acompanhar:  ()      => req("GET",  "/suite/acompanhar", null, { silencioso: true }),
    // Indicador do menu, de qualquer tela: leve, silencioso e com timeout curto.
    status:      ()      => req("GET",  "/suite/status", null, { silencioso: true, timeoutMs: 10000 }),
    executar:    (etapas) => req("POST", "/suite/executar", { etapas }),
    configurar:  (dados) => req("POST", "/suite/configurar", dados),
    agendamento: (dados) => req("POST", "/suite/agendamento", dados),
  },
  sgf: {
    historico: ()            => req("GET",    "/sgf/historico", null, TIMEOUT_PESADO),
    dados:     (params = {}) => req("GET",    "/sgf/dados?" + new URLSearchParams(params), null, TIMEOUT_PESADO),
    analise:   (params = {}) => req("GET",    "/sgf/analise?" + new URLSearchParams(params), null, TIMEOUT_PESADO),
    // Sem params: a base inteira. Com data_inicio/data_fim (emissão) e projeto: só eles.
    limpar:    (params = {}) => req("DELETE", "/sgf/limpar?" + new URLSearchParams(params), null, REMOCAO),
    limparPrevia: (params)   => req("GET",    "/sgf/limpar-previa?" + new URLSearchParams(params)),
    async importar(arquivo) {
      const form = new FormData();
      form.append("arquivo", arquivo);
      const res = await fetch(`${BASE}/sgf/importar`, { method: "POST", body: form, headers: _authHeaders() });
      if (!res.ok) throw new Error((await res.json().catch(() => ({detail: res.statusText}))).detail);
      return _resultado(res);
    },
  },


  // Análises
  analises: {
    mes:                (params = {})          => req("GET", "/analises/mes?"      + new URLSearchParams(params), null, TIMEOUT_PESADO),
    fy:                 (anoBase, params = {}) => req("GET", `/analises/fy/${anoBase}?` + new URLSearchParams(params), null, TIMEOUT_PESADO),
    pedido:             (id, params = {})      => req("GET", `/analises/pedido/${id}?`   + new URLSearchParams(params)),
    topLancamentos:     (id, params = {})      => req("GET", `/analises/pedido/${id}/top-lancamentos?` + new URLSearchParams(params)),
    conversaoMateriais: ()                     => req("GET", "/analises/conversao-materiais"),
    resumoContratos:    (params = {})          => req("GET", "/analises/resumo-contratos?" + new URLSearchParams(params)),
    zcp015:             (params = {})          => req("GET", "/analises/zcp015?"   + new URLSearchParams(params), null, TIMEOUT_PESADO),
    zsd033n:            (params = {})          => req("GET", "/analises/zsd033n?"  + new URLSearchParams(params), null, TIMEOUT_PESADO),
    zsd033nRealizado:   (anoBase)              => req("GET", `/analises/zsd033n-realizado?ano_base=${anoBase}`),
    zsd033nDiario:      (sap, mes, ano)        => req("GET", `/analises/zsd033n-diario?contrato_sap=${encodeURIComponent(sap)}&mes=${mes}&ano=${ano}`),
    zsd033nContratos:   (params = {})          => req("GET", "/analises/zsd033n-contratos?" + new URLSearchParams(params)),
    zcp015PedidosNaoCadastrados: (params = {}) => req("GET", "/analises/zcp015-pedidos?" + new URLSearchParams(params)),
  },

  // Health

  // ── FS FLORESTAL ─────────────────────────────────────────────────────────

  materiais: {
    entradas:      (p={}) => req("GET",    "/materiais/entrada?" + new URLSearchParams(p)),
    criarEntrada:  (b)    => req("POST",   "/materiais/entrada", b),
    editarEntrada: (cod,b)=> req("PATCH",  `/materiais/entrada/${cod}`, b),
    deletarEntrada:(cod)  => req("DELETE", `/materiais/entrada/${cod}`),
    gruposEntrada: ()     => req("GET",    "/materiais/grupos-entrada"),
    vendas:        (p={}) => req("GET",    "/materiais/venda?"   + new URLSearchParams(p)),
    criarVenda:    (b)    => req("POST",   "/materiais/venda", b),
    editarVenda:   (cod,b)=> req("PATCH",  `/materiais/venda/${cod}`, b),
    deletarVenda:  (cod)  => req("DELETE", `/materiais/venda/${cod}`),
    classesCusto:       (p={}) => req("GET",    "/materiais/classes-custo?" + new URLSearchParams(p)),
    criarClasseCusto:   (b)    => req("POST",   "/materiais/classes-custo", b),
    editarClasseCusto:  (cod,b)=> req("PATCH",  `/materiais/classes-custo/${cod}`, b),
    deletarClasseCusto: (cod)  => req("DELETE", `/materiais/classes-custo/${cod}`),
    contasContabeis:    (p={}) => req("GET",    "/materiais/contas-contabeis?" + new URLSearchParams(p)),
    criarContaContabil: (b)    => req("POST",   "/materiais/contas-contabeis", b),
    editarContaContabil:(cod,b)=> req("PATCH",  `/materiais/contas-contabeis/${cod}`, b),
    deletarContaContabil:(cod) => req("DELETE", `/materiais/contas-contabeis/${cod}`),
  },

  clientes: {
    listar:   (p={}) => req("GET",    "/clientes?" + new URLSearchParams(p)),
    criar:    (b)    => req("POST",   "/clientes", b),
    detalhe:  (id)   => req("GET",    `/clientes/${id}`),
    atualizar:(id,b) => req("PATCH",  `/clientes/${id}`, b),
    excluir:  (id)   => req("DELETE", `/clientes/${id}`),
  },

  florestal: {
    jurListar:   (p={}) => req("GET",    "/florestal/jur?"     + new URLSearchParams(p)),
    jurCriar:    (b)    => req("POST",   "/florestal/jur", b),
    jurDetalhe:  (id)   => req("GET",    `/florestal/jur/${id}`),
    jurAtualizar:(id,b) => req("PATCH",  `/florestal/jur/${id}`, b),
    jurExcluir:  (id)   => req("DELETE", `/florestal/jur/${id}`),
    jurSaldo:    (id, p={}) => req("GET", `/florestal/jur/${id}/saldo?` + new URLSearchParams(p)),
    // Relatório "Operação de Colheita" (core/views/florestal.py::colheita)
    colheita:    (p={})     => req("GET", "/florestal/colheita?" + new URLSearchParams(p), null, TIMEOUT_PESADO),
    // Relatório "Carregamento" e o botão que sincroniza com a aplicação online
    // (core/views/florestal.py::carregamento / ponte_sincronizar).
    carregamento:       (p={}) => req("GET", "/carregamento/?" + new URLSearchParams(p), null, TIMEOUT_PESADO),
    sincronizarOnline:  ()     => req("POST", "/carregamento/sincronizar-online", {}, { timeoutMs: 180000 }),
    enderecoOnline:     ()     => req("GET", "/carregamento/endereco-online"),
    abrirPortal:        ()     => req("POST", "/carregamento/abrir-portal", {}),
    // Aba "Descarga Clientes" (core/views/florestal.py::descarga_clientes).
    descargaClientes:   (p={}) => req("GET", "/carregamento/descarga-clientes?" + new URLSearchParams(p), null, TIMEOUT_PESADO),
    // Notas do talhão em Excel ({jur, talhao, status?}); devolve o arquivo.
    colheitaNotasXlsx: async (p={}) => {
      const resp = await fetch(`${BASE}/florestal/colheita?` + new URLSearchParams({ ...p, formato: 'xlsx' }),
        { headers: _authHeaders() });
      if (!resp.ok) throw new Error(await resp.text());
      const m = /filename="([^"]+)"/.exec(resp.headers.get('content-disposition') || '');
      return { blob: await resp.blob(), nome: m ? m[1] : 'notas_talhao.xlsx' };
    },
    // Relatório completo de UMA fazenda em Excel ({jur}); devolve o arquivo
    // (core/services/relatorio_fazenda.py).
    colheitaRelatorioXlsx: async (p={}) => {
      const resp = await fetch(`${BASE}/florestal/colheita/relatorio?` + new URLSearchParams(p),
        { headers: _authHeaders() });
      if (!resp.ok) {
        let msg = await resp.text();
        try { msg = JSON.parse(msg).detail || msg; } catch { /* texto puro */ }
        throw new Error(msg);
      }
      const m = /filename="([^"]+)"/.exec(resp.headers.get('content-disposition') || '');
      return { blob: await resp.blob(), nome: m ? m[1] : 'relatorio_fazenda.xlsx' };
    },
    vendaListar:   (p={}) => req("GET",    "/florestal/venda?"   + new URLSearchParams(p)),
    vendaCriar:    (b)    => req("POST",   "/florestal/venda", b),
    vendaAtualizar:(id,b) => req("PATCH",  `/florestal/venda/${id}`, b),
    vendaExcluir:  (id)   => req("DELETE", `/florestal/venda/${id}`),
  },

  romaneios: {
    zcp015Historico:  () => req("GET", "/romaneios/zcp015/historico"),
    zcp015Progresso:  () => req("GET", "/romaneios/zcp015/progresso"),
    zcp015VolumesPorPedido: (params = {}) => req("GET", "/romaneios/zcp015/volumes-por-pedido?" + new URLSearchParams(params), null, TIMEOUT_PESADO),
    zcp015VolumesPorPedidoMes: (params = {}) => req("GET", "/romaneios/zcp015/volumes-por-pedido-mes?" + new URLSearchParams(params), null, TIMEOUT_PESADO),
    zcp015RecebimentoDiario: (params = {}) => req("GET", "/romaneios/zcp015/recebimento-diario?" + new URLSearchParams(params), null, TIMEOUT_PESADO),
    // PNG do 📷 Print: converte o PDF que acabou de ser gravado em C:\Temp.
    zcp015RecebimentoImagem: () => req("GET", "/romaneios/zcp015/recebimento-diario/imagem", null, { timeoutMs: 120000, silencioso: true }),
    zcp015VolumesPorContrato: () => req("GET", "/romaneios/zcp015/volumes-por-contrato", null, TIMEOUT_PESADO),
    zcp015TransportadorasPorPedido: (params = {}) => req("GET", "/romaneios/zcp015/transportadoras-por-pedido?" + new URLSearchParams(params)),
    zcp015NotasFiscaisPorPedido: (params = {}) => req("GET", "/romaneios/zcp015/notas-fiscais-por-pedido?" + new URLSearchParams(params)),
    zcp015Contagem: (params = {}) => req("GET",    "/romaneios/zcp015/contagem-mes?" + new URLSearchParams(params)),
    zcp015Limpar:   (params = {}) => req("DELETE", "/romaneios/zcp015/limpar?" + new URLSearchParams(params), null, REMOCAO),
    zsd033nHistorico: () => req("GET", "/romaneios/zsd033n/historico"),
    zsd033nProgresso: () => req("GET", "/romaneios/zsd033n/progresso"),
    zsd033nContagem: (params = {}) => req("GET",    "/romaneios/zsd033n/contagem-mes?" + new URLSearchParams(params)),
    zsd033nLimpar:   (params = {}) => req("DELETE", "/romaneios/zsd033n/limpar?" + new URLSearchParams(params), null, REMOCAO),
    async importarZCP015(arquivo) {
      const form = new FormData(); form.append("arquivo", arquivo);
      const res = await fetch(`${BASE}/romaneios/zcp015/importar`, { method:"POST", body:form, headers: _authHeaders() });
      if (!res.ok) throw new Error((await res.json().catch(()=>({detail:res.statusText}))).detail);
      return _resultado(res);
    },
    // Mesmo endpoint do importarZCP015, mas mandando o caminho no disco em vez
    // do arquivo: o backend roda local e abre o .xlsx direto.
    async importarZCP015DeCaminho(caminho) {
      const form = new FormData(); form.append("caminho", caminho);
      const res = await fetch(`${BASE}/romaneios/zcp015/importar`, { method:"POST", body:form, headers: _authHeaders() });
      if (!res.ok) throw new Error((await res.json().catch(()=>({detail:res.statusText}))).detail);
      return _resultado(res);
    },
    async importarZSD033N(arquivo) {
      const form = new FormData(); form.append("arquivo", arquivo);
      const res = await fetch(`${BASE}/romaneios/zsd033n/importar`, { method:"POST", body:form, headers: _authHeaders() });
      if (!res.ok) throw new Error((await res.json().catch(()=>({detail:res.statusText}))).detail);
      return _resultado(res);
    },
  },

  importar: {
    async _post(endpoint, arquivo) {
      const form = new FormData(); form.append("arquivo", arquivo);
      const res = await fetch(`${BASE}/${endpoint}`, { method: "POST", body: form, headers: _authHeaders() });
      if (!res.ok) throw new Error((await res.json().catch(()=>({detail:res.statusText}))).detail);
      return res.json();
    },
    template:     (a) => api.importar._post("importar/template", a),
    contratosSAP: (a) => api.importar._post("importar/contratos-sap", a),
    clientes:     (a) => api.importar._post("importar/clientes", a),
    materiais:    (a) => api.importar._post("importar/materiais", a),
  },

  contratosVenda: {
    listar:   ()          => req("GET",    "/contratos-venda"),
    criar:    (b)         => req("POST",   "/contratos-venda", b),
    detalhe:  (id)        => req("GET",    `/contratos-venda/${id}`),
    atualizar:(id, b)     => req("PATCH",  `/contratos-venda/${id}`, b),
    excluir:  (id)        => req("DELETE", `/contratos-venda/${id}`),
    // Cadastro rápido a partir da ZSD033N (core/services/zsd033n_cadastro.py)
    pendentesZsd033n: (params = {}) => req("GET", "/contratos-venda/pendentes-zsd033n?" + new URLSearchParams(params)),
    cadastrarZsd033n: (itens)       => req("POST", "/contratos-venda/cadastrar-zsd033n", { itens }),
  },

  contratosVendaComercial: {
    listar:   ()      => req("GET",    "/contratos-venda-comercial"),
    criar:    (b)     => req("POST",   "/contratos-venda-comercial", b),
    detalhe:  (id)    => req("GET",    `/contratos-venda-comercial/${id}`),
    atualizar:(id, b) => req("PATCH",  `/contratos-venda-comercial/${id}`, b),
    excluir:  (id)    => req("DELETE", `/contratos-venda-comercial/${id}`),
  },

  contratosTroca: {
    listar:   (p={}) => req("GET",    "/contratos-troca?" + new URLSearchParams(p)),
    criar:    (b)    => req("POST",   "/contratos-troca", b),
    atualizar:(id,b) => req("PATCH",  `/contratos-troca/${id}`, b),
    excluir:  (id)   => req("DELETE", `/contratos-troca/${id}`),
  },

  fatoresConversao: {
    listar:   (p={}) => req("GET",    "/fatores-conversao-florestal?" + new URLSearchParams(p)),
    criar:    (b)    => req("POST",   "/fatores-conversao-florestal", b),
    atualizar:(id,b) => req("PATCH",  `/fatores-conversao-florestal/${id}`, b),
    excluir:  (id)   => req("DELETE", `/fatores-conversao-florestal/${id}`),
  },

  prestacaoServico: {
    listar:        (p={}) => req("GET",    "/prestacao-servico?" + new URLSearchParams(p)),
    criar:         (b)    => req("POST",   "/prestacao-servico", b),
    detalhe:       (id)   => req("GET",    `/prestacao-servico/${id}`),
    atualizar:     (id,b) => req("PATCH",  `/prestacao-servico/${id}`, b),
    excluir:       (id)   => req("DELETE", `/prestacao-servico/${id}`),
    adicionarAlvo: (id,b) => req("POST",   `/prestacao-servico/${id}/alvos`, b),
    removerAlvo:   (id,a) => req("DELETE", `/prestacao-servico/${id}/alvos/${a}`),
  },

  tarifaFrete: {
    listar:    (p={}) => req("GET",    "/tabela-frete?" + new URLSearchParams(p)),
    criar:     (b)    => req("POST",   "/tabela-frete", b),
    atualizar: (id,b) => req("PATCH",  `/tabela-frete/${id}`, b),
    excluir:   (id)   => req("DELETE", `/tabela-frete/${id}`),
    // ZLES018 (core/services/zles018.py): a prévia só lê; importar grava pela fila.
    previaZles018:   (arquivo) => _enviarZles018("previa", arquivo),
    importarZles018: (arquivo) => _enviarZles018("importar", arquivo),
  },

  health: () => req("GET", "/health"),
  limparCache: () => req("POST", "/cache/limpar"),
  // Botão "Atualizar" — puxa cópia fresca do banco de rede pra cópia local
  // usada nas leituras (ver core/db_sync.py). Timeout maior: é uma cópia de
  // arquivo inteiro pela rede/VPN, não uma query — pode legitimamente
  // demorar mais que o padrão de 15s.
  sincronizarBanco: () => req("POST", "/db/sincronizar", null, { timeoutMs: 60000 }),
  sincronizarProgresso: () => req("GET", "/db/sincronizar/progresso"),

  auth: {
    login:  (email, senha) => req("POST", "/auth/login", { email, senha }),
    me:     ()             => req("GET",  "/auth/me"),
    logout: ()             => req("POST", "/auth/logout"),
  },
};
