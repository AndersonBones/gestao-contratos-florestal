"""
Fechamento de bonificação: do bônus apurado até a nota fiscal recebida.

Fluxo (desenhado com o usuário em 08/11, 12/11 e 16/11/2026):

    1. Na aba Bonificação, um botão "Fechar" por fornecedor abre a prévia com
       o bônus de CADA PEDIDO no período — o fornecedor emite uma nota por
       pedido — e, por pedido, as notas candidatas: mesmo pedido, emitidas
       desde o início do período, que estão na ZCP015 E na FBL1N (fatura
       lançada no contas a pagar), das mais próximas do valor bruto para as
       mais distantes;
    2. o fechamento leva TODOS os pedidos com bônus do período (no recorte
       da tela) ainda não fechados, e cada um precisa da sua nota ("só fecho
       com a certeza da nota fiscal lançada", 16/11/2026). Pedido sem nota
       lançada só entra com justificativa (justificativa_sem_nf) e fica
       "Aguardando NF" — vinculado depois, como nos fechamentos antigos;
    3. diferença acima de R$ 1,00 entre a nota e o bônus pede justificativa.

Fechamentos gravados antes de 16/11/2026 podem ter pedidos "Aguardando NF":
para eles continuam valendo o vínculo posterior (vincular/desvincular) e a
sugestão automática depois da importação da ZCP015/FBL1N.

Os valores vêm da MESMA árvore que a tela e o PDF mostram
(relatorio_bonificacao.montar_relatorio_bonificacao): o fechamento não pode
divergir do relatório que o fornecedor recebeu.
"""
import json
import re
from datetime import date

from django.db import transaction
from django.db.models import Count, Max, Min, Q, Sum
from django.utils import timezone

from core.db_router import alias_escrita
from core.models import (Contrato, Fbl1nLancamento, FechamentoBonificacao, FechamentoBonificacaoPedido,
                         ZCP015Lancamento)
from core.services.relatorio_bonificacao import montar_relatorio_bonificacao, netar

# Diferença entre a nota e o valor bruto esperado aceita sem justificativa
# (decisão do usuário, 12/11/2026). Também é o critério de "valor exato" da
# sugestão automática.
TOLERANCIA_NF = 1.00

# Notas de bônus só começaram a ser lançadas em outubro/2026 (a maioria em
# novembro) — decisão do usuário, 16/11/2026: antes disso, as notas do
# pedido são de entrega e só poluiriam as candidatas. A busca vale a partir
# da data mais recente entre este piso e o início do período fechado.
NOTAS_BONUS_DESDE = date(2026, 10, 1)

# Nota de bônus é nota só de valor: quantidade (Quantidade NF, peso_nota_fiscal)
# e volume até 1 — vem com 1, às vezes menos (decisão do usuário, 16/11/2026).
# Nota de entrega tem a carga do caminhão (dezenas de m³) e fica de fora das
# candidatas. Medido em 16/11/2026: nenhuma linha de romaneio de verdade desde
# outubro tem volume ou quantidade até 1.
QTD_MAX_NOTA_BONUS = 1.0

# Quantas candidatas mostrar por pedido — as mais próximas do valor esperado.
MAX_CANDIDATAS = 15


class ErroFechamento(Exception):
    """Regra de negócio violada — a view devolve 400 com a mensagem."""


def _moeda(v, sinal=False):
    txt = f"{v:+,.2f}" if sinal else f"{v:,.2f}"
    return "R$ " + txt.replace(",", "X").replace(".", ",").replace("X", ".")


# ── Período ─────────────────────────────────────────────────────────────────

def periodo_do_fechamento(periodo):
    """(exercicio, meses_txt, data_inicio, data_fim, rotulo) a partir do
    período da tela. Exige o ano: "todos os anos" não é um período que se
    feche, e sem datas não há como impedir dois fechamentos do mesmo mês."""
    from core.services.relatorio_render import _rotulo_periodo
    from core.views.relatorio_fornecedor import corte_padrao
    from core.views.romaneios import meses_de_texto

    if not periodo.get("exercicio"):
        raise ErroFechamento("Selecione o ano (e de preferência o mês) para fechar a bonificação.")
    try:
        exercicio = int(periodo["exercicio"])
    except (TypeError, ValueError):
        raise ErroFechamento("Ano inválido.")
    meses = sorted(meses_de_texto(periodo.get("periodo")))
    inicio, fim = corte_padrao({"exercicio": exercicio,
                                "periodo": ",".join(map(str, meses))})
    return (exercicio, ",".join(map(str, meses)), inicio, fim,
            _rotulo_periodo({"exercicio": exercicio, "periodo": ",".join(map(str, meses))}))


# ── Apuração por pedido ─────────────────────────────────────────────────────

def _itens_do_relatorio(rel):
    """Um item por (contrato, pedido) com bônus no período, somando os meses.

    Sai da quebra mês → filial → pedido da árvore, que já rateia o bônus do
    mês pelo volume de cada pedido (ver a REGRA CRÍTICA em
    relatorio_bonificacao): somar os pedidos de um contrato dá o bônus do
    contrato."""
    itens = {}
    for c in rel.contratos:
        for m in c.meses:
            for f in m.filiais:
                for p in f.pedidos:
                    chave = (c.contrato_id, p.numero_pedido)
                    it = itens.setdefault(chave, {
                        "contrato_id": c.contrato_id, "numero_contrato": c.numero_contrato or "",
                        "numero_jur": c.numero_jur or "", "numero_pedido": p.numero_pedido,
                        "filial": p.filial or "", "tipo_bonificacao": c.tipo_bonificacao or "",
                        "aliquota": c.aliquota or 0.0, "atingiu": c.atingiu,
                        "entregue": 0.0, "valor_bruto": 0.0,
                    })
                    it["entregue"] += p.entregue if p.no_bonus else 0.0
                    it["valor_bruto"] += p.bonus
    resultado = []
    for it in itens.values():
        it["valor_bruto"] = round(it["valor_bruto"], 2)
        if it["valor_bruto"] <= 0 or it["numero_pedido"] in ("", "-"):
            continue
        it["entregue"] = round(it["entregue"], 3)
        it["valor_net"] = round(netar(it["valor_bruto"], it["aliquota"]), 2)
        resultado.append(it)
    resultado.sort(key=lambda x: (x["numero_contrato"], x["filial"], x["numero_pedido"]))
    return resultado


def _conflitos(numeros_pedido, data_inicio, data_fim, exceto_id=None):
    """{nº pedido: fechamento} dos pedidos já fechados num período que se
    sobrepõe a este — fechar de novo pagaria o bônus duas vezes."""
    qs = (FechamentoBonificacaoPedido.objects
          .filter(numero_pedido__in=list(numeros_pedido))
          .exclude(fechamento__status="CANCELADO")
          .filter(fechamento__data_inicio__lte=data_fim, fechamento__data_fim__gte=data_inicio)
          .select_related("fechamento"))
    if exceto_id:
        qs = qs.exclude(fechamento_id=exceto_id)
    return {p.numero_pedido: p.fechamento for p in qs}


def previa(fornecedor, periodo, filtros):
    """O que um fechamento gravaria agora, com os pedidos já fechados
    marcados e, por pedido em aberto, as notas candidatas (ZCP015 + FBL1N).
    `nf_sugerida` é a única candidata com valor exato, quando houver. Não
    grava nada."""
    exercicio, meses, inicio, fim, rotulo = periodo_do_fechamento(periodo)
    rel = montar_relatorio_bonificacao(fornecedor, periodo=periodo, filtros=filtros)
    itens = _itens_do_relatorio(rel)
    conflitos = _conflitos({i["numero_pedido"] for i in itens}, inicio, fim)
    for it in itens:
        f = conflitos.get(it["numero_pedido"])
        it["ja_fechado"] = ({"fechamento_id": f.id, "periodo": f.periodo_rotulo,
                             "status": f.get_status_display()} if f else None)
        it["candidatas"] = ([] if f else
                            _candidatas_pedido(it["numero_pedido"], it["valor_bruto"], inicio))
        exatas = [n for n in it["candidatas"] if n["exata"]]
        it["nf_sugerida"] = ({"nf_numero": exatas[0]["nf_numero"], "nf_serie": exatas[0]["nf_serie"]}
                             if len(exatas) == 1 else None)
    return {"fornecedor_id": fornecedor.id, "fornecedor": fornecedor.nome,
            "exercicio": exercicio, "meses": meses, "periodo_rotulo": rotulo,
            "data_inicio": inicio.isoformat(), "data_fim": fim.isoformat(),
            "tolerancia": TOLERANCIA_NF, "notas_desde": _notas_desde(inicio).isoformat(),
            "itens": itens,
            "total_bruto": round(sum(i["valor_bruto"] for i in itens if not i["ja_fechado"]), 2),
            "total_net": round(sum(i["valor_net"] for i in itens if not i["ja_fechado"]), 2)}


def fechar(fornecedor, periodo, filtros, selecionados, usuario="", observacoes=""):
    """
    Grava o fechamento com os pedidos `selecionados` ([{contrato_id,
    numero_pedido, nf_numero, nf_serie, justificativa, justificativa_sem_nf}]).

    Têm de vir TODOS os pedidos com bônus do período ainda não fechados. Cada
    um com a sua nota (ZCP015 + FBL1N) → "Concluído"; sem nota, só com
    `justificativa_sem_nf` → "Aguardando NF".

    Os VALORES são recalculados aqui — o bônus pela árvore do relatório e a
    nota pela ZCP015, nunca o que veio do navegador — e um pedido já fechado
    num período sobreposto recusa tudo.
    """
    exercicio, meses, inicio, fim, rotulo = periodo_do_fechamento(periodo)
    rel = montar_relatorio_bonificacao(fornecedor, periodo=periodo, filtros=filtros)
    por_chave = {(i["contrato_id"], i["numero_pedido"]): i for i in _itens_do_relatorio(rel)}
    escolhas = {}
    for s in selecionados or []:
        try:
            chave = (int(s.get("contrato_id")), str(s.get("numero_pedido") or ""))
        except (TypeError, ValueError):
            continue
        if chave in por_chave and chave not in escolhas:
            escolhas[chave] = s
    if not escolhas:
        raise ErroFechamento("Nenhum pedido com bônus selecionado neste período.")

    # Todos os pedidos do período entram — não se fecha "por partes".
    ja_fechados = _conflitos({k[1] for k in por_chave}, inicio, fim)
    faltando = sorted(k[1] for k in por_chave
                      if k not in escolhas and k[1] not in ja_fechados)
    if faltando:
        raise ErroFechamento(
            "Todos os pedidos com bônus do período entram no fechamento. Faltou: "
            + ", ".join(faltando) + ". Escolha a nota fiscal de cada um ou justifique "
            "o fechamento sem ela.")

    itens = [por_chave[k] for k in escolhas]
    conflitos = _conflitos({i["numero_pedido"] for i in itens}, inicio, fim)
    if conflitos:
        lista = ", ".join(f"{p} (fechamento nº {f.id}, {f.periodo_rotulo})"
                          for p, f in sorted(conflitos.items()))
        raise ErroFechamento(f"Pedido(s) já fechado(s) em período sobreposto: {lista}. "
                             "Cancele o fechamento anterior antes de fechar de novo.")

    notas, usadas_aqui = {}, set()
    for chave, s in escolhas.items():
        it = por_chave[chave]
        if not str(s.get("nf_numero") or "").strip():
            sem_nf = str(s.get("justificativa_sem_nf") or "").strip()
            if not sem_nf:
                raise ErroFechamento(
                    f"Pedido {it['numero_pedido']}: nota fiscal não lançada. Escolha a NF "
                    "(ZCP015 + FBL1N) ou informe a justificativa para fechar sem ela.")
            notas[chave] = {"sem_nf": sem_nf}
            continue
        nota = _validar_nota(it["numero_pedido"], it["valor_bruto"], inicio,
                             s.get("nf_numero"), s.get("nf_serie"), s.get("justificativa"))
        nf = (it["numero_pedido"], _num_nf(nota["nf_numero"]))
        if nf in usadas_aqui:
            raise ErroFechamento(f"A NF {nota['nf_numero']} foi escolhida para mais de um item do "
                                 f"pedido {it['numero_pedido']}.")
        usadas_aqui.add(nf)
        notas[chave] = nota

    agora = timezone.now()
    with transaction.atomic(using=alias_escrita()):
        fech = FechamentoBonificacao.objects.create(
            fornecedor=fornecedor, exercicio=exercicio, meses=meses,
            data_inicio=inicio, data_fim=fim, periodo_rotulo=rotulo,
            filtros=json.dumps(filtros or {}, ensure_ascii=False, sort_keys=True),
            total_bruto=round(sum(i["valor_bruto"] for i in itens), 2),
            total_net=round(sum(i["valor_net"] for i in itens), 2),
            observacoes=observacoes or "", fechado_por=usuario or "")
        FechamentoBonificacaoPedido.objects.bulk_create([
            FechamentoBonificacaoPedido(
                fechamento=fech, contrato_id=i["contrato_id"],
                numero_contrato=i["numero_contrato"], numero_jur=i["numero_jur"],
                numero_pedido=i["numero_pedido"], filial=i["filial"],
                tipo_bonificacao=i["tipo_bonificacao"], entregue=i["entregue"],
                aliquota=i["aliquota"], valor_bruto=i["valor_bruto"], valor_net=i["valor_net"],
                **({"status": "AGUARDANDO_NF", "justificativa_sem_nf": n["sem_nf"]} if "sem_nf" in n else
                   {"status": "CONCLUIDO", "nf_numero": n["nf_numero"], "nf_serie": n["nf_serie"],
                    "nf_data": n["nf_data"], "nf_valor": n["nf_valor"],
                    "justificativa": n["justificativa"], "vinculado_por": usuario or "",
                    "vinculado_em": agora}))
            for i, n in ((por_chave[k], notas[k]) for k in escolhas)])
        fech.atualizar_status()
    return fech


# ── Notas fiscais candidatas ────────────────────────────────────────────────

def _num_nf(numero):
    """Número da nota sem zeros à esquerda. A nota é identificada SÓ pelo
    número, independente da série (decisão do usuário, 16/11/2026): a FBL1N
    às vezes traz a série na referência, às vezes não, e a ZCP015 traz a
    série em coluna própria."""
    return str(numero or "").strip().lstrip("0") or "0"


# Referência da FBL1N: quase sempre só o número da nota ("8158"); às vezes
# número-série ("000000010-002"). Medido na base em 16/11/2026: ~6.000
# partidas com pedido só com número, ~900 com série.
_REF_FBL1N = re.compile(r"^\s*0*(\d+)\s*(?:-\s*0*\d+)?\s*$")


def _faturas_fbl1n(numero_pedido):
    """{nº da nota: fatura} das partidas da FBL1N do pedido — a nota lançada
    no contas a pagar do fornecedor. Referência "8158" ou "000008158-001" =
    NF 8158. O pedido vem em "Doc. compras"."""
    try:
        pedido = int(str(numero_pedido).strip())
    except (TypeError, ValueError):
        return {}
    faturas = {}
    for numero_doc, ref, tipo, montante, data, em_aberto, compensacao in (
            Fbl1nLancamento.objects.filter(documento_compras=pedido)
            .order_by("data_lancamento", "numero_documento")
            .values_list("numero_documento", "referencia", "tipo_documento", "montante",
                         "data_lancamento", "em_aberto", "data_compensacao")):
        m = _REF_FBL1N.match(ref or "")
        if not m:
            continue
        f = faturas.setdefault(_num_nf(m.group(1)), {
            "fbl1n_documento": numero_doc, "fbl1n_tipo": tipo, "fbl1n_data": data,
            "fbl1n_valor": 0.0, "fbl1n_em_aberto": False, "fbl1n_compensada_em": None})
        # A fatura (RE) é o documento que identifica a nota; estornos e
        # reclassificações (YA +/-) só entram na soma.
        if tipo == "RE" and f["fbl1n_tipo"] != "RE":
            f.update(fbl1n_documento=numero_doc, fbl1n_tipo=tipo, fbl1n_data=data)
        # soma com sinal: lançamento e estorno se anulam
        f["fbl1n_valor"] = round(f["fbl1n_valor"] + (montante or 0.0), 2)
        f["fbl1n_em_aberto"] = f["fbl1n_em_aberto"] or bool(em_aberto)
        if compensacao and (f["fbl1n_compensada_em"] is None or compensacao > f["fbl1n_compensada_em"]):
            f["fbl1n_compensada_em"] = compensacao
    for f in faturas.values():
        f["fbl1n_valor"] = abs(f["fbl1n_valor"])
    return faturas


def _notas_desde(inicio):
    """Data mínima de emissão das notas candidatas: o início do período, mas
    nunca antes de NOTAS_BONUS_DESDE."""
    if isinstance(inicio, str):
        inicio = date.fromisoformat(inicio[:10])
    return max(inicio, NOTAS_BONUS_DESDE) if inicio else NOTAS_BONUS_DESDE


def _notas_do_pedido(numero_pedido, desde, so_com_fatura=True):
    """Notas do pedido emitidas a partir de `desde` que estão na ZCP015
    (entrada) E na FBL1N (fatura lançada no contas a pagar) — decisão do
    usuário, 16/11/2026: nota só da ZCP015 ainda não vale para o fechamento.
    `so_com_fatura=False` devolve também as que ainda não estão na FBL1N
    (para explicar a recusa no vínculo). Nunca antes de NOTAS_BONUS_DESDE, e
    só linhas de nota de bônus: quantidade e volume até QTD_MAX_NOTA_BONUS.

    Uma nota (pelo número, sem série) pode ter várias linhas na ZCP015:
    compartimentos do mesmo romaneio — somam — e, às vezes, a MESMA nota em
    romaneios diferentes, cada um com o valor cheio (pedido 4700029580: a NF
    8158 de bônus no romaneio "0" e repetida no romaneio de 16/10). Somar
    tudo dobraria o valor; vale o romaneio "0" (formato da nota de bônus)
    quando houver, senão o romaneio de maior valor."""
    desde = _notas_desde(desde)
    linhas = (ZCP015Lancamento.objects
              .filter(contrato_compra=numero_pedido, data_nota_fiscal__gte=desde)
              .filter(Q(peso_nota_fiscal__lte=QTD_MAX_NOTA_BONUS) | Q(peso_nota_fiscal__isnull=True),
                      Q(volume_m3__lte=QTD_MAX_NOTA_BONUS) | Q(volume_m3__isnull=True))
              .exclude(nr_nota_fiscal__isnull=True).exclude(nr_nota_fiscal="")
              .values("nr_nota_fiscal", "serie_nota_fiscal", "nr_romaneio")
              .annotate(valor=Sum("valor_total"), volume=Sum("volume_m3"),
                        peso_nf=Sum("peso_nota_fiscal"), data=Min("data_nota_fiscal"),
                        linhas=Count("id")))
    por_nota = {}
    for l in linhas:
        por_nota.setdefault(_num_nf(l["nr_nota_fiscal"]), []).append(l)
    faturas = _faturas_fbl1n(numero_pedido)
    notas = []
    for num, grupos in por_nota.items():
        fatura = faturas.get(num)
        if fatura is None and so_com_fatura:
            continue
        bonus = [g for g in grupos if str(g["nr_romaneio"] or "0").strip().lstrip("0") == ""]
        g = bonus[0] if bonus else max(grupos, key=lambda x: (x["valor"] or 0.0, x["data"]))
        notas.append({
            "nf_numero": g["nr_nota_fiscal"], "nf_serie": g["serie_nota_fiscal"] or "",
            "nf_data": g["data"], "nf_valor": round(g["valor"] or 0.0, 2),
            "volume": round(sum(x["volume"] or 0.0 for x in grupos), 3),
            "peso_nf": round(g["peso_nf"] or 0.0, 3),
            "linhas": sum(x["linhas"] for x in grupos),
            # Nota só de valor, sem pesagem: é o formato típico da nota de
            # bônus (romaneio "0", volume zero).
            "sem_pesagem": bool(bonus) and not (g["volume"] or 0),
            "na_fbl1n": fatura is not None,
            **{k: (v.isoformat() if hasattr(v, "isoformat") else v)
               for k, v in (fatura or {}).items()},
        })
    return notas


def _notas_ja_usadas(numero_pedido, exceto_item_id=None):
    """Números (sem série) das notas do pedido já vinculadas a um fechamento
    não cancelado."""
    qs = (FechamentoBonificacaoPedido.objects
          .filter(numero_pedido=numero_pedido, status="CONCLUIDO")
          .exclude(fechamento__status="CANCELADO"))
    if exceto_item_id:
        qs = qs.exclude(pk=exceto_item_id)
    return {_num_nf(n) for n in qs.values_list("nf_numero", flat=True)}


def _candidatas_pedido(numero_pedido, valor_bruto, desde, exceto_item_id=None):
    """Notas candidatas (ZCP015 + FBL1N, ainda não usadas em outro
    fechamento) para um pedido com bônus `valor_bruto`, das mais próximas do
    valor para as mais distantes."""
    usadas = _notas_ja_usadas(numero_pedido, exceto_item_id=exceto_item_id)
    notas = [n for n in _notas_do_pedido(numero_pedido, desde)
             if _num_nf(n["nf_numero"]) not in usadas]
    for n in notas:
        n["diferenca"] = round(n["nf_valor"] - valor_bruto, 2)
        n["exata"] = abs(n["diferenca"]) <= TOLERANCIA_NF
        n["dif_pct"] = (round(100 * n["diferenca"] / valor_bruto, 2)
                        if valor_bruto else None)
        n["nf_data"] = n["nf_data"].isoformat() if n["nf_data"] else None
    notas.sort(key=lambda n: (abs(n["diferenca"]), n["nf_data"] or ""))
    return notas[:MAX_CANDIDATAS]


def candidatas(item):
    """Notas candidatas para um pedido já gravado num fechamento."""
    return _candidatas_pedido(item.numero_pedido, item.valor_bruto, item.fechamento.data_inicio,
                              exceto_item_id=item.pk)


def _validar_nota(numero_pedido, valor_bruto, desde, nf_numero, nf_serie="", justificativa="",
                  exceto_item_id=None):
    """A nota escolhida para o pedido, conferida contra as bases: tem de ser
    do pedido, emitida desde `desde`, estar na ZCP015 E na FBL1N, não estar
    em outro fechamento e — passando de R$ 1,00 de diferença — vir com
    justificativa. Valor e data saem da ZCP015, nunca do navegador."""
    nf_numero, nf_serie = str(nf_numero or "").strip(), str(nf_serie or "").strip()
    if not nf_numero:
        raise ErroFechamento(f"Pedido {numero_pedido}: escolha a nota fiscal (ZCP015 + FBL1N). "
                             "Só se fecha pedido com a nota lançada.")
    # série não conta: a nota é identificada só pelo número
    if _num_nf(nf_numero) in _notas_ja_usadas(numero_pedido, exceto_item_id=exceto_item_id):
        raise ErroFechamento(f"A NF {nf_numero} já está vinculada a outro fechamento.")
    nota = next((n for n in _notas_do_pedido(numero_pedido, desde, so_com_fatura=False)
                 if _num_nf(n["nf_numero"]) == _num_nf(nf_numero)), None)
    if nota is None:
        raise ErroFechamento(f"NF {nf_numero} não encontrada na ZCP015 como nota de bônus do "
                             f"pedido {numero_pedido} (nota só de valor, quantidade até "
                             f"{QTD_MAX_NOTA_BONUS:g}, emitida a partir de {_notas_desde(desde):%d/%m/%Y}).")
    if not nota["na_fbl1n"]:
        raise ErroFechamento(f"NF {nf_numero} está na ZCP015, mas ainda não está na FBL1N (fatura não "
                             f"lançada no contas a pagar do pedido {numero_pedido}). Importe a "
                             "FBL1N mais recente e tente de novo.")
    nota["diferenca"] = round(nota["nf_valor"] - valor_bruto, 2)
    nota["justificativa"] = (justificativa or "").strip()
    if abs(nota["diferenca"]) > TOLERANCIA_NF and not nota["justificativa"]:
        raise ErroFechamento(
            f"Pedido {numero_pedido}: a NF {nf_numero} difere {_moeda(nota['diferenca'], sinal=True)} "
            f"do bônus ({_moeda(valor_bruto)}). Informe uma justificativa.")
    return nota


def _sugerir_item(item):
    """Uma única candidata exata → NF_SUGERIDA; senão volta para
    AGUARDANDO_NF. Pedido já concluído não é tocado."""
    if item.status == "CONCLUIDO" or item.fechamento.status == "CANCELADO":
        return False
    exatas = [n for n in candidatas(item) if n["exata"]]
    if len(exatas) == 1:
        n = exatas[0]
        item.status = "NF_SUGERIDA"
        item.sug_nf_numero, item.sug_nf_serie = n["nf_numero"], n["nf_serie"]
        item.sug_nf_data, item.sug_nf_valor = n["nf_data"], n["nf_valor"]
    else:
        item.status = "AGUARDANDO_NF"
        item.sug_nf_numero = item.sug_nf_serie = ""
        item.sug_nf_data = item.sug_nf_valor = None
    item.save(update_fields=["status", "sug_nf_numero", "sug_nf_serie",
                             "sug_nf_data", "sug_nf_valor"])
    return item.status == "NF_SUGERIDA"


def sugerir_notas():
    """Roda a sugestão em todos os pedidos aguardando nota — chamada depois de
    cada importação da ZCP015. Devolve quantos ficaram com nota sugerida."""
    itens = (FechamentoBonificacaoPedido.objects
             .filter(status__in=("AGUARDANDO_NF", "NF_SUGERIDA"))
             .exclude(fechamento__status="CANCELADO")
             .select_related("fechamento"))
    sugeridos = 0
    with transaction.atomic(using=alias_escrita()):
        for item in itens:
            sugeridos += _sugerir_item(item)
    return sugeridos


# ── Vincular / desvincular / cancelar ───────────────────────────────────────

def vincular(item, nf_numero, nf_serie="", justificativa="", usuario=""):
    """Vincula a nota ao pedido. O valor e a data saem da ZCP015 — nunca do
    navegador —, e a nota tem de estar entre as candidatas do pedido."""
    if item.fechamento.status == "CANCELADO":
        raise ErroFechamento("Fechamento cancelado.")
    nota = _validar_nota(item.numero_pedido, item.valor_bruto, item.fechamento.data_inicio,
                         nf_numero, nf_serie, justificativa, exceto_item_id=item.pk)
    with transaction.atomic(using=alias_escrita()):
        item.nf_numero, item.nf_serie = nota["nf_numero"], nota["nf_serie"]
        item.nf_data = nota["nf_data"]
        item.nf_valor = nota["nf_valor"]
        item.justificativa = nota["justificativa"]
        item.vinculado_por, item.vinculado_em = usuario or "", timezone.now()
        item.status = "CONCLUIDO"
        item.sug_nf_numero = item.sug_nf_serie = ""
        item.sug_nf_data = item.sug_nf_valor = None
        item.save()
        item.fechamento.atualizar_status()
    return item


def desvincular(item):
    if item.fechamento.status == "CANCELADO":
        raise ErroFechamento("Fechamento cancelado.")
    with transaction.atomic(using=alias_escrita()):
        item.nf_numero = item.nf_serie = item.justificativa = item.vinculado_por = ""
        item.nf_data = item.nf_valor = item.vinculado_em = None
        item.status = "AGUARDANDO_NF"
        item.save()
        _sugerir_item(item)
        item.fechamento.atualizar_status()
    return item


def cancelar(fechamento, motivo, usuario=""):
    motivo = (motivo or "").strip()
    if not motivo:
        raise ErroFechamento("Informe o motivo do cancelamento.")
    if fechamento.status == "CANCELADO":
        raise ErroFechamento("Fechamento já cancelado.")
    fechamento.status = "CANCELADO"
    fechamento.motivo_cancelamento = motivo
    fechamento.cancelado_por, fechamento.cancelado_em = usuario or "", timezone.now()
    fechamento.save(update_fields=["status", "motivo_cancelamento", "cancelado_por",
                                   "cancelado_em"])
    return fechamento


PREFIXO_REABERTO = "Reaberto: "


def reabrir(fechamento, motivo, usuario=""):
    """Reabre o fechamento para corrigir (decisão do usuário, 16/11/2026).

    Reabrir = cancelar com o motivo marcado como reabertura: o histórico fica
    (quem, quando, por quê, quais notas), os pedidos e as notas ficam livres e
    a tela abre o fechamento do mesmo período de novo, com as notas que
    estavam escolhidas. Os valores são recalculados no novo fechamento — o
    bônus pode ter mudado desde então."""
    motivo = (motivo or "").strip()
    if not motivo:
        raise ErroFechamento("Informe o motivo da reabertura.")
    return cancelar(fechamento, PREFIXO_REABERTO + motivo, usuario=usuario)


def _reaberto(f):
    return f.status == "CANCELADO" and (f.motivo_cancelamento or "").startswith(PREFIXO_REABERTO)


# ── NF no relatório de bônus ────────────────────────────────────────────────

def notas_por_pedido(fornecedor_id):
    """Pedidos dos fechamentos não cancelados do fornecedor, para o relatório
    de bônus mostrar a NF lançada na linha do pedido dentro do mês:
    {nº pedido: [(data_inicio, data_fim, dados)]}."""
    mapa = {}
    for p in (FechamentoBonificacaoPedido.objects
              .filter(fechamento__fornecedor_id=fornecedor_id)
              .exclude(fechamento__status="CANCELADO")
              .select_related("fechamento")):
        f = p.fechamento
        mapa.setdefault(p.numero_pedido, []).append((f.data_inicio, f.data_fim, {
            "fechamento_id": f.id, "status": p.status, "nf_numero": p.nf_numero,
            "nf_data": p.nf_data, "nf_valor": p.nf_valor,
            "justificativa_sem_nf": p.justificativa_sem_nf}))
    return mapa


def nota_do_mes(mapa, numero_pedido, ano, mes):
    """O pedido no fechamento que cobre o mês (ano, mes), ou None."""
    import calendar
    inicio = date(ano, mes, 1)
    fim = date(ano, mes, calendar.monthrange(ano, mes)[1])
    for ini, fi, dados in mapa.get(numero_pedido, ()):
        if ini <= fim and fi >= inicio:
            return dados
    return None


def versao_cache(fornecedor_id):
    """Impressão digital dos fechamentos do fornecedor — entra na chave do
    HTML cacheado do relatório de bônus, que mostra a NF lançada.

    Sai do BANCO, não de um contador no cache: o cache em arquivo
    (core/cache_backend.py) não grava nada numa requisição que alterou dados
    — justamente a que fecha/vincula —, e é por máquina, então um fechamento
    feito em outra máquina não mexeria no contador desta. Um contador assim
    ficou parado em zero e a tela seguiu mostrando o relatório sem a NF
    (16/11/2026)."""
    import hashlib
    linhas = list(FechamentoBonificacaoPedido.objects
                  .filter(fechamento__fornecedor_id=fornecedor_id)
                  .order_by("id")
                  .values_list("id", "status", "nf_numero", "fechamento__status"))
    return hashlib.sha1(repr(linhas).encode()).hexdigest()[:12]


# ── Serialização ────────────────────────────────────────────────────────────

def _iso(v):
    return v.isoformat() if v else None


def item_json(p):
    return {
        "id": p.id, "contrato_id": p.contrato_id, "numero_contrato": p.numero_contrato,
        "numero_jur": p.numero_jur, "numero_pedido": p.numero_pedido, "filial": p.filial,
        "tipo_bonificacao": p.tipo_bonificacao, "entregue": p.entregue,
        "valor_bruto": p.valor_bruto, "valor_net": p.valor_net,
        "status": p.status, "status_label": p.get_status_display(),
        "nf_numero": p.nf_numero, "nf_serie": p.nf_serie, "nf_data": _iso(p.nf_data),
        "nf_valor": p.nf_valor, "nf_diferenca": p.nf_diferenca,
        "justificativa": p.justificativa, "justificativa_sem_nf": p.justificativa_sem_nf,
        "vinculado_por": p.vinculado_por,
        "vinculado_em": _iso(p.vinculado_em),
        "sug_nf_numero": p.sug_nf_numero, "sug_nf_serie": p.sug_nf_serie,
        "sug_nf_data": _iso(p.sug_nf_data), "sug_nf_valor": p.sug_nf_valor,
        "sug_diferenca": (round(p.sug_nf_valor - p.valor_bruto, 2)
                          if p.sug_nf_valor is not None else None),
    }


def _filtros_json(txt):
    try:
        d = json.loads(txt or "{}")
    except ValueError:
        return {}
    return d if isinstance(d, dict) else {}


def fechamento_json(f, com_pedidos=True):
    pedidos = list(f.pedidos.all())
    d = {
        "id": f.id, "fornecedor_id": f.fornecedor_id, "fornecedor": f.fornecedor.nome,
        "fornecedor_bp": f.fornecedor.bp, "exercicio": f.exercicio, "meses": f.meses,
        "data_inicio": _iso(f.data_inicio), "data_fim": _iso(f.data_fim),
        "periodo_rotulo": f.periodo_rotulo, "status": f.status,
        "status_label": "Reaberto" if _reaberto(f) else f.get_status_display(),
        "reaberto": _reaberto(f),
        # período e recorte do fechamento — a reabertura abre o novo nestes
        "filtros": _filtros_json(f.filtros),
        "total_bruto": f.total_bruto, "total_net": f.total_net,
        "observacoes": f.observacoes, "fechado_por": f.fechado_por,
        "fechado_em": _iso(f.fechado_em), "cancelado_por": f.cancelado_por,
        "cancelado_em": _iso(f.cancelado_em), "motivo_cancelamento": f.motivo_cancelamento,
        "qtd_pedidos": len(pedidos),
        "qtd_concluidos": sum(p.status == "CONCLUIDO" for p in pedidos),
        "qtd_sugeridos": sum(p.status == "NF_SUGERIDA" for p in pedidos),
        "valor_concluido": round(sum(p.valor_bruto for p in pedidos if p.status == "CONCLUIDO"), 2),
    }
    if com_pedidos:
        d["pedidos"] = [item_json(p) for p in pedidos]
    return d


def listar(fornecedor_id=None, status=None, exercicio=None, meses=None):
    qs = (FechamentoBonificacao.objects.select_related("fornecedor")
          .prefetch_related("pedidos"))
    if fornecedor_id:
        qs = qs.filter(fornecedor_id=fornecedor_id)
    if status == "PENDENTE":
        qs = qs.filter(status="AGUARDANDO_NF")
    elif status:
        qs = qs.filter(status=status)
    if exercicio:
        qs = qs.filter(exercicio=exercicio)
        if meses:
            # mesmo período da tela: fechamentos que se sobrepõem a ele
            from core.views.relatorio_fornecedor import corte_padrao
            inicio, fim = corte_padrao({"exercicio": exercicio, "periodo": meses})
            qs = qs.filter(data_inicio__lte=fim, data_fim__gte=inicio)
    fechs = [fechamento_json(f) for f in qs]
    ativos = [f for f in fechs if f["status"] != "CANCELADO"]
    return {
        "fechamentos": fechs,
        "totais": {
            "fechado": round(sum(f["total_bruto"] for f in ativos), 2),
            "concluido": round(sum(f["valor_concluido"] for f in ativos), 2),
            "pendente": round(sum(f["total_bruto"] - f["valor_concluido"] for f in ativos), 2),
            "qtd_aguardando": sum(f["status"] == "AGUARDANDO_NF" for f in fechs),
            "qtd_sugeridos": sum(f["qtd_sugeridos"] for f in ativos),
        },
    }
