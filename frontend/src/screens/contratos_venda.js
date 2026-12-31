import { api } from '../api.js';
import { toast, showModal, closeModal, makeSearchableSelect } from '../app.js';
import { esc } from '../lib/formatar.js';
import { soFornecedores } from '../lib/parceiros.js';

export async function renderContratosVenda() {
  const root = document.getElementById('screen-root');
  root.innerHTML = `
    <div class="topbar">
      <h2>Contratos de Venda SAP</h2>
      <div style="display:flex;align-items:center;gap:8px;margin-left:auto">
        <div style="position:relative">
          <span style="position:absolute;left:8px;top:50%;transform:translateY(-50%);color:var(--text3);pointer-events:none;font-size:13px">🔍</span>
          <input id="busca-cv" type="text" placeholder="Pesquisar..."
            style="height:30px;padding:0 10px 0 28px;font-size:12px;width:220px;border:1px solid var(--border);border-radius:4px;background:var(--bg);color:var(--text)" />
        </div>
        <button class="btn btn-primary" id="btn-novo-cv">+ Novo contrato</button>
      </div>
    </div>
    <div class="content" style="overflow-y:hidden;display:flex;flex-direction:column;gap:8px">
      <div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center;flex-shrink:0">
        <select id="fil-material" style="height:28px;font-size:12px;min-width:160px" onchange="window._filtrarCV()">
          <option value="">Todos os materiais</option>
        </select>
        <select id="fil-centro" style="height:28px;font-size:12px;min-width:100px" onchange="window._filtrarCV()">
          <option value="">Todos os centros</option>
        </select>
        <select id="fil-tipo" style="height:28px;font-size:12px;min-width:130px" onchange="window._filtrarCV()">
          <option value="">Todos os tipos</option>
          <option value="INTERCOMPANY">Intercompany</option>
          <option value="EXTERNO">Externo</option>
        </select>
        <select id="fil-jur" style="height:28px;font-size:12px;min-width:150px" onchange="window._filtrarCV()">
          <option value="">Todas as origens</option>
        </select>
        <span id="cv-count" style="font-size:11px;color:var(--text3);margin-left:4px"></span>
      </div>
      <div class="card" style="display:flex;flex-direction:column;flex:1;min-height:0">
        <div id="lista-cv" style="overflow-y:auto;flex:1"><div class="loading">Carregando...</div></div>
      </div>
    </div>`;

  document.getElementById('btn-novo-cv').onclick = () => abrirForm(null);
  document.getElementById('busca-cv').addEventListener('input', filtrarCV);
  await carregar();
}

function filtrarCV() {
  const busca    = document.getElementById('busca-cv')?.value.toLowerCase()     || '';
  const material = document.getElementById('fil-material')?.value               || '';
  const centro   = document.getElementById('fil-centro')?.value                 || '';
  const tipo     = document.getElementById('fil-tipo')?.value                   || '';
  const jur      = document.getElementById('fil-jur')?.value                    || '';
  let vis = 0;
  document.querySelectorAll('#lista-cv tbody tr').forEach(tr => {
    const s = tr.dataset.search || '';
    const ok = (!busca    || s.includes(busca))
            && (!material || tr.dataset.material === material)
            && (!centro   || tr.dataset.centro   === centro)
            && (!tipo     || tr.dataset.tipo      === tipo)
            && (!jur      || tr.dataset.jur       === jur);
    tr.style.display = ok ? '' : 'none';
    if (ok) vis++;
  });
  const el = document.getElementById('cv-count');
  if (el) el.textContent = vis + ' contrato' + (vis !== 1 ? 's' : '');
}

async function carregar() {
  const el = document.getElementById('lista-cv');
  if (!el) return;
  try {
    const data = await api.contratosVenda.listar();
    if (!data.length) {
      el.innerHTML = `<div class="empty-state">Nenhum contrato de venda cadastrado.
        <br><button class="btn btn-primary" style="margin-top:10px"
          onclick="document.getElementById('btn-novo-cv').click()">+ Cadastrar primeiro</button>
      </div>`;
      return;
    }
    el.innerHTML = `
      <table style="width:100%;font-size:12px;border-collapse:collapse">
        <thead>
          <tr style="border-bottom:1px solid var(--border)">
            <th style="text-align:left;padding:7px 10px;font-weight:500;color:var(--text2)">Projeto Florestal</th>
            <th style="text-align:left;padding:7px 10px;font-weight:500;color:var(--text2)">Fornecedor</th>
            <th style="text-align:left;padding:7px 10px;font-weight:500;color:var(--text2)">Cliente</th>
            <th style="text-align:left;padding:7px 10px;font-weight:500;color:var(--text2)">Centro</th>
            <th style="text-align:left;padding:7px 10px;font-weight:500;color:var(--text2)">Material de Venda</th>
            <th style="text-align:left;padding:7px 10px;font-weight:500;color:var(--text2)">Tipo Cliente</th>
            <th style="text-align:left;padding:7px 10px;font-weight:500;color:var(--text2)">Contrato SAP</th>
            <th style="text-align:left;padding:7px 10px;font-weight:500;color:var(--text2)">Contrato Comercial</th>
            <th style="text-align:right;padding:7px 10px;font-weight:500;color:var(--text2)">Custo Unitário</th>
            <th style="text-align:center;padding:7px 10px;font-weight:500;color:var(--text2)">Status</th>
            <th style="padding:7px 10px"></th>
          </tr>
        </thead>
        <tbody>
          ${data.map(r => {
            const search = [
              r.contrato_jur_numero, r.contrato_jur_fazenda,
              r.contrato_compra_num, r.contrato_compra_jur, r.contrato_compra_fazenda, r.contrato_compra_status,
              r.fornecedor_nome, r.fornecedor_bp,
              r.cliente_nome, r.cliente_bp,
              r.centro, r.material_venda_desc, r.material_venda_codigo,
              r.tipo_cliente, r.numero_contrato_sap,
              r.contrato_venda_comercial_jur, r.contrato_venda_comercial_cliente,
            ].filter(Boolean).join(' ').toLowerCase();
            return `
          <tr data-search="${esc(search)}"
              data-material="${esc(r.material_venda_codigo||'')}"
              data-centro="${esc(r.centro||'')}"
              data-tipo="${esc(r.tipo_cliente||'')}"
              data-jur="${esc(r.contrato_jur_numero||'')}"
              style="border-bottom:1px solid var(--border);opacity:${r.ativo ? 1 : 0.55}">
            <td style="padding:6px 10px">
              ${r.contrato_jur_numero
                ? `<div style="display:flex;align-items:center;gap:4px;flex-wrap:wrap">
                     <span class="badge badge-green" style="font-size:10px">${esc(r.contrato_jur_numero)}</span>
                     <button onclick="window._toggleJUR(${r.contrato_jur_id})"
                       title="Alternar ativo/inativo do contrato de origem"
                       style="font-size:9px;padding:1px 5px;border:1px solid var(--border);border-radius:3px;
                              cursor:pointer;background:${r.jur_ativo === false ? 'var(--red-light)' : 'var(--green-light)'};
                              color:${r.jur_ativo === false ? 'var(--red)' : 'var(--green)'};white-space:nowrap">
                       ${r.jur_ativo === false ? '✗ Inativo' : '✓ Ativo'}
                     </button>
                   </div>
                   <div style="font-size:11px;color:var(--text2);margin-top:2px">${esc(r.contrato_jur_fazenda || '—')}</div>`
                : `<span style="font-size:11px;color:var(--text3)">—</span>`}
              ${r.contrato_compra_num
                ? `<div style="margin-top:4px">
                     <div style="display:flex;align-items:center;gap:4px;flex-wrap:wrap">
                       <span class="badge" style="font-size:10px;background:var(--blue-light);color:var(--badge-blue-text);border:0.5px solid var(--blue-mid)">
                         ${esc(r.contrato_compra_jur || r.contrato_compra_num)}
                       </span>
                       <span class="badge ${r.contrato_compra_status === 'ENCERRADO' ? 'badge-gray' : 'badge-green'}"
                             style="font-size:10px">
                         ${r.contrato_compra_status === 'ATIVO' ? 'Ativo'
                           : r.contrato_compra_status === 'ENCERRADO' ? 'Encerrado'
                           : r.contrato_compra_status === 'A_INICIAR' ? 'A iniciar'
                           : esc(r.contrato_compra_status)}
                       </span>
                     </div>
                     <div style="font-size:11px;color:var(--text3);margin-top:2px">SAP: ${esc(r.contrato_compra_num)}</div>
                     ${r.contrato_compra_fazenda ? `<div style="font-size:11px;color:var(--text2)">${esc(r.contrato_compra_fazenda)}</div>` : ''}
                   </div>`
                : ''}
            </td>
            <td style="padding:6px 10px">
              ${r.fornecedor_nome
                ? `<div style="font-weight:500">${esc(r.fornecedor_nome)}</div>
                   <div style="font-size:10px;color:var(--text3)">BP ${esc(r.fornecedor_bp)}</div>`
                : `<span style="font-size:11px;color:var(--text3)">—</span>`}
            </td>
            <td style="padding:6px 10px">
              <div style="font-weight:500">${esc(r.cliente_nome)}</div>
              <div style="font-size:10px;color:var(--text3)">BP ${esc(r.cliente_bp)}</div>
            </td>
            <td style="padding:6px 10px;font-family:var(--font-mono)">${esc(r.centro)}</td>
            <td style="padding:6px 10px">
              <div>${esc(r.material_venda_desc)}</div>
              <div style="font-size:10px;color:var(--text3)">${esc(r.material_venda_codigo)}</div>
            </td>
            <td style="padding:6px 10px">
              ${r.tipo_cliente === 'INTERCOMPANY'
                ? `<span class="badge" style="background:var(--green-light);color:var(--toast-success-text);border:0.5px solid var(--green);font-size:10px">Intercompany</span>`
                : r.tipo_cliente === 'EXTERNO'
                ? `<span class="badge badge-gray" style="font-size:10px">Externo</span>`
                : `<span style="font-size:11px;color:var(--text3)">—</span>`}
            </td>
            <td style="padding:6px 10px;font-family:var(--font-mono)">${esc(r.numero_contrato_sap)}</td>
            <td style="padding:6px 10px">
              ${r.contrato_venda_comercial_id
                ? `<div style="font-size:11px;font-weight:500">JUR ${esc(r.contrato_venda_comercial_jur)}</div>
                   <div style="font-size:10px;color:var(--text3)">${esc(r.contrato_venda_comercial_cliente)}</div>`
                : `<span style="font-size:11px;color:var(--red)">— não vinculado</span>`}
            </td>
            <td style="padding:6px 10px;text-align:right;font-weight:500">
              ${Number(r.preco_unitario).toLocaleString('pt-BR', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
            </td>
            <td style="padding:6px 10px;text-align:center">
              <button onclick="window._toggleCV(${r.id})"
                style="font-size:10px;padding:2px 8px;border:1px solid var(--border);border-radius:3px;
                       cursor:pointer;background:${r.ativo ? 'var(--green-light)' : 'var(--red-light)'};
                       color:${r.ativo ? 'var(--green)' : 'var(--red)'};white-space:nowrap">
                ${r.ativo ? '✓ Ativo' : '✗ Inativo'}
              </button>
            </td>
            <td style="padding:6px 10px;text-align:right;white-space:nowrap">
              <button class="btn btn-sm" onclick="window._editCV(${r.id})">Editar</button>
              <button class="btn btn-sm" style="color:var(--red);margin-left:4px"
                onclick="window._delCV(${r.id},'${esc(r.numero_contrato_sap)}')">Excluir</button>
            </td>
          </tr>`;
          }).join('')}
        </tbody>
      </table>`;

    // Popular selects de filtro com valores únicos dos dados
    _popularSelectFiltro('fil-material',
      [...new Map(data.map(r => [r.material_venda_codigo, r.material_venda_desc])).entries()]
        .sort((a,b) => (a[1]||'').localeCompare(b[1]||''))
        .map(([v,l]) => ({ value: v, label: l || v }))
    );
    _popularSelectFiltro('fil-centro',
      [...new Set(data.map(r => r.centro).filter(Boolean))].sort()
        .map(v => ({ value: v, label: v }))
    );
    _popularSelectFiltro('fil-jur',
      [...new Set(data.map(r => r.contrato_jur_numero).filter(Boolean))].sort()
        .map(v => ({ value: v, label: v }))
    );

    filtrarCV();
  } catch (e) {
    el.innerHTML = `<div class="empty-state text-muted">${e.message}</div>`;
  }
}

function _popularSelectFiltro(id, opcoes) {
  const sel = document.getElementById(id);
  if (!sel) return;
  const cur = sel.value;
  const first = sel.options[0]?.outerHTML || '';
  sel.innerHTML = first + opcoes.map(o =>
    `<option value="${esc(o.value)}" ${o.value === cur ? 'selected' : ''}>${esc(o.label)}</option>`
  ).join('');
}

async function abrirForm(cv) {
  let clientes = [], materiais = [], jurs = [], fornecedores = [], comerciais = [], contratos = [];
  try {
    [clientes, materiais, jurs, fornecedores, comerciais, contratos] = await Promise.all([
      api.clientes.listar(),
      api.materiais.vendas(),
      api.florestal.jurListar(),
      api.fornecedores.listar(),
      api.contratosVendaComercial.listar(),
      api.contratos.listar(),
    ]);
  } catch (e) {
    toast('Erro ao carregar listas: ' + e.message, 'error');
    return;
  }

  const optComerciais = comerciais.map(c => {
    const label = `JUR ${esc(c.numero_jur)} — ${esc(c.cliente_nome)}`;
    return `<option value="${c.id}" ${cv?.contrato_venda_comercial_id === c.id ? 'selected' : ''}>${label}</option>`;
  }).join('');

  const optJurs = jurs.map(j => {
    const label = j.fazenda ? `${esc(j.fazenda)} — ${esc(j.numero_jur)}` : esc(j.numero_jur);
    return `<option value="${j.id}" ${cv?.contrato_jur_id === j.id ? 'selected' : ''}>${label}</option>`;
  }).join('');

  const optContratos = contratos.map(c => {
    const label = [
      c.numero_contrato || c.numero_jur || '?',
      c.fornecedor_nome || '',
      c.numero_jur ? `JUR: ${c.numero_jur}` : '',
      c.fazenda    ? `Fazenda: ${c.fazenda}` : '',
    ].filter(Boolean).join(' — ');
    return `<option value="${c.id}" ${cv?.contrato_compra_id === c.id ? 'selected' : ''}>${esc(label)}</option>`;
  }).join('');

  const optFornecedores = soFornecedores(fornecedores, cv?.fornecedor_id).map(f =>
    `<option value="${f.id}" ${cv?.fornecedor_id === f.id ? 'selected' : ''}>${esc(f.nome)} (${esc(f.bp)})</option>`
  ).join('');

  const optClientes = clientes.map(c =>
    `<option value="${c.id}" ${cv?.cliente_id === c.id ? 'selected' : ''}>${esc(c.nome)} (${esc(c.bp)})</option>`
  ).join('');

  const optMateriais = materiais.map(m =>
    `<option value="${esc(m.codigo)}" data-tipo="${esc(m.tipo || '')}" ${cv?.material_venda_codigo === m.codigo ? 'selected' : ''}>${esc(m.descricao)} — ${esc(m.codigo)}</option>`
  ).join('');

  showModal(`
    <h3 style="margin:0 0 16px;font-size:15px">${cv ? 'Editar contrato de venda' : 'Novo contrato de venda'}</h3>

    <div class="form-section full" style="margin-bottom:10px;font-size:12px;font-weight:600;
      color:var(--text2);text-transform:uppercase;letter-spacing:.06em">Origem</div>
    <div class="form-grid" style="margin-bottom:16px">
      <div class="form-group full">
        <label class="form-label">Tipo de Origem</label>
        <div style="display:flex;border:1px solid var(--border2);border-radius:var(--radius);overflow:hidden">
          <button id="cv-orig-jur-btn" type="button" onclick="window._cvOrigem('jur')"
            style="flex:1;padding:7px 0;font-size:12px;border:0;border-right:1px solid var(--border2);cursor:pointer">
            Florestal (JUR)
          </button>
          <button id="cv-orig-sap-btn" type="button" onclick="window._cvOrigem('sap')"
            style="flex:1;padding:7px 0;font-size:12px;border:0;cursor:pointer">
            Contrato SAP de Compra
          </button>
        </div>
      </div>
      <div class="form-group full" id="cv-orig-jur-wrap">
        <label class="form-label">Projeto Florestal (JUR)</label>
        <select id="cv-jur">
          <option value="">— Nenhum JUR vinculado —</option>
          ${optJurs}
        </select>
      </div>
      <div class="form-group full" id="cv-orig-sap-wrap">
        <label class="form-label">Contrato SAP de Compra</label>
        <select id="cv-compra">
          <option value="">— Nenhum contrato SAP de compra vinculado —</option>
          ${optContratos}
        </select>
      </div>
      <div class="form-group full">
        <label class="form-label">Fornecedor</label>
        <select id="cv-forn">
          <option value="">— Selecione o fornecedor —</option>
          ${optFornecedores}
        </select>
      </div>
    </div>

    <div class="form-section full" style="margin-bottom:10px;font-size:12px;font-weight:600;
      color:var(--text2);text-transform:uppercase;letter-spacing:.06em">Destino</div>
    <div class="form-grid">
      <div class="form-group full">
        <label class="form-label">Cliente *</label>
        <select id="cv-cliente">
          <option value="">Selecione...</option>
          ${optClientes}
        </select>
      </div>
      <div class="form-group">
        <label class="form-label">Centro *</label>
        <input type="text" id="cv-centro" maxlength="4" value="${esc(cv?.centro || '')}"
          placeholder="ex: 1001" style="text-transform:uppercase" />
      </div>
      <div class="form-group">
        <label class="form-label">Contrato SAP *</label>
        <input type="text" id="cv-sap" maxlength="8" value="${esc(cv?.numero_contrato_sap || '')}"
          placeholder="8 caracteres" />
      </div>
      <div class="form-group">
        <label class="form-label">Material de Venda *</label>
        <select id="cv-material" onchange="window._cvOnMaterial(this)">
          <option value="">Selecione...</option>
          ${optMateriais}
        </select>
      </div>
      <div class="form-group">
        <label class="form-label">Tipo de Cliente</label>
        <input type="text" id="cv-tipo-cliente" readonly
          style="background:var(--bg2);cursor:default"
          value="${cv?.tipo_cliente === 'INTERCOMPANY' ? 'Intercompany' : cv?.tipo_cliente === 'EXTERNO' ? 'Externo' : ''}"
          placeholder="Preenchido pelo material" />
        <input type="hidden" id="cv-tipo-cliente-val" value="${esc(cv?.tipo_cliente || '')}" />
      </div>
      <div class="form-group">
        <label class="form-label">Custo Unitário *</label>
        <input type="number" id="cv-preco" min="0" step="0.01"
          value="${cv?.preco_unitario ?? ''}" placeholder="0,00" />
      </div>
      <div class="form-group full">
        <label class="form-label">Contrato de Venda Comercial</label>
        <select id="cv-comercial">
          <option value="">— Nenhum —</option>
          ${optComerciais}
        </select>
      </div>
      <div class="form-group">
        <label class="form-label">Status</label>
        <select id="cv-ativo">
          <option value="true"  ${cv == null || cv.ativo !== false ? 'selected' : ''}>Ativo</option>
          <option value="false" ${cv?.ativo === false ? 'selected' : ''}>Encerrado</option>
        </select>
      </div>
    </div>

    <div style="display:flex;gap:8px;justify-content:flex-end;margin-top:16px">
      <button class="btn" onclick="closeModal()">Cancelar</button>
      <button class="btn btn-primary" id="btn-salvar-cv">Salvar</button>
    </div>`, { width: '540px' });

  makeSearchableSelect('cv-jur',    'Buscar projeto florestal...');
  makeSearchableSelect('cv-compra', 'Buscar contrato SAP de compra...');
  makeSearchableSelect('cv-forn',   'Buscar fornecedor...');

  window._cvOrigem = (tipo) => {
    const isJur = tipo === 'jur';
    document.getElementById('cv-orig-jur-wrap').style.display = isJur ? '' : 'none';
    document.getElementById('cv-orig-sap-wrap').style.display = isJur ? 'none' : '';
    const btnJur = document.getElementById('cv-orig-jur-btn');
    const btnSap = document.getElementById('cv-orig-sap-btn');
    btnJur.style.cssText = isJur
      ? 'flex:1;padding:7px 0;font-size:12px;border:0;border-right:1px solid var(--border2);cursor:pointer;background:var(--blue);color:#fff;font-weight:500'
      : 'flex:1;padding:7px 0;font-size:12px;border:0;border-right:1px solid var(--border2);cursor:pointer;background:var(--bg2);color:var(--text2)';
    btnSap.style.cssText = isJur
      ? 'flex:1;padding:7px 0;font-size:12px;border:0;cursor:pointer;background:var(--bg2);color:var(--text2)'
      : 'flex:1;padding:7px 0;font-size:12px;border:0;cursor:pointer;background:var(--blue);color:#fff;font-weight:500';
    if (isJur) {
      document.getElementById('cv-compra').value = '';
      const selForn = document.getElementById('cv-forn');
      const inp = selForn?.parentNode?.querySelector('input');
      if (inp) { inp.disabled = false; inp.style.opacity = ''; inp.placeholder = 'Buscar fornecedor...'; }
    } else {
      document.getElementById('cv-jur').value = '';
    }
  };

  window._cvOrigem(cv?.contrato_compra_id ? 'sap' : 'jur');

  const selCompra = document.getElementById('cv-compra');
  const selForn   = document.getElementById('cv-forn');
  selCompra.addEventListener('change', () => {
    const cid = parseInt(selCompra.value) || null;
    const inp = selForn.parentNode.querySelector('input');
    if (!cid) {
      if (inp) { inp.disabled = false; inp.style.opacity = ''; inp.placeholder = 'Buscar fornecedor...'; }
      return;
    }
    const contrato = contratos.find(c => c.id === cid);
    if (!contrato || !contrato.fornecedor_id) return;
    selForn.value = contrato.fornecedor_id;
    if (inp) {
      inp.value = contrato.fornecedor_nome || '';
      inp.disabled = true;
      inp.style.opacity = '0.6';
    }
  });

  window._cvOnMaterial = (sel) => {
    const opt  = sel.options[sel.selectedIndex];
    const tipo = opt?.dataset?.tipo || '';
    document.getElementById('cv-tipo-cliente-val').value = tipo;
    document.getElementById('cv-tipo-cliente').value =
      tipo === 'INTERCOMPANY' ? 'Intercompany' : tipo === 'EXTERNO' ? 'Externo' : '';
  };
  // trigger on form open if material already selected
  const matSel = document.getElementById('cv-material');
  if (matSel?.value) window._cvOnMaterial(matSel);

  document.getElementById('btn-salvar-cv').onclick = async () => {
    const cliente_id                  = Number(document.getElementById('cv-cliente').value);
    const centro                      = document.getElementById('cv-centro').value.trim().toUpperCase();
    const numero_contrato_sap         = document.getElementById('cv-sap').value.trim();
    const material_venda_id           = document.getElementById('cv-material').value;
    const tipo_cliente                = document.getElementById('cv-tipo-cliente-val').value || '';
    const preco_unitario              = parseFloat(document.getElementById('cv-preco').value);
    const contrato_jur_id             = Number(document.getElementById('cv-jur').value)    || null;
    const contrato_compra_id          = Number(document.getElementById('cv-compra').value) || null;
    const fornecedor_id               = Number(document.getElementById('cv-forn').value)   || null;
    const contrato_venda_comercial_id = Number(document.getElementById('cv-comercial').value) || null;

    if (!cliente_id)                  { toast('Selecione um cliente.', 'error'); return; }
    if (!centro)                      { toast('Centro é obrigatório.', 'error'); return; }
    if (centro.length !== 4)          { toast('Centro deve ter exatamente 4 caracteres.', 'error'); return; }
    if (!numero_contrato_sap)         { toast('Contrato SAP é obrigatório.', 'error'); return; }
    if (numero_contrato_sap.length !== 8) { toast('Contrato SAP deve ter exatamente 8 caracteres.', 'error'); return; }
    if (!material_venda_id)           { toast('Selecione um material de venda.', 'error'); return; }
    if (isNaN(preco_unitario) || preco_unitario < 0) { toast('Preço unitário inválido.', 'error'); return; }

    const ativo = document.getElementById('cv-ativo').value === 'true';
    const body = {
      contrato_jur_id, contrato_compra_id, fornecedor_id,
      cliente_id, centro, numero_contrato_sap,
      material_venda_id, tipo_cliente, preco_unitario,
      contrato_venda_comercial_id, ativo,
    };
    try {
      if (cv) await api.contratosVenda.atualizar(cv.id, body);
      else    await api.contratosVenda.criar(body);
      closeModal();
      toast('Contrato de venda salvo.');
      await carregar();
    } catch (e) { toast(e.message, 'error'); }
  };
}

window._editCV = async (id) => {
  try {
    const cv = await api.contratosVenda.detalhe(id);
    abrirForm(cv);
  } catch (e) { toast(e.message, 'error'); }
};

window._delCV = async (id, sap) => {
  if (!confirm(`Excluir contrato de venda ${sap}?`)) return;
  try {
    await api.contratosVenda.excluir(id);
    toast('Contrato excluído.');
    await carregar();
  } catch (e) { toast(e.message, 'error'); }
};

window._toggleCV = async (id) => {
  try {
    const cv = await api.contratosVenda.detalhe(id);
    await api.contratosVenda.atualizar(id, { ativo: !cv.ativo });
    await carregar();
  } catch (e) { toast(e.message, 'error'); }
};

window._toggleJUR = async (jurId) => {
  try {
    const jur = await api.florestal.jurDetalhe(jurId);
    await api.florestal.jurAtualizar(jurId, { ativo: !jur.ativo });
    toast(jur.ativo ? 'Contrato de origem marcado como inativo.' : 'Contrato de origem marcado como ativo.');
    await carregar();
  } catch (e) { toast(e.message, 'error'); }
};

export async function initContratosVendaTab() {
  await carregar();
}

window._filtrarCV = filtrarCV;
window._novoCV    = () => abrirForm(null);
