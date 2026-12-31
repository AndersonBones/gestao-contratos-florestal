import { api }                               from '../api.js';
import { toast, showModal, closeModal, confirm } from '../app.js';
import { esc, fmtNum } from '../lib/formatar.js';

const TIPOS = ['FRETE', 'COLHEITA', 'ESTRADAS', 'BONIFICACAO', 'OUTROS'];
const TIPO_BADGE = {
  FRETE:       'badge-blue',
  COLHEITA:    'badge-green',
  ESTRADAS:    'badge-amber',
  BONIFICACAO: 'badge-gray',
  OUTROS:      'badge-red',
};
const MESES = ['','Jan','Fev','Mar','Abr','Mai','Jun','Jul','Ago','Set','Out','Nov','Dez'];

export async function renderCustosMensais() {
  const root = document.getElementById('screen-root');
  root.innerHTML = `
    <div class="topbar">
      <h2>Custos mensais</h2>
      <button class="btn btn-primary" id="btn-novo-cm">+ Adicionar preço</button>
    </div>
    <div class="content">
      <div class="filter-bar">
        <select id="fil-contrato-cm" style="width:280px">
          <option value="">Todos os contratos</option>
        </select>
        <select id="fil-tipo-cm">
          <option value="">Todos os tipos</option>
          ${TIPOS.map(t => `<option value="${t}">${t}</option>`).join('')}
        </select>
        <select id="fil-ano-cm">
          <option value="">Todos os anos</option>
          ${[2024,2025,2026].map(a => `<option value="${a}" ${a===2025?'selected':''}>${a}</option>`).join('')}
        </select>
      </div>
      <div class="card">
        <div class="table-wrap" id="tabela-cm">
          <div class="loading">Carregando...</div>
        </div>
      </div>
    </div>`;

  document.getElementById('btn-novo-cm').onclick        = () => abrirFormCusto(null);
  document.getElementById('fil-contrato-cm').onchange   = () => carregarCustos();
  document.getElementById('fil-tipo-cm').onchange       = () => carregarCustos();
  document.getElementById('fil-ano-cm').onchange        = () => carregarCustos();

  await popularSelectContratos();

  // Se veio de redirecionamento de contratos
  if (window._app.custosMensaisFilter) {
    document.getElementById('fil-contrato-cm').value = window._app.custosMensaisFilter;
    window._app.custosMensaisFilter = null;
  }

  await carregarCustos();
}

async function popularSelectContratos() {
  try {
    if (!window._app.fornecedoresCache?.length) {
      window._app.fornecedoresCache = await api.fornecedores.listar().catch(() => []);
    }
    const contratos = await api.contratos.listar();
    const sel = document.getElementById('fil-contrato-cm');
    if (!sel) return;
    const forns = window._app.fornecedoresCache;

    contratos.forEach(c => {
      const forn = forns.find(f => f.id === c.fornecedor_id);
      const opt  = document.createElement('option');
      opt.value  = c.id;
      opt.textContent = `${forn?.nome || 'ID '+c.fornecedor_id} — ${c.numero_contrato}`;
      sel.appendChild(opt);
    });
  } catch { /* silencioso */ }
}

async function carregarCustos() {
  const contratoId = document.getElementById('fil-contrato-cm')?.value || '';
  const tipo       = document.getElementById('fil-tipo-cm')?.value     || '';
  const ano        = document.getElementById('fil-ano-cm')?.value      || '';
  const tabela     = document.getElementById('tabela-cm');
  if (!tabela) return;

  try {
    const params = {};
    if (contratoId) params.contrato_id = contratoId;
    if (tipo)       params.tipo_custo  = tipo;
    if (ano)        params.ano         = ano;
    const lista = await api.custosMensais.listar(params);

    if (!lista.length) {
      tabela.innerHTML = '<div class="empty-state">Nenhum registro encontrado. Use "+ Adicionar preço" para começar.</div>';
      return;
    }

    // Agrupar por contrato para exibição
    const contratos = await api.contratos.listar();
    const forns = window._app.fornecedoresCache;

    const contratoMap = Object.fromEntries(contratos.map(c => [c.id, c]));

    tabela.innerHTML = `
      <table>
        <thead>
          <tr>
            <th>Contrato</th>
            <th>Mês / Ano</th>
            <th>Tipo</th>
            <th style="text-align:right">Preço (R$/unid)</th>
            <th style="text-align:right">Meta volume</th>
            <th>Observações</th>
            <th></th>
          </tr>
        </thead>
        <tbody>
          ${lista.map(cm => {
            const c    = contratoMap[cm.contrato_id];
            const forn = forns.find(f => f.id === c?.fornecedor_id);
            const label= c ? `${forn?.nome||'—'} · ${c.numero_contrato}` : `Contrato #${cm.contrato_id}`;
            return `
            <tr>
              <td>
                <strong>${esc(label)}</strong>
                ${c ? `<br><span class="text-muted" style="font-size:11px">${esc(c.material_descricao||c.material_codigo)}</span>` : ''}
              </td>
              <td>${MESES[cm.mes]}/${cm.ano}</td>
              <td><span class="badge ${TIPO_BADGE[cm.tipo_custo]||'badge-gray'}">${esc(cm.tipo_custo)}</span></td>
              <td style="text-align:right">R$ ${Number(cm.preco).toFixed(2).replace('.',',')}</td>
              <td style="text-align:right">${cm.meta_volume != null ? fmtNum(cm.meta_volume, 2)+' m³' : '—'}</td>
              <td class="text-muted">${esc(cm.observacoes||'—')}</td>
              <td class="td-actions">
                <button class="btn btn-sm" onclick="window._editCM(${cm.id})">Editar</button>
                <button class="btn btn-sm btn-danger" onclick="window._delCM(${cm.id})">Excluir</button>
              </td>
            </tr>`;
          }).join('')}
        </tbody>
      </table>`;
  } catch (e) {
    tabela.innerHTML = `<div class="empty-state text-muted">Erro: ${e.message}</div>`;
  }
}

function abrirFormCusto(cm) {
  const titulo  = cm ? 'Editar custo mensal' : 'Novo custo mensal';
  const contratos = window._app.contratosCache || [];

  showModal(`
    <div class="modal-header">
      <h3>${titulo}</h3>
      <button class="btn btn-sm" onclick="window._closeModal()">✕</button>
    </div>
    <div class="modal-body">
      <div class="form-grid">
        <div class="form-group full">
          <label class="form-label">Contrato <span class="req">*</span></label>
          <select id="cm-contrato" ${cm ? 'disabled' : ''}>
            <option value="">Selecione...</option>
          </select>
        </div>
        <div class="form-group">
          <label class="form-label">Mês <span class="req">*</span></label>
          <select id="cm-mes">
            ${MESES.slice(1).map((m,i) => `<option value="${i+1}" ${cm?.mes===i+1?'selected':''}>${m}</option>`).join('')}
          </select>
        </div>
        <div class="form-group">
          <label class="form-label">Ano <span class="req">*</span></label>
          <select id="cm-ano">
            ${[2024,2025,2026].map(a => `<option value="${a}" ${(cm?.ano||2025)===a?'selected':''}>${a}</option>`).join('')}
          </select>
        </div>
        <div class="form-group">
          <label class="form-label">Tipo de custo <span class="req">*</span></label>
          <select id="cm-tipo" onchange="window._onTipoChange()" ${cm ? 'disabled' : ''}>
            ${TIPOS.map(t => `<option value="${t}" ${cm?.tipo_custo===t?'selected':''}>${t}</option>`).join('')}
          </select>
        </div>
        <div class="form-group">
          <label class="form-label">Preço (R$/unid) <span class="req">*</span></label>
          <input type="number" id="cm-preco" value="${cm?.preco||''}" step="0.01" min="0" placeholder="0,00" />
        </div>
        <div class="form-group" id="grp-meta" style="${cm?.tipo_custo==='BONIFICACAO'?'':'display:none'}">
          <label class="form-label">Meta de volume (m³) <span class="req">*</span></label>
          <input type="number" id="cm-meta" value="${cm?.meta_volume||''}" step="0.01" min="0" placeholder="0,00" />
        </div>
        <div class="form-group full">
          <label class="form-label">Observações</label>
          <input type="text" id="cm-obs" value="${esc(cm?.observacoes||'')}" placeholder="Opcional" />
        </div>
      </div>
    </div>
    <div class="modal-footer">
      <button class="btn" onclick="window._closeModal()">Cancelar</button>
      <button class="btn btn-primary" id="btn-salvar-cm">Salvar</button>
    </div>`);

  window._closeModal = closeModal;
  window._onTipoChange = () => {
    const tipo = document.getElementById('cm-tipo').value;
    document.getElementById('grp-meta').style.display = tipo === 'BONIFICACAO' ? '' : 'none';
  };

  // Popular select de contratos
  api.contratos.listar().then(lista => {
    const sel  = document.getElementById('cm-contrato');
    const forns = window._app.fornecedoresCache;
    if (!sel) return;
    lista.forEach(c => {
      const forn = forns.find(f => f.id === c.fornecedor_id);
      const opt  = document.createElement('option');
      opt.value  = c.id;
      opt.textContent = `${forn?.nome||'—'} — ${c.numero_contrato}`;
      if (cm?.contrato_id === c.id) opt.selected = true;
      sel.appendChild(opt);
    });
    // Se veio com filtro pré-selecionado
    const filtroAtivo = document.getElementById('fil-contrato-cm')?.value;
    if (!cm && filtroAtivo) sel.value = filtroAtivo;
  });

  document.getElementById('btn-salvar-cm').onclick = async () => {
    const contratoId = Number(document.getElementById('cm-contrato').value);
    const mes        = Number(document.getElementById('cm-mes').value);
    const ano        = Number(document.getElementById('cm-ano').value);
    const tipo       = document.getElementById('cm-tipo').value;
    const preco      = parseFloat(document.getElementById('cm-preco').value);
    const meta       = parseFloat(document.getElementById('cm-meta').value) || null;
    const obs        = document.getElementById('cm-obs').value.trim() || null;

    // Verificar se os contratos já foram carregados
    const selContrato = document.getElementById('cm-contrato');
    if (selContrato && selContrato.options.length <= 1 && !cm) {
      toast('Aguarde o carregamento dos contratos.', 'error'); return;
    }
    let ok = true;
    if (!contratoId || isNaN(contratoId)) { selContrato?.classList.add('err'); ok = false; }
    if (isNaN(preco) || preco < 0) { document.getElementById('cm-preco').classList.add('err'); ok = false; }
    if (tipo === 'BONIFICACAO' && !meta) { document.getElementById('cm-meta').classList.add('err'); ok = false; }
    if (!ok) return;

    try {
      if (cm) {
        await api.custosMensais.atualizar(cm.id, { preco, meta_volume: meta, observacoes: obs });
        toast('Custo atualizado.');
      } else {
        await api.custosMensais.criar({ contrato_id: contratoId, ano, mes, tipo_custo: tipo, preco, meta_volume: meta, observacoes: obs });
        toast('Custo cadastrado.');
      }
      closeModal();
      await carregarCustos();
    } catch (e) {
      toast(e.message, 'error');
    }
  };
}

window._editCM = async (id) => {
  try {
    const lista = await api.custosMensais.listar();
    const cm    = lista.find(x => x.id === id);
    if (!cm) throw new Error('Registro não encontrado');
    abrirFormCusto(cm);
  } catch (e) { toast(e.message, 'error'); }
};

window._delCM = async (id) => {
  if (!await confirm('Excluir este registro de custo mensal?')) return;
  try {
    await api.custosMensais.deletar(id);
    toast('Registro excluído.');
    await carregarCustos();
  } catch (e) { toast(e.message, 'error'); }
};
