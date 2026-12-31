/*
 * Service worker do Portal de Campo (uso sem sinal — 13/12/2026).
 * Servido em /sw.js por offline/views.py::service_worker, que troca
 * __VERSAO__ e __ESTATICOS__ (mudou um arquivo do app, muda a versão).
 *
 * - Arquivos estáticos (?v=…): do cache; o que faltar vem da rede e fica.
 * - /campo/ (o app de campo): abre do cache na hora e atualiza por trás —
 *   os dados vêm do armazenamento do celular (IndexedDB), não da página.
 * - Outras páginas (GET): rede primeiro; sem resposta em alguns segundos,
 *   a cópia da última visita (a página mostra uma faixa com a data dela).
 *   Sem cópia: página "sem sinal" com o atalho para o app de campo.
 * - Formulário enviado (POST) sem sinal: página "sem sinal" em vez do erro
 *   do navegador. O que precisa funcionar sem sinal é o app de campo.
 * - Background Sync ("fila-campo"): manda a fila do app de campo mesmo com a
 *   página fechada (Chrome/Android), com o mesmo código da página.
 * - Mensagem "limpar" (ao sair do Portal): apaga as páginas guardadas.
 */
const VERSAO = '__VERSAO__';
const ESTATICOS = __ESTATICOS__;
const CACHE_ESTATICO = 'estatico-' + VERSAO;
const CACHE_PAGINAS = 'paginas';
const ESPERA_REDE_MS = 4000;
const NAO_GUARDAR = ['/entrar/', '/sair/', '/senha/', '/api/', '/campo/dados/', '/campo/enviar/', '/sw.js'];

importScripts(ESTATICOS.find(u => u.includes('offline_db.js')));

self.addEventListener('install', ev => {
  ev.waitUntil(caches.open(CACHE_ESTATICO)
    .then(c => Promise.all(ESTATICOS.map(u => c.add(new Request(u, { cache: 'reload' })).catch(() => null))))
    .then(() => self.skipWaiting()));
});

self.addEventListener('activate', ev => {
  ev.waitUntil(caches.keys()
    .then(nomes => Promise.all(nomes.filter(n => n.startsWith('estatico-') && n !== CACHE_ESTATICO)
      .map(n => caches.delete(n))))
    .then(() => self.clients.claim()));
});

function semSinal(titulo, texto) {
  const html = `<!doctype html><html lang="pt-br"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Sem sinal · Portal de Campo</title>
<link rel="stylesheet" href="${ESTATICOS.find(u => u.includes('online.css'))}"></head>
<body><main class="pagina"><div class="card sem-sinal">
<h1>${titulo}</h1><p>${texto}</p>
<p><a class="btn btn-primario btn-grande" href="/campo/">Abrir o app de campo</a></p>
<p class="muted pequeno">No app de campo dá para apontar carga e lançar ticket sem sinal: tudo é enviado sozinho quando o sinal voltar.</p>
<p><button class="btn" onclick="history.back()">Voltar</button> <button class="btn" onclick="location.reload()">Tentar de novo</button></p>
</div></main></body></html>`;
  return new Response(html, { status: 503, headers: { 'Content-Type': 'text/html; charset=utf-8' } });
}

function guardavel(url) {
  return url.origin === self.location.origin && !NAO_GUARDAR.some(p => url.pathname.startsWith(p));
}

async function daRede(req, ms) {
  const ctl = new AbortController();
  const t = ms ? setTimeout(() => ctl.abort(), ms) : null;
  try { return await fetch(req, { signal: ctl.signal }); } finally { if (t) clearTimeout(t); }
}

async function guardarPagina(req, resp) {
  // Só a página certa: redirecionada (ex.: sessão vencida → login) não vale.
  if (resp && resp.ok && !resp.redirected && resp.type === 'basic') {
    const c = await caches.open(CACHE_PAGINAS);
    await c.put(req.url, resp.clone());
  }
  return resp;
}

// Página servida da cópia do celular: marcada para a faixa "sem sinal"
// (templates/base.html) — a página não tem como saber sozinha.
async function marcarCopia(resp) {
  const txt = await resp.text();
  return new Response(txt.replace('<head>', '<head><meta name="servida-do-celular" content="1">'),
    { status: resp.status, statusText: resp.statusText, headers: resp.headers });
}

async function pagina(req) {
  const url = new URL(req.url);
  if (url.pathname === '/campo/') {
    // O app de campo: abre na hora (cache) e atualiza por trás.
    const guardada = await caches.match(req.url, { cacheName: CACHE_PAGINAS });
    const rede = daRede(req).then(r => guardarPagina(req, r)).catch(() => null);
    if (guardada) return guardada;
    return (await rede) || semSinal('Sem sinal', 'O app de campo ainda não foi aberto neste celular com sinal. Abra uma vez com sinal para ele funcionar sem.');
  }
  try {
    const r = await daRede(req, ESPERA_REDE_MS);
    return guardavel(url) ? guardarPagina(req, r) : r;
  } catch (e) {
    const guardada = await caches.match(req.url, { cacheName: CACHE_PAGINAS });
    if (guardada) return marcarCopia(guardada);
    // Sinal fraco: a rede pode ainda responder depois da espera.
    try { return await daRede(req, 20000); } catch (e2) { /* sem rede mesmo */ }
    return semSinal('Sem sinal', 'Esta página ainda não foi aberta neste celular com sinal, então não há cópia para mostrar.');
  }
}

self.addEventListener('fetch', ev => {
  const req = ev.request;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  if (req.method !== 'GET') {
    if (req.mode === 'navigate') {
      ev.respondWith(fetch(req).catch(() => semSinal('Sem sinal: não foi enviado',
        'Esta ação precisa de internet e não foi enviada. Volte e tente de novo quando tiver sinal.')));
    }
    return;
  }
  if (url.pathname.startsWith('/static/')) {
    ev.respondWith(caches.match(req, { ignoreVary: true }).then(achado => achado || fetch(req).then(r => {
      if (r.ok && url.search) caches.open(CACHE_ESTATICO).then(c => c.put(req, r.clone()));
      return r;
    })));
    return;
  }
  if (req.mode === 'navigate') {
    ev.respondWith(pagina(req));
  }
});

self.addEventListener('message', ev => {
  const d = ev.data || {};
  if (d.tipo === 'limpar') {
    ev.waitUntil(caches.delete(CACHE_PAGINAS));
  } else if (d.tipo === 'aquecer' && Array.isArray(d.urls)) {
    // Páginas do menu: guardadas com sinal, para abrir sem.
    ev.waitUntil(Promise.all(d.urls.map(u => {
      const url = new URL(u, self.location.origin);
      if (!guardavel(url)) return null;
      return daRede(new Request(url.href, { credentials: 'same-origin' }), 15000)
        .then(r => guardarPagina(new Request(url.href), r)).catch(() => null);
    })));
  }
});

self.addEventListener('sync', ev => {
  // Sem rede no meio: falha de propósito, para o navegador tentar de novo depois.
  if (ev.tag === 'fila-campo') {
    ev.waitUntil(self.CampoFila.enviarPendentes().then(r => { if (r && r.semRede) throw new Error('sem rede'); }));
  }
});
