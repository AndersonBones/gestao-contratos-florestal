from rest_framework.decorators import api_view
from rest_framework.response import Response
from django.shortcuts import get_object_or_404
from core.models import Filial


def _row(f):
    return {"codigo": f.codigo, "nome": f.nome, "sigla": f.sigla, "ativo": f.ativo}


@api_view(["GET", "POST"])
def lista(request):
    if request.method == "GET":
        qs = Filial.objects.all()
        return Response([_row(f) for f in qs])

    codigo = (request.data.get("codigo") or "").strip().upper()
    nome   = (request.data.get("nome")   or "").strip()
    sigla  = (request.data.get("sigla")  or "").strip().upper()
    ativo  = request.data.get("ativo", True)

    if not codigo:
        return Response({"detail": "codigo é obrigatório"}, status=400)
    if not nome:
        return Response({"detail": "nome é obrigatório"}, status=400)
    if not sigla:
        return Response({"detail": "sigla é obrigatória"}, status=400)
    if Filial.objects.filter(pk=codigo).exists():
        return Response({"detail": f"Filial '{codigo}' já existe"}, status=400)

    f = Filial.objects.create(codigo=codigo, nome=nome, sigla=sigla, ativo=ativo)
    return Response(_row(f), status=201)


@api_view(["PATCH", "DELETE"])
def detalhe(request, codigo):
    f = get_object_or_404(Filial, pk=codigo)

    if request.method == "DELETE":
        f.delete()
        return Response(status=204)

    if "nome"  in request.data: f.nome  = (request.data["nome"]  or "").strip()
    if "sigla" in request.data: f.sigla = (request.data["sigla"] or "").strip().upper()
    if "ativo" in request.data: f.ativo = bool(request.data["ativo"])
    if not f.nome:
        return Response({"detail": "nome é obrigatório"}, status=400)
    f.save()
    return Response(_row(f))
