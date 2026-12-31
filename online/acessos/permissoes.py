"""Quem pode o quê. Toda view passa por aqui — nada de checagem solta.

`requer("aba")` exige acesso de leitura à aba; `requer("aba", escrita=True)`
exige escrita. Ver acessos/models.py para o que cada nível libera.
"""
from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied

from .models import ABAS, Perfil


def perfil_de(user):
    """Perfil do usuário; o superusuário do Django vira administrador."""
    if not user or not user.is_authenticated or not user.is_active:
        return None
    try:
        return user.perfil
    except Perfil.DoesNotExist:
        if user.is_superuser:
            return Perfil.objects.create(usuario=user, papel=Perfil.ADMINISTRADOR, todas_fazendas=True)
        return None


def fazendas_visiveis(user):
    """Queryset das fazendas que o usuário enxerga (só as ativas): o
    administrador, todas; o operador, as suas."""
    from operacao.models import Fazenda
    p = perfil_de(user)
    qs = Fazenda.objects.filter(ativa=True)
    if p is None:
        return qs.none()
    if p.administrador or p.todas_fazendas:
        return qs
    return qs.filter(pk__in=p.fazendas.values("pk"))


def responde_pela_fazenda(user, fazenda):
    return fazendas_visiveis(user).filter(pk=fazenda.pk).exists()


def pode(user, aba, escrita=False):
    p = perfil_de(user)
    return bool(p and p.pode(aba, escrita))


def primeira_aba(user):
    """Chave da primeira aba (na ordem do menu) que o usuário acessa."""
    p = perfil_de(user)
    if p is None:
        return None
    return next((k for k, _r, _n in ABAS if p.pode(k)), None)


def tem_inicio(user):
    """Quem trabalha no campo (aponta carga) começa no Início, com os atalhos
    grandes. O administrador continua começando no Dashboard e a
    transportadora, nos tickets (é a única tela dela)."""
    p = perfil_de(user)
    return bool(p and not p.administrador and p.pode("apontar"))


def requer(aba, escrita=False):
    """Decorator: login + acesso à aba (leitura, ou escrita). Sem: 403."""
    def deco(view):
        @login_required
        @wraps(view)
        def _view(request, *a, **kw):
            p = perfil_de(request.user)
            if p is None or not p.pode(aba, escrita):
                raise PermissionDenied("Seu usuário não tem acesso a esta tela."
                                       if p is None or not p.pode(aba)
                                       else "Seu acesso a esta tela é só de leitura.")
            request.perfil = p
            return view(request, *a, **kw)
        return _view
    return deco
