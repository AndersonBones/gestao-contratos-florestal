from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0030_cronograma_venda_mes_dia"),
    ]

    operations = [
        migrations.RemoveField(
            model_name="contrato",
            name="preco_frete_fixo",
        ),
    ]
