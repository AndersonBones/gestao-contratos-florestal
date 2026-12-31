import { api } from '../api.js';
import { toast, showModal, closeModal } from '../app.js';
import { esc } from '../lib/formatar.js';

let _dados = [];

export async function renderFiliais() {
  const root = document.getElementById('screen-root');
  root.innerHTML = `
    <div class="topbar">
      <h2>Filiais</h2>
      <button class="btn btn-primary" id="btn-nova-filial">+ Nova Filial</button>
    </div>
    <div class="content">
      <div class="card">
        <div id="lista-filiais"><div class="loading">Carregando...</div></div>
      </div>
    </div>`;

  document.getElementById('btn-nova-filial').onclick = () => _abrirForm();
  await _carregar();
}

async function _carregar() {
  try {
    _dados = await api.filiais.listar();
    // Atualizar cache global
    window._app = window._app || {};
    window._app.filiaisCache = _dados;
    _renderizar();
  } catch (e) {
    document.getElementById('lista-filiais').innerHTML =
      `<div class="empty-state error">${e.message}</div>`;
  }
}

function _renderizar() {
  const el = document.getElementById('lista-filiais');
  if (!el) return;
  if (!_dados.length) {
    el.innerHTML = '<div class="empty-state">Nenhuma filial cadastrada.</div>';
    return;
  }
  el.innerHTML = `
    <table class="data-table">
      <thead>
        <tr>
          <th>Código</th>
          <th>Nome</th>
          <th>Sigla</th>
          <th>Status</th>
          <th></th>
        </tr>
      </thead>
      <tbody>
        ${_dados.map(f => `
          <tr>
            <td style="font-family:var(--font-mono);font-weight:600">${esc(f.codigo)}</td>
            <td>${esc(f.nome)}</td>
            <td><span style="font-size:11px;background:var(--bg2);padding:2px 7px;border-radius:4px;font-family:var(--font-mono)">${esc(f.sigla)}</span></td>
            <td>
              <span style="font-size:11px;padding:2px 8px;border-radius:4px;
                background:${f.ativo ? 'var(--green-light)' : 'var(--red-light)'};
                color:${f.ativo ? 'var(--badge-green-text)' : 'var(--badge-red-text)'}">
                ${f.ativo ? 'Ativa' : 'Inativa'}
              </span>
            </td>
            <td style="white-space:nowrap">
              <button class="btn btn-sm" onclick="window._editFilial('${esc(f.codigo)}')">Editar</button>
              <button class="btn btn-sm btn-danger" style="margin-left:4px"
                onclick="window._delFilial('${esc(f.codigo)}','${esc(f.nome)}')">Excluir</button>
            </td>
          </tr>`).join('')}
      </tbody>
    </table>`;
}

function _abrirForm(f = null) {
  const titulo = f ? 'Editar Filial' : 'Nova Filial';
  showModal(`
    <div class="modal-header"><h3>${titulo}</h3></div>
    <div class="modal-body" style="display:flex;flex-direction:column;gap:14px">
      <div class="form-group">
        <label class="form-label">Código *</label>
        <input type="text" id="fl-codigo" maxlength="10"
          value="${esc(f?.codigo || '')}"
          ${f ? 'readonly style="background:var(--bg2)"' : ''}
          placeholder="ex: 1004" />
      </div>
      <div class="form-group">
        <label class="form-label">Nome *</label>
        <input type="text" id="fl-nome" maxlength="100"
          value="${esc(f?.nome || '')}" placeholder="ex: Nova Ubiratã" />
      </div>
      <div class="form-group">
        <label class="form-label">Sigla *</label>
        <input type="text" id="fl-sigla" maxlength="10"
          value="${esc(f?.sigla || '')}" placeholder="ex: NUB"
          style="text-transform:uppercase" />
      </div>
      <div class="form-group">
        <label class="form-label">Status</label>
        <select id="fl-ativo">
          <option value="true"  ${!f || f.ativo !== false ? 'selected' : ''}>Ativa</option>
          <option value="false" ${f?.ativo === false ? 'selected' : ''}>Inativa</option>
        </select>
      </div>
    </div>
    <div class="modal-footer">
      <button class="btn" onclick="closeModal()">Cancelar</button>
      <button class="btn btn-primary" id="fl-salvar">Salvar</button>
    </div>`, { width: '400px' });

  document.getElementById('fl-salvar').onclick = async () => {
    const codigo = document.getElementById('fl-codigo').value.trim();
    const nome   = document.getElementById('fl-nome').value.trim();
    const sigla  = document.getElementById('fl-sigla').value.trim().toUpperCase();
    const ativo  = document.getElementById('fl-ativo').value === 'true';

    if (!codigo) { toast('Código é obrigatório.', 'error'); return; }
    if (!nome)   { toast('Nome é obrigatório.', 'error'); return; }
    if (!sigla)  { toast('Sigla é obrigatória.', 'error'); return; }

    const btn = document.getElementById('fl-salvar');
    btn.disabled = true; btn.textContent = 'Salvando...';
    try {
      if (f) {
        await api.filiais.atualizar(f.codigo, { nome, sigla, ativo });
      } else {
        await api.filiais.criar({ codigo, nome, sigla, ativo });
      }
      closeModal();
      toast(`Filial ${f ? 'atualizada' : 'cadastrada'}.`);
      await _carregar();
    } catch (e) {
      toast(e.message, 'error');
      btn.disabled = false; btn.textContent = 'Salvar';
    }
  };
}

window._editFilial = (codigo) => {
  const f = _dados.find(x => x.codigo === codigo);
  if (f) _abrirForm(f);
};

window._delFilial = async (codigo, nome) => {
  if (!confirm(`Excluir filial ${codigo} – ${nome}?`)) return;
  try {
    await api.filiais.deletar(codigo);
    toast('Filial excluída.');
    await _carregar();
  } catch (e) {
    toast(e.message, 'error');
  }
};
