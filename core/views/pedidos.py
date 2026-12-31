from rest_framework.decorators import api_view
from rest_framework.response import Response
from django.shortcuts import get_object_or_404
from django.core.cache import cache

from core.models import PedidoFilho, OrdemProducao, Contrato
from core.serializers import PedidoFilhoSerializer, PedidoFilhoCreateSerializer


@api_view(["GET", "POST"])
def lista(request):
    if request.method == "GET":
        qs = PedidoFilho.objects.select_related("contrato__fornecedor").prefetch_related("ordens")
        if request.GET.get("contrato_id"):
            qs = qs.filter(contrato_id=request.GET["contrato_id"])
        if request.GET.get("filial"):
            qs = qs.filter(filial=request.GET["filial"])
        if request.GET.get("numero_pedido"):
            qs = qs.filter(numero_pedido=request.GET["numero_pedido"])
        return Response(PedidoFilhoSerializer(qs, many=True).data)

    ser = PedidoFilhoCreateSerializer(data=request.data)
    ser.is_valid(raise_exception=True)
    pedido = ser.save()
    # numero_pedido/contrato_id/filial deste pedido alimentam os mapas
    # bulk cacheados de core/views/romaneios.py (entregue_por_contrato_id,
    # entregue_por_contrato_e_mes_filtrado, zcp015_entregue_por_pedido_mes,
    # zcp015_recebimento_diario) — um pedido novo/editado/removido precisa
    # invalidar essas entradas. Mesmo padrão de cache.clear() de
    # core/views/kob1.py::importar.
    cache.clear()
    return Response(PedidoFilhoSerializer(pedido).data, status=201)


@api_view(["GET", "PATCH", "DELETE"])
def detalhe(request, pk):
    p = get_object_or_404(PedidoFilho.objects.prefetch_related("ordens"), pk=pk)
    if request.method == "GET":
        return Response(PedidoFilhoSerializer(p).data)
    if request.method == "PATCH":
        ser = PedidoFilhoSerializer(p, data=request.data, partial=True)
        ser.is_valid(raise_exception=True)
        ser.save()
        cache.clear()  # ver comentário em lista() acima
        return Response(PedidoFilhoSerializer(p).data)
    p.delete()
    cache.clear()  # ver comentário em lista() acima
    return Response(status=204)


@api_view(["POST"])
def adicionar_ordem(request, pk):
    """Adiciona uma ordem de produção ao pedido."""
    p = get_object_or_404(PedidoFilho, pk=pk)
    num = request.data.get("numero_ordem", "").strip()
    if not num:
        return Response({"detail": "numero_ordem obrigatório"}, status=400)
    ordem, created = OrdemProducao.objects.get_or_create(
        pedido_filho=p, numero_ordem=num,
        defaults={"descricao": request.data.get("descricao", "")},
    )
    return Response({"id": ordem.id, "numero_ordem": ordem.numero_ordem, "created": created})


@api_view(["DELETE"])
def remover_ordem(request, pk, ordem_id):
    """Remove uma ordem de produção do pedido."""
    get_object_or_404(OrdemProducao, pk=ordem_id, pedido_filho_id=pk).delete()
    return Response(status=204)
