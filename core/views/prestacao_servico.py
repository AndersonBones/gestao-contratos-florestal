from rest_framework.decorators import api_view
from rest_framework.response import Response
from django.core.cache import cache
from django.shortcuts import get_object_or_404

from core.models import ContratoPrestacaoServico, PrestacaoServicoAlvo
from core.serializers import (
    ContratoPrestacaoServicoSerializer,
    ContratoPrestacaoServicoCreateSerializer,
    PrestacaoServicoAlvoSerializer,
)
from core.views.analises import _fazenda_map

# Toda escrita limpa o cache porque o preço daqui alimenta o custo projetado
# via core/views/projecoes.py::_prestacao_map — mesmo motivo (e mesma solução
# bruta) de core/views/tabela_frete.py para a TarifaFrete.
_MOTIVO_CACHE = "ver core/views/projecoes.py::_prestacao_map"

_PREFETCH = ("alvos__contrato_compra__fornecedor",)


def _qs():
    return (ContratoPrestacaoServico.objects
            .select_related("prestador")
            .prefetch_related(*_PREFETCH))


def _contexto(objs):
    """fazenda_map de todos os contratos de compra alvo, numa consulta só —
    sem ele o serializer cai no fallback por alvo (1 query cada)."""
    cids = {a.contrato_compra_id for o in objs for a in o.alvos.all()}
    return {"fazenda_map": _fazenda_map(cids)} if cids else {}


@api_view(["GET", "POST"])
def lista(request):
    if request.method == "GET":
        qs = _qs()
        prestador = request.query_params.get("prestador_id")
        tipo      = request.query_params.get("tipo")
        ativo     = request.query_params.get("ativo")
        compra    = request.query_params.get("contrato_compra_id")

        if prestador:
            qs = qs.filter(prestador_id=prestador)
        if tipo:
            qs = qs.filter(alvos__tipo=tipo).distinct()
        if ativo is not None and ativo != "":
            qs = qs.filter(ativo=ativo in ("1", "true", "True"))
        if compra:
            qs = qs.filter(alvos__contrato_compra_id=compra).distinct()

        objs = list(qs)
        return Response(ContratoPrestacaoServicoSerializer(
            objs, many=True, context=_contexto(objs)).data)

    ser = ContratoPrestacaoServicoCreateSerializer(data=request.data)
    if not ser.is_valid():
        return Response(ser.errors, status=400)
    obj = ser.save()
    cache.clear()  # ver core/views/projecoes.py::_prestacao_map
    obj = _qs().get(pk=obj.pk)
    return Response(ContratoPrestacaoServicoSerializer(
        obj, context=_contexto([obj])).data, status=201)


@api_view(["GET", "PATCH", "DELETE"])
def detalhe(request, pk):
    obj = get_object_or_404(_qs(), pk=pk)

    if request.method == "GET":
        return Response(ContratoPrestacaoServicoSerializer(
            obj, context=_contexto([obj])).data)

    if request.method == "PATCH":
        ser = ContratoPrestacaoServicoSerializer(obj, data=request.data, partial=True)
        if not ser.is_valid():
            return Response(ser.errors, status=400)
        obj = ser.save()
        cache.clear()  # ver core/views/projecoes.py::_prestacao_map
        obj = _qs().get(pk=obj.pk)
        return Response(ContratoPrestacaoServicoSerializer(
            obj, context=_contexto([obj])).data)

    obj.delete()
    cache.clear()  # ver core/views/projecoes.py::_prestacao_map
    return Response(status=204)


@api_view(["POST"])
def adicionar_alvo(request, pk):
    contrato = get_object_or_404(ContratoPrestacaoServico, pk=pk)
    try:
        compra_id = int(request.data.get("contrato_compra_id"))
    except (TypeError, ValueError):
        return Response({"detail": "contrato_compra_id obrigatório."}, status=400)
    tipo = request.data.get("tipo")
    if tipo not in dict(PrestacaoServicoAlvo.TIPOS):
        return Response({"detail": "tipo deve ser COLHEITA ou ESTRADAS."}, status=400)

    if contrato.alvos.filter(contrato_compra_id=compra_id, tipo=tipo).exists():
        return Response({"detail": "Este contrato de compra já está neste tipo."}, status=400)

    alvo = PrestacaoServicoAlvo.objects.create(
        contrato_prestacao=contrato, contrato_compra_id=compra_id, tipo=tipo)
    cache.clear()  # ver core/views/projecoes.py::_prestacao_map
    alvo = PrestacaoServicoAlvo.objects.select_related(
        "contrato_compra__fornecedor").get(pk=alvo.pk)
    return Response(PrestacaoServicoAlvoSerializer(
        alvo, context={"fazenda_map": _fazenda_map({compra_id})}).data, status=201)


@api_view(["DELETE"])
def remover_alvo(request, pk, alvo_id):
    alvo = get_object_or_404(PrestacaoServicoAlvo, pk=alvo_id, contrato_prestacao_id=pk)
    alvo.delete()
    cache.clear()  # ver core/views/projecoes.py::_prestacao_map
    return Response(status=204)
