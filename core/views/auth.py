from django.contrib.auth.hashers import check_password
from django.contrib.auth.models import User
from rest_framework.authtoken.models import Token
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from core.middleware import em_modo_offline
from core.permissoes_secao import nivel_usuario

SECOES = ["cadastros", "planejamento", "dados", "administracao"]


def _payload_usuario(user):
    return {
        "id": user.id,
        "nome": user.first_name,
        "email": user.email,
        "is_superuser": user.is_superuser,
        "acesso": {s: nivel_usuario(user, s) for s in SECOES},
    }


@api_view(["POST"])
@permission_classes([AllowAny])
def login(request):
    email = (request.data.get("email") or "").strip().lower()
    senha = request.data.get("senha") or ""

    user = User.objects.filter(username=email).first()
    # Offline confere sem o `setter` de user.check_password, que regrava o
    # hash quando o algoritmo do Django muda — uma escrita sem rede.
    senha_ok = user is not None and (
        check_password(senha, user.password) if em_modo_offline() else user.check_password(senha))
    if not senha_ok:
        return Response({"detail": "E-mail ou senha inválidos."}, status=401)
    if not user.is_active:
        return Response({"detail": "Usuário inativo — contate o administrador."}, status=403)

    if em_modo_offline():
        # Sem rede não dá para gravar token: reaproveita o que já veio na
        # última cópia (o usuário já entrou por esta base antes). Usuário e
        # senha também foram conferidos na cópia local — ver core/db_router.py.
        token = Token.objects.filter(user=user).first()
        if token is None:
            return Response({"detail": "Sem conexão com o banco da rede (F:) — o primeiro "
                                       "acesso deste usuário precisa da rede. Verifique a VPN."},
                            status=503)
    else:
        token, _created = Token.objects.get_or_create(user=user)
    return Response({"token": token.key, **_payload_usuario(user)})


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def me(request):
    return Response(_payload_usuario(request.user))


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def logout(request):
    # Offline só sai no navegador: apagar o token exigiria a rede.
    if not em_modo_offline():
        Token.objects.filter(user=request.user).delete()
    return Response(status=204)
