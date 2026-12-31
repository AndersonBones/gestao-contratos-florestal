from rest_framework.decorators import api_view
from rest_framework.response import Response
from rest_framework import status as http_status
from django.shortcuts import get_object_or_404
from django.db.models import Q, Sum
from core.models import ContratoTroca, ZSD033NLancamento
from core.serializers import ContratoTrocaSerializer


@api_view(['GET', 'POST'])
def lista(request):
    if request.method == 'GET':
        qs = ContratoTroca.objects.select_related(
            'contrato_compra__fornecedor',
        ).prefetch_related(
            'contrato_vendas__cliente',
            'contrato_vendas__contrato_jur',
            'contrato_vendas__contrato_compra',
        )
        busca = request.GET.get('busca', '').strip()
        if busca:
            qs = qs.filter(
                Q(numero_referencia__icontains=busca) |
                Q(descricao__icontains=busca) |
                Q(contrato_compra__numero_contrato__icontains=busca) |
                Q(contrato_compra__numero_jur__icontains=busca) |
                Q(contrato_vendas__numero_contrato_sap__icontains=busca)
            ).distinct()

        trocas_list = list(qs)

        # ZSD033NLancamento.contrato_venda = ContratoVendaIndu.numero_contrato_sap
        sap_nums = set()
        for t in trocas_list:
            for v in t.contrato_vendas.all():
                if v.numero_contrato_sap:
                    sap_nums.add(v.numero_contrato_sap)

        sap_volume_map = {}
        if sap_nums:
            for z in ZSD033NLancamento.objects.filter(
                contrato_venda__in=sap_nums
            ).values('contrato_venda').annotate(total=Sum('volume_m3')):
                sap_volume_map[z['contrato_venda']] = float(z['total'] or 0)

        return Response(ContratoTrocaSerializer(
            trocas_list, many=True,
            context={'sap_volume_map': sap_volume_map},
        ).data)

    ser = ContratoTrocaSerializer(data=request.data)
    ser.is_valid(raise_exception=True)
    ser.save()
    return Response(ser.data, status=http_status.HTTP_201_CREATED)


@api_view(['GET', 'PATCH', 'DELETE'])
def detalhe(request, pk):
    obj = get_object_or_404(
        ContratoTroca.objects.select_related('contrato_compra__fornecedor')
        .prefetch_related(
            'contrato_vendas__cliente',
            'contrato_vendas__contrato_jur',
            'contrato_vendas__contrato_compra',
        ),
        pk=pk,
    )
    if request.method == 'GET':
        return Response(ContratoTrocaSerializer(obj).data)
    if request.method == 'PATCH':
        ser = ContratoTrocaSerializer(obj, data=request.data, partial=True)
        ser.is_valid(raise_exception=True)
        ser.save()
        obj.refresh_from_db()
        return Response(ContratoTrocaSerializer(
            obj,
            context={'sap_volume_map': {}},
        ).data)
    obj.delete()
    return Response(status=http_status.HTTP_204_NO_CONTENT)
