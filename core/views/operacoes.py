"""
Fila de gravação (core/services/operacoes.py): a tela acompanha a operação
que mandou rodar, e qualquer tela consulta quando cada base foi atualizada.
"""
from rest_framework.decorators import api_view
from rest_framework.response import Response

from core.services import operacoes


@api_view(["GET"])
def lista(request):
    """As operações desta máquina (em andamento e terminadas há pouco)."""
    return Response({"operacoes": operacoes.ativas()})


@api_view(["GET"])
def detalhe(request, op_id):
    op = operacoes.consultar(op_id)
    if op is None:
        return Response({"detail": "Operação não encontrada: o app pode ter sido reiniciado no meio. "
                                   "Confira na tela da base se os dados entraram."}, status=404)
    return Response(op)


# Base → modelo do histórico de importação (todas têm `importado_em`).
_LOGS = {
    "ZCP015": "ZCP015ImportLog", "ZSD033N": "ZSD033NImportLog", "SGF": "SgfImportLog",
    "KOB1": "Kob1ImportLog", "FBL1N": "Fbl1nImportLog", "ZMM172": "Zmm172ImportLog",
    "Medição Clientes": "MedicaoClienteImportLog",
}


@api_view(["GET"])
def bases(request):
    """Quando cada base foi importada pela última vez — as telas de relatório
    mostram, para quem lê o número saber de quando ele é."""
    from core import models
    saida = {}
    for base, nome in _LOGS.items():
        ultimo = getattr(models, nome).objects.order_by("-importado_em").values_list("importado_em", flat=True).first()
        saida[base] = ultimo.isoformat() if ultimo else None
    # Última atualização do Portal de Campo feita por este app (botão ou
    # automática depois de importar) — a Operação de Colheita mostra.
    from core.services.ponte_online import ULTIMA
    return Response({"bases": saida, "portal": dict(ULTIMA) or None})
