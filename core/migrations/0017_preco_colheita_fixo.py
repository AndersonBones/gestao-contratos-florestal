from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0016_zcp015_frete_fields'),
    ]

    operations = [
        migrations.AddField(
            model_name='contrato',
            name='preco_colheita_fixo',
            field=models.FloatField(
                blank=True, null=True,
                help_text='Preço de colheita fixado no contrato (R$/m³). Se preenchido, aplicado em todos os meses.'
            ),
        ),
    ]
