from django.conf import settings
from django.db.models.signals import post_save
from django.dispatch import receiver

from core.models import PerfilUsuario


@receiver(post_save, sender=settings.AUTH_USER_MODEL)
def _garantir_perfil_superuser(sender, instance, created, **kwargs):
    """
    Superusuário sempre passa em qualquer checagem de seção (ver
    core/permissoes_secao.py::nivel_usuario) — isso só garante que a tela de
    Usuários mostre os 4 níveis dele como EDICAO, em vez de "Sem acesso" por
    falta de PerfilUsuario.
    """
    if not instance.is_superuser:
        return
    PerfilUsuario.objects.update_or_create(
        user=instance,
        defaults={"cadastros": "EDICAO", "planejamento": "EDICAO",
                  "dados": "EDICAO", "administracao": "EDICAO"},
    )
