from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0046_contratotroca_venda_mae_comercial'),
    ]

    operations = [
        migrations.CreateModel(
            name='FAGLL03Lancamento',
            fields=[
                ('id',              models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('empresa',         models.CharField(blank=True, max_length=10, null=True)),
                ('exercicio',       models.IntegerField(db_index=True)),
                ('periodo',         models.IntegerField(db_index=True)),
                ('conta_razao',     models.CharField(blank=True, db_index=True, max_length=20, null=True)),
                ('descricao_conta', models.CharField(blank=True, max_length=200, null=True)),
                ('tipo_documento',  models.CharField(blank=True, max_length=5, null=True)),
                ('nr_documento',    models.CharField(db_index=True, max_length=20)),
                ('posicao',         models.IntegerField(default=0)),
                ('data_lancamento', models.DateField(blank=True, null=True)),
                ('referencia',      models.CharField(blank=True, max_length=50, null=True)),
                ('texto',           models.CharField(blank=True, max_length=200, null=True)),
                ('valor',           models.FloatField(default=0.0)),
                ('moeda',           models.CharField(blank=True, max_length=5, null=True)),
                ('centro_custo',    models.CharField(blank=True, db_index=True, max_length=20, null=True)),
                ('ordem',           models.CharField(blank=True, db_index=True, max_length=20, null=True)),
                ('pedido',          models.CharField(blank=True, db_index=True, max_length=20, null=True)),
                ('item_pedido',     models.IntegerField(blank=True, null=True)),
                ('importado_em',    models.DateTimeField(auto_now=True)),
            ],
            options={'indexes': [
                models.Index(fields=['exercicio', 'periodo'], name='fagll03_periodo_idx'),
                models.Index(fields=['ordem'],  name='fagll03_ordem_idx'),
                models.Index(fields=['pedido'], name='fagll03_pedido_idx'),
            ]},
        ),
        migrations.AlterUniqueTogether(
            name='fagll03lancamento',
            unique_together={('exercicio', 'periodo', 'nr_documento', 'posicao')},
        ),
        migrations.CreateModel(
            name='FAGLL03ImportLog',
            fields=[
                ('id',               models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('nome_arquivo',     models.CharField(blank=True, max_length=200, null=True)),
                ('total_lidas',      models.IntegerField()),
                ('inseridas',        models.IntegerField()),
                ('atualizadas',      models.IntegerField()),
                ('ignoradas',        models.IntegerField()),
                ('avisos',           models.TextField(blank=True, null=True)),
                ('duracao_segundos', models.FloatField(null=True)),
                ('importado_em',     models.DateTimeField(auto_now_add=True)),
            ],
            options={'ordering': ['-importado_em']},
        ),
    ]
