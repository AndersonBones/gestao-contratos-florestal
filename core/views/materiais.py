from rest_framework.decorators import api_view
from rest_framework.response import Response
from django.core.cache import cache
from django.db.models import Q
from django.db.models.deletion import ProtectedError
from django.shortcuts import get_object_or_404
from core.models import MaterialEntrada, MaterialVenda, MaterialConversao, ClasseCusto, ContaContabil
from core.serializers import ClasseCustoSerializer, ContaContabilSerializer

_GRUPOS_PADRAO = ["Eucalipto", "Resíduo Florestal", "Pó de Serra", "Bambu", "Outros"]


@api_view(["GET", "POST"])
def entradas(request):
    if request.method == "GET":
        qs = MaterialEntrada.objects.all()
        if request.GET.get("busca"):
            b = request.GET["busca"]
            from django.db.models import Q
            qs = qs.filter(Q(codigo__icontains=b) | Q(descricao__icontains=b))

        conv = {c.codigo: c for c in MaterialConversao.objects.all()}
        result = []
        for m in qs:
            c = conv.get(m.codigo)
            result.append({
                "codigo":          m.codigo,
                "descricao":       m.descricao,
                "label":           c.label           if c else "",
                "grupo":           c.grupo           if c else "",
                "unidade_medida":  c.unidade_medida  if c else "",
                "fator_conversao": c.fator_conversao if c else None,
            })
        return Response(result)
    codigo = request.data.get("codigo", "").strip().upper()
    descricao = request.data.get("descricao", "").strip()
    grupo = request.data.get("grupo", "").strip()
    unidade = request.data.get("unidade_medida", "").strip()
    fator = request.data.get("fator_conversao")

    errors = {}
    if not codigo:
        errors["codigo"] = ["Campo obrigatório."]
    if not descricao:
        errors["descricao"] = ["Campo obrigatório."]
    if not grupo:
        errors["grupo"] = ["Campo obrigatório."]
    if not unidade:
        errors["unidade_medida"] = ["Campo obrigatório."]
    if fator is None or fator == "":
        errors["fator_conversao"] = ["Campo obrigatório."]
    if errors:
        return Response(errors, status=400)

    obj, created = MaterialEntrada.objects.update_or_create(
        codigo=codigo,
        defaults={"descricao": descricao},
    )
    MaterialConversao.objects.update_or_create(
        codigo=codigo,
        defaults={"grupo": grupo, "unidade_medida": unidade, "fator_conversao": float(fator)},
    )
    cache.clear()  # ver core/views/projecoes.py::_materiais_cache
    return Response({"codigo": obj.codigo, "descricao": obj.descricao},
                    status=201 if created else 200)


@api_view(["PATCH", "DELETE"])
def entrada_detalhe(request, codigo):
    obj = get_object_or_404(MaterialEntrada, pk=codigo)
    if request.method == "PATCH":
        obj.descricao = request.data.get("descricao", obj.descricao)
        obj.save()
        conv_defaults = {}
        for campo in ("grupo", "unidade_medida", "fator_conversao"):
            if campo in request.data:
                conv_defaults[campo] = request.data[campo]
        if conv_defaults:
            MaterialConversao.objects.update_or_create(
                codigo=codigo,
                defaults=conv_defaults,
            )
        cache.clear()  # ver core/views/projecoes.py::_materiais_cache
        return Response({"codigo": obj.codigo, "descricao": obj.descricao})
    obj.delete()
    cache.clear()  # ver core/views/projecoes.py::_materiais_cache
    return Response(status=204)


@api_view(["GET"])
def grupos_entrada(request):
    db_grupos = list(
        MaterialConversao.objects.exclude(grupo="").values_list("grupo", flat=True).distinct()
    )
    todos = sorted(set(_GRUPOS_PADRAO) | set(db_grupos))
    return Response(todos)


def _venda_row(obj):
    return {
        "codigo":          obj.codigo,
        "descricao":       obj.descricao,
        "tipo":            obj.tipo,
        "unidade_medida":  obj.unidade_medida,
    }


@api_view(["GET", "POST"])
def vendas(request):
    if request.method == "GET":
        qs = MaterialVenda.objects.all()
        if request.GET.get("busca"):
            b = request.GET["busca"]
            from django.db.models import Q
            qs = qs.filter(Q(codigo__icontains=b) | Q(descricao__icontains=b))
        return Response([_venda_row(m) for m in qs])

    unidade = request.data.get("unidade_medida", "").strip().upper()
    if not unidade:
        return Response({"unidade_medida": ["Este campo é obrigatório."]}, status=400)
    if unidade not in ("M3", "TO", "KG"):
        return Response({"unidade_medida": ["Deve ser M3, TO ou KG."]}, status=400)

    defaults = {
        "descricao":      request.data.get("descricao", "").strip(),
        "unidade_medida": unidade,
    }
    if "tipo" in request.data:
        defaults["tipo"] = request.data["tipo"]
    obj, created = MaterialVenda.objects.update_or_create(
        codigo=request.data.get("codigo", "").strip().upper(),
        defaults=defaults,
    )
    return Response(_venda_row(obj), status=201 if created else 200)


@api_view(["PATCH", "DELETE"])
def venda_detalhe(request, codigo):
    obj = get_object_or_404(MaterialVenda, pk=codigo)
    if request.method == "PATCH":
        if "descricao" in request.data:
            obj.descricao = request.data["descricao"]
        if "tipo" in request.data:
            obj.tipo = request.data["tipo"]
        if "unidade_medida" in request.data:
            unidade = request.data["unidade_medida"].strip().upper()
            if unidade not in ("M3", "TO", "KG"):
                return Response({"unidade_medida": ["Deve ser M3, TO ou KG."]}, status=400)
            obj.unidade_medida = unidade
        obj.save()
        return Response(_venda_row(obj))
    obj.delete()
    return Response(status=204)


@api_view(["GET", "POST"])
def classes_custo(request):
    if request.method == "GET":
        qs = ClasseCusto.objects.all()
        b = request.GET.get("busca", "").strip()
        if b:
            cond = Q(descricao__icontains=b)
            if b.isdigit():
                cond |= Q(codigo=int(b))
            qs = qs.filter(cond)
        return Response(ClasseCustoSerializer(qs, many=True).data)

    try:
        codigo = int(request.data.get("codigo"))
    except (TypeError, ValueError):
        return Response({"codigo": ["Código deve ser numérico."]}, status=400)
    elemento = request.data.get("elemento_custo", "")
    if elemento not in dict(ClasseCusto.ELEMENTOS):
        return Response({"elemento_custo": ["Elemento inválido."]}, status=400)
    obj, created = ClasseCusto.objects.update_or_create(
        codigo=codigo,
        defaults={
            "descricao":      request.data.get("descricao", "").strip(),
            "elemento_custo": elemento,
        },
    )
    return Response(ClasseCustoSerializer(obj).data, status=201 if created else 200)


@api_view(["PATCH", "DELETE"])
def classe_custo_detalhe(request, codigo):
    obj = get_object_or_404(ClasseCusto, pk=codigo)
    if request.method == "PATCH":
        if "descricao" in request.data:
            obj.descricao = request.data["descricao"].strip()
        if "elemento_custo" in request.data:
            elemento = request.data["elemento_custo"]
            if elemento not in dict(ClasseCusto.ELEMENTOS):
                return Response({"elemento_custo": ["Elemento inválido."]}, status=400)
            obj.elemento_custo = elemento
        obj.save()
        return Response(ClasseCustoSerializer(obj).data)
    try:
        obj.delete()
    except ProtectedError:
        return Response(
            {"detail": "Não é possível excluir: existem lançamentos KOB1 vinculados a esta classe de custo."},
            status=400,
        )
    return Response(status=204)


@api_view(["GET", "POST"])
def contas_contabeis(request):
    if request.method == "GET":
        qs = ContaContabil.objects.all()
        b = request.GET.get("busca", "").strip()
        if b:
            qs = qs.filter(Q(codigo__icontains=b) | Q(descricao__icontains=b))
        return Response(ContaContabilSerializer(qs, many=True).data)
    obj, created = ContaContabil.objects.update_or_create(
        codigo=request.data.get("codigo", "").strip(),
        defaults={
            "descricao":      request.data.get("descricao", "").strip(),
            "elemento_custo": request.data.get("elemento_custo") or None,
        },
    )
    return Response(ContaContabilSerializer(obj).data, status=201 if created else 200)


@api_view(["PATCH", "DELETE"])
def conta_contabil_detalhe(request, codigo):
    obj = get_object_or_404(ContaContabil, pk=codigo)
    if request.method == "PATCH":
        if "descricao" in request.data:
            obj.descricao = request.data["descricao"].strip()
        if "elemento_custo" in request.data:
            obj.elemento_custo = request.data["elemento_custo"] or None
        obj.save()
        return Response(ContaContabilSerializer(obj).data)
    obj.delete()
    return Response(status=204)
