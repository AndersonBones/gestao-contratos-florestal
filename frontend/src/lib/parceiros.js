// Parceiros de Negócio (cadastro "fornecedores"): o mesmo cadastro guarda
// fornecedor e transportadora (campo `tipo`).
//
// Os seletores de contrato (compra, venda, florestal, prestação de serviço)
// oferecem só FORNECEDOR. O parceiro já gravado no registro entra mesmo que
// tenha virado transportadora depois — senão a edição perderia o vínculo.

export function soFornecedores(lista, idAtual = null) {
  return (lista || []).filter(f => (f.tipo || 'FORNECEDOR') === 'FORNECEDOR' || f.id === idAtual);
}
