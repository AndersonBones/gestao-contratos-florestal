from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0049_fagll03_remap'),
    ]

    operations = [
        migrations.CreateModel(
            name='OrdemProducaoVenda',
            fields=[
                ('id',           models.BigAutoField(auto_created=True, primary_key=True, serialize=False)),
                ('numero_ordem', models.CharField(max_length=20)),
                ('contrato_venda', models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE,
                    related_name='ordens',
                    to='core.contratovendaindu',
                )),
            ],
            options={'unique_together': {('contrato_venda', 'numero_ordem')}},
        ),
    ]
