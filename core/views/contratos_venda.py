from rest_framework.decorators import api_view
from rest_framework.response import Response
from django.core.cache import cache
from django.shortcuts import get_object_or_404

from core.utils_lock import trava_operacao
from core.models import ContratoVendaIndu, Contrato
from core.serializers import ContratoVendaInduSerializer

_SEL = "cliente", "material_venda", "contrato_compra", "contrato_jur", "fornecedor", "contrato_venda_comercial__cliente"


def _row(obj):
    cvc = obj.contrato_venda_comercial
    return {
        "id":                    obj.id,
        # Origem
        "contrato_jur_id":       obj.contrato_jur_id,
        "contrato_jur_numero":   obj.contrato_jur.numero_jur if obj.contrato_jur_id else "",
        "contrato_jur_fazenda":  obj.contrato_jur.fazenda   if obj.contrato_jur_id else "",
        "fornecedor_id":         obj.fornecedor_id,
        "fornecedor_nome":       obj.fornecedor.nome        if obj.fornecedor_id   else "",
        "fornecedor_bp":         obj.fornecedor.bp          if obj.fornecedor_id   else "",
        # Destino
        "cliente_id":            obj.cliente_id,
        "cliente_nome":          obj.cliente.nome,
        "cliente_bp":            obj.cliente.bp,
        "centro":                obj.centro,
        "numero_contrato_sap":   obj.numero_contrato_sap,
        "material_venda_codigo": obj.material_venda_id,
        "material_venda_desc":   obj.material_venda.descricao,
        "material_venda_tipo":   obj.material_venda.tipo,
        "tipo_cliente":          obj.tipo_cliente,
        "preco_unitario":        obj.preco_unitario,
        # IC link (opcional)
        "contrato_compra_id":    obj.contrato_compra_id,
        "contrato_compra_jur":    obj.contrato_compra.numero_jur or "" if obj.contrato_compra_id else "",
        "contrato_compra_num":    obj.contrato_compra.numero_contrato or "" if obj.contrato_compra_id else "",
        "contrato_compra_fazenda":obj.contrato_compra.fazenda or "" if obj.contrato_compra_id else "",
        "contrato_compra_status": obj.contrato_compra.status_contrato or "" if obj.contrato_compra_id else "",
        # Contrato de venda comercial (opcional desde 14/11/2026)
        "contrato_venda_comercial_id":       obj.contrato_venda_comercial_id,
        "contrato_venda_comercial_jur":      cvc.numero_jur           if cvc else "",
        "contrato_venda_comercial_cliente":  cvc.cliente.nome          if cvc else "",
        "contrato_venda_comercial_unidade":  cvc.unidade_medida        if cvc else "M3",
        "ativo":                 obj.ativo,
        "jur_ativo":             obj.contrato_jur.ativo if obj.contrato_jur_id else None,
        "criado_em":             obj.criado_em,
        "atualizado_em":         obj.atualizado_em,
    }


@api_view(["GET", "POST"])
def lista(request):
    if request.method == "GET":
        qs = (ContratoVendaIndu.objects
              .select_related(*_SEL)
              .order_by("cliente__nome", "numero_contrato_sap"))
        return Response([_row(o) for o in qs])

    ser = ContratoVendaInduSerializer(data=request.data)
    if not ser.is_valid():
        return Response(ser.errors, status=400)
    obj = ser.save()
    obj = ContratoVendaIndu.objects.select_related(*_SEL).get(pk=obj.pk)
    return Response(_row(obj), status=201)


@api_view(["GET", "PATCH", "DELETE"])
def detalhe(request, pk):
    obj = get_object_or_404(ContratoVendaIndu.objects.select_related(*_SEL), pk=pk)
    if request.method == "GET":
        return Response(_row(obj))

    if request.method == "PATCH":
        ser = ContratoVendaInduSerializer(obj, data=request.data, partial=True)
        if not ser.is_valid():
            return Response(ser.errors, status=400)
        obj = ser.save()
        obj = ContratoVendaIndu.objects.select_related(*_SEL).get(pk=obj.pk)
        return Response(_row(obj))

    obj.delete()
    return Response(status=204)


# ── Cadastro rápido pela ZSD033N (ver core/services/zsd033n_cadastro.py) ─────

@api_view(["GET"])
def pendentes_zsd033n(request):
    """Contratos de venda da ZSD033N sem cadastro, com o que dá para inferir.
    ?data_inicio=&data_fim= restringe às notas do período."""
    from core.services.zsd033n_cadastro import contratos_pendentes
    return Response(contratos_pendentes(
        data_inicio=request.GET.get("data_inicio") or None,
        data_fim=request.GET.get("data_fim") or None,
    ))


@api_view(["POST"])
@trava_operacao("cadastro_zsd033n")
def cadastrar_zsd033n(request):
    """Body: {itens: [{numero_contrato_sap, contrato_venda_comercial_id,
    contrato_jur_id?, preco_unitario?}]}."""
    from core.services.zsd033n_cadastro import cadastrar
    itens = request.data.get("itens") or []
    if not itens:
        return Response({"detail": "Selecione ao menos um contrato."}, status=400)
    resultado = cadastrar(itens)
    cache.clear()
    return Response(resultado)
