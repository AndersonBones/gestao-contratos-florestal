/*
 * App de campo — apontamento e ticket de descarga que funcionam sem sinal
 * (13/12/2026). Página: templates/offline/campo.html; armazenamento e envio:
 * static/offline_db.js (window.CampoFila); servidor: offline/servicos.py.
 *
 * - Os dados (cargas a apontar, talhões, notas sem ticket) vêm de
 *   /campo/dados/ quando há sinal e ficam no celular; sem sinal, vale a
 *   última cópia (a barra de cima diz de quando é).
 * - Apontar e lançar ticket gravam na fila do celular (com a foto) e voltam
 *   para a lista na hora; a fila é enviada sozinha quando há sinal — pela
 *   página aberta ou, no Android, pelo service worker com a página fechada.
 * - A nota lida no DANFE é procurada nos dados do celular, com a mesma regra
 *   do servidor (apontamento/chave_nfe.py::cargas_da_chave).
 * - Com sinal, a foto do caminhão vai na hora para ler a placa (só leitura,
 *   pré-preenche o campo); sem sinal, o operador digita a placa e o servidor
 *   confere a foto no envio.
 * - Hora que vale: a do celular quando o operador gravou (decisão do usuário).
 */
(function () {
  const raiz = document.getElementById('campo');
  if (!raiz || !window.CampoFila) return;
  const F = window.CampoFila;
  const USUARIO = Number(raiz.dataset.usuario);
  const PODE_APONTAR = !!raiz.dataset.apontar;
  const PODE_DESCARGA = !!raiz.dataset.descarga;
  const ROTAS = {
    dados: raiz.dataset.dados, apontamento: raiz.dataset.enviarApontamento,
    ticket: raiz.dataset.enviarTicket, placa: raiz.dataset.lerPlaca,
  };
  const $ = id => document.getElementById(id);
  const ESC = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
  const esc = s => String(s === null || s === undefined ? '' : s).replace(/[&<>"']/g, c => ESC[c]);
  const icone = id => ($(id) ? $(id).innerHTML : '');
  const num = (v, casas = 1) => (v === null || v === undefined || v === '' ? '—'
    : Number(v).toLocaleString('pt-BR', { minimumFractionDigits: casas, maximumFractionDigits: casas }));
  const dataHora = iso => { if (!iso) return ''; const d = new Date(iso); return isNaN(d) ? '' :
    d.toLocaleDateString('pt-BR', { day: '2-digit', month: '2-digit' }) + ' ' +
    d.toLocaleTimeString('pt-BR', { hour: '2-digit', minute: '2-digit' }); };
  const dataBR = iso => (iso ? iso.slice(0, 10).split('-').reverse().join('/') : '—');
  const URL_objeto = {
    criar: b => window.URL.createObjectURL(b),
    revoke: u => { try { window.URL.revokeObjectURL(u); } catch (e) { /* já liberada */ } },
  };
  const ANTIGA = /^[A-Z]{3}[0-9]{4}$/, MERCOSUL = /^[A-Z]{3}[0-9][A-Z][0-9]{2}$/;

  function csrf() {
    const m = document.cookie.match(/(?:^|; )csrftoken=([^;]+)/);
    if (m) return decodeURIComponent(m[1]);
    const i = document.querySelector('input[name=csrfmiddlewaretoken]');
    return i ? i.value : '';
  }

  let dados = null;
  let fila = [];

  // ── Sinal e dados ─────────────────────────────────────────────────────────
  const temSinal = () => navigator.onLine !== false;

  function mostrarSinal() {
    const barra = $('campo-sinal');
    const pend = fila.filter(i => F.PENDENTE.includes(i.estado)).length;
    const partes = [temSinal() ? 'Com sinal' : 'Sem sinal'];
    partes.push(dados ? `dados de ${dataHora(dados.gerado_em)}` : 'sem dados no celular');
    if (pend) partes.push(`${pend} para enviar`);
    $('sinal-texto').textContent = partes.join(' · ');
    barra.classList.toggle('sem', !temSinal());
    const n = $('n-pendencias');
    const avisos = pend + fila.filter(i => i.estado === 'recusado' && !i.descartado).length;
    n.textContent = avisos;
    n.hidden = !avisos;
  }

  async function carregarDados() {
    const d = await F.kv.ler('dados');
    dados = d && d.usuario === USUARIO ? d : null;
  }

  async function baixarDados() {
    if (!temSinal()) return false;
    try {
      const r = await fetch(ROTAS.dados, { credentials: 'same-origin', cache: 'no-store',
        headers: { 'X-Requested-With': 'fetch' } });
      if (!r.ok || r.redirected || !(r.headers.get('content-type') || '').includes('json')) return false;
      const d = await r.json();
      if (d.usuario !== USUARIO) return false;
      await F.kv.gravar('dados', d);
      dados = d;
      return true;
    } catch (e) { return false; }
  }

  async function lerFila() {
    fila = (await F.fila.listar()).filter(i => i.usuario === USUARIO);
  }

  // Carga/nota já gravada no celular (na fila ou enviada): sai das listas.
  function ocupada(tipo, chave) {
    return fila.some(i => i.tipo === tipo && i.estado !== 'recusado' && !i.descartado && i.chave_item === chave);
  }

  // ── Navegação (#apontar, #carga-<id>, #fora, #tickets, #ticket-<id>-<nota>, #pendencias) ──
  const VISTAS = ['apontar', 'carga', 'fora', 'tickets', 'ticket', 'pendencias'];
  function padrao() { return PODE_APONTAR ? 'apontar' : 'tickets'; }

  function mostrar(vista) {
    VISTAS.forEach(v => { $('v-' + v).hidden = v !== vista; });
    const aba = { carga: 'apontar', fora: 'apontar', ticket: 'tickets' }[vista] || vista;
    document.querySelectorAll('#campo-abas a').forEach(a => {
      a.classList.toggle('ativa', a.dataset.aba === aba);
      if (a.dataset.aba === aba) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');
    });
  }

  function rota() {
    const h = decodeURIComponent(location.hash.slice(1)) || padrao();
    if (h.startsWith('carga-')) {
      const c = cargaPorId(h.slice(6));
      if (c) { abrirCarga(c); mostrar('carga'); return; }
    } else if (h === 'fora' && foraAtual) {
      mostrar('fora'); return;
    } else if (h.startsWith('ticket-')) {
      const [id, ...nota] = h.slice(7).split('-');
      const t = (dados && dados.tickets || []).find(x => String(x.id_sgf) === id && x.nota === nota.join('-'));
      if (t) { abrirTicket(t); mostrar('ticket'); return; }
    } else if (VISTAS.includes(h)) {
      if (h === 'pendencias') desenharEnvios();
      mostrar(h); return;
    }
    mostrar(padrao());
  }
  window.addEventListener('hashchange', rota);

  function ir(hash) {
    if (location.hash === '#' + hash) rota(); else location.hash = hash;
  }

  // ── Lista de cargas ───────────────────────────────────────────────────────
  function cargasDisponiveis() {
    return (dados && dados.cargas || []).filter(c => !ocupada('APONTAMENTO', 'c' + c.id_sgf));
  }

  function cargaPorId(id) {
    if (cargaAvulsa && id === 'avulsa') return cargaAvulsa;
    return (dados && dados.cargas || []).find(c => String(c.id_sgf) === String(id)) || null;
  }

  function nomeFazenda(jur) {
    const f = (dados && dados.fazendas || []).find(x => x.jur_id === jur);
    return f ? f.nome : '';
  }

  function cartaoCarga(c) {
    const varias = (dados.fazendas || []).length > 1;
    return `<a class="carga" href="#carga-${c.id_sgf}">
      <span class="carga-icone" aria-hidden="true">${icone('ic-caminhao')}</span>
      <span class="info">
        <span class="nf">NF ${esc(c.nf)}</span>
        <span class="destino">${esc(c.cliente || '—')}</span>
        <span class="det">${num(c.volume_m3)} m³${c.carregamento ? ' · ' + dataHora(c.carregamento) : ''} ·
          ${c.avulsa ? '<span class="selo selo-amber">fora do SGF</span>' : `talhão <b>${esc(c.talhao_sgf || '—')}</b>`}</span>
        <span class="det">${esc(c.transportadora || 'sem transportadora')}${varias ? ' · ' + esc(nomeFazenda(c.fazenda)) : ''}</span>
      </span>${icone('ic-seta')}</a>`;
  }

  let somente = null;     // cargas da nota lida (mais de uma com o mesmo número)
  function desenharCargas() {
    const lista = $('lista-cargas');
    if (!dados) {
      lista.innerHTML = `<div class="card muted">${temSinal() ? 'Baixando os dados…'
        : 'Os dados ainda não foram baixados neste celular. Abra o app de campo uma vez com sinal.'}</div>`;
      $('contagem').textContent = '';
      return;
    }
    const sel = $('filtro-fazenda');
    if (sel.options.length <= 1 && (dados.fazendas || []).length > 1) {
      dados.fazendas.forEach(f => sel.add(new Option(f.nome, f.jur_id)));
      sel.hidden = false;
    }
    const faz = sel.value;
    const q = $('busca').value.replace(/\D/g, '');
    let cargas = somente || cargasDisponiveis();
    if (!somente) {
      cargas = cargas.filter(c => (!faz || String(c.fazenda) === faz) && (!q || String(c.nf).replace(/\D/g, ' ').includes(q)));
    }
    $('n-apontar').textContent = cargasDisponiveis().length || '';
    $('contagem').textContent = somente ? `${cargas.length} cargas com essa nota: escolha a carga.`
      : `${cargas.length} carga(s) a apontar`;
    lista.innerHTML = cargas.map(cartaoCarga).join('')
      || `<div class="card muted">Nenhuma carga a apontar${q ? ` com a nota "${esc(q)}"` : ''}.</div>`;
  }
  $('busca').addEventListener('input', () => { somente = null; desenharCargas(); });
  $('filtro-fazenda').addEventListener('change', () => { somente = null; desenharCargas(); });

  // ── Nota lida no DANFE ────────────────────────────────────────────────────
  function lerChave(digitos) {
    if (!/^\d{44}$/.test(digitos)) return null;
    const mes = Number(digitos.slice(4, 6));
    if (digitos.slice(20, 22) !== '55' || mes < 1 || mes > 12) return null;
    return { chave: digitos, ano: 2000 + Number(digitos.slice(2, 4)), mes, cnpj: digitos.slice(6, 20),
      nota: String(Number(digitos.slice(25, 34))) };
  }

  function cargasDaChave(ch, cargas) {
    const alvo = `${ch.ano}-${String(ch.mes).padStart(2, '0')}`;
    const exatas = [], porNumero = [];
    for (const c of cargas) {
      for (const n of c.notas || []) {
        if ((n.nota || '').replace(/^0+/, '') !== ch.nota) continue;
        if (n.chave) { if (n.chave === ch.chave) { exatas.push(c); break; } continue; }
        const d = (n.data_nf || '').slice(0, 7);
        if (!d || d === alvo) { porNumero.push(c); break; }
      }
    }
    return exatas.length ? exatas : porNumero;
  }

  function aviso(destino, texto, tipo) {
    $(destino).innerHTML = texto ? `<div class="msg ${tipo || 'info'}">${esc(texto)}</div>` : '';
  }

  let foraAtual = null;
  let cargaAvulsa = null;
  function chaveLida(digitos) {
    aviso('msg-chave', '');
    somente = null;
    const ch = lerChave(digitos);
    if (!ch) { aviso('msg-chave', 'Chave da NF-e inválida. Leia de novo.', 'error'); return; }
    if (!dados) { aviso('msg-chave', 'Os dados ainda não foram baixados neste celular: abra com sinal uma vez.', 'error'); return; }
    if (cargasDaChave(ch, (dados.cargas || []).filter(c => ocupada('APONTAMENTO', 'c' + c.id_sgf))).length) {
      aviso('msg-chave', `NF ${ch.nota} já foi apontada neste celular (veja em Envios).`, 'warning');
      return;
    }
    const achadas = cargasDaChave(ch, cargasDisponiveis());
    if (achadas.length === 1) { ir('carga-' + achadas[0].id_sgf); return; }
    if (achadas.length > 1) { somente = achadas; desenharCargas(); return; }
    if ((dados.emitentes || []).length && !dados.emitentes.includes(ch.cnpj)) {
      aviso('msg-chave', `NF ${ch.nota}: o emitente não é uma filial da FS Florestal. Confira se é a nota certa.`, 'error');
      return;
    }
    if (fila.some(i => i.tipo === 'APONTAMENTO' && i.campos.chave === ch.chave && i.estado !== 'recusado' && !i.descartado)) {
      aviso('msg-chave', `NF ${ch.nota} já foi apontada neste celular (veja em Envios).`, 'warning');
      return;
    }
    abrirFora(ch);
  }
  const formChave = $('form-chave');
  formChave.addEventListener('chave-lida', e => chaveLida(e.detail));
  formChave.addEventListener('submit', e => {
    e.preventDefault();
    const d = $('chave').value.replace(/\D/g, '');
    if (d.length !== 44) { aviso('msg-chave', `A chave da NF-e tem 44 dígitos; vieram ${d.length}.`, 'error'); return; }
    chaveLida(d);
  });

  function abrirFora(ch) {
    foraAtual = ch;
    $('fora-titulo').textContent = `NF ${ch.nota} fora das cargas do celular`;
    $('fora-texto').textContent = `Emitida em ${String(ch.mes).padStart(2, '0')}/${ch.ano}. Não está nas cargas do SGF guardadas `
      + `neste celular: é venda fora do SGF, ou a carga ainda não tinha chegado quando os dados foram baixados `
      + `(${dataHora(dados.gerado_em)}). Escolha a fazenda: no envio, o servidor confere.`;
    const fazendas = dados.fazendas || [];
    $('fora-fazendas').innerHTML = fazendas.map(f => `<div class="talhao-op">
      <input type="radio" name="fora-fazenda" id="ff-${f.jur_id}" value="${f.jur_id}" ${fazendas.length === 1 ? 'checked' : ''}>
      <label for="ff-${f.jur_id}"><span class="cod">${esc(f.nome)}</span><span class="info">${esc(f.numero_jur)}</span></label></div>`).join('');
    ir('fora');
  }
  $('btn-fora').addEventListener('click', () => {
    const r = document.querySelector('input[name=fora-fazenda]:checked');
    if (!r || !foraAtual) return;
    cargaAvulsa = { id_sgf: 'avulsa', avulsa: true, chave: foraAtual.chave, nf: foraAtual.nota,
      fazenda: Number(r.value), talhao_sgf: '', volume_m3: null, cliente: '', transportadora: '' };
    ir('carga-avulsa');
  });

  // ── Apontar ───────────────────────────────────────────────────────────────
  let cargaAtual = null;
  let fotoAtual = null;
  const campoPlaca = $('placa');
  const infoPlaca = $('placa-info');
  const statusFoto = $('foto-status');
  const btnEnviar = $('btn-enviar');
  const obs = $('observacao');

  function passo(n) {
    $('passo-placa').hidden = n !== 1;
    $('passo-talhao').hidden = n !== 2;
    $('btn-continuar').hidden = n !== 1;
    btnEnviar.hidden = n !== 2;
    $('btn-voltar-placa').hidden = n !== 2;
    $('passos').querySelectorAll('li').forEach(li => {
      const k = +li.dataset.n;
      li.className = k < n ? 'feito' : (k === n ? 'atual' : '');
    });
    window.scrollTo({ top: 0 });
  }

  function abrirCarga(c) {
    if (cargaAtual === c) return;       // voltou para a mesma carga: mantém o que já foi feito
    cargaAtual = c;
    fotoAtual = null;
    $('foto_id').value = '';
    $('foto-previa').hidden = true;
    $('bloco-foto').classList.remove('tem-foto');
    $('bloco-foto').querySelectorAll('.foto-alvo .rot').forEach(r => { r.textContent = 'Tocar para fotografar'; });
    statusFoto.textContent = '';
    statusFoto.className = 'status-foto';
    campoPlaca.value = '';
    campoPlaca.dataset.lida = '';
    infoPlaca.dataset.base = '';
    campoPlaca.dispatchEvent(new Event('input'));
    obs.value = '';
    $('erro-apontar').hidden = true;
    $('bloco-foto').dataset.exige = dados.exige_foto === false ? '' : '1';
    $('carga-resumo').innerHTML = `<span class="nf">NF ${esc(c.nf)}</span>
      <span class="destino">${esc(c.cliente || (c.avulsa ? 'Venda fora do SGF' : '—'))}</span>
      <span class="det">${esc(c.transportadora || (c.avulsa ? esc(nomeFazenda(c.fazenda)) : 'sem transportadora'))}</span>
      <span class="det">${c.volume_m3 != null ? num(c.volume_m3) + ' m³ · ' : ''}${c.avulsa ? '<span class="selo selo-amber">fora do SGF</span>'
        : `talhão SGF <b>${esc(c.talhao_sgf || '—')}</b>`}</span>`;
    const faz = (dados.fazendas || []).find(f => f.jur_id === c.fazenda) || { talhoes: [] };
    // Caminhão programado no LogBio (13/12/2026): o da nota ou os a caminho da fazenda.
    // Fora do SGF: o LogBio já traz a NF na viagem — vale o caminhão da nota lida; sem ele, os sem nota.
    let progs = c.programados;
    if (!progs) {
      const minhas = String(c.nf || '').split(/[^0-9]+/).filter(Boolean).map(n => n.replace(/^0+/, ''));
      const cams = faz.caminhoes || [];
      const daNota = cams.filter(p => p.nf && minhas.includes(p.nf));
      progs = daNota.length ? daNota.map(p => ({ ...p, origem: 'nota' })) : cams.filter(p => !p.nf);
    }
    if (window.CaminhaoLogbio) CaminhaoLogbio.mostrar($('logbio'), progs, campoPlaca);
    const visiveis = faz.talhoes.filter(t => !t.bloqueado || t.codigo === c.talhao_sgf);
    const bloq = faz.talhoes.filter(t => t.bloqueado && t.codigo !== c.talhao_sgf);
    $('ajuda-talhao').textContent = c.avulsa
      ? `Nota fora do SGF: escolha o talhão do inventário da fazenda.${dados.avulsa_aprova ? ' Vai para aprovação do administrador.' : ''}`
      : 'O talhão do SGF já vem marcado. Se for outro, vai para aprovação.';
    $('talhoes').innerHTML = visiveis.map(t => `<div class="talhao-op">
        <input type="radio" name="talhao" id="t-${esc(t.codigo)}" value="${esc(t.codigo)}" ${t.codigo === c.talhao_sgf ? 'checked' : ''}
               ${c.avulsa || t.codigo === c.talhao_sgf ? 'data-sgf="1"' : ''}>
        <label for="t-${esc(t.codigo)}"><span class="cod">${esc(t.codigo)}</span><span class="info">
          ${t.codigo === c.talhao_sgf ? '<span class="selo selo-blue">SGF</span>' : ''}
          ${t.bloqueado ? '<span class="selo selo-red">Bloqueado</span>'
            : (t.saldo_m3 != null ? `<span class="m3">${num(t.saldo_m3, 0)} m³</span>` : 'sem limite')}</span></label></div>`).join('')
      || '<div class="card muted">A fazenda não tem talhões no inventário.</div>';
    $('bloqueados').hidden = !bloq.length;
    $('bloqueados-rot').textContent = `Ver talhões bloqueados (${bloq.length})`;
    $('lista-bloq').innerHTML = bloq.map(t => `<span>${icone('ic-cadeado')} ${esc(t.codigo)}</span>`).join('');
    document.querySelectorAll('input[name=talhao]').forEach(r => r.addEventListener('change', atualizarTalhao));
    atualizarTalhao();
    passo(1);
  }

  function atualizarTalhao() {
    const r = document.querySelector('input[name=talhao]:checked');
    const diferente = !!(r && !r.dataset.sgf);
    btnEnviar.textContent = diferente ? 'Enviar para aprovação' : (r ? `Confirmar talhão ${r.value}` : 'Confirmar talhão');
    btnEnviar.classList.toggle('btn-amarelo', diferente);
    btnEnviar.classList.toggle('btn-primario', !diferente);
    $('obrigatorio').hidden = !diferente;
    $('rot-obs').hidden = diferente;
    $('aviso-diferente').hidden = !diferente;
    $('aviso-diferente-texto').textContent = cargaAtual
      ? `Diferente do SGF (${cargaAtual.talhao_sgf}). A carga vai para aprovação do administrador.` : '';
  }

  // Foto pronta (static/foto_placa.js, modo local): fica no celular; com
  // sinal, a placa é lida agora para pré-preencher.
  $('bloco-foto').addEventListener('foto-pronta', async e => {
    fotoAtual = e.detail;
    $('foto_id').value = 'local';
    const previa = $('foto-previa');
    if (previa.src) URL_objeto.revoke(previa.src);
    previa.src = URL_objeto.criar(fotoAtual.blob);
    previa.hidden = false;
    statusFoto.className = 'status-foto';
    if (!temSinal()) {
      statusFoto.textContent = 'Sem sinal: digite a placa olhando o caminhão. A foto vai junto e é conferida no envio.';
      campoPlaca.focus();
      return;
    }
    statusFoto.textContent = 'Lendo a placa…';
    const lida = await lerPlacaAgora(fotoAtual.blob);
    if (fotoAtual === null || fotoAtual.blob !== e.detail.blob) return;    // outra foto no meio
    if (lida && lida.placa) {
      campoPlaca.dataset.lida = lida.placa;
      if (!campoPlaca.value || campoPlaca.value === campoPlaca.dataset.lidaAnterior) campoPlaca.value = lida.placa;
      campoPlaca.dataset.lidaAnterior = lida.placa;
      infoPlaca.dataset.base = `Placa lida na foto (${Math.round((lida.confianca || 0) * 100)}% de confiança). Confira.`;
      statusFoto.textContent = 'Foto guardada.';
      statusFoto.className = 'status-foto gps-ok';
    } else {
      infoPlaca.dataset.base = lida ? 'Não foi possível ler a placa na foto: digite.' : '';
      statusFoto.textContent = lida ? 'Foto guardada, mas a placa não foi lida: digite a placa.'
        : 'Foto guardada. Sinal fraco: digite a placa; a foto é conferida no envio.';
      statusFoto.className = 'status-foto aviso';
      campoPlaca.focus();
    }
    if (fotoAtual.ruim && window.qualidadeFoto) statusFoto.textContent += ' ' + qualidadeFoto.mensagem(fotoAtual.ruim);
    campoPlaca.dispatchEvent(new Event('input'));
  });

  async function lerPlacaAgora(blob) {
    const ctl = new AbortController();
    const t = setTimeout(() => ctl.abort(), 20000);
    try {
      const fd = new FormData();
      fd.append('foto', blob, 'placa.jpg');
      const r = await fetch(ROTAS.placa, { method: 'POST', body: fd, credentials: 'same-origin', signal: ctl.signal,
        headers: { 'X-CSRFToken': csrf(), 'X-Requested-With': 'fetch' } });
      if (!r.ok || !(r.headers.get('content-type') || '').includes('json')) return null;
      return await r.json();
    } catch (e) { return null; } finally { clearTimeout(t); }
  }

  $('btn-continuar').addEventListener('click', () => {
    const exige = $('bloco-foto').dataset.exige === '1';
    if (exige && !fotoAtual) {
      statusFoto.textContent = 'Tire a foto do caminhão para continuar.';
      statusFoto.className = 'status-foto erro';
      return;
    }
    const v = campoPlaca.value;
    if ((exige || v) && !(ANTIGA.test(v) || MERCOSUL.test(v))) {
      campoPlaca.setCustomValidity(v ? 'Placa inválida: use ABC1234 ou ABC1D23 (Mercosul).' : 'Informe a placa do caminhão.');
      campoPlaca.reportValidity();
      campoPlaca.setCustomValidity('');
      return;
    }
    passo(2);
  });
  $('btn-voltar-placa').addEventListener('click', () => passo(1));

  $('form-apontar').addEventListener('submit', async e => {
    e.preventDefault();
    const erro = $('erro-apontar');
    const r = document.querySelector('input[name=talhao]:checked');
    const falha = t => { erro.textContent = t; erro.hidden = false; erro.scrollIntoView({ block: 'center' }); };
    if (!cargaAtual) return;
    if (!r) return falha('Escolha o talhão.');
    if (!r.dataset.sgf && !obs.value.trim()) { obs.focus(); return falha('Informe o motivo de o talhão ser diferente do SGF.'); }
    erro.hidden = true;
    const c = cargaAtual;
    const uuid = F.novoUuid();
    const p = fotoAtual && fotoAtual.posicao;
    const campos = {
      uuid, nf: c.nf, talhao: r.value, observacao: obs.value.trim(), placa: campoPlaca.value,
      feito_em: new Date().toISOString(),
      tirada_em: fotoAtual ? new Date(fotoAtual.tiradaEm || Date.now()).toISOString() : '',
      flash: fotoAtual && fotoAtual.flash ? '1' : '0',
      latitude: p ? p.latitude : '', longitude: p ? p.longitude : '', precisao: p ? p.precisao : '',
    };
    if (c.avulsa) { campos.chave = c.chave; campos.fazenda = c.fazenda; } else { campos.id_sgf = c.id_sgf; }
    await F.fila.gravar({
      uuid, tipo: 'APONTAMENTO', usuario: USUARIO, url: ROTAS.apontamento, estado: 'aguardando',
      criado_em: campos.feito_em, chave_item: c.avulsa ? 'k' + c.chave : 'c' + c.id_sgf,
      titulo: `NF ${c.nf}`, detalhe: `Talhão ${r.value} · placa ${campoPlaca.value || '—'}`,
      campos, foto: fotoAtual ? fotoAtual.blob : null, nome_foto: 'placa.jpg',
    });
    cargaAtual = null;
    cargaAvulsa = null;
    foraAtual = null;
    if (navigator.vibrate) navigator.vibrate(60);
    await lerFila();
    aviso('msg-chave', `NF ${c.nf} guardada no celular. ${temSinal() ? 'Enviando…' : 'Vai sozinha quando tiver sinal.'}`, 'success');
    ir('apontar');
    pedirEnvio();
  });

  // ── Tickets ───────────────────────────────────────────────────────────────
  function ticketsDisponiveis() {
    return (dados && dados.tickets || []).filter(t => !ocupada('TICKET', `t${t.id_sgf}-${t.nota}`));
  }

  function desenharTickets() {
    const lista = $('lista-tickets');
    if (!dados) { lista.innerHTML = '<div class="card muted">Os dados ainda não foram baixados neste celular.</div>'; return; }
    const q = $('busca-tickets').value.trim().toUpperCase();
    const todos = ticketsDisponiveis();
    const itens = todos.filter(t => !q || `${t.nota} ${t.nf} ${t.cliente}`.toUpperCase().includes(q));
    $('n-tickets').textContent = todos.length || '';
    $('contagem-tickets').textContent = `${itens.length} nota(s) sem ticket`;
    lista.innerHTML = itens.map(t => `<a class="carga" href="#ticket-${t.id_sgf}-${encodeURIComponent(t.nota)}">
      <span class="carga-icone" aria-hidden="true">${icone('ic-ticket')}</span>
      <span class="info"><span class="nf">NF ${esc(t.nota)}</span><span class="destino">${esc(t.cliente || '—')}</span>
        <span class="det">emitida ${dataBR(t.data_nf)} · ${num(t.volume_m3)} m³${t.placa ? ' · placa ' + esc(t.placa) : ''}</span>
        <span class="det">${esc(t.fazenda)}${t.transportadora ? ' · ' + esc(t.transportadora) : ''}</span></span>
      ${icone('ic-seta')}</a>`).join('') || '<div class="card muted">Nenhuma nota esperando ticket.</div>';
  }
  $('busca-tickets').addEventListener('input', desenharTickets);

  let ticketAtual = null;
  let comprovante = null;     // {blob, nome, pdf}
  function abrirTicket(t) {
    if (ticketAtual === t) return;
    ticketAtual = t;
    comprovante = null;
    $('ticket-previa').hidden = true;
    $('ticket-foto-status').textContent = '';
    $('erro-ticket').hidden = true;
    const hoje = new Date();
    $('t-data').value = `${hoje.getFullYear()}-${String(hoje.getMonth() + 1).padStart(2, '0')}-${String(hoje.getDate()).padStart(2, '0')}`;
    $('t-hora').value = '';
    $('t-volume').value = '';
    $('t-peso').value = '';
    $('t-obs').value = '';
    $('campo-volume').hidden = t.unidade === 'TO';
    $('campo-peso').hidden = t.unidade === 'M3';
    $('ticket-resumo').innerHTML = `<span class="nf">NF ${esc(t.nota)}</span><span class="destino">${esc(t.cliente || '—')}</span>
      <span class="det">emitida ${dataBR(t.data_nf)} · ${num(t.volume_m3)} m³ · ${t.unidade === 'TO' ? 'pesada (t)' : 'medida (m³)'}</span>`;
  }

  function reduzirImagem(arquivo, lado) {
    return createImageBitmap(arquivo).then(bmp => {
      const esc2 = Math.min(1, lado / Math.max(bmp.width, bmp.height));
      const c = document.createElement('canvas');
      c.width = Math.round(bmp.width * esc2);
      c.height = Math.round(bmp.height * esc2);
      c.getContext('2d').drawImage(bmp, 0, 0, c.width, c.height);
      return new Promise(ok => c.toBlob(ok, 'image/jpeg', 0.88));
    });
  }

  async function receberComprovante(input) {
    const arq = input.files && input.files[0];
    input.value = '';
    if (!arq) return;
    const pdf = arq.type === 'application/pdf' || /\.pdf$/i.test(arq.name);
    let blob = arq;
    if (!pdf) { try { blob = await reduzirImagem(arq, 2400); } catch (e) { blob = arq; } }
    comprovante = { blob, nome: pdf ? 'ticket.pdf' : 'ticket.jpg', pdf };
    const previa = $('ticket-previa');
    previa.hidden = pdf;
    if (!pdf) previa.src = window.URL.createObjectURL(blob);
    $('ticket-foto-status').textContent = pdf ? `PDF anexado (${arq.name}).` : 'Foto guardada.';
    $('ticket-foto-status').className = 'status-foto gps-ok';
  }
  $('ticket-foto-camera').addEventListener('change', e => receberComprovante(e.target));
  $('ticket-foto-arquivo').addEventListener('change', e => receberComprovante(e.target));

  function posicaoRapida() {
    if (!('geolocation' in navigator) || !window.isSecureContext) return Promise.resolve(null);
    return new Promise(ok => navigator.geolocation.getCurrentPosition(
      p => ok({ latitude: p.coords.latitude, longitude: p.coords.longitude, precisao: p.coords.accuracy }),
      () => ok(null), { enableHighAccuracy: false, maximumAge: 300000, timeout: 6000 }));
  }

  function numeroValido(txt) {
    const v = Number(String(txt).trim().replace(/\./g, '').replace(',', '.'));
    return txt.trim() !== '' && isFinite(v) && v > 0;
  }

  $('form-ticket').addEventListener('submit', async e => {
    e.preventDefault();
    const t = ticketAtual;
    const erro = $('erro-ticket');
    const falha = txt => { erro.textContent = txt; erro.hidden = false; erro.scrollIntoView({ block: 'center' }); };
    if (!t) return;
    if (!comprovante) return falha('Fotografe o ticket (ou anexe o PDF).');
    if (!$('t-data').value || !$('t-hora').value) return falha('Informe a data e a hora da descarga (estão no ticket).');
    // Mesmas regras do servidor (descarga/servicos.py): avisa já, não depois de horas na fila.
    const descarga = new Date(`${$('t-data').value}T${$('t-hora').value}`);
    if (descarga.getTime() > Date.now() + 15 * 60000) return falha('A data/hora da descarga está no futuro.');
    if (t.data_nf && $('t-data').value < t.data_nf) return falha(`A descarga não pode ser antes da emissão da nota (${dataBR(t.data_nf)}).`);
    const vol = $('t-volume').value, peso = $('t-peso').value;
    if (t.unidade === 'M3' && !numeroValido(vol)) return falha('Informe a medição (m³) do ticket.');
    if (t.unidade === 'TO' && !numeroValido(peso)) return falha('Informe o peso líquido (t) do ticket.');
    if (!t.unidade && !numeroValido(vol) && !numeroValido(peso)) return falha('Informe a medição (m³) ou o peso líquido (t).');
    erro.hidden = true;
    const p = await posicaoRapida();
    const uuid = F.novoUuid();
    const campos = {
      uuid, id_sgf: t.id_sgf, nota: t.nota, descarregado_data: $('t-data').value, descarregado_hora: $('t-hora').value,
      volume_m3: t.unidade === 'TO' ? '' : vol, peso_liquido_t: t.unidade === 'M3' ? '' : peso,
      observacao: $('t-obs').value.trim(), feito_em: new Date().toISOString(),
      latitude: p ? p.latitude : '', longitude: p ? p.longitude : '', precisao: p ? p.precisao : '',
    };
    await F.fila.gravar({
      uuid, tipo: 'TICKET', usuario: USUARIO, url: ROTAS.ticket, estado: 'aguardando', criado_em: campos.feito_em,
      chave_item: `t${t.id_sgf}-${t.nota}`, titulo: `Ticket da NF ${t.nota}`,
      detalhe: `${t.cliente || ''} · ${t.unidade === 'TO' ? (peso + ' t') : (vol + ' m³')}`,
      campos, foto: comprovante.blob, nome_foto: comprovante.nome,
    });
    ticketAtual = null;
    comprovante = null;
    await lerFila();
    ir('tickets');
    pedirEnvio();
  });

  // ── Envios ────────────────────────────────────────────────────────────────
  function seloEstado(i) {
    if (i.estado === 'aguardando') return '<span class="selo selo-gray">Aguardando sinal</span>';
    // "enviando" parado há mais de 2 min = o app fechou no meio; vai de novo (offline_db.js).
    if (i.estado === 'enviando' && Date.now() - (i.tentou_em || 0) < 120000) return '<span class="selo selo-blue">Enviando…</span>';
    if (i.estado === 'erro' || i.estado === 'enviando') return `<span class="selo selo-amber">Não enviado ainda</span>`;
    if (i.estado === 'ok') {
      return i.resposta && i.resposta.situacao === 'PENDENTE' ? '<span class="selo selo-amber">Enviado: aguardando aprovação</span>'
        : '<span class="selo selo-green">Gravado</span>';
    }
    return '<span class="selo selo-red">Não gravado</span>';
  }

  function desenharEnvios() {
    const itens = fila.filter(i => !i.descartado).sort((a, b) => (b.criado_em || '').localeCompare(a.criado_em || ''));
    $('btn-enviar-agora').hidden = !itens.some(i => i.estado === 'aguardando' || i.estado === 'erro');
    $('lista-envios').innerHTML = itens.map(i => {
      const msg = i.estado === 'recusado' || i.estado === 'ok' ? (i.resposta && i.resposta.mensagem) : i.erro;
      const acao = i.estado === 'recusado' ? `<button type="button" class="btn btn-mini" data-descartar="${esc(i.uuid)}">Entendi</button>`
        : (i.estado === 'aguardando' || i.estado === 'erro'
          ? `<button type="button" class="btn btn-mini btn-perigo" data-excluir="${esc(i.uuid)}">Excluir</button>` : '');
      return `<div class="carga envio envio-${esc(i.estado)}">
        <span class="carga-icone" aria-hidden="true">${icone(i.tipo === 'TICKET' ? 'ic-ticket' : 'ic-caminhao')}</span>
        <span class="info"><span class="nf">${esc(i.titulo)} ${seloEstado(i)}</span>
          <span class="det">${esc(i.detalhe || '')}</span>
          <span class="det">Feito ${dataHora(i.criado_em)}${i.enviado_em ? ' · enviado ' + dataHora(i.enviado_em) : ''}</span>
          ${msg ? `<span class="det">${esc(msg)}</span>` : ''}</span>${acao}</div>`;
    }).join('') || '<div class="card muted">Nada gravado neste celular nos últimos dias.</div>';
  }

  $('lista-envios').addEventListener('click', async e => {
    const b = e.target.closest('button');
    if (!b) return;
    if (b.dataset.descartar) await F.fila.mudar(b.dataset.descartar, { descartado: true });
    if (b.dataset.excluir) {
      if (!confirm('Excluir este registro? Ele não será enviado.')) return;
      await F.fila.remover(b.dataset.excluir);
    }
    await atualizarTudo();
  });

  // ── Envio da fila ─────────────────────────────────────────────────────────
  function pedirEnvio() {
    desenharTudo();
    // Android: o service worker manda mesmo com a página fechada.
    if ('serviceWorker' in navigator) {
      navigator.serviceWorker.ready.then(reg => reg.sync && reg.sync.register('fila-campo')).catch(() => null);
    }
    sincronizar();
  }

  let sincronizando = false;
  async function sincronizar() {
    if (sincronizando || !temSinal()) { mostrarSinal(); return; }
    sincronizando = true;
    try {
      await F.kv.gravar('csrf', csrf());
      const r = await F.enviarPendentes();
      if (r && (r.enviados || r.recusados)) await baixarDados();
      if (r && r.recusados) aviso('msg-chave', `${r.recusados} envio(s) não foram gravados: veja em Envios.`, 'error');
    } catch (e) { /* tenta de novo depois */ } finally {
      sincronizando = false;
      await atualizarTudo();
    }
  }

  function desenharTudo() {
    mostrarSinal();
    desenharCargas();
    desenharTickets();
    if (!$('v-pendencias').hidden) desenharEnvios();
  }

  async function atualizarTudo() {
    await lerFila();
    desenharTudo();
  }

  try { new BroadcastChannel('fila-campo').onmessage = () => atualizarTudo(); } catch (e) { /* sem canal */ }
  window.addEventListener('online', () => { mostrarSinal(); baixarDados().then(desenharTudo); sincronizar(); });
  window.addEventListener('offline', mostrarSinal);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) sincronizar(); });
  setInterval(sincronizar, 45000);
  setInterval(() => { baixarDados().then(ok => { if (ok) desenharTudo(); }); }, 5 * 60000);
  $('btn-atualizar').addEventListener('click', async () => {
    $('btn-atualizar').disabled = true;
    const ok = await baixarDados();
    $('btn-atualizar').disabled = false;
    if (!ok) aviso('msg-chave', temSinal() ? 'Não foi possível baixar os dados agora.' : 'Sem sinal: os dados são os do celular.', 'warning');
    await sincronizar();
  });
  $('btn-enviar-agora').addEventListener('click', sincronizar);

  // ── Início ────────────────────────────────────────────────────────────────
  (async function iniciar() {
    document.querySelectorAll('#campo-abas a').forEach(a => {
      if (a.dataset.aba === 'apontar') a.hidden = !PODE_APONTAR;
      if (a.dataset.aba === 'tickets') a.hidden = !PODE_DESCARGA;
    });
    // Sem câmera ao vivo (sem HTTPS): o botão grande abre a câmera do celular.
    if ($('btn-foto').hidden) { $('alvo-nativo').hidden = false; $('link-nativo').hidden = true; }
    const cam = $('btn-camera'), fotoCod = $('btn-foto-codigo');
    if (cam.hidden && !fotoCod.hidden) { fotoCod.classList.add('btn-primario', 'btn-grande'); }
    if (window.matchMedia && matchMedia('(min-width: 901px)').matches) $('digitar-chave').open = true;
    await F.kv.gravar('usuario', USUARIO);
    await F.kv.gravar('csrf', csrf());
    await carregarDados();
    await lerFila();
    rota();
    desenharTudo();
    const ler = new URLSearchParams(location.search).get('ler') === '1';
    if (ler) { history.replaceState(null, '', location.pathname + location.hash); if (!cam.hidden) cam.click(); }
    if (await baixarDados()) { desenharTudo(); if (/^#(carga|ticket)-/.test(location.hash)) rota(); }
    sincronizar();
  })();
})();
