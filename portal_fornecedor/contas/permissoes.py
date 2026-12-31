"""Quem pode o quê. Cada view chama um destes decoradores — nenhuma view
confia só no menu escondido."""
from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied


def perfil_de(user):
    return getattr(user, "perfil", None) if user.is_authenticated and user.is_active else None


def requer_equipe(view):
    @login_required
    @wraps(view)
    def _v(request, *a, **kw):
        p = perfil_de(request.user)
        if p is None or not p.equipe:
            raise PermissionDenied("Só a equipe da FS acessa esta página.")
        request.perfil = p
        return view(request, *a, **kw)
    return _v


def requer_perfil(view):
    """Equipe ou fornecedor com fornecedor vinculado (o acesso a CADA documento
    é conferido na view, por pode_ver)."""
    @login_required
    @wraps(view)
    def _v(request, *a, **kw):
        p = perfil_de(request.user)
        if p is None or (not p.equipe and not p.fornecedor_id):
            raise PermissionDenied("Usuário sem fornecedor vinculado.")
        request.perfil = p
        return view(request, *a, **kw)
    return _v


def pode_ver(perfil, documento):
    return perfil is not None and (perfil.equipe or perfil.fornecedor_id == documento.fornecedor_id)
