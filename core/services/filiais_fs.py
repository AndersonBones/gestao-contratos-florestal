"""
Dados das filiais FS para a nota fiscal do fornecedor: nome e CNPJ do
destinatário.

O CNPJ de cada filial NÃO fica no cadastro de Filiais: as filiais FS já estão
no cadastro de Clientes como "FS IND. <sigla>" (FS IND. LRV, FS IND. SMT...),
com o CNPJ preenchido (importar_cnpj_clientes). A ligação é a sigla da filial
(Filial.sigla) — decisão do usuário, 16/11/2026: "com base no cadastro do
CNPJ das filiais FS". Filial sem cliente correspondente sai com CNPJ vazio, e
quem monta o e-mail avisa.
"""
import re

from core.models import Cliente, Filial

# "FS IND. LRV", "FS IND LRV", "fs ind. lrv"
_NOME_CLIENTE_FS = re.compile(r"^\s*FS\s+IND\.?\s+([A-Za-z]+)\s*$", re.IGNORECASE)


def formatar_cnpj(digitos):
    """14 dígitos → 00.000.000/0000-00; qualquer outra coisa volta como veio."""
    d = "".join(ch for ch in str(digitos or "") if ch.isdigit())
    if len(d) != 14:
        return str(digitos or "")
    return f"{d[:2]}.{d[2:5]}.{d[5:8]}/{d[8:12]}-{d[12:]}"


def dados_filiais():
    """{código da filial: {codigo, nome, sigla, cnpj}} — `cnpj` só com os
    dígitos, "" quando a filial não tem cliente "FS IND. <sigla>"."""
    cnpj_por_sigla = {}
    for nome, cnpj in Cliente.objects.exclude(cnpj_cpf="").values_list("nome", "cnpj_cpf"):
        m = _NOME_CLIENTE_FS.match(nome or "")
        if m:
            cnpj_por_sigla.setdefault(m.group(1).upper(), cnpj)
    return {f.codigo: {"codigo": f.codigo, "nome": f.nome, "sigla": f.sigla,
                       "cnpj": cnpj_por_sigla.get((f.sigla or "").upper(), "")}
            for f in Filial.objects.all()}
