"""
Caminhão programado no LogBio (13/12/2026, pedido do usuário): antes de
apontar, o operador vê o caminhão que o LogBio diz estar indo para a fazenda
ou carregando nela — placa do cavalo e da carreta, transportadora, motorista
e capacidade. Sem botão de copiar a placa (pedido do usuário, 13/12/2026: a placa
vem da foto ou é digitada, senão a conferência perde o sentido). Placa
apontada fora das programadas:
avisa e marca no apontamento (Apontamento.placa_fora_logbio), sem recusar
nem pedir aprovação.

Vem pronto do desktop no retrato (core/services/viagens.py):
- na nota, a viagem dela (casada pelo nº da NF) com o veículo;
- em Retrato.caminhoes, os caminhões a caminho de cada fazenda (jur_id).
Vale a viagem da nota; sem ela, os caminhões a caminho da fazenda.
"""
import re

from django.utils.dateparse import parse_datetime

_MERCOSUL = "ABCDEFGHIJ"


def placa(txt):
    return re.sub(r"[^A-Z0-9]", "", str(txt or "").upper())


def mesma_placa(a, b):
    """A mesma placa, inclusive antiga × Mercosul (ABC1234 = ABC1C34)."""
    a, b = placa(a), placa(b)
    if not a or not b or len(a) != 7 or len(b) != 7:
        return bool(a) and a == b

    def norm(p):
        return p[:4] + (_MERCOSUL[int(p[4])] if p[4].isdigit() else p[4]) + p[5:]
    return norm(a) == norm(b)


def _item(v, origem):
    vei = v.get("veiculo") or {}
    desde = v.get("desde")
    return {"placa": placa(v.get("placa")), "carreta": vei.get("carreta") or "",
            "transportadora": vei.get("transportadora") or v.get("transportador") or "",
            "motorista": v.get("motorista") or vei.get("motorista") or "",
            "capacidade_m3": vei.get("capacidade_m3"), "status": v.get("status") or "",
            "desde": parse_datetime(desde) if isinstance(desde, str) else desde,
            "origem": origem, "codigo": v.get("codigo") or "", "nf": str(v.get("nf") or "").lstrip("0")}


def _caminhoes():
    from .models import Retrato
    r = Retrato.atual()
    return r.caminhoes if r else []


def a_caminho(jur_id, caminhoes=None, notas=(), todos=False):
    """Os caminhões a caminho/no pátio/carregando na fazenda. O LogBio já
    põe a NF na viagem desde a saída vazio (visto em 13/12/2026): caminhão
    com uma das `notas` é o desta carga (vale só ele); com outra NF é de
    outra carga e fica de fora — menos com `todos` (o celular filtra pela
    nota que ler, fora do SGF)."""
    minhas = {str(n).lstrip("0") for n in notas if n}
    vistos, da_nota, out = set(), [], []
    for c in _caminhoes() if caminhoes is None else caminhoes or []:
        if c.get("jur_id") != jur_id or not c.get("placa"):
            continue
        nf = str(c.get("nf") or "").lstrip("0")
        if nf and nf in minhas:
            da_nota.append(_item(c, "nota"))
            continue
        if nf and not todos:
            continue
        it = _item(c, "fazenda")
        if it["placa"] not in vistos:
            vistos.add(it["placa"])
            out.append(it)
    return da_nota or out


def programados(carga, caminhoes=None):
    """Os caminhões que o LogBio liga a esta carga: o da viagem da nota, ou
    os a caminho da fazenda (`caminhoes` = Retrato.caminhoes; None = lê)."""
    v = next((n.get("viagem") for n in carga.notas or [] if n.get("viagem")), None)
    if v and v.get("placa") and v.get("status") != "Cancelada":
        return [_item(v, "nota")]
    return a_caminho(carga.fazenda.jur_id, caminhoes, [n.get("nota") for n in carga.notas or []])


def conferir(placa_apontada, progs):
    """(placas programadas "ABC1D23/TAI3I41, XYZ9A87", fora?) — cavalo/carreta
    de cada caminhão; fora só quando há programados e a placa apontada não é
    nem o cavalo nem a carreta de nenhum (foto de trás mostra a da carreta)."""
    progs = [p for p in progs if p.get("placa")]
    texto = ", ".join(p["placa"] + (f"/{p['carreta']}" if p.get("carreta") else "") for p in progs)[:40]
    if not progs or not placa_apontada:
        return texto, False
    return texto, not any(mesma_placa(placa_apontada, p["placa"]) or mesma_placa(placa_apontada, p.get("carreta"))
                          for p in progs)


def para_json(progs):
    """Para a página/o celular (datas em ISO)."""
    return [{**p, "desde": p["desde"].isoformat() if p.get("desde") else None} for p in progs]
