/*
 * Foto da placa do caminhão no apontamento.
 *
 * - Localização: o GPS do aparelho começa a ser lido quando a tela abre
 *   (alta precisão) e vai junto com a foto; o servidor grava a localização e
 *   a data/hora NA foto (EXIF + faixa impressa) e lê a placa. A localização
 *   NÃO é condição: sem ela, a foto vai do mesmo jeito (marcada "sem
 *   localização") e a placa é lida. O Chrome
 *   costuma esconder o pedido de permissão feito sem toque do usuário (vira
 *   um ícone na barra de endereço), então o pedido também é refeito no toque
 *   de "Tirar foto", "Câmera do celular" e do botão "Permitir localização";
 *   bloqueada antes, a tela explica como liberar.
 * - Câmera do app (getUserMedia): mede a luz da imagem e, se estiver escuro,
 *   liga a lanterna/flash sozinha (Android/Chrome); o botão Flash liga/desliga.
 *   Onde o navegador não controla o flash (iPhone), sugere a câmera nativa.
 * - "Câmera do celular": abre a câmera do sistema (com o flash dela).
 * Câmera e GPS exigem HTTPS (ou localhost).
 */
(function () {
  const bloco = document.getElementById('bloco-foto');
  if (!bloco) return;
  const url = bloco.dataset.url;
  const exige = bloco.dataset.exige === '1';
  const form = bloco.closest('form');
  const csrf = form.querySelector('input[name=csrfmiddlewaretoken]').value;
  const status = document.getElementById('foto-status');
  const gpsInfo = document.getElementById('gps-status');
  const previa = document.getElementById('foto-previa');
  const campoPlaca = document.getElementById('placa');
  const campoFoto = document.getElementById('foto_id');
  const infoPlaca = document.getElementById('placa-info');
  const btnFoto = document.getElementById('btn-foto');
  const inputNativa = document.getElementById('foto-nativa');
  const painel = document.getElementById('camera-placa');
  const video = document.getElementById('camera-placa-video');
  const btnCapturar = document.getElementById('camera-placa-capturar');
  const btnLuz = document.getElementById('camera-placa-luz');
  const avisoCam = document.getElementById('camera-placa-status');

  // ── Placa: validador — antiga (ABC1234) ou Mercosul (ABC1D23) ─────────────
  // (mesma regra do servidor: apontamento/placa.py::normalizar_placa)
  const ANTIGA = /^[A-Z]{3}[0-9]{4}$/, MERCOSUL = /^[A-Z]{3}[0-9][A-Z][0-9]{2}$/;
  function tipoPlaca(p) { return ANTIGA.test(p) ? 'antiga' : MERCOSUL.test(p) ? 'Mercosul' : null; }
  function validarPlaca() {
    const v = campoPlaca.value;
    const tipo = tipoPlaca(v);
    const msg = !v || tipo ? '' : (v.length < 7 ? 'A placa tem 7 caracteres.'
      : 'Placa inválida: use o formato antigo (ABC1234) ou Mercosul (ABC1D23).');
    campoPlaca.setCustomValidity(msg);
    campoPlaca.classList.toggle('invalido', !!msg && v.length === 7);
    return tipo;
  }
  campoPlaca.addEventListener('input', () => {
    const p = campoPlaca.selectionStart;
    campoPlaca.value = campoPlaca.value.toUpperCase().replace(/[^A-Z0-9]/g, '').slice(0, 7);
    try { campoPlaca.setSelectionRange(p, p); } catch (e) { /* campo sem cursor */ }
    marcarCorrecao();
  });
  function marcarCorrecao() {
    const tipo = validarPlaca();
    const v = campoPlaca.value;
    const lida = campoPlaca.dataset.lida || '';
    if (v.length === 7 && !tipo) {
      infoPlaca.textContent = 'Placa inválida: use o formato antigo (ABC1234) ou Mercosul (ABC1D23).';
      infoPlaca.className = 'ajuda erro';
      return;
    }
    infoPlaca.className = 'ajuda';
    infoPlaca.textContent = lida && v && v !== lida
      ? `Corrigida à mão (a foto leu ${lida}).${tipo ? ` Placa ${tipo}.` : ''}`
      : ((infoPlaca.dataset.base || '') + (tipo ? ` Placa ${tipo}.` : '')).trim();
  }
  marcarCorrecao();

  // Lado maior da foto enviada: a foto é do caminhão inteiro e a placa sai
  // pequena; o servidor a procura em recortes da foto, que precisam de pixel.
  // Medido em 12/12/2026: placa com 45 px de largura na foto enviada é lida
  // sempre; com 28 px, nunca. 3072 em vez de 2048 = placa 1,5× maior.
  const LADO_ENVIO = 3072;

  // ── GPS ───────────────────────────────────────────────────────────────────
  let posicao = null, erroGps = null, vigia = null;
  const btnGps = document.getElementById('btn-gps');
  const temGps = 'geolocation' in navigator && window.isSecureContext;
  const BLOQUEADA = 'Localização bloqueada: a foto vale assim mesmo. (Para ligar: cadeado ao lado do endereço '
    + '→ Localização → Permitir.)';

  function mostrarGps(texto, ok) {
    gpsInfo.textContent = texto;
    const linha = gpsInfo.closest('.linha-gps');
    if (linha) linha.classList.toggle('gps-ok', !!ok);
    else gpsInfo.className = ok ? 'pequeno gps-ok' : 'pequeno gps-erro';
  }

  // Fica com a melhor posição: a mais precisa, ou a mais nova se a guardada
  // já tem mais de 1 minuto.
  function aceitar(p) {
    const velha = posicao && (p.timestamp - posicao.timestamp > 60000);
    if (posicao && !velha && p.coords.accuracy >= posicao.coords.accuracy) return;
    posicao = p; erroGps = null;
    if (btnGps) btnGps.hidden = true;
    mostrarGps(`Localização pronta (± ${Math.round(p.coords.accuracy)} m)`, true);
  }

  function falhou(e) {
    if (posicao) return;            // já tem uma posição: o erro de outra leitura não importa
    erroGps = e;
    if (e.code === 1) {
      mostrarGps(BLOQUEADA, false);
      if (btnGps) btnGps.hidden = false;
    } else if (e.code === 2) {
      mostrarGps('GPS desligado no celular: a foto vale assim mesmo.', false);
    } else {
      mostrarGps('Procurando a localização…', false);
    }
  }

  // (Re)começa a ler a localização. Chamado ao abrir a tela e de novo nos
  // toques do operador — com toque, o navegador mostra o pedido de permissão.
  // Duas leituras juntas: a rápida (Wi-Fi/rede do celular — responde em
  // segundos dentro de prédio, onde o satélite pode nunca fechar) e a de alta
  // precisão (GPS), que substitui a rápida quando chega.
  function iniciarGps() {
    if (!temGps || posicao) return;
    navigator.geolocation.getCurrentPosition(aceitar, falhou,
      { enableHighAccuracy: false, maximumAge: 120000, timeout: 10000 });
    if (vigia !== null) navigator.geolocation.clearWatch(vigia);
    vigia = navigator.geolocation.watchPosition(aceitar, falhou,
      { enableHighAccuracy: true, maximumAge: 5000, timeout: 30000 });
  }

  if (temGps) {
    iniciarGps();
    // Estado da permissão (onde o navegador informa): pede com um toque ou
    // explica como desbloquear; e volta a ler sozinho quando for liberada.
    if (navigator.permissions && navigator.permissions.query) {
      navigator.permissions.query({ name: 'geolocation' }).then(st => {
        const ver = () => {
          if (st.state === 'denied') { mostrarGps(BLOQUEADA, false); if (btnGps) btnGps.hidden = false; }
          else if (st.state === 'prompt' && !posicao) {
            mostrarGps('Localização desligada: toque em Ligar.', false);
            if (btnGps) btnGps.hidden = false;
          } else if (st.state === 'granted') { if (btnGps) btnGps.hidden = true; iniciarGps(); }
        };
        ver();
        st.onchange = ver;
      }).catch(() => { /* navegador sem a consulta: segue o watchPosition */ });
    }
    if (btnGps) btnGps.addEventListener('click', () => { posicao = null; iniciarGps(); });
    btnFoto.addEventListener('click', iniciarGps);
    const rotuloNativa = document.querySelector('label[for="foto-nativa"]');
    if (rotuloNativa) rotuloNativa.addEventListener('click', iniciarGps);
  } else {
    mostrarGps('Sem localização neste navegador: a foto vale assim mesmo.', false);
  }
  function esperarPosicao(ms) {
    if (posicao) return Promise.resolve(posicao);
    return new Promise(ok => {
      const fim = Date.now() + ms;
      const t = setInterval(() => {
        if (posicao || Date.now() > fim) { clearInterval(t); ok(posicao); }
      }, 300);
    });
  }

  // ── Envio ─────────────────────────────────────────────────────────────────
  async function enviar(blob, tiradaEm, flash) {
    // Espera a localização um pouco (bloqueada: nem espera) e envia de
    // qualquer jeito — a placa é lida com ou sem ela.
    iniciarGps();
    // Foto tremida/escura (static/qualidade_foto.js): envia do mesmo jeito —
    // a placa às vezes é lida — e diz para tirar outra.
    let ruim = '';
    try {
      if (window.qualidadeFoto) ruim = (await qualidadeFoto.medir(blob, { ignorarEscura: true })).problema;
    } catch (e) { /* sem suporte */ }
    const bloqueada = erroGps && erroGps.code === 1;
    // App de campo (sem sinal, static/campo.js): a foto fica no celular e vai
    // junto do apontamento; a página decide se dá para ler a placa agora.
    if (bloco.dataset.local) {
      const p = bloqueada ? null : await esperarPosicao(3000);
      bloco.classList.add('tem-foto');
      const rotulos = bloco.querySelectorAll('.foto-alvo .rot');
      rotulos.forEach(r => { r.textContent = 'Tirar outra foto'; });
      bloco.dispatchEvent(new CustomEvent('foto-pronta', { detail: {
        blob, tiradaEm, flash, ruim,
        posicao: p ? { latitude: p.coords.latitude, longitude: p.coords.longitude, precisao: p.coords.accuracy } : null,
      } }));
      return;
    }
    // Barra de progresso (static/progresso_envio.js): localização → envio → leitura.
    status.textContent = '';
    status.className = 'status-foto muted';
    const barra = progressoEnvio.criar(status, 'Preparando a foto…');
    if (!posicao && !bloqueada) barra.definir(2, 'Aguardando a localização…');
    const p = bloqueada ? null : await esperarPosicao(6000);
    const dados = new FormData();
    dados.append('foto', blob, 'placa.jpg');
    if (p) {
      dados.append('latitude', p.coords.latitude);
      dados.append('longitude', p.coords.longitude);
      dados.append('precisao', p.coords.accuracy);
    }
    dados.append('tirada_em', tiradaEm);
    dados.append('flash', flash ? '1' : '0');
    try {
      const r = await progressoEnvio.enviar(url, dados, csrf, barra, {
        segundos: 6, lendo: 'Lendo a placa',
        enviando: p ? 'Enviando a foto' : 'Enviando a foto (sem localização)' });
      const d = r.dados;
      if (!r.ok) throw new Error(d.detail || `erro ${r.status}`);
      campoFoto.value = d.id;
      previa.src = d.url;
      previa.hidden = false;
      campoPlaca.dataset.lida = d.placa || '';
      if (d.placa) {
        campoPlaca.value = d.placa;
        campoPlaca.dispatchEvent(new Event('input', { bubbles: true }));   // quem confere a placa (LogBio) vê
        infoPlaca.dataset.base = `Placa lida na foto (${Math.round((d.confianca || 0) * 100)}% de confiança). Confira.`;
        status.textContent = `Foto registrada em ${d.recebida_em}.`;
        status.className = 'status-foto gps-ok';
      } else {
        infoPlaca.dataset.base = 'Não foi possível ler a placa na foto: digite.';
        status.textContent = `Foto registrada em ${d.recebida_em}, mas a placa não foi lida. Digite a placa ou tire outra foto com a placa bem visível (sem reflexo, de frente ou de trás).`;
        status.className = 'status-foto aviso';
        campoPlaca.focus();
      }
      marcarCorrecao();
      const rotulos = bloco.querySelectorAll('.foto-alvo .rot');
      if (rotulos.length) rotulos.forEach(r => { r.textContent = 'Tirar outra foto'; });
      else btnFoto.textContent = 'Tirar outra foto';
      bloco.classList.add('tem-foto');
      const lida = document.getElementById('placa-lida');
      if (lida) { lida.hidden = false; lida.classList.toggle('ok', !!d.placa); }
      if (ruim) {
        status.textContent += ' ' + qualidadeFoto.mensagem(ruim);
        status.className = 'status-foto aviso';
      }
    } catch (e) {
      status.textContent = `Não foi possível enviar a foto: ${e.message}`;
      status.className = 'status-foto erro';
    } finally {
      barra.remover();
    }
  }

  function reduzir(fonte, largura, altura, max) {
    const esc = Math.min(1, max / Math.max(largura, altura));
    const c = document.createElement('canvas');
    c.width = Math.round(largura * esc);
    c.height = Math.round(altura * esc);
    c.getContext('2d').drawImage(fonte, 0, 0, c.width, c.height);
    return new Promise(ok => c.toBlob(ok, 'image/jpeg', 0.88));
  }

  // ── Câmera nativa do celular (fallback, flash do sistema) ─────────────────
  inputNativa.addEventListener('change', async () => {
    const arq = inputNativa.files && inputNativa.files[0];
    if (!arq) return;
    const tirada = arq.lastModified || Date.now();
    let blob = arq;
    try {
      const bmp = await createImageBitmap(arq);
      blob = await reduzir(bmp, bmp.width, bmp.height, LADO_ENVIO);
    } catch (e) { /* navegador sem createImageBitmap: manda o original */ }
    inputNativa.value = '';
    enviar(blob, tirada, false);
  });

  // ── Câmera do app, com flash automático no escuro ─────────────────────────
  if (!(navigator.mediaDevices && navigator.mediaDevices.getUserMedia && window.isSecureContext)) {
    btnFoto.hidden = true;            // fica só a câmera do celular
    return;
  }
  let fluxo = null, trilha = null, temLanterna = false, lanterna = false, manual = false, timerLuz = null;
  const amostra = document.createElement('canvas');
  amostra.width = 32; amostra.height = 24;

  async function luz(ligar) {
    if (!trilha || !temLanterna) return;
    try {
      await trilha.applyConstraints({ advanced: [{ torch: ligar }] });
      lanterna = ligar;
      btnLuz.setAttribute('aria-pressed', ligar ? 'true' : 'false');
      btnLuz.textContent = ligar ? 'Flash ligado' : 'Flash';
    } catch (e) { temLanterna = false; btnLuz.hidden = true; }
  }

  function medirLuz() {
    if (!fluxo || video.readyState < 2) return;
    const ctx = amostra.getContext('2d', { willReadFrequently: true });
    ctx.drawImage(video, 0, 0, amostra.width, amostra.height);
    const px = ctx.getImageData(0, 0, amostra.width, amostra.height).data;
    let soma = 0;
    for (let i = 0; i < px.length; i += 4) soma += 0.299 * px[i] + 0.587 * px[i + 1] + 0.114 * px[i + 2];
    const media = soma / (px.length / 4);
    if (media < 55 && !lanterna && !manual) {
      if (temLanterna) { luz(true); avisoCam.textContent = 'Pouca luz: flash ligado.'; }
      else {
        avisoCam.textContent = 'Pouca luz e este navegador não liga o flash: feche e use “Câmera do celular”.';
      }
    }
  }

  async function abrir() {
    painel.hidden = false;
    document.body.style.overflow = 'hidden';
    avisoCam.textContent = 'Enquadre o caminhão com a placa visível e toque em Capturar.';
    manual = false; lanterna = false;
    try {
      fluxo = await navigator.mediaDevices.getUserMedia({
        audio: false, video: { facingMode: { ideal: 'environment' }, width: { ideal: 3840 }, height: { ideal: 2160 } } });
      trilha = fluxo.getVideoTracks()[0];
      video.srcObject = fluxo;
      await video.play();
      const caps = trilha.getCapabilities ? trilha.getCapabilities() : {};
      temLanterna = !!caps.torch;
      btnLuz.hidden = !temLanterna;
      timerLuz = setInterval(medirLuz, 700);
    } catch (e) {
      avisoCam.textContent = e && e.name === 'NotAllowedError'
        ? 'Sem permissão para a câmera: libere a câmera para este site, ou use “Câmera do celular”.'
        : `Não foi possível abrir a câmera (${e && e.message ? e.message : e}). Use “Câmera do celular”.`;
    }
  }

  function fechar() {
    clearInterval(timerLuz);
    if (fluxo) fluxo.getTracks().forEach(t => t.stop());   // parar a trilha desliga o flash
    fluxo = null; trilha = null; lanterna = false;
    video.srcObject = null;
    painel.hidden = true;
    document.body.style.overflow = '';
  }

  btnFoto.addEventListener('click', abrir);
  document.getElementById('camera-placa-fechar').addEventListener('click', fechar);
  btnLuz.addEventListener('click', () => { manual = true; luz(!lanterna); });
  document.addEventListener('keydown', e => { if (e.key === 'Escape' && !painel.hidden) fechar(); });
  // Foto na resolução do sensor (ImageCapture: Chrome no Android), bem maior
  // que o quadro do vídeo — a placa do caminhão inteiro ganha pixel. Só vale
  // se vier na mesma orientação da prévia e maior que ela (senão: o quadro do
  // vídeo, como antes). Com o flash ligado fica o quadro do vídeo: em alguns
  // aparelhos a foto do sensor apaga a lanterna.
  async function fotoDoSensor() {
    if (!('ImageCapture' in window) || !trilha || lanterna) return null;
    try {
      const captura = new ImageCapture(trilha);
      const blob = await Promise.race([captura.takePhoto(),
        new Promise((_, falha) => setTimeout(() => falha(new Error('tempo')), 5000))]);
      const bmp = await createImageBitmap(blob);
      const mesmaOrientacao = (bmp.height > bmp.width) === (video.videoHeight > video.videoWidth);
      const maior = Math.max(bmp.width, bmp.height) > Math.max(video.videoWidth, video.videoHeight);
      return mesmaOrientacao && maior ? bmp : null;
    } catch (e) { return null; }
  }

  btnCapturar.addEventListener('click', async () => {
    if (!fluxo || video.readyState < 2 || btnCapturar.disabled) return;
    const tirada = Date.now();
    const comFlash = lanterna;
    btnCapturar.disabled = true;
    avisoCam.textContent = 'Capturando…';
    try {
      const bmp = await fotoDoSensor();
      const blob = bmp ? await reduzir(bmp, bmp.width, bmp.height, LADO_ENVIO)
        : await reduzir(video, video.videoWidth, video.videoHeight, LADO_ENVIO);
      if (navigator.vibrate) navigator.vibrate(60);
      fechar();
      enviar(blob, tirada, comFlash);
    } finally {
      btnCapturar.disabled = false;
    }
  });

  // Sem foto não confirma (o servidor também confere).
  form.addEventListener('submit', e => {
    if (exige && !campoFoto.value) {
      e.preventDefault();
      status.textContent = 'Tire a foto da placa antes de confirmar.';
      status.className = 'status-foto erro';
      bloco.scrollIntoView({ behavior: 'smooth', block: 'center' });
    }
  });
})();
