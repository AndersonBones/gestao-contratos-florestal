"""
Relatório de carregamento no desktop — a mesma conta da aba Carregamento da
aplicação online (online/operacao/carregamento.py): as cargas apontadas no
campo (ApontamentoCampo, trazidos pela ponte), por dia e por mês.

- Data do carregamento: a do apontamento, no fuso local.
- Volume: o das notas da carga na ZSD033N, em m³ (tonelada convertida pelo
  fator do JUR — o mesmo cálculo da Operação de Colheita).
- Status da NF: entregue (entrada na ZCP015 da FS ou medida/complementar na
  Medição Clientes) ou em trânsito.
- Talhão: o que vale (o apontado, se confirmado/aprovado; senão o do SGF).
"""
from collections import OrderedDict
from datetime import date

from django.utils import timezone

# TICKET: nota de cliente entregue pelo ticket de descarga (até a planilha).
ENTREGUE = ("ENTREGUE", "COMPLEMENTAR", "TICKET")
VALE_O_APONTADO = ("CONFIRMADO", "APROVADO")


def _vazio():
    return {"cargas": 0, "m3": 0.0, "entregue_m3": 0.0, "medido_m3": 0.0, "transito_m3": 0.0, "entregues": 0, "transito": 0,
            "pendentes": 0}


def _somar(acc, l):
    acc["cargas"] += 1
    acc["m3"] += l["m3"]
    if l["entregue"]:
        acc["entregues"] += 1
        acc["entregue_m3"] += l["m3"]
        # medido na entrega (chipmeter, Medição Clientes, ticket, complementar) — 13/12/2026
        acc["medido_m3"] += l["vol_entregue_m3"] or 0.0
    else:
        acc["transito"] += 1
        acc["transito_m3"] += l["m3"]
    if l["pendente"]:
        acc["pendentes"] += 1


def _arred(acc):
    return {k: round(v, 3) if isinstance(v, float) else v for k, v in acc.items()}


def linhas_carregamento(sgf=None):
    """Uma linha por apontamento trazido da aplicação online. `sgf`: o
    _sgf_por_projeto(com_notas=True) já montado por quem chama (é caro)."""
    from core.models import ApontamentoCampo, ContratoJUR, SgfRomaneio
    from core.views.florestal import _projeto_sgf_do_jur, _sgf_por_projeto

    if sgf is None:
        sgf = _sgf_por_projeto(com_notas=True)
    jur_do_projeto = {}
    for j in ContratoJUR.objects.all():
        codigo, _origem = _projeto_sgf_do_jur(j, sgf)
        if codigo:
            jur_do_projeto.setdefault(codigo, j)
    notas_do_romaneio = {}
    for p in sgf.values():
        for notas in p.get("notas", {}).values():
            for n in notas:
                notas_do_romaneio.setdefault(n["romaneio"], []).append(n)

    apontamentos = list(ApontamentoCampo.objects.all())
    cargas = {r["id_sgf"]: r for r in SgfRomaneio.objects.filter(id_sgf__in=[a.id_sgf for a in apontamentos])
              .values("id_sgf", "projeto_codigo", "romaneio_sap", "num_cem")}
    # Nota fora do SGF (carga criada no Portal pela chave do DANFE): a fazenda
    # é a escolhida lá e o romaneio vem da ZSD033N, pela chave.
    from core.models import ZSD033NLancamento
    avulsas = [a for a in apontamentos if a.avulsa and a.chave_nfe]
    rom_da_chave = dict(ZSD033NLancamento.objects.filter(chave_nfe__in={a.chave_nfe for a in avulsas})
                        .values_list("chave_nfe", "nr_romaneio")) if avulsas else {}
    jurs = {j.id: j for j in ContratoJUR.objects.filter(id__in={a.jur_id for a in avulsas})}
    linhas = []
    for a in apontamentos:
        if a.apontado_em is None:
            continue
        c = cargas.get(a.id_sgf) or {}
        j = jur_do_projeto.get((c.get("projeto_codigo") or "").upper())
        if a.avulsa:
            c, j = {"romaneio_sap": rom_da_chave.get(a.chave_nfe)}, jurs.get(a.jur_id)
        notas = notas_do_romaneio.get(c.get("romaneio_sap"), []) if c.get("romaneio_sap") else []
        status = [n["status"] for n in notas]
        quando = timezone.localtime(a.apontado_em)
        linhas.append({
            "quando": quando, "dia": quando.date(), "mes": quando.strftime("%Y-%m"),
            "jur_id": j.id if j else None, "fazenda": (j.fazenda if j else None) or "(fazenda não identificada)",
            "talhao": a.talhao_apontado if a.situacao in VALE_O_APONTADO else a.talhao_sgf,
            "nf": ", ".join(n["nota"] for n in notas) or "—",
            "cliente": next((n["cliente"] for n in notas if n["cliente"]), ""),
            "placa": a.placa, "m3": sum(n["medicao_nf_m3"] or 0 for n in notas),
            # caminhão programado no LogBio (13/12/2026): só aviso
            "placa_logbio": a.placa_logbio, "placa_fora_logbio": a.placa_fora_logbio,
            "entregue": bool(status) and all(s in ENTREGUE for s in status),
            # Volume entregue da carga (m³ medido na entrega); None em aberto.
            "vol_entregue_m3": volume_entregue(notas),
            # Os três romaneios da carga e a pesagem na FS (12/12/2026): o
            # relatório traz tudo, sem cruzar SGF, ZSD033N e ZCP015.
            "romaneio_sgf": c.get("num_cem"), "romaneio_sap": c.get("romaneio_sap") or None,
            "romaneio_zcp015": ", ".join(n["romaneio_zcp015"] for n in notas if n.get("romaneio_zcp015")) or None,
            "data_entrega": max((n["data_recebimento"] for n in notas if n.get("data_recebimento")), default=None),
            "transportadora_zcp015": next((n["transportadora_zcp015"] for n in notas
                                           if n.get("transportadora_zcp015")), None),
            "placa_zcp015": next((n["placa_zcp015"] for n in notas if n.get("placa_zcp015")), None),
            "pendente": a.situacao == "PENDENTE", "situacao": a.get_situacao_display(),
            "operador": a.operador,
        })
    return linhas


def volume_entregue(notas):
    """m³ ENTREGUE da carga: a medição final das notas que já chegaram
    (chipmeter da ZCP015, Medição Clientes, ticket ou complementar). None
    se nenhuma nota chegou."""
    vals = [n["medicao_final_m3"] for n in notas if n.get("medicao_final_m3") is not None]
    return round(sum(vals), 3) if vals else None


def dados_carregamento(jur_id=None, mes=None, dia=None, hoje=None):
    """Totais do mês `mes` ("AAAA-MM", padrão o atual), dos 12 meses até
    ele, por talhão e por fazenda; com `dia` ("AAAA-MM-DD"), as notas dele."""
    from core.models import ApontamentoCampo, ContratoJUR
    hoje = hoje or timezone.localdate()
    try:
        ano, m = (int(x) for x in (mes or "").split("-"))
        date(ano, m, 1)
    except ValueError:
        ano, m = hoje.year, hoje.month
    mes = f"{ano:04d}-{m:02d}"

    linhas = [l for l in linhas_carregamento() if jur_id is None or l["jur_id"] == jur_id]
    do_mes = [l for l in linhas if l["mes"] == mes]

    por_dia = OrderedDict()
    for l in sorted(do_mes, key=lambda x: x["dia"]):
        _somar(por_dia.setdefault(l["dia"], _vazio()), l)
    meses, a_, m_ = [], ano, m
    for _ in range(12):
        meses.append(f"{a_:04d}-{m_:02d}")
        m_ -= 1
        if m_ == 0:
            a_, m_ = a_ - 1, 12
    por_mes = OrderedDict((k, _vazio()) for k in meses)
    for l in linhas:
        if l["mes"] in por_mes:
            _somar(por_mes[l["mes"]], l)
    por_talhao, por_fazenda, total, hoje_t = {}, {}, _vazio(), _vazio()
    for l in do_mes:
        _somar(por_talhao.setdefault((l["fazenda"], l["talhao"]), _vazio()), l)
        _somar(por_fazenda.setdefault(l["fazenda"], _vazio()), l)
        _somar(total, l)
    for l in linhas:
        if l["dia"] == hoje:
            _somar(hoje_t, l)

    notas_do_dia = []
    if dia:
        try:
            d = date.fromisoformat(dia)
            notas_do_dia = [{**{k: v for k, v in l.items() if k not in ("quando", "dia")},
                             "hora": l["quando"].strftime("%H:%M"), "m3": round(l["m3"], 3)}
                            for l in sorted(linhas, key=lambda x: x["quando"]) if l["dia"] == d]
        except ValueError:
            dia = None
    ultima = ApontamentoCampo.objects.order_by("-recebido_em").values_list("recebido_em", flat=True).first()
    return {
        "mes": mes, "total": _arred(total), "hoje": _arred(hoje_t), "dias_com_carga": len(por_dia),
        "media_dia_m3": round(total["m3"] / len(por_dia), 3) if por_dia else 0.0,
        "por_dia": [{"dia": d.isoformat(), **_arred(x)} for d, x in por_dia.items()],
        "por_mes": [{"mes": k, **_arred(x)} for k, x in por_mes.items()],
        "por_talhao": [{"fazenda": f, "talhao": t, **_arred(x)}
                       for (f, t), x in sorted(por_talhao.items())],
        "por_fazenda": [{"fazenda": f, **_arred(x)} for f, x in sorted(por_fazenda.items())],
        "dia": dia, "notas_do_dia": notas_do_dia,
        "ultima_recebida": timezone.localtime(ultima).isoformat() if ultima else None,
        "jurs": [{"id": j.id, "numero_jur": j.numero_jur, "fazenda": j.fazenda}
                 for j in ContratoJUR.objects.filter(inventario__isnull=False).distinct()
                 .order_by("fazenda", "numero_jur")],
    }
