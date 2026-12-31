"""
Transportadora do cadastro (Parceiros de Negócio, tipo TRANSPORTADORA) ×
nome da transportadora no SGF.

O SGF traz só o nome ("Empresa"), sem BP, e nem sempre igual ao SAP
("SERRANALOG TRANSPORTES" × "SERRANALOG TRANSPORTES LTDA"). O vínculo é o que
o usuário marca no cadastro (Fornecedor.nomes_sgf); a sugestão abaixo só
pré-marca no formulário — nada é ligado sem o usuário salvar.

Quem usa: a ponte (bp_transportadora de cada carga e a lista de
transportadoras do Portal de Campo) e a tela de Parceiros de Negócio.
"""
import re
import unicodedata

from core.models import Fornecedor, MedicaoCliente, SgfRomaneio

# Prefixo comum mínimo para sugerir: "TRANS" casaria metade das empresas.
_MINIMO_SUGESTAO = 8


def _norm(nome):
    sem_acento = unicodedata.normalize("NFKD", str(nome or "")).encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Z0-9]", "", sem_acento.upper())


def _parecidos(a, b):
    a, b = _norm(a), _norm(b)
    curto = min(len(a), len(b))
    return curto >= _MINIMO_SUGESTAO and (a.startswith(b) or b.startswith(a))


def nomes_do_sgf():
    """Nomes de transportadora que aparecem nos romaneios do SGF."""
    return sorted(set(SgfRomaneio.objects.exclude(transportadora="")
                      .values_list("transportadora", flat=True)), key=str.upper)


def transportadoras():
    """Parceiros do tipo Transportadora, ativos ou não (o vínculo vale igual)."""
    return list(Fornecedor.objects.filter(tipo=Fornecedor.TIPO_TRANSPORTADORA))


def bp_por_nome_sgf():
    """{nome no SGF: BP} pelo que está marcado no cadastro."""
    return {nome: f.bp for f in transportadoras() for nome in (f.nomes_sgf or [])}


def situacao_nomes_sgf():
    """Cada nome do SGF com o parceiro a que está ligado e, se solto, a
    transportadora sugerida (nome do cadastro ou da planilha Medição Clientes
    do mesmo BP parecido com o do SGF; só quando a sugestão é única)."""
    transp = transportadoras()
    ligado = {nome: f for f in transp for nome in (f.nomes_sgf or [])}
    apelidos = {}
    for bp, nome in (MedicaoCliente.objects.exclude(bp_transportadora__in=["", "0"])
                     .values_list("bp_transportadora", "transportadora").distinct()):
        apelidos.setdefault(bp, set()).add(nome)
    linhas = []
    for nome in nomes_do_sgf():
        f = ligado.get(nome)
        sugerido = None
        if f is None:
            candidatos = [t for t in transp
                          if any(_parecidos(nome, a) for a in {t.nome, *apelidos.get(t.bp, ())})]
            if len(candidatos) == 1:
                sugerido = candidatos[0]
        linhas.append({
            "nome": nome,
            "parceiro_id": f.id if f else None, "parceiro": f.nome if f else "",
            "sugerido_id": sugerido.id if sugerido else None,
        })
    return linhas


def limpar_nomes(nomes):
    """Sem vazio nem repetido, na ordem dada."""
    vistos, saida = set(), []
    for n in nomes or []:
        n = str(n or "").strip()
        if n and n not in vistos:
            vistos.add(n)
            saida.append(n)
    return saida


def nomes_em_outro_parceiro(nomes, parceiro_id=None):
    """{nome: parceiro} dos nomes já ligados a OUTRO parceiro."""
    pedidos = set(nomes)
    return {n: f for f in transportadoras() if f.id != parceiro_id
            for n in (f.nomes_sgf or []) if n in pedidos}
