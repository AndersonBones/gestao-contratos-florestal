from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0028_add_contrato_venda_comercial_to_venda_indu'),
    ]

    operations = [
        migrations.CreateModel(
            name='ProjecaoVendaGrade',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('criado_em', models.DateTimeField(auto_now_add=True)),
                ('contrato_venda_indu', models.OneToOneField(
                    on_delete=django.db.models.deletion.CASCADE,
                    related_name='grade_projecao_venda',
                    to='core.contratovendaindu',
                )),
            ],
            options={'ordering': ['contrato_venda_indu__numero_contrato_sap']},
        ),
        migrations.CreateModel(
            name='ProjecaoVendaVolume',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('ano', models.IntegerField()),
                ('mes', models.IntegerField()),
                ('volume_m3', models.FloatField(default=0)),
                ('atualizado_em', models.DateTimeField(auto_now=True)),
                ('contrato_venda_indu', models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE,
                    related_name='projecoes_venda',
                    to='core.contratovendaindu',
                )),
            ],
            options={'ordering': ['contrato_venda_indu', 'ano', 'mes']},
        ),
        migrations.AlterUniqueTogether(
            name='projecaovendavolume',
            unique_together={('contrato_venda_indu', 'ano', 'mes')},
        ),
    ]
