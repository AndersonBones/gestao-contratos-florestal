from rest_framework.decorators import api_view
from rest_framework.response import Response
from django.core.cache import cache
from django.db import transaction
from core.db_router import alias_escrita
from django.shortcuts import get_object_or_404

from core.models import ProjecaoGrade, PedidoFilho, Projecao, PedidoCustoMensal


@api_view(["GET"])
def listar(request):
    """Retorna lista de pedido_filho_ids ativos na grade, e quantos pedidos
    cada contrato tem na grade (contagem pura, sem filtro de período/safra/
    filial — mesma base usada por distribuir_saldo_projetado e pelo export
    para dividir o saldo do contrato entre seus destinos)."""
    ids = list(ProjecaoGrade.objects.values_list("pedido_filho_id", flat=True))
    pedidos_por_contrato = {}
    for numero_contrato in PedidoFilho.objects.filter(id__in=ids).values_list(
        "contrato__numero_contrato", flat=True
    ):
        if numero_contrato:
            pedidos_por_contrato[numero_contrato] = pedidos_por_contrato.get(numero_contrato, 0) + 1
    return Response({"ids": ids, "pedidos_por_contrato": pedidos_por_contrato})


@api_view(["POST"])
def adicionar(request):
    """
    Adiciona um pedido à grade. Body: { pedido_filho_id }

    Se o pedido entra numa grade que já tem meses FECHADOS, ele entra já fechado
    nesses meses, com o realizado do KOB1. Sem isso ele ficava num limbo: a tela
    pinta o mês de fechado e a célula dele aceita edição, porque o fechamento
    daquele mês já tinha passado — foi o que aconteceu com 4 pedidos adicionados
    cinco minutos depois de os meses serem refechados. Fechar o mês é fechar a
    coluna inteira, e a coluna inclui quem chega depois.
    """
    pid = request.data.get("pedido_filho_id")
    if not pid:
        return Response({"detail": "pedido_filho_id obrigatório"}, status=400)
    pedido = get_object_or_404(PedidoFilho, pk=pid)
    created, fechados = incluir_na_grade(pedido)
    return Response({"pedido_filho_id": pedido.id, "created": created,
                     "meses_fechados": fechados})


def incluir_na_grade(pedido):
    """Põe o pedido na grade (ver `adicionar`) e devolve (criado, meses
    fechados). Também usada pelo cadastro automático a partir da ZMM172
    (core/services/zmm172_cadastro.py), para o pedido novo nascer igual a um
    incluído à mão."""
    with transaction.atomic(using=alias_escrita()):
        _, created = ProjecaoGrade.objects.get_or_create(pedido_filho=pedido)

        fechados = 0
        if created:
            # Mês fechado = mês com algum pedido da grade fechado (mesmo critério
            # do cabeçalho da tela). O pedido recém-entrado ainda não conta.
            meses = sorted({
                (a, m) for m, a in
                Projecao.objects.filter(fechado=True)
                .exclude(pedido_filho=pedido)
                .values_list("mes", "ano").distinct()
            })
            if meses:
                # Import local: projecoes.py importa deste módulo em tempo de
                # request, e no topo daria ciclo.
                from core.views.projecoes import _realizado_bulk, fechar_pedido_mes
                # O pedido novo tem de nascer igual aos irmãos daquele mês,
                # inclusive na INTENÇÃO do fechamento: mês fechado só do volume
                # (nenhum irmão com congelar_custos) recebe lista vazia, e os
                # custos dele seguem o cadastro como os dos demais. Sem isto o
                # recém-chegado seria o único do mês a zerar custo.
                meses_congelados = {
                    (a, m) for m, a in
                    Projecao.objects.filter(fechado=True, congelar_custos=True)
                    .exclude(pedido_filho=pedido)
                    .values_list("mes", "ano").distinct()
                }
                real_map = _realizado_bulk([pedido.id], [(m, a) for a, m in meses])
                for ano, mes in meses:
                    fechar_pedido_mes(
                        pedido.id, mes, ano, real_map,
                        None if (ano, mes) in meses_congelados else [])
                    fechados += 1
                cache.clear()   # a grade lê agregações cacheadas do KOB1

    return created, fechados


@api_view(["DELETE"])
def remover(request, pedido_filho_id):
    """
    Remove um pedido da grade e limpa volumes/custos projetados.

    Recusa (409) se o pedido tiver ALGUM mês fechado: apagar por aqui é a via
    mais destrutiva de alterar um mês fechado — leva junto a Projecao e todos os
    PedidoCustoMensal, incluindo o realizado congelado no fechamento. Mês
    fechado só muda depois de "Reabrir" (ver _bloqueio_mes_fechado em
    core/views/projecoes.py).
    """
    fechados = list(
        Projecao.objects
        .filter(pedido_filho_id=pedido_filho_id, fechado=True)
        .values_list("mes", "ano")
    )
    if fechados:
        from core.views.projecoes import HTTP_MES_FECHADO
        return Response(
            {"detail": "Pedido tem mês fechado — reabra antes de remover da grade.",
             "mes_fechado": True,
             "meses": sorted(f"{m:02d}/{a}" for m, a in fechados)},
            status=HTTP_MES_FECHADO,
        )
    ProjecaoGrade.objects.filter(pedido_filho_id=pedido_filho_id).delete()
    Projecao.objects.filter(pedido_filho_id=pedido_filho_id).delete()
    PedidoCustoMensal.objects.filter(pedido_filho_id=pedido_filho_id).delete()
    return Response(status=204)
