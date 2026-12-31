"""
Relatório de carregamento: as notas apontadas no campo (cada apontamento é
uma carga que saiu da fazenda), por dia e por mês. Mesma conta do relatório
do desktop (core/services/carregamento.py).

- Data do carregamento: a do apontamento (quando o operador confirmou na
  fazenda), no fuso local.
- Volume: o da nota (m³) — o caminhão só é medido na entrega.
- Status da NF: "entregue" se a nota já chegou (entrada na FS ou medida pelo
  cliente; vem do desktop no retrato), senão "em trânsito".
- Talhão: o que vale (o apontado, se confirmado/aprovado; senão o do SGF).
"""
from collections import OrderedDict
from datetime import date

from django.utils import timezone

# TICKET: nota de cliente entregue pelo ticket de descarga (até a planilha).
ENTREGUE = ("ENTREGUE", "COMPLEMENTAR", "TICKET")


def nf_entregue(notas):
    status = [n.get("status") for n in notas or [] if n.get("status")]
    return bool(status) and all(s in ENTREGUE for s in status)


def _vazio():
    return {"cargas": 0, "m3": 0.0, "entregue_m3": 0.0, "medido_m3": 0.0, "transito_m3": 0.0, "entregues": 0, "transito": 0,
            "pendentes": 0}


def _somar(acc, linha):
    acc["cargas"] += 1
    acc["m3"] += linha["m3"]
    if linha["entregue"]:
        acc["entregues"] += 1
        acc["entregue_m3"] += linha["m3"]
        # medido na entrega (chipmeter, Medição Clientes, ticket, complementar) — 13/12/2026
        acc["medido_m3"] += linha["vol_entregue_m3"] or 0.0
    else:
        acc["transito"] += 1
        acc["transito_m3"] += linha["m3"]
    if linha["pendente"]:
        acc["pendentes"] += 1


def linhas_de(apontamentos):
    """Uma linha por apontamento, no formato do relatório."""
    saida = []
    for a in apontamentos:
        c = a.carga
        quando = timezone.localtime(a.apontado_em)
        foto = getattr(a, "foto_placa", None)
        saida.append({
            "quando": quando, "dia": quando.date(), "mes": quando.strftime("%Y-%m"),
            "fazenda": c.fazenda, "talhao": a.talhao_valido, "nf": c.numeros_nf, "cliente": c.cliente,
            "placa": a.placa or "", "m3": float(c.volume_nf_m3 or 0), "entregue": nf_entregue(c.notas),
            # caminhão programado no LogBio (13/12/2026): só aviso
            "placa_logbio": a.placa_logbio, "placa_fora_logbio": a.placa_fora_logbio,
            "vol_entregue_m3": c.volume_entregue_m3,
            "pendente": a.situacao == a.PENDENTE, "situacao": a.get_situacao_display(),
            "operador": a.operador.get_full_name() or a.operador.username, "foto": foto,
        })
    return saida


def resumir(linhas, mes, hoje=None):
    """Totais do mês `mes` ("AAAA-MM") e dos 12 meses até ele."""
    hoje = hoje or timezone.localdate()
    ano, m = (int(x) for x in mes.split("-"))
    do_mes = [l for l in linhas if l["mes"] == mes]

    por_dia = OrderedDict()
    for l in sorted(do_mes, key=lambda x: x["dia"]):
        _somar(por_dia.setdefault(l["dia"], _vazio()), l)

    meses = []
    a, mm = ano, m
    for _ in range(12):
        meses.append(f"{a:04d}-{mm:02d}")
        mm -= 1
        if mm == 0:
            a, mm = a - 1, 12
    por_mes = OrderedDict((k, _vazio()) for k in meses)
    for l in linhas:
        if l["mes"] in por_mes:
            _somar(por_mes[l["mes"]], l)

    por_talhao, por_fazenda = {}, {}
    for l in do_mes:
        _somar(por_talhao.setdefault((l["fazenda"].nome, l["talhao"]), _vazio()), l)
        _somar(por_fazenda.setdefault(l["fazenda"].nome, _vazio()), l)

    total = _vazio()
    for l in do_mes:
        _somar(total, l)
    hoje_t = _vazio()
    for l in linhas:
        if l["dia"] == hoje:
            _somar(hoje_t, l)
    dias_com = len(por_dia)
    return {
        "mes": mes, "mes_rotulo": date(ano, m, 1).strftime("%m/%Y"), "total": total, "hoje": hoje_t,
        "media_dia_m3": total["m3"] / dias_com if dias_com else 0.0, "dias_com_carga": dias_com,
        "por_dia": list(por_dia.items()), "por_mes": list(por_mes.items()),
        "por_talhao": sorted(por_talhao.items(), key=lambda kv: (kv[0][0], kv[0][1])),
        "por_fazenda": sorted(por_fazenda.items()),
    }


# ── Texto para compartilhar no WhatsApp ──────────────────────────────────────
# Formatação do WhatsApp: *negrito*, _itálico_ e ``` para bloco monoespaçado
# (colunas alinhadas). Sem tabela: uma linha por dia/talhão/nota.

_MESES = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro",
          "outubro", "novembro", "dezembro"]
_SEMANA = ["seg", "ter", "qua", "qui", "sex", "sáb", "dom"]


def _br(v, casas=1):
    s = f"{float(v or 0):,.{casas}f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def texto_mes(dados, titulo):
    """Resumo do mês para o WhatsApp (dados = resumir())."""
    ano, m = (int(x) for x in dados["mes"].split("-"))
    t, h = dados["total"], dados["hoje"]
    agora = timezone.localtime()
    linhas = [f"*🚛 Carregamento — {titulo}*",
              f"_{_MESES[m - 1].capitalize()}/{ano} · atualizado {agora:%d/%m %H:%M}_", "",
              f"*Hoje ({agora:%d/%m}):* {h['cargas']} carga(s) · {_br(h['m3'])} m³",
              f"*No mês:* {t['cargas']} carga(s) · {_br(t['m3'])} m³ em {dados['dias_com_carga']} dia(s)",
              f"Média por dia: {_br(dados['media_dia_m3'])} m³",
              f"✅ Entregue: {t['entregues']} NF · {_br(t['entregue_m3'])} m³ na nota · medido {_br(t['medido_m3'])} m³",
              f"🕓 Em trânsito: {_br(t['transito_m3'])} m³ ({t['transito']} NF)"]
    if t["pendentes"]:
        linhas.append(f"⚠️ Aguardando aprovação: {t['pendentes']}")
    if dados["por_dia"]:
        linhas += ["", "*Por dia*", "```"]
        linhas += [f"{d:%d/%m} {_SEMANA[d.weekday()]} {x['cargas']:>4}  {_br(x['m3']):>10} m³"
                   for d, x in dados["por_dia"]]
        linhas.append("```")
    if dados["por_talhao"]:
        linhas += ["", "*Por talhão*", "```"]
        linhas += [f"{(f + ' ' if len(dados['por_fazenda']) > 1 else '') + tal:<10}{x['cargas']:>4}  "
                   f"{_br(x['m3']):>10} m³" for (f, tal), x in dados["por_talhao"]]
        linhas.append("```")
    return "\n".join(linhas)


def texto_dia(notas, dia, titulo):
    """Notas carregadas num dia, para o WhatsApp."""
    total = sum(n["m3"] for n in notas)
    entregues = sum(1 for n in notas if n["entregue"])
    linhas = [f"*🚛 Carregamento {dia:%d/%m/%Y} ({_SEMANA[dia.weekday()]}) — {titulo}*",
              f"{len(notas)} carga(s) · {_br(total)} m³ · {entregues} entregue(s), {len(notas) - entregues} em trânsito",
              ""]
    for n in notas:
        st = "✅" if n["entregue"] else "🕓"
        placa = f" · {n['placa']}" if n["placa"] else ""
        if n.get("placa_fora_logbio"):
            placa += f" (≠ LogBio {n['placa_logbio']})"
        linhas.append(f"{st} {n['quando']:%H:%M} · NF {n['nf']} · talhão {n['talhao']}{placa} · {_br(n['m3'])} m³")
    return "\n".join(linhas)
