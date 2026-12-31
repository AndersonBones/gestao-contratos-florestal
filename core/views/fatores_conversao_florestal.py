from rest_framework.decorators import api_view
from rest_framework.response import Response
from django.shortcuts import get_object_or_404
from core.models import FatorConversaoFlorestal
from core.serializers import FatorConversaoFlorestalSerializer


def _row(obj):
    return {
        "id":                    obj.id,
        "material_venda_id":     obj.material_venda_id,
        "material_venda_desc":   obj.material_venda.descricao,
        "material_venda_tipo":   obj.material_venda.tipo,
        "contrato_jur_id":       obj.contrato_jur_id,
        "contrato_jur_numero":   obj.contrato_jur.numero_jur if obj.contrato_jur_id else "",
        "contrato_jur_fazenda":  obj.contrato_jur.fazenda  if obj.contrato_jur_id else "",
        "ano":                   obj.ano,
        "mes":                   obj.mes,
        "fator_conversao":       obj.fator_conversao,
        "observacoes":           obj.observacoes or "",
        "criado_em":             obj.criado_em,
        "atualizado_em":         obj.atualizado_em,
    }


_SEL = ("material_venda", "contrato_jur")


@api_view(["GET", "POST"])
def lista(request):
    if request.method == "GET":
        qs = (FatorConversaoFlorestal.objects
              .select_related(*_SEL)
              .order_by("contrato_jur__numero_jur", "material_venda", "ano", "mes"))

        material = request.query_params.get("material")
        ano      = request.query_params.get("ano")
        mes      = request.query_params.get("mes")
        tipo     = request.query_params.get("tipo")
        jur_id   = request.query_params.get("contrato_jur_id")

        if material:
            qs = qs.filter(material_venda_id=material)
        if ano:
            qs = qs.filter(ano=ano)
        if mes:
            qs = qs.filter(mes=mes)
        if tipo:
            qs = qs.filter(material_venda__tipo=tipo)
        if jur_id:
            qs = qs.filter(contrato_jur_id=jur_id)

        return Response([_row(o) for o in qs])

    ser = FatorConversaoFlorestalSerializer(data=request.data)
    if not ser.is_valid():
        return Response(ser.errors, status=400)
    obj = ser.save()
    obj = FatorConversaoFlorestal.objects.select_related(*_SEL).get(pk=obj.pk)
    return Response(_row(obj), status=201)


@api_view(["GET", "PATCH", "DELETE"])
def detalhe(request, pk):
    obj = get_object_or_404(
        FatorConversaoFlorestal.objects.select_related(*_SEL), pk=pk
    )

    if request.method == "GET":
        return Response(_row(obj))

    if request.method == "PATCH":
        ser = FatorConversaoFlorestalSerializer(obj, data=request.data, partial=True)
        if not ser.is_valid():
            return Response(ser.errors, status=400)
        obj = ser.save()
        obj = FatorConversaoFlorestal.objects.select_related(*_SEL).get(pk=obj.pk)
        return Response(_row(obj))

    obj.delete()
    return Response(status=204)
