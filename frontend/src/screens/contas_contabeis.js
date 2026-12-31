import { api }  from '../api.js';
import { toast, showModal, closeModal, debounce } from '../app.js';
import { esc } from '../lib/formatar.js';

let _cacheClasses = [];
let _cacheContas  = [];

const ELEMENTOS = [
  ['MATERIAL',       'Material'],
  ['FRETE',          'Frete'],
  ['COLHEITA',       'Colheita/Picagem'],
  ['ESTRADAS',       'Estradas'],
  ['VOLUME_ESTOQUE', 'Volume p/ Estoque'],
  ['OUTROS',         'Outros'],
];
const labelElemento = e => (ELEMENTOS.find(([k]) => k === e) || [, e])[1];
const badgeElemento = e => ({
  MATERIAL:       'badge-blue',
  FRETE:          'badge-amber',
  COLHEITA:       'badge-green',
  ESTRADAS:       'badge-gray',
  VOLUME_ESTOQUE: 'badge-red',
  OUTROS:         'badge-gray',
}[e] || 'badge-gray');

export async function renderContasContabeis() {
  const root = document.getElementById('screen-root');
  root.innerHTML = `
    <div class="topbar">
      <h2>Contas Contábeis</h2>
    </div>
    <div class="content" style="overflow-y:hidden;display:flex;flex-direction:column">
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:12px;flex:1;min-height:0">
        <div class="card" style="display:flex;flex-direction:column;min-height:0">
          <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:10px;flex-shrink:0">
            <div class="card-title" style="margin:0">Classes de Custo</div>
            <button class="btn btn-primary btn-sm" id="btn-novo-classe">+ Nova</button>
          </div>
          <input type="text" id="busca-classe"
            placeholder="Buscar por código ou descrição..."
            style="width:100%;margin-bottom:8px;height:28px;font-size:12px;flex-shrink:0"
            oninput="window._carregarClassesDebounced()" data-readonly-ok />
          <div id="lista-classes" style="overflow-y:auto;flex:1;min-height:0">
            <div class="loading">Carregando...</div>
          </div>
        </div>
        <div class="card" style="display:flex;flex-direction:column;min-height:0">
          <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:10px;flex-shrink:0">
            <div class="card-title" style="margin:0">Contas Contábeis</div>
            <button class="btn btn-primary btn-sm" id="btn-nova-conta">+ Nova</button>
          </div>
          <input type="text" id="busca-conta"
            placeholder="Buscar por código ou descrição..."
            style="width:100%;margin-bottom:8px;height:28px;font-size:12px;flex-shrink:0"
            oninput="window._carregarContasDebounced()" data-readonly-ok />
          <div id="lista-contas" style="overflow-y:auto;flex:1;min-height:0">
            <div class="loading">Carregando...</div>
          </div>
        </div>
      </div>
    </div>`;

  document.getElementById('btn-novo-classe').onclick = () => _abrirFormClasse(null);
  document.getElementById('btn-nova-conta').onclick  = () => _abrirFormConta(null);
  window._carregarClasses = _carregarClasses;
  window._carregarContas  = _carregarContas;
  window._carregarClassesDebounced = debounce(_carregarClasses, 300);
  window._carregarContasDebounced  = debounce(_carregarContas, 300);
  window._editClasse = (cod) => {
    const classe = _cacheClasses.find(c => c.codigo === cod);
    _abrirFormClasse(classe || { codigo: cod });
  };
  window._delClasse = async (cod) => {
    if (!confirm(`Excluir classe de custo ${cod}?`)) return;
    try {
      await api.materiais.deletarClasseCusto(cod);
      toast('Classe de custo excluída.');
      await _carregarClasses();
    } catch (e) { toast(e.message, 'error'); }
  };
  window._editConta = (cod) => {
    const conta = _cacheContas.find(c => c.codigo === cod);
    _abrirFormConta(conta || { codigo: cod });
  };
  window._delConta = async (cod) => {
    if (!confirm(`Excluir conta contábil ${cod}?`)) return;
    try {
      await api.materiais.deletarContaContabil(cod);
      toast('Conta contábil excluída.');
      await _carregarContas();
    } catch (e) { toast(e.message, 'error'); }
  };

  await Promise.all([_carregarClasses(), _carregarContas()]);
}

async function _carregarClasses() {
  const busca = document.getElementById('busca-classe')?.value || '';
  const el    = document.getElementById('lista-classes');
  if (!el) return;
  try {
    const data  = await api.materiais.classesCusto(busca ? { busca } : {});
    _cacheClasses = data;
    if (!data.length) {
      el.innerHTML = '<div class="empty-state" style="padding:20px">Nenhuma classe de custo cadastrada.</div>';
      return;
    }
    el.innerHTML = `<table>
      <thead><tr>
        <th>Código</th>
        <th>Descrição</th>
        <th style="text-align:center">Elemento</th>
        <th></th>
      </tr></thead>
      <tbody>
        ${data.map(c => `<tr>
          <td style="font-family:var(--font-mono);font-size:12px">${esc(c.codigo)}</td>
          <td style="font-size:12px">${esc(c.descricao)}</td>
          <td style="text-align:center">
            <span class="badge ${badgeElemento(c.elemento_custo)}">${esc(labelElemento(c.elemento_custo))}</span>
          </td>
          <td style="text-align:right;white-space:nowrap">
            <button class="btn btn-sm" onclick="window._editClasse(${c.codigo})">Editar</button>
            <button class="btn btn-sm" style="color:var(--red);margin-left:4px"
              onclick="window._delClasse(${c.codigo})">Excluir</button>
          </td>
        </tr>`).join('')}
      </tbody>
    </table>`;
  } catch (e) { el.innerHTML = `<div class="empty-state text-muted">${e.message}</div>`; }
}

function _abrirFormClasse(classe) {
  const optsElemento = (sel) => ELEMENTOS.map(([v, l]) =>
    `<option value="${v}" ${sel===v?'selected':''}>${l}</option>`
  ).join('');

  showModal(`
    <h3 style="margin:0 0 14px;font-size:15px">${classe ? 'Editar' : 'Nova'} Classe de Custo</h3>
    <div class="form-grid">
      <div class="form-group">
        <label class="form-label">Código *</label>
        <input type="number" id="cc-cod" value="${classe?.codigo ?? ''}" placeholder="ex: 1010"
          ${classe ? 'readonly style="background:var(--bg2)"' : ''} />
      </div>
      <div class="form-group">
        <label class="form-label">Descrição *</label>
        <input type="text" id="cc-desc" value="${esc(classe?.descricao||'')}" placeholder="ex: Manutenção elétrica" />
      </div>
      <div class="form-group full">
        <label class="form-label">Elemento de custo *</label>
        <select id="cc-elemento" style="height:32px;font-size:13px;width:100%">
          <option value="">Selecione...</option>
          ${optsElemento(classe?.elemento_custo||'')}
        </select>
      </div>
    </div>
    <div style="display:flex;gap:8px;justify-content:flex-end;margin-top:14px">
      <button class="btn" onclick="closeModal()">Cancelar</button>
      <button class="btn btn-primary" id="btn-salvar-classe">Salvar</button>
    </div>`, { width: '420px' });

  document.getElementById('btn-salvar-classe').onclick = async () => {
    const cod      = document.getElementById('cc-cod').value.trim();
    const desc     = document.getElementById('cc-desc').value.trim();
    const elemento = document.getElementById('cc-elemento').value;
    if (!cod || !desc || !elemento) { toast('Preencha código, descrição e elemento.', 'error'); return; }
    const body = { codigo: cod, descricao: desc, elemento_custo: elemento };
    try {
      if (classe) await api.materiais.editarClasseCusto(classe.codigo, body);
      else        await api.materiais.criarClasseCusto(body);
      closeModal();
      toast('Classe de custo salva.');
      await _carregarClasses();
    } catch (e) { toast(e.message, 'error'); }
  };
}

async function _carregarContas() {
  const busca = document.getElementById('busca-conta')?.value || '';
  const el    = document.getElementById('lista-contas');
  if (!el) return;
  try {
    const data = await api.materiais.contasContabeis(busca ? { busca } : {});
    _cacheContas = data;
    if (!data.length) {
      el.innerHTML = '<div class="empty-state" style="padding:20px">Nenhuma conta contábil cadastrada.</div>';
      return;
    }
    el.innerHTML = `<table>
      <thead><tr>
        <th>Código</th>
        <th>Descrição</th>
        <th style="text-align:center">Elemento</th>
        <th></th>
      </tr></thead>
      <tbody>
        ${data.map(c => `<tr>
          <td style="font-family:var(--font-mono);font-size:12px">${esc(c.codigo)}</td>
          <td style="font-size:12px">${esc(c.descricao)}</td>
          <td style="text-align:center">
            ${c.elemento_custo
              ? `<span class="badge ${badgeElemento(c.elemento_custo)}">${esc(labelElemento(c.elemento_custo))}</span>`
              : '<span style="color:var(--text3)">—</span>'}
          </td>
          <td style="text-align:right;white-space:nowrap">
            <button class="btn btn-sm" onclick="window._editConta('${esc(c.codigo)}')">Editar</button>
            <button class="btn btn-sm" style="color:var(--red);margin-left:4px"
              onclick="window._delConta('${esc(c.codigo)}')">Excluir</button>
          </td>
        </tr>`).join('')}
      </tbody>
    </table>`;
  } catch (e) { el.innerHTML = `<div class="empty-state text-muted">${e.message}</div>`; }
}

function _abrirFormConta(conta) {
  const optsElemento = (sel) => [['', '— Sem vínculo —'], ...ELEMENTOS].map(([v, l]) =>
    `<option value="${v}" ${sel===v?'selected':''}>${l}</option>`
  ).join('');

  showModal(`
    <h3 style="margin:0 0 14px;font-size:15px">${conta ? 'Editar' : 'Nova'} Conta Contábil</h3>
    <div class="form-grid">
      <div class="form-group">
        <label class="form-label">Código *</label>
        <input type="text" id="ct-cod" value="${esc(conta?.codigo||'')}" placeholder="ex: 400100"
          ${conta ? 'readonly style="background:var(--bg2)"' : ''} />
      </div>
      <div class="form-group">
        <label class="form-label">Descrição *</label>
        <input type="text" id="ct-desc" value="${esc(conta?.descricao||'')}" placeholder="ex: Matéria prima - biomassa" />
      </div>
      <div class="form-group full">
        <label class="form-label">Elemento de custo</label>
        <select id="ct-elemento" style="height:32px;font-size:13px;width:100%">
          ${optsElemento(conta?.elemento_custo||'')}
        </select>
      </div>
    </div>
    <div style="display:flex;gap:8px;justify-content:flex-end;margin-top:14px">
      <button class="btn" onclick="closeModal()">Cancelar</button>
      <button class="btn btn-primary" id="btn-salvar-conta">Salvar</button>
    </div>`, { width: '420px' });

  document.getElementById('btn-salvar-conta').onclick = async () => {
    const cod      = document.getElementById('ct-cod').value.trim();
    const desc     = document.getElementById('ct-desc').value.trim();
    const elemento = document.getElementById('ct-elemento').value || null;
    if (!cod || !desc) { toast('Preencha código e descrição.', 'error'); return; }
    const body = { codigo: cod, descricao: desc, elemento_custo: elemento };
    try {
      if (conta) await api.materiais.editarContaContabil(conta.codigo, body);
      else       await api.materiais.criarContaContabil(body);
      closeModal();
      toast('Conta contábil salva.');
      await _carregarContas();
    } catch (e) { toast(e.message, 'error'); }
  };
}
