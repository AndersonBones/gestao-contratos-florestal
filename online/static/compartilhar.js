/*
 * Compartilhar o relatório de carregamento no WhatsApp, em texto.
 * - Celular: a janela de compartilhar do aparelho (Web Share API), onde o
 *   WhatsApp aparece — a pessoa escolhe o contato/grupo.
 * - Computador: abre o WhatsApp (app ou WhatsApp Web) pelo link wa.me com o
 *   texto já escrito.
 * O texto vem pronto do servidor (operacao/carregamento.py::texto_mes/
 * texto_dia), num <textarea hidden> referenciado por data-texto.
 */
(function () {
  const celular = window.matchMedia('(pointer: coarse)').matches;
  document.querySelectorAll('[data-compartilhar]').forEach(btn => {
    btn.addEventListener('click', async () => {
      const fonte = document.getElementById(btn.dataset.compartilhar);
      const texto = fonte ? fonte.value : '';
      if (!texto) return;
      if (celular && navigator.share) {
        try {
          await navigator.share({ text: texto });
          return;
        } catch (e) {
          if (e && e.name === 'AbortError') return;     // a pessoa cancelou
        }
      }
      window.open('https://wa.me/?text=' + encodeURIComponent(texto), '_blank', 'noopener');
    });
  });
})();
