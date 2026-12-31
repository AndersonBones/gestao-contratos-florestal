"""Abas por usuário com nível de acesso (14/11/2026). Os operadores que já
existiam ficam com o que tinham até aqui: Apontar (escrita), Meus
apontamentos e Histórico (leitura)."""
from django.db import migrations, models

ABAS_ATE_AQUI = {"apontar": "ESCRITA", "meus": "LEITURA", "historico": "LEITURA"}


def preencher(apps, schema_editor):
    Perfil = apps.get_model("acessos", "Perfil")
    Perfil.objects.using(schema_editor.connection.alias).filter(papel="OPERADOR").update(abas=ABAS_ATE_AQUI)


class Migration(migrations.Migration):

    dependencies = [
        ('acessos', '0002_dois_perfis'),
    ]

    operations = [
        migrations.AddField(
            model_name='perfil',
            name='abas',
            field=models.JSONField(blank=True, default=dict, help_text='Operador: {"aba": "LEITURA" | "ESCRITA"}; aba ausente = sem acesso.'),
        ),
        migrations.RunPython(preencher, migrations.RunPython.noop),
    ]
