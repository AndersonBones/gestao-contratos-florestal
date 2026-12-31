import io
import pandas as pd
from rest_framework.decorators import api_view, parser_classes
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response
from django.db.models import Q
from django.db.models.deletion import ProtectedError
from django.shortcuts import get_object_or_404

from core.models import Fornecedor
from core.serializers import FornecedorSerializer


def _filtrados(params):
    """Parceiros com os filtros da tela (busca, status, tipo) — a lista e a
    exportação usam o mesmo recorte."""
    qs = Fornecedor.objects.all()
    if params.get("busca"):
        b = params["busca"].strip()
        filtro = Q(nome__icontains=b) | Q(bp__icontains=b)
        digitos = "".join(ch for ch in b if ch.isdigit())
        if digitos:
            filtro |= Q(cnpj_cpf__icontains=digitos)
        qs = qs.filter(filtro)
    if params.get("status"):
        qs = qs.filter(status=params["status"])
    if params.get("tipo"):
        qs = qs.filter(tipo=params["tipo"])
    return qs


@api_view(["GET", "POST"])
def lista(request):
    if request.method == "GET":
        return Response(FornecedorSerializer(_filtrados(request.GET), many=True).data)

    bp = request.data.get("bp", "").strip()
    if Fornecedor.objects.filter(bp=bp).exists():
        return Response({"detail": f"BP {bp} já cadastrado"}, status=409)
    ser = FornecedorSerializer(data=request.data)
    ser.is_valid(raise_exception=True)
    ser.save()
    return Response(ser.data, status=201)


@api_view(["GET", "PATCH", "DELETE"])
def detalhe(request, pk):
    f = get_object_or_404(Fornecedor, pk=pk)
    if request.method == "GET":
        return Response(FornecedorSerializer(f).data)
    if request.method == "PATCH":
        ser = FornecedorSerializer(f, data=request.data, partial=True)
        ser.is_valid(raise_exception=True)
        ser.save()
        return Response(ser.data)
    try:
        f.delete()
    except ProtectedError:
        return Response(
            {"detail": "Não é possível excluir: existem contratos vinculados a este fornecedor."},
            status=400,
        )
    return Response(status=204)


@api_view(["GET"])
def exportar(request):
    """Botão "↓ Exportar" de Parceiros de Negócio: Excel com cadastro e
    contato (e-mails, telefones), com os mesmos filtros da tela."""
    from django.http import HttpResponse
    from core.services.exportar_parceiros import planilha_parceiros
    dados, nome = planilha_parceiros(_filtrados(request.GET))
    resp = HttpResponse(dados, content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    resp["Content-Disposition"] = f'attachment; filename="{nome}"'
    return resp


@api_view(["GET"])
def nomes_sgf(request):
    """Nomes de transportadora do SGF, com o parceiro ligado ou o sugerido
    (formulário da transportadora em Parceiros de Negócio)."""
    from core.services.transportadoras import situacao_nomes_sgf
    return Response(situacao_nomes_sgf())


@api_view(["POST"])
@parser_classes([MultiPartParser])
def importar_planilha(request):
    arquivo = request.FILES.get("arquivo")
    if not arquivo:
        return Response({"detail": "Arquivo não enviado"}, status=400)
    try:
        df = pd.read_excel(io.BytesIO(arquivo.read()), sheet_name="Fornecedores", header=3)
    except Exception as e:
        return Response({"detail": f"Erro ao ler planilha: {e}"}, status=400)

    df.columns = [str(c).strip() for c in df.columns]
    inseridos = atualizados = 0
    erros = []

    for i, row in df.iterrows():
        nome = str(row.get("Nome do Fornecedor *", "")).strip()
        bp   = str(row.get("BP do Fornecedor *",   "")).strip()
        if not nome or nome in ("nan", "") or nome.startswith("▼"):
            continue
        if not bp or bp == "nan":
            erros.append(f"Linha {i+5}: BP em branco para '{nome}'")
            continue
        dados = {"nome": nome}
        tipo = Fornecedor.tipo_de_texto(row.get("Tipo"))
        if tipo:
            dados["tipo"] = tipo
        _, created = Fornecedor.objects.update_or_create(bp=bp, defaults=dados)
        if created: inseridos += 1
        else:       atualizados += 1

    return Response({"inseridos": inseridos, "atualizados": atualizados, "erros": erros})
