from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0038_alter_kob1lancamento_unique_together'),
    ]

    operations = [
        migrations.AddField(
            model_name='contrato',
            name='desconta_credito_pis_cofins',
            field=models.BooleanField(
                default=False,
                help_text='Desconta o crédito de PIS/COFINS apurado da alíquota PIS/COFINS do contrato.'
            ),
        ),
        migrations.AddField(
            model_name='contrato',
            name='credito_pis_cofins_pct',
            field=models.FloatField(
                blank=True, null=True,
                help_text='Percentual de crédito PIS/COFINS a descontar da alíquota (ex: 0.70 = 70%).'
            ),
        ),
    ]
