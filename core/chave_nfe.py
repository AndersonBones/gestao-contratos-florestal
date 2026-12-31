"""
Chave de acesso da NF-e (44 dígitos) — a mesma regra do Portal de Campo
(online/apontamento/chave_nfe.py).

Posições (Manual de Orientação do Contribuinte da NF-e):
  cUF(2) AAMM(4) CNPJ do emitente(14) modelo(2) série(3) nNF(9)
  tpEmis(1) cNF(8) cDV(1)

Dígito verificador: módulo 11, pesos 2..9 da direita para a esquerda; resto
0 ou 1 → DV 0.
"""
import re


def digito_verificador(base43):
    soma, peso = 0, 2
    for d in reversed(base43):
        soma += int(d) * peso
        peso = 2 if peso == 9 else peso + 1
    resto = soma % 11
    return 0 if resto < 2 else 11 - resto


def normalizar_chave(texto):
    """Os 44 dígitos da chave, ou "" quando não é uma chave de NF-e válida
    (tamanho, dígito verificador, mês de emissão ou modelo diferente de 55).
    Aceita espaços, pontos e o prefixo "NFe" do XML."""
    d = re.sub(r"\D", "", str(texto or ""))
    if len(d) != 44 or digito_verificador(d[:43]) != int(d[43]):
        return ""
    if not 1 <= int(d[4:6]) <= 12 or d[20:22] != "55":
        return ""
    return d


def numero_da_chave(chave):
    """Nº da nota como está na ZSD033N (sem zeros à esquerda)."""
    return str(int(chave[25:34]))


def cnpj_da_chave(chave):
    return chave[6:20]
