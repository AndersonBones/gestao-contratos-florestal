"""
Endpoints do fechamento de bonificação — ver core/services/fechamento_bonificacao.py.

Ficam em /contratos/ (urls_contratos), junto do resto da aba Bonificação: a
escrita exige a mesma permissão de Cadastros que o envio do e-mail de
bonificação.
"""
from django.shortcuts import get_object_or_404
from rest_framework.decorators import api_view
from rest_framework.response import Response

from core.models import FechamentoBonificacao, FechamentoBonificacaoPedido, Fornecedor
from core.services import fechamento_bonificacao as svc
from core.views.relatorio_fornecedor import FILTROS, PERIODO, _params, _usuario


def _erro(e):
    return Response({"detail": str(e)}, status=400)


@api_view(["GET", "POST"])
def lista(request):
    """GET: fechamentos (filtros: fornecedor_id, status, exercicio, periodo).
    POST: fecha a bonificação de um fornecedor no período da tela."""
    if request.method == "GET":
        g = request.GET
        return Response(svc.listar(fornecedor_id=g.get("fornecedor_id") or None,
                                   status=g.get("status") or None,
                                   exercicio=g.get("exercicio") or None,
                                   meses=g.get("periodo") or None))
    fornecedor = get_object_or_404(Fornecedor, pk=request.data.get("fornecedor_id"))
    try:
        fech = svc.fechar(fornecedor, _params(request, PERIODO), _params(request, FILTROS),
                          request.data.get("itens") or [], usuario=_usuario(request),
                          observacoes=request.data.get("observacoes") or "")
    except svc.ErroFechamento as e:
        return _erro(e)
    return Response(svc.fechamento_json(fech), status=201)


@api_view(["GET"])
def previa(request):
    """O que o fechamento gravaria — pedidos com bônus no período, valores e
    os que já estão fechados. Não grava."""
    fornecedor = get_object_or_404(Fornecedor, pk=request.GET.get("fornecedor_id"))
    try:
        return Response(svc.previa(fornecedor, _params(request, PERIODO),
                                   _params(request, FILTROS)))
    except svc.ErroFechamento as e:
        return _erro(e)


@api_view(["GET"])
def detalhe(request, pk):
    f = get_object_or_404(FechamentoBonificacao.objects.select_related("fornecedor"), pk=pk)
    return Response(svc.fechamento_json(f))


@api_view(["POST"])
def cancelar(request, pk):
    f = get_object_or_404(FechamentoBonificacao.objects.select_related("fornecedor"), pk=pk)
    try:
        svc.cancelar(f, request.data.get("motivo"), usuario=_usuario(request))
    except svc.ErroFechamento as e:
        return _erro(e)
    return Response(svc.fechamento_json(f))


@api_view(["POST"])
def reabrir(request, pk):
    """Reabre o fechamento (cancela marcando a reabertura) e devolve o
    fechamento com período, recorte e notas para a tela fechar de novo."""
    f = get_object_or_404(FechamentoBonificacao.objects.select_related("fornecedor"), pk=pk)
    try:
        svc.reabrir(f, request.data.get("motivo"), usuario=_usuario(request))
    except svc.ErroFechamento as e:
        return _erro(e)
    return Response(svc.fechamento_json(f))


def _item(pk):
    return get_object_or_404(
        FechamentoBonificacaoPedido.objects.select_related("fechamento__fornecedor"), pk=pk)


@api_view(["GET"])
def candidatas(request, pk):
    item = _item(pk)
    return Response({"item": svc.item_json(item), "tolerancia": svc.TOLERANCIA_NF,
                     "candidatas": svc.candidatas(item)})


@api_view(["POST"])
def vincular(request, pk):
    item = _item(pk)
    try:
        svc.vincular(item, request.data.get("nf_numero"), request.data.get("nf_serie") or "",
                     justificativa=request.data.get("justificativa") or "",
                     usuario=_usuario(request))
    except svc.ErroFechamento as e:
        return _erro(e)
    item.fechamento.refresh_from_db()
    return Response(svc.fechamento_json(item.fechamento))


@api_view(["POST"])
def desvincular(request, pk):
    item = _item(pk)
    try:
        svc.desvincular(item)
    except svc.ErroFechamento as e:
        return _erro(e)
    item.fechamento.refresh_from_db()
    return Response(svc.fechamento_json(item.fechamento))


@api_view(["POST"])
def sugerir(request):
    """Procura de novo as notas de todos os pedidos aguardando NF (o mesmo que
    roda sozinho depois de importar a ZCP015)."""
    return Response({"sugeridos": svc.sugerir_notas()})
