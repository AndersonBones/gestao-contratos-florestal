export async function renderGestaoOpVendasPainel() {
  const root = document.getElementById('screen-root');
  root.innerHTML = `
    <div class="topbar" style="flex-wrap:wrap;gap:8px;min-height:auto;padding:8px 20px">
      <h2>Gestão OP. de Vendas</h2>
    </div>
    <div style="flex:1;overflow:auto;min-height:0;padding:40px 20px">
      <div class="empty-state">
        <p style="font-size:13px;color:var(--text2)">Em desenvolvimento.</p>
      </div>
    </div>`;
}
