from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0004_tipo_fornecimento"),
    ]

    operations = [
        # Add localizacao to Fornecedor
        migrations.AddField(
            model_name="fornecedor",
            name="localizacao",
            field=models.CharField(max_length=200, blank=True, null=True),
        ),

        # Create PedidoCustoMensal (replaces ContratoCustoMensal for new data)
        migrations.CreateModel(
            name="PedidoCustoMensal",
            fields=[
                ("id",           models.BigAutoField(auto_created=True, primary_key=True, serialize=False)),
                ("pedido_filho", models.ForeignKey(
                    "core.PedidoFilho", on_delete=django.db.models.deletion.CASCADE,
                    related_name="custos_mensais")),
                ("ano",          models.IntegerField()),
                ("mes",          models.IntegerField()),
                ("tipo_custo",   models.CharField(max_length=15, choices=[
                    ("FRETE","Frete"),("COLHEITA","Colheita"),
                    ("ESTRADAS","Estradas"),("BONIFICACAO","Bonificação")])),
                ("preco",        models.FloatField()),
                ("meta_volume",  models.FloatField(null=True, blank=True)),
            ],
            options={"ordering": ["pedido_filho","ano","mes","tipo_custo"]},
        ),
        migrations.AddConstraint(
            model_name="pedidocustomensal",
            constraint=models.UniqueConstraint(
                fields=["pedido_filho","ano","mes","tipo_custo"],
                name="unique_pedido_custo_mensal"
            ),
        ),
    ]
