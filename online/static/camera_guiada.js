/*
 * Câmera guiada (22/11/2026): retângulo na tela e orientação ao vivo, como
 * nos apps de reconhecimento facial — "Aproxime", "Afaste", "Centralize",
 * "Segure firme", "Pouca luz". Com tudo certo por ~1 s o retângulo fica verde
 * e a foto é tirada sozinha, em resolução cheia (ImageCapture.takePhoto no
 * Android; nos outros, o quadro do vídeo). "Tirar agora" sempre disponível.
 *
 * Uso:
 *   cameraGuiada.suportada()  → true com getUserMedia em contexto seguro
 *   cameraGuiada.abrir({
 *     modo: 'documento' | 'campo',   // campo: só luz e nitidez (foto de perto de um número)
 *     proporcao: 0.75,               // largura/altura do retângulo
 *     dica: 'Encaixe o ticket inteiro',
 *     aoCapturar: (blob) => {...},
 *   })
 *
 * Análise de cada quadro (~4 por segundo), numa cópia de 480 px:
 *   - luz: percentil 90 do cinza dentro do retângulo (< 70 = escuro; liga a
 *     lanterna se houver) — mesmo critério de static/qualidade_foto.js;
 *   - nitidez: variância do Laplaciano na parte iluminada do retângulo;
 *   - papel (modo documento): limiar de Otsu separa o papel (claro) do fundo;
 *     a caixa do papel comparada com o retângulo dá aproxime/afaste/centralize.
 *     Sem contraste com o fundo (papel em mesa branca), só luz e nitidez valem.
 * ?diag=1 na URL mostra os números na tela (para calibrar num aparelho).
 */
(function () {
  const LARGURA_ANALISE = 480;
  const BRILHO_MIN = 70;
  const NITIDEZ_MIN = 60;          // vídeo é mais "mole" que a foto: limite menor que o da foto (120)
  const ESCURO_PIXEL = 35;
  const QUADROS_OK = 4;            // ~1 s com tudo certo → foto
  const DIAG = /[?&]diag=1/.test(location.search);

  function suportada() {
    return !!(navigator.mediaDevices && navigator.mediaDevices.getUserMedia && window.isSecureContext);
  }

  function criarTela() {
    const el = document.createElement('div');
    el.className = 'camera camera-guiada';
    el.setAttribute('role', 'dialog');
    el.setAttribute('aria-modal', 'true');
    el.setAttribute('aria-label', 'Câmera guiada');
    el.innerHTML = `
      <video playsinline muted></video>
      <div class="guia" aria-hidden="true"></div>
      <div class="guia-msg" role="status" aria-live="polite"></div>
      <div class="guia-diag" hidden></div>
      <div class="camera-barra">
        <button type="button" class="btn" data-acao="fechar">Fechar</button>
        <button type="button" class="btn" data-acao="luz" hidden aria-pressed="false">Lanterna</button>
        <button type="button" class="btn btn-primario" data-acao="tirar">Tirar agora</button>
      </div>`;
    document.body.appendChild(el);
    return el;
  }

  // Retângulo da tela (CSS) → coordenadas no vídeo (object-fit: cover).
  function retanguloNoVideo(video, guia) {
    const rv = video.getBoundingClientRect(), rg = guia.getBoundingClientRect();
    const vw = video.videoWidth, vh = video.videoHeight;
    const esc = Math.max(rv.width / vw, rv.height / vh);
    const dx = (vw * esc - rv.width) / 2, dy = (vh * esc - rv.height) / 2;
    return {
      x: (rg.left - rv.left + dx) / esc, y: (rg.top - rv.top + dy) / esc,
      w: rg.width / esc, h: rg.height / esc,
    };
  }

  function otsu(hist, total) {
    let soma = 0;
    for (let i = 0; i < 256; i++) soma += i * hist[i];
    let somaB = 0, pesoB = 0, melhor = 0, limiar = 128;
    for (let t = 0; t < 256; t++) {
      pesoB += hist[t];
      if (!pesoB) continue;
      const pesoF = total - pesoB;
      if (!pesoF) break;
      somaB += t * hist[t];
      const mB = somaB / pesoB, mF = (soma - somaB) / pesoF;
      const v = pesoB * pesoF * (mB - mF) * (mB - mF);
      if (v > melhor) { melhor = v; limiar = t; }
    }
    return limiar;
  }

  function analisar(video, canvas, rect, modo) {
    const esc = LARGURA_ANALISE / video.videoWidth;
    const W = LARGURA_ANALISE, H = Math.round(video.videoHeight * esc);
    canvas.width = W; canvas.height = H;
    const ctx = canvas.getContext('2d', { willReadFrequently: true });
    ctx.drawImage(video, 0, 0, W, H);
    const px = ctx.getImageData(0, 0, W, H).data;
    const g = new Float32Array(W * H);
    const histTudo = new Uint32Array(256);
    for (let i = 0, k = 0; k < g.length; i += 4, k++) {
      const v = 0.299 * px[i] + 0.587 * px[i + 1] + 0.114 * px[i + 2];
      g[k] = v; histTudo[Math.min(255, v | 0)]++;
    }
    const x0 = Math.max(1, Math.round(rect.x * esc)), y0 = Math.max(1, Math.round(rect.y * esc));
    const x1 = Math.min(W - 2, Math.round((rect.x + rect.w) * esc)), y1 = Math.min(H - 2, Math.round((rect.y + rect.h) * esc));
    // luz e nitidez dentro do retângulo
    const hist = new Uint32Array(256);
    let n = 0, s = 0, s2 = 0, tot = 0;
    for (let y = y0; y < y1; y++) {
      for (let x = x0, i = y * W + x0; x < x1; x++, i++) {
        hist[Math.min(255, g[i] | 0)]++; tot++;
        if (g[i] < ESCURO_PIXEL) continue;
        const v = g[i - 1] + g[i + 1] + g[i - W] + g[i + W] - 4 * g[i];
        s += v; s2 += v * v; n++;
      }
    }
    let acc = 0, p90 = 255;
    for (let b = 0; b < 256; b++) { acc += hist[b]; if (acc >= 0.9 * tot) { p90 = b; break; } }
    const nitidez = n ? s2 / n - (s / n) ** 2 : 0;
    const r = { p90, nitidez, papel: null, rect: { x0, y0, x1, y1 } };
    if (modo !== 'documento') return r;
    // papel: claro contra o fundo (Otsu); caixa pelas linhas/colunas com papel
    const lim = otsu(histTudo, g.length);
    let somaC = 0, nC = 0, somaE = 0, nE = 0;
    for (let k = 0; k < g.length; k++) { if (g[k] > lim) { somaC += g[k]; nC++; } else { somaE += g[k]; nE++; } }
    if (!nC || !nE || somaC / nC - somaE / nE < 45) return r;      // sem contraste: não dá para achar o papel
    const linhas = new Uint32Array(H), colunas = new Uint32Array(W);
    for (let y = 0; y < H; y++) for (let x = 0, i = y * W; x < W; x++, i++) {
      if (g[i] > lim) { linhas[y]++; colunas[x]++; }
    }
    const faixa = (arr, total, minFrac) => {
      let ini = -1, fim = -1, melhorIni = -1, melhorFim = -1;
      for (let i = 0; i < arr.length; i++) {
        if (arr[i] >= minFrac * total) { if (ini < 0) ini = i; fim = i; }
        else if (ini >= 0) {
          if (fim - ini > melhorFim - melhorIni) { melhorIni = ini; melhorFim = fim; }
          ini = -1;
        }
      }
      if (ini >= 0 && fim - ini > melhorFim - melhorIni) { melhorIni = ini; melhorFim = fim; }
      return [melhorIni, melhorFim];
    };
    const [py0, py1] = faixa(linhas, W, 0.25);
    const [px0, px1] = faixa(colunas, H, 0.25);
    if (py0 >= 0 && px0 >= 0) {
      r.papel = { x0: px0, y0: py0, x1: px1, y1: py1 };
      // luz medida no PAPEL: com o papel pequeno, o retângulo é quase todo
      // fundo escuro e "Pouca luz" saía no lugar de "Aproxime"
      const hp = new Uint32Array(256);
      let tp = 0;
      for (let y = py0; y <= py1; y++) for (let x = px0, i = y * W + px0; x <= px1; x++, i++) { hp[Math.min(255, g[i] | 0)]++; tp++; }
      let ap = 0;
      for (let b = 0; b < 256; b++) { ap += hp[b]; if (ap >= 0.9 * tp) { r.p90 = b; break; } }
    }
    return r;
  }

  // O que dizer à pessoa (null = tudo certo).
  function orientar(a, modo) {
    // Com o papel achado, enquadramento primeiro (a luz já é a do papel).
    if (!(modo === 'documento' && a.papel) && a.p90 < BRILHO_MIN) return 'Pouca luz';
    if (modo === 'documento' && a.papel) {
      const R = a.rect, P = a.papel;
      const areaR = (R.x1 - R.x0) * (R.y1 - R.y0);
      const areaP = Math.max(0, Math.min(P.x1, R.x1) - Math.max(P.x0, R.x0)) * Math.max(0, Math.min(P.y1, R.y1) - Math.max(P.y0, R.y0));
      const folga = 0.08 * (R.x1 - R.x0);
      if (P.x0 < R.x0 - folga || P.x1 > R.x1 + folga || P.y0 < R.y0 - folga || P.y1 > R.y1 + folga) {
        // papel passa do retângulo: longe demais do centro ou perto demais
        if ((P.x1 - P.x0) > (R.x1 - R.x0) * 1.08 || (P.y1 - P.y0) > (R.y1 - R.y0) * 1.08) return 'Afaste um pouco';
        return 'Centralize o ticket';
      }
      if (areaP < 0.5 * areaR) return 'Aproxime';
      if (a.p90 < BRILHO_MIN) return 'Pouca luz';
    }
    if (a.nitidez < NITIDEZ_MIN) return 'Segure firme';
    return null;
  }

  async function abrir(op) {
    const modo = op.modo || 'documento';
    const tela = criarTela();
    const video = tela.querySelector('video');
    const guia = tela.querySelector('.guia');
    const msg = tela.querySelector('.guia-msg');
    const diag = tela.querySelector('.guia-diag');
    const btnLuz = tela.querySelector('[data-acao="luz"]');
    diag.hidden = !DIAG;
    // Retângulo no meio da área do vídeo, sem distorcer a proporção.
    const prop = op.proporcao || (modo === 'campo' ? 4 : 0.72);
    const larg = Math.min(window.innerWidth * 0.88, window.innerHeight * 0.62 * prop);
    guia.style.width = `${Math.round(larg)}px`;
    guia.style.height = `${Math.round(larg / prop)}px`;
    guia.classList.toggle('guia-campo', modo === 'campo');
    document.body.style.overflow = 'hidden';
    const canvas = document.createElement('canvas');
    let fluxo = null, trilha = null, timer = null, ok = 0, fechado = false, lanterna = false, temLanterna = false, manual = false;

    function fechar() {
      fechado = true;
      clearInterval(timer);
      if (fluxo) fluxo.getTracks().forEach(t => t.stop());
      tela.remove();
      document.body.style.overflow = '';
    }
    async function luz(ligar) {
      if (!trilha || !temLanterna) return;
      try {
        await trilha.applyConstraints({ advanced: [{ torch: ligar }] });
        lanterna = ligar;
        btnLuz.setAttribute('aria-pressed', ligar ? 'true' : 'false');
      } catch (e) { temLanterna = false; btnLuz.hidden = true; }
    }
    async function capturar() {
      if (fechado) return;
      clearInterval(timer);
      msg.textContent = 'Foto tirada!';
      guia.classList.add('ok');
      if (navigator.vibrate) navigator.vibrate(60);
      let blob = null;
      try {
        if ('ImageCapture' in window && trilha) blob = await new ImageCapture(trilha).takePhoto();
      } catch (e) { blob = null; }
      if (!blob) {                       // sem ImageCapture (iPhone, PC): o quadro do vídeo
        const c = document.createElement('canvas');
        c.width = video.videoWidth; c.height = video.videoHeight;
        c.getContext('2d').drawImage(video, 0, 0);
        blob = await new Promise(okb => c.toBlob(okb, 'image/jpeg', 0.92));
      }
      fechar();
      if (blob && op.aoCapturar) op.aoCapturar(blob);
    }

    tela.querySelector('[data-acao="fechar"]').addEventListener('click', fechar);
    tela.querySelector('[data-acao="tirar"]').addEventListener('click', capturar);
    btnLuz.addEventListener('click', () => { manual = true; luz(!lanterna); });
    msg.textContent = op.dica || 'Encaixe o ticket no retângulo';

    try {
      fluxo = await navigator.mediaDevices.getUserMedia({
        audio: false, video: { facingMode: { ideal: 'environment' }, width: { ideal: 1920 }, height: { ideal: 1440 } } });
      if (fechado) { fluxo.getTracks().forEach(t => t.stop()); return; }
      trilha = fluxo.getVideoTracks()[0];
      video.srcObject = fluxo;
      await video.play();
      const caps = trilha.getCapabilities ? trilha.getCapabilities() : {};
      temLanterna = !!caps.torch;
      btnLuz.hidden = !temLanterna;
      if (caps.focusMode && caps.focusMode.includes('continuous')) {
        trilha.applyConstraints({ advanced: [{ focusMode: 'continuous' }] }).catch(() => {});
      }
    } catch (e) {
      msg.textContent = e && e.name === 'NotAllowedError'
        ? 'Sem permissão para a câmera. Feche e use "Usar a câmera do celular".'
        : 'Não foi possível abrir a câmera. Feche e use "Usar a câmera do celular".';
      return;
    }

    timer = setInterval(() => {
      if (fechado || video.readyState < 2) return;
      let a;
      try { a = analisar(video, canvas, retanguloNoVideo(video, guia), modo); } catch (e) { return; }
      const aviso = orientar(a, modo);
      if (aviso === 'Pouca luz' && temLanterna && !lanterna && !manual) luz(true);
      if (DIAG) diag.textContent = `luz ${a.p90} · nitidez ${Math.round(a.nitidez)} · papel ${a.papel ? 'sim' : 'não'}`;
      if (aviso) {
        ok = 0;
        guia.classList.remove('ok');
        msg.textContent = aviso === 'Pouca luz' && lanterna ? 'Pouca luz — lanterna ligada' : aviso;
        return;
      }
      ok++;
      guia.classList.add('ok');
      msg.textContent = ok >= QUADROS_OK ? 'Segure…' : 'Perfeito, segure firme';
      if (ok >= QUADROS_OK) capturar();
    }, 250);
  }

  window.cameraGuiada = { suportada, abrir };
})();
