/*
 * Caminhão programado no LogBio (13/12/2026, pedido do usuário): antes de
 * apontar, mostra o caminhão que o LogBio liga à carga (o da viagem da nota
 * ou os a caminho da fazenda) — placas do cavalo e da carreta, capacidade,
 * transportadora, motorista e etapa. Sem botão "Usar esta placa" (pedido do
 * usuário, 13/12/2026): a placa vem da foto ou é digitada; copiar a do LogBio
 * tiraria o sentido da conferência. Placa digitada/lida
 * que não é nenhuma delas: avisa, sem impedir (o servidor registra em
 * Apontamento.placa_fora_logbio). Mesma conta de operacao/logbio.py.
 */
(function (raiz) {
  const MERCOSUL = 'ABCDEFGHIJ';
  const limpa = p => String(p || '').toUpperCase().replace(/[^A-Z0-9]/g, '');

  // A mesma placa, inclusive antiga × Mercosul (ABC1234 = ABC1C34).
  function mesma(a, b) {
    a = limpa(a); b = limpa(b);
    if (a.length !== 7 || b.length !== 7) return !!a && a === b;
    const n = p => p.slice(0, 4) + (/\d/.test(p[4]) ? MERCOSUL[+p[4]] : p[4]) + p.slice(5);
    return n(a) === n(b);
  }
  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  function quando(iso) {
    if (!iso) return '';
    const d = new Date(iso);
    return isNaN(d) ? '' : d.toLocaleString('pt-BR', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' });
  }
  const m3 = v => Number(v).toLocaleString('pt-BR', { maximumFractionDigits: 1 });

  function mostrar(caixa, progs, campo) {
    if (!caixa) return;
    if (caixa._parar) caixa._parar();
    progs = (progs || []).filter(p => p && p.placa);
    caixa.hidden = !progs.length;
    if (!progs.length) { caixa.innerHTML = ''; return; }
    const titulo = progs[0].origem === 'nota' ? 'Caminhão desta nota no LogBio'
      : (progs.length > 1 ? `${progs.length} caminhões do LogBio a caminho desta fazenda` : 'Caminhão do LogBio a caminho desta fazenda');
    caixa.innerHTML = `<div class="logbio-tit">${titulo}</div>` + progs.map(p => `<div class="logbio-item">
        <div class="logbio-info">
          <div class="logbio-placas"><span class="logbio-placa">${esc(p.placa)}</span>${p.carreta ? ` + carreta <b>${esc(p.carreta)}</b>` : ''}${p.capacidade_m3 != null ? ` · ${m3(p.capacidade_m3)} m³` : ''}</div>
          <div class="logbio-det">${esc(p.transportadora || '—')}${p.motorista ? ' · ' + esc(p.motorista) : ''}</div>
          ${p.status ? `<div class="logbio-det">${esc(p.status)}${p.desde ? ' desde ' + quando(p.desde) : ''}</div>` : ''}
        </div>
      </div>`).join('') + '<div class="logbio-aviso" role="status" hidden></div>';
    const aviso = caixa.querySelector('.logbio-aviso');

    function conferir() {
      const v = limpa(campo.value);
      // Vale o cavalo ou a carreta (a foto de trás mostra a placa da carreta).
      const fora = v.length >= 7 && !progs.some(p => mesma(v, p.placa) || mesma(v, p.carreta));
      aviso.hidden = !fora;
      if (fora) {
        aviso.textContent = `A placa ${v} não é a ${progs.length > 1 ? 'de nenhum caminhão programado' : 'do caminhão programado'}`
          + ` (${progs.map(p => p.placa + (p.carreta ? ' / carreta ' + p.carreta : '')).join(', ')}).`
          + ' Confira; se estiver certa, pode apontar — fica registrado.';
      }
    }
    campo.addEventListener('input', conferir);
    campo.addEventListener('change', conferir);
    caixa._parar = () => {
      campo.removeEventListener('input', conferir);
      campo.removeEventListener('change', conferir);
    };
    conferir();
  }

  raiz.CaminhaoLogbio = { mostrar, mesma };
})(window);
