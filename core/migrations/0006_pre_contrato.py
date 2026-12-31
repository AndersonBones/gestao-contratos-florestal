from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0005_pedido_custo_mensal"),
    ]

    operations = [
        migrations.AddField(
            model_name="contrato",
            name="pre_contrato",
            field=models.BooleanField(
                default=False,
                help_text="Contrato ainda não formalizado no SAP. Usado para projeções em negociação.",
            ),
        ),
        migrations.AddField(
            model_name="pedidofilho",
            name="pre_contrato",
            field=models.BooleanField(
                default=False,
                help_text="Pedido ainda não emitido no SAP.",
            ),
        ),
    ]
