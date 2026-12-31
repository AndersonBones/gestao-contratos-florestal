/*
 * Barra de progresso do reconhecimento (ticket de descarga e placa).
 *
 * Duas fases:
 *  1. Enviando a foto: progresso REAL do upload (XMLHttpRequest), de 0 a 40%.
 *     É o que demora no 4G fraco do campo.
 *  2. Lendo: o servidor não informa o andamento do OCR, então a barra anda pelo
 *     tempo típico da leitura (opcoes.segundos), cada vez mais devagar, de 40%
 *     até no máximo 95%; completa quando a resposta chega. Passou muito do
 *     típico (fila no servidor), o texto avisa.
 *
 * Uso:
 *   const barra = progressoEnvio.criar(elementoDepoisDoQual);
 *   const r = await progressoEnvio.enviar(url, formData, csrf, barra,
 *                                         { segundos: 12, lendo: 'Lendo o ticket' });
 *   // r = { ok, status, dados }  (dados = JSON da resposta, ou {})
 *   barra.remover();
 */
(function () {
  const FIM_ENVIO = 40;
  const TETO_LEITURA = 95;

  function criar(depoisDe, texto) {
    const caixa = document.createElement('div');
    caixa.className = 'progresso';
    caixa.innerHTML = '<div class="progresso-trilho" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="0">'
      + '<div class="progresso-barra"></div></div><div class="progresso-texto" aria-live="polite"></div>';
    const trilho = caixa.querySelector('.progresso-trilho');
    const barra = caixa.querySelector('.progresso-barra');
    const rotulo = caixa.querySelector('.progresso-texto');
    let atual = 0;
    const ctl = {
      el: caixa,
      definir(pct, txt) {
        atual = Math.max(atual, Math.min(100, pct));     // nunca volta
        barra.style.width = atual.toFixed(1) + '%';
        trilho.setAttribute('aria-valuenow', String(Math.round(atual)));
        if (txt !== undefined) {
          rotulo.textContent = txt;
          trilho.setAttribute('aria-valuetext', txt);
        }
      },
      erro(txt) { caixa.classList.add('com-erro'); ctl.definir(100, txt); },
      remover() { if (caixa.parentNode) caixa.parentNode.removeChild(caixa); },
    };
    if (depoisDe) depoisDe.after(caixa);
    ctl.definir(2, texto || 'Preparando a foto…');
    return ctl;
  }

  function enviar(url, dados, csrf, barra, opcoes) {
    const o = Object.assign({ segundos: 10, lendo: 'Lendo', enviando: 'Enviando a foto', limite_s: 180 }, opcoes || {});
    return new Promise((resolver, rejeitar) => {
      const xhr = new XMLHttpRequest();
      let relogio = null;
      let inicioLeitura = 0;

      function lendo() {
        if (relogio) return;
        inicioLeitura = Date.now();
        const tau = Math.max(1, o.segundos) / 2;          // no tempo típico chega a ~87%
        const passo = () => {
          const t = (Date.now() - inicioLeitura) / 1000;
          const pct = FIM_ENVIO + (TETO_LEITURA - FIM_ENVIO) * (1 - Math.exp(-t / tau));
          const txt = t > o.segundos * 2.5
            ? `${o.lendo}… ${Math.round(t)} s (o servidor está ocupado, aguarde)`
            : `${o.lendo}… ${Math.round(t)} s`;
          barra.definir(pct, txt);
        };
        passo();
        relogio = setInterval(passo, 250);
      }
      function parar() { if (relogio) { clearInterval(relogio); relogio = null; } }

      xhr.open('POST', url);
      xhr.setRequestHeader('X-CSRFToken', csrf);
      xhr.timeout = o.limite_s * 1000;
      if (xhr.upload) {
        xhr.upload.onprogress = e => {
          if (!e.lengthComputable) return;
          const f = e.loaded / e.total;
          barra.definir(2 + (FIM_ENVIO - 2) * f, `${o.enviando}… ${Math.round(f * 100)}%`);
        };
        xhr.upload.onload = lendo;
      }
      xhr.onload = () => {
        parar();
        let dados = {};
        try { dados = JSON.parse(xhr.responseText || '{}'); } catch (e) { /* resposta sem JSON */ }
        const ok = xhr.status >= 200 && xhr.status < 300;
        const r = { ok, status: xhr.status, dados };
        if (!ok) { resolver(r); return; }
        barra.definir(100, 'Pronto.');
        setTimeout(() => resolver(r), 350);     // deixa ver os 100% antes de sumir
      };
      xhr.onerror = () => { parar(); rejeitar(new Error('sem conexão com o servidor')); };
      xhr.ontimeout = () => { parar(); rejeitar(new Error('o servidor demorou demais')); };
      barra.definir(2, `${o.enviando}…`);
      xhr.send(dados);
      if (!xhr.upload) lendo();     // navegador sem evento de upload: vai direto à leitura
    });
  }

  window.progressoEnvio = { criar, enviar };
})();
