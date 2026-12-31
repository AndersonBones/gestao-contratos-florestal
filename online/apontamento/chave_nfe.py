"""
Chave de acesso da NF-e (o código de barras do DANFE, Code 128 de 44
dígitos).

Posições (Manual de Orientação do Contribuinte da NF-e):
  cUF(2) AAMM(4) CNPJ do emitente(14) modelo(2) série(3) nNF(9)
  tpEmis(1) cNF(8) cDV(1)

O dígito verificador é módulo 11 com pesos 2..9 da direita para a
esquerda; resto 0 ou 1 → DV 0.
"""
import re
from dataclasses import dataclass


class ChaveInvalida(ValueError):
    pass


@dataclass(frozen=True)
class ChaveNFe:
    chave: str
    uf: str
    ano: int
    mes: int
    cnpj: str
    modelo: str
    serie: int
    numero: int

    @property
    def nota(self):
        """Número da nota como está nas cargas (sem zeros à esquerda)."""
        return str(self.numero)

    @property
    def mes_ano(self):
        return f"{self.mes:02d}/{self.ano}"


def digito_verificador(base43):
    soma, peso = 0, 2
    for d in reversed(base43):
        soma += int(d) * peso
        peso = 2 if peso == 9 else peso + 1
    resto = soma % 11
    return 0 if resto < 2 else 11 - resto


def ler_chave(texto):
    """A chave a partir do que o leitor/câmera/teclado mandou (aceita
    espaços, pontos e o prefixo "NFe" do XML)."""
    digitos = re.sub(r"\D", "", texto or "")
    if len(digitos) != 44:
        raise ChaveInvalida(f"A chave da NF-e tem 44 dígitos; vieram {len(digitos)}.")
    if digito_verificador(digitos[:43]) != int(digitos[43]):
        raise ChaveInvalida("Chave da NF-e inválida (dígito verificador não confere). Leia de novo.")
    mes = int(digitos[4:6])
    if not 1 <= mes <= 12:
        raise ChaveInvalida("Chave da NF-e inválida (mês de emissão).")
    modelo = digitos[20:22]
    if modelo != "55":
        raise ChaveInvalida(f"Esta chave é de outro documento (modelo {modelo}), não de NF-e.")
    return ChaveNFe(chave=digitos, uf=digitos[0:2], ano=2000 + int(digitos[2:4]), mes=mes,
                    cnpj=digitos[6:20], modelo=modelo, serie=int(digitos[22:25]),
                    numero=int(digitos[25:34]))


def cargas_da_chave(chave, cargas):
    """Cargas (queryset) cuja nota é a da chave.

    Nota com a chave de acesso (ZSD033N no layout novo, vem no retrato): casa
    pela chave inteira — exata, porque traz o CNPJ do emitente, a série e o
    mês. Outra chave com o mesmo número é outra nota (outra filial da FS
    Florestal) e não casa.

    Nota sem chave (importada antes do layout novo): mesmo número e, quando a
    carga tem a data da nota, o mesmo mês de emissão — o número se repete
    entre as filiais, o mês desempata."""
    alvo = f"{chave.ano:04d}-{chave.mes:02d}"
    exatas, por_numero = [], []
    for c in cargas.filter(busca__contains=chave.nota):
        for n in c.notas:
            if (n.get("nota") or "").lstrip("0") != chave.nota:
                continue
            if n.get("chave"):
                if n["chave"] == chave.chave:
                    exatas.append(c)
                    break
                continue
            data = (n.get("data_nf") or "")[:7]
            if not data or data == alvo:
                por_numero.append(c)
                break
    return exatas or por_numero


def emitentes(cargas):
    """CNPJs que emitem as notas dessas cargas (pelas chaves que já vieram)."""
    return {n["chave"][6:20] for c in cargas.only("notas") for n in c.notas
            if len(n.get("chave") or "") == 44}


def formatar_cnpj(cnpj):
    return f"{cnpj[:2]}.{cnpj[2:5]}.{cnpj[5:8]}/{cnpj[8:12]}-{cnpj[12:]}" if len(cnpj) == 14 else cnpj
