from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0006_pre_contrato"),
    ]

    operations = [
        migrations.AddField(
            model_name="contrato",
            name="tipo_bonificacao",
            field=models.CharField(
                max_length=20,
                choices=[
                    ("MENSAL",           "Cadência mensal"),
                    ("VOLUME_ACUMULADO", "A cada N m³ acumulados"),
                    ("FIM_CONTRATO",     "Fim do contrato"),
                ],
                blank=True, null=True,
            ),
        ),
        migrations.AddField(
            model_name="contrato",
            name="meta_volume_bonus",
            field=models.FloatField(null=True, blank=True),
        ),
        migrations.AddField(
            model_name="contrato",
            name="preco_bonificacao",
            field=models.FloatField(null=True, blank=True),
        ),
    ]
