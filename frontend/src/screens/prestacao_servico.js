import { api } from '../api.js';
import { toast, showModal, closeModal, debounce } from '../app.js';
import { esc, fmtData } from '../lib/formatar.js';
import { soFornecedores } from '../lib/parceiros.js';

const TIPOS = [
  { v: 'COLHEITA', label: 'Colheita' },
  { v: 'ESTRADAS', label: 'Estradas' },
];

// Caches de módulo: os selects de FK do modal precisam da lista inteira, e
// buscá-la a cada abertura do formulário é uma ida ao servidor por clique.
let _fornecedores = [];
let _contratos    = [];
let _jurMap       = {};   // numero_jur -> fazenda, p/ rotular o contrato no select

export async function renderPrestacaoServico() {
  const root = document.getElementById('screen-root');
  root.innerHTML = `
    <div class="topbar">
      <h2>Prestação de Serviço</h2>
      <button class="btn btn-primary" id="btn-nova-ps">+ Novo contrato</button>
    </div>
    <div class="content">
      <div class="card">
        <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-bottom:12px">
          <input id="ps-busca" class="input" data-readonly-ok placeholder="Buscar prestador ou nº do contrato..."
                 style="max-width:280px" oninput="window._carregarPSDebounced()">
          <select id="ps-tipo" class="input" data-readonly-ok style="max-width:160px"
                  onchange="window._carregarPS()">
            <option value="">Todos os tipos</option>
            ${TIPOS.map(t => `<option value="${t.v}">${t.label}</option>`).join('')}
          </select>
          <select id="ps-ativo" class="input" data-readonly-ok style="max-width:150px"
                  onchange="window._carregarPS()">
            <option value="">Ativos e inativos</option>
            <option value="1" selected>Só ativos</option>
            <option value="0">Só inativos</option>
          </select>
        </div>
        <div id="lista-ps"><div class="loading">Carregando...</div></div>
      </div>
    </div>`;

  document.getElementById('btn-nova-ps').onclick = () => abrirForm(null);
  window._carregarPS = carregar;
  window._carregarPSDebounced = debounce(carregar, 300);

  // Uma vez por entrada na tela — os selects do modal leem daqui.
  const [forns, cts, jurs] = await Promise.all([
    api.fornecedores.listar().catch(() => []),
    api.contratos.listar().catch(() => []),
    api.florestal.jurListar().catch(() => []),
  ]);
  _fornecedores = forns;
  _contratos    = cts;
  // A fazenda do JUR vence a do contrato, mesma precedência de
  // core/views/analises.py::_fazenda_map — e 130 dos contratos só têm fazenda
  // por esse caminho.
  _jurMap = Object.fromEntries(
    (jurs || []).filter(j => j.numero_jur).map(j => [j.numero_jur, j.fazenda || j.nome_fomentado || '']));

  await carregar();
}

function _rotuloContrato(c) {
  const faz = _jurMap[c.numero_jur] || c.fazenda || '';
  const jur = c.numero_jur ? ` · ${c.numero_jur}` : '';
  return `${c.numero_contrato || '(s/nº)'}${jur} — ${c.fornecedor_nome || ''}${faz ? ' · ' + faz : ''}`;
}

async function carregar() {
  const el = document.getElementById('lista-ps');
  if (!el) return;
  const busca = (document.getElementById('ps-busca')?.value || '').trim().toLowerCase();
  const tipo  = document.getElementById('ps-tipo')?.value || '';
  const ativo = document.getElementById('ps-ativo')?.value ?? '';

  try {
    const params = {};
    if (tipo) params.tipo = tipo;
    if (ativo !== '') params.ativo = ativo;
    let data = await api.prestacaoServico.listar(params);

    // Busca no cliente: a lista é pequena (cadastro), e assim o filtro pega
    // prestador e número do contrato sem endpoint novo.
    if (busca) {
      data = data.filter(c =>
        (c.prestador_nome || '').toLowerCase().includes(busca) ||
        (c.numero_contrato || '').toLowerCase().includes(busca));
    }

    if (!data.length) {
      el.innerHTML = '<div class="empty-state">Nenhum contrato de prestação cadastrado.</div>';
      return;
    }
    el.innerHTML = data.map(cardContrato).join('');
  } catch (e) {
    el.innerHTML = `<div class="empty-state text-muted">Erro: ${esc(e.message)}</div>`;
  }
}

function cardContrato(c) {
  // "un." e não "m³": o preço é na unidade nativa do material, que pode ser
  // m³, TO ou KG conforme o contrato de compra alvo.
  const preco = v => v == null ? '—' : 'R$ ' + Number(v).toLocaleString('pt-BR',
    { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + '/un.';
  const alvos = c.alvos || [];
  return `
    <div class="card" style="margin-bottom:10px;padding:14px">
      <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:10px">
        <div>
          <div style="font-weight:600">
            ${esc(c.prestador_nome)}
            ${c.ativo ? '' : '<span class="badge" style="margin-left:6px;background:var(--bg2);color:var(--text3)">inativo</span>'}
          </div>
          <div style="font-size:12px;color:var(--text2);margin-top:2px">
            ${esc(c.numero_contrato || 's/nº')} · ${fmtData(c.data_inicio)} a ${fmtData(c.data_fim)}
          </div>
          <div style="font-size:12px;color:var(--text2);margin-top:4px">
            Colheita <strong>${preco(c.preco_colheita)}</strong>
            &nbsp;·&nbsp; Estradas <strong>${preco(c.preco_estradas)}</strong>
          </div>
        </div>
        <div style="display:flex;gap:6px;flex-shrink:0">
          <button class="btn btn-sm" onclick="window._editPS(${c.id})">Editar</button>
          <button class="btn btn-sm" onclick="window._delPS(${c.id})">Excluir</button>
        </div>
      </div>

      <div style="background:var(--bg2);border-radius:6px;padding:10px;margin-top:10px">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px">
          <span style="font-size:11px;font-weight:600;color:var(--text2);text-transform:uppercase;letter-spacing:.05em">
            Clientes-alvo (${alvos.length})
          </span>
          <button class="btn btn-sm" onclick="window._novoAlvo(${c.id})">+ Alvo</button>
        </div>
        ${alvos.length ? `
        <div style="overflow-x:auto">
          <table class="tbl-compact">
            <thead><tr>
              <th>Tipo</th><th>Contrato de compra</th><th>Fornecedor</th><th>Fazenda</th><th></th>
            </tr></thead>
            <tbody>${alvos.map(a => `
              <tr>
                <td><span class="badge badge-blue">${esc(a.tipo_label || a.tipo)}</span></td>
                <td style="font-size:11px">${esc(a.numero_contrato || a.numero_jur || '—')}</td>
                <td style="font-size:11px">${esc(a.fornecedor_nome || '—')}</td>
                <td style="font-size:11px">${esc(a.fazenda || '—')}</td>
                <td style="text-align:right">
                  <button class="btn btn-sm" onclick="window._delAlvo(${c.id},${a.id})">×</button>
                </td>
              </tr>`).join('')}</tbody>
          </table>
        </div>` : '<div style="font-size:12px;color:var(--text3)">Sem alvo — este contrato não alimenta custo nenhum.</div>'}
      </div>
    </div>`;
}

// ── Seletor de clientes-alvo ─────────────────────────────────────────────────
// Lista pesquisável com seleção múltipla. Um <select> simples não serve aqui:
// são ~195 contratos de compra, e o usuário procura por fazenda ou fornecedor,
// não pelo número.
//
// A seleção vive num Set fora do HTML, então sobrevive ao redesenho a cada
// tecla digitada na busca — marcar, filtrar de novo e marcar mais continua
// somando, em vez de perder o que já estava marcado.
//
// Tipo também é múltiplo: marcar Colheita E Estradas com 3 contratos gera os
// 6 alvos (contrato × tipo), que é como o cadastro é preenchido na prática.
function montarPickerAlvos(boxId, { jaUsados = new Set() } = {}) {
  const sel   = new Set();          // contrato_compra_id selecionados
  const tipos = new Set(['COLHEITA']);

  const texto = (c) => `${c.numero_contrato || ''} ${c.numero_jur || ''} ${c.fornecedor_nome || ''} ${_jurMap[c.numero_jur] || c.fazenda || ''}`.toLowerCase();

  // Contrato já usado em TODOS os tipos marcados não tem o que acrescentar.
  const disponivel = (c) => [...tipos].some(t => !jaUsados.has(`${c.id}|${t}`));

  // Agrupa por nº JUR — é como o usuário enxerga o alvo ("a fazenda F0006"),
  // e um mesmo JUR pode estar quebrado em vários contratos de compra
  // (C0004,C0006V tem 3; CG0414 tem 4).
  //
  // Só que 173 dos 180 JURs têm UM contrato: dar cabeçalho + filho a cada um
  // seria dobrar a altura da lista sem informação nova. Então JUR de contrato
  // único vira UMA linha, e só o JUR com vários ganha cabeçalho com os filhos
  // indentados. O que se guarda continua sendo o contrato de compra, em
  // qualquer um dos dois casos.
  function agrupar(lista) {
    const g = new Map();
    for (const c of lista) {
      const k = (c.numero_jur || '').trim() || '\u0000sem';
      if (!g.has(k)) g.set(k, []);
      g.get(k).push(c);
    }
    return [...g.entries()].sort((a, b) =>
      a[0] === '\u0000sem' ? 1 : b[0] === '\u0000sem' ? -1 : a[0].localeCompare(b[0]));
  }

  const rotuloJur = (jur, cs) => {
    const c = cs[0];
    const faz = _jurMap[jur] || c.fazenda || '';
    return `${jur} — ${c.fornecedor_nome || ''}${faz ? ' \u00b7 ' + faz : ''}`;
  };

  const linhaCheck = (attr, valor, marcado, rotulo, indent = false) => `
    <label style="display:flex;align-items:center;gap:8px;padding:5px 8px;cursor:pointer;
                  border-bottom:1px solid var(--border);${indent ? 'padding-left:30px;background:var(--bg2)' : ''}">
      <input type="checkbox" ${attr}="${valor}" ${marcado ? 'checked' : ''}>
      <span style="font-size:12px;line-height:1.3">${rotulo}</span>
    </label>`;

  function render() {
    const box = document.getElementById(boxId);
    if (!box) return;
    const termo = (document.getElementById(boxId + '-busca')?.value || '').trim().toLowerCase();
    const lista = _contratos.filter(c => disponivel(c) && (!termo || texto(c).includes(termo)));

    const grupos = agrupar(lista);
    const html = grupos.map(([jur, cs]) => {
      // JUR com um contrato só: uma linha, sem cabeçalho.
      if (cs.length === 1 && jur !== '\u0000sem') {
        return linhaCheck('data-cid', cs[0].id, sel.has(cs[0].id),
                          esc(_rotuloContrato(cs[0])));
      }
      const titulo = jur === '\u0000sem'
        ? `<em style="color:var(--text3)">Sem nº JUR</em> \u00b7 ${cs.length} contrato(s)`
        : `<strong>${esc(rotuloJur(jur, cs))}</strong>
           <span style="color:var(--text3)"> \u00b7 ${cs.length} contratos</span>`;
      const todos = cs.every(c => sel.has(c.id));
      return linhaCheck('data-jur', esc(jur), todos, titulo) +
             cs.map(c => linhaCheck('data-cid', c.id, sel.has(c.id),
               `${esc(c.numero_contrato || '(s/n\u00ba)')} \u00b7 ${esc(c.material_descricao || c.material_codigo || '')}`,
               true)).join('');
    }).join('');

    box.innerHTML = html ||
      '<div style="padding:10px;font-size:12px;color:var(--text3)">Nenhum contrato encontrado.</div>';

    box.querySelectorAll('[data-cid]').forEach(cb => {
      cb.onchange = () => {
        const id = Number(cb.dataset.cid);
        cb.checked ? sel.add(id) : sel.delete(id);
        render();            // o cabeçalho do JUR acompanha os filhos
        atualizarResumo();
      };
    });
    box.querySelectorAll('[data-jur]').forEach(cb => {
      cb.onchange = () => {
        const cs = (grupos.find(([j]) => j === cb.dataset.jur) || [null, []])[1];
        cs.forEach(c => cb.checked ? sel.add(c.id) : sel.delete(c.id));
        render();
        atualizarResumo();
      };
    });
    // Estado parcial do JUR: só dá pra marcar por JS, não pelo HTML.
    box.querySelectorAll('[data-jur]').forEach(cb => {
      const cs = (grupos.find(([j]) => j === cb.dataset.jur) || [null, []])[1];
      const n = cs.filter(c => sel.has(c.id)).length;
      cb.indeterminate = n > 0 && n < cs.length;
    });

    const cont = document.getElementById(boxId + '-contagem');
    if (cont) {
      const nJur = grupos.filter(([j]) => j !== '\u0000sem').length;
      cont.textContent = `${lista.length} contrato(s) em ${nJur} JUR(s)`;
    }
  }

  function atualizarResumo() {
    const el = document.getElementById(boxId + '-resumo');
    if (!el) return;
    const n = sel.size * tipos.size;
    el.textContent = n
      ? `${sel.size} contrato(s) \u00d7 ${tipos.size} tipo(s) = ${n} alvo(s)`
      : 'Nenhum contrato selecionado.';
    el.style.color = n ? 'var(--text2)' : 'var(--text3)';
  }

  // Ligações feitas depois do modal existir no DOM.
  function ligar() {
    const busca = document.getElementById(boxId + '-busca');
    if (busca) busca.oninput = render;

    document.querySelectorAll(`[data-tipo-de="${boxId}"]`).forEach(cb => {
      cb.onchange = () => {
        cb.checked ? tipos.add(cb.value) : tipos.delete(cb.value);
        if (!tipos.size) { tipos.add(cb.value); cb.checked = true; }   // nunca zero
        render();            // muda o que está disponível
        atualizarResumo();
      };
    });

    const todos = document.getElementById(boxId + '-todos');
    if (todos) todos.onclick = () => {
      const termo = (document.getElementById(boxId + '-busca')?.value || '').trim().toLowerCase();
      _contratos.filter(c => disponivel(c) && (!termo || texto(c).includes(termo)))
                .forEach(c => sel.add(c.id));
      render(); atualizarResumo();
    };
    const limpar = document.getElementById(boxId + '-limpar');
    if (limpar) limpar.onclick = () => { sel.clear(); render(); atualizarResumo(); };

    render();
    atualizarResumo();
  }

  // Produto (contrato × tipo), já sem o que existe.
  function selecionados() {
    const out = [];
    for (const cid of sel)
      for (const t of tipos)
        if (!jaUsados.has(`${cid}|${t}`)) out.push({ contrato_compra_id: cid, tipo: t });
    return out;
  }

  return { html: htmlPicker(boxId), ligar, selecionados, tamanho: () => sel.size };
}

function htmlPicker(boxId) {
  return `
    <div style="display:flex;gap:14px;align-items:center;margin-bottom:8px;flex-wrap:wrap">
      <span style="font-size:12px;color:var(--text2)">Tipo:</span>
      ${TIPOS.map((t, i) => `
        <label style="display:flex;align-items:center;gap:5px;font-size:12px;cursor:pointer">
          <input type="checkbox" data-tipo-de="${boxId}" value="${t.v}" ${i === 0 ? 'checked' : ''}>
          ${t.label}
        </label>`).join('')}
    </div>
    <div style="display:flex;gap:6px;align-items:center;margin-bottom:6px">
      <input id="${boxId}-busca" class="input" data-readonly-ok style="flex:1"
             placeholder="Buscar por JUR, fazenda, fornecedor ou n\u00ba do contrato...">
      <button type="button" class="btn btn-sm" id="${boxId}-todos">Marcar filtrados</button>
      <button type="button" class="btn btn-sm" id="${boxId}-limpar">Limpar</button>
    </div>
    <div id="${boxId}" style="max-height:230px;overflow-y:auto;border:1px solid var(--border);
                              border-radius:6px;background:var(--bg)"></div>
    <div style="display:flex;justify-content:space-between;margin-top:6px">
      <span id="${boxId}-resumo" style="font-size:11px;color:var(--text3)"></span>
      <span id="${boxId}-contagem" style="font-size:11px;color:var(--text3)"></span>
    </div>`;
}


// ── Formulário ───────────────────────────────────────────────────────────────

function abrirForm(c) {
  // Na criação os alvos vão junto no POST (o backend aceita a lista no mesmo
  // payload); na edição eles entram e saem pelos endpoints próprios, então o
  // seletor não aparece aqui.
  const picker = c ? null : montarPickerAlvos('ps-alvos');

  const optForn = soFornecedores(_fornecedores, c?.prestador_id).map(f =>
    `<option value="${f.id}" ${c && c.prestador_id === f.id ? 'selected' : ''}>${esc(f.nome)}</option>`).join('');

  const html = `
    <h3 style="margin:0 0 14px">${c ? 'Editar' : 'Novo'} contrato de prestação</h3>
    <div class="form-grid">
      <div class="form-group" style="grid-column:1/-1">
        <label class="form-label">Prestador *</label>
        <select id="ps-prestador" class="input" ${c ? 'disabled' : ''}>
          <option value="">Selecione...</option>${optForn}
        </select>
      </div>
      <div class="form-group">
        <label class="form-label">Nº do contrato</label>
        <input id="ps-numero" class="input" value="${esc(c?.numero_contrato || '')}">
      </div>
      <div class="form-group">
        <label class="form-label">Situação</label>
        <select id="ps-ativo-f" class="input">
          <option value="1" ${!c || c.ativo ? 'selected' : ''}>Ativo</option>
          <option value="0" ${c && !c.ativo ? 'selected' : ''}>Inativo</option>
        </select>
      </div>
      <div class="form-group">
        <label class="form-label">Início da vigência *</label>
        <input id="ps-ini" type="date" class="input" value="${esc(c?.data_inicio || '')}">
      </div>
      <div class="form-group">
        <label class="form-label">Fim da vigência *</label>
        <input id="ps-fim" type="date" class="input" value="${esc(c?.data_fim || '')}">
      </div>
      <div class="form-group">
        <label class="form-label">Preço colheita <span style="font-weight:400;color:var(--text3)">(R$/un. nativa, bruto)</span></label>
        <input id="ps-pc" type="number" step="0.01" class="input" value="${c?.preco_colheita ?? ''}"
               title="Bruto, sem descontar PIS/COFINS, e na unidade nativa do material — a conversão é da exibição.">
      </div>
      <div class="form-group">
        <label class="form-label">Preço estradas <span style="font-weight:400;color:var(--text3)">(R$/un. nativa, bruto)</span></label>
        <input id="ps-pe" type="number" step="0.01" class="input" value="${c?.preco_estradas ?? ''}"
               title="Bruto, sem descontar PIS/COFINS, e na unidade nativa do material — a conversão é da exibição.">
      </div>
      <div class="form-group" style="grid-column:1/-1">
        <label class="form-label">Observações</label>
        <input id="ps-obs" class="input" value="${esc(c?.observacoes || '')}">
      </div>
    </div>
    <div style="font-size:11px;color:var(--text3);margin-top:8px">
      Informe o preço <strong>bruto</strong> (sem descontar PIS/COFINS) e na
      <strong>unidade nativa</strong> do material — a Projeção de Compra converte
      sozinha nos toggles Bruto/NET e Eq. Eucalipto.<br>
      O preço vale para todos os alvos do contrato, nos meses da vigência, e vence o
      valor digitado na Projeção de Compra — igual à Tabela de Frete. Em mês fechado,
      o realizado do KOB1 continua valendo.
    </div>
    ${c ? '' : `
    <div style="margin-top:14px;border-top:1px solid var(--border);padding-top:12px">
      <div style="font-size:12px;font-weight:600;margin-bottom:8px">Clientes-alvo</div>
      ${picker.html}
    </div>`}
    <div class="modal-footer">
      <button class="btn" onclick="closeModal()">Cancelar</button>
      <button class="btn btn-primary" id="btn-salvar-ps">Salvar</button>
    </div>`;

  showModal(html, { width: '620px' });

  if (picker) picker.ligar();

  document.getElementById('btn-salvar-ps').onclick = async () => {
    const num = (v) => v === '' || v == null ? null : Number(v);
    const body = {
      numero_contrato: document.getElementById('ps-numero').value.trim() || null,
      data_inicio:     document.getElementById('ps-ini').value,
      data_fim:        document.getElementById('ps-fim').value,
      preco_colheita:  num(document.getElementById('ps-pc').value),
      preco_estradas:  num(document.getElementById('ps-pe').value),
      ativo:           document.getElementById('ps-ativo-f').value === '1',
      observacoes:     document.getElementById('ps-obs').value.trim() || null,
    };
    if (!c) body.prestador_id = Number(document.getElementById('ps-prestador').value);

    if (!c && !body.prestador_id) return toast('Selecione o prestador.', 'erro');
    if (!body.data_inicio || !body.data_fim) return toast('Preencha a vigência.', 'erro');
    if (body.preco_colheita == null && body.preco_estradas == null)
      return toast('Preencha ao menos um preço.', 'erro');

    if (!c) body.alvos = picker.selecionados();

    try {
      if (c) await api.prestacaoServico.atualizar(c.id, body);
      else   await api.prestacaoServico.criar(body);
      closeModal();
      toast(c ? 'Contrato atualizado.' : 'Contrato criado.');
      await carregar();
    } catch (e) {
      toast(e.message, 'erro');
    }
  };
}

// ── Handlers globais ─────────────────────────────────────────────────────────

window._editPS = async (id) => {
  try { abrirForm(await api.prestacaoServico.detalhe(id)); }
  catch (e) { toast(e.message, 'erro'); }
};

window._delPS = async (id) => {
  if (!confirm('Excluir este contrato de prestação e seus alvos?')) return;
  try {
    await api.prestacaoServico.excluir(id);
    toast('Contrato excluído.');
    await carregar();
  } catch (e) { toast(e.message, 'erro'); }
};

window._novoAlvo = async (id) => {
  // O que já está no contrato sai da lista — o backend recusaria o duplicado,
  // e é melhor não oferecer do que explicar o erro depois.
  let jaUsados = new Set();
  try {
    const atual = await api.prestacaoServico.detalhe(id);
    jaUsados = new Set((atual.alvos || []).map(a => `${a.contrato_compra_id}|${a.tipo}`));
  } catch (e) { return toast(e.message, 'erro'); }

  const picker = montarPickerAlvos('alvo-add', { jaUsados });
  showModal(`
    <h3 style="margin:0 0 14px">Adicionar clientes-alvo</h3>
    ${picker.html}
    <div class="modal-footer">
      <button class="btn" onclick="closeModal()">Cancelar</button>
      <button class="btn btn-primary" id="btn-salvar-alvo">Adicionar</button>
    </div>`, { width: '620px' });
  picker.ligar();

  document.getElementById('btn-salvar-alvo').onclick = async () => {
    const alvos = picker.selecionados();
    if (!alvos.length) return toast('Selecione ao menos um contrato.', 'erro');

    // Um POST por alvo (o endpoint é unitário). Erro de um não derruba os
    // outros — mesmo padrão dos pedidos em contratos.js.
    let ok = 0;
    const erros = [];
    for (const a of alvos) {
      try { await api.prestacaoServico.adicionarAlvo(id, a); ok++; }
      catch (e) { erros.push(e.message); }
    }
    closeModal();
    if (ok) toast(`${ok} alvo(s) adicionado(s).`);
    if (erros.length) toast(erros[0], 'erro');
    await carregar();
  };
};

window._delAlvo = async (id, alvoId) => {
  if (!confirm('Remover este alvo?')) return;
  try {
    await api.prestacaoServico.removerAlvo(id, alvoId);
    toast('Alvo removido.');
    await carregar();
  } catch (e) { toast(e.message, 'erro'); }
};
