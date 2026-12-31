import { api } from '../api.js';
import { toast, showModal, closeModal } from '../app.js';
import { esc } from '../lib/formatar.js';

let _dados = [];

const SECOES = [
  { key: 'cadastros',     label: 'Cadastros' },
  { key: 'planejamento',  label: 'Planejamento' },
  { key: 'dados',         label: 'Dados' },
  { key: 'administracao', label: 'Administração' },
];
const NIVEL_LABEL = { NENHUM: 'Sem acesso', VISUALIZACAO: 'Visualização', EDICAO: 'Edição' };
const NIVEL_COR = {
  NENHUM:       { bg: 'var(--bg2)',        cor: 'var(--text3)' },
  VISUALIZACAO: { bg: 'var(--amber-light)', cor: 'var(--badge-amber-text)' },
  EDICAO:       { bg: 'var(--green-light)', cor: 'var(--badge-green-text)' },
};

export async function renderUsuarios() {
  const root = document.getElementById('screen-root');
  root.innerHTML = `
    <div class="topbar">
      <h2>Usuários</h2>
      <button class="btn btn-primary" id="btn-novo-usuario">+ Novo Usuário</button>
    </div>
    <div class="content">
      <div class="card">
        <div id="lista-usuarios"><div class="loading">Carregando...</div></div>
      </div>
    </div>`;

  document.getElementById('btn-novo-usuario').onclick = () => _abrirForm();
  await _carregar();
}

async function _carregar() {
  try {
    _dados = await api.usuarios.listar();
    _renderizar();
  } catch (e) {
    document.getElementById('lista-usuarios').innerHTML =
      `<div class="empty-state error">${e.message}</div>`;
  }
}

function _renderizar() {
  const el = document.getElementById('lista-usuarios');
  if (!el) return;
  if (!_dados.length) {
    el.innerHTML = '<div class="empty-state">Nenhum usuário cadastrado.</div>';
    return;
  }
  el.innerHTML = `
    <table class="data-table">
      <thead>
        <tr>
          <th>Nome</th>
          <th>E-mail</th>
          ${SECOES.map(s => `<th>${s.label}</th>`).join('')}
          <th>Status</th>
          <th></th>
        </tr>
      </thead>
      <tbody>
        ${_dados.map(u => `
          <tr>
            <td>${esc(u.nome)}</td>
            <td style="font-family:var(--font-mono)">${esc(u.email)}</td>
            ${SECOES.map(s => {
              const nivel = u.acesso?.[s.key] || 'NENHUM';
              const { bg, cor } = NIVEL_COR[nivel];
              return `<td><span style="font-size:11px;background:${bg};color:${cor};
                padding:2px 8px;border-radius:4px;white-space:nowrap">${NIVEL_LABEL[nivel]}</span></td>`;
            }).join('')}
            <td>
              <span style="font-size:11px;padding:2px 8px;border-radius:4px;
                background:${u.ativo ? 'var(--green-light)' : 'var(--red-light)'};
                color:${u.ativo ? 'var(--badge-green-text)' : 'var(--badge-red-text)'}">
                ${u.ativo ? 'Ativo' : 'Inativo'}
              </span>
            </td>
            <td style="white-space:nowrap">
              <button class="btn btn-sm" onclick="window._editUsuario(${u.id})">Editar</button>
              <button class="btn btn-sm btn-danger" style="margin-left:4px"
                onclick="window._delUsuario(${u.id},'${esc(u.nome)}')">Excluir</button>
            </td>
          </tr>`).join('')}
      </tbody>
    </table>`;
}

function _abrirForm(u = null) {
  const titulo = u ? 'Editar Usuário' : 'Novo Usuário';

  showModal(`
    <div class="modal-header"><h3>${titulo}</h3></div>
    <div class="modal-body" style="display:flex;flex-direction:column;gap:14px">
      <div class="form-group">
        <label class="form-label">Nome *</label>
        <input type="text" id="us-nome" maxlength="150"
          value="${esc(u?.nome || '')}" placeholder="ex: Maria Silva" />
      </div>
      <div class="form-group">
        <label class="form-label">E-mail (login) *</label>
        <input type="email" id="us-email" maxlength="150"
          value="${esc(u?.email || '')}" placeholder="ex: maria.silva@empresa.com" />
      </div>
      <div class="form-group">
        <label class="form-label">${u ? 'Nova senha' : 'Senha *'}</label>
        <input type="password" id="us-senha" autocomplete="new-password"
          placeholder="${u ? 'Deixe em branco para não alterar' : 'Mínimo 6 caracteres'}" />
      </div>
      <div class="form-group">
        <label class="form-label">Status</label>
        <select id="us-ativo">
          <option value="true"  ${!u || u.ativo !== false ? 'selected' : ''}>Ativo</option>
          <option value="false" ${u?.ativo === false ? 'selected' : ''}>Inativo</option>
        </select>
      </div>
      <div class="form-group">
        <label class="form-label">Acesso por seção</label>
        <div style="display:flex;flex-direction:column;gap:8px;border:1px solid var(--border);
                    border-radius:6px;padding:10px">
          ${SECOES.map(s => {
            const nivelAtual = u?.acesso?.[s.key] || 'NENHUM';
            return `
            <div style="display:flex;align-items:center;justify-content:space-between;gap:10px">
              <label style="font-size:12px">${s.label}</label>
              <select class="us-nivel-secao" data-secao="${s.key}" style="width:170px">
                <option value="NENHUM"       ${nivelAtual === 'NENHUM'       ? 'selected' : ''}>Sem acesso</option>
                <option value="VISUALIZACAO" ${nivelAtual === 'VISUALIZACAO' ? 'selected' : ''}>Visualização</option>
                <option value="EDICAO"       ${nivelAtual === 'EDICAO'       ? 'selected' : ''}>Edição</option>
              </select>
            </div>`;
          }).join('')}
        </div>
      </div>
    </div>
    <div class="modal-footer">
      <button class="btn" onclick="closeModal()">Cancelar</button>
      <button class="btn btn-primary" id="us-salvar">Salvar</button>
    </div>`, { width: '420px' });

  document.getElementById('us-salvar').onclick = async () => {
    const nome  = document.getElementById('us-nome').value.trim();
    const email = document.getElementById('us-email').value.trim().toLowerCase();
    const senha = document.getElementById('us-senha').value;
    const ativo = document.getElementById('us-ativo').value === 'true';

    if (!nome)  { toast('Nome é obrigatório.', 'error'); return; }
    if (!email) { toast('E-mail é obrigatório.', 'error'); return; }
    if (!u && senha.length < 6) { toast('Senha deve ter ao menos 6 caracteres.', 'error'); return; }
    if (senha && senha.length < 6) { toast('Senha deve ter ao menos 6 caracteres.', 'error'); return; }

    const body = { nome, email, ativo };
    document.querySelectorAll('.us-nivel-secao').forEach(sel => {
      body[sel.dataset.secao] = sel.value;
    });
    if (senha) body.senha = senha;

    const btn = document.getElementById('us-salvar');
    btn.disabled = true; btn.textContent = 'Salvando...';
    try {
      if (u) {
        await api.usuarios.atualizar(u.id, body);
      } else {
        await api.usuarios.criar(body);
      }
      closeModal();
      toast(`Usuário ${u ? 'atualizado' : 'cadastrado'}.`);
      await _carregar();
    } catch (e) {
      toast(e.message, 'error');
      btn.disabled = false; btn.textContent = 'Salvar';
    }
  };
}

window._editUsuario = (id) => {
  const u = _dados.find(x => x.id === id);
  if (u) _abrirForm(u);
};

window._delUsuario = async (id, nome) => {
  if (!confirm(`Excluir o usuário ${nome}?`)) return;
  try {
    await api.usuarios.deletar(id);
    toast('Usuário excluído.');
    await _carregar();
  } catch (e) {
    toast(e.message, 'error');
  }
};
