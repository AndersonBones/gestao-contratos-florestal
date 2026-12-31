import { showModal, closeModal, toast } from '../app.js';
import { esc } from '../lib/formatar.js';

export async function renderComprovantesRecebimento() {
  const root = document.getElementById('screen-root');
  root.innerHTML = `
    <div class="topbar">
      <h2>Comprovantes de Recebimento</h2>
      <button class="btn btn-primary" id="btn-novo-ticket">+ Novo Modelo de Ticket</button>
    </div>
    <div class="content" style="overflow-y:hidden;display:flex;flex-direction:column">
      <div class="card" style="display:flex;flex-direction:column;flex:1;min-height:0">
        <div id="lista-tickets" style="overflow-y:auto;flex:1">
          <div class="empty-state" style="padding-top:60px">
            Nenhum modelo de ticket cadastrado.
          </div>
        </div>
      </div>
    </div>`;

  document.getElementById('btn-novo-ticket').onclick = () => abrirForm();
}

function abrirForm() {
  showModal(`
    <h3 style="margin:0 0 16px;font-size:15px">Novo Modelo de Ticket</h3>
    <label for="tk-imagens" style="display:flex;align-items:center;gap:8px;cursor:pointer;
           border:1px dashed var(--border);border-radius:var(--radius);padding:12px 16px;
           font-size:12px;color:var(--text2);background:var(--bg2)">
      <span style="font-size:18px">📎</span>
      <span>Selecionar imagens (JPEG, JPG, PNG)</span>
      <input type="file" id="tk-imagens" multiple accept=".jpeg,.jpg,.png"
        style="display:none" onchange="window._tkAtualizarPreview()" />
    </label>
    <div id="tk-preview" style="display:flex;flex-wrap:wrap;gap:6px;margin-top:8px"></div>
    <div style="display:flex;gap:8px;justify-content:flex-end;margin-top:16px">
      <button class="btn" onclick="closeModal()">Cancelar</button>
      <button class="btn btn-primary" id="btn-salvar-ticket">Salvar</button>
    </div>`, { width: '420px' });

  window._tkAtualizarPreview = () => {
    const files   = document.getElementById('tk-imagens').files;
    const preview = document.getElementById('tk-preview');
    if (!preview) return;
    preview.innerHTML = [...files].map(f =>
      `<span style="display:inline-flex;align-items:center;gap:4px;padding:3px 8px;
              font-size:11px;background:var(--bg);border:1px solid var(--border);
              border-radius:var(--radius);color:var(--text2)">
        🖼 ${esc(f.name)}
      </span>`
    ).join('');
  };

  document.getElementById('btn-salvar-ticket').onclick = () => {
    const files = document.getElementById('tk-imagens').files;
    if (!files.length) { toast('Selecione ao menos uma imagem.', 'error'); return; }
    closeModal();
    toast(`${files.length} comprovante(s) anexado(s).`);
  };
}
