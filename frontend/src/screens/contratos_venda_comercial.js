import { api } from '../api.js';
import { toast, showModal, closeModal } from '../app.js';
import { esc, fmtData } from '../lib/formatar.js';

export async function initContratosVendaComercialTab() {
  await carregar();
}

window._filtrarCVC = filtrarCVC;
window._novoCVC    = () => abrirForm(null);

function filtrarCVC() {
  const busca = document.getElementById('busca-cvc')?.value.toLowerCase() || '';
  document.querySelectorAll('#lista-cvc tbody tr').forEach(tr => {
    tr.style.display = !busca || (tr.dataset.search || '').includes(busca) ? '' : 'none';
  });
}

async function carregar() {
  const el = document.getElementById('lista-cvc');
  if (!el) return;
  try {
    const data = await api.contratosVendaComercial.listar();
    if (!data.length) {
      el.innerHTML = `<div class="empty-state">Nenhum contrato de venda comercial cadastrado.
        <br><button class="btn btn-primary" style="margin-top:10px"
          onclick="window._novoCVC()">+ Cadastrar primeiro</button>
      </div>`;
      return;
    }
    el.innerHTML = `
      <table style="width:100%;font-size:12px;border-collapse:collapse">
        <thead>
          <tr style="border-bottom:1px solid var(--border)">
            <th style="text-align:left;padding:7px 10px;font-weight:500;color:var(--text2)">N° JUR</th>
            <th style="text-align:left;padding:7px 10px;font-weight:500;color:var(--text2)">Cliente</th>
            <th style="text-align:center;padding:7px 10px;font-weight:500;color:var(--text2)">Unidade</th>
            <th style="text-align:right;padding:7px 10px;font-weight:500;color:var(--text2)">Qtd. Total</th>
            <th style="text-align:right;padding:7px 10px;font-weight:500;color:var(--text2)">Preço Unitário</th>
            <th style="text-align:center;padding:7px 10px;font-weight:500;color:var(--text2)">Início</th>
            <th style="text-align:center;padding:7px 10px;font-weight:500;color:var(--text2)">Fim</th>
            <th style="text-align:center;padding:7px 10px;font-weight:500;color:var(--text2)">Status</th>
            <th style="padding:7px 10px"></th>
          </tr>
        </thead>
        <tbody>
          ${data.map(r => {
            const search = [
              r.numero_jur, r.cliente_nome, r.cliente_bp,
            ].filter(Boolean).join(' ').toLowerCase();
            return `
          <tr data-search="${esc(search)}" style="border-bottom:1px solid var(--border);opacity:${r.ativo ? 1 : 0.55}">
            <td style="padding:6px 10px;font-family:var(--font-mono);font-weight:500">${esc(r.numero_jur)}</td>
            <td style="padding:6px 10px">
              <div style="font-weight:500">${esc(r.cliente_nome)}</div>
              <div style="font-size:10px;color:var(--text3)">BP ${esc(r.cliente_bp)}</div>
            </td>
            <td style="padding:6px 10px;text-align:center">
              <span class="badge badge-gray" style="font-size:10px">${esc(r.unidade_medida || 'M3')}</span>
            </td>
            <td style="padding:6px 10px;text-align:right">
              ${Number(r.quantidade_total).toLocaleString('pt-BR', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
            </td>
            <td style="padding:6px 10px;text-align:right;font-weight:500">
              ${Number(r.preco_unitario).toLocaleString('pt-BR', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
            </td>
            <td style="padding:6px 10px;text-align:center">${fmtData(r.data_inicio)}</td>
            <td style="padding:6px 10px;text-align:center">${fmtData(r.data_fim)}</td>
            <td style="padding:6px 10px;text-align:center">
              <button onclick="window._toggleCVC(${r.id})"
                style="font-size:10px;padding:2px 8px;border:1px solid var(--border);border-radius:3px;
                       cursor:pointer;background:${r.ativo ? 'var(--green-light)' : 'var(--red-light)'};
                       color:${r.ativo ? 'var(--green)' : 'var(--red)'};white-space:nowrap">
                ${r.ativo ? '✓ Ativo' : '✗ Inativo'}
              </button>
            </td>
            <td style="padding:6px 10px;text-align:right;white-space:nowrap">
              <button class="btn btn-sm" onclick="window._editCVC(${r.id})">Editar</button>
              <button class="btn btn-sm" style="color:var(--red);margin-left:4px"
                onclick="window._delCVC(${r.id},'${esc(r.jur_numero)}')">Excluir</button>
            </td>
          </tr>`;
          }).join('')}
        </tbody>
      </table>`;
  } catch (e) {
    el.innerHTML = `<div class="empty-state text-muted">${e.message}</div>`;
  }
}

async function abrirForm(cvc) {
  let clientes = [];
  try {
    clientes = await api.clientes.listar();
  } catch (e) {
    toast('Erro ao carregar clientes: ' + e.message, 'error');
    return;
  }

  const optClientes = clientes.map(c =>
    `<option value="${c.id}" ${cvc?.cliente_id === c.id ? 'selected' : ''}>${esc(c.nome)} (${esc(c.bp)})</option>`
  ).join('');

  showModal(`
    <h3 style="margin:0 0 16px;font-size:15px">${cvc ? 'Editar contrato de venda comercial' : 'Novo contrato de venda comercial'}</h3>

    <div class="form-grid">
      <div class="form-group full">
        <label class="form-label">N° JUR *</label>
        <input type="text" id="cvc-jur" value="${esc(cvc?.numero_jur || '')}" placeholder="Ex: JUR-0001" />
      </div>
      <div class="form-group full">
        <label class="form-label">Cliente *</label>
        <select id="cvc-cliente">
          <option value="">Selecione o cliente...</option>
          ${optClientes}
        </select>
      </div>
      <div class="form-group">
        <label class="form-label">Unidade de Medida *</label>
        <select id="cvc-um">
          <option value="M3" ${(cvc?.unidade_medida ?? 'M3') === 'M3' ? 'selected' : ''}>M3 — Metro Cúbico</option>
          <option value="TO" ${cvc?.unidade_medida === 'TO' ? 'selected' : ''}>TO — Tonelada</option>
          <option value="KG" ${cvc?.unidade_medida === 'KG' ? 'selected' : ''}>KG — Quilograma</option>
        </select>
      </div>
      <div class="form-group">
        <label class="form-label">Quantidade Total *</label>
        <input type="number" id="cvc-qtd" min="0" step="0.01"
          value="${cvc?.quantidade_total ?? ''}" placeholder="0,00" />
      </div>
      <div class="form-group">
        <label class="form-label">Preço Unitário *</label>
        <input type="number" id="cvc-preco" min="0" step="0.01"
          value="${cvc?.preco_unitario ?? ''}" placeholder="0,00" />
      </div>
      <div class="form-group">
        <label class="form-label">Data Início *</label>
        <input type="date" id="cvc-inicio" value="${cvc?.data_inicio ?? ''}" />
      </div>
      <div class="form-group">
        <label class="form-label">Data Final *</label>
        <input type="date" id="cvc-fim" value="${cvc?.data_fim ?? ''}" />
      </div>
      <div class="form-group">
        <label class="form-label">Status</label>
        <select id="cvc-ativo">
          <option value="true"  ${cvc == null || cvc.ativo !== false ? 'selected' : ''}>Ativo</option>
          <option value="false" ${cvc?.ativo === false ? 'selected' : ''}>Encerrado</option>
        </select>
      </div>
    </div>

    <div style="display:flex;gap:8px;justify-content:flex-end;margin-top:16px">
      <button class="btn" onclick="closeModal()">Cancelar</button>
      <button class="btn btn-primary" id="btn-salvar-cvc">Salvar</button>
    </div>`, { width: '500px' });

  document.getElementById('btn-salvar-cvc').onclick = async () => {
    const numero_jur       = document.getElementById('cvc-jur').value.trim();
    const cliente_id       = Number(document.getElementById('cvc-cliente').value);
    const unidade_medida   = document.getElementById('cvc-um').value;
    const quantidade_total = parseFloat(document.getElementById('cvc-qtd').value);
    const preco_unitario   = parseFloat(document.getElementById('cvc-preco').value);
    const data_inicio      = document.getElementById('cvc-inicio').value;
    const data_fim         = document.getElementById('cvc-fim').value;
    const ativo            = document.getElementById('cvc-ativo').value === 'true';

    if (!numero_jur)                                 { toast('N° JUR é obrigatório.', 'error'); return; }
    if (!cliente_id)                                 { toast('Selecione um cliente.', 'error'); return; }
    if (isNaN(quantidade_total) || quantidade_total < 0) { toast('Quantidade inválida.', 'error'); return; }
    if (isNaN(preco_unitario) || preco_unitario < 0) { toast('Preço inválido.', 'error'); return; }
    if (!data_inicio)                                { toast('Data início é obrigatória.', 'error'); return; }
    if (!data_fim)                                   { toast('Data final é obrigatória.', 'error'); return; }
    if (data_fim < data_inicio)                      { toast('Data final deve ser após a data início.', 'error'); return; }

    const body = { numero_jur, cliente_id, unidade_medida, quantidade_total, preco_unitario, data_inicio, data_fim, ativo };
    try {
      if (cvc) await api.contratosVendaComercial.atualizar(cvc.id, body);
      else     await api.contratosVendaComercial.criar(body);
      closeModal();
      toast('Contrato de venda comercial salvo.');
      await carregar();
    } catch (e) { toast(e.message, 'error'); }
  };
}

window._editCVC = async (id) => {
  try {
    const cvc = await api.contratosVendaComercial.detalhe(id);
    abrirForm(cvc);
  } catch (e) { toast(e.message, 'error'); }
};

window._delCVC = async (id, jur) => {
  if (!confirm(`Excluir contrato de venda comercial do JUR ${jur}?`)) return;
  try {
    await api.contratosVendaComercial.excluir(id);
    toast('Contrato excluído.');
    await carregar();
  } catch (e) { toast(e.message, 'error'); }
};

window._toggleCVC = async (id) => {
  try {
    const cvc = await api.contratosVendaComercial.detalhe(id);
    await api.contratosVendaComercial.atualizar(id, { ativo: !cvc.ativo });
    await carregar();
  } catch (e) { toast(e.message, 'error'); }
};
