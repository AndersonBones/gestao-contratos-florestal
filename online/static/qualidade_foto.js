/*
 * Foto ruim (tremida ou escura), medida no próprio celular antes de enviar.
 *
 * Reduz a foto a 640 px, passa para cinza e mede:
 *   - nitidez: variância do Laplaciano (4 vizinhos) — foto tremida/desfocada
 *     tem pouca borda e a variância despenca;
 *   - brilho: o das PARTES MAIS CLARAS (percentil 90 do cinza), não a média.
 *     À noite com flash o assunto (placa, ticket) fica claro e o resto preto:
 *     a média dava "escura" numa foto que lê perfeitamente (ensaio de
 *     22/11/2026: média 32–63, p90 95–178). Sem flash, o p90 fica em 28–47.
 *
 * Limites calibrados em 22/11/2026 com fotos reais (60 tickets da pasta
 * "14. Comprovante de Recebimento" + 7 placas de media/Placas), comparando
 * cada uma com ela mesma desfocada e escurecida:
 *   nitidez das boas: mínima 136 (típica 1.000+); levemente tremidas: típica
 *   58 (ticket) / 163 (placa); tremidas: ~5–10. Brilho das boas: mínimo 110;
 *   escurecidas a 30%: ~40.
 * Reflexo "estourado" ficou de fora de propósito: papel branco já dá 90% de
 * pixels quase brancos em ticket bom.
 *
 * Só avisa — quem decide é a pessoa ("Tirar outra" ou "Usar assim mesmo").
 * Ver online/README.md.
 */
(function () {
  const LADO = 640;
  const NITIDEZ_MIN = 120;
  const BRILHO_MIN = 70;
  const ESCURO_PIXEL = 35;   // abaixo disso o pixel é "entorno preto" e fica fora da nitidez

  // opcoes.ignorarEscura: a placa lê bem até no escuro (7/7 à noite, com e
  // sem flash, no ensaio) — lá só "tremida" vale aviso.
  async function medir(fonte, opcoes = {}) {
    let img = fonte;
    let fechar = null;
    if (fonte instanceof Blob) {
      img = await createImageBitmap(fonte);
      fechar = () => img.close && img.close();
    }
    try {
      const w0 = img.videoWidth || img.naturalWidth || img.width;
      const h0 = img.videoHeight || img.naturalHeight || img.height;
      const esc = Math.min(1, LADO / Math.max(w0, h0));
      const w = Math.max(3, Math.round(w0 * esc));
      const h = Math.max(3, Math.round(h0 * esc));
      const c = document.createElement('canvas');
      c.width = w; c.height = h;
      const ctx = c.getContext('2d', { willReadFrequently: true });
      ctx.imageSmoothingEnabled = true;
      ctx.imageSmoothingQuality = 'high';
      ctx.drawImage(img, 0, 0, w, h);
      const px = ctx.getImageData(0, 0, w, h).data;
      const g = new Float32Array(w * h);
      const histograma = new Uint32Array(256);
      for (let i = 0, k = 0; k < g.length; i += 4, k++) {
        const v = 0.299 * px[i] + 0.587 * px[i + 1] + 0.114 * px[i + 2];
        g[k] = v;
        histograma[Math.min(255, v | 0)]++;
      }
      // Percentil 90 do cinza: o brilho das partes mais claras.
      let acumulado = 0, p90 = 255;
      for (let b = 0; b < 256; b++) {
        acumulado += histograma[b];
        if (acumulado >= 0.9 * g.length) { p90 = b; break; }
      }
      let n = 0, s = 0, s2 = 0;
      for (let y = 1; y < h - 1; y++) {
        for (let x = 1, i = y * w + 1; x < w - 1; x++, i++) {
          // Só a parte iluminada: o entorno preto da foto noturna com flash
          // não tem borda nenhuma e puxava a nitidez para baixo ("tremida" à toa).
          if (g[i] < ESCURO_PIXEL) continue;
          const v = g[i - 1] + g[i + 1] + g[i - w] + g[i + w] - 4 * g[i];
          s += v; s2 += v * v; n++;
        }
      }
      const nitidez = n ? s2 / n - (s / n) ** 2 : 0;
      const brilho = p90;
      const escura = brilho < BRILHO_MIN;
      // Foto escura também perde nitidez: avisa só a causa principal. Na
      // placa (ignorarEscura), escura não vira aviso nenhum.
      const problema = escura ? (opcoes.ignorarEscura ? '' : 'escura') : (nitidez < NITIDEZ_MIN ? 'tremida' : '');
      return { nitidez, brilho, problema };
    } finally {
      if (fechar) fechar();
    }
  }

  const MENSAGENS = {
    escura: 'A foto ficou escura. Tire outra com o flash ligado (ou mais luz).',
    tremida: 'A foto parece tremida ou fora de foco. Tire outra com o celular firme e de perto.',
  };

  window.qualidadeFoto = {
    medir,
    mensagem: (problema) => MENSAGENS[problema] || '',
    limites: { NITIDEZ_MIN, BRILHO_MIN },
  };
})();
