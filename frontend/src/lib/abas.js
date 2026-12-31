// Abas no topo das telas (Gestão de Contratos, Contratos, Operação de
// Colheita): o mesmo visual em todas. A tela monta os botões e chama
// estiloAba(ativa) no style de cada um.

/** style do botão de aba — sublinhado azul e negrito leve na ativa. */
export function estiloAba(ativa) {
  return `padding:8px 16px;background:none;border:none;border-bottom:2px solid ${ativa ? 'var(--blue)' : 'transparent'};`
    + `font-size:13px;font-weight:${ativa ? '500' : '400'};color:${ativa ? 'var(--text)' : 'var(--text2)'};cursor:pointer`;
}
