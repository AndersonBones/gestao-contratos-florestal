/*
 * Leitor do código de barras do DANFE (chave de acesso da NF-e, Code 128 de
 * 44 dígitos) na tela de apontamento.
 *
 * Quatro jeitos de entrar com a chave, todos no mesmo campo:
 *  - câmera ao vivo: BarcodeDetector nativo (Chrome/Android) ou, sem ele
 *    (iPhone, Firefox), a biblioteca ZXing servida pela própria aplicação;
 *    com foco contínuo e zoom quando o aparelho deixa;
 *  - foto do código: a câmera nativa do celular tira a foto em resolução
 *    cheia (muito mais que o vídeo) e o código é procurado na foto inteira,
 *    em faixas horizontais dela e girada — é o que resolve o código fino de
 *    44 dígitos, o papel amassado e o DANFE na tela do computador (moiré);
 *  - leitor USB/Bluetooth: "digita" a chave e manda Enter;
 *  - digitação.
 * Só código com 44 dígitos e dígito verificador certo é aceito — leitura
 * parcial ou de outro código de barras é ignorada e a câmera continua.
 * A câmera exige HTTPS (ou localhost).
 */
(function () {
  const form = document.getElementById('form-chave');
  if (!form) return;
  const campo = document.getElementById('chave');
  const btnCamera = document.getElementById('btn-camera');
  const btnFoto = document.getElementById('btn-foto-codigo');
  const inputFoto = document.getElementById('foto-codigo');
  const painel = document.getElementById('camera');
  const video = document.getElementById('camera-video');
  const status = document.getElementById('camera-status');
  const btnZoom = document.getElementById('camera-zoom');
  const ajuda = document.getElementById('chave-ajuda');
  const urlZxing = form.dataset.zxing;

  function chaveValida(digitos) {
    if (!/^\d{44}$/.test(digitos)) return false;
    let soma = 0, peso = 2;
    for (let i = 42; i >= 0; i--) {
      soma += Number(digitos[i]) * peso;
      peso = peso === 9 ? 2 : peso + 1;
    }
    const resto = soma % 11;
    return (resto < 2 ? 0 : 11 - resto) === Number(digitos[43]);
  }

  function enviar(digitos) {
    campo.value = digitos;
    if (navigator.vibrate) navigator.vibrate(120);
    // App de campo (sem sinal): a página procura a nota nos dados do celular.
    if (form.dataset.local) {
      form.dispatchEvent(new CustomEvent('chave-lida', { detail: digitos }));
      return;
    }
    form.submit();
  }

  // Leitor físico ou digitação: com 44 dígitos válidos, busca sozinho.
  campo.addEventListener('input', function () {
    const d = campo.value.replace(/\D/g, '');
    if (d.length === 44 && chaveValida(d)) enviar(d);
  });
  // No computador (onde se usa o leitor USB), o campo já começa com foco.
  if (!window.matchMedia('(pointer: coarse)').matches) campo.focus();

  // ── Decodificadores (os mesmos para o vídeo e para a foto) ────────────────
  let detectorNativo = null;   // BarcodeDetector, quando o navegador tem Code 128

  async function prepararNativo() {
    if (detectorNativo !== null) return !!detectorNativo;
    detectorNativo = false;
    if (!('BarcodeDetector' in window)) return false;
    try {
      const formatos = await BarcodeDetector.getSupportedFormats();
      if (formatos.includes('code_128')) detectorNativo = new BarcodeDetector({ formats: ['code_128'] });
    } catch (e) { /* sem suporte */ }
    return !!detectorNativo;
  }

  function carregarZxing() {
    if (window.ZXing) return Promise.resolve();
    return new Promise((ok, falha) => {
      const s = document.createElement('script');
      s.src = urlZxing;
      s.onload = ok;
      s.onerror = () => falha(new Error('não foi possível carregar o leitor'));
      document.head.appendChild(s);
    });
  }

  function dicasZxing() {
    const dicas = new Map();
    dicas.set(ZXing.DecodeHintType.POSSIBLE_FORMATS, [ZXing.BarcodeFormat.CODE_128]);
    dicas.set(ZXing.DecodeHintType.TRY_HARDER, true);
    return dicas;
  }

  // Textos lidos numa imagem (canvas). Nativo se houver; senão ZXing.
  async function lerCanvas(canvas) {
    if (await prepararNativo()) {
      try { return (await detectorNativo.detect(canvas)).map(c => c.rawValue); } catch (e) { return []; }
    }
    await carregarZxing();
    const leitor = new ZXing.MultiFormatReader();
    leitor.setHints(dicasZxing());
    try {
      const lum = new ZXing.HTMLCanvasElementLuminanceSource(canvas);
      return [leitor.decode(new ZXing.BinaryBitmap(new ZXing.HybridBinarizer(lum))).getText()];
    } catch (e) { return []; }
  }

  // A foto do código usa a câmera nativa (não precisa de HTTPS): sempre.
  if (btnFoto) btnFoto.hidden = false;

  // ── Câmera ao vivo ────────────────────────────────────────────────────────
  // Sem HTTPS (ou sem câmera) o botão da câmera ao vivo fica escondido; o
  // resto do script segue, porque a foto do código funciona sem ela.
  if (navigator.mediaDevices && navigator.mediaDevices.getUserMedia && window.isSecureContext) {
    btnCamera.hidden = false;
  }

  let fluxo = null, timer = null, leitorZxing = null, aberto = false, trilha = null;
  let zooms = [], zoomAtual = 0;
  const restricoes = {
    audio: false,
    video: { facingMode: { ideal: 'environment' }, width: { ideal: 1920 }, height: { ideal: 1080 } },
  };

  function fechar() {
    aberto = false;
    clearTimeout(timer);
    if (leitorZxing) { try { leitorZxing.reset(); } catch (e) { /* já parado */ } leitorZxing = null; }
    if (fluxo) { fluxo.getTracks().forEach(t => t.stop()); fluxo = null; }
    trilha = null;
    video.srcObject = null;
    painel.hidden = true;
    if (btnZoom) btnZoom.hidden = true;
    document.body.style.overflow = '';
    btnCamera.focus();
  }

  function lido(texto) {
    const d = String(texto || '').replace(/\D/g, '');
    if (chaveValida(d)) { fechar(); enviar(d); return true; }
    status.textContent = 'Esse código não é a chave da NF-e. Aponte para o código de barras do DANFE.';
    return false;
  }

  // Foco contínuo e zoom (quando o aparelho deixa): com zoom dá para afastar
  // o celular — o código fica nítido e, na tela do PC, some o moiré.
  async function ajustarCamera(stream) {
    trilha = stream && stream.getVideoTracks()[0];
    if (!trilha || !trilha.getCapabilities) return;
    const cap = trilha.getCapabilities();
    const avancado = [];
    if (cap.focusMode && cap.focusMode.includes('continuous')) avancado.push({ focusMode: 'continuous' });
    if (avancado.length) { try { await trilha.applyConstraints({ advanced: avancado }); } catch (e) { /* ignora */ } }
    if (cap.zoom && btnZoom && cap.zoom.max > 1) {
      zooms = [1, 2, 3].filter(z => z >= cap.zoom.min && z <= cap.zoom.max);
      if (cap.zoom.max < 2) zooms = [cap.zoom.min, cap.zoom.max];
      zoomAtual = 0;
      btnZoom.textContent = `Zoom ${zooms[0]}×`;
      btnZoom.hidden = false;
    }
  }

  if (btnZoom) btnZoom.addEventListener('click', async function () {
    if (!trilha || !zooms.length) return;
    zoomAtual = (zoomAtual + 1) % zooms.length;
    try {
      await trilha.applyConstraints({ advanced: [{ zoom: zooms[zoomAtual] }] });
      btnZoom.textContent = `Zoom ${zooms[zoomAtual]}×`;
    } catch (e) { /* aparelho recusou */ }
  });

  async function nativo() {
    if (!(await prepararNativo())) return false;
    fluxo = await navigator.mediaDevices.getUserMedia(restricoes);
    video.srcObject = fluxo;
    await video.play();
    await ajustarCamera(fluxo);
    const quadro = async () => {
      if (!aberto) return;
      try {
        const codigos = await detectorNativo.detect(video);
        for (const c of codigos) if (lido(c.rawValue)) return;
      } catch (e) { /* quadro ainda sem imagem */ }
      timer = setTimeout(quadro, 150);
    };
    quadro();
    return true;
  }

  async function zxing() {
    await carregarZxing();
    leitorZxing = new ZXing.BrowserMultiFormatReader(dicasZxing(), 150);
    await leitorZxing.decodeFromConstraints(restricoes, video, (resultado) => {
      if (resultado && aberto) lido(resultado.getText());
    });
    await ajustarCamera(video.srcObject);
  }

  btnCamera.addEventListener('click', async function () {
    painel.hidden = false;
    aberto = true;
    document.body.style.overflow = 'hidden';
    status.textContent = 'Código de barras reto, ocupando a largura da tela e nítido. Não leu? Afaste um pouco '
      + 'e use o zoom, ou feche e toque em "Foto do código".';
    try {
      const usouNativo = await nativo();
      if (!usouNativo) await zxing();
    } catch (e) {
      const negado = e && (e.name === 'NotAllowedError' || e.name === 'SecurityError');
      status.textContent = negado
        ? 'Sem permissão para usar a câmera. Libere a câmera para este site nas configurações do navegador.'
        : `Não foi possível abrir a câmera (${e && e.message ? e.message : e}).`;
    }
  });
  document.getElementById('camera-fechar').addEventListener('click', fechar);
  document.addEventListener('keydown', e => { if (e.key === 'Escape' && aberto) fechar(); });

  // ── Foto do código ────────────────────────────────────────────────────────
  // A foto vem em resolução cheia. Procura na foto inteira (reduzida até 2400
  // px), em faixas horizontais SEM reduzir (as barras finas precisam de
  // pixel) e girada 90° (celular de pé com o código atravessado).
  function canvasDe(img, sx, sy, sw, sh, escala, girar) {
    const c = document.createElement('canvas');
    const w = Math.round(sw * escala), h = Math.round(sh * escala);
    c.width = girar ? h : w;
    c.height = girar ? w : h;
    const ctx = c.getContext('2d');
    if (girar) { ctx.translate(c.width, 0); ctx.rotate(Math.PI / 2); }
    ctx.drawImage(img, sx, sy, sw, sh, 0, 0, w, h);
    return c;
  }

  function* recortes(img) {
    const W = img.width, H = img.height;
    const escala = Math.min(1, 2400 / Math.max(W, H));
    yield canvasDe(img, 0, 0, W, H, escala, false);
    const faixa = Math.round(H * 0.3), passo = Math.round(H * 0.15);
    const larg = Math.min(1, 3000 / W);
    for (let y = 0; y + faixa <= H; y += passo) yield canvasDe(img, 0, y, W, faixa, larg, false);
    yield canvasDe(img, 0, 0, W, H, escala, true);
    const faixaV = Math.round(W * 0.3), passoV = Math.round(W * 0.15);
    const alt = Math.min(1, 3000 / H);
    for (let x = 0; x + faixaV <= W; x += passoV) yield canvasDe(img, x, 0, faixaV, H, alt, true);
  }

  async function lerFoto(arquivo) {
    const msg = (t) => { if (aberto) status.textContent = t; else if (ajuda) ajuda.textContent = t; };
    msg('Lendo a foto…');
    let img;
    try { img = await createImageBitmap(arquivo); } catch (e) { msg('Não foi possível abrir a foto.'); return; }
    let outro = false;
    for (const c of recortes(img)) {
      for (const t of await lerCanvas(c)) {
        const d = String(t || '').replace(/\D/g, '');
        if (chaveValida(d)) { if (aberto) fechar(); enviar(d); return; }
        outro = true;
      }
    }
    msg(outro
      ? 'A foto tem um código de barras, mas não é a chave da NF-e. Fotografe o código do DANFE (o de 44 dígitos).'
      : 'Não achei o código na foto. Fotografe só o código de barras, reto, ocupando a largura da foto e sem reflexo. '
        + 'Na tela do computador, aumente o zoom do PDF antes.');
  }

  if (inputFoto) inputFoto.addEventListener('change', function () {
    const f = inputFoto.files && inputFoto.files[0];
    inputFoto.value = '';
    if (f) lerFoto(f);
  });
})();
