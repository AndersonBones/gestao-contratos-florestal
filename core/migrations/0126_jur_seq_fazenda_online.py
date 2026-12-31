from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0125_fornecedor_nomes_sgf"),
    ]

    # ADD COLUMN direto: no SQLite o AddField recria a tabela (ver
    # MigracaoNaoRecriaTabelaGrandeTests).
    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RunSQL(
                "ALTER TABLE \"core_contratojur\" ADD COLUMN \"seq_fazenda_online\" bigint NOT NULL DEFAULT 0",
                reverse_sql=migrations.RunSQL.noop)],
            state_operations=[migrations.AddField(
                model_name="contratojur", name="seq_fazenda_online",
                field=models.BigIntegerField(default=0, help_text=(
                    "Sequência da última edição do bloqueio padrão recebida do Portal de Campo.")))],
        ),
    ]
