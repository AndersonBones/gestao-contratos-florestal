from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0021_materialvenda_tipo_contratovendaindu_tipo_cliente'),
    ]

    operations = [
        migrations.CreateModel(
            name='FatorConversaoFlorestal',
            fields=[
                ('id', models.AutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('ano', models.IntegerField(help_text='Ano de referência do fator (ex: 2025).')),
                ('mes', models.IntegerField(help_text='Mês de referência (1–12).')),
                ('fator_conversao', models.FloatField(help_text='Fator de conversão TON → m³. Ex: 1.42 significa 1 TON = 1,42 m³.')),
                ('observacoes', models.TextField(blank=True, null=True)),
                ('criado_em', models.DateTimeField(auto_now_add=True)),
                ('atualizado_em', models.DateTimeField(auto_now=True)),
                ('material_venda', models.ForeignKey(
                    help_text='Material de venda (INTERCOMPANY ou EXTERNO) ao qual o fator se aplica.',
                    on_delete=django.db.models.deletion.PROTECT,
                    related_name='fatores_conversao',
                    to='core.materialvenda',
                )),
            ],
            options={
                'ordering': ['material_venda', 'ano', 'mes'],
            },
        ),
        migrations.AlterUniqueTogether(
            name='fatorconversaoflorestal',
            unique_together={('material_venda', 'ano', 'mes')},
        ),
    ]
