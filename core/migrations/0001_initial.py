from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    initial = True
    dependencies = []

    operations = [

        # ── Fornecedor ────────────────────────────────────────────────────────
        migrations.CreateModel(
            name="Fornecedor",
            fields=[
                ("id",        models.BigAutoField(auto_created=True, primary_key=True, serialize=False)),
                ("nome",      models.CharField(max_length=200)),
                ("bp",        models.CharField(max_length=20, unique=True)),
                ("status",    models.CharField(max_length=10, default="Ativo")),
                ("criado_em", models.DateTimeField(auto_now_add=True)),
            ],
            options={"ordering": ["nome"]},
        ),

        # ── ClasseCusto ───────────────────────────────────────────────────────
        migrations.CreateModel(
            name="ClasseCusto",
            fields=[
                ("codigo",         models.IntegerField(primary_key=True, serialize=False)),
                ("descricao",      models.CharField(max_length=100)),
                ("elemento_custo", models.CharField(max_length=20, choices=[
                    ("MATERIAL","Material"),("FRETE","Frete"),
                    ("COLHEITA","Colheita/Picagem"),("ESTRADAS","Estradas"),
                    ("VOLUME_ESTOQUE","Volume p/ Estoque"),("OUTROS","Outros"),
                ])),
            ],
            options={"ordering": ["codigo"]},
        ),

        # ── MaterialConversao ─────────────────────────────────────────────────
        migrations.CreateModel(
            name="MaterialConversao",
            fields=[
                ("codigo",          models.CharField(max_length=20, primary_key=True, serialize=False)),
                ("descricao",       models.CharField(max_length=100)),
                ("fator_conversao", models.FloatField()),
                ("unidade_base",    models.CharField(max_length=5, default="M3")),
            ],
            options={"ordering": ["codigo"]},
        ),

        # ── Contrato (mãe — sem filial) ───────────────────────────────────────
        migrations.CreateModel(
            name="Contrato",
            fields=[
                ("id",                    models.BigAutoField(auto_created=True, primary_key=True, serialize=False)),
                ("fornecedor",            models.ForeignKey("core.Fornecedor", on_delete=django.db.models.deletion.CASCADE, related_name="contratos")),
                ("numero_contrato",       models.CharField(max_length=50)),
                ("tipo",                  models.CharField(max_length=10)),
                ("data_inicio",           models.DateField()),
                ("data_fim",              models.DateField()),
                ("material_codigo",       models.CharField(max_length=20)),
                ("material_descricao",    models.CharField(max_length=100, blank=True, null=True)),
                ("unidade_medida",        models.CharField(max_length=5, default="M3")),
                ("preco_material",        models.FloatField()),
                ("modalidade_transporte", models.CharField(max_length=5)),
                ("tem_frete",             models.BooleanField(default=False)),
                ("tem_colheita",          models.BooleanField(default=False)),
                ("tem_estradas",          models.BooleanField(default=False)),
                ("tem_bonificacao",       models.BooleanField(default=False)),
                ("aliquota_imposto",      models.FloatField(null=True, blank=True)),
                ("quantidade_contrato",   models.FloatField(null=True, blank=True)),
                ("observacoes",           models.TextField(blank=True, null=True)),
                ("criado_em",             models.DateTimeField(auto_now_add=True)),
                ("atualizado_em",         models.DateTimeField(auto_now=True)),
            ],
            options={"ordering": ["fornecedor__nome", "numero_contrato"]},
        ),
        migrations.AddConstraint(
            model_name="contrato",
            constraint=models.UniqueConstraint(fields=["fornecedor", "numero_contrato"], name="unique_contrato"),
        ),

        # ── PedidoFilho ───────────────────────────────────────────────────────
        migrations.CreateModel(
            name="PedidoFilho",
            fields=[
                ("id",            models.BigAutoField(auto_created=True, primary_key=True, serialize=False)),
                ("contrato",      models.ForeignKey("core.Contrato", on_delete=django.db.models.deletion.CASCADE, related_name="pedidos")),
                ("filial",        models.CharField(max_length=10)),
                ("numero_pedido", models.CharField(max_length=50, blank=True, null=True)),
                ("quantidade",    models.FloatField(null=True, blank=True)),
                ("data_inicio",   models.DateField(null=True, blank=True)),
                ("data_fim",      models.DateField(null=True, blank=True)),
                ("observacoes",   models.TextField(blank=True, null=True)),
                ("criado_em",     models.DateTimeField(auto_now_add=True)),
                ("atualizado_em", models.DateTimeField(auto_now=True)),
            ],
            options={"ordering": ["contrato__fornecedor__nome", "filial"]},
        ),

        # ── OrdemProducao ─────────────────────────────────────────────────────
        migrations.CreateModel(
            name="OrdemProducao",
            fields=[
                ("id",           models.BigAutoField(auto_created=True, primary_key=True, serialize=False)),
                ("pedido_filho", models.ForeignKey("core.PedidoFilho", on_delete=django.db.models.deletion.CASCADE, related_name="ordens")),
                ("numero_ordem", models.CharField(max_length=20)),
                ("descricao",    models.CharField(max_length=200, blank=True, null=True)),
            ],
        ),
        migrations.AddConstraint(
            model_name="ordemproducao",
            constraint=models.UniqueConstraint(fields=["pedido_filho", "numero_ordem"], name="unique_ordem"),
        ),

        # ── ContratoCustoMensal ───────────────────────────────────────────────
        migrations.CreateModel(
            name="ContratoCustoMensal",
            fields=[
                ("id",          models.BigAutoField(auto_created=True, primary_key=True, serialize=False)),
                ("contrato",    models.ForeignKey("core.Contrato", on_delete=django.db.models.deletion.CASCADE, related_name="custos_mensais")),
                ("ano",         models.IntegerField()),
                ("mes",         models.IntegerField()),
                ("tipo_custo",  models.CharField(max_length=15, choices=[
                    ("FRETE","Frete"),("COLHEITA","Colheita"),
                    ("ESTRADAS","Estradas"),("BONIFICACAO","Bonificação"),
                ])),
                ("preco",       models.FloatField()),
                ("meta_volume", models.FloatField(null=True, blank=True)),
                ("observacoes", models.TextField(blank=True, null=True)),
                ("criado_em",   models.DateTimeField(auto_now_add=True)),
                ("atualizado_em", models.DateTimeField(auto_now=True)),
            ],
            options={"ordering": ["contrato", "ano", "mes", "tipo_custo"]},
        ),
        migrations.AddConstraint(
            model_name="contratocustomensal",
            constraint=models.UniqueConstraint(fields=["contrato", "ano", "mes", "tipo_custo"], name="unique_custo_mensal"),
        ),

        # ── Projecao ──────────────────────────────────────────────────────────
        migrations.CreateModel(
            name="Projecao",
            fields=[
                ("id",           models.BigAutoField(auto_created=True, primary_key=True, serialize=False)),
                ("pedido_filho", models.ForeignKey("core.PedidoFilho", on_delete=django.db.models.deletion.CASCADE, related_name="projecoes")),
                ("ano",          models.IntegerField()),
                ("mes",          models.IntegerField()),
                ("volume_m3",    models.FloatField(default=0)),
                ("atualizado_em",models.DateTimeField(auto_now=True)),
            ],
            options={"ordering": ["pedido_filho", "ano", "mes"]},
        ),
        migrations.AddConstraint(
            model_name="projecao",
            constraint=models.UniqueConstraint(fields=["pedido_filho", "ano", "mes"], name="unique_projecao"),
        ),

        # ── Kob1Lancamento ────────────────────────────────────────────────────
        migrations.CreateModel(
            name="Kob1Lancamento",
            fields=[
                ("id",                models.BigAutoField(auto_created=True, primary_key=True, serialize=False)),
                ("nr_doc_referencia", models.CharField(max_length=30, unique=True)),
                ("divisao",           models.IntegerField()),
                ("ordem",             models.IntegerField()),
                ("denom_objeto",      models.CharField(max_length=200, blank=True, null=True)),
                ("classe_custo",      models.ForeignKey("core.ClasseCusto", on_delete=django.db.models.deletion.PROTECT, db_column="classe_custo_id")),
                ("valor",             models.FloatField()),
                ("quantidade",        models.FloatField(default=0)),
                ("unidade",           models.CharField(max_length=5, blank=True, null=True)),
                ("documento_compras", models.IntegerField(null=True, blank=True)),
                ("item_doc",          models.IntegerField(null=True, blank=True)),
                ("data_documento",    models.DateField(null=True, blank=True)),
                ("data_lancamento",   models.DateField(null=True, blank=True)),
                ("periodo",           models.IntegerField()),
                ("exercicio",         models.IntegerField()),
                ("tipo_documento",    models.CharField(max_length=5, blank=True, null=True)),
                ("operacao_ref",      models.CharField(max_length=10, blank=True, null=True)),
                ("importado_em",      models.DateTimeField(auto_now=True)),
            ],
        ),
        migrations.AddIndex(
            model_name="kob1lancamento",
            index=models.Index(fields=["ordem", "periodo", "exercicio"], name="kob1_ordem_idx"),
        ),
        migrations.AddIndex(
            model_name="kob1lancamento",
            index=models.Index(fields=["divisao", "periodo", "exercicio"], name="kob1_divisao_idx"),
        ),

        # ── Kob1ImportLog ─────────────────────────────────────────────────────
        migrations.CreateModel(
            name="Kob1ImportLog",
            fields=[
                ("id",               models.BigAutoField(auto_created=True, primary_key=True, serialize=False)),
                ("nome_arquivo",     models.CharField(max_length=200, blank=True, null=True)),
                ("total_lidas",      models.IntegerField()),
                ("inseridas",        models.IntegerField()),
                ("atualizadas",      models.IntegerField()),
                ("ignoradas",        models.IntegerField()),
                ("avisos",           models.TextField(blank=True, null=True)),
                ("duracao_segundos", models.FloatField(null=True)),
                ("importado_em",     models.DateTimeField(auto_now_add=True)),
            ],
            options={"ordering": ["-importado_em"]},
        ),
    ]
