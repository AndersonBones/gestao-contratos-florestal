/*
 * Busca da tela de apontamento enquanto o usuário digita: espera uma pausa
 * curta na digitação, pede a mesma página com o filtro e troca só a lista
 * (contagem, cargas e paginação) — sem recarregar a tela nem tirar o
 * cursor do campo. O endereço é atualizado, então voltar/atualizar mantém o
 * filtro. Sem JavaScript, o botão Buscar continua funcionando.
 */
(function () {
  const form = document.getElementById('form-busca');
  const campo = document.getElementById('busca-cargas');
  const alvo = document.getElementById('resultado-cargas');
  if (!form || !campo || !alvo || !window.fetch) return;

  let timer = null, pedido = null, ultimo = campo.value.trim();

  async function buscar() {
    const params = new URLSearchParams(new FormData(form));
    params.delete('pagina');                       // filtro novo começa na 1ª página
    const url = `${form.action}?${params.toString()}`;
    if (pedido) pedido.abort();
    pedido = new AbortController();
    alvo.style.opacity = '.55';
    try {
      const r = await fetch(url, { signal: pedido.signal, credentials: 'same-origin',
                                   headers: { 'X-Requested-With': 'fetch' } });
      if (!r.ok) throw new Error(r.status);
      const doc = new DOMParser().parseFromString(await r.text(), 'text/html');
      const novo = doc.getElementById('resultado-cargas');
      if (novo) {
        alvo.innerHTML = novo.innerHTML;
        history.replaceState(null, '', url);
      }
    } catch (e) {
      if (e.name !== 'AbortError') form.submit();  // algo deu errado: busca do jeito normal
    } finally {
      alvo.style.opacity = '';
    }
  }

  campo.addEventListener('input', function () {
    const v = campo.value.trim();
    if (v === ultimo) return;
    ultimo = v;
    clearTimeout(timer);
    timer = setTimeout(buscar, 300);
  });
  // Enter também busca sem recarregar.
  form.addEventListener('submit', function (e) {
    e.preventDefault();
    clearTimeout(timer);
    ultimo = campo.value.trim();
    buscar();
  });
})();
