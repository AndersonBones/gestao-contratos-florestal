"""Dois perfis só (14/11/2026): o administrador engloba o supervisor de
operação; o perfil de consulta deixa de existir e vira operador (o de menor
acesso)."""
from django.db import migrations, models


def converter(apps, schema_editor):
    Perfil = apps.get_model("acessos", "Perfil")
    alias = schema_editor.connection.alias
    Perfil.objects.using(alias).filter(papel="SUPERVISOR").update(papel="ADMIN", todas_fazendas=True)
    Perfil.objects.using(alias).filter(papel="CONSULTA").update(papel="OPERADOR")


class Migration(migrations.Migration):

    dependencies = [
        ('acessos', '0001_initial'),
    ]

    operations = [
        migrations.RunPython(converter, migrations.RunPython.noop),
        migrations.AlterField(
            model_name='perfil',
            name='papel',
            field=models.CharField(choices=[('ADMIN', 'Administrador'), ('OPERADOR', 'Operador')], default='OPERADOR', max_length=12),
        ),
    ]
