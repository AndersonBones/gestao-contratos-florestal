// "Assinar aqui" com o certificado A1 (.pfx/.p12) — relatorios/assinatura_web.py.
//
// O navegador não acessa os certificados instalados no Windows, por isso a
// pessoa escolhe o arquivo e digita a senha. A CHAVE PRIVADA NUNCA SAI DAQUI:
//   1. o .pfx é aberto no navegador (node-forge, static/vendor);
//   2. só o certificado (público) vai ao servidor, que devolve os atributos
//      a assinar (o PDF ganha a página de assinatura lá);
//   3. os atributos são assinados aqui (RSA, SHA-256) e só a assinatura vai.
// No Edge e no Chrome o arquivo escolhido é lembrado (File System Access
// API, guardado no IndexedDB deste site); a senha nunca é guardada.
(function () {
  'use strict';
  const raiz = document.getElementById('assinar-aqui');
  if (!raiz || !window.forge) return;

  const $ = (id) => document.getElementById(id);
  const status = $('assinar-status');
  const nomeArq = $('cert-nome');
  const input = $('cert-arquivo');
  const senha = $('cert-senha');
  const btnEscolher = $('cert-escolher');
  const btnAssinar = $('cert-assinar');
  const temSeletor = typeof window.showOpenFilePicker === 'function';
  let handle = null;      // arquivo lembrado (Edge/Chrome)
  let arquivo = null;     // arquivo escolhido sem o seletor moderno

  function aviso(texto, tipo) {
    status.textContent = texto || '';
    status.className = 'assinar-status' + (tipo ? ' ' + tipo : '');
  }
  function mostrarNome(nome) {
    nomeArq.textContent = nome ? 'Certificado: ' + nome : 'Nenhum certificado escolhido';
    btnEscolher.textContent = nome ? 'Trocar o arquivo' : 'Escolher o arquivo do certificado';
  }

  // ── arquivo lembrado (IndexedDB) ──────────────────────────────────────────
  function banco() {
    return new Promise((ok, erro) => {
      const req = indexedDB.open('portal-fornecedor', 1);
      req.onupgradeneeded = () => req.result.createObjectStore('certificado');
      req.onsuccess = () => ok(req.result);
      req.onerror = () => erro(req.error);
    });
  }
  async function guardarHandle(h) {
    try {
      const db = await banco();
      db.transaction('certificado', 'readwrite').objectStore('certificado').put(h, 'pfx');
    } catch (e) { /* sem IndexedDB: só não lembra */ }
  }
  async function lerHandle() {
    try {
      const db = await banco();
      return await new Promise((ok) => {
        const req = db.transaction('certificado').objectStore('certificado').get('pfx');
        req.onsuccess = () => ok(req.result || null);
        req.onerror = () => ok(null);
      });
    } catch (e) { return null; }
  }

  async function escolher() {
    aviso('');
    if (temSeletor) {
      try {
        const [h] = await window.showOpenFilePicker({
          types: [{ description: 'Certificado digital A1', accept: { 'application/x-pkcs12': ['.pfx', '.p12'] } }],
          excludeAcceptAllOption: false, multiple: false,
        });
        handle = h; arquivo = null;
        mostrarNome(h.name);
        await guardarHandle(h);
        senha.focus();
      } catch (e) { /* cancelou */ }
    } else {
      input.click();
    }
  }
  input.addEventListener('change', () => {
    arquivo = input.files[0] || null; handle = null;
    mostrarNome(arquivo && arquivo.name);
    if (arquivo) senha.focus();
  });
  btnEscolher.addEventListener('click', escolher);

  async function obterArquivo() {
    if (handle) {
      let p = await handle.queryPermission({ mode: 'read' });
      if (p !== 'granted') p = await handle.requestPermission({ mode: 'read' });
      if (p !== 'granted') throw new Error('Sem permissão para ler o arquivo do certificado. Escolha o arquivo de novo.');
      return handle.getFile();
    }
    if (arquivo) return arquivo;
    throw new Error('Escolha o arquivo do certificado (.pfx ou .p12).');
  }

  // ── certificado ───────────────────────────────────────────────────────────
  function binario(buffer) {
    const bytes = new Uint8Array(buffer);
    let s = '';
    for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
    return s;
  }
  function abrirPfx(bin, senhaTexto) {
    let p12;
    try {
      p12 = forge.pkcs12.pkcs12FromAsn1(forge.asn1.fromDer(bin), false, senhaTexto);
    } catch (e) {
      throw new Error('Senha incorreta, ou o arquivo não é um certificado digital (.pfx/.p12).');
    }
    const o = forge.pki.oids;
    const chaves = [].concat(p12.getBags({ bagType: o.pkcs8ShroudedKeyBag })[o.pkcs8ShroudedKeyBag] || [],
                             p12.getBags({ bagType: o.keyBag })[o.keyBag] || []);
    const chave = chaves.length ? chaves[0].key : null;
    if (!chave) throw new Error('O arquivo não traz a chave do certificado. Exporte de novo com "exportar a chave privada".');
    if (!chave.n) throw new Error('Este tipo de certificado não é aceito para assinar aqui. Use o "Assinar no Adobe".');
    const bolsas = p12.getBags({ bagType: o.certBag })[o.certBag] || [];
    const der = (b) => forge.asn1.toDer(b.cert ? forge.pki.certificateToAsn1(b.cert) : b.asn1).getBytes();
    const titular = bolsas.find((b) => b.cert && b.cert.publicKey && b.cert.publicKey.n && b.cert.publicKey.n.equals(chave.n));
    if (!titular) throw new Error('O certificado da chave não está no arquivo.');
    const cadeia = [titular].concat(bolsas.filter((b) => b !== titular));
    return { chave, certificados: cadeia.map((b) => btoa(der(b))) };
  }

  async function postar(url, corpo) {
    const r = await fetch(url, {
      method: 'POST', credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': raiz.dataset.csrf },
      body: JSON.stringify(corpo),
    });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(d.detail || ('Erro ' + r.status));
    return d;
  }

  btnAssinar.addEventListener('click', async () => {
    if (!senha.value) { aviso('Digite a senha do certificado.', 'erro'); senha.focus(); return; }
    btnAssinar.disabled = btnEscolher.disabled = true;
    try {
      aviso('Abrindo o certificado…');
      const f = await obterArquivo();
      const cert = abrirPfx(binario(await f.arrayBuffer()), senha.value);
      senha.value = '';
      aviso('Preparando o documento…');
      const prep = await postar(raiz.dataset.preparar, { certificados: cert.certificados });
      if (!window.confirm('Assinar este relatório como ' + prep.titular + '?\n\nAo assinar, você concorda com o relatório publicado.')) {
        aviso('Assinatura cancelada.');
        return;
      }
      aviso('Assinando…');
      const md = forge.md.sha256.create();
      md.update(atob(prep.atributos));
      const assinatura = btoa(cert.chave.sign(md));
      await postar(raiz.dataset.concluir, { token: prep.token, assinatura });
      aviso('Assinado. Atualizando a página…', 'ok');
      window.location.reload();
    } catch (e) {
      aviso(e.message, 'erro');
    } finally {
      senha.value = '';
      btnAssinar.disabled = btnEscolher.disabled = false;
    }
  });

  // Arquivo lembrado de uma vez anterior (Edge/Chrome).
  if (temSeletor) {
    lerHandle().then((h) => { if (h) { handle = h; mostrarNome(h.name); } });
  }
  mostrarNome(null);
})();

// "Assinar no Adobe": arrastar o PDF assinado para a área envia o formulário.
(function () {
  'use strict';
  const zona = document.getElementById('zona-pdf');
  if (!zona) return;
  const input = zona.querySelector('input[type=file]');
  const form = zona.closest('form');
  const nome = document.getElementById('zona-pdf-nome');
  const mostrar = () => { nome.textContent = input.files[0] ? input.files[0].name : ''; };
  ['dragenter', 'dragover'].forEach((ev) => zona.addEventListener(ev, (e) => {
    e.preventDefault(); zona.classList.add('arrastando');
  }));
  ['dragleave', 'drop'].forEach((ev) => zona.addEventListener(ev, (e) => {
    e.preventDefault(); zona.classList.remove('arrastando');
  }));
  zona.addEventListener('drop', (e) => {
    if (e.dataTransfer.files.length) {
      input.files = e.dataTransfer.files;
      mostrar();
      form.requestSubmit();
    }
  });
  input.addEventListener('change', mostrar);
})();
