from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0017_preco_colheita_fixo'),
    ]

    operations = [
        migrations.AddField(
            model_name='contrato',
            name='preco_estradas_fixo',
            field=models.FloatField(
                blank=True, null=True,
                help_text='Preço de estradas fixado no contrato (R$/m³). Se preenchido, aplicado em todos os meses.'
            ),
        ),
    ]
