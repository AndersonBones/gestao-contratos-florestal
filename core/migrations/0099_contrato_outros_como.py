from django.db import migrations, models


def outros_como_colheita_4600000645(apps, schema_editor):
    # Pedido de 11/2026: no 4600000645 (FS FLORESTAL NVM I, bambu
    # intercompany) a colheita própria vem no KOB1 como "Transf. custo" /
    # "Transf. custo Deprec" (classes de Outros) — passa a contar em Colheita.
    # .using(alias): sem isso o .exe empacotado lê/grava a cópia local.
    alias = schema_editor.connection.alias
    Contrato = apps.get_model("core", "Contrato")
    (Contrato.objects.using(alias)
     .filter(numero_contrato="4600000645", outros_como__isnull=True)
     .update(outros_como="COLHEITA"))


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0098_zmm172"),
    ]

    operations = [
        migrations.AddField(
            model_name="contrato",
            name="outros_como",
            field=models.CharField(
                blank=True, null=True, max_length=20,
                choices=[("COLHEITA", "Colheita"), ("ESTRADAS", "Estradas"), ("FRETE", "Frete")],
                help_text="Realizado KOB1 de 'Outros' deste contrato contabilizado neste elemento.",
            ),
        ),
        migrations.RunPython(outros_como_colheita_4600000645, migrations.RunPython.noop),
    ]
