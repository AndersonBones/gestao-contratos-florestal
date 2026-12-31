from datetime import date as _date

from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from django.core.cache import cache
from django.shortcuts import get_object_or_404
from django.db import connections, transaction
from core.db_router import alias_escrita, alias_leitura

from core.models import Projecao, ProjecaoFechamento, PedidoFilho, PedidoCustoMensal, ContratoJUR, MaterialEntrada, MaterialConversao, TarifaFrete, ProjecaoGrade, OrdemProducao, PrestacaoServicoAlvo
from core.views.bonus_engine import montar_bonus_map
from core.views.romaneios import zcp015_entregue_por_pedido_mes, _cache_key, CACHE_TTL_SEGUNDOS
from core.serializers import ProjecaoSerializer
from core.utils_lock import trava_operacao
from core.services.saldo_projecao import ajustar_contratos_dos_pedidos


def _grossup(v_net, aliq):
    """Bruto equivalente de um valor NET: v_net / (1 - aliq). Alíquota >= 1
    não tem gross-up seguro (divisão por zero/negativo) — devolve o próprio
    NET nesse caso, em vez de explodir ou inflar arbitrariamente."""
    return v_net / (1 - aliq) if aliq < 1 else v_net


def meses_fy(ano_base):
    return [(m, ano_base) for m in range(4, 13)] + [(m, ano_base + 1) for m in range(1, 4)]


def _fy_overlap_filter(ano_base):
    """
    Q para pedidos cujo período (data_inicio/data_fim) se sobrepõe ao FY de
    `ano_base` (abril do ano_base a março do ano seguinte) — mesmo critério
    usado pela grade (`fiscal_year`) e pelo export (`exportar_excel`), para as
    duas visões nunca divergirem sobre quais contratos aparecem numa safra.
    """
    from django.db.models import Q
    fy_ini = f"{ano_base}-04-01"
    fy_fim = f"{ano_base + 1}-03-31"
    return (
        Q(data_inicio__isnull=True) |
        Q(data_inicio__lte=fy_fim, data_fim__gte=fy_ini) |
        Q(data_inicio__lte=fy_fim, data_fim__isnull=True)
    )


def _tarifa_frete_map(cids, filiais, ml):
    """
    Retorna (avg_map, detail_map):
    - avg_map:    (contrato_id, filial, mes, ano) → média de preco das tarifas ativas
    - detail_map: (contrato_id, filial, mes, ano) → lista de dicts {modalidade, preco, data_inicio, data_fim}

    Cacheada por (cids, filiais, ml) — TarifaFrete é cadastro pequeno, mas
    ainda é 1 query a mais por carregamento de Projeção de Compra; invalidada
    por core/views/tabela_frete.py ao criar/editar/excluir uma tarifa.
    """
    key = _cache_key("tarifa_frete_map", cids, filiais, ml)
    cached = cache.get(key)
    if cached is not None:
        return cached

    sums   = {}
    counts = {}
    detail = {}
    for t in TarifaFrete.objects.filter(contrato_id__in=cids, filial__in=filiais):
        t_ini = t.data_inicio.year * 12 + t.data_inicio.month
        t_fim = t.data_fim.year   * 12 + t.data_fim.month
        for mes, ano in ml:
            if t_ini <= ano * 12 + mes <= t_fim:
                key_mes = (t.contrato_id, t.filial, mes, ano)
                sums[key_mes]   = sums.get(key_mes, 0.0) + t.preco
                counts[key_mes] = counts.get(key_mes, 0) + 1
                detail.setdefault(key_mes, []).append({
                    "modalidade":  t.modalidade,
                    "preco":       t.preco,
                    "data_inicio": t.data_inicio.strftime("%d/%m/%Y"),
                    "data_fim":    t.data_fim.strftime("%d/%m/%Y"),
                })
    avg_map = {k: sums[k] / counts[k] for k in sums}
    resultado = (avg_map, detail)
    cache.set(key, resultado, CACHE_TTL_SEGUNDOS)
    return resultado


def _prestacao_map(cids, ml):
    """
    Preço de COLHEITA e ESTRADAS vindo do cadastro de Prestação de Serviço.

    Retorna (preco_map, detail_map):
    - preco_map:  (contrato_compra_id, tipo, mes, ano) → preço R$/m³
    - detail_map: mesma chave → dict {prestador, numero_contrato, preco, vigência}, p/ tooltip

    É o gêmeo de `_tarifa_frete_map` para os dois elementos que não tinham
    fonte de preço por vigência nenhuma — mesma vigência POR MÊS (o dia é
    ignorado: contrato que começa em 28/03 cobre março inteiro) e mesmo cache,
    invalidado por core/views/prestacao_servico.py a cada escrita.

    Diferença consciente em relação ao frete: não há dimensão de FILIAL.
    Colheita e estrada acontecem na fazenda, não no destino — a chave é o
    contrato de compra, não (contrato, filial).

    Sobreposição vira MÉDIA SIMPLES, como no frete: mais de um contrato de
    prestação pode cobrir o mesmo (contrato de compra, tipo) no mesmo período
    (dois prestadores dividindo o serviço — liberado em 11/2026; antes o
    serializer recusava e aqui vencia o de início mais recente). O detalhe do
    mês traz a lista em `contratos` para o tooltip mostrar de onde veio a média.
    """
    key = _cache_key("prestacao_map", cids, ml)
    cached = cache.get(key)
    if cached is not None:
        return cached

    por_chave = {}
    qs = (PrestacaoServicoAlvo.objects
          .filter(contrato_compra_id__in=cids, contrato_prestacao__ativo=True)
          .select_related("contrato_prestacao__prestador")
          .order_by("contrato_prestacao__data_inicio", "contrato_prestacao_id"))
    for alvo in qs:
        cp = alvo.contrato_prestacao
        preco = cp.preco_do_tipo(alvo.tipo)
        if preco is None:
            continue
        ini = cp.data_inicio.year * 12 + cp.data_inicio.month
        fim = cp.data_fim.year   * 12 + cp.data_fim.month
        for mes, ano in ml:
            if not (ini <= ano * 12 + mes <= fim):
                continue
            por_chave.setdefault((alvo.contrato_compra_id, alvo.tipo, mes, ano), []).append({
                "prestador":       cp.prestador.nome,
                "numero_contrato": cp.numero_contrato or "",
                "preco":           preco,
                "data_inicio":     cp.data_inicio.strftime("%d/%m/%Y"),
                "data_fim":        cp.data_fim.strftime("%d/%m/%Y"),
            })

    preco_map, detail = {}, {}
    for k, itens in por_chave.items():
        media = sum(i["preco"] for i in itens) / len(itens)
        preco_map[k] = media
        if len(itens) == 1:
            detail[k] = {**itens[0], "contratos": itens}
        else:
            detail[k] = {
                "prestador":       " / ".join(i["prestador"] for i in itens),
                "numero_contrato": " / ".join(i["numero_contrato"] for i in itens if i["numero_contrato"]),
                "preco":           media,
                "data_inicio":     itens[0]["data_inicio"],
                "data_fim":        itens[-1]["data_fim"],
                "contratos":       itens,
            }

    resultado = (preco_map, detail)
    cache.set(key, resultado, CACHE_TTL_SEGUNDOS)
    return resultado


def _materiais_cache():
    """
    (mat_nomes, fat_map) — MaterialEntrada/MaterialConversao são cadastro
    pequeno e quase estático; cacheado com chave fixa, invalidado por
    core/views/materiais.py ao criar/editar/excluir um material.
    """
    key = "materiais_cache"
    cached = cache.get(key)
    if cached is not None:
        return cached
    mat_nomes = {m.codigo: m.descricao for m in MaterialEntrada.objects.all()}
    fat_map   = {m.codigo: m.fator_conversao for m in MaterialConversao.objects.all()}
    resultado = (mat_nomes, fat_map)
    cache.set(key, resultado, CACHE_TTL_SEGUNDOS)
    return resultado


def _jur_fazenda_cache():
    """
    Mapa JUR → fazenda (fallback nome_fomentado) — cacheado com chave fixa,
    invalidado por core/views/florestal.py ao criar/editar/excluir um JUR.
    """
    key = "jur_fazenda_cache"
    cached = cache.get(key)
    if cached is not None:
        return cached
    resultado = {
        j.numero_jur: j.fazenda or j.nome_fomentado
        for j in ContratoJUR.objects.all()
        if j.fazenda or j.nome_fomentado
    }
    cache.set(key, resultado, CACHE_TTL_SEGUNDOS)
    return resultado


# ── Mês fechado é imutável ───────────────────────────────────────────────────
# Regra de negócio: nada pode ser alterado num pedido/mês FECHADO — só depois de
# "Reabrir". A unidade é o (pedido, mês), NUNCA o mês da grade: `fechar_mes` pula
# o pedido sem volume e sem custo no mês, e pedido que entrou na grade depois do
# fechamento nunca foi marcado, então todo mês "fechado" tem pedidos abertos
# dentro (eram 107 pedido/mês no FY 2026). Tratar o mês como unidade travava a
# projeção de quem nunca fechou — e, do outro lado, deixava passar escrita em
# pedido fechado de um mês "aberto".
#
# As três operações que existem PARA mexer no fechamento são exceções e não
# passam por aqui: `fechar_mes`, `reabrir_mes` e `recalcular_realizados`.
HTTP_MES_FECHADO = 409
_MSG_MES_FECHADO = "Mês fechado para este pedido — reabra o mês para editar."


def _meses_fechados_de(pid, pares_mes_ano):
    """
    Subconjunto de `pares_mes_ano` [(mes, ano), ...] em que o pedido `pid` está
    com a Projecao fechada. Uma query só, para o caller não pagar N.
    """
    if not pares_mes_ano:
        return set()
    return set(
        Projecao.objects.filter(
            pedido_filho_id=pid, fechado=True,
            mes__in={m for m, _a in pares_mes_ano},
            ano__in={a for _m, a in pares_mes_ano},
        ).values_list("mes", "ano")
    ) & set(pares_mes_ano)


def _bloqueio_mes_fechado(pid, mes, ano):
    """
    Response 409 quando o pedido/mês está fechado, senão None — para a view usar
    como `if (r := _bloqueio_mes_fechado(...)): return r`.
    """
    try:
        chave = [(int(mes), int(ano))]
    except (TypeError, ValueError):
        return None       # mes/ano inválidos: deixa a view tratar como já trata
    if _meses_fechados_de(pid, chave):
        return Response(
            {"detail": _MSG_MES_FECHADO, "mes": int(mes), "ano": int(ano), "mes_fechado": True},
            status=HTTP_MES_FECHADO,
        )
    return None


@api_view(["GET", "POST"])
def lista(request):
    if request.method == "GET":
        qs = Projecao.objects.all()
        if request.GET.get("pedido_filho_id"):
            qs = qs.filter(pedido_filho_id=request.GET["pedido_filho_id"])
        if request.GET.get("ano"):
            qs = qs.filter(ano=request.GET["ano"])
        return Response(ProjecaoSerializer(qs, many=True).data)
    pid = request.data.get("pedido_filho_id")
    if not PedidoFilho.objects.filter(pk=pid).exists():
        return Response({"detail": "Pedido não encontrado"}, status=404)
    if (r := _bloqueio_mes_fechado(pid, request.data.get("mes"), request.data.get("ano"))):
        return r
    p, _ = Projecao.objects.update_or_create(
        pedido_filho_id=pid, ano=request.data.get("ano"), mes=request.data.get("mes"),
        defaults={"volume_m3": request.data.get("volume_m3", 0)},
    )
    ajustar_contratos_dos_pedidos([p.pedido_filho_id])
    p.refresh_from_db()
    return Response(ProjecaoSerializer(p).data, status=201)


@api_view(["PATCH"])
def atualizar(request, pk):
    p = get_object_or_404(Projecao, pk=pk)
    # A própria linha já diz se está fechada — não precisa da query do helper.
    if p.fechado:
        return Response(
            {"detail": _MSG_MES_FECHADO, "mes": p.mes, "ano": p.ano, "mes_fechado": True},
            status=HTTP_MES_FECHADO,
        )
    p.volume_m3 = request.data.get("volume_m3", p.volume_m3)
    p.save()
    ajustar_contratos_dos_pedidos([p.pedido_filho_id])
    p.refresh_from_db()
    return Response(ProjecaoSerializer(p).data)


@api_view(["POST"])
def bulk(request, pedido_filho_id):
    """
    Salva volumes + preços de elementos em bulk.
    Body: [{ mes, ano, volume_m3,
             custos:  [{tipo_custo, preco}],
             valores: [{tipo_custo, valor_total}],   # custo do mês em R$ cheio
             congelar: bool }]

    `valores` grava PedidoCustoMensal.valor_total — o custo do mês que não é
    preço por m³ (colheita de mês sem entrega, frete de acerto, estorno).

    `congelar` marca os elementos em Projecao.custos_fechados, dizendo que o
    valor gravado já é NET (é o realizado do KOB1, líquido de PIS/COFINS no
    SAP), para _custo_mes_pedido não descontar a alíquota de novo. Só o
    FECHAMENTO usa isso: o modal de projeção retroativa, que grava em mês
    ABERTO, converte o NET para bruto equivalente antes de enviar e NÃO
    congela — em mês aberto o custo é cadastro comum e editável, e uma marca de
    congelado ali travava a edição e suprimia a TarifaFrete do mês.

    Pedido/mês FECHADO é recusado com 409 (ver _bloqueio_mes_fechado): a única
    forma de alterá-lo é reabrir antes.
    """
    pedido = get_object_or_404(PedidoFilho, pk=pedido_filho_id)
    saved_vol = saved_custo = saved_valor = 0

    # Uma query só para o lote inteiro; recusa tudo se QUALQUER item cair em mês
    # fechado — gravar metade de um bulk deixaria a tela fora de sincronia com o
    # banco sem que o usuário soubesse qual metade entrou.
    pares = []
    for item in request.data:
        try:
            pares.append((int(item["mes"]), int(item["ano"])))
        except (KeyError, TypeError, ValueError):
            return Response({"detail": "mes e ano obrigatórios em cada item"}, status=400)
    if (fechados := _meses_fechados_de(pedido_filho_id, pares)):
        return Response(
            {"detail": _MSG_MES_FECHADO, "mes_fechado": True,
             "meses": sorted(f"{m:02d}/{a}" for m, a in fechados)},
            status=HTTP_MES_FECHADO,
        )

    with transaction.atomic(using=alias_escrita()):
        for item in request.data:
            mes = item["mes"]; ano = item["ano"]

            for custo in item.get("custos", []):
                PedidoCustoMensal.objects.update_or_create(
                    pedido_filho=pedido, ano=ano, mes=mes,
                    tipo_custo=custo["tipo_custo"],
                    defaults={"preco": custo["preco"]},
                )
                saved_custo += 1

            congelados = set()
            for v in item.get("valores", []):
                # preco fica 0.0: o montante é a fonte do R$ desse elemento no
                # mês, e deixar um preço unitário junto somaria duas vezes.
                PedidoCustoMensal.objects.update_or_create(
                    pedido_filho=pedido, ano=ano, mes=mes,
                    tipo_custo=v["tipo_custo"],
                    defaults={"preco": 0.0, "valor_total": float(v["valor_total"])},
                )
                congelados.add(v["tipo_custo"])
                saved_valor += 1

            if "volume_m3" in item or congelados:
                proj, criada = Projecao.objects.get_or_create(
                    pedido_filho_id=pedido_filho_id, ano=ano, mes=mes,
                    defaults={"volume_m3": item.get("volume_m3", 0.0)},
                )
                if not criada and "volume_m3" in item:
                    proj.volume_m3 = item["volume_m3"]
                if congelados and item.get("congelar"):
                    # Preserva o que já estava congelado — reescrever a lista
                    # inteira liberaria elementos fechados antes.
                    atual = set(filter(None, (proj.custos_fechados or "").split(",")))
                    proj.custos_fechados = ",".join(sorted(atual | congelados))
                proj.save()
                if "volume_m3" in item:
                    saved_vol += 1

    # Saldo á Projetar nunca negativo: corta o excesso do último mês projetado
    # (ver core/services/saldo_projecao.py). `ajustes` diz à tela o que mudou.
    ajustes = ajustar_contratos_dos_pedidos([pedido.id]) if saved_vol else []
    return Response({"ok": True, "volumes": saved_vol,
                     "custos": saved_custo, "valores": saved_valor, "ajustes": ajustes})


@api_view(["POST"])
def salvar_fechamento(request, pedido_filho_id):
    """Grava a "Projeção de fechamento" de um mês (ProjecaoFechamento).
    Body: {mes, ano, valor}; valor vazio ou zero apaga. Só acompanhamento: não
    toca na Projecao nem no que ela alimenta (corte do saldo, bônus, custos)."""
    pedido = get_object_or_404(PedidoFilho, pk=pedido_filho_id)
    try:
        mes, ano = int(request.data.get("mes")), int(request.data.get("ano"))
        if not 1 <= mes <= 12:
            raise ValueError
    except (TypeError, ValueError):
        return Response({"detail": "Mês/ano inválido."}, status=400)
    bruto = request.data.get("valor")
    try:
        valor = float(bruto) if bruto not in (None, "") else 0.0
    except (TypeError, ValueError):
        return Response({"detail": "Volume inválido."}, status=400)
    if valor < 0:
        return Response({"detail": "O volume não pode ser negativo."}, status=400)
    if valor <= 0:
        ProjecaoFechamento.objects.filter(pedido_filho=pedido, mes=mes, ano=ano).delete()
    else:
        ProjecaoFechamento.objects.update_or_create(
            pedido_filho=pedido, mes=mes, ano=ano, defaults={"volume_m3": round(valor, 3)})
    cache.clear()
    return Response({"mes": mes, "ano": ano, "volume_m3": round(valor, 3) if valor > 0 else None})


@api_view(["POST"])
def salvar_campo(request, pedido_filho_id):
    """
    Auto-save de um único campo (debounce).
    Body: { mes, ano, tipo: 'VOLUME'|'FRETE'|'COLHEITA'|..., valor, modo? }

    `modo='VALOR'` grava o custo do mês em R$ cheio (valor_total) em vez do
    preço por m³ — é como a tela edita mês de custo sem volume. Valor vazio
    (None/"") apaga o montante e devolve o elemento ao preço unitário.

    Pedido/mês FECHADO é recusado com 409 — inclusive no ramo `modo='VALOR'`,
    que além de gravar ainda descongelava o elemento em custos_fechados.
    """
    pedido = get_object_or_404(PedidoFilho, pk=pedido_filho_id)
    mes  = request.data.get("mes")
    ano  = request.data.get("ano")
    tipo = request.data.get("tipo")
    val  = request.data.get("valor", 0)
    modo = request.data.get("modo") or "PRECO"

    if (r := _bloqueio_mes_fechado(pedido_filho_id, mes, ano)):
        return r

    if tipo == "VOLUME":
        p, _ = Projecao.objects.update_or_create(
            pedido_filho=pedido, ano=ano, mes=mes,
            defaults={"volume_m3": float(val)},
        )
        # Saldo á Projetar nunca negativo: corta o excesso do último mês
        # projetado (ver core/services/saldo_projecao.py) — pode ser este
        # mesmo mês, então `valor` é o que ficou gravado.
        ajustes = ajustar_contratos_dos_pedidos([pedido.id])
        p.refresh_from_db()
        return Response({"ok": True, "tipo": "VOLUME", "valor": p.volume_m3, "ajustes": ajustes})
    # Editado à mão deixa de ser "congelado ao realizado": o valor digitado é
    # bruto como qualquer outro cadastro, e seguir congelado o trataria como
    # já-NET (ver _custo_mes_pedido), inflando o custo em ~9%. Vale para os DOIS
    # modos — só o de montante desfazia a marca, e um preço digitado por cima de
    # um elemento congelado continuava sendo lido como NET.
    def _descongelar(elem):
        proj = Projecao.objects.filter(pedido_filho=pedido, ano=ano, mes=mes).first()
        if proj and proj.custos_fechados:
            restantes = [e for e in proj.custos_fechados.split(",") if e and e != elem]
            if len(restantes) != len(proj.custos_fechados.split(",")):
                proj.custos_fechados = ",".join(sorted(restantes))
                proj.save(update_fields=["custos_fechados"])

    if modo == "VALOR":
        vazio = val is None or val == ""
        cm, _ = PedidoCustoMensal.objects.update_or_create(
            pedido_filho=pedido, ano=ano, mes=mes, tipo_custo=tipo,
            defaults={"preco": 0.0, "valor_total": None if vazio else float(val)},
        )
        _descongelar(tipo)
        return Response({"ok": True, "tipo": tipo, "modo": "VALOR", "valor": cm.valor_total})
    else:
        cm, _ = PedidoCustoMensal.objects.update_or_create(
            pedido_filho=pedido, ano=ano, mes=mes, tipo_custo=tipo,
            defaults={"preco": float(val), "valor_total": None},
        )
        _descongelar(tipo)
        return Response({"ok": True, "tipo": tipo, "valor": cm.preco})


def _bonus_map_do_contrato(pedidos, ml, meses, anos, proj_map, real_map, overlap_q=None):
    """
    Bônus é cláusula do CONTRATO: a meta olha o volume do contrato INTEIRO,
    todas as filiais — nunca só os pedidos que o filtro da tela deixou passar.

    Sem isto, filtrar a tela por filial encolhia a base de acumulação e o bônus
    sumia. Caso real (contrato 34, PICA PAU MADEIRAS, MENSAL, meta 1.000 m³/mês,
    R$ 15,00/m³) em dez/2026: 488,8 m³ na filial 1001 + 800,0 na 1002 = 1.288,8,
    que alcança a meta; filtrando por qualquer uma das duas, nenhuma alcança
    sozinha e o bônus ia a zero. Efeito colateral disso: a soma das filiais não
    fechava com "Todas as filiais", e o COGS (que chama `fiscal_year` sem
    filtro) mostrava ~1 a 2 R$/m³ mais que a tela filtrada.

    `_bonus_mensal` distribui `preco_bonificacao` uniforme por m³ a todo pedido
    com volume, então o valor POR PEDIDO fica invariante ao filtro depois desta
    correção — que é o que permite às outras telas simplesmente reaproveitá-lo.
    VOLUME_ACUMULADO e FIM_CONTRATO já buscavam o histórico completo dentro de
    `montar_bonus_map`; só MENSAL dependia da lista recebida.

    `overlap_q`: o mesmo filtro de sobreposição de safra que o chamador usou pra
    montar `pedidos` (uma safra em `fiscal_year`, união das safras no Excel em
    modo "todas") — o conjunto do bônus tem de cobrir as mesmas safras, só sem
    o recorte de filial/material/etc.

    Sem filtro na tela, `pedidos` já é o conjunto completo e nada é recarregado.
    """
    cids = list({p.contrato_id for p in pedidos})
    qs_bonus = PedidoFilho.objects.select_related("contrato").filter(contrato_id__in=cids)
    if overlap_q is not None:
        qs_bonus = qs_bonus.filter(overlap_q)
    pedidos_bonus = list(qs_bonus)
    if {p.id for p in pedidos_bonus} == {p.id for p in pedidos}:
        return montar_bonus_map(pedidos, proj_map, real_map, ml)

    pids_b = [p.id for p in pedidos_bonus]
    proj_b = {
        (pr.pedido_filho_id, pr.mes, pr.ano): pr.volume_m3
        for pr in Projecao.objects.filter(
            pedido_filho_id__in=pids_b, mes__in=meses, ano__in=anos)
    }
    return montar_bonus_map(pedidos_bonus, proj_b, _realizado_bulk(pids_b, ml), ml)


def _custo_mes_pedido(p, c, mes, ano, elementos, proj_map, real_map, cm_map,
                       tarifa_frete_map, bonus_map, hoje, custos_fechados_map=None,
                       fechado_map=None, cmv_map=None,
                       prestacao_map=None):
    """
    Calcula volume e custo (bruto/NET) de um pedido num mês, aplicando as regras de
    negócio centrais da Projeção de Compra: MATERIAL/COLHEITA/ESTRADAS/OUTROS/
    BONIFICACAO sempre do cadastro (PedidoCustoMensal); FRETE com a tarifa vigente
    sempre vencendo sobre o PedidoCustoMensal; um elemento com
    PedidoCustoMensal.valor_total preenchido sai da conta unitária e entra no R$
    do mês pelo valor cheio (`cmv_map`), o que é a única forma de representar
    custo de mês sem volume — menos o FRETE de mês ABERTO, que fica com os dois
    (a tarifa vigente por m³ e o montante somando por fora), senão a tarifa
    cadastrada some da tela e o volume projetado no mês não custeia frete;
    volume sempre é o valor gravado em
    Projecao.volume_m3 — "Fechar Mês" grava o realizado (KOB1) nele; enquanto isso
    não for refeito, o número não muda, mesmo que o KOB1 seja corrigido depois
    (retrato estável); "Reabrir" + editar volume também grava ali, então funciona
    de verdade; bonificação do bonus_engine (vence sobre o manual se maior, exceto
    em mês fechado — ver `fechado_map`). Usada por `fiscal_year` (grade) e por
    `export_projecoes.exportar_excel` (Excel), para os dois nunca divergirem.

    FONTE CANÔNICA do custo projetado, e desde 07/09/2026 a ÚNICA — não há
    mais nenhuma segunda implementação da regra no projeto. Os consumidores
    (o COGS também era, até a tela ser removida em 14/11/2026):

      * Excel — chamando esta função direto (export_projecoes.py)
      * Gestão de Custos de Entrada — chamando direto também
        (core/views/analises.py::_agregar e o loop de `evolucao`)

    Gestão de Custos era a exceção, com um `_precos_proj` próprio; as duas
    telas divergiam R$ 5,44 mi no FY 2026 (bônus com base diferente,
    `_elementos_ativos` não aplicado e o volume decidido pelo calendário).
    Ao mudar regra de custo aqui, a mudança chega às três telas de uma vez —
    é justamente o ponto de existir uma fonte só.

    custos_fechados_map: (pedido_filho_id, mes, ano) -> set(elementos) congelados
    ao realizado por "Fechar Mês" (ver Projecao.custos_fechados). Para um elemento
    congelado, o valor gravado em PedidoCustoMensal passa a vencer qualquer outra
    fonte (TarifaFrete p/ FRETE) — é a única forma de "puxar do realizado" ficar
    visível de fato para esse elemento.

    A PRESENÇA da chave é informação por si só: significa que aquele fechamento
    PEDIU para congelar custos, mesmo que o conjunto tenha saído vazio (nenhum
    elemento pedido tinha lançamento no KOB1). Chave ausente = mês fechado só do
    VOLUME, e aí os custos seguem o cadastro (ver o zeramento mais abaixo). Quem
    monta o mapa precisa, portanto, incluir a linha com `congelar_custos=True` e
    `custos_fechados` vazio — são coisas diferentes e o frozenset sozinho não
    distingue. O valor gravado para um elemento
    congelado é o NET realizado do KOB1 (sem conversão para bruto) — KOB1.valor
    já vem líquido de PIS/COFINS do SAP, então esse elemento entra em custo_net
    sem descontar a alíquota de novo (só os demais elementos, de fato brutos,
    passam por `v * (1 - aliquota)`). `custos_bruto_exib`/`custo_unit_bruto_exib`
    são só para o toggle "Preço: Bruto" da tela/Excel — um bruto equivalente
    (`v / (1 - aliquota)`) calculado de volta a partir do NET congelado, sem
    afetar `custo_net`/`total_net_rs` (o cálculo financeiro real).

    fechado_map: (pedido_filho_id, mes, ano) -> bool (Projecao.fechado). O bônus
    pago é lançado no SAP embutido no realizado de MATERIAL (não existe elemento
    contábil BONIFICACAO) — então, uma vez fechado o mês, o bônus calculado pelo
    bonus_engine nunca mais deve ser somado por cima, independente de quais
    elementos foram selecionados ao fechar.
    """
    vol = proj_map.get((p.id, mes, ano), 0.0)
    cmv_map = cmv_map or {}
    prestacao_map = prestacao_map or {}
    cf_map = custos_fechados_map or {}
    fechados = cf_map.get((p.id, mes, ano), frozenset())
    congelou_custos = (p.id, mes, ano) in cf_map
    is_fechado = (fechado_map or {}).get((p.id, mes, ano), False)

    # Elemento travado por "Fechar Mês" (`fechados`) entra mesmo se não fizer
    # parte de `elementos` (_elementos_ativos do contrato) — "Fechar Mês"
    # congela qualquer elemento com valor real no KOB1, sem checar
    # tem_frete/tem_colheita/etc.; se descartássemos aqui, o valor ficaria
    # gravado e travado em Projecao.custos_fechados mas nunca somado em tela
    # nenhuma (Gestão de Custos consome esta mesma função, então herda a
    # decisão tomada aqui).
    # Elemento com montante gravado (cmv_map) entra pela mesma razão que o
    # congelado: é registro explícito daquele mês. Descartá-lo por não constar
    # de `tem_colheita`/`tem_frete` faria o R$ existir no banco e não na tela.
    # Elemento coberto pela tabela de Prestação de Serviço entra mesmo sem o
    # flag do contrato (`tem_colheita`/`tem_estradas`, ver _elementos_ativos):
    # cadastrar o contrato de prestação apontando para este contrato de compra
    # já é a declaração de que o elemento existe. Sem isto o preço ficaria
    # cadastrado e nunca apareceria em tela nenhuma.
    elementos_efetivos = [
        e for e in ("MATERIAL", "FRETE", "COLHEITA", "ESTRADAS", "OUTROS", "BONIFICACAO")
        if e in elementos or e in fechados or (p.id, mes, ano, e) in cmv_map
           or (c.id, e, mes, ano) in prestacao_map
    ]

    # Elementos cujo custo do mês está gravado em VALOR TOTAL
    # (PedidoCustoMensal.valor_total) saem da conta unitária e entram direto no
    # R$ do mês. Sem isto, mês com volume zero devolve R$ 0 por construção
    # (total_net_rs = vol × custo_net) e o realizado do SAP fica invisível aqui.
    valores = {}
    custos = {}
    frete_sem_cadastro = False
    # Elementos cujo preço veio da tabela de Prestação de Serviço neste mês —
    # a grade usa isto para travar a célula, como já faz com o FRETE (que vem
    # da TarifaFrete e nunca foi editável).
    prestacao_elems = set()
    for elem in elementos_efetivos:
        # Montante ZERO não é "custo cheio de R$ 0", é ausência de custo: tratar
        # como montante válido tirava o elemento da conta unitária e, com ele, o
        # preço de CADASTRO — o elemento sumia da tela inteira, sem unitário e
        # sem valor. Era o caso do contrato 4600000694 em ago/2026, cuja
        # COLHEITA tinha R$ 35,00/m³ cadastrados em Prestação de Serviço e não
        # aparecia em lugar nenhum, porque o fechamento havia gravado
        # valor_total = 0,00 naquele elemento (14 registros, todos de agosto:
        # 7 OUTROS, 4 ESTRADAS, 3 COLHEITA). Financeiramente nada muda — o
        # elemento já valia R$ 0 —, mas o preço volta a aparecer e volta a
        # multiplicar o volume que alguém venha a projetar ali.
        montante = cmv_map.get((p.id, mes, ano, elem)) or None
        if montante is not None:
            valores[elem] = float(montante)
            # O montante tira o elemento da conta unitária — menos FRETE de mês
            # ABERTO, que tem fonte de projeção própria (TarifaFrete) e não
            # depende de cadastro mensal. Sem esta exceção, gravar o frete
            # realizado de um mês sem volume apagava da tela o R$/m³ da tarifa
            # vigente (linha "Frete" em branco, com o mês aberto) e o volume que
            # o usuário viesse a projetar ali não custeava frete nenhum. O
            # montante segue somando por fora (total_net_rs = vol × unitário +
            # montante), então o R$ do mês só muda depois que alguém projetar
            # volume — mês com montante de frete tem volume zero por construção
            # (`fechar_mes`/`bulk` só gravam valor cheio quando não há volume).
            # Mês FECHADO fica de fora: ali o realizado é a verdade e o retrato
            # não se mexe.
            if elem != "FRETE" or is_fechado:
                continue
        if elem == "MATERIAL":
            override_mat = cm_map.get((p.id, mes, ano, "MATERIAL"))
            custos["MATERIAL"] = override_mat if override_mat is not None else float(c.preco_material or 0)
        elif elem == "BONIFICACAO":
            custos["BONIFICACAO"] = cm_map.get((p.id, mes, ano, "BONIFICACAO"), 0.0)
        elif elem == "FRETE":
            # Com montante gravado, o `preco` do PedidoCustoMensal é o 0.0 que
            # `bulk`/`fechar_mes` gravam junto do valor_total ("o montante é a
            # fonte do R$ desse elemento no mês") — placeholder, não override.
            # Lê-lo como override zeraria o frete justamente no mês que a
            # exceção acima veio destravar.
            override_frete = None if montante is not None else cm_map.get((p.id, mes, ano, "FRETE"))
            tarifa_val = tarifa_frete_map.get((c.id, p.filial, mes, ano))
            if "FRETE" in fechados and override_frete is not None:
                custos["FRETE"] = override_frete
            else:
                custos["FRETE"] = (
                    tarifa_val if tarifa_val is not None
                    else (override_frete if override_frete is not None else 0.0)
                )
            frete_sem_cadastro = override_frete is None and tarifa_val is None
        elif elem in ("COLHEITA", "ESTRADAS"):
            # Espelha o ramo do FRETE acima: a tabela de cadastro
            # (Prestação de Serviço) vence o PedidoCustoMensal digitado —
            # EXCETO em mês fechado, onde o valor congelado é o realizado do
            # KOB1 e tem de continuar valendo. Sem essa cláusula o "Fechar Mês"
            # para de funcionar nestes dois elementos.
            override_serv = None if montante is not None else cm_map.get((p.id, mes, ano, elem))
            tabela_serv   = prestacao_map.get((c.id, elem, mes, ano))
            if elem in fechados and override_serv is not None:
                custos[elem] = override_serv
            else:
                custos[elem] = (
                    tabela_serv if tabela_serv is not None
                    else (override_serv if override_serv is not None else 0.0)
                )
                if tabela_serv is not None:
                    prestacao_elems.add(elem)
        else:
            custos[elem] = cm_map.get((p.id, mes, ano, elem), 0.0)

    # Mês FECHADO é retrato do REALIZADO: um elemento sem lançamento no KOB1 —
    # nem congelado por "Fechar Mês" (`fechados`), nem com montante gravado
    # (`cmv_map`) — não pode voltar a custar pelo CADASTRO (TarifaFrete,
    # Prestação de Serviço, preço do contrato). Zera.
    #
    # Sem isto o FRETE era o furo: "Fechar Mês" só congela elemento que TEM
    # valor no KOB1, e o frete realizado costuma estar concentrado em poucos
    # pedidos — todos os demais caíam no ramo da tarifa vigente e voltavam a
    # custar preço de cadastro num mês já encerrado. Em 1002/Resíduo Florestal/
    # ago-2026 isso dava 54,82 R$/m³ de frete contra os 37,91 do KOB1
    # (R$ 1,69 mi a mais), e era o que fazia Projeção de Compra mostrar 131,70
    # onde Gestão de Custos de Entrada mostrava 116,35 de realizado. Refechar o
    # mês não resolvia: não há o que congelar onde o KOB1 não tem lançamento.
    #
    # Decisão do usuário (20/09/2026), válida para todos os meses já fechados:
    # mês fechado mostra o que aconteceu, não o que o cadastro previa.
    #
    # Ressalva de 29/09/2026: só vale para fechamento que PEDIU custos. Fechar
    # sem marcar nenhum elemento passou a significar "iguale só o VOLUME ao
    # realizado" — ali não há retrato de custo a preservar, e zerar mostraria
    # R$ 0,00 no lugar do cadastro, pior que o problema original. `cf_map` traz
    # essa intenção na presença da chave (Projecao.congelar_custos); os meses
    # fechados antes desta mudança foram todos marcados no backfill da migration
    # 0088, então continuam zerando exatamente como zeravam.
    if is_fechado and congelou_custos:
        for elem in list(custos):
            if elem not in fechados and (p.id, mes, ano, elem) not in cmv_map:
                custos[elem] = 0.0

    bonus_calc = bonus_map.get((p.id, mes, ano), 0.0)
    if not is_fechado and bonus_calc > custos.get("BONIFICACAO", 0.0):
        custos["BONIFICACAO"] = bonus_calc
    custo_material_puro = custos.get("MATERIAL", 0.0)

    # Elementos em `fechados` vêm gravados a partir do realizado KOB1, que já é
    # NET (desconto de PIS/COFINS já aplicado no SAP) — não descontar a alíquota
    # de novo, senão o custo desse elemento é netado duas vezes.
    #
    # Num elemento que tem montante, porém, o congelamento é do MONTANTE — o
    # unitário, quando existe ali, é o frete da tarifa vigente destravado acima,
    # bruto como qualquer cadastro. Tratá-lo como já-NET pelo `fechados` do
    # montante deixaria o R$/m³ do frete ~9% acima do devido.
    fechados_unit = frozenset(e for e in fechados if (p.id, mes, ano, e) not in cmv_map)
    custos_net = {e: (v if e in fechados_unit else v * (1 - c.aliquota_elemento(e))) for e, v in custos.items()}
    custo_bruto  = sum(custos.values())
    custo_net    = sum(custos_net.values())
    # Mesma regra de alíquota do preço unitário: elemento congelado já vem NET
    # do KOB1, os demais são brutos e netam aqui.
    valores_net = {e: (v if e in fechados else v * (1 - c.aliquota_elemento(e))) for e, v in valores.items()}
    valor_mes_net = sum(valores_net.values())
    # `custo_net` continua sendo R$/m³ só da parte unitária — quem precisa do
    # dinheiro do mês usa total_net_rs (ou soma valor_mes_net por fora, que é o
    # que o front faz para poder trocar o volume por vol_real sem escalar o
    # montante).
    total_net_rs = vol * custo_net + valor_mes_net

    # "Bruto equivalente" de EXIBIÇÃO para elementos travados ao realizado: eles
    # já são NET (custos[e] acima) — para o toggle "Preço: Bruto" mostrar algo
    # diferente do NET, grosseia de volta (net / (1 - aliquota)), só pra tela/
    # Excel; não é usado em nenhum cálculo financeiro real (custo_net/total_net_rs
    # continuam vindo só de custos_net, inalterados).
    custos_bruto_exib = {
        e: (_grossup(v, c.aliquota_elemento(e)) if e in fechados_unit else v)
        for e, v in custos.items()
    }
    custo_unit_bruto_exib = sum(custos_bruto_exib.values())
    valores_bruto_exib = {
        e: (_grossup(v, c.aliquota_elemento(e)) if e in fechados else v)
        for e, v in valores.items()
    }
    valor_mes_bruto_exib = sum(valores_bruto_exib.values())

    # Alerta quando o volume projetado do mês desvia muito da cadência mensal
    # contratada (Contrato.cadencia_mensal_m3) — informativo, não bloqueia nada.
    cadencia_alerta = bool(
        c.cadencia_mensal_m3 and vol > 0
        and abs(vol - c.cadencia_mensal_m3) / c.cadencia_mensal_m3 > 0.20
    )

    return {
        "vol": vol, "custos": custos, "custo_bruto": custo_bruto,
        "custo_net": custo_net, "custos_net": custos_net, "total_net_rs": total_net_rs,
        "custos_bruto_exib": custos_bruto_exib, "custo_unit_bruto_exib": custo_unit_bruto_exib,
        "valores": valores, "valores_net": valores_net,
        "valor_mes_net": valor_mes_net,
        "valores_bruto_exib": valores_bruto_exib,
        "valor_mes_bruto_exib": valor_mes_bruto_exib,
        "custo_material_puro": custo_material_puro,
        # Congelados que valem para o PREÇO UNITÁRIO (subconjunto de `fechados`
        # sem os elementos que têm montante). A tela precisa dos dois: a célula
        # de montante trata o valor como já-NET, a de R$/m³ do frete não, porque
        # ali o número é a tarifa bruta.
        "fechados_unit": fechados_unit,
        # Travados pela tabela de Prestação de Serviço: a célula da grade fica
        # somente-leitura, porque um valor digitado ali perderia para a tabela
        # e sumiria sem aviso.
        "prestacao_elems": frozenset(prestacao_elems),
        "frete_sem_cadastro": frete_sem_cadastro,
        "cadencia_alerta": cadencia_alerta,
        # Zerado em mês fechado — não é só "não somar ao total": mostrar um
        # bônus "calculado" ao lado do mês fechado (linha "Bônus" da grade)
        # é confuso, já que ele não é aplicado (está embutido no MATERIAL
        # realizado do SAP).
        "bonus_calc": 0.0 if is_fechado else bonus_calc,
    }


def _fy_pedidos_qs(filial=None, material=None):
    """Base de pedidos da grade, sem o recorte de safra (que é por Q, ver
    _fy_overlap_filter). Uma função só para `fiscal_year` e
    `fiscal_year_multi` nunca divergirem no select_related/prefetch."""
    qs = PedidoFilho.objects.select_related("contrato__fornecedor").prefetch_related("ordens")
    if filial:   qs = qs.filter(filial=filial)
    if material: qs = qs.filter(contrato__material_codigo=material)
    return qs


def _fy_mapas(pids, meses, anos):
    """
    Os mapas por pedido/mês que a grade consome: uma query de Projecao e uma de
    PedidoCustoMensal.

    Extraído de `fiscal_year` para o modo multi-safra levantar o conjunto UNIÃO
    uma vez só e fatiar por safra (`_fy_mapas_da_safra`), em vez de repetir as
    duas queries uma vez por safra.
    """
    if not pids:
        return {"proj": {}, "fechado": {}, "custos_fechados": {}, "cm": {}, "cmv": {}}

    proj_qs = list(Projecao.objects.filter(pedido_filho_id__in=pids, mes__in=meses, ano__in=anos))
    # `or p.congelar_custos`: a linha que pediu congelamento e não achou nada no
    # KOB1 tem de constar do mapa com conjunto vazio — é a presença da chave que
    # diz a _custo_mes_pedido para zerar os custos não congelados. Sem ela, esse
    # mês seria lido como "fechei só o volume" e voltaria a custar pelo cadastro.
    _cms = list(PedidoCustoMensal.objects.filter(
        pedido_filho_id__in=pids, mes__in=meses, ano__in=anos))
    return {
        "proj":    {(p.pedido_filho_id, p.mes, p.ano): p.volume_m3 for p in proj_qs},
        "fechado": {(p.pedido_filho_id, p.mes, p.ano): p.fechado   for p in proj_qs},
        "custos_fechados": {
            (p.pedido_filho_id, p.mes, p.ano): frozenset(
                e for e in p.custos_fechados.split(",") if e)
            for p in proj_qs if p.custos_fechados or p.congelar_custos
        },
        "cm": {(cm.pedido_filho_id, cm.mes, cm.ano, cm.tipo_custo): cm.preco for cm in _cms},
        # Só as linhas com valor_total preenchido — as demais seguem por preço
        # unitário. `None` e 0.0 não são a mesma coisa aqui: 0.0 é um montante
        # zerado de propósito (estorno que se anula), None é "não usa montante".
        "cmv": {(cm.pedido_filho_id, cm.mes, cm.ano, cm.tipo_custo): cm.valor_total
                for cm in _cms if cm.valor_total is not None},
    }


def _fy_mapas_da_safra(mapas, meses, anos):
    """
    Recorta os mapas da união para exatamente o que UMA safra enxergaria se
    tivesse feito a própria query: `mes__in=meses, ano__in=anos`, que é PRODUTO
    CARTESIANO e não os 12 pares de `meses_fy` — a safra 2026 lê os 12 meses de
    2026 E de 2027.

    Fatiar em vez de repassar a união inteira não é zelo: `montar_bonus_map`
    recebe `proj_map` e deriva coisas do conjunto recebido, então entregar meses
    a mais mudaria número de bonificação em tela. Fatiado, cada safra recebe
    entrada idêntica à do caminho de uma safra só.
    """
    ms, ans = set(meses), set(anos)
    return {nome: {ch: v for ch, v in m.items() if ch[1] in ms and ch[2] in ans}
            for nome, m in mapas.items()}


def _montar_fy(ano_base, pedidos, mapas):
    """
    Monta o payload da grade de UMA safra a partir de `pedidos` (já recortados
    para a safra) e dos mapas já fatiados. Devolve dict, não Response — quem
    chama decide se vira uma resposta ou um item de `fiscal_year_multi`.
    """
    ml = meses_fy(ano_base)
    if not pedidos:
        return {"ano_base": ano_base, "meses_fy": ml, "hierarquia": {}, "totais_filial": {}}

    pids  = [p.id for p in pedidos]
    cids  = list({p.contrato_id for p in pedidos})
    anos  = list({a for _, a in ml})
    meses = list({m for m, _ in ml})

    proj_map            = mapas["proj"]
    fechado_map         = mapas["fechado"]
    custos_fechados_map = mapas["custos_fechados"]
    cm_map              = mapas["cm"]
    cmv_map             = mapas["cmv"]
    # Realizado KOB1
    real_map = _realizado_bulk(pids, ml)

    # Entregue ZCP015 (romaneios de entrada), por destino/mês
    zcp015_map = zcp015_entregue_por_pedido_mes(pids, ml)

    # "Projeção de fechamento": linha só de acompanhamento (ProjecaoFechamento).
    fech_map = {(pf, m, a): v for pf, m, a, v in ProjecaoFechamento.objects.filter(
        pedido_filho_id__in=pids, ano__in=anos, mes__in=meses).values_list("pedido_filho_id", "mes", "ano", "volume_m3")}

    _hoje = _date.today()

    # Fonte única de bonificação, compartilhada com Gestão de Custos
    # (core/views/bonus_engine.py::montar_bonus_map) — evita os dois módulos
    # divergirem no cálculo de bônus. Base do bônus é o contrato inteiro, não
    # o recorte filtrado da tela (ver _bonus_map_do_contrato).
    bonus_map = _bonus_map_do_contrato(pedidos, ml, meses, anos, proj_map, real_map,
                                       overlap_q=_fy_overlap_filter(ano_base))

    filiais = list({p.filial for p in pedidos})
    tarifa_frete_map, tarifa_frete_detail = _tarifa_frete_map(cids, filiais, ml)
    prestacao_map, prestacao_detail = _prestacao_map(cids, ml)

    # Buscar nomes e fatores de conversão dos materiais
    mat_nomes, fat_map = _materiais_cache()

    # Mapa JUR → fazenda (fallback para contratos sem fazenda direta; usa nome_fomentado se fazenda vazia)
    jur_fazenda = _jur_fazenda_cache()

    # Montar hierarquia: filial → material → pedidos
    hierarquia = {}
    for p in pedidos:
        c        = p.contrato
        f        = p.filial
        mat_cod  = c.material_codigo
        mat_nome = mat_nomes.get(mat_cod, c.material_descricao or mat_cod)
        elementos= _elementos_ativos(c)

        if f not in hierarquia:
            hierarquia[f] = {}
        if mat_cod not in hierarquia[f]:
            hierarquia[f][mat_cod] = {
                "descricao":       mat_nome,
                "fator_conversao": fat_map.get(mat_cod, 1.0),
                "pedidos":         [],
            }

        meses_data = []
        # Custo a cadastrar: elemento sem custo em mês aberto, do corrente em
        # diante, dentro da vigência do contrato -> {elemento: ["MM/AAAA", ...]}.
        a_cadastrar = {}
        total_vol_proj = total_vol_real = 0.0
        for mes, ano in ml:
            r = _custo_mes_pedido(p, c, mes, ano, elementos, proj_map, real_map,
                                   cm_map, tarifa_frete_map, bonus_map, _hoje,
                                   custos_fechados_map, fechado_map, cmv_map,
                                   prestacao_map)
            if ((ano, mes) >= (_hoje.year, _hoje.month) and not fechado_map.get((p.id, mes, ano), False)
                    and c.status_contrato != "ENCERRADO" and _mes_na_vigencia(c, mes, ano)):
                for elem in custos_faltando(c, r, elementos):
                    a_cadastrar.setdefault(elem, []).append(f"{mes:02d}/{ano}")
            vol, custos           = r["vol"], r["custos"]
            custo_bruto           = r["custo_bruto"]
            custo_net             = r["custo_net"]
            total_net_rs          = r["total_net_rs"]
            custo_unit_bruto_exib = r["custo_unit_bruto_exib"]
            custo_material_puro   = r["custo_material_puro"]
            frete_sem_cadastro    = r["frete_sem_cadastro"]
            cadencia_alerta       = r["cadencia_alerta"]
            bonus_calc            = r["bonus_calc"]

            vr_key = (p.id, "MATERIAL", mes, ano)
            vr = real_map.get(vr_key, (None, None))[0]
            has = any(real_map.get((p.id, e, mes, ano)) for e in ["MATERIAL","FRETE","COLHEITA","ESTRADAS","OUTROS"])
            total_vol_proj += vol
            if has and vr: total_vol_real += vr

            is_fechado    = fechado_map.get((p.id, mes, ano), False)
            # Elementos congelados ao realizado nesse fechamento (ver
            # Projecao.custos_fechados) — os demais permanecem editáveis.
            fechado_elems = sorted(custos_fechados_map.get((p.id, mes, ano), frozenset()))
            meses_data.append({
                "mes": mes, "ano": ano,
                "volume_m3": vol, "vol_real": vr if has else None,
                "entregue_zcp015": zcp015_map.get((p.id, mes, ano), 0.0),
                "projecao_fechamento": fech_map.get((p.id, mes, ano)),
                "custos": custos,
                "custos_bruto_exib":   r["custos_bruto_exib"],
                # Custo do mês em valor cheio, por elemento — o R$ que não passa
                # por preço unitário. O front soma valor_mes_* por fora do
                # produto volume × unitário (ver _efetivoMes).
                "valores":             r["valores"],
                "valores_bruto_exib":  r["valores_bruto_exib"],
                "valor_mes_net":       round(r["valor_mes_net"], 2),
                "valor_mes_bruto_exib": round(r["valor_mes_bruto_exib"], 2),
                "frete_sem_cadastro":  frete_sem_cadastro,
                "cadencia_alerta":     cadencia_alerta,
                "custo_unit_bruto":    round(custo_bruto, 4),
                "custo_unit_bruto_exib": round(custo_unit_bruto_exib, 4),
                "custo_unit_net":      round(custo_net, 4),
                "total_net_rs":        round(total_net_rs, 2),
                "custo_material_puro": round(custo_material_puro, 4),
                "bonus_unitario":      round(bonus_calc, 4),
                "tarifas_frete":       tarifa_frete_detail.get((c.id, p.filial, mes, ano), []),
                "fechado":             is_fechado,
                "fechado_elementos":   fechado_elems,
                "fechado_elementos_unit": sorted(r["fechados_unit"]),
                "prestacao_elementos": sorted(r["prestacao_elems"]),
                "prestacao_detalhe":   {
                    e: prestacao_detail[(c.id, e, mes, ano)]
                    for e in r["prestacao_elems"] if (c.id, e, mes, ano) in prestacao_detail
                },
            })

        hierarquia[f][mat_cod]["pedidos"].append({
            "pedido_filho_id":       p.id,
            "contrato_id":           p.contrato_id,
            "numero_pedido":         p.numero_pedido,
            "fornecedor_nome":       c.fornecedor.nome,
            "fornecedor_bp":         c.fornecedor.bp,
            "numero_contrato":       c.numero_contrato,
            "numero_jur":            c.numero_jur,
            "fazenda":               c.fazenda or jur_fazenda.get(c.numero_jur or ""),
            "filial":                f,
            "elementos":             elementos,
            "aliquota":              c.aliquota_base,
            "aliquota_efetiva":      c.aliquota_efetiva,
            "unidade_medida":        c.unidade_medida,
            "modalidade_transporte": c.modalidade_transporte or "",
            "tipo_contrato":         c.tipo or "",
            "fator_conversao":       fat_map.get(mat_cod, 1.0),
            "status_contrato":  c.status_contrato,
            "tipo_fornecimento": c.tipo_fornecimento or "",
            "tipo_bonificacao": c.tipo_bonificacao or "",
            "total_vol_proj":   round(total_vol_proj, 3),
            "total_vol_real":  round(total_vol_real, 3),
            "quantidade_contrato":  c.quantidade_contrato,
            "projecao_em_revisao":  c.projecao_em_revisao,
            "custos_a_cadastrar":   a_cadastrar,
            "cadencia_mensal_m3":   c.cadencia_mensal_m3,
            "data_inicio_contrato": c.data_inicio.isoformat() if c.data_inicio else None,
            "data_fim_contrato":    c.data_fim.isoformat()    if c.data_fim    else None,
            "valor_antecipacao_financeira": c.valor_antecipacao_financeira,
            "valor_compensado":             c.valor_compensado,
            "saldo_antecipacao":            c.saldo_antecipacao,
            "meses":           meses_data,
        })

    # Totalizadores por filial
    totais_filial = {}
    for fil, mats in hierarquia.items():
        vp = sum(p["total_vol_proj"] for m in mats.values() for p in m["pedidos"])
        vr = sum(p["total_vol_real"] for m in mats.values() for p in m["pedidos"])
        totais_filial[fil] = {"vol_proj": round(vp, 3), "vol_real": round(vr, 3)}

    return {
        "ano_base":      ano_base,
        "meses_fy":      ml,
        "hierarquia":    hierarquia,
        "totais_filial": totais_filial,
    }


@api_view(["GET"])
def fiscal_year(request, ano_base):
    """
    Retorna dados para a grade de projeções, de UMA safra.
    Hierarquia: Filial → Material → Fornecedor (pedido)
    """
    filial   = request.GET.get("filial")
    material = request.GET.get("material")
    ml       = meses_fy(ano_base)

    # Só pedidos com período que se sobrepõe ao FY (ou sem data definida)
    pedidos = list(_fy_pedidos_qs(filial, material).filter(_fy_overlap_filter(ano_base)))
    mapas = _fy_mapas([p.id for p in pedidos],
                      list({m for m, _ in ml}), list({a for _, a in ml}))
    return Response(_montar_fy(ano_base, pedidos, mapas))


@api_view(["GET"])
def fiscal_year_multi(request):
    """
    Várias safras numa requisição só — o que a tela usa no modo "Todas".

    Antes a tela disparava um GET /fy por safra e fundia no cliente. Com 7
    safras isso repetia 7× a parte cara, que não é o SQL (as queries somam
    menos de 1 ms) e sim hidratar os PedidoFilho: `select_related` de contrato
    e fornecedor traz 61 colunas por linha, e montar esses objetos custava ~250
    ms de Python POR safra. Como as safras futuras são subconjuntos da primeira
    (141 contratos em 26/27, 7 em 32/33), a união é quase do tamanho da maior —
    hidratar uma vez e recortar em memória é quase de graça.

    O recorte por safra sai de uma query de `values_list("id")` com o MESMO
    `_fy_overlap_filter` que `fiscal_year` usa. É de propósito: reescrever o
    critério de sobreposição em Python criaria uma segunda definição de "o
    contrato aparece nesta safra", e as duas divergiriam no primeiro ajuste.
    Uma query de id é barata justamente por não hidratar nada.

    Body: { safras: [payload por safra, na ordem pedida] } — cada payload é
    idêntico ao que GET /fy/<ano> devolveria (é a mesma `_montar_fy`).

    Query: ?safras=2026,2027,...&filial=&material=
    """
    try:
        safras = [int(s) for s in (request.GET.get("safras") or "").split(",") if s.strip()]
    except ValueError:
        return Response({"detail": "safras inválidas"}, status=400)
    if not safras:
        return Response({"detail": "safras obrigatórias"}, status=400)

    filial   = request.GET.get("filial")
    material = request.GET.get("material")
    qs = _fy_pedidos_qs(filial, material)

    overlap = _fy_overlap_filter(safras[0])
    for a in safras[1:]:
        overlap |= _fy_overlap_filter(a)
    pedidos = list(qs.filter(overlap))

    ids_por_safra = {
        a: set(qs.filter(_fy_overlap_filter(a)).values_list("id", flat=True))
        for a in safras
    }
    mls = {a: meses_fy(a) for a in safras}
    mapas = _fy_mapas(
        [p.id for p in pedidos],
        sorted({m for ml in mls.values() for m, _ in ml}),
        sorted({an for ml in mls.values() for _, an in ml}),
    )

    saida = []
    for a in safras:
        peds = [p for p in pedidos if p.id in ids_por_safra[a]]
        saida.append(_montar_fy(a, peds, _fy_mapas_da_safra(
            mapas, {m for m, _ in mls[a]}, {an for _, an in mls[a]})))
    return Response({"safras": saida})


def custos_faltando(c, r, elementos):
    """Elementos de custo do contrato SEM cadastro nenhum num mês (r = saída de
    _custo_mes_pedido): o mês projetado sairia sem esse custo. Status "custo a
    cadastrar" da Projeção de Compra (02/12/2026).

    - MATERIAL: sem preço no contrato nem custo mensal;
    - FRETE: contrato FOB (a FS paga o frete) sem tarifa de frete nem custo
      mensal — mesma regra do aviso da célula de frete da grade;
    - COLHEITA / ESTRADAS: marcados no contrato e sem Prestação de Serviço nem
      custo mensal.
    Montante do mês (valor cheio) conta como cadastro. Bonificação (vem do
    motor de bônus) e Outros (opcional) não entram."""
    custos, valores = r["custos"], r["valores"]
    falta = []
    if "MATERIAL" not in valores and not custos.get("MATERIAL"):
        falta.append("MATERIAL")
    if ("FRETE" in elementos and (c.modalidade_transporte or "").upper() == "FOB"
            and r["frete_sem_cadastro"] and "FRETE" not in valores):
        falta.append("FRETE")
    for e in ("COLHEITA", "ESTRADAS"):
        if e in elementos and e not in valores and not custos.get(e):
            falta.append(e)
    return falta


def _mes_na_vigencia(c, mes, ano):
    if c.data_inicio and (ano, mes) < (c.data_inicio.year, c.data_inicio.month):
        return False
    if c.data_fim and (ano, mes) > (c.data_fim.year, c.data_fim.month):
        return False
    return True


def _elementos_ativos(contrato):
    elems = ["MATERIAL"]
    if contrato.tem_frete:       elems.append("FRETE")
    if contrato.tem_colheita:    elems.append("COLHEITA")
    if contrato.tem_estradas:    elems.append("ESTRADAS")
    if contrato.tem_bonificacao: elems.append("BONIFICACAO")
    elems.append("OUTROS")
    return elems


def _atribuidor_kob1(pids):
    """
    Decide de QUEM é cada lançamento KOB1 e devolve `(dono, ordens)`.

    `dono(ordem, divisao, documento_compras, periodo, exercicio)` -> pedido_filho_id, ou None quando
    o lançamento não pertence a nenhum pedido de `pids`. `ordens` é o conjunto
    de numero_ordem (int) a consultar.

    Um mesmo numero_ordem+filial pode estar cadastrado em vários PedidoFilho —
    tanto por duplicidade genuína quanto por uma ordem SAP real ser dividida
    entre pedidos/contratos diferentes do mesmo fornecedor/filial. Nesse segundo
    caso o KOB1 já diz a quem cada lançamento pertence via `documento_compras`
    (bate com PedidoFilho.numero_pedido) — usar isso para desambiguar em vez de
    jogar tudo no pedido de menor id.

    O conjunto de candidatos de cada (ordem, filial) é GLOBAL (todo PedidoFilho
    que tem aquela ordem cadastrada, não só os de `pids`) — senão uma consulta
    que não inclua o "parceiro" de uma ordem compartilhada vê um único candidato
    e atribui tudo a ele sem checar documento_compras, mesmo quando o lançamento
    é do parceiro ausente do lote.

    Existe como função à parte porque `_realizado_bulk` (Projeção de Compra),
    `analises._real_bulk` (o R$ das linhas e dos cards) e
    `top_lancamentos_elemento` (a abertura de um elemento no drill) PRECISAM
    atribuir igual: com regras diferentes, o subtotal da abertura não fecha com
    o número da linha de onde ela saiu, e a Projeção diverge da Análise.
    """
    pids_set = set(pids)
    ordens_dos_pids = set(
        OrdemProducao.objects.filter(pedido_filho_id__in=pids).values_list("numero_ordem", flat=True)
    )
    candidatos = {}
    for numero_ordem, pid, filial in OrdemProducao.objects.filter(
        numero_ordem__in=ordens_dos_pids
    ).values_list("numero_ordem", "pedido_filho_id", "pedido_filho__filial"):
        try:
            ordem_int = int(str(numero_ordem).strip())
        except (TypeError, ValueError):
            continue
        candidatos.setdefault((ordem_int, str(filial)), []).append(pid)

    numero_pedido = dict(
        PedidoFilho.objects.filter(
            id__in={p for cs in candidatos.values() for p in cs}
        ).values_list("id", "numero_pedido")
    )

    # Titular de cada ordem compartilhada em cada mês: o ÚNICO candidato cujo
    # numero_pedido aparece como documento_compras na ordem naquele período.
    # Frete (documento_compras é o pedido de frete, 4901…) e ajustes de
    # material (sem documento) nunca batem com o pedido; sem o titular caíam
    # no menor id — o contrato ANTIGO quando um contrato novo do mesmo
    # fornecedor reaproveita a ordem. Caso real, set/2026: N0350/N0413,
    # N0308/N0406, N0321/N0422 — o antigo ficava com o frete e o material
    # negativo sem volume, o novo com o material sem frete. Com dois ou mais
    # pedidos lançados no mesmo mês a ordem está de fato dividida e não há
    # como saber de quem é o ajuste: segue o fallback do menor id.
    titular = {}
    pid_por_doc = {}
    for (ordem, filial), cs in candidatos.items():
        if len(cs) > 1:
            for c in cs:
                if numero_pedido.get(c):
                    pid_por_doc[(ordem, filial, numero_pedido[c])] = c
    if pid_por_doc:
        with connections[alias_leitura()].cursor() as cur:
            cur.execute("""
                SELECT DISTINCT ordem, divisao, documento_compras, periodo, exercicio
                FROM core_kob1lancamento
                WHERE ordem IN ({o}) AND documento_compras IS NOT NULL
            """.format(o=",".join(str(o) for o, _, _ in pid_por_doc)))
            vistos = {}
            for ordem, divisao, doc, periodo, exercicio in cur.fetchall():
                c = pid_por_doc.get((ordem, str(divisao), str(doc)))
                if c is not None:
                    vistos.setdefault((ordem, str(divisao), periodo, exercicio), set()).add(c)
        titular = {k: next(iter(v)) for k, v in vistos.items() if len(v) == 1}

    def dono(ordem, divisao, documento_compras, periodo=None, exercicio=None):
        cs = candidatos.get((ordem, str(divisao)), [])
        if not cs:
            return None
        if len(cs) == 1:
            pid = cs[0]
        else:
            doc = str(documento_compras) if documento_compras is not None else None
            pid = next(
                (c for c in cs if numero_pedido.get(c) == doc),
                titular.get((ordem, str(divisao), periodo, exercicio), min(cs)),
            )
        # O dono real pode não estar no lote pedido — aí o lançamento não é
        # desta consulta; descarta em vez de empurrar para outro pid do lote.
        return pid if pid in pids_set else None

    return dono, {ordem for ordem, _ in candidatos}


def _elemento_efetivo_kob1(pids):
    """`f(pid, elemento) -> elemento` com a reclassificação de Contrato.outros_como:
    "OUTROS" do KOB1 de um pedido cujo contrato tem `outros_como` vira esse
    elemento; todo o resto passa igual. Chamado depois do `dono(...)` por todos
    que agregam o realizado por elemento (`_realizado_bulk`, `analises._real_bulk`,
    `analises.top_lancamentos_elemento`) — mesma regra nos três, senão a abertura
    do elemento não fecha com a linha."""
    destino = dict(
        PedidoFilho.objects.filter(id__in=pids, contrato__outros_como__isnull=False)
        .exclude(contrato__outros_como="")
        .values_list("id", "contrato__outros_como")
    ) if pids else {}

    def efetivo(pid, elemento):
        if elemento == "OUTROS":
            return destino.get(pid, elemento)
        return elemento

    return efetivo


def _realizado_bulk(pids, meses_list):
    """Cacheada por (pids, meses_list) — agrega core_kob1lancamento (~157 mil
    linhas), recalculada hoje em toda requisição de Projeção de Compra."""
    if not pids: return {}

    cache_key = _cache_key("realizado_bulk", pids, meses_list)
    cached = cache.get(cache_key)
    if cached is not None:
        return cached

    anos  = list({a for _, a in meses_list})
    meses = list({m for m, _ in meses_list})

    dono, ordens = _atribuidor_kob1(pids)
    if not ordens:
        return {}

    # kl.quantidade já está na unidade bruta do contrato (M3/KG/TO); fator_conversao
    # (m³ eq.) é só para exibição no frontend, não deve ser aplicado aqui.
    # kl.divisao identifica a filial do lançamento — usada para desambiguar
    # ordens cadastradas em múltiplas filiais.
    sql = """
        SELECT kl.ordem, kl.divisao, kl.documento_compras, cc.elemento_custo,
               kl.periodo, kl.exercicio,
               SUM(kl.quantidade),
               SUM(kl.valor)
        FROM core_kob1lancamento kl
        JOIN core_classecusto    cc ON kl.classe_custo_id = cc.codigo
        WHERE kl.periodo   IN ({m})
          AND kl.exercicio IN ({a})
          AND kl.ordem     IN ({o})
          AND cc.elemento_custo NOT IN ('VOLUME_ESTOQUE')
        GROUP BY kl.ordem, kl.divisao, kl.documento_compras, cc.elemento_custo,
                 kl.periodo, kl.exercicio
    """.format(
        m=",".join(str(x) for x in meses),
        a=",".join(str(x) for x in anos),
        o=",".join(str(x) for x in ordens),
    )
    with connections[alias_leitura()].cursor() as cur:
        cur.execute(sql)
        rows = cur.fetchall()

    efetivo = _elemento_efetivo_kob1(pids)
    result = {}
    for ordem, divisao, documento_compras, elemento, mes, ano, qtd, valor in rows:
        pid = dono(ordem, divisao, documento_compras, mes, ano)
        if pid is None:
            continue
        key = (pid, efetivo(pid, elemento), mes, ano)
        qtd_acc, valor_acc = result.get(key, (0.0, 0.0))
        result[key] = (qtd_acc + float(qtd or 0), valor_acc + float(valor or 0))

    cache.set(cache_key, result, CACHE_TTL_SEGUNDOS)
    return result


@api_view(["GET"])
def kob1_nao_projetados(request):
    """
    Retorna TODOS os pedidos com lançamentos KOB1 em (mes, ano),
    independente de já estarem na ProjecaoGrade.
    Inclui flag ja_na_grade, volumes e custos unitários por mês do FY.

    Cada pedido do grupo traz dois conjuntos de meses pendentes: os que têm
    volume realizado (`meses_realizados`, volume do KOB1 e custo do cadastro) e
    os que só têm custo (`meses_valores`, valor cheio do KOB1 — sem volume não
    existe preço por m³). Params: mes, ano, ano_base
    """
    try:
        mes      = int(request.GET.get("mes",      0))
        ano      = int(request.GET.get("ano",      0))
        ano_base = int(request.GET.get("ano_base", 0))
    except (TypeError, ValueError):
        mes = ano = ano_base = 0

    if not mes or not ano or not ano_base:
        return Response({"detail": "mes, ano e ano_base obrigatórios"}, status=400)

    ml = meses_fy(ano_base)

    grade_ids = set(ProjecaoGrade.objects.values_list("pedido_filho_id", flat=True))

    ordens_cadastradas = set()

    with connections[alias_leitura()].cursor() as cur:
        # Pedidos com contrato cadastrado
        cur.execute("""
            SELECT DISTINCT op.pedido_filho_id
            FROM core_kob1lancamento kl
            JOIN core_ordemproducao op ON kl.ordem = CAST(TRIM(op.numero_ordem) AS INTEGER)
            WHERE kl.periodo = %s AND kl.exercicio = %s
        """, [mes, ano])
        pids_com_kob1 = {r[0] for r in cur.fetchall()}

        # Ordens que têm registro em OrdemProducao (para detectar as sem contrato)
        cur.execute("SELECT CAST(TRIM(numero_ordem) AS INTEGER) FROM core_ordemproducao")
        ordens_cadastradas = {r[0] for r in cur.fetchall() if r[0]}

        # Ordens KOB1 no período sem nenhuma OrdemProducao cadastrada
        cur.execute("""
            SELECT kl.ordem,
                   SUM(CASE WHEN cc.elemento_custo = 'MATERIAL'
                             AND kl.unidade = 'M3' THEN kl.quantidade ELSE 0 END) AS vol_m3,
                   SUM(CASE WHEN cc.elemento_custo = 'MATERIAL'
                             THEN kl.valor ELSE 0 END) AS valor_mat,
                   SUM(CASE WHEN cc.elemento_custo = 'FRETE'
                             THEN kl.valor ELSE 0 END) AS valor_frete,
                   SUM(CASE WHEN cc.elemento_custo = 'COLHEITA'
                             THEN kl.valor ELSE 0 END) AS valor_colheita,
                   SUM(CASE WHEN cc.elemento_custo = 'ESTRADAS'
                             THEN kl.valor ELSE 0 END) AS valor_estradas,
                   MAX(kl.denom_objeto)
            FROM core_kob1lancamento kl
            JOIN core_classecusto cc ON kl.classe_custo_id = cc.codigo
            WHERE kl.periodo = %s AND kl.exercicio = %s
              AND cc.elemento_custo NOT IN ('VOLUME_ESTOQUE', 'OUTROS')
            GROUP BY kl.ordem
        """, [mes, ano])
        todas_ordens_kob1 = cur.fetchall()

    def _detalhe_sem_contrato(vol_m3, valor_mat, valor_frete, valor_colheita, valor_estradas):
        itens = []
        if vol_m3 > 0 or valor_mat > 0:
            itens.append({"elemento": "MATERIAL", "vol_m3": round(vol_m3, 3), "valor_rs": round(valor_mat, 2)})
        if valor_frete > 0:
            itens.append({"elemento": "FRETE",    "vol_m3": 0.0, "valor_rs": round(valor_frete, 2)})
        if valor_colheita > 0:
            itens.append({"elemento": "COLHEITA", "vol_m3": 0.0, "valor_rs": round(valor_colheita, 2)})
        if valor_estradas > 0:
            itens.append({"elemento": "ESTRADAS", "vol_m3": 0.0, "valor_rs": round(valor_estradas, 2)})
        return itens

    sem_contrato_rows = [
        {
            "sem_contrato": True,
            "pedido_filho_id": None,
            "ordem":         r[0],
            "vol_mes":       round(float(r[1] or 0), 3),
            "valor_material": round(float(r[2] or 0), 2),
            "valor_frete":    round(float(r[3] or 0), 2),
            "denom_objeto":  (r[6] or "").strip(),
            "realizado_detalhe": _detalhe_sem_contrato(
                float(r[1] or 0), float(r[2] or 0), float(r[3] or 0),
                float(r[4] or 0), float(r[5] or 0),
            ),
        }
        for r in todas_ordens_kob1
        if r[0] not in ordens_cadastradas
    ]

    if not pids_com_kob1 and not sem_contrato_rows:
        return Response([])

    pedidos = list(
        PedidoFilho.objects.select_related("contrato__fornecedor")
        .filter(id__in=pids_com_kob1)
        .order_by("id")
    )
    real_map = _realizado_bulk(list(pids_com_kob1), ml)

    # Projeções já preenchidas (vol > 0) para esses pedidos
    proj_existentes = set(
        Projecao.objects.filter(pedido_filho_id__in=list(pids_com_kob1), volume_m3__gt=0)
        .values_list("pedido_filho_id", "mes", "ano")
    )
    # Meses cujo custo em valor cheio já foi registrado — o equivalente de
    # `proj_existentes` para o mês que só tem custo.
    valores_existentes = set(
        PedidoCustoMensal.objects.filter(
            pedido_filho_id__in=list(pids_com_kob1), valor_total__isnull=False
        ).values_list("pedido_filho_id", "mes", "ano")
    )

    mat_nomes = {m.codigo: m.descricao for m in MaterialEntrada.objects.all()}
    jur_fazenda = {
        j.numero_jur: j.fazenda or j.nome_fomentado
        for j in ContratoJUR.objects.all()
        if j.fazenda or j.nome_fomentado
    }

    _ELEMS_CUSTO = ["FRETE", "COLHEITA", "ESTRADAS", "OUTROS"]

    # Elementos que a projeção retroativa preenche com o realizado. FRETE fica
    # de fora de propósito: em mês de projeção normal ele vem da TarifaFrete
    # vigente (a linha "Frete" da grade nem é editável), e gravar o realizado ali
    # criava um montante que suprimia a tarifa do mês. MATERIAL também fica fora:
    # vem do contrato (`preco_material`), como em qualquer mês.
    _ELEMS_RETROATIVA = ["COLHEITA", "ESTRADAS", "OUTROS"]

    contrato_por_pid = {p.id: p.contrato for p in pedidos}

    # COLHEITA e ESTRADAS continuam na lista, mas saem MÊS A MÊS onde a
    # Prestação de Serviço cobre o contrato: ali o valor gravado em
    # PedidoCustoMensal perderia para a tabela (ver _custo_mes_pedido), então
    # oferecer o preenchimento seria um no-op silencioso. É o mesmo motivo de
    # o FRETE nunca ter entrado aqui — só que o FRETE é sempre coberto pela
    # TarifaFrete e estes dois não: contrato sem prestação cadastrada segue
    # preenchendo normalmente.
    _prestacao_retro, _ = _prestacao_map(list({c.id for c in contrato_por_pid.values()}), ml)

    def _elems_retro(pid, m_mes, m_ano):
        c_pid = contrato_por_pid.get(pid)
        return [e for e in _ELEMS_RETROATIVA
                if c_pid is None or (c_pid.id, e, m_mes, m_ano) not in _prestacao_retro]

    def _bruto(pid, elem, valor_net):
        """
        O KOB1 é NET (PIS/COFINS já descontado no SAP). Em mês ABERTO o valor
        entra como cadastro comum — que é bruto e será netado por
        `_custo_mes_pedido` —, então precisa subir para o bruto equivalente,
        senão o custo entraria ~9% abaixo do que o SAP registrou. É o que
        substitui o antigo `congelar`, que marcava o elemento em
        `custos_fechados` e, num mês aberto, travava a edição.
        """
        c = contrato_por_pid.get(pid)
        return _grossup(valor_net, c.aliquota_elemento(elem)) if c else valor_net

    # Pedido/mês já fechado nunca é oferecido: fechado é imutável até reabrir, e
    # o `bulk` recusaria a gravação (409) depois de o usuário selecionar a linha.
    fechados_existentes = set(
        Projecao.objects.filter(
            pedido_filho_id__in=list(pids_com_kob1), fechado=True
        ).values_list("pedido_filho_id", "mes", "ano")
    )

    def _realizado_detalhe(pid, m_mes, m_ano):
        itens = []
        for elem in ["MATERIAL"] + _ELEMS_CUSTO:
            vr = real_map.get((pid, elem, m_mes, m_ano))
            if not vr:
                continue
            vol_m3   = float(vr[0])
            valor_rs = float(vr[1])
            if vol_m3 <= 0 and valor_rs <= 0:
                continue
            itens.append({"elemento": elem, "vol_m3": round(vol_m3, 3), "valor_rs": round(valor_rs, 2)})
        return itens

    def _meses_pid(pid):
        """Meses do FY com volume realizado para um pid específico.

        Traz o volume e o PREÇO UNITÁRIO realizado (valor ÷ volume de material)
        de COLHEITA/ESTRADAS/OUTROS, já em bruto — o mês retroativo nasce
        preenchido com o realizado, já que não houve projeção digitada, mas como
        cadastro comum e editável, igual a qualquer mês de projeção.

        O unitário divide pelo volume de MATERIAL, não pela quantidade do próprio
        lançamento: o KOB1 não preenche `quantidade` de forma confiável nesses
        elementos (mesma razão de ELEMENTOS_SEM_QTD_PROPRIA_CONFIAVEL em
        `fechar_mes`)."""
        items = []
        for m_mes, m_ano in ml:
            if (pid, m_mes, m_ano) in fechados_existentes:
                continue
            vr = real_map.get((pid, "MATERIAL", m_mes, m_ano))
            vol_m3 = float(vr[0]) if vr else 0.0
            if vol_m3 <= 0:
                continue
            custos = {}
            for elem in _elems_retro(pid, m_mes, m_ano):
                v = real_map.get((pid, elem, m_mes, m_ano))
                if v and abs(float(v[1])) > 0.005:
                    custos[elem] = round(_bruto(pid, elem, float(v[1]) / vol_m3), 4)
            items.append({"mes": m_mes, "ano": m_ano, "vol_m3": round(vol_m3, 3),
                          "custos": custos})
        return items

    def _meses_valor_pid(pid):
        """Meses do FY com custo realizado e NENHUM volume de material.

        Aqui o custo tem de vir do KOB1: não há volume para multiplicar por um
        preço de cadastro, então o valor cheio do lançamento é a única
        representação possível (ver PedidoCustoMensal.valor_total). São os
        meses que antes saíam de `meses_realizados` vazios — a linha aparecia
        no modal e o botão "Adicionar" não tinha o que fazer.

        Os R$ saem em BRUTO equivalente (ver `_bruto`): em mês aberto o montante
        é cadastro comum e será netado na leitura, ao contrário do fechamento,
        que grava o NET e o marca em `custos_fechados`. FRETE fica de fora
        (vem da TarifaFrete); MATERIAL entra, porque sem volume não há preço de
        contrato que produza esse R$."""
        items = []
        for m_mes, m_ano in ml:
            if (pid, m_mes, m_ano) in fechados_existentes:
                continue
            vr = real_map.get((pid, "MATERIAL", m_mes, m_ano))
            if vr and float(vr[0]) > 0:
                continue
            valores = {}
            for elem in ["MATERIAL"] + _elems_retro(pid, m_mes, m_ano):
                v = real_map.get((pid, elem, m_mes, m_ano))
                if v and abs(float(v[1])) > 0.005:
                    valores[elem] = round(_bruto(pid, elem, float(v[1])), 2)
            if valores:
                items.append({"mes": m_mes, "ano": m_ano, "valores": valores})
        return items

    # Agrupar por (contrato_id, filial) — 1 linha por contrato+filial
    from collections import defaultdict
    grupos = defaultdict(list)
    for p in pedidos:
        grupos[(p.contrato_id, p.filial)].append(p)

    result = []
    for (contrato_id, filial), peds in grupos.items():
        # Representante: preferir o que tem volume MATERIAL no mês solicitado
        rep = next(
            (p for p in peds if real_map.get((p.id, "MATERIAL", mes, ano))),
            peds[0]
        )
        c = rep.contrato

        vr_mes  = real_map.get((rep.id, "MATERIAL", mes, ano))
        vol_mes = float(vr_mes[0]) if vr_mes else 0.0

        # Cada pedido do grupo com seus próprios dados realizados
        pedidos_grupo = [
            {
                "pid":              p.id,
                "ja_na_grade":      p.id in grade_ids,
                "meses_realizados": _meses_pid(p.id),
                "meses_valores":    _meses_valor_pid(p.id),
            }
            for p in peds
        ]

        # Só entra na lista o grupo que tem algo pendente de adicionar: mês com
        # volume realizado sem projeção, ou mês só de custo sem valor
        # registrado. Antes o critério olhava apenas volume, então (a) grupo com
        # todo o volume já projetado desaparecia mesmo tendo custo pendente, e
        # (b) grupo sem nada de realizado aparecia como linha inerte, que o
        # botão "Adicionar" não conseguia mexer.
        pendente = any(
            (pg["pid"], m["mes"], m["ano"]) not in proj_existentes
            for pg in pedidos_grupo for m in pg["meses_realizados"]
        ) or any(
            (pg["pid"], m["mes"], m["ano"]) not in valores_existentes
            for pg in pedidos_grupo for m in pg["meses_valores"]
        )

        if not pendente:
            continue

        ja_na_grade_grupo = any(pg["ja_na_grade"] for pg in pedidos_grupo)

        result.append({
            "pedido_filho_id":  rep.id,
            "ja_na_grade":      ja_na_grade_grupo,
            "pedidos_grupo":    pedidos_grupo,
            "fornecedor_nome":  c.fornecedor.nome,
            "fornecedor_bp":    c.fornecedor.bp,
            "material_desc":    mat_nomes.get(c.material_codigo, c.material_descricao or c.material_codigo),
            "material_codigo":  c.material_codigo,
            "filial":           filial,
            "numero_jur":       c.numero_jur or "",
            "fazenda":          c.fazenda or jur_fazenda.get(c.numero_jur or "", ""),
            "numero_pedido":      rep.numero_pedido or "",
            "vol_mes":            round(vol_mes, 3),
            "realizado_detalhe":  _realizado_detalhe(rep.id, mes, ano),
            "meses_realizados":   _meses_pid(rep.id),
            "meses_valores":      _meses_valor_pid(rep.id),
        })

    result.sort(key=lambda x: x["fornecedor_nome"])

    # Adicionar ordens sem contrato cadastrado ao final da lista
    sem_contrato_rows.sort(key=lambda x: x["ordem"])
    result.extend(sem_contrato_rows)

    return Response(result)


@api_view(["POST"])
@permission_classes([AllowAny])
@trava_operacao("recalcular_realizados")
def recalcular_realizados(request):
    """
    Re-lê o KOB1 atual e sobrescreve Projecao.volume_m3 (com base no realizado
    de MATERIAL) dos PEDIDO/mês passados JÁ FECHADOS, dentro da ProjecaoGrade.
    Os custos cadastrados (preço de contrato, TarifaFrete, PedidoCustoMensal,
    `custos_fechados`) não são alterados, só o volume; o mês continua fechado
    depois (não reabre, não perde `custos_fechados`).

    PEDIDO/mês VENCIDO E AINDA NÃO FECHADO fica intocado (decisão do usuário em
    07/09/2026): enquanto ninguém fechou, ele é projeção, e o KOB1 dele está
    incompleto — sobrescrever trocava a projeção por um realizado parcial. Quem
    separa realizado de projeção é o FECHAMENTO, nunca o calendário.
    Pra trazer o realizado de um pedido/mês desses, o caminho é "Fechar Mês".

    A unidade é o PEDIDO/mês, não o mês: um mês tem pedidos fechados e abertos
    ao mesmo tempo (ver `fechados_set` abaixo), e enquanto o critério foi "o mês
    tem algum fechado", os abertos de dentro dele eram sobrescritos assim mesmo
    — 107 pedido/mês no FY 2026, incluindo volume que o usuário tinha acabado
    de projetar à mão.

    Sobrescrever mês fechado é deliberado: existe pra corrigir casos em que
    o volume ficou "preso" num valor antigo mesmo já fechado — ex. duas
    PedidoFilho compartilham a mesma OrdemProducao e o KOB1 real passa a
    atribuir o lançamento inteiro só a uma delas (`documento_compras`); a
    outra fica com `Projecao.volume_m3` desatualizado indefinidamente até
    alguém rodar "Recalcular" de novo (antes disso, "Fechar Mês" também não
    corrigia porque pula quando o volume MATERIAL da própria pedido é 0).

    Zera (grava 0.0) quando o pedido/mês não tem mais nenhum lançamento
    MATERIAL atribuído a ele no KOB1 — não só quando há um valor novo > 0.
    Sem isso, um pedido que perde a atribuição fica com o volume antigo
    congelado pra sempre, inflando qualquer total que soma vários pedidos.

    AllowAny (liberado mesmo sem login, ver core/urls_projecoes.py) porque
    `meses_passados` abaixo nunca inclui o mês corrente nem futuros — não dá
    pra usar esta rota pra alterar projeção manualmente, só sincroniza
    meses já encerrados com o realizado já importado.
    Body: { ano_base: int }
    """
    from datetime import date as _date

    try:
        ano_base = int(request.data.get("ano_base", 0))
    except (TypeError, ValueError):
        ano_base = 0
    if not ano_base:
        return Response({"detail": "ano_base obrigatório"}, status=400)

    ml = meses_fy(ano_base)
    hoje = _date.today()

    pids = list(ProjecaoGrade.objects.values_list("pedido_filho_id", flat=True))
    if not pids:
        return Response({"volumes": 0})

    # O fechamento é por PEDIDO/mês, não por mês da grade inteira. Tratar o mês
    # como unidade ("tem ao menos um pedido fechado ⇒ o mês está fechado")
    # partia de "fechar_mes marca todos os pedidos da grade de uma vez", o que
    # nunca foi verdade: `fechar_mes` pula o pedido sem volume e sem custo no
    # mês (`if vol_m3 <= 0 and not com_valor: continue`), e pedido que entrou na
    # grade depois do fechamento nunca foi marcado. Todo mês "fechado" tem
    # pedidos abertos dentro — eram 107 pedido/mês no FY 2026 — e a projeção
    # deles era sobrescrita pelo realizado PARCIAL do KOB1, exatamente o que a
    # regra do docstring ("mês vencido e não fechado fica intocado") existe para
    # impedir. Quem separa realizado de projeção é o fechamento DAQUELE pedido.
    fechados_set = set(
        Projecao.objects.filter(
            pedido_filho_id__in=pids, fechado=True,
            mes__in={m for m, _a in ml}, ano__in={a for _m, a in ml},
        ).values_list("pedido_filho_id", "mes", "ano")
    )
    # Recorte de meses só para limitar o `_realizado_bulk` e manter a garantia
    # de calendário abaixo — o filtro que decide o que é gravado é o
    # `fechados_set`, por pedido.
    meses_fechados = {(m, a) for _pid, m, a in fechados_set}
    meses_passados = [
        (m, a) for m, a in ml
        if _date(a, m, 1) < _date(hoje.year, hoje.month, 1) and (m, a) in meses_fechados
    ]
    if not meses_passados:
        return Response({"volumes": 0})

    # Limpa ANTES de ler: se um import/exclusão de KOB1 aconteceu há menos de
    # CACHE_TTL_SEGUNDOS, _realizado_bulk abaixo poderia devolver o valor
    # cacheado de antes da mudança — "Recalcular" persistiria esse valor
    # errado em Projecao.volume_m3, exatamente o oposto do que o botão promete
    # ("força os dados frescos imediatamente").
    cache.clear()
    real_map = _realizado_bulk(pids, meses_passados)

    vol_count = 0

    with transaction.atomic(using=alias_escrita()):
        for pid in pids:
            for mes, ano in meses_passados:
                # Só o pedido que FECHOU este mês é sincronizado. Fora daí é
                # projeção, e projeção não se toca — nem para zerar. Isto
                # também torna desnecessário o antigo `existentes_set` (que
                # evitava criar linha nova para pedido/mês sem projeção nem
                # realizado): estar em `fechados_set` já implica que a Projecao
                # existe, porque foi ela que gravou o fechado=True.
                if (pid, mes, ano) not in fechados_set:
                    continue

                # Zera quando o pedido/mês perdeu a atribuição do lançamento no
                # KOB1 — sem isso o volume antigo fica congelado para sempre e
                # infla qualquer total que some vários pedidos.
                mat = real_map.get((pid, "MATERIAL", mes, ano))
                vol_m3 = float(mat[0]) if mat and mat[0] > 0 else 0.0
                Projecao.objects.update_or_create(
                    pedido_filho_id=pid, mes=mes, ano=ano,
                    defaults={"volume_m3": round(vol_m3, 3)},
                )
                vol_count += 1

    # Limpa de novo no final: cobre o caso de outra requisição ter repovoado
    # o cache com dados intermediários enquanto este recálculo rodava, e
    # garante que a próxima leitura (grade, outra aba) também vem fresca.
    cache.clear()

    return Response({"volumes": vol_count})


ELEMENTOS_SINCRONIZAVEIS = ["MATERIAL", "FRETE", "COLHEITA", "ESTRADAS", "OUTROS"]

# FRETE, OUTROS, ESTRADAS e COLHEITA são custos de serviço lançados no SAP
# vinculados ao volume de MATERIAL movimentado — o campo "quantidade" do
# próprio lançamento KOB1 desses elementos não é preenchido de forma
# confiável: fica quase sempre zerado, igual a 1, numa unidade sem relação
# com o volume real (ex. SRV/UN/UA/L), ou soma quantidades em unidades
# mistas sem sentido físico único (caso de COLHEITA, que mistura SRV/UN/UA
# na mesma linha de custo). Em meses com muitos lançamentos de estorno, essa
# quantidade própria pode ficar degenerada (perto de zero) enquanto o valor
# permanece alto, inflando o preço unitário em ordens de grandeza. Por isso
# o custo unitário realizado precisa ser calculado como valor ÷ volume de
# MATERIAL do mesmo pedido/mês, não valor ÷ quantidade própria do elemento
# — confirmado com dados reais de KOB1 (contrato 4600000611, pedido 112).
ELEMENTOS_SEM_QTD_PROPRIA_CONFIAVEL = {"FRETE", "OUTROS", "ESTRADAS", "COLHEITA"}


def fechar_pedido_mes(pid, mes, ano, real_map, elementos=None):
    """
    Fecha UM pedido num mês, gravando o realizado do KOB1. Devolve
    (teve_volume, n_custos_gravados).

    `elementos`: quais elementos de custo igualar ao realizado. O VOLUME é
    sempre igualado — é o que "fechar o mês" significa. Lista VAZIA fecha só o
    volume: nenhum PedidoCustoMensal é gravado e os custos continuam vindo do
    cadastro (contrato/tarifa). None mantém o comportamento de "tudo que tem
    realizado", que é o que `grade.adicionar` usa ao encaixar um pedido novo num
    mês já fechado COM custos congelados — lá não há usuário escolhendo nada, e
    o pedido tem de nascer igual aos irmãos daquele mês (se o mês foi fechado só
    do volume, `grade.adicionar` passa lista vazia, pelo mesmo motivo).

    A distinção entre "não pedi custos" e "pedi mas nada tinha realizado" fica
    em Projecao.congelar_custos, porque nos dois casos custos_fechados acaba
    vazio e o efeito em _custo_mes_pedido tem de ser diferente.

    Extraída de `fechar_mes` para `grade.adicionar` poder usar a mesma regra: um
    pedido que entra na grade quando o mês dele já está fechado precisa entrar
    JÁ FECHADO, com o realizado. Sem isso ele fica num limbo — a tela pinta o
    mês de fechado e a célula dele aceita edição, porque o fechamento daquele
    mês já tinha passado. Foi o que aconteceu com 4 pedidos adicionados às
    04:01, cinco minutos depois de os meses serem refechados.

    Mantê-la como fonte única importa: a regra tem detalhes que não sobrevivem a
    uma segunda implementação — o denominador do preço unitário
    (ELEMENTOS_SEM_QTD_PROPRIA_CONFIAVEL), o custo de mês sem volume indo para
    `valor_total`, e a BONIFICACAO zerada junto de MATERIAL.
    """
    mat = real_map.get((pid, "MATERIAL", mes, ano))
    vol_m3 = float(mat[0]) if mat and mat[0] > 0 else 0.0

    pedidos_custo = ELEMENTOS_SINCRONIZAVEIS if elementos is None else list(elementos)
    com_valor = [
        (elem, real_map[(pid, elem, mes, ano)])
        for elem in pedidos_custo
        if real_map.get((pid, elem, mes, ano)) and real_map[(pid, elem, mes, ano)][1]
    ]

    fechados = set()
    n_custos = 0
    for elem, (qtd_propria, valor) in com_valor:
        # KOB1.valor já é NET (PIS/COFINS descontado no SAP) — grava direto, sem
        # converter para bruto. Elemento em custos_fechados é tratado como
        # já-NET por _custo_mes_pedido, que não desconta a alíquota de novo.
        if vol_m3 > 0:
            qtd = vol_m3 if elem in ELEMENTOS_SEM_QTD_PROPRIA_CONFIAVEL else qtd_propria
            if not qtd:
                continue
            dados = {"preco": round(valor / qtd, 4), "valor_total": None}
        else:
            # Sem volume de material não existe preço por m³ — o custo do mês
            # entra em valor cheio (ver PedidoCustoMensal.valor_total).
            dados = {"preco": 0.0, "valor_total": round(float(valor), 2)}
        PedidoCustoMensal.objects.update_or_create(
            pedido_filho_id=pid, ano=ano, mes=mes, tipo_custo=elem, defaults=dados,
        )
        fechados.add(elem)
        n_custos += 1

    if "MATERIAL" in fechados:
        # O bônus pago já vem embutido no realizado de MATERIAL no SAP; mantê-lo
        # à parte contaria duas vezes. Só entra quando MATERIAL foi de fato
        # congelado — fechar sem escolher MATERIAL não pode zerar bonificação.
        PedidoCustoMensal.objects.update_or_create(
            pedido_filho_id=pid, ano=ano, mes=mes, tipo_custo="BONIFICACAO",
            defaults={"preco": 0.0},
        )
        fechados.add("BONIFICACAO")

    Projecao.objects.update_or_create(
        pedido_filho_id=pid, mes=mes, ano=ano,
        defaults={
            "volume_m3": round(vol_m3, 3), "fechado": True,
            "custos_fechados": ",".join(sorted(fechados)),
            # A INTENÇÃO, não o resultado: `fechados` vazio tanto pode ser
            # "fechei só o volume" quanto "pedi custos e nada tinha realizado".
            "congelar_custos": bool(pedidos_custo),
        },
    )
    return vol_m3 > 0, n_custos


@api_view(["POST"])
@trava_operacao("fechar_mes")
def fechar_mes(request):
    """
    "Fechar Mês" — iguala o volume projetado ao volume realizado (KOB1,
    elemento MATERIAL) para um único mês/ano, em todos os pedidos da grade,
    e trava a edição de volume daquele mês (fechado=True).

    Pedido com custo realizado e SEM volume de material também é fechado, com
    volume zero e o custo em valor cheio (PedidoCustoMensal.valor_total) — é o
    único jeito de o R$ existir numa tela cujo custo é preço × volume. Pedido
    sem volume E sem custo continua intocado.

    Opcionalmente, iguala também custos ao realizado: `elementos` (subset de
    ELEMENTOS_SINCRONIZAVEIS) define quais elementos, por pedido, têm seu
    PedidoCustoMensal gravado com o preço unitário realizado (valor/qtd do
    KOB1, já NET — sem conversão para bruto) — congelando esse elemento
    (Projecao.custos_fechados) para que essa fonte vença qualquer outra
    (TarifaFrete/bonus_engine) em _custo_mes_pedido, que não desconta alíquota
    de novo em elementos congelados (o KOB1 já vem líquido de PIS/COFINS).
    Se "MATERIAL" estiver entre os elementos, BONIFICACAO é automaticamente
    zerada e congelada também — o bônus pago já está embutido no realizado de
    MATERIAL no SAP, então mantê-la separada duplicaria o valor.

    Lista VAZIA fecha só o volume: nenhum custo é tocado e eles continuam vindo
    do cadastro. É o que os checkboxes do modal sempre prometeram e, entre
    20/09 e esta mudança, não cumpriam — a seleção era descartada e o
    fechamento congelava tudo que tivesse realizado.

    Body: { mes: int, ano: int, elementos?: string[] }
    """
    try:
        mes = int(request.data.get("mes", 0))
        ano = int(request.data.get("ano", 0))
    except (TypeError, ValueError):
        mes = ano = 0
    if not mes or not ano:
        return Response({"detail": "mes e ano obrigatórios"}, status=400)

    # A seleção do usuário manda. Entre 20/09 e esta mudança esta linha era
    # `elementos = ELEMENTOS_SINCRONIZAVEIS`, descartando o request: fechar sem
    # marcar nada congelava tudo que tivesse realizado, e os checkboxes do
    # modal não faziam nada.
    #
    # A regra que motivou aquilo — mês fechado não pode mostrar preço de
    # CADASTRO num elemento que ele travou para edição — continua valendo, mas
    # agora só para o que ficou de fora de uma seleção EXPLÍCITA (ver o
    # zeramento em _custo_mes_pedido, condicionado a congelar_custos). Fechar
    # sem marcar nada não trava custo nenhum, então não há o que zerar.
    #
    # Intersecção e não união: elemento desconhecido no body é ignorado em vez
    # de virar um tipo_custo inválido em PedidoCustoMensal.
    pedidos = request.data.get("elementos") or []
    if not isinstance(pedidos, (list, tuple)):
        pedidos = []
    elementos = [e for e in ELEMENTOS_SINCRONIZAVEIS if e in set(pedidos)]

    pids = list(ProjecaoGrade.objects.values_list("pedido_filho_id", flat=True))
    if not pids:
        return Response({"volumes": 0, "custos": 0})

    real_map = _realizado_bulk(pids, [(mes, ano)])

    vol_count = 0
    custo_count = 0

    valor_count = 0

    with transaction.atomic(using=alias_escrita()):
        for pid in pids:
            teve_vol, n = fechar_pedido_mes(pid, mes, ano, real_map, elementos)
            custo_count += n
            if teve_vol:
                vol_count += 1
            else:
                valor_count += 1

    return Response({"volumes": vol_count, "custos": custo_count,
                     "valores": valor_count})


@api_view(["POST"])
def reabrir_mes(request):
    """
    Reabre um mês fechado: seta fechado=False em todos os pedidos da grade para
    o mes/ano informado, liberando o volume para edição, e DESFAZ os custos que
    o fechamento gravou — o mês volta a custar pelo CADASTRO.

    Apaga os `PedidoCustoMensal` que `fechar_pedido_mes` criou, e só eles: a
    lista vem de `Projecao.custos_fechados`, que é exatamente o conjunto de
    elementos gravados naquele fechamento (lida ANTES de ser limpa). Com o
    override fora do caminho, cada elemento volta à sua fonte de cadastro —
    MATERIAL ao preço do contrato, FRETE à TarifaFrete, COLHEITA/ESTRADAS à
    tabela de Prestação de Serviço, BONIFICACAO ao bonus_engine — e OUTROS,
    que não tem cadastro nenhum, zera (é o comportamento pedido: sem fonte, sem
    custo).

    Antes daqui só a trava de precedência era removida, e os valores gravados
    ficavam como overrides manuais. O resultado era um híbrido que não era nem
    o plano nem o realizado: em 1002/Resíduo Florestal/ago-2026 o mês reaberto
    dava 135,27 R$/m³ — MATERIAL ainda no realizado (o override do fechamento
    vence o preço de contrato), FRETE de volta na tarifa e a BONIFICACAO
    reaparecendo por cima. Reabrir agora devolve o mês ao plano de verdade, que
    é o que torna possível comparar plano × realizado no mesmo volume.

    O VOLUME continua sendo o realizado gravado pelo fechamento — reabrir só o
    destrava para edição, não restaura o volume projetado original (que o
    fechamento sobrescreveu e não guardou em lugar nenhum). Para a comparação
    plano × realizado isso é o desejado: mesmo volume nos dois lados, e a
    diferença que sobra é só de preço.

    Body: { mes: int, ano: int }
    """
    try:
        mes = int(request.data.get("mes", 0))
        ano = int(request.data.get("ano", 0))
    except (TypeError, ValueError):
        mes = ano = 0
    if not mes or not ano:
        return Response({"detail": "mes e ano obrigatórios"}, status=400)

    pids = list(ProjecaoGrade.objects.values_list("pedido_filho_id", flat=True))
    if not pids:
        return Response({"ok": True, "projecoes_updated": 0, "custos_removidos": 0})

    with transaction.atomic(using=alias_escrita()):
        # Lido antes do update que limpa o campo: é a única marca de quais
        # PedidoCustoMensal vieram do fechamento, e não de digitação do usuário.
        por_elemento = {}
        for pid, cf in (Projecao.objects
                        .filter(pedido_filho_id__in=pids, mes=mes, ano=ano)
                        .exclude(custos_fechados="")
                        .values_list("pedido_filho_id", "custos_fechados")):
            for elem in cf.split(","):
                if elem:
                    por_elemento.setdefault(elem, []).append(pid)

        custos_removidos = 0
        for elem, lista in por_elemento.items():
            n, _ = PedidoCustoMensal.objects.filter(
                pedido_filho_id__in=lista, ano=ano, mes=mes, tipo_custo=elem,
            ).delete()
            custos_removidos += n

        updated = Projecao.objects.filter(
            pedido_filho_id__in=pids, mes=mes, ano=ano
        ).update(fechado=False, custos_fechados='', congelar_custos=False)

    cache.clear()  # os mapas de custo/projeção do mês mudaram
    return Response({
        "ok": True,
        "projecoes_updated": updated,
        "custos_removidos": custos_removidos,
    })


def projecao_futura_por_contrato_id(ano_base=None):
    """
    Soma volume_m3 de Projecao para TODOS os meses futuros (mês atual em
    diante, em qualquer safra) — não só a safra `ano_base` —, por Contrato.id,
    somando os pedidos filhos de TODAS as filiais, mesmo padrão de
    `entregue_por_contrato_id` (romaneios.py). O "Saldo Projetado" (Qtde Ctr −
    Entregue − Qtde Projeção futura) é um total entre safras: não varia com a
    safra em exibição nem com filtro de Filial. `ano_base` é aceito só por
    compatibilidade com chamadas existentes e não é usado para filtrar.

    Sem argumento que afete o resultado (`ano_base` é ignorado) — cacheada
    com chave fixa, mesmo padrão de `entregue_por_contrato_id`
    (romaneios.py): chamada uma vez por contrato com bônus Fim de
    Contrato/Volume Acumulado dentro de `montar_bonus_map`
    (bonus_engine.py), então sem cache virava uma varredura completa de
    `Projecao` repetida a cada contrato.

    Derivada de projecao_futura_por_contrato_e_filial_id (ver o porquê lá).
    """
    key = "projecao_futura_por_contrato_id"
    cached = cache.get(key)
    if cached is not None:
        return cached

    resultado = {cid: sum(por_filial.values())
                 for cid, por_filial in projecao_futura_por_contrato_e_filial_id().items()}

    cache.set(key, resultado, CACHE_TTL_SEGUNDOS)
    return resultado


def projecao_futura_por_contrato_e_filial_id():
    """
    Como projecao_futura_por_contrato_id, mas aberto por filial:
    dict[contrato_id][filial] = volume projetado futuro.

    Existe para o vínculo de filiais da bonificação
    (Contrato.filiais_bonificacao), que precisa do portão do FIM_CONTRATO
    restrito às filiais vinculadas. Somar as filiais de um contrato devolve
    exatamente o mapa por contrato, que é derivado deste — gêmea de
    romaneios.py::entregue_por_contrato_e_filial_id, mesmo motivo.
    """
    from django.db.models import Q

    key = "projecao_futura_por_contrato_e_filial_id"
    cached = cache.get(key)
    if cached is not None:
        return cached

    hoje = _date.today()
    # Chave é o id do pedido (único), então aqui não existe o colapso por
    # numero_pedido repetido que a gêmea do ZCP015 tem.
    ped_to_alvo = {pid: (cid, filial or "")
                   for pid, cid, filial in PedidoFilho.objects.values_list("id", "contrato_id", "filial")}

    resultado = {}
    qs = Projecao.objects.filter(
        Q(ano__gt=hoje.year) | Q(ano=hoje.year, mes__gte=hoje.month)
    ).values_list("pedido_filho_id", "mes", "ano", "volume_m3")
    for pedido_filho_id, mes, ano, volume_m3 in qs:
        alvo = ped_to_alvo.get(pedido_filho_id)
        if not alvo:
            continue
        cid, filial = alvo
        por_filial = resultado.setdefault(cid, {})
        por_filial[filial] = por_filial.get(filial, 0) + (volume_m3 or 0)
    cache.set(key, resultado, CACHE_TTL_SEGUNDOS)
    return resultado


def _projecao_futura_por_contrato(ano_base):
    """Como projecao_futura_por_contrato_id, mas chaveado por numero_contrato (API)."""
    from core.models import Contrato

    por_id = projecao_futura_por_contrato_id(ano_base)
    cid_to_numero = dict(Contrato.objects.values_list("id", "numero_contrato"))
    resultado = {}
    for cid, v in por_id.items():
        numero_contrato = cid_to_numero.get(cid)
        if not numero_contrato:
            continue
        resultado[numero_contrato] = resultado.get(numero_contrato, 0) + v
    return resultado


@api_view(["GET"])
def projecao_futura_por_contrato(request, ano_base):
    return Response(_projecao_futura_por_contrato(ano_base))


def _meses_intervalo(ano_ini, mes_ini, ano_fim, mes_fim):
    """Lista de (mes, ano) contínua de (mes_ini/ano_ini) até (mes_fim/ano_fim), inclusive."""
    out = []
    m, a = mes_ini, ano_ini
    while (a, m) <= (ano_fim, mes_fim):
        out.append((m, a))
        m += 1
        if m > 12:
            m = 1
            a += 1
    return out


def _mes_mais_n(ano, mes, n):
    """(mes, ano) deslocado n meses para frente (n=0 devolve o próprio mês)."""
    total = ano * 12 + (mes - 1) + n
    return total % 12 + 1, total // 12


@api_view(["POST"])
def distribuir_saldo_projetado(request):
    """
    Distribui o Saldo Projetado de cada contrato (Qtde Ctr − Entregue) entre
    os meses AINDA VAZIOS, do mês SEGUINTE ao atual até a data de validade do
    contrato (data_fim) — nunca distribui no mês corrente — pode ultrapassar
    a safra corrente e cair na seguinte. Se o contrato já estiver vencido
    (data_fim anterior ao mês atual), distribui pelos próximos 6 meses a
    partir do mês seguinte ao atual. Escreve em Projecao.volume_m3 —
    o mesmo campo da digitação manual, para o cálculo de custo
    (_custo_mes_pedido) continuar funcionando automaticamente.

    Contrato com mais de um PedidoFilho na grade: o saldo do contrato é
    dividido igualmente entre os pedidos antes de ratear pelos meses vazios
    de cada um. Meses que já têm volume lançado nunca são sobrescritos.

    Body: { dry_run?: bool (default True) }
    """
    from core.views.romaneios import entregue_por_contrato_id
    from django.db.models import Q

    dry_run = request.data.get("dry_run", True)
    dry_run = dry_run if isinstance(dry_run, bool) else str(dry_run).lower() not in ("false", "0", "")

    hoje = _date.today()

    pids = list(ProjecaoGrade.objects.values_list("pedido_filho_id", flat=True))
    if not pids:
        return Response({"dry_run": dry_run, "contratos_afetados": 0,
                          "pedidos_afetados": 0, "meses_preenchidos": 0, "detalhes": []})

    pedidos = list(PedidoFilho.objects.filter(id__in=pids).select_related("contrato"))
    pedidos_por_contrato = {}
    for p in pedidos:
        pedidos_por_contrato.setdefault(p.contrato_id, []).append(p)

    entregue_map = entregue_por_contrato_id()

    # Tudo que já está lançado em qualquer mês futuro (mês atual em diante) —
    # usado para não sobrescrever mês já preenchido e para descontar do saldo
    # a alocar dentro da janela específica de cada contrato.
    ped_ids = [p.id for p in pedidos]
    volume_existente_por_pedido_mes = {}  # (pedido_id, mes, ano) -> volume_m3
    qs = Projecao.objects.filter(
        pedido_filho_id__in=ped_ids
    ).filter(
        Q(ano__gt=hoje.year) | Q(ano=hoje.year, mes__gte=hoje.month)
    ).values_list("pedido_filho_id", "mes", "ano", "volume_m3")
    for pedido_filho_id, mes, ano, volume_m3 in qs:
        volume_existente_por_pedido_mes[(pedido_filho_id, mes, ano)] = volume_m3 or 0

    detalhes = []
    total_meses_preenchidos = 0
    contratos_afetados = 0
    pedidos_afetados = 0

    with transaction.atomic(using=alias_escrita()):
        for cid, peds in pedidos_por_contrato.items():
            contrato = peds[0].contrato
            qtde_ctr = contrato.quantidade_contrato or 0
            entregue = entregue_map.get(cid, 0) or 0
            saldo_total = max(0, qtde_ctr - entregue)
            if saldo_total <= 0:
                continue

            data_fim = contrato.data_fim
            contrato_vencido = (data_fim.year, data_fim.month) < (hoje.year, hoje.month)
            # Nunca distribui no mês corrente -- o padrão é sempre o mês
            # seguinte ao atual (só recua para data_inicio se o contrato
            # ainda nem começou).
            mes_seguinte, ano_seguinte = _mes_mais_n(hoje.year, hoje.month, 1)
            if contrato_vencido:
                # Vigência já passou -- distribui pelos próximos 6 meses a
                # partir do mês seguinte ao atual (mês seguinte + 5 = 6 meses no total).
                fim_mes, fim_ano = _mes_mais_n(ano_seguinte, mes_seguinte, 5)
            else:
                fim_mes, fim_ano = data_fim.month, data_fim.year
            # Contrato que só começa no futuro (data_inicio depois do mês
            # seguinte ao atual): a janela só começa no mês de início, não no
            # mês seguinte -- não faz sentido distribuir volume antes do
            # contrato existir. Caso contrário, a janela começa sempre no mês
            # seguinte ao atual -- nunca no mês corrente.
            data_inicio = contrato.data_inicio
            if not contrato_vencido and data_inicio and (data_inicio.year, data_inicio.month) > (ano_seguinte, mes_seguinte):
                inicio_ano, inicio_mes = data_inicio.year, data_inicio.month
            else:
                inicio_ano, inicio_mes = ano_seguinte, mes_seguinte
            janela = _meses_intervalo(inicio_ano, inicio_mes, fim_ano, fim_mes)

            ja_projetado_janela = sum(
                volume_existente_por_pedido_mes.get((p.id, m, a), 0)
                for p in peds for m, a in janela
            )
            saldo_a_alocar = max(0, saldo_total - ja_projetado_janela)
            if saldo_a_alocar <= 0:
                continue

            saldo_por_pedido = saldo_a_alocar / len(peds)
            contrato_teve_mes_preenchido = False

            for p in peds:
                # Mês fechado nunca recebe distribuição, mesmo estando vazio e no
                # futuro: fechado é imutável até alguém reabrir. Na prática a
                # janela já começa no mês seguinte ao atual, mas o filtro não é
                # redundante — nada impede um mês futuro ter sido fechado à mão.
                fechados_p = _meses_fechados_de(p.id, janela)
                meses_vazios = [
                    (m, a) for m, a in janela
                    if not volume_existente_por_pedido_mes.get((p.id, m, a))
                    and (m, a) not in fechados_p
                ]
                if not meses_vazios:
                    continue
                valor_mensal = round(saldo_por_pedido / len(meses_vazios), 3)
                if valor_mensal <= 0:
                    continue
                for mes, ano in meses_vazios:
                    if not dry_run:
                        Projecao.objects.update_or_create(
                            pedido_filho_id=p.id, mes=mes, ano=ano,
                            defaults={"volume_m3": valor_mensal},
                        )
                    total_meses_preenchidos += 1
                detalhes.append({
                    "contrato_id": cid, "numero_contrato": contrato.numero_contrato or "",
                    "pedido_filho_id": p.id, "filial": p.filial,
                    "saldo_pedido": round(saldo_por_pedido, 3),
                    "meses_preenchidos": len(meses_vazios),
                    "valor_mensal": valor_mensal,
                    "contrato_vencido": contrato_vencido,
                })
                pedidos_afetados += 1
                contrato_teve_mes_preenchido = True

            if contrato_teve_mes_preenchido:
                contratos_afetados += 1

        if dry_run:
            transaction.set_rollback(True, using=alias_escrita())

    return Response({
        "dry_run": dry_run,
        "contratos_afetados": contratos_afetados,
        "pedidos_afetados": pedidos_afetados,
        "meses_preenchidos": total_meses_preenchidos,
        "detalhes": detalhes,
    })
