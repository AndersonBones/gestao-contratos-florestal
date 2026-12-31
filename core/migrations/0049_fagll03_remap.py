from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0048_contacontabil'),
    ]

    operations = [
        migrations.DeleteModel(name='FAGLL03Lancamento'),
        migrations.CreateModel(
            name='FAGLL03Lancamento',
            fields=[
                ('id',               models.BigAutoField(auto_created=True, primary_key=True, serialize=False)),
                ('empresa',          models.CharField(blank=True, max_length=10, null=True)),
                ('atribuicao',       models.CharField(blank=True, max_length=50, null=True)),
                ('nr_documento',     models.CharField(db_index=True, max_length=20)),
                ('divisao',          models.CharField(blank=True, db_index=True, max_length=20, null=True)),
                ('tipo_documento',   models.CharField(blank=True, db_index=True, max_length=5, null=True)),
                ('data_documento',   models.DateField(blank=True, null=True)),
                ('data_lancamento',  models.DateField(blank=True, db_index=True, null=True)),
                ('chave_lancamento', models.IntegerField(blank=True, null=True)),
                ('valor',            models.FloatField(default=0.0)),
                ('moeda',            models.CharField(blank=True, max_length=5, null=True)),
                ('material',         models.CharField(blank=True, max_length=20, null=True)),
                ('quantidade',       models.FloatField(blank=True, null=True)),
                ('centro_lucro',     models.CharField(blank=True, max_length=20, null=True)),
                ('segmento',         models.CharField(blank=True, max_length=20, null=True)),
                ('texto',            models.CharField(blank=True, max_length=200, null=True)),
                ('conta_contraparte',models.CharField(blank=True, max_length=20, null=True)),
                ('conta_razao',      models.CharField(blank=True, db_index=True, max_length=20, null=True)),
                ('nr_soc_parceira',  models.CharField(blank=True, max_length=20, null=True)),
                ('cliente',          models.CharField(blank=True, max_length=20, null=True)),
                ('fornecedor',       models.CharField(blank=True, max_length=20, null=True)),
                ('desc_fornecedor',  models.CharField(blank=True, max_length=200, null=True)),
                ('doc_vendas',       models.CharField(blank=True, max_length=20, null=True)),
                ('referencia',       models.CharField(blank=True, max_length=50, null=True)),
                ('pedido',           models.CharField(blank=True, db_index=True, max_length=20, null=True)),
                ('exercicio',        models.IntegerField(blank=True, db_index=True, null=True)),
                ('periodo',          models.IntegerField(blank=True, db_index=True, null=True)),
                ('importado_em',     models.DateTimeField(auto_now=True)),
            ],
            options={'indexes': [
                models.Index(fields=['exercicio', 'periodo'], name='fagll03_periodo_idx'),
                models.Index(fields=['tipo_documento'],       name='fagll03_tipodoc_idx'),
                models.Index(fields=['divisao'],              name='fagll03_divisao_idx'),
            ]},
        ),
    ]
