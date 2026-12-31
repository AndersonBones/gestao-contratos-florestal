"""Aba Histórico removida (15/11/2026): redundante com Meus apontamentos.
Tira a chave das permissões já salvas."""
from django.db import migrations


def remover(apps, schema_editor):
    Perfil = apps.get_model("acessos", "Perfil")
    for p in Perfil.objects.using(schema_editor.connection.alias).all():
        if "historico" in (p.abas or {}):
            p.abas = {k: v for k, v in p.abas.items() if k != "historico"}
            p.save(update_fields=["abas"])


class Migration(migrations.Migration):

    dependencies = [
        ("acessos", "0003_abas_por_usuario"),
    ]

    operations = [
        migrations.RunPython(remover, migrations.RunPython.noop),
    ]
