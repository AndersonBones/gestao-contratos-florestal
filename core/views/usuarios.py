from rest_framework.decorators import api_view
from rest_framework.response import Response
from django.shortcuts import get_object_or_404
from django.contrib.auth.models import User
from core.models import PerfilUsuario

SECOES = ["cadastros", "planejamento", "dados", "administracao"]
NIVEIS_VALIDOS = {v for v, _ in PerfilUsuario.NIVEL_CHOICES}


def _row(u):
    perfil = getattr(u, "perfil", None)
    return {
        "id":     u.id,
        "nome":   u.first_name,
        "email":  u.email,
        "ativo":  u.is_active,
        "acesso": {s: getattr(perfil, s) if perfil else "NENHUM" for s in SECOES},
    }


def _niveis_do_body(data):
    """Extrai/valida o nível de acesso por seção do payload (só as chaves presentes)."""
    niveis = {}
    for s in SECOES:
        if s in data:
            nivel = data[s]
            if nivel not in NIVEIS_VALIDOS:
                return None, Response(
                    {"detail": f"nível inválido para '{s}': {nivel!r}"}, status=400)
            niveis[s] = nivel
    return niveis, None


@api_view(["GET", "POST"])
def lista(request):
    if request.method == "GET":
        qs = User.objects.select_related("perfil").order_by("first_name", "email")
        return Response([_row(u) for u in qs])

    nome  = (request.data.get("nome") or "").strip()
    email = (request.data.get("email") or "").strip().lower()
    senha = request.data.get("senha") or ""
    ativo = request.data.get("ativo", True)

    if not nome:
        return Response({"detail": "nome é obrigatório"}, status=400)
    if not email:
        return Response({"detail": "email é obrigatório"}, status=400)
    if len(senha) < 6:
        return Response({"detail": "senha deve ter ao menos 6 caracteres"}, status=400)
    if User.objects.filter(username=email).exists():
        return Response({"detail": f"já existe um usuário com o e-mail '{email}'"}, status=400)

    niveis, err = _niveis_do_body(request.data)
    if err:
        return err

    # username = email: evita precisar de um AUTH_USER_MODEL customizado só
    # pra logar por e-mail — username já é único no Django.
    user = User.objects.create_user(
        username=email, email=email, password=senha,
        first_name=nome, is_active=ativo,
    )
    PerfilUsuario.objects.create(user=user, **niveis)
    return Response(_row(user), status=201)


@api_view(["PATCH", "DELETE"])
def detalhe(request, pk):
    user = get_object_or_404(User, pk=pk)

    if request.method == "DELETE":
        user.delete()
        return Response(status=204)

    if "nome" in request.data:
        nome = (request.data["nome"] or "").strip()
        if not nome:
            return Response({"detail": "nome é obrigatório"}, status=400)
        user.first_name = nome
    if "email" in request.data:
        email = (request.data["email"] or "").strip().lower()
        if not email:
            return Response({"detail": "email é obrigatório"}, status=400)
        if User.objects.exclude(pk=user.pk).filter(username=email).exists():
            return Response({"detail": f"já existe um usuário com o e-mail '{email}'"}, status=400)
        user.username = email
        user.email = email
    if "ativo" in request.data:
        user.is_active = bool(request.data["ativo"])
    if request.data.get("senha"):
        senha = request.data["senha"]
        if len(senha) < 6:
            return Response({"detail": "senha deve ter ao menos 6 caracteres"}, status=400)
        user.set_password(senha)
    user.save()

    niveis, err = _niveis_do_body(request.data)
    if err:
        return err
    if niveis:
        perfil, _created = PerfilUsuario.objects.get_or_create(user=user)
        for campo, valor in niveis.items():
            setattr(perfil, campo, valor)
        perfil.save()

    return Response(_row(user))
