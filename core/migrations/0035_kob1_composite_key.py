from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0034_remove_tarifafrete_unique_together'),
    ]

    operations = [
        # 1. Limpar nr_doc_referencia: "5003101579.0" → "5003101579"
        migrations.RunSQL(
            sql="""
                UPDATE core_kob1lancamento
                SET nr_doc_referencia = CAST(CAST(nr_doc_referencia AS INTEGER) AS TEXT)
                WHERE nr_doc_referencia LIKE '%.0'
                  AND CAST(nr_doc_referencia AS INTEGER) > 0
            """,
            reverse_sql=migrations.RunSQL.noop,
        ),
        # 2. Preencher item_doc NULL com 0 antes de torná-lo NOT NULL
        migrations.RunSQL(
            sql="UPDATE core_kob1lancamento SET item_doc = 0 WHERE item_doc IS NULL",
            reverse_sql=migrations.RunSQL.noop,
        ),
        # 3. Remover unique constraint de nr_doc_referencia (sozinha)
        migrations.AlterField(
            model_name='kob1lancamento',
            name='nr_doc_referencia',
            field=models.CharField(max_length=30),
        ),
        # 4. Tornar item_doc NOT NULL com default 0
        migrations.AlterField(
            model_name='kob1lancamento',
            name='item_doc',
            field=models.IntegerField(default=0),
        ),
        # 5. Adicionar chave única composta (nr_doc_referencia, item_doc)
        migrations.AlterUniqueTogether(
            name='kob1lancamento',
            unique_together={('nr_doc_referencia', 'item_doc')},
        ),
    ]
