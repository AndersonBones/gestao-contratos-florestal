import { api }  from '../api.js';
import { toast, showModal, closeModal } from '../app.js';
import { esc } from '../lib/formatar.js';

const MESES = ['','Jan','Fev','Mar','Abr','Mai','Jun','Jul','Ago','Set','Out','Nov','Dez'];

export async function renderFatoresConversao() {
  const root = document.getElementById('screen-root');
  root.innerHTML = `
    <div class="topbar">
      <h2>Fatores de Conversão — Florestal</h2>
      <button class="btn btn-primary" id="btn-novo-fc">+ Novo fator</button>
    </div>
    <div class="content" style="overflow-y:hidden;display:flex;flex-direction:column">
      <div class="card" style="display:flex;flex-direction:column;flex:1;min-height:0">
        <div style="display:flex;gap:8px;margin-bottom:10px;flex-shrink:0;flex-wrap:wrap" data-readonly-ok>
          <select id="fc-filtro-tipo" style="height:30px;font-size:12px;min-width:160px">
            <option value="">Todos os tipos</option>
            <option value="INTERCOMPANY">Intercompany</option>
            <option value="EXTERNO">Externo</option>
          </select>
          <select id="fc-filtro-ano" style="height:30px;font-size:12px;min-width:100px">
            <option value="">Todos os anos</option>
          </select>
          <select id="fc-filtro-mes" style="height:30px;font-size:12px;min-width:110px">
            <option value="">Todos os meses</option>
            ${MESES.slice(1).map((m,i)=>`<option value="${i+1}">${m}</option>`).join('')}
          </select>
        </div>
        <div id="lista-fc" style="overflow-y:auto;flex:1"><div class="loading">Carregando...</div></div>
      </div>
    </div>`;

  document.getElementById('btn-novo-fc').onclick = () => abrirForm(null);
  document.getElementById('fc-filtro-tipo').onchange = carregar;
  document.getElementById('fc-filtro-ano').onchange  = carregar;
  document.getElementById('fc-filtro-mes').onchange  = carregar;

  const anoAtual = new Date().getFullYear();
  const selAno = document.getElementById('fc-filtro-ano');
  for (let a = anoAtual - 3; a <= anoAtual + 2; a++) {
    const opt = document.createElement('option');
    opt.value = a; opt.textContent = a;
    if (a === anoAtual) opt.selected = true;
    selAno.appendChild(opt);
  }

  await carregar();
}

async function carregar() {
  const el   = document.getElementById('lista-fc');
  if (!el) return;
  const tipo = document.getElementById('fc-filtro-tipo')?.value || '';
  const ano  = document.getElementById('fc-filtro-ano')?.value  || '';
  const mes  = document.getElementById('fc-filtro-mes')?.value  || '';
  try {
    const params = {};
    if (tipo) params.tipo = tipo;
    if (ano)  params.ano  = ano;
    if (mes)  params.mes  = mes;
    const data = await api.fatoresConversao.listar(params);
    if (!data.length) {
      el.innerHTML = `<div class="empty-state">Nenhum fator de conversão encontrado.
        <br><button class="btn btn-primary" style="margin-top:10px"
          onclick="document.getElementById('btn-novo-fc').click()">+ Cadastrar primeiro fator</button>
      </div>`;
      return;
    }
    el.innerHTML = `<table>
      <thead>
        <tr>
          <th>JUR / Fazenda</th>
          <th>Material</th>
          <th>Tipo</th>
          <th>Mês / Ano</th>
          <th style="text-align:right">Fator (TON→m³)</th>
          <th>Obs.</th>
          <th></th>
        </tr>
      </thead>
      <tbody>
        ${data.map(f => `<tr>
          <td>
            <span style="font-family:var(--font-mono);font-size:11px;color:var(--text2)">${esc(f.contrato_jur_numero)}</span>
            ${f.contrato_jur_fazenda ? `<span style="margin-left:6px;font-size:12px">${esc(f.contrato_jur_fazenda)}</span>` : ''}
          </td>
          <td>
            <span style="font-family:var(--font-mono);font-size:11px;color:var(--text2)">${esc(f.material_venda_id)}</span>
            <span style="margin-left:4px;font-size:12px">${esc(f.material_venda_desc)}</span>
          </td>
          <td>
            <span class="badge ${f.material_venda_tipo==='INTERCOMPANY'?'badge-blue':'badge-gray'}">
              ${f.material_venda_tipo==='INTERCOMPANY'?'Intercompany':'Externo'}
            </span>
          </td>
          <td style="white-space:nowrap">${MESES[f.mes]}/${f.ano}</td>
          <td style="text-align:right;font-family:var(--font-mono);font-size:13px;font-weight:500">
            ${f.fator_conversao.toFixed(4).replace('.',',')}
          </td>
          <td style="font-size:11px;color:var(--text2);max-width:160px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">
            ${esc(f.observacoes||'')}
          </td>
          <td style="text-align:right;white-space:nowrap">
            <button class="btn btn-sm" onclick="window._editFC(${f.id})">Editar</button>
            <button class="btn btn-sm" style="color:var(--red);margin-left:4px"
              onclick="window._delFC(${f.id},'${esc(f.contrato_jur_numero)}',${f.mes},${f.ano})">Excluir</button>
          </td>
        </tr>`).join('')}
      </tbody>
    </table>`;
  } catch (e) { el.innerHTML = `<div class="empty-state text-muted">${e.message}</div>`; }
}

async function abrirForm(fator) {
  let materiais = [];
  let jurs      = [];
  try { materiais = (await api.materiais.vendas()).filter(m => m.unidade_medida === 'TO'); } catch {}
  try { jurs      = await api.florestal.jurListar(); } catch {}

  const anoAtual = new Date().getFullYear();
  const optsAnos = Array.from({length: 6}, (_,i) => anoAtual - 3 + i)
    .map(a => `<option value="${a}" ${(fator?.ano??anoAtual)==a?'selected':''}>${a}</option>`)
    .join('');
  const optsMeses = MESES.slice(1)
    .map((m,i) => `<option value="${i+1}" ${(fator?.mes??new Date().getMonth()+1)==(i+1)?'selected':''}>${m}</option>`)
    .join('');
  const optsMat = materiais
    .map(m => `<option value="${esc(m.codigo)}" ${fator?.material_venda_id===m.codigo?'selected':''}>${esc(m.codigo)} – ${esc(m.descricao)}</option>`)
    .join('');
  const optsJur = jurs
    .map(j => `<option value="${j.id}" ${fator?.contrato_jur_id===j.id?'selected':''}>${esc(j.numero_jur)}${j.fazenda?' – '+esc(j.fazenda):''}</option>`)
    .join('');

  showModal(`
    <h3 style="margin:0 0 14px;font-size:15px">${fator ? 'Editar fator de conversão' : 'Novo fator de conversão'}</h3>
    <div class="form-grid">
      <div class="form-group" style="grid-column:1/-1">
        <label class="form-label">Contrato JUR (fazenda) *</label>
        <select id="fc-jur" ${fator?'disabled style="background:var(--bg2)"':''}>
          <option value="">Selecione o JUR...</option>
          ${optsJur}
        </select>
      </div>
      <div class="form-group" style="grid-column:1/-1">
        <label class="form-label">Material de venda (unidade TO) *</label>
        <select id="fc-mat" ${fator?'disabled style="background:var(--bg2)"':''}>
          <option value="">Selecione...</option>
          ${optsMat}
        </select>
      </div>
      <div class="form-group">
        <label class="form-label">Mês *</label>
        <select id="fc-mes">${optsMeses}</select>
      </div>
      <div class="form-group">
        <label class="form-label">Ano *</label>
        <select id="fc-ano">${optsAnos}</select>
      </div>
      <div class="form-group" style="grid-column:1/-1">
        <label class="form-label">Fator de conversão (TON → m³) *</label>
        <input type="number" id="fc-fator" step="0.0001" min="0.0001"
          value="${fator?.fator_conversao??''}" placeholder="ex: 1.4200" />
      </div>
      <div class="form-group" style="grid-column:1/-1">
        <label class="form-label">Observações</label>
        <textarea id="fc-obs" rows="2" style="resize:vertical">${esc(fator?.observacoes||'')}</textarea>
      </div>
    </div>
    <div style="display:flex;gap:8px;justify-content:flex-end;margin-top:14px">
      <button class="btn" onclick="closeModal()">Cancelar</button>
      <button class="btn btn-primary" id="btn-salvar-fc">Salvar</button>
    </div>`, { width: '480px' });

  document.getElementById('btn-salvar-fc').onclick = async () => {
    const jurId  = fator
      ? fator.contrato_jur_id
      : parseInt(document.getElementById('fc-jur').value);
    const matId  = fator
      ? fator.material_venda_id
      : document.getElementById('fc-mat').value;
    const mes    = parseInt(document.getElementById('fc-mes').value);
    const ano    = parseInt(document.getElementById('fc-ano').value);
    const fatorV = parseFloat(document.getElementById('fc-fator').value);
    const obs    = document.getElementById('fc-obs').value.trim();

    if (!jurId)              { toast('Selecione o contrato JUR.', 'error'); return; }
    if (!matId)              { toast('Selecione o material.', 'error'); return; }
    if (!fatorV || fatorV <= 0) { toast('Informe um fator de conversão válido.', 'error'); return; }

    const body = {
      contrato_jur_id:  jurId,
      material_venda_id: matId,
      mes, ano,
      fator_conversao: fatorV,
    };
    if (obs) body.observacoes = obs;

    try {
      if (fator) await api.fatoresConversao.atualizar(fator.id, body);
      else       await api.fatoresConversao.criar(body);
      closeModal();
      toast('Fator salvo.');
      await carregar();
    } catch (e) { toast(e.message, 'error'); }
  };
}

window._editFC = async (id) => {
  try {
    const data  = await api.fatoresConversao.listar();
    const fator = data.find(f => f.id === id);
    if (fator) abrirForm(fator);
  } catch (e) { toast(e.message, 'error'); }
};

window._delFC = async (id, jur, mes, ano) => {
  if (!confirm(`Excluir fator do JUR "${jur}" em ${MESES[mes]}/${ano}?`)) return;
  try {
    await api.fatoresConversao.excluir(id);
    toast('Fator excluído.');
    await carregar();
  } catch (e) { toast(e.message, 'error'); }
};
