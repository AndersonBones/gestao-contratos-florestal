from rest_framework.decorators import api_view
from rest_framework.response import Response
from django.shortcuts import get_object_or_404
from core.models import ContratoVendaComercial
from core.serializers import ContratoVendaComercialSerializer

_SEL = ("cliente",)


def _row(obj):
    return {
        "id":               obj.id,
        "numero_jur":       obj.numero_jur,
        "cliente_id":       obj.cliente_id,
        "cliente_nome":     obj.cliente.nome,
        "cliente_bp":       obj.cliente.bp,
        "unidade_medida":   obj.unidade_medida,
        "quantidade_total": obj.quantidade_total,
        "preco_unitario":   obj.preco_unitario,
        "data_inicio":      obj.data_inicio,
        "data_fim":         obj.data_fim,
        "ativo":            obj.ativo,
        "criado_em":        obj.criado_em,
        "atualizado_em":    obj.atualizado_em,
    }


@api_view(["GET", "POST"])
def lista(request):
    if request.method == "GET":
        qs = ContratoVendaComercial.objects.select_related(*_SEL)
        return Response([_row(o) for o in qs])

    ser = ContratoVendaComercialSerializer(data=request.data)
    if not ser.is_valid():
        return Response(ser.errors, status=400)
    obj = ser.save()
    obj = ContratoVendaComercial.objects.select_related(*_SEL).get(pk=obj.pk)
    return Response(_row(obj), status=201)


@api_view(["GET", "PATCH", "DELETE"])
def detalhe(request, pk):
    obj = get_object_or_404(ContratoVendaComercial.objects.select_related(*_SEL), pk=pk)
    if request.method == "GET":
        return Response(_row(obj))

    if request.method == "PATCH":
        ser = ContratoVendaComercialSerializer(obj, data=request.data, partial=True)
        if not ser.is_valid():
            return Response(ser.errors, status=400)
        obj = ser.save()
        obj = ContratoVendaComercial.objects.select_related(*_SEL).get(pk=obj.pk)
        return Response(_row(obj))

    obj.delete()
    return Response(status=204)
