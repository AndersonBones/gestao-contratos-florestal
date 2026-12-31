import { api }  from '../api.js';
import { toast, showModal, closeModal, debounce } from '../app.js';
import { esc } from '../lib/formatar.js';

let _cacheEntradas = [];
let _cacheVendas   = [];
let _cacheGrupos   = [];

export async function renderMateriais() {
  const root = document.getElementById('screen-root');
  root.innerHTML = `
    <div class="topbar">
      <h2>Materiais</h2>
      <button class="btn" style="margin-left:auto" onclick="window._importarCadastro('materiais')">Importar planilha</button>
    </div>
    <div class="content" style="overflow-y:hidden;display:flex;flex-direction:column;gap:12px">
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:12px;flex:1;min-height:0">
        <div class="card" style="display:flex;flex-direction:column;min-height:0">
          <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:10px;flex-shrink:0">
            <div class="card-title" style="margin:0">Materiais de Entrada (FS Indústria)</div>
            <button class="btn btn-primary btn-sm" id="btn-novo-ent">+ Novo</button>
          </div>
          <input type="text" id="busca-ent" placeholder="Buscar..." style="width:100%;margin-bottom:8px;height:28px;font-size:12px;flex-shrink:0" oninput="window._carregarEntradasDebounced()" data-readonly-ok />
          <div id="lista-entradas" style="overflow-y:auto;flex:1;min-height:0"><div class="loading">Carregando...</div></div>
        </div>
        <div class="card" style="display:flex;flex-direction:column;min-height:0">
          <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:10px;flex-shrink:0">
            <div class="card-title" style="margin:0">Materiais de Venda (FS Florestal)</div>
            <button class="btn btn-primary btn-sm" id="btn-novo-venda">+ Novo</button>
          </div>
          <input type="text" id="busca-venda" placeholder="Buscar..." style="width:100%;margin-bottom:8px;height:28px;font-size:12px;flex-shrink:0" oninput="window._carregarVendasDebounced()" data-readonly-ok />
          <div id="lista-vendas" style="overflow-y:auto;flex:1;min-height:0"><div class="loading">Carregando...</div></div>
        </div>
      </div>
    </div>`;

  document.getElementById('btn-novo-ent').onclick   = () => abrirForm('entrada', null);
  document.getElementById('btn-novo-venda').onclick = () => abrirForm('venda', null);
  window.carregarEntradas = carregarEntradas;
  window.carregarVendas   = carregarVendas;
  window._carregarEntradasDebounced = debounce(carregarEntradas, 300);
  window._carregarVendasDebounced   = debounce(carregarVendas, 300);
  _cacheGrupos = await api.materiais.gruposEntrada().catch(() => []);
  await Promise.all([carregarEntradas(), carregarVendas()]);
}

async function carregarEntradas() {
  const busca = document.getElementById('busca-ent')?.value || '';
  const el    = document.getElementById('lista-entradas');
  if (!el) return;
  try {
    const data = await api.materiais.entradas(busca ? { busca } : {});
    _cacheEntradas = data;
    renderTabela(el, data, 'entrada');
  } catch (e) { el.innerHTML = `<div class="empty-state text-muted">${e.message}</div>`; }
}

async function carregarVendas() {
  const busca = document.getElementById('busca-venda')?.value || '';
  const el    = document.getElementById('lista-vendas');
  if (!el) return;
  try {
    const data = await api.materiais.vendas(busca ? { busca } : {});
    _cacheVendas = data;
    renderTabela(el, data, 'venda');
  } catch (e) { el.innerHTML = `<div class="empty-state text-muted">${e.message}</div>`; }
}

function renderTabela(el, data, tipo) {
  if (!data.length) {
    el.innerHTML = '<div class="empty-state" style="padding:20px">Nenhum material cadastrado.</div>';
    return;
  }

  if (tipo === 'entrada') {
    el.innerHTML = `<table>
      <thead><tr>
        <th>Código</th>
        <th>Descrição</th>
        <th>Grupo</th>
        <th style="text-align:center">Unidade</th>
        <th style="text-align:right">Conv. Eucalipto</th>
        <th></th>
      </tr></thead>
      <tbody>
        ${data.map(m => `<tr>
          <td style="font-family:var(--font-mono);font-size:12px;white-space:nowrap">${esc(m.codigo)}</td>
          <td style="font-size:12px">${esc(m.descricao)}</td>
          <td style="font-size:12px">${esc(m.grupo || '—')}</td>
          <td style="text-align:center;font-size:12px">${esc(m.unidade_medida || '—')}</td>
          <td style="text-align:right;font-size:12px;font-family:var(--font-mono)">
            ${m.fator_conversao != null ? Number(m.fator_conversao).toLocaleString('pt-BR', {maximumFractionDigits: 5}) : '—'}
          </td>
          <td style="text-align:right;white-space:nowrap">
            <button class="btn btn-sm" onclick="window._editMat('${tipo}','${esc(m.codigo)}')">Editar</button>
            <button class="btn btn-sm" style="color:var(--red);margin-left:4px"
              onclick="window._delMat('${tipo}','${esc(m.codigo)}')">Excluir</button>
          </td>
        </tr>`).join('')}
      </tbody>
    </table>`;
    return;
  }

  const badgeUM = u => u === 'TO' ? 'badge-amber' : u === 'KG' ? 'badge-gray' : 'badge-blue';
  el.innerHTML = `<table>
    <thead><tr><th>Código</th><th>Descrição</th><th style="text-align:center">Unidade</th><th></th></tr></thead>
    <tbody>
      ${data.map(m => `<tr>
        <td style="font-family:var(--font-mono);font-size:12px">${esc(m.codigo)}</td>
        <td>${esc(m.descricao)}</td>
        <td style="text-align:center">
          <span class="badge ${badgeUM(m.unidade_medida)}">${esc(m.unidade_medida||'—')}</span>
        </td>
        <td style="text-align:right;white-space:nowrap">
          <button class="btn btn-sm" onclick="window._editMat('${tipo}','${esc(m.codigo)}')">Editar</button>
          <button class="btn btn-sm" style="color:var(--red);margin-left:4px"
            onclick="window._delMat('${tipo}','${esc(m.codigo)}')">Excluir</button>
        </td>
      </tr>`).join('')}
    </tbody>
  </table>`;
}

function abrirForm(tipo, mat) {
  const label = tipo === 'entrada' ? 'Entrada (FS Indústria)' : 'Venda (FS Florestal)';

  const optsUM = (sel) => ['M3','TO','KG'].map(u =>
    `<option value="${u}" ${sel===u?'selected':''}>${u}</option>`
  ).join('');

  const optsGrupo = (sel) => _cacheGrupos.map(g =>
    `<option value="${esc(g)}" ${sel===g?'selected':''}>${esc(g)}</option>`
  ).join('');

  const camposExtras = tipo === 'entrada' ? `
    <div class="form-group">
      <label class="form-label">Grupo *</label>
      <select id="m-grupo" style="height:32px;font-size:13px;width:100%">
        <option value="">Selecione...</option>
        ${optsGrupo(mat?.grupo||'')}
      </select>
    </div>
    <div class="form-group">
      <label class="form-label">Unidade de medida *</label>
      <select id="m-unidade" style="height:32px;font-size:13px;width:100%">
        <option value="">Selecione...</option>
        ${optsUM(mat?.unidade_medida||'')}
      </select>
    </div>
    <div class="form-group">
      <label class="form-label">Conv. Eucalipto *</label>
      <input type="number" id="m-fator" min="0" step="any"
        value="${mat?.fator_conversao != null ? mat.fator_conversao : ''}"
        placeholder="ex: 1.06" />
    </div>` : `
    <div class="form-group">
      <label class="form-label">Unidade de medida *</label>
      <select id="m-unidade" style="height:32px;font-size:13px;width:100%">
        <option value="">Selecione...</option>
        ${optsUM(mat?.unidade_medida||'')}
      </select>
    </div>`;

  showModal(`
    <h3 style="margin:0 0 14px;font-size:15px">${mat ? 'Editar' : 'Novo'} Material de ${label}</h3>
    <div class="form-grid">
      <div class="form-group">
        <label class="form-label">Código SAP *</label>
        <input type="text" id="m-cod" value="${esc(mat?.codigo||'')}" placeholder="ex: 200004"
          ${mat ? 'readonly style="background:var(--bg2)"' : ''} />
      </div>
      <div class="form-group">
        <label class="form-label">Descrição *</label>
        <input type="text" id="m-desc" value="${esc(mat?.descricao||'')}" placeholder="ex: Resíduo Florestal" />
      </div>
      ${camposExtras}
    </div>
    <div style="display:flex;gap:8px;justify-content:flex-end;margin-top:14px">
      <button class="btn" onclick="closeModal()">Cancelar</button>
      <button class="btn btn-primary" id="btn-salvar-mat">Salvar</button>
    </div>`, { width: '480px' });

  document.getElementById('btn-salvar-mat').onclick = async () => {
    const cod  = document.getElementById('m-cod').value.trim().toUpperCase();
    const desc = document.getElementById('m-desc').value.trim();
    if (!cod)  { toast('Preencha o código SAP.', 'error'); return; }
    if (!desc) { toast('Preencha a descrição.', 'error'); return; }

    const unidade = document.getElementById('m-unidade').value;
    if (!unidade) { toast('Selecione a unidade de medida.', 'error'); return; }

    const body = { descricao: desc, unidade_medida: unidade };
    if (tipo === 'entrada') {
      const grupo = document.getElementById('m-grupo').value;
      if (!grupo) { toast('Selecione o grupo.', 'error'); return; }
      const fator = document.getElementById('m-fator').value;
      if (fator === '') { toast('Informe a conversão Eucalipto.', 'error'); return; }
      body.grupo          = grupo;
      body.fator_conversao = parseFloat(fator);
    }

    try {
      if (mat) {
        if (tipo === 'entrada') await api.materiais.editarEntrada(cod, body);
        else                    await api.materiais.editarVenda(cod, body);
      } else {
        if (tipo === 'entrada') await api.materiais.criarEntrada({ codigo: cod, ...body });
        else                    await api.materiais.criarVenda(  { codigo: cod, ...body });
      }
      closeModal();
      toast('Material salvo.');
      if (tipo === 'entrada') await carregarEntradas();
      else                    await carregarVendas();
    } catch (e) { toast(e.message, 'error'); }
  };
}

window._editMat = (tipo, cod) => {
  const cache = tipo === 'entrada' ? _cacheEntradas : _cacheVendas;
  const mat   = cache.find(m => m.codigo === cod);
  abrirForm(tipo, mat || { codigo: cod });
};
window._delMat  = async (tipo, cod) => {
  if (!confirm(`Excluir material ${cod}?`)) return;
  try {
    if (tipo === 'entrada') await api.materiais.deletarEntrada(cod);
    else                    await api.materiais.deletarVenda(cod);
    toast('Material excluído.');
    if (tipo === 'entrada') await carregarEntradas();
    else                    await carregarVendas();
  } catch (e) { toast(e.message, 'error'); }
};
