from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0124_fornecedor_tipo"),
    ]

    # ADD COLUMN direto: no SQLite o AddField recria a tabela (ver
    # MigracaoNaoRecriaTabelaGrandeTests). JSONField no SQLite é texto.
    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RunSQL(
                "ALTER TABLE \"core_fornecedor\" ADD COLUMN \"nomes_sgf\" text NOT NULL DEFAULT '[]'",
                reverse_sql=migrations.RunSQL.noop)],
            state_operations=[migrations.AddField(
                model_name="fornecedor", name="nomes_sgf",
                field=models.JSONField(
                    blank=True, default=list,
                    help_text='Transportadora: nomes dela no SGF ("Empresa"), cada um em um só parceiro.'))],
        ),
    ]
