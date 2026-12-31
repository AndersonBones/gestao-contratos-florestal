from rest_framework.decorators import api_view
from rest_framework.response import Response
from django.shortcuts import get_object_or_404

from core.models import ContratoCustoMensal
from core.serializers import CustoMensalSerializer


@api_view(["GET", "POST"])
def lista(request):
    if request.method == "GET":
        qs = ContratoCustoMensal.objects.all()
        if request.GET.get("contrato_id"):
            qs = qs.filter(contrato_id=request.GET["contrato_id"])
        if request.GET.get("tipo_custo"):
            qs = qs.filter(tipo_custo=request.GET["tipo_custo"])
        if request.GET.get("ano"):
            qs = qs.filter(ano=request.GET["ano"])
        return Response(CustoMensalSerializer(qs, many=True).data)

    contrato_id = request.data.get("contrato_id")
    if not contrato_id:
        return Response({"detail": "contrato_id é obrigatório"}, status=400)

    existe = ContratoCustoMensal.objects.filter(
        contrato_id=contrato_id,
        ano=request.data.get("ano"),
        mes=request.data.get("mes"),
        tipo_custo=request.data.get("tipo_custo"),
    ).exists()
    if existe:
        return Response({"detail": "Registro já existe — use PATCH para atualizar"}, status=409)
    ser = CustoMensalSerializer(data=request.data)
    ser.is_valid(raise_exception=True)
    ser.save()
    return Response(ser.data, status=201)


@api_view(["PATCH", "DELETE"])
def detalhe(request, pk):
    cm = get_object_or_404(ContratoCustoMensal, pk=pk)
    if request.method == "PATCH":
        ser = CustoMensalSerializer(cm, data=request.data, partial=True)
        ser.is_valid(raise_exception=True)
        ser.save()
        return Response(ser.data)
    cm.delete()
    return Response(status=204)
