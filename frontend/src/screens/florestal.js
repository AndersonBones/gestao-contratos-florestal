import { api }  from '../api.js';
import { toast, showModal, closeModal, debounce } from '../app.js';
import { esc, fmtNum, fmtData } from '../lib/formatar.js';
import { soFornecedores } from '../lib/parceiros.js';

export async function renderFlorestal() {
  const root = document.getElementById('screen-root');
  root.innerHTML = `
    <div class="topbar">
      <h2>Contratos Florestal</h2>
      <button class="btn btn-primary" id="btn-novo-fl">+ Novo contrato</button>
    </div>
    <div class="content">
      <div style="display:flex;gap:8px;margin-bottom:12px;align-items:center;flex-wrap:wrap">
        <div style="position:relative;flex:1;min-width:200px">
          <input type="text" id="busca-fl" placeholder="Buscar por JUR, contrato, fornecedor, fazenda..."
            style="width:100%;padding-left:28px;height:30px;font-size:12px"
            oninput="window._carregarFlorestalDebounced()" />
          <span style="position:absolute;left:8px;top:50%;transform:translateY(-50%);color:var(--text3)">⌕</span>
        </div>
        <div id="jur-chips-fl" style="display:flex;gap:4px;flex-wrap:wrap"></div>
        <span id="fl-count" style="font-size:11px;color:var(--text3);margin-left:auto"></span>
      </div>
      <div id="lista-fl"><div class="loading">Carregando...</div></div>
    </div>`;

  document.getElementById('btn-novo-fl').onclick = () => abrirForm(null);
  window._carregarFlorestal = carregar;
  window._carregarFlorestalDebounced = debounce(carregar, 300);
  window._jurAtivoFl = null;
  window._setJurFl   = setJurFl;
  await carregar();
}

async function carregar() {
  const busca = document.getElementById('busca-fl')?.value || '';
  const el    = document.getElementById('lista-fl');
  if (!el) return;
  try {
    const [contratos, fornecedores] = await Promise.all([
      api.florestal.listar(busca ? { busca } : {}),
      window._app.fornecedoresCache?.length ? Promise.resolve(window._app.fornecedoresCache)
                                             : api.fornecedores.listar(),
    ]);
    window._app.fornecedoresCache = fornecedores;
    const fornMap = Object.fromEntries(fornecedores.map(f => [f.id, f]));

    if (!contratos.length) {
      el.innerHTML = '<div class="empty-state">Nenhum contrato florestal cadastrado.</div>';
      return;
    }

    // Chips JUR
    const jurs    = [...new Set(contratos.map(c => c.numero_jur).filter(Boolean))].sort();
    const chipsEl = document.getElementById('jur-chips-fl');
    if (chipsEl) {
      chipsEl.innerHTML = jurs.map(j => `
        <span class="jur-chip-fl" data-jur="${esc(j)}" onclick="window._setJurFl('${esc(j)}')"
          style="padding:2px 10px;border-radius:12px;font-size:11px;font-weight:500;cursor:pointer;
                 background:var(--green-light);color:var(--badge-green-text);border:0.5px solid var(--green)">
          ${esc(j)}
        </span>`).join('');
    }

    const countEl = document.getElementById('fl-count');
    if (countEl) countEl.textContent = contratos.length + ' contrato(s)';

    el.innerHTML = contratos.map(c => {
      const forn    = fornMap[c.fornecedor_id];
      const pct     = c.volume_contratado > 0 ? 0 : 0; // saldo calculado na view de detalhe
      const search  = [c.numero_jur||'', c.numero_contrato||'', forn?.nome||'', c.fazenda||''].join(' ').toLowerCase();
      return `
      <div class="card fl-card" style="margin-bottom:8px" data-search="${esc(search)}" data-jur="${esc(c.numero_jur||'')}">
        <div style="display:flex;align-items:flex-start;justify-content:space-between;gap:10px">
          <div style="flex:1">
            <div style="display:flex;align-items:center;gap:6px;margin-bottom:4px">
              ${c.numero_jur ? `<span class="badge badge-green" style="font-size:11px">${esc(c.numero_jur)}</span>` : ''}
              <span style="font-weight:500;font-size:13px">${esc(c.numero_contrato)}</span>
            </div>
            <div style="font-size:12px;color:var(--text2)">
              ${esc(forn?.nome || '—')}
              ${c.fazenda ? ` · <span style="color:var(--text3)">${esc(c.fazenda)}</span>` : ''}
            </div>
            <div style="font-size:11px;color:var(--text3);margin-top:3px">
              ${c.material_descricao || c.material_codigo || ''}
              · Volume contratado: <strong>${fmtNum(c.volume_contratado)} m³</strong>
              · ${fmtData(c.data_inicio)} – ${fmtData(c.data_fim)}
            </div>
          </div>
          <div style="display:flex;gap:6px;flex-shrink:0">
            <button class="btn btn-sm btn-primary" onclick="window._saldoFl(${c.id})">Ver saldo</button>
            <button class="btn btn-sm" onclick="window._editFl(${c.id})">Editar</button>
            <button class="btn btn-sm" style="color:var(--red)" onclick="window._delFl(${c.id},'${esc(c.numero_contrato)}')">Excluir</button>
          </div>
        </div>
      </div>`;
    }).join('');

    // reaplicar filtro JUR
    if (window._jurAtivoFl) setJurFl(window._jurAtivoFl, true);

  } catch (e) { el.innerHTML = `<div class="empty-state text-muted">${e.message}</div>`; }
}

function setJurFl(jur, silent) {
  if (!silent) window._jurAtivoFl = window._jurAtivoFl === jur ? null : jur;
  document.querySelectorAll('.jur-chip-fl').forEach(ch => {
    const ativo = ch.dataset.jur === window._jurAtivoFl;
    ch.style.background  = ativo ? 'var(--green)' : 'var(--green-light)';
    ch.style.color       = ativo ? '#fff'          : 'var(--badge-green-text)';
  });
  document.querySelectorAll('.fl-card').forEach(card => {
    const matchJ = !window._jurAtivoFl || card.dataset.jur === window._jurAtivoFl;
    const busca  = document.getElementById('busca-fl')?.value.toLowerCase() || '';
    const matchB = !busca || (card.dataset.search||'').includes(busca);
    card.style.display = matchJ && matchB ? '' : 'none';
  });
}

// ── Saldo ─────────────────────────────────────────────────────────────────────
window._saldoFl = async (id) => {
  showModal('<div class="loading">Carregando saldo...</div>', { width: '600px' });
  try {
    const s = await api.florestal.saldo(id);
    const pct = s.pct_realizado;
    const barW = Math.min(pct, 100);
    const barColor = pct >= 90 ? 'var(--red)' : pct >= 60 ? 'var(--amber)' : 'var(--green)';

    document.getElementById('modal-box').innerHTML = `
      <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:16px">
        <div>
          <div style="display:flex;gap:6px;align-items:center">
            <span class="badge badge-green">${esc(s.numero_jur)}</span>
            <span style="font-weight:500;font-size:14px">${esc(s.numero_contrato)}</span>
          </div>
          <div style="font-size:12px;color:var(--text2);margin-top:3px">
            ${esc(s.fornecedor_nome)} ${s.fazenda ? '· '+esc(s.fazenda) : ''}
          </div>
          <div style="font-size:11px;color:var(--text3)">${esc(s.material_descricao||'')} · ${fmtData(s.data_inicio)} – ${fmtData(s.data_fim)}</div>
        </div>
        <button class="btn btn-sm" onclick="closeModal()">Fechar</button>
      </div>

      <div class="metric-row" style="grid-template-columns:repeat(4,1fr);margin-bottom:14px">
        <div class="metric">
          <div class="metric-label">Contratado</div>
          <div class="metric-value">${fmtNum(s.volume_contratado)}</div>
          <div class="metric-sub">m³</div>
        </div>
        <div class="metric">
          <div class="metric-label">Saído (ZSD033N)</div>
          <div class="metric-value" style="color:var(--blue)">${fmtNum(s.volume_saido)}</div>
          <div class="metric-sub">${pct.toFixed(1)}% do contrato</div>
        </div>
        <div class="metric">
          <div class="metric-label">Recebido (ZCP015)</div>
          <div class="metric-value" style="color:var(--green)">${fmtNum(s.volume_recebido)}</div>
          <div class="metric-sub">FS Indústria</div>
        </div>
        <div class="metric">
          <div class="metric-label">Saldo contrato</div>
          <div class="metric-value" style="color:${s.saldo < 0 ? 'var(--red)' : 'var(--text)'}">${fmtNum(s.saldo)}</div>
          <div class="metric-sub ${s.divergencia !== 0 ? 'text-muted' : ''}">
            ${s.divergencia !== 0 ? `Divergência: ${fmtNum(Math.abs(s.divergencia))} m³` : 'Sem divergência'}
          </div>
        </div>
      </div>

      <div style="height:6px;background:var(--bg2);border-radius:3px;margin-bottom:14px;overflow:hidden">
        <div style="height:100%;width:${barW}%;background:${barColor};border-radius:3px;transition:width .4s"></div>
      </div>

      ${s.destinos?.length ? `
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px">
        <div>
          <div style="font-size:11px;font-weight:600;color:var(--text3);text-transform:uppercase;letter-spacing:.06em;margin-bottom:6px">Destinos (ZSD033N)</div>
          <table>
            <thead><tr><th>BP</th><th>Destino</th><th style="text-align:right">Volume</th></tr></thead>
            <tbody>
              ${s.destinos.map(d => `<tr>
                <td style="font-family:var(--font-mono);font-size:11px">${esc(d.bp_cliente)}</td>
                <td>${esc(d.nome_cliente)}</td>
                <td style="text-align:right">${fmtNum(d.volume)} m³</td>
              </tr>`).join('')}
            </tbody>
          </table>
        </div>
        ${s.entrada_por_filial?.length ? `
        <div>
          <div style="font-size:11px;font-weight:600;color:var(--text3);text-transform:uppercase;letter-spacing:.06em;margin-bottom:6px">Entrada por filial (ZCP015)</div>
          <table>
            <thead><tr><th>Filial</th><th style="text-align:right">Volume</th></tr></thead>
            <tbody>
              ${s.entrada_por_filial.map(f => `<tr>
                <td><span class="badge badge-blue">${esc(f.filial||'—')}</span></td>
                <td style="text-align:right">${fmtNum(f.volume)} m³</td>
              </tr>`).join('')}
            </tbody>
          </table>
        </div>` : ''}
      </div>` : '<div class="empty-state text-muted" style="padding:16px">Nenhum romaneio importado para este contrato ainda.</div>'}`;
  } catch (e) {
    document.getElementById('modal-box').innerHTML = `<div class="empty-state text-muted">${e.message}</div>`;
  }
};

// ── CRUD ──────────────────────────────────────────────────────────────────────
function abrirForm(c) {
  const forns = window._app.fornecedoresCache || [];
  showModal(`
    <h3 style="margin:0 0 14px;font-size:15px">${c ? 'Editar' : 'Novo'} contrato florestal</h3>
    <div class="form-grid">
      <div class="form-group">
        <label class="form-label">Nº JUR *</label>
        <input type="text" id="fl-jur" value="${esc(c?.numero_jur||'')}" placeholder="ex: N0327" />
      </div>
      <div class="form-group">
        <label class="form-label">Nº Contrato *</label>
        <input type="text" id="fl-num" value="${esc(c?.numero_contrato||'')}" placeholder="ex: 60000123" />
      </div>
      <div class="form-group">
        <label class="form-label">Fornecedor / Proprietário *</label>
        <select id="fl-forn">
          <option value="">Selecione...</option>
          ${soFornecedores(forns, c?.fornecedor_id).map(f=>`<option value="${f.id}" ${f.id===c?.fornecedor_id?'selected':''}>${esc(f.nome)}</option>`).join('')}
        </select>
      </div>
      <div class="form-group">
        <label class="form-label">Fazenda</label>
        <input type="text" id="fl-faz" value="${esc(c?.fazenda||'')}" placeholder="Nome da fazenda" />
      </div>
      <div class="form-group">
        <label class="form-label">Cód. material</label>
        <input type="text" id="fl-mat-cod" value="${esc(c?.material_codigo||'')}" placeholder="ex: 200004" />
      </div>
      <div class="form-group">
        <label class="form-label">Descrição material</label>
        <input type="text" id="fl-mat-desc" value="${esc(c?.material_descricao||'')}" />
      </div>
      <div class="form-group">
        <label class="form-label">Volume contratado (m³) *</label>
        <input type="number" id="fl-vol" value="${c?.volume_contratado||''}" step="0.001" />
      </div>
      <div class="form-group">
        <label class="form-label">Data início *</label>
        <input type="date" id="fl-ini" value="${c?.data_inicio||''}" />
      </div>
      <div class="form-group">
        <label class="form-label">Data fim *</label>
        <input type="date" id="fl-fim" value="${c?.data_fim||''}" />
      </div>
      <div class="form-group full">
        <label class="form-label">Observações</label>
        <textarea id="fl-obs" rows="2">${esc(c?.observacoes||'')}</textarea>
      </div>
    </div>
    <div style="display:flex;gap:8px;justify-content:flex-end;margin-top:14px">
      <button class="btn" onclick="closeModal()">Cancelar</button>
      <button class="btn btn-primary" id="btn-salvar-fl">Salvar</button>
    </div>`, { width: '600px' });

  document.getElementById('btn-salvar-fl').onclick = async () => {
    const jur  = document.getElementById('fl-jur').value.trim().toUpperCase();
    const num  = document.getElementById('fl-num').value.trim();
    const fid  = parseInt(document.getElementById('fl-forn').value);
    const vol  = parseFloat(document.getElementById('fl-vol').value);
    const ini  = document.getElementById('fl-ini').value;
    const fim  = document.getElementById('fl-fim').value;
    if (!jur || !num || !fid || isNaN(vol) || !ini || !fim) {
      toast('Preencha os campos obrigatórios.', 'error'); return;
    }
    const body = {
      numero_jur: jur, numero_contrato: num, fornecedor_id: fid,
      fazenda:      document.getElementById('fl-faz').value.trim() || null,
      material_codigo:    document.getElementById('fl-mat-cod').value.trim() || null,
      material_descricao: document.getElementById('fl-mat-desc').value.trim() || null,
      volume_contratado: vol,
      data_inicio: ini, data_fim: fim,
      observacoes: document.getElementById('fl-obs').value.trim() || null,
    };
    try {
      if (c) await api.florestal.atualizar(c.id, body);
      else   await api.florestal.criar(body);
      closeModal(); toast('Contrato salvo.'); await carregar();
    } catch (e) { toast(e.message, 'error'); }
  };
}

window._editFl = async (id) => { const c = await api.florestal.detalhe(id); abrirForm(c); };
window._delFl  = async (id, num) => {
  if (!confirm(`Excluir contrato ${num}?`)) return;
  try { await api.florestal.excluir(id); toast('Contrato excluído.'); await carregar(); }
  catch (e) { toast(e.message, 'error'); }
};
