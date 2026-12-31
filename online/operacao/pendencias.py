"""
Notas pendentes (13/12/2026, só o Administrador): as cargas cuja nota não foi
entregue há mais de alguns dias, agrupadas pela causa provável, com a ação de
cada grupo (carimbar complemento, exportar para cobrar a filial ou conferir a
Medição Clientes).

O porquê vem pronto do desktop, em cada nota do retrato (`pista`, ver
core/services/pendencias_nf.py no app desktop): o Portal não tem a ZCP015 nem
a Medição Clientes. Retrato de desktop antigo (sem pista) cai em "Sem pista".
"""
from datetime import timedelta

from django.utils import timezone

from .carregamento import ENTREGUE, nf_entregue
from .models import Carga

# (código, rótulo, explicação, cor do selo) — na ordem da tela.
CAUSAS = [
    ("COMPLEMENTO", "Provável complemento",
     "Entrada só fiscal (volume 0) na ZCP015 ou volume quebrado: não tem caminhão. Carimbar como complemento.",
     "amber"),
    ("ENTRADA_OUTRA_DATA", "Entrada com outra data",
     "A ZCP015 tem a entrada da nota, mas com a data da NF diferente: conferir a digitação na filial.", "blue"),
    ("SEM_ENTRADA", "Nota FS sem entrada",
     "Nenhuma entrada na ZCP015: cobrar a filial de destino.", "red"),
    ("MEDICAO_NAO_CASOU", "Medição não casou",
     "A Medição Clientes tem a nota, mas ela não casou (ambígua, duplicada ou com outra data).", "blue"),
    ("SEM_MEDICAO", "Cliente sem medição",
     "Sem linha na Medição Clientes: conferir a planilha.", "red"),
    ("SEM_FATOR", "Sem fator de conversão",
     "Nota em tonelada sem o fator de conversão do mês (cadastro no desktop).", "gray"),
    ("SEM_NOTA", "Romaneio sem nota fiscal",
     "Romaneio do SGF sem NF na ZSD033N.", "gray"),
    ("SEM_PISTA", "Sem pista",
     "O retrato ainda não trouxe o motivo (desktop sem a versão 1.4.19).", "gray"),
]
ROTULO = {k: r for k, r, _e, _c in CAUSAS}
COR = {k: c for k, _r, _e, c in CAUSAS}
_ORDEM_PISTA = ("ENTRADA_OUTRA_DATA", "SEM_ENTRADA", "MEDICAO_NAO_CASOU", "SEM_MEDICAO")
DIAS_OPCOES = (0, 7, 15, 30, 60, 90)
DIAS_PADRAO = 15


def volume_quebrado(carga):
    """Quantidade da nota com casas decimais, FS ou cliente. Na nota FS é a
    marca do complemento (medido no desktop, 13/12/2026: das 284 notas FS
    quebradas de jan–out/2026, nenhuma entrou com volume de caminhão)."""
    q = carga.quantidade_nf_nativa
    return bool(q) and abs(q[0] - round(q[0])) > 0.005


def causa(carga):
    """(código da causa, texto) da carga com nota não entregue."""
    notas = carga.notas or []
    status = [n.get("status") for n in notas]
    if not notas or all(s is None for s in status):
        return "SEM_NOTA", "Sem nota fiscal na ZSD033N"
    abertas = [n for n in notas if n.get("status") not in ENTREGUE]
    pistas = [n["pista"] for n in abertas if n.get("pista")]
    motivos = {p["motivo"] for p in pistas}
    texto = " · ".join(dict.fromkeys(p["texto"] for p in pistas))
    if "SEM_FATOR" in status:
        return "SEM_FATOR", texto or "Sem fator de conversão"
    if "ENTRADA_SEM_VOLUME" in motivos:
        return "COMPLEMENTO", texto
    if volume_quebrado(carga):
        q, un = carga.quantidade_nf_nativa
        quebrado = f"Volume quebrado ({q:.2f} {un}): costuma ser nota de complemento"
        return "COMPLEMENTO", " · ".join(x for x in (quebrado, texto) if x)
    for m in _ORDEM_PISTA:
        if m in motivos:
            return m, texto
    return "SEM_PISTA", texto or "Sem pista do desktop"


def pendentes(fazendas, dias=DIAS_PADRAO):
    """Linhas da tela: cargas ativas, sem carimbo de complemento, com nota
    não entregue e carregadas há mais de `dias` (as recentes ainda estão na
    estrada). Carga sem data (de fora do SGF) entra sempre."""
    limite = timezone.now() - timedelta(days=dias)
    agora = timezone.now()
    linhas = []
    qs = (Carga.objects.filter(ativa=True, fazenda__in=fazendas).exclude(complemento__ativo=True)
          .select_related("fazenda", "apontamento").order_by("data_carregamento", "id_sgf"))
    for c in qs:
        if nf_entregue(c.notas) or (dias and c.data_carregamento and c.data_carregamento > limite):
            continue
        codigo, texto = causa(c)
        apontada = hasattr(c, "apontamento")
        linhas.append({
            "carga": c, "causa": codigo, "rotulo": ROTULO[codigo], "cor": COR[codigo], "texto": texto,
            "fs": any(n.get("tipo") == "FS" for n in c.notas or []),
            "dias": (agora - c.data_carregamento).days if c.data_carregamento else None,
            "apontada": apontada,
            # Complemento só em carga do SGF ainda não apontada (apontamento.servicos.marcar_complemento).
            "pode_carimbar": not apontada and not c.avulsa,
            "filial": next((n["pista"].get("filial") for n in c.notas or [] if (n.get("pista") or {}).get("filial")), ""),
        })
    return linhas


def resumo(linhas):
    """[(código, rótulo, explicação, cor, cargas, m³)] das causas que aparecem."""
    out = []
    for k, r, e, cor in CAUSAS:
        ls = [l for l in linhas if l["causa"] == k]
        if ls:
            out.append((k, r, e, cor, len(ls), sum(l["carga"].volume_nf_m3 or 0 for l in ls)))
    return out
