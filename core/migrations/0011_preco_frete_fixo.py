from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0010_status_contrato"),
    ]

    operations = [
        migrations.AddField(
            model_name="contrato",
            name="preco_frete_fixo",
            field=models.FloatField(
                null=True, blank=True,
                help_text="Preço de frete fixado no contrato (R$/m³). Se preenchido, aplicado em todos os meses.",
            ),
        ),
    ]
