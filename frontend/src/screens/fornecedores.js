import { api }                          from '../api.js';
import { toast, showModal, closeModal, confirm, baixarComoNativo } from '../app.js';
import { fmtDoc, mascaraDoc, docValido }       from '../cnpj.js';
import { esc } from '../lib/formatar.js';

export async function renderFornecedores() {
  const root = document.getElementById('screen-root');
  root.innerHTML = `
    <div class="topbar">
      <h2>Parceiros de Negócio</h2>
      <button class="btn" id="btn-dl-template-f" data-readonly-ok onclick="window._baixarTemplateCadastro()">
        Baixar template
      </button>
      <button class="btn" id="btn-exportar-f" data-readonly-ok
        title="Excel com cadastro e contato dos parceiros, com a busca e os filtros da tela">↓ Exportar</button>
      <button class="btn" id="btn-import-f">Importar planilha</button>
      <button class="btn btn-primary" id="btn-novo-f">+ Novo parceiro</button>
    </div>
    <div class="content">
      <div class="filter-bar" data-readonly-ok>
        <input type="text" id="busca-f" placeholder="Buscar por nome, BP ou CNPJ/CPF..." />
        <select id="tipo-f">
          <option value="">Todos os tipos</option>
          <option value="FORNECEDOR">Fornecedores</option>
          <option value="TRANSPORTADORA">Transportadoras</option>
        </select>
        <select id="status-f">
          <option value="">Todos os status</option>
          <option value="Ativo">Ativo</option>
          <option value="Inativo">Inativo</option>
        </select>
      </div>
      <div class="card">
        <div class="table-wrap" id="tabela-f" style="max-height:calc(100vh - 230px);overflow-y:auto">
          <div class="loading">Carregando...</div>
        </div>
      </div>
    </div>`;

  document.getElementById('btn-novo-f').onclick    = () => abrirFormFornecedor(null);
  document.getElementById('btn-import-f').onclick  = () => abrirImportFornecedor();
  document.getElementById('btn-exportar-f').onclick = () => exportarFornecedores();
  document.getElementById('busca-f').oninput       = () => carregarFornecedores();
  document.getElementById('status-f').onchange     = () => carregarFornecedores();
  document.getElementById('tipo-f').onchange       = () => carregarFornecedores();

  await carregarFornecedores();
}

// "↓ Exportar": Excel com a mesma busca e os mesmos filtros da lista.
async function exportarFornecedores() {
  const params = new URLSearchParams();
  for (const [chave, id] of [['busca', 'busca-f'], ['status', 'status-f'], ['tipo', 'tipo-f']]) {
    const v = document.getElementById(id)?.value || '';
    if (v) params.set(chave, v);
  }
  const btn = document.getElementById('btn-exportar-f');
  btn.disabled = true;
  try {
    const hoje = new Date().toLocaleDateString('sv-SE').replaceAll('-', '');
    if (await baixarComoNativo(`/fornecedores/exportar?${params}`, `parceiros_de_negocio_${hoje}.xlsx`, 'xlsx', 'Excel')) {
      toast('Lista de parceiros exportada.');
    }
  } catch (e) {
    toast('Erro ao exportar: ' + e.message, 'error');
  } finally {
    btn.disabled = false;
  }
}

async function carregarFornecedores() {
  const busca  = document.getElementById('busca-f')?.value  || '';
  const status = document.getElementById('status-f')?.value || '';
  const tipo   = document.getElementById('tipo-f')?.value   || '';
  const tabela = document.getElementById('tabela-f');
  if (!tabela) return;

  try {
    const params = {};
    if (busca)  params.busca  = busca;
    if (status) params.status = status;
    if (tipo)   params.tipo   = tipo;
    const lista = await api.fornecedores.listar(params);
    // O cache é lido por outras telas (custos, contratos): só a lista completa.
    if (!busca && !status && !tipo) window._app.fornecedoresCache = lista;

    if (!lista.length) {
      tabela.innerHTML = '<div class="empty-state">Nenhum parceiro encontrado.</div>';
      return;
    }

    tabela.innerHTML = `
      <table>
        <thead>
          <tr>
            <th>Nome</th>
            <th>Tipo</th>
            <th>BP</th>
            <th>CNPJ/CPF</th>
            <th>Localização</th>
            <th>Email</th>
            <th>Telefone</th>
            <th>Status</th>
            <th>Cadastrado em</th>
            <th></th>
          </tr>
        </thead>
        <tbody>
          ${lista.map(f => `
            <tr>
              <td><strong>${esc(f.nome)}</strong></td>
              <td>${badgeTipo(f.tipo)}</td>
              <td class="text-muted">${esc(f.bp)}</td>
              <td class="text-muted" style="font-family:var(--font-mono);font-size:11px;white-space:nowrap">${f.cnpj_cpf ? esc(fmtDoc(f.cnpj_cpf)) : '—'}</td>
              <td class="text-muted" style="font-size:11px">${esc(f.localizacao||'—')}</td>
              <td class="text-muted" style="font-size:11px">${esc(f.email||'—')}</td>
              <td class="text-muted" style="font-size:11px">${esc(f.telefone||'—')}</td>
              <td><span class="badge ${f.status === 'Ativo' ? 'badge-green' : 'badge-gray'}">${esc(f.status)}</span></td>
              <td class="text-muted">${fmtDate(f.criado_em)}</td>
              <td class="td-actions">
                <button class="btn btn-sm" onclick="window._editForn(${f.id})">Editar</button>
                <button class="btn btn-sm btn-danger" onclick="window._delForn(${f.id}, '${esc(f.nome)}')">Excluir</button>
              </td>
            </tr>`).join('')}
        </tbody>
      </table>`;
  } catch (e) {
    tabela.innerHTML = `<div class="empty-state text-muted">Erro ao carregar: ${e.message}</div>`;
  }
}

function abrirFormFornecedor(f) {
  const titulo = f ? 'Editar parceiro' : 'Novo parceiro';
  const tipoAtual = f?.tipo || 'FORNECEDOR';
  showModal(`
    <div class="modal-header">
      <h3>${titulo}</h3>
      <button class="btn btn-sm" onclick="window._closeModal()">✕</button>
    </div>
    <div class="modal-body">
      <div class="form-grid">
        <div class="form-group full">
          <label class="form-label">Nome <span class="req">*</span></label>
          <input type="text" id="f-nome" value="${esc(f?.nome || '')}" placeholder="Razão social ou nome completo" />
        </div>
        <div class="form-group">
          <label class="form-label">Tipo <span class="req">*</span></label>
          <select id="f-tipo">
            ${Object.entries(TIPOS).map(([v, rot]) =>
              `<option value="${v}" ${tipoAtual === v ? 'selected' : ''}>${rot}</option>`).join('')}
          </select>
        </div>
        <div class="form-group">
          <label class="form-label">BP <span class="req">*</span></label>
          <input type="text" id="f-bp" value="${esc(f?.bp || '')}" placeholder="Ex: 105317" ${f ? 'readonly' : ''} />
        </div>
        <div class="form-group">
          <label class="form-label">CNPJ/CPF</label>
          <input type="text" id="f-cnpj" value="${esc(f?.cnpj_cpf ? fmtDoc(f.cnpj_cpf) : '')}" placeholder="CNPJ ou CPF"
            inputmode="numeric" maxlength="18" />
        </div>
        <div class="form-group">
          <label class="form-label">Localização</label>
          <input type="text" id="f-loc" value="${esc(f?.localizacao||'')}" placeholder="ex: Vera/MT" />
        </div>
        <div class="form-group">
          <label class="form-label">Email</label>
          <input type="email" id="f-email" multiple value="${esc(f?.email||'')}"
            placeholder="contato@empresa.com, financeiro@empresa.com" />
        </div>
        <div class="form-group">
          <label class="form-label">Telefone</label>
          <input type="text" id="f-telefone" value="${esc(f?.telefone||'')}"
            placeholder="(00) 00000-0000, (00) 0000-0000" />
        </div>
        <div class="form-group">
          <label class="form-label">Status</label>
          <select id="f-status">
            <option value="Ativo"   ${(f?.status || 'Ativo') === 'Ativo'   ? 'selected' : ''}>Ativo</option>
            <option value="Inativo" ${f?.status === 'Inativo' ? 'selected' : ''}>Inativo</option>
          </select>
        </div>
        <div class="form-group full" id="f-bloco-sgf" style="${tipoAtual === 'TRANSPORTADORA' ? '' : 'display:none'}">
          <label class="form-label">Nome(s) no SGF</label>
          <div class="text-muted" style="font-size:11px;margin-bottom:6px">
            O SGF traz só o nome da empresa, sem BP. Marque os nomes que são desta transportadora:
            é por eles que o Portal de Campo mostra a ela só as cargas que levou.
          </div>
          <div id="f-nomes-sgf" style="max-height:180px;overflow-y:auto;border:1px solid var(--border);border-radius:var(--radius);padding:6px 10px">
            <div class="loading">Carregando...</div>
          </div>
        </div>
      </div>
    </div>
    <div class="modal-footer">
      <button class="btn" onclick="window._closeModal()">Cancelar</button>
      <button class="btn btn-primary" id="btn-salvar-f">Salvar</button>
    </div>`);

  window._closeModal = closeModal;
  mascaraDoc(document.getElementById('f-cnpj'));
  const selTipo = document.getElementById('f-tipo');
  selTipo.onchange = () => {
    document.getElementById('f-bloco-sgf').style.display = selTipo.value === 'TRANSPORTADORA' ? '' : 'none';
  };
  carregarNomesSgf(f);

  document.getElementById('btn-salvar-f').onclick = async () => {
    const nome       = document.getElementById('f-nome').value.trim();
    const tipo       = document.getElementById('f-tipo').value;
    const nomes_sgf  = tipo === 'TRANSPORTADORA'
      ? [...document.querySelectorAll('#f-nomes-sgf input[type=checkbox]:checked')].map(c => c.value)
      : [];
    const bp         = document.getElementById('f-bp').value.trim();
    const cnpj       = document.getElementById('f-cnpj').value.replace(/\D/g, '');
    const status     = document.getElementById('f-status').value;
    const localizacao = document.getElementById('f-loc').value.trim();
    const email      = document.getElementById('f-email').value.trim();
    const telefone   = document.getElementById('f-telefone').value.trim();

    document.getElementById('f-email').classList.remove('err');
    document.getElementById('f-telefone').classList.remove('err');

    let ok = true;
    if (!nome) { document.getElementById('f-nome').classList.add('err'); ok = false; }
    if (!bp)   { document.getElementById('f-bp').classList.add('err');   ok = false; }
    // Aceita um ou mais valores separados por vírgula — cada um checado
    // individualmente. Mesmo critério do backend (core/models.py::
    // Fornecedor.validar_emails/validar_telefones); validação aqui é só
    // feedback imediato, o backend continua sendo a fonte de verdade.
    const emailRe = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
    const telRe   = /^\(?\d{2}\)?[\s.-]?\d{4,5}-?\d{4}$/;
    if (email && !email.split(',').every(v => emailRe.test(v.trim()))) {
      document.getElementById('f-email').classList.add('err'); ok = false;
    }
    if (telefone && !telefone.split(',').every(v => telRe.test(v.trim()))) {
      document.getElementById('f-telefone').classList.add('err'); ok = false;
    }
    if (cnpj && !docValido(cnpj)) {
      document.getElementById('f-cnpj').classList.add('err'); ok = false;
      toast('CNPJ/CPF inválido — confira os dígitos (14 para CNPJ, 11 para CPF).', 'error');
    }
    if (!ok) return;

    try {
      if (f) {
        await api.fornecedores.atualizar(f.id, { nome, tipo, nomes_sgf, status, localizacao, email, telefone, cnpj_cpf: cnpj });
        toast('Parceiro atualizado.');
      } else {
        await api.fornecedores.criar({ nome, tipo, nomes_sgf, bp, status, localizacao, email, telefone, cnpj_cpf: cnpj });
        toast('Parceiro cadastrado.');
      }
      closeModal();
      await carregarFornecedores();
    } catch (e) {
      toast(e.message, 'error');
    }
  };
}

// Nomes de transportadora do SGF: marcados os deste parceiro; pré-marcado o
// sugerido (nome parecido) que ainda não é de ninguém; os de outro parceiro
// aparecem travados, com o dono.
async function carregarNomesSgf(f) {
  const caixa = document.getElementById('f-nomes-sgf');
  if (!caixa) return;
  try {
    const nomes = await api.fornecedores.nomesSgf();
    const meus = new Set(f?.nomes_sgf || []);
    if (!nomes.length && !meus.size) {
      caixa.innerHTML = '<div class="text-muted" style="font-size:12px">Nenhum romaneio do SGF importado ainda.</div>';
      return;
    }
    // Nome que saiu do SGF mas continua no cadastro: aparece para poder desmarcar.
    const linhas = [...nomes, ...[...meus].filter(n => !nomes.some(x => x.nome === n))
      .map(n => ({ nome: n, parceiro_id: f.id, parceiro: f.nome, sugerido_id: null }))];
    caixa.innerHTML = linhas.map(l => {
      const deOutro = l.parceiro_id && l.parceiro_id !== f?.id;
      const marcado = meus.has(l.nome) || (!l.parceiro_id && f && l.sugerido_id === f.id);
      const nota = deOutro ? `<span class="text-muted"> — de ${esc(l.parceiro)}</span>`
                 : (!meus.has(l.nome) && marcado ? '<span class="badge badge-amber" style="margin-left:6px">sugerido</span>' : '');
      return `<label style="display:flex;align-items:center;gap:6px;font-size:12px;padding:2px 0;${deOutro ? 'opacity:.55' : ''}">
        <input type="checkbox" value="${esc(l.nome)}" ${marcado ? 'checked' : ''} ${deOutro ? 'disabled' : ''} />
        ${esc(l.nome)}${nota}</label>`;
    }).join('');
  } catch (e) {
    caixa.innerHTML = `<div class="text-muted" style="font-size:12px">Erro ao carregar: ${esc(e.message)}</div>`;
  }
}

function abrirImportFornecedor() {
  showModal(`
    <div class="modal-header">
      <h3>Importar parceiros — planilha</h3>
      <button class="btn btn-sm" onclick="window._closeModal()">✕</button>
    </div>
    <div class="modal-body">
      <p style="font-size:13px;color:var(--text2);margin-bottom:14px">
        Use o template Excel (aba <strong>Fornecedores</strong>). A importação cria novos registros
        e atualiza os existentes pelo BP. Coluna <strong>Tipo</strong> (Fornecedor ou Transportadora)
        é opcional: sem ela, novos entram como Fornecedor e os existentes mantêm o tipo.
      </p>
      <div class="drop-zone" id="drop-f">
        <p style="font-weight:500;margin-bottom:6px">Arraste o arquivo aqui</p>
        <p class="text-muted" style="margin-bottom:12px">ou clique para selecionar</p>
        <button class="btn" onclick="document.getElementById('file-f').click()">Selecionar arquivo</button>
        <input type="file" id="file-f" accept=".xlsx" style="display:none" />
      </div>
      <div id="import-log-f" style="margin-top:12px"></div>
    </div>
    <div class="modal-footer">
      <button class="btn" onclick="window._closeModal()">Fechar</button>
    </div>`);

  window._closeModal = () => { closeModal(); carregarFornecedores(); };

  const input = document.getElementById('file-f');
  input.onchange = () => input.files[0] && processarImport(input.files[0]);

  const drop = document.getElementById('drop-f');
  drop.ondragover = (e) => { e.preventDefault(); drop.classList.add('over'); };
  drop.ondragleave= () => drop.classList.remove('over');
  drop.ondrop     = (e) => {
    e.preventDefault(); drop.classList.remove('over');
    e.dataTransfer.files[0] && processarImport(e.dataTransfer.files[0]);
  };
}

async function processarImport(arquivo) {
  const log = document.getElementById('import-log-f');
  log.innerHTML = '<div class="log-box">Processando...</div>';
  try {
    const r = await api.fornecedores.importar(arquivo);
    log.innerHTML = `
      <div class="log-box">
        <span class="log-ok">✓</span> Inseridos: ${r.inseridos}<br>
        <span class="log-ok">✓</span> Atualizados: ${r.atualizados}<br>
        ${r.erros.map(e => `<span class="log-err">✕ ${esc(e)}</span>`).join('<br>')}
      </div>`;
    toast(`Importação concluída: ${r.inseridos} novos, ${r.atualizados} atualizados.`);
  } catch (e) {
    log.innerHTML = `<div class="log-box"><span class="log-err">Erro: ${esc(e.message)}</span></div>`;
    toast(e.message, 'error');
  }
}

// Handlers globais chamados pelo HTML inline
window._editForn = async (id) => {
  try {
    const f = await api.fornecedores.obter(id);
    abrirFormFornecedor(f);
  } catch (e) { toast(e.message, 'error'); }
};

window._delForn = async (id, nome) => {
  if (!await confirm(`Excluir o parceiro <strong>${nome}</strong>? Esta ação não pode ser desfeita.`)) return;
  try {
    await api.fornecedores.deletar(id);
    toast('Parceiro excluído.');
    await carregarFornecedores();
  } catch (e) { toast(e.message, 'error'); }
};

// Helpers
const TIPOS = { FORNECEDOR: 'Fornecedor', TRANSPORTADORA: 'Transportadora' };

function badgeTipo(tipo) {
  const cls = tipo === 'TRANSPORTADORA' ? 'badge-blue' : 'badge-gray';
  return `<span class="badge ${cls}">${esc(TIPOS[tipo] || tipo || '—')}</span>`;
}

function fmtDate(iso) {
  if (!iso) return '—';
  return new Date(iso).toLocaleDateString('pt-BR');
}


// Importação unificada do template (fornecedores + contratos + custos mensais)
window._abrirImportTemplate = abrirImportTemplate;
async function abrirImportTemplate(origem) {
  let arquivo = null;
  showModal(`
    <h3 style="margin:0 0 6px;font-size:15px">Importar via template Excel</h3>
    <p style="font-size:12px;color:var(--text2);margin-bottom:12px;line-height:1.6">
      O template possui 3 abas processadas em ordem:
      <strong>Fornecedores</strong> → <strong>Contratos</strong> → <strong>Custos Mensais</strong>.<br>
      Cadastros existentes são atualizados pelo BP / Nº Contrato (sem duplicatas).
    </p>
    <div class="drop-zone" id="drop-import-tmpl" style="padding:20px;text-align:center">
      <p style="font-weight:500;margin-bottom:8px">Arraste o template aqui ou clique para selecionar</p>
      <button class="btn btn-sm" onclick="document.getElementById('file-import-tmpl').click()">Selecionar arquivo</button>
      <input type="file" id="file-import-tmpl" accept=".xlsx" style="display:none" />
      <div id="fname-tmpl" style="font-size:11px;color:var(--text2);margin-top:6px"></div>
    </div>
    <div id="import-log-tmpl" style="margin-top:12px"></div>
    <div style="display:flex;gap:8px;justify-content:flex-end;margin-top:14px">
      <button class="btn" onclick="closeModal()">Fechar</button>
      <button class="btn btn-primary" id="btn-exec-import-tmpl" disabled>Importar</button>
    </div>`, { width: '520px' });

  const drop = document.getElementById('drop-import-tmpl');
  const inp  = document.getElementById('file-import-tmpl');

  const onFile = (f) => {
    if (!f.name.endsWith('.xlsx')) { toast('Apenas .xlsx', 'error'); return; }
    arquivo = f;
    document.getElementById('fname-tmpl').textContent = f.name + ' (' + (f.size/1024).toFixed(0) + ' KB)';
    document.getElementById('btn-exec-import-tmpl').disabled = false;
  };

  inp.onchange = (e) => e.target.files[0] && onFile(e.target.files[0]);
  drop.ondragover  = (e) => { e.preventDefault(); drop.classList.add('over'); };
  drop.ondragleave = ()  => drop.classList.remove('over');
  drop.ondrop      = (e) => { e.preventDefault(); drop.classList.remove('over');
    const f = e.dataTransfer.files[0]; if (f) onFile(f); };

  document.getElementById('btn-exec-import-tmpl').onclick = async () => {
    if (!arquivo) return;
    const btn = document.getElementById('btn-exec-import-tmpl');
    btn.disabled = true; btn.textContent = 'Importando...';
    const log = document.getElementById('import-log-tmpl');
    try {
      const r = await api.importar.template(arquivo);
      const res = r.resultado;
      log.innerHTML = `
        <div style="font-size:12px;background:var(--bg2);border-radius:var(--radius);padding:12px;line-height:1.8">
          <div style="font-weight:500;margin-bottom:8px;color:${r.sucesso?'var(--green)':'var(--amber)'}">
            ${r.sucesso ? '✓ Importação concluída sem erros' : '⚠ Importação concluída com avisos'}
          </div>
          <table style="width:100%;font-size:11px">
            <thead><tr><th style="text-align:left">Aba</th><th>Inseridos</th><th>Atualizados</th><th>Erros</th></tr></thead>
            <tbody>
              ${['fornecedores','contratos','custos'].map(k => `<tr>
                <td style="text-transform:capitalize">${k}</td>
                <td style="text-align:center;color:var(--green)">${res[k].inseridos}</td>
                <td style="text-align:center;color:var(--blue)">${res[k].atualizados}</td>
                <td style="text-align:center;color:${res[k].erros.length?'var(--red)':'var(--text3)'}">
                  ${res[k].erros.length || '—'}
                </td>
              </tr>`).join('')}
            </tbody>
          </table>
          ${r.total_erros > 0 ? `
          <div style="margin-top:10px;font-size:11px;color:var(--red)">
            ${['fornecedores','contratos','custos'].flatMap(k =>
              res[k].erros.map(e => `<div>• ${esc(e)}</div>`)
            ).join('')}
          </div>` : ''}
        </div>`;
      if (typeof carregarFornecedores === 'function') await carregarFornecedores();
    } catch (e) {
      log.innerHTML = `<div style="color:var(--red);font-size:12px">Erro: ${esc(e.message)}</div>`;
    } finally {
      btn.disabled = false; btn.textContent = 'Importar';
    }
  };
}