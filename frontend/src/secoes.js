// Seção do menu de cada rota, espelhando o mesmo mapeamento aplicado no
// backend (ver core/urls_*.py::secoes_urlpatterns). null = fora do controle
// de acesso por seção (ex.: telas de "Gestão", que ficam sempre acessíveis
// pra qualquer usuário logado, independente do PerfilUsuario).
export const SECAO_DA_ROTA = {
  // Cadastros
  filiais: 'cadastros',
  fornecedores: 'cadastros',
  contratos: 'cadastros',
  clientes: 'cadastros',
  materiais: 'cadastros',
  'fatores-conversao-florestal': 'cadastros',
  'tabela-frete': 'cadastros',   // OR com planejamento no backend; front só usa pra decidir exibir a rota
  'contas-contabeis': 'cadastros',
  'prestacao-servico': 'cadastros',

  // Planejamento
  projecoes: 'planejamento',

  // Dados
  'atualizacao-bases': 'dados',
  kob1: 'dados',
  zcp015: 'dados',
  zsd033n: 'dados',
  fbl1n: 'dados',
  zmm172: 'dados',
  sgf: 'dados',
  'medicao-clientes': 'dados',

  // Administração
  usuarios: 'administracao',

  // Gestão — fora do controle por seção (decisão de produto)
  'gestao-contratos': null,
  analises: null,
  'operacao-colheita': null,
};

export function secaoDaRota(rota) {
  return SECAO_DA_ROTA[rota] ?? null;
}
