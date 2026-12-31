from rest_framework.decorators import api_view, parser_classes
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response
from django.core.cache import cache
from django.shortcuts import get_object_or_404

from core.models import TarifaFrete
from core.services import zles018
from core.services.operacoes import em_segundo_plano
from core.utils_lock import trava_operacao
from core.serializers import TarifaFreteSerializer
from core.views.analises import _fazenda_map


@api_view(["GET", "POST"])
def lista(request):
    if request.method == "GET":
        qs = TarifaFrete.objects.select_related("contrato__fornecedor")
        if request.GET.get("contrato_id"):
            qs = qs.filter(contrato_id=request.GET["contrato_id"])
        qs = list(qs)
        fazenda_map = _fazenda_map({t.contrato_id for t in qs})
        return Response(TarifaFreteSerializer(qs, many=True, context={"fazenda_map": fazenda_map}).data)

    ser = TarifaFreteSerializer(data=request.data)
    ser.is_valid(raise_exception=True)
    obj = ser.save()
    cache.clear()  # ver core/views/projecoes.py::_tarifa_frete_map
    return Response(TarifaFreteSerializer(obj).data, status=201)


@api_view(["PATCH", "DELETE"])
def detalhe(request, pk):
    obj = get_object_or_404(TarifaFrete, pk=pk)
    if request.method == "DELETE":
        obj.delete()
        cache.clear()  # ver core/views/projecoes.py::_tarifa_frete_map
        return Response(status=204)
    ser = TarifaFreteSerializer(obj, data=request.data, partial=True)
    ser.is_valid(raise_exception=True)
    ser.save()
    cache.clear()  # ver core/views/projecoes.py::_tarifa_frete_map
    return Response(TarifaFreteSerializer(obj).data)


# ── Importar ZLES018 (core/services/zles018.py) ─────────────────────────────
# A prévia só lê (na hora, sem fila); importar grava pela fila de gravação e
# refaz o plano lendo do banco de rede, então grava o que vale no momento.

def _json(plano):
    def conv(d):
        return {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in d.items()}
    return {**plano, "acoes": [conv(a) for a in plano["acoes"]]}


def _linhas(request):
    arquivo = request.FILES.get("arquivo")
    if not arquivo:
        raise zles018.PlanilhaInvalida("Arquivo não enviado")
    return zles018.ler(arquivo)


@api_view(["POST"])
@parser_classes([MultiPartParser])
def zles018_previa(request):
    try:
        return Response(_json(zles018.plano(_linhas(request))))
    except zles018.PlanilhaInvalida as e:
        return Response({"detail": str(e)}, status=400)


@api_view(["POST"])
@parser_classes([MultiPartParser])
@em_segundo_plano("ZLES018", "importar")
@trava_operacao("import_zles018")
def zles018_importar(request):
    try:
        return Response(_json(zles018.aplicar(_linhas(request))))
    except zles018.PlanilhaInvalida as e:
        return Response({"detail": str(e)}, status=400)
