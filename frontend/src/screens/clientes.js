import { api }  from '../api.js';
import { toast, showModal, closeModal, debounce } from '../app.js';
import { fmtDoc, mascaraDoc, docValido } from '../cnpj.js';
import { esc } from '../lib/formatar.js';

export async function renderClientes() {
  const root = document.getElementById('screen-root');
  root.innerHTML = `
    <div class="topbar">
      <h2>Clientes</h2>
      <button class="btn" id="btn-import-cli">Importar planilha</button>
      <button class="btn btn-primary" id="btn-novo-cli">+ Novo cliente</button>
    </div>
    <div class="content" style="overflow-y:hidden;display:flex;flex-direction:column">
      <div class="card" style="display:flex;flex-direction:column;flex:1;min-height:0">
        <input type="text" id="busca-cli" placeholder="Buscar por BP, nome ou CNPJ/CPF..."
          style="width:100%;margin-bottom:10px;height:30px;font-size:12px;flex-shrink:0"
          oninput="window._carregarClientesDebounced()" data-readonly-ok />
        <div id="lista-clientes" style="overflow-y:auto;flex:1"><div class="loading">Carregando...</div></div>
      </div>
    </div>`;

  document.getElementById('btn-novo-cli').onclick   = () => abrirForm(null);
  document.getElementById('btn-import-cli').onclick = () => _importarCadastro('clientes');
  window._carregarClientes = carregar;
  window._carregarClientesDebounced = debounce(carregar, 300);
  await carregar();
}

async function carregar() {
  const busca = document.getElementById('busca-cli')?.value || '';
  const el    = document.getElementById('lista-clientes');
  if (!el) return;
  try {
    const data = await api.clientes.listar(busca ? { busca } : {});
    if (!data.length) {
      el.innerHTML = `<div class="empty-state">Nenhum cliente cadastrado.
        <br><button class="btn btn-primary" style="margin-top:10px" onclick="document.getElementById('btn-novo-cli').click()">+ Cadastrar primeiro cliente</button>
      </div>`;
      return;
    }
    el.innerHTML = `<table>
      <thead><tr><th>BP</th><th>Nome</th><th>CNPJ/CPF</th><th>Status</th><th></th></tr></thead>
      <tbody>
        ${data.map(c => `<tr>
          <td style="font-family:var(--font-mono);font-size:12px">${esc(c.bp)}</td>
          <td>${esc(c.nome)}</td>
          <td style="font-family:var(--font-mono);font-size:12px;white-space:nowrap">${c.cnpj_cpf ? esc(fmtDoc(c.cnpj_cpf)) : '<span class="text-muted">—</span>'}</td>
          <td><span class="badge ${c.status==='Ativo'?'badge-green':'badge-gray'}">${esc(c.status)}</span></td>
          <td style="text-align:right;white-space:nowrap">
            <button class="btn btn-sm" onclick="window._editCli(${c.id})">Editar</button>
            <button class="btn btn-sm" style="color:var(--red);margin-left:4px"
              onclick="window._delCli(${c.id},'${esc(c.nome)}')">Excluir</button>
          </td>
        </tr>`).join('')}
      </tbody>
    </table>`;
  } catch (e) { el.innerHTML = `<div class="empty-state text-muted">${e.message}</div>`; }
}

function abrirForm(cli) {
  showModal(`
    <h3 style="margin:0 0 14px;font-size:15px">${cli ? 'Editar cliente' : 'Novo cliente'}</h3>
    <div class="form-grid">
      <div class="form-group">
        <label class="form-label">BP *</label>
        <input type="text" id="cli-bp" value="${esc(cli?.bp||'')}" placeholder="ex: 201234"
          ${cli ? 'readonly style="background:var(--bg2)"' : ''} />
      </div>
      <div class="form-group">
        <label class="form-label">Nome *</label>
        <input type="text" id="cli-nome" value="${esc(cli?.nome||'')}" placeholder="Razão social" />
      </div>
      <div class="form-group">
        <label class="form-label">CNPJ/CPF</label>
        <input type="text" id="cli-cnpj" value="${esc(cli?.cnpj_cpf ? fmtDoc(cli.cnpj_cpf) : '')}" placeholder="CNPJ ou CPF"
          inputmode="numeric" maxlength="18" />
      </div>
      <div class="form-group">
        <label class="form-label">Status</label>
        <select id="cli-status">
          <option value="Ativo"   ${cli?.status==='Ativo'   ?'selected':''}>Ativo</option>
          <option value="Inativo" ${cli?.status==='Inativo' ?'selected':''}>Inativo</option>
        </select>
      </div>
      <div class="form-group" style="grid-column:1/-1">
        <label class="form-label">Ticket de descarga (Portal de Campo)</label>
        <select id="cli-ticket" title="O que o ticket da balança/recebimento deste cliente traz">
          <option value=""   ${!cli?.ticket_unidade ?'selected':''}>Pela unidade do material da nota</option>
          <option value="M3" ${cli?.ticket_unidade==='M3' ?'selected':''}>Medição (m³)</option>
          <option value="TO" ${cli?.ticket_unidade==='TO' ?'selected':''}>Peso (kg / t) — ex.: compra em m³ mas pesa na balança</option>
        </select>
      </div>
    </div>
    <div style="display:flex;gap:8px;justify-content:flex-end;margin-top:14px">
      <button class="btn" onclick="closeModal()">Cancelar</button>
      <button class="btn btn-primary" id="btn-salvar-cli">Salvar</button>
    </div>`, { width: '420px' });

  mascaraDoc(document.getElementById('cli-cnpj'));
  document.getElementById('btn-salvar-cli').onclick = async () => {
    const bp     = document.getElementById('cli-bp').value.trim();
    const nome   = document.getElementById('cli-nome').value.trim();
    const status = document.getElementById('cli-status').value;
    const cnpj   = document.getElementById('cli-cnpj').value.replace(/\D/g, '');
    const ticket_unidade = document.getElementById('cli-ticket').value;
    if (!bp || !nome) { toast('BP e nome são obrigatórios.', 'error'); return; }
    if (cnpj && !docValido(cnpj)) { toast('CNPJ/CPF inválido — confira os dígitos (14 para CNPJ, 11 para CPF).', 'error'); return; }
    try {
      if (cli) await api.clientes.atualizar(cli.id, { nome, status, cnpj_cpf: cnpj, ticket_unidade });
      else     await api.clientes.criar({ bp, nome, status, cnpj_cpf: cnpj, ticket_unidade });
      closeModal(); toast('Cliente salvo.'); await carregar();
    } catch (e) { toast(e.message, 'error'); }
  };
}

window._editCli = async (id) => { const c = await api.clientes.detalhe(id); abrirForm(c); };
window._delCli  = async (id, nome) => {
  if (!confirm(`Excluir cliente "${nome}"?`)) return;
  try { await api.clientes.excluir(id); toast('Cliente excluído.'); await carregar(); }
  catch (e) { toast(e.message, 'error'); }
};
