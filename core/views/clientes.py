from django.core.exceptions import ValidationError
from django.db.models import Q
from django.shortcuts import get_object_or_404
from rest_framework.decorators import api_view
from rest_framework.response import Response

from core.models import Cliente, normalizar_cnpj_cpf


def _ser(c):
    return {"id": c.id, "bp": c.bp, "nome": c.nome, "cnpj_cpf": c.cnpj_cpf, "status": c.status,
            "ticket_unidade": c.ticket_unidade}


_TICKET_UNIDADES = {k for k, _r in Cliente.TICKET_UNIDADES}


def _ticket_unidade(request, atual=""):
    """'', 'M3' ou 'TO'; ValidationError fora disso."""
    v = (request.data.get("ticket_unidade", atual) or "").strip().upper()
    if v not in _TICKET_UNIDADES:
        raise ValidationError("Ticket de descarga: use medição (M3) ou peso (TO), ou deixe pela unidade do material.")
    return v


def _cnpj_cpf(request):
    """CNPJ/CPF do corpo da requisição já só com dígitos; ValidationError se inválido."""
    return normalizar_cnpj_cpf(request.data.get("cnpj_cpf") or "")


@api_view(["GET", "POST"])
def lista(request):
    if request.method == "GET":
        qs = Cliente.objects.all()
        if request.GET.get("busca"):
            b = request.GET["busca"].strip()
            filtro = Q(nome__icontains=b) | Q(bp__icontains=b)
            digitos = "".join(ch for ch in b if ch.isdigit())
            if digitos:
                filtro |= Q(cnpj_cpf__icontains=digitos)
            qs = qs.filter(filtro)
        if request.GET.get("status"):
            qs = qs.filter(status=request.GET["status"])
        return Response(list(qs.values()))
    bp = request.data.get("bp","").strip()
    if Cliente.objects.filter(bp=bp).exists():
        return Response({"detail": f"BP {bp} já cadastrado"}, status=409)
    try:
        cnpj_cpf = _cnpj_cpf(request)
        ticket_unidade = _ticket_unidade(request)
    except ValidationError as e:
        return Response({"detail": " ".join(e.messages)}, status=400)
    c = Cliente.objects.create(
        bp=bp,
        nome=request.data.get("nome","").strip(),
        cnpj_cpf=cnpj_cpf,
        status=request.data.get("status","Ativo"),
        ticket_unidade=ticket_unidade,
    )
    return Response(_ser(c), status=201)


@api_view(["GET", "PATCH", "DELETE"])
def detalhe(request, pk):
    c = get_object_or_404(Cliente, pk=pk)
    if request.method == "GET":
        return Response(_ser(c))
    if request.method == "PATCH":
        for f in ["nome", "status"]:
            if f in request.data:
                setattr(c, f, request.data[f])
        try:
            if "cnpj_cpf" in request.data:
                c.cnpj_cpf = _cnpj_cpf(request)
            c.ticket_unidade = _ticket_unidade(request, c.ticket_unidade)
        except ValidationError as e:
            return Response({"detail": " ".join(e.messages)}, status=400)
        c.save()
        return Response(_ser(c))
    c.delete()
    return Response(status=204)
