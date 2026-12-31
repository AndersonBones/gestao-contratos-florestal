import { api }                      from '../api.js';
import { toast, showModal, closeModal } from '../app.js';
import { esc, fmtData } from '../lib/formatar.js';

const _filialLabel = (cod) => {
  const f = (window._app?.filiaisCache||[]).find(x=>x.codigo===String(cod));
  return f ? `${f.sigla} – ${f.nome}` : String(cod);
};
const MODS    = [
  { key: 'REVERSA',     label: 'Frete Reversa'  },
  { key: 'BIO_PIRANHA', label: 'Bio de Piranha' },
  { key: 'DEDICADO',    label: 'Dedicado'        },
];

let _tfDados = [];

export async function renderTabelaFrete() {
  const root = document.getElementById('screen-root');
  root.innerHTML = `
    <div class="topbar">
      <h2>Tabela de Frete</h2>
      <div style="display:flex;gap:8px">
        <button class="btn" id="btn-zles018-tf" title="Atualiza os preços pela ZLES018 do SAP, com prévia antes de gravar">Importar ZLES018</button>
        <input type="file" id="arq-zles018-tf" accept=".xlsx,.xls" style="display:none" />
        <button class="btn btn-primary" id="btn-novo-tf">+ Novo Contrato</button>
      </div>
    </div>
    <div class="content" style="overflow-y:hidden;display:flex;flex-direction:column">
      <div class="filter-bar" data-readonly-ok>
        <input type="text" id="busca-tf" placeholder="Buscar por fornecedor, JUR, fazenda, filial ou modalidade..." />
      </div>
      <div class="card" style="display:flex;flex-direction:column;flex:1;min-height:0">
        <div id="lista-tf" style="overflow-y:auto;flex:1"><div class="loading">Carregando...</div></div>
      </div>
    </div>`;

  document.getElementById('btn-novo-tf').onclick = () => abrirForm();
  const arq = document.getElementById('arq-zles018-tf');
  document.getElementById('btn-zles018-tf').onclick = () => { arq.value = ''; arq.click(); };
  arq.onchange = () => { if (arq.files[0]) previaZles018(arq.files[0]); };
  document.getElementById('busca-tf').oninput    = () => renderizar();
  await carregar();
}

async function carregar() {
  const el = document.getElementById('lista-tf');
  if (!el) return;
  try {
    _tfDados = await api.tarifaFrete.listar();
    renderizar();
  } catch (e) {
    el.innerHTML = `<div class="empty-state error">${e.message}</div>`;
  }
}

function renderizar() {
  const el    = document.getElementById('lista-tf');
  if (!el) return;
  const busca = (document.getElementById('busca-tf')?.value || '').trim().toLowerCase();

  if (!_tfDados.length) {
    el.innerHTML = `<div class="empty-state">Nenhuma tarifa cadastrada.
      <br><button class="btn btn-primary" style="margin-top:10px"
        onclick="document.getElementById('btn-novo-tf').click()">+ Novo Contrato</button>
    </div>`;
    return;
  }

  const data = !busca ? _tfDados : _tfDados.filter(r => [
    r.fornecedor_nome, r.numero_contrato, r.numero_jur, r.fazenda, _filialLabel(r.filial), r.modalidade_label,
  ].some(v => (v || '').toString().toLowerCase().includes(busca)));

  if (!data.length) {
    el.innerHTML = `<div class="empty-state">Nenhuma tarifa encontrada para "${busca}".</div>`;
    return;
  }

  el.innerHTML = `
    <table class="data-table">
      <thead>
        <tr>
          <th>Fornecedor</th>
          <th>Contrato SAP</th>
          <th>N° JUR</th>
          <th>Fazenda</th>
          <th>Filial</th>
          <th>Modalidade</th>
          <th style="text-align:right">Preço (R$/m³)</th>
          <th>Vigência</th>
          <th></th>
        </tr>
      </thead>
      <tbody>
        ${data.map(r => `
          <tr>
            <td>${r.fornecedor_nome}</td>
            <td style="font-family:var(--font-mono);font-size:12px">${r.numero_contrato || '—'}</td>
            <td>${r.numero_jur || '—'}</td>
            <td>${r.fazenda || '—'}</td>
            <td>${_filialLabel(r.filial)}</td>
            <td>${r.modalidade_label}</td>
            <td style="text-align:right">${r.preco.toLocaleString('pt-BR', { minimumFractionDigits:2 })}</td>
            <td style="white-space:nowrap">${fmtData(r.data_inicio)} → ${fmtData(r.data_fim)}</td>
            <td style="white-space:nowrap">
              <button class="btn btn-sm" onclick="window._tfEdit(${r.id})">Editar</button>
              <button class="btn btn-sm btn-danger" style="margin-left:4px" onclick="window._tfDel(${r.id})">Excluir</button>
            </td>
          </tr>`).join('')}
      </tbody>
    </table>`;
}

// ── Importar ZLES018 (core/services/zles018.py) ─────────────────────────────
// Prévia primeiro (não grava); "Aplicar" manda o mesmo arquivo de novo e o
// servidor refaz o plano no banco de rede antes de gravar.
const _ACAO_ZLES = {
  criar:          'Criar',
  atualizar:      'Trocar o preço',
  fechar_e_criar: 'Novo preço a partir de',
  estender:       'Estender a vigência',
};
const _modLabel = (k) => (MODS.find(m => m.key === k) || {}).label || k;
const _preco = (v) => v == null ? '—' : Number(v).toLocaleString('pt-BR', { minimumFractionDigits: 2, maximumFractionDigits: 2 });

function _linhaZles(a) {
  const estende = a.fim_atual && a.fim_atual !== a.fim && a.acao !== 'fechar_e_criar'
    ? ` <span style="color:var(--text3)">(era até ${fmtData(a.fim_atual)})</span>` : '';
  const quando = a.acao === 'fechar_e_criar'
    ? `${fmtData(a.inicio)} → ${fmtData(a.fim)} (atual vai até ${fmtData(a.fecha_em)})`
    : `${fmtData(a.inicio)} → ${fmtData(a.fim)}${estende}`;
  const transp = a.transportadoras > 1
    ? `<div style="font-size:11px;color:var(--text3)">média de ${a.transportadoras} transportadoras: ${a.precos_transportadoras.map(_preco).join(' · ')}</div>`
    : '';
  return `<tr>
    <td>${esc(_ACAO_ZLES[a.acao] || a.acao)}</td>
    <td>${esc(a.fornecedor)}</td>
    <td style="font-family:var(--font-mono);font-size:12px">${esc(a.numero_contrato)}<br><span style="color:var(--text3)">${esc(a.numero_pedido)}</span></td>
    <td>${esc(_filialLabel(a.filial))}</td>
    <td>${esc(_modLabel(a.modalidade))}</td>
    <td style="text-align:right;white-space:nowrap">${_preco(a.preco_atual)} → <strong>${_preco(a.preco_novo)}</strong>${transp}</td>
    <td style="white-space:nowrap">${quando}</td>
  </tr>`;
}

async function previaZles018(arquivo) {
  const btn = document.getElementById('btn-zles018-tf');
  btn.disabled = true; btn.textContent = 'Lendo...';
  let p;
  try {
    p = await api.tarifaFrete.previaZles018(arquivo);
  } catch (e) {
    toast('ZLES018: ' + e.message, 'error');
    return;
  } finally {
    btn.disabled = false; btn.textContent = 'Importar ZLES018';
  }
  const muda = p.acoes.filter(a => a.acao !== 'igual');
  const r = p.resumo;
  const ign = p.ignorados.map(i => `<li>${esc(i.motivo)}: <strong>${i.pedidos}</strong> pedido(s)
      <span style="color:var(--text3);font-size:11px">${i.exemplos.map(esc).join(', ')}${i.pedidos > i.exemplos.length ? '…' : ''}</span></li>`).join('');
  showModal(`
    <div class="modal-header"><h3>Importar ZLES018: prévia</h3></div>
    <div class="modal-body" style="display:flex;flex-direction:column;gap:12px;max-height:70vh;overflow-y:auto">
      <div>${r.linhas} linhas lidas. <strong>${r.criar}</strong> tarifa(s) a criar,
        <strong>${r.atualizar}</strong> com preço novo, <strong>${r.estender}</strong> com a vigência estendida,
        ${r.iguais} já com o preço e a vigência da planilha.
        Preço por modalidade = média das transportadoras, na unidade do contrato.</div>
      ${muda.length ? `<table class="data-table">
        <thead><tr><th>O que muda</th><th>Fornecedor</th><th>Contrato / pedido</th><th>Filial</th>
          <th>Modalidade</th><th style="text-align:right">Preço atual → novo</th><th>Vigência</th></tr></thead>
        <tbody>${muda.map(_linhaZles).join('')}</tbody>
      </table>` : '<div class="empty-state">Nada a mudar: a Tabela de Frete já está com os preços da planilha.</div>'}
      ${ign ? `<details><summary>Fora da importação</summary><ul style="margin:8px 0 0 18px">${ign}</ul></details>` : ''}
    </div>
    <div class="modal-footer">
      <button class="btn" onclick="closeModal()">Cancelar</button>
      ${muda.length ? '<button class="btn btn-primary" id="zles-aplicar">Aplicar</button>' : ''}
    </div>`,
    { width: '1100px' }
  );
  const aplicar = document.getElementById('zles-aplicar');
  if (!aplicar) return;
  aplicar.onclick = async () => {
    aplicar.disabled = true; aplicar.textContent = 'Gravando...';
    try {
      const g = await api.tarifaFrete.importarZles018(arquivo);
      closeModal();
      toast(`ZLES018: ${g.resumo.criar} tarifa(s) criada(s), ${g.resumo.atualizar} com preço novo, ${g.resumo.estender} estendida(s).`, 'success');
      await carregar();
    } catch (e) {
      toast('ZLES018: ' + e.message, 'error');
      aplicar.disabled = false; aplicar.textContent = 'Aplicar';
    }
  };
}

async function abrirForm() {
  // Carrega contratos FOB e fornecedores em paralelo
  let contratos = [];
  try {
    const todos = await api.contratos.listar();
    contratos = todos.filter(c => c.modalidade_transporte === 'FOB');
  } catch (e) {
    toast('Erro ao carregar contratos: ' + e.message, 'error');
    return;
  }

  if (!contratos.length) {
    toast('Nenhum contrato FOB cadastrado.', 'error');
    return;
  }

  showModal(`
    <div class="modal-header"><h3>Nova Tarifa de Frete</h3></div>
    <div class="modal-body" style="display:flex;flex-direction:column;gap:14px">

      <div class="form-group">
        <label class="form-label">Contrato (FOB) *</label>
        <div style="position:relative;margin-bottom:4px">
          <span style="position:absolute;left:8px;top:50%;transform:translateY(-50%);color:var(--text3);pointer-events:none">⌕</span>
          <input type="text" id="tf-busca-contrato"
            placeholder="Buscar por fornecedor, JUR, SAP ou material..."
            style="width:100%;padding-left:26px;height:28px;font-size:12px;box-sizing:border-box"
            oninput="window._tfFiltrarContratos()" />
        </div>
        <select id="tf-contrato" style="width:100%;height:140px" size="6">
          <option value="">— Selecione um contrato —</option>
          ${contratos.map(c => {
            const search = [c.numero_contrato, c.numero_jur, c.fornecedor_nome,
                            c.material_descricao, c.material_codigo, c.fazenda]
              .filter(Boolean).join(' ').toLowerCase();
            return `<option value="${c.id}"
              data-search="${esc(search)}"
              data-pedidos='${JSON.stringify((c.pedidos||[]).map(p=>p.filial))}'>
              ${labelContrato(c)}${c.material_descricao ? ' · ' + c.material_descricao : ''}${c.numero_contrato ? ' · ' + c.numero_contrato : ''}
            </option>`;
          }).join('')}
        </select>
      </div>

      <div class="form-group">
        <label class="form-label">Filial destino *</label>
        <select id="tf-filial" style="width:100%" disabled>
          <option value="">Selecione o contrato primeiro...</option>
        </select>
      </div>

      <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px">
        <div class="form-group">
          <label class="form-label">Data início *</label>
          <input type="date" id="tf-inicio" style="width:100%" />
        </div>
        <div class="form-group">
          <label class="form-label">Data fim *</label>
          <input type="date" id="tf-fim" style="width:100%" />
        </div>
      </div>

      <div class="form-group">
        <label class="form-label">Modalidades *</label>
        <div style="background:var(--bg2);border-radius:var(--radius);padding:10px 12px;display:flex;flex-direction:column;gap:8px">
          ${MODS.map(m => `
            <div style="display:flex;align-items:center;gap:10px">
              <label class="checkbox-row" style="min-width:130px">
                <input type="checkbox" id="tf-chk-${m.key}" onchange="window._tfChkChange('${m.key}',this.checked)" />
                ${m.label}
              </label>
              <div id="tf-preco-wrap-${m.key}" style="display:none;align-items:center;gap:4px">
                <input type="number" id="tf-preco-${m.key}" step="0.01" min="0" placeholder="0,00"
                  style="width:96px;height:28px;font-size:13px" />
                <span style="font-size:11px;color:var(--text2)">R$/m³</span>
              </div>
            </div>`).join('')}
        </div>
      </div>

    </div>
    <div class="modal-footer">
      <button class="btn" onclick="closeModal()">Cancelar</button>
      <button class="btn btn-primary" id="tf-salvar">Salvar</button>
    </div>`,
    { width: '520px' }
  );

  // Filtro de busca do contrato
  window._tfFiltrarContratos = () => {
    const q   = (document.getElementById('tf-busca-contrato')?.value || '').toLowerCase();
    const sel = document.getElementById('tf-contrato');
    if (!sel) return;
    Array.from(sel.options).forEach(opt => {
      if (!opt.value) return; // manter placeholder
      opt.hidden = q ? !(opt.dataset.search || '').includes(q) : false;
    });
    // Reset seleção se a opção atual ficou oculta
    if (sel.selectedOptions[0]?.hidden) sel.value = '';
  };

  // Popula filiais quando contrato muda
  const selContrato = document.getElementById('tf-contrato');
  const selFilial   = document.getElementById('tf-filial');
  selContrato.onchange = () => {
    const opt = selContrato.selectedOptions[0];
    selFilial.innerHTML = '<option value="">Selecione a filial...</option>';
    selFilial.disabled  = true;
    if (!opt?.value) return;
    const pedidos = JSON.parse(opt.dataset.pedidos || '[]');
    const unicas  = [...new Set(pedidos)].sort();
    if (!unicas.length) {
      selFilial.innerHTML = '<option value="">Nenhum pedido vinculado</option>';
      return;
    }
    unicas.forEach(f => {
      const o = document.createElement('option');
      o.value       = f;
      o.textContent = _filialLabel(f);
      selFilial.appendChild(o);
    });
    selFilial.disabled = false;
  };

  // Toggle campo de preço ao marcar modalidade
  window._tfChkChange = (key, checked) => {
    const wrap = document.getElementById(`tf-preco-wrap-${key}`);
    wrap.style.display = checked ? 'flex' : 'none';
    if (!checked) document.getElementById(`tf-preco-${key}`).value = '';
  };

  document.getElementById('tf-salvar').onclick = async () => {
    const contrato_id  = parseInt(selContrato.value);
    const filial       = selFilial.value;
    const data_inicio  = document.getElementById('tf-inicio').value;
    const data_fim     = document.getElementById('tf-fim').value;

    if (!contrato_id || !filial || !data_inicio || !data_fim) {
      toast('Preencha contrato, filial e período.', 'error');
      return;
    }
    if (data_fim < data_inicio) {
      toast('Data fim deve ser posterior à data início.', 'error');
      return;
    }

    const selecionadas = MODS.filter(m => document.getElementById(`tf-chk-${m.key}`).checked);
    if (!selecionadas.length) {
      toast('Selecione ao menos uma modalidade.', 'error');
      return;
    }

    const registros = [];
    for (const m of selecionadas) {
      const preco = parseFloat(document.getElementById(`tf-preco-${m.key}`).value);
      if (!preco || preco <= 0) {
        toast(`Informe o preço para "${m.label}".`, 'error');
        return;
      }
      registros.push({ contrato_id, filial, modalidade: m.key, preco, data_inicio, data_fim });
    }

    const btn = document.getElementById('tf-salvar');
    btn.disabled = true;
    btn.textContent = 'Salvando...';
    try {
      for (const r of registros) await api.tarifaFrete.criar(r);
      closeModal();
      toast(`${registros.length} tarifa(s) salva(s) com sucesso.`);
      await carregar();
    } catch (e) {
      toast(e.message, 'error');
      btn.disabled    = false;
      btn.textContent = 'Salvar';
    }
  };

}

window._tfDel = async (id) => {
  if (!confirm('Excluir esta tarifa?')) return;
  try {
    await api.tarifaFrete.excluir(id);
    toast('Tarifa excluída.');
    await carregar();
  } catch (e) {
    toast(e.message, 'error');
  }
};

window._tfEdit = async (id) => {
  let todas;
  try { todas = await api.tarifaFrete.listar(); }
  catch (e) { toast('Erro ao carregar tarifas: ' + e.message, 'error'); return; }

  const r = todas.find(t => t.id === id);
  if (!r) { toast('Tarifa não encontrada.', 'error'); return; }

  showModal(`
    <div class="modal-header"><h3>Editar Tarifa de Frete</h3></div>
    <div class="modal-body" style="display:flex;flex-direction:column;gap:14px">

      <div style="background:var(--bg2);border-radius:var(--radius);padding:10px 12px;font-size:12px;color:var(--text2)">
        <div><strong>Fornecedor:</strong> ${r.fornecedor_nome}</div>
        <div><strong>Contrato:</strong> ${r.numero_jur ? 'JUR ' + r.numero_jur : r.numero_contrato || '—'}${r.fazenda ? ' — ' + r.fazenda : ''}</div>
        <div><strong>Filial:</strong> ${_filialLabel(r.filial)}</div>
        <div><strong>Modalidade:</strong> ${r.modalidade_label}</div>
      </div>

      <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px">
        <div class="form-group">
          <label class="form-label">Data início *</label>
          <input type="date" id="tfe-inicio" style="width:100%" value="${r.data_inicio}" />
        </div>
        <div class="form-group">
          <label class="form-label">Data fim *</label>
          <input type="date" id="tfe-fim" style="width:100%" value="${r.data_fim}" />
        </div>
      </div>

      <div class="form-group">
        <label class="form-label">Preço (R$/m³) *</label>
        <input type="number" id="tfe-preco" step="0.01" min="0" style="width:100%"
          value="${r.preco}" />
      </div>

    </div>
    <div class="modal-footer">
      <button class="btn" onclick="closeModal()">Cancelar</button>
      <button class="btn btn-primary" id="tfe-salvar">Salvar</button>
    </div>`,
    { width: '460px' }
  );

  document.getElementById('tfe-salvar').onclick = async () => {
    const data_inicio = document.getElementById('tfe-inicio').value;
    const data_fim    = document.getElementById('tfe-fim').value;
    const preco       = parseFloat(document.getElementById('tfe-preco').value);

    if (!data_inicio || !data_fim || isNaN(preco) || preco <= 0) {
      toast('Preencha todos os campos.', 'error'); return;
    }
    if (data_fim < data_inicio) {
      toast('Data fim deve ser posterior à data início.', 'error'); return;
    }

    const btn = document.getElementById('tfe-salvar');
    btn.disabled = true; btn.textContent = 'Salvando...';
    try {
      await api.tarifaFrete.atualizar(id, { data_inicio, data_fim, preco });
      closeModal();
      toast('Tarifa atualizada.');
      await carregar();
    } catch (e) {
      toast(e.message, 'error');
      btn.disabled = false; btn.textContent = 'Salvar';
    }
  };
};

function labelContrato(c) {
  const jur     = c.numero_jur ? `JUR ${c.numero_jur}` : (c.numero_contrato || `#${c.id}`);
  const fazenda = c.fazenda || '';
  const forn    = c.fornecedor_nome || '';
  const base    = fazenda ? `${fazenda} – ${jur}` : jur;
  return forn ? `${base} – ${forn}` : base;
}
