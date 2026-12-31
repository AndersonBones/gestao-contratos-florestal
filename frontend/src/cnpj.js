// CNPJ ou CPF nos cadastros (Fornecedores e Clientes): 14 dígitos é CNPJ,
// 11 é CPF. O backend guarda só os dígitos e é a fonte de verdade da
// validação (core/models.py::normalizar_cnpj_cpf); aqui é só formatação e
// aviso imediato.

export function fmtDoc(v) {
  const d = String(v ?? '').replace(/\D/g, '');
  if (d.length === 14) return `${d.slice(0, 2)}.${d.slice(2, 5)}.${d.slice(5, 8)}/${d.slice(8, 12)}-${d.slice(12)}`;
  if (d.length === 11) return `${d.slice(0, 3)}.${d.slice(3, 6)}.${d.slice(6, 9)}-${d.slice(9)}`;
  return d;
}

function dv(base, pesos) {
  const resto = [...base].reduce((s, n, i) => s + Number(n) * pesos[i], 0) % 11;
  return resto < 2 ? 0 : 11 - resto;
}

export function docValido(v) {
  const d = String(v ?? '').replace(/\D/g, '');
  if (![11, 14].includes(d.length) || /^(\d)\1+$/.test(d)) return false;
  if (d.length === 11) {
    return dv(d.slice(0, 9), [10, 9, 8, 7, 6, 5, 4, 3, 2]) === Number(d[9])
        && dv(d.slice(0, 10), [11, 10, 9, 8, 7, 6, 5, 4, 3, 2]) === Number(d[10]);
  }
  const p = [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2];
  return dv(d.slice(0, 12), p.slice(1)) === Number(d[12]) && dv(d.slice(0, 13), p) === Number(d[13]);
}

// Formata enquanto digita — até 11 dígitos como CPF (000.000.000-00), a
// partir do 12º como CNPJ (00.000.000/0000-00) — e marca o campo inválido ao sair.
export function mascaraDoc(input) {
  if (!input) return;
  input.addEventListener('input', () => {
    const d = input.value.replace(/\D/g, '').slice(0, 14);
    let s;
    if (d.length <= 11) {
      s = d.slice(0, 3);
      if (d.length > 3) s += '.' + d.slice(3, 6);
      if (d.length > 6) s += '.' + d.slice(6, 9);
      if (d.length > 9) s += '-' + d.slice(9);
    } else {
      s = `${d.slice(0, 2)}.${d.slice(2, 5)}.${d.slice(5, 8)}/${d.slice(8, 12)}`;
      if (d.length > 12) s += '-' + d.slice(12);
    }
    input.value = s;
    input.classList.remove('err');
  });
  input.addEventListener('blur', () => {
    const d = input.value.replace(/\D/g, '');
    input.classList.toggle('err', d.length > 0 && !docValido(d));
  });
}
