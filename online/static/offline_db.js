/*
 * Armazenamento do celular para o uso sem sinal (13/12/2026) — o mesmo
 * arquivo roda na página (window.CampoFila) e no service worker
 * (self.CampoFila, via importScripts).
 *
 * IndexedDB "portal-campo":
 *  - kv:   "dados" (o que o app de campo usa sem sinal: /campo/dados/),
 *          "usuario" (de quem são os dados), "csrf" (para o service worker
 *          enviar sem a página aberta);
 *  - fila: apontamentos e tickets gravados no celular, um por uuid, com a
 *          foto (Blob). Estados: aguardando → enviando → ok | recusado;
 *          "erro" = não deu para enviar agora (tenta de novo sozinho).
 *
 * enviarPendentes(): manda a fila do usuário atual, um por vez. O servidor
 * grava cada uuid uma vez só (repetição devolve a mesma resposta), então
 * mandar de novo depois de o sinal cair no meio nunca duplica.
 */
(function (raiz) {
  const NOME = 'portal-campo';
  const GUARDAR_DIAS = 7;            // enviados/recusados somem da lista depois disto
  let _db = null;

  function abrir() {
    if (_db) return Promise.resolve(_db);
    return new Promise((ok, falha) => {
      const r = indexedDB.open(NOME, 1);
      r.onupgradeneeded = () => {
        const db = r.result;
        if (!db.objectStoreNames.contains('kv')) db.createObjectStore('kv');
        if (!db.objectStoreNames.contains('fila')) db.createObjectStore('fila', { keyPath: 'uuid' });
      };
      r.onsuccess = () => { _db = r.result; _db.onversionchange = () => { _db.close(); _db = null; }; ok(_db); };
      r.onerror = () => falha(r.error);
    });
  }

  function tx(loja, modo, fn) {
    return abrir().then(db => new Promise((ok, falha) => {
      const t = db.transaction(loja, modo);
      const s = t.objectStore(loja);
      let resultado;
      Promise.resolve(fn(s)).then(r => { resultado = r; });
      t.oncomplete = () => ok(resultado);
      t.onerror = () => falha(t.error);
      t.onabort = () => falha(t.error);
    }));
  }

  function pedido(r) {
    return new Promise((ok, falha) => { r.onsuccess = () => ok(r.result); r.onerror = () => falha(r.error); });
  }

  const kv = {
    ler: k => tx('kv', 'readonly', s => pedido(s.get(k))),
    gravar: (k, v) => tx('kv', 'readwrite', s => { s.put(v, k); }),
    apagar: k => tx('kv', 'readwrite', s => { s.delete(k); }),
  };

  const fila = {
    listar: () => tx('fila', 'readonly', s => pedido(s.getAll())),
    ler: uuid => tx('fila', 'readonly', s => pedido(s.get(uuid))),
    gravar: item => tx('fila', 'readwrite', s => { s.put(item); }).then(avisar),
    async mudar(uuid, mudancas) {
      const item = await fila.ler(uuid);
      if (!item) return null;
      Object.assign(item, mudancas);
      await tx('fila', 'readwrite', s => { s.put(item); });
      avisar();
      return item;
    },
    remover: uuid => tx('fila', 'readwrite', s => { s.delete(uuid); }).then(avisar),
  };

  // Página e service worker ficam sabendo quando a fila muda.
  let canal = null;
  try { canal = new BroadcastChannel('fila-campo'); } catch (e) { /* navegador antigo */ }
  function avisar() { try { canal && canal.postMessage('mudou'); } catch (e) { /* fechado */ } }

  function novoUuid() {
    if (raiz.crypto && crypto.randomUUID) return crypto.randomUUID();
    return 'x' + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 12);
  }

  const PENDENTE = ['aguardando', 'erro', 'enviando'];

  async function enviarUm(item, csrf) {
    const dados = new FormData();
    Object.entries(item.campos || {}).forEach(([k, v]) => { if (v !== null && v !== undefined) dados.append(k, v); });
    if (item.foto) dados.append('foto', item.foto, item.nome_foto || 'foto.jpg');
    const r = await fetch(item.url, {
      method: 'POST', body: dados, credentials: 'same-origin',
      headers: { 'X-CSRFToken': csrf || '', 'X-Requested-With': 'fetch' },
    });
    const tipo = r.headers.get('content-type') || '';
    if (r.redirected || !tipo.includes('json')) {
      // Sessão vencida (foi para o login) ou bloqueio (403 sem JSON).
      return { parar: true, estado: 'erro', erro: 'Entre de novo no Portal para enviar (a sessão venceu).' };
    }
    const d = await r.json().catch(() => ({}));
    if (r.status === 400) return { estado: 'recusado', resposta: { ok: false, mensagem: d.detail || 'Envio inválido.' } };
    if (r.status === 403) return { parar: true, estado: 'erro', erro: d.detail || 'Sem permissão: entre de novo no Portal.' };
    if (!r.ok) return { estado: 'erro', erro: `O servidor não respondeu (erro ${r.status}). Tenta de novo sozinho.` };
    return { estado: d.ok ? 'ok' : 'recusado', resposta: d };
  }

  let enviando = false;
  async function _enviarPendentes() {
    const usuario = await kv.ler('usuario');
    const csrf = await kv.ler('csrf');
    const itens = (await fila.listar())
      .filter(i => i.usuario === usuario && PENDENTE.includes(i.estado))
      .filter(i => i.estado !== 'enviando' || Date.now() - (i.tentou_em || 0) > 120000)
      .sort((a, b) => (a.criado_em || '').localeCompare(b.criado_em || ''));
    const resumo = { enviados: 0, recusados: 0, semRede: false, restam: 0 };
    for (const item of itens) {
      await fila.mudar(item.uuid, { estado: 'enviando', tentou_em: Date.now(), tentativas: (item.tentativas || 0) + 1 });
      let r;
      try {
        r = await enviarUm(item, csrf);
      } catch (e) {
        // Sem rede (ou caiu no meio): volta para a fila.
        await fila.mudar(item.uuid, { estado: 'aguardando', erro: 'Sem sinal: envia sozinho quando voltar.' });
        resumo.semRede = true;
        break;
      }
      const mudanca = { estado: r.estado, erro: r.erro || '' };
      if (r.resposta) {
        mudanca.resposta = r.resposta;
        mudanca.enviado_em = new Date().toISOString();
        mudanca.foto = null;         // já está no servidor
      }
      await fila.mudar(item.uuid, mudanca);
      if (r.estado === 'ok') resumo.enviados++;
      if (r.estado === 'recusado') resumo.recusados++;
      if (r.parar) break;
    }
    resumo.restam = (await fila.listar()).filter(i => i.usuario === usuario && PENDENTE.includes(i.estado)).length;
    await limparAntigos();
    return resumo;
  }

  function enviarPendentes() {
    if (enviando) return Promise.resolve({ ocupado: true });
    const rodar = async () => {
      enviando = true;
      try { return await _enviarPendentes(); } finally { enviando = false; }
    };
    // Página e service worker podem tentar ao mesmo tempo: um por vez.
    if (raiz.navigator && navigator.locks && navigator.locks.request) {
      return navigator.locks.request('fila-campo', { ifAvailable: true }, lock => (lock ? rodar() : { ocupado: true }));
    }
    return rodar();
  }

  async function limparAntigos() {
    const limite = Date.now() - GUARDAR_DIAS * 86400000;
    for (const i of await fila.listar()) {
      if ((i.estado === 'ok' || i.descartado) && Date.parse(i.enviado_em || i.criado_em) < limite) await fila.remover(i.uuid);
    }
  }

  async function pendentesDoUsuario() {
    const usuario = await kv.ler('usuario');
    return (await fila.listar()).filter(i => i.usuario === usuario && PENDENTE.includes(i.estado));
  }

  // Ao sair do Portal: os dados e as páginas guardadas saem do celular. A
  // fila fica (é de quem a gravou e só é enviada quando ele entrar de novo).
  async function limparAoSair() {
    await kv.apagar('dados');
    await kv.apagar('usuario');
    await kv.apagar('csrf');
  }

  raiz.CampoFila = { abrir, kv, fila, novoUuid, enviarPendentes, pendentesDoUsuario, limparAoSair, PENDENTE };
})(typeof self !== 'undefined' ? self : window);
