import { api }  from '../api.js';
import { toast, showModal, closeModal, makeSearchableSelect } from '../app.js';
import { esc } from '../lib/formatar.js';

let _root = null;
let _trocas = [];

export async function initContratosTrocaTab(root) {
  _root = root;
  _root.innerHTML = '<div class="loading">Carregando...</div>';
  await _carregar();
}

async function _carregar() {
  try {
    _trocas = await api.contratosTroca.listar();
    _render();
  } catch (e) {
    _root.innerHTML = `<div class="empty-state text-muted">Erro: ${esc(e.message)}</div>`;
  }
}

function _render() {
  const lista = _trocas;
  _root.innerHTML = `
    <div style="display:flex;gap:8px;margin-bottom:12px;align-items:center;flex-shrink:0">
      <div style="position:relative">
        <span style="position:absolute;left:8px;top:50%;transform:translateY(-50%);color:var(--text3);pointer-events:none">⌕</span>
        <input id="busca-ct" type="text" placeholder="Buscar por ref., contrato, fornecedor..."
          style="width:300px;padding-left:28px;height:30px;font-size:12px"
          oninput="window._filtrarTrocas()" data-readonly-ok />
      </div>
      <span id="ct-count" style="font-size:11px;color:var(--text3)"></span>
      <button class="btn btn-primary" onclick="window._novoTroca()">+ Origem Florestal</button>
    </div>
    <div style="overflow-y:auto;flex:1;min-height:0">
      ${!lista.length
        ? `<div class="empty-state">Nenhuma origem florestal cadastrada.<br>
             <button class="btn btn-primary" style="margin-top:10px" onclick="window._novoTroca()">+ Cadastrar primeira</button>
           </div>`
        : `<div class="table-wrap">
             <table>
               <thead>
                 <tr>
                   <th>Nº Ref.</th>
                   <th>Origem</th>
                   <th>Contratos de Venda</th>
                   <th>Descrição</th>
                   <th>Status</th>
                   <th></th>
                 </tr>
               </thead>
               <tbody id="ct-tbody">
                 ${lista.map(t => _row(t)).join('')}
               </tbody>
             </table>
           </div>`
      }
    </div>`;

  window._filtrarTrocas = () => {
    const q = (document.getElementById('busca-ct')?.value || '').toLowerCase();
    let vis = 0;
    document.querySelectorAll('.ct-row').forEach(tr => {
      const match = !q || (tr.dataset.search || '').includes(q);
      tr.style.display = match ? '' : 'none';
      if (match) vis++;
    });
    const el = document.getElementById('ct-count');
    if (el) el.textContent = vis + ' registro' + (vis !== 1 ? 's' : '');
  };

  const countEl = document.getElementById('ct-count');
  if (countEl) countEl.textContent = lista.length + ' registro' + (lista.length !== 1 ? 's' : '');
}

function _row(t) {
  // Origem: JUR tem prioridade; fallback para SAP
  let origemLabel = '—';
  let origemSub   = '';
  if (t.contrato_jur_id) {
    origemLabel = esc(t.contrato_jur_num || '—');
    if (t.contrato_jur_fazenda) origemSub = esc(t.contrato_jur_fazenda);
    else if (t.contrato_jur_forn) origemSub = esc(t.contrato_jur_forn);
  } else if (t.contrato_compra_num || t.contrato_compra_jur) {
    origemLabel = esc(t.contrato_compra_num || t.contrato_compra_jur || '—');
    if (t.contrato_compra_num && t.contrato_compra_jur)
      origemLabel += ` · ${esc(t.contrato_compra_jur)}`;
    if (t.contrato_compra_forn) origemSub = esc(t.contrato_compra_forn);
  }

  const vendas = t.vendas || [];
  const vendasLabel = vendas.length
    ? vendas.map(v => esc(v.numero_contrato_sap || v.jur_numero || '?')).join(', ')
    : '—';
  const clientesLabel = [...new Set(vendas.map(v => v.cliente_nome).filter(Boolean))]
    .map(esc).join(', ');

  const statusBadge = t.status === 'ENCERRADO'
    ? `<span class="badge badge-gray">Encerrado</span>`
    : `<span class="badge badge-green">Ativo</span>`;

  const searchTerms = [
    t.numero_referencia || '', t.descricao || '',
    t.contrato_jur_num || '', t.contrato_jur_fazenda || '', t.contrato_jur_forn || '',
    t.contrato_compra_num || '', t.contrato_compra_jur || '', t.contrato_compra_forn || '',
    ...vendas.map(v => [v.numero_contrato_sap || '', v.jur_numero || '', v.cliente_nome || '', v.fazenda || ''].join(' ')),
  ].join(' ').toLowerCase();

  return `<tr class="ct-row" data-search="${esc(searchTerms)}">
    <td style="font-family:var(--font-mono)">${esc(t.numero_referencia || '—')}</td>
    <td>
      <div style="font-weight:500;font-size:12px">${origemLabel}</div>
      ${origemSub ? `<div style="font-size:11px;color:var(--text3)">${origemSub}</div>` : ''}
    </td>
    <td>
      <div style="font-weight:500;font-size:12px">${vendasLabel}</div>
      ${clientesLabel ? `<div style="font-size:11px;color:var(--text3)">${clientesLabel}</div>` : ''}
    </td>
    <td style="color:var(--text2)">${esc(t.descricao || '—')}</td>
    <td>${statusBadge}</td>
    <td>
      <div class="td-actions">
        <button class="btn btn-sm" onclick="window._editarTroca(${t.id})">Editar</button>
        <button class="btn btn-sm" style="color:var(--red)"
          onclick="window._excluirTroca(${t.id}, '${esc(t.numero_referencia || String(t.id))}')">Excluir</button>
      </div>
    </td>
  </tr>`;
}

window._novoTroca    = () => _abrirForm(null);
window._editarTroca  = (id) => { const t = _trocas.find(x => x.id === id); if (t) _abrirForm(t); };
window._excluirTroca = async (id, ref) => {
  if (!confirm(`Excluir "${ref}"?`)) return;
  try {
    await api.contratosTroca.excluir(id);
    toast('Excluído.');
    await _carregar();
  } catch (e) { toast(e.message, 'error'); }
};

async function _abrirForm(t) {
  let contratos = [], vendas = [], jurs = [], vendasMae = [];
  try {
    [contratos, vendas, jurs, vendasMae] = await Promise.all([
      api.contratos.listar(),
      api.contratosVenda.listar(),
      api.florestal.jurListar(),
      api.contratosVendaComercial.listar(),
    ]);
  } catch (e) {
    toast('Erro ao carregar dados: ' + e.message, 'error');
    return;
  }

  const vendaMap = {};
  vendas.forEach(v => {
    vendaMap[v.id] = {
      id:      v.id,
      sap:     v.numero_contrato_sap || '',
      jur:     v.contrato_jur_numero || v.contrato_compra_jur || '',
      fazenda: v.contrato_jur_fazenda || v.contrato_compra_fazenda || '',
      cliente: v.cliente_nome || '',
    };
  });

  let selecionadas = t
    ? (t.vendas || []).map(v => ({
        id:      v.id,
        sap:     v.numero_contrato_sap || '',
        jur:     v.jur_numero || '',
        fazenda: v.fazenda || '',
        cliente: v.cliente_nome || '',
      }))
    : [];

  const optJurs = jurs.map(j => {
    const label = [
      j.numero_jur,
      j.fazenda || '',
      j.nome_fomentado || '',
    ].filter(Boolean).join(' — ');
    return `<option value="${j.id}" ${j.id === t?.contrato_jur_id ? 'selected' : ''}>${esc(label)}</option>`;
  }).join('');

  const optContratos = contratos.map(c => {
    const label = [
      c.numero_contrato || c.numero_jur || '?',
      c.fornecedor_nome || '',
      c.numero_jur ? `JUR: ${c.numero_jur}` : '',
      c.fazenda    ? `Fazenda: ${c.fazenda}` : '',
    ].filter(Boolean).join(' — ');
    return `<option value="${c.id}" ${c.id === t?.contrato_compra_id ? 'selected' : ''}>${esc(label)}</option>`;
  }).join('');

  const optVendasMae = vendasMae.map(v => {
    const label = [
      v.numero_jur,
      v.cliente_nome || '',
    ].filter(Boolean).join(' — ');
    return `<option value="${v.id}" ${v.id === t?.contrato_venda_mae_id ? 'selected' : ''}>${esc(label)}</option>`;
  }).join('');

  const titulo = t ? 'Editar Origem Florestal' : 'Nova Origem Florestal';

  showModal(`
    <h3 style="margin:0 0 14px;font-size:15px">${titulo}</h3>
    <div class="form-grid">
      <div class="form-group full">
        <label class="form-label">Tipo de Origem</label>
        <div style="display:flex;border:1px solid var(--border2);border-radius:var(--radius);overflow:hidden">
          <button id="ct-orig-jur-btn" type="button" onclick="window._ctOrigem('jur')"
            style="flex:1;padding:7px 0;font-size:12px;border:0;border-right:1px solid var(--border2);cursor:pointer">
            Florestal (JUR)
          </button>
          <button id="ct-orig-sap-btn" type="button" onclick="window._ctOrigem('sap')"
            style="flex:1;padding:7px 0;font-size:12px;border:0;cursor:pointer">
            Contrato SAP de Compra
          </button>
        </div>
      </div>
      <div class="form-group full" id="ct-orig-jur-wrap">
        <label class="form-label">Projeto Florestal (JUR)</label>
        <select id="ct-jur">
          <option value="">— Selecionar JUR —</option>
          ${optJurs}
        </select>
      </div>
      <div class="form-group full" id="ct-orig-sap-wrap">
        <label class="form-label">Contrato de Compra (SAP)</label>
        <select id="ct-compra">
          <option value="">— Selecionar contrato SAP —</option>
          ${optContratos}
        </select>
      </div>
      <div class="form-group full">
        <label class="form-label">Contratos de Venda SAP</label>
        <div style="display:flex;gap:6px;align-items:flex-start">
          <div style="flex:1">
            <select id="ct-venda-add">
              <option value="">— Selecionar venda —</option>
              ${vendas.map(v => {
                const jur     = v.contrato_jur_numero  || v.contrato_compra_jur    || '';
                const fazenda = v.contrato_jur_fazenda || v.contrato_compra_fazenda || '';
                const label = [
                  v.numero_contrato_sap || '?',
                  v.cliente_nome || v.centro || '',
                  jur     ? `JUR: ${jur}`         : '',
                  fazenda ? `Fazenda: ${fazenda}` : '',
                ].filter(Boolean).join(' — ');
                return `<option value="${v.id}">${esc(label)}</option>`;
              }).join('')}
            </select>
          </div>
          <button type="button" class="btn" id="btn-add-venda"
            style="white-space:nowrap;height:32px;margin-top:0">+ Adicionar</button>
        </div>
        <div id="ct-vendas-lista" style="margin-top:8px;display:flex;flex-direction:column;gap:4px"></div>
      </div>
      <div class="form-group full">
        <label class="form-label">Contrato de Venda Mãe</label>
        <select id="ct-venda-mae">
          <option value="">— Nenhum —</option>
          ${optVendasMae}
        </select>
      </div>
      <div class="form-group">
        <label class="form-label">Volume (m³)</label>
        <input type="number" id="ct-volume" min="0" step="0.01"
          value="${t?.volume != null ? t.volume : ''}" placeholder="0.00" />
      </div>
      <div class="form-group">
        <label class="form-label">Nº Referência</label>
        <input type="text" id="ct-ref" readonly
          value="${esc(t?.numero_referencia || '')}" placeholder="Preenchido pelo contrato de venda mãe"
          style="background:var(--bg2);color:var(--text2);cursor:not-allowed" />
      </div>
      <div class="form-group full">
        <label class="form-label">Status</label>
        <select id="ct-status">
          <option value="ATIVO"     ${(!t || t.status === 'ATIVO')     ? 'selected' : ''}>Ativo</option>
          <option value="ENCERRADO" ${t?.status === 'ENCERRADO'        ? 'selected' : ''}>Encerrado</option>
        </select>
      </div>
      <div class="form-group full">
        <label class="form-label">Descrição</label>
        <input type="text" id="ct-desc" value="${esc(t?.descricao || '')}" placeholder="Descrição da operação" />
      </div>
      <div class="form-group full">
        <label class="form-label">Observações</label>
        <textarea id="ct-obs" rows="3">${esc(t?.observacoes || '')}</textarea>
      </div>
    </div>
    <div style="display:flex;gap:8px;justify-content:flex-end;margin-top:14px">
      <button class="btn" onclick="closeModal()">Cancelar</button>
      <button class="btn btn-primary" id="btn-salvar-ct">Salvar</button>
    </div>`, { width: '580px' });

  makeSearchableSelect('ct-jur',       'Buscar JUR florestal...');
  makeSearchableSelect('ct-compra',    'Buscar contrato SAP de compra...');
  makeSearchableSelect('ct-venda-mae', 'Buscar contrato de venda mãe...');
  makeSearchableSelect('ct-venda-add', 'Buscar contrato de venda SAP...');

  // Auto-preencher Nº Referência a partir do contrato de venda mãe
  const vendaMaeMap = Object.fromEntries(vendasMae.map(v => [String(v.id), v.numero_jur]));
  const _syncRef = () => {
    const id  = document.getElementById('ct-venda-mae')?.value;
    const inp = document.getElementById('ct-ref');
    if (inp) inp.value = vendaMaeMap[id] || '';
  };
  document.getElementById('ct-venda-mae')?.addEventListener('change', _syncRef);
  _syncRef(); // inicializar com valor existente

  // Toggle origem
  window._ctOrigem = (tipo) => {
    const isJur = tipo === 'jur';
    document.getElementById('ct-orig-jur-wrap').style.display = isJur ? '' : 'none';
    document.getElementById('ct-orig-sap-wrap').style.display = isJur ? 'none' : '';
    const btnJur = document.getElementById('ct-orig-jur-btn');
    const btnSap = document.getElementById('ct-orig-sap-btn');
    btnJur.style.cssText = isJur
      ? 'flex:1;padding:7px 0;font-size:12px;border:0;border-right:1px solid var(--border2);cursor:pointer;background:var(--blue);color:#fff;font-weight:500'
      : 'flex:1;padding:7px 0;font-size:12px;border:0;border-right:1px solid var(--border2);cursor:pointer;background:var(--bg2);color:var(--text2)';
    btnSap.style.cssText = isJur
      ? 'flex:1;padding:7px 0;font-size:12px;border:0;cursor:pointer;background:var(--bg2);color:var(--text2)'
      : 'flex:1;padding:7px 0;font-size:12px;border:0;cursor:pointer;background:var(--blue);color:#fff;font-weight:500';
    if (isJur) {
      document.getElementById('ct-compra').value = '';
    } else {
      document.getElementById('ct-jur').value = '';
    }
  };

  // Inicializar toggle conforme o registro existente
  window._ctOrigem(t?.contrato_jur_id ? 'jur' : 'sap');

  function renderVendasLista() {
    const lista = document.getElementById('ct-vendas-lista');
    if (!lista) return;
    if (!selecionadas.length) {
      lista.innerHTML = `<div style="font-size:11px;color:var(--text3);padding:4px 0">Nenhuma venda adicionada.</div>`;
      return;
    }
    lista.innerHTML = selecionadas.map((v, i) => `
      <div style="display:flex;align-items:center;gap:6px;background:var(--bg2);
                  border:1px solid var(--border);border-radius:var(--radius);padding:5px 8px">
        <div style="flex:1;font-size:12px">
          <strong>${esc(v.sap || v.jur || '?')}</strong>
          ${v.jur ? ` <span style="font-size:11px;color:var(--text3)">JUR: ${esc(v.jur)}</span>` : ''}
          ${v.cliente ? ` · <span style="font-size:11px;color:var(--text2)">${esc(v.cliente)}</span>` : ''}
          ${v.fazenda ? `<div style="font-size:10px;color:var(--text3)">${esc(v.fazenda)}</div>` : ''}
        </div>
        <button type="button" class="btn btn-sm" style="color:var(--red);padding:2px 8px;font-size:14px;line-height:1"
          onclick="window._ctRemoverVenda(${i})">×</button>
      </div>`).join('');
  }

  window._ctRemoverVenda = (idx) => {
    selecionadas.splice(idx, 1);
    renderVendasLista();
  };

  document.getElementById('btn-add-venda').onclick = () => {
    const sel = document.getElementById('ct-venda-add');
    const id  = parseInt(sel.value);
    if (!id) { toast('Selecione uma venda antes de adicionar.', 'error'); return; }
    if (selecionadas.some(v => v.id === id)) { toast('Esta venda já foi adicionada.', 'error'); return; }
    const info = vendaMap[id];
    if (info) {
      selecionadas.push(info);
      renderVendasLista();
    }
    sel.value = '';
    const wrapper = sel.closest('div[style]') || sel.parentElement;
    const visInput = wrapper?.querySelector('input[type="text"]');
    if (visInput) { visInput.value = ''; visInput.dispatchEvent(new Event('input')); }
  };

  renderVendasLista();

  document.getElementById('btn-salvar-ct').onclick = async () => {
    const contrato_jur_id    = parseInt(document.getElementById('ct-jur').value)    || null;
    const contrato_compra_id = parseInt(document.getElementById('ct-compra').value) || null;

    if (!contrato_jur_id && !contrato_compra_id) {
      toast('Selecione um Projeto Florestal (JUR) ou um Contrato SAP de Compra.', 'error');
      return;
    }

    const contrato_venda_mae_id = parseInt(document.getElementById('ct-venda-mae').value) || null;
    const volume = parseFloat(document.getElementById('ct-volume').value) || null;

    const body = {
      contrato_jur_id,
      contrato_compra_id,
      contrato_venda_mae_id,
      volume,
      contrato_venda_ids:  selecionadas.map(v => v.id),
      numero_referencia:   document.getElementById('ct-ref').value.trim()  || null,
      descricao:           document.getElementById('ct-desc').value.trim() || null,
      status:              document.getElementById('ct-status').value,
      observacoes:         document.getElementById('ct-obs').value.trim()  || null,
    };
    try {
      if (t) await api.contratosTroca.atualizar(t.id, body);
      else   await api.contratosTroca.criar(body);
      closeModal();
      toast(t ? 'Atualizado.' : 'Criado.');
      await _carregar();
    } catch (e) { toast(e.message, 'error'); }
  };
}
