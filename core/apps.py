from django.apps import AppConfig
from django.db.models.signals import post_migrate


def _instalar_sincronizacao_por_linha(sender, using, **kwargs):
    """Depois de todo migrate, deixa os triggers da sincronização por linha
    (core/sync_linhas.py) cobrindo todas as tabelas — inclusive as criadas
    pela migração que acabou de rodar. No app instalado o migrate roda só na
    rede (scripts/server_entry.py), que é onde os triggers precisam estar; em
    dev e nos testes eles também ficam, para todo banco ter o mesmo schema
    (a base de QAS é copiada por cima da de PRD)."""
    from django.db import connections, transaction
    from core.sync_linhas import instalar

    from django.conf import settings
    conexao = connections[using]
    if conexao.vendor != "sqlite":
        return
    # A cópia local (migrada no boot por db_sync.migrar_copia_local) fica SEM
    # triggers: aplicar as mudanças nela dispararia os triggers dela.
    if settings.DUAL_DB_ATIVO and using == "default":
        return
    with transaction.atomic(using=using):
        with conexao.cursor() as cur:
            instalar(cur)


class CoreConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "core"
    verbose_name = "Biomassa"

    def ready(self):
        import core.signals  # noqa: F401
        post_migrate.connect(_instalar_sincronizacao_por_linha, sender=self,
                             dispatch_uid="core.sync_linhas.instalar")
