from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0123_projecao_fechamento"),
    ]

    # ADD COLUMN direto: no SQLite o AddField recria a tabela (cópia de todas
    # as linhas), o que pela VPN trava a 1ª abertura (ver
    # MigracaoNaoRecriaTabelaGrandeTests). Quem já existe vira FORNECEDOR.
    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RunSQL(
                "ALTER TABLE \"core_fornecedor\" ADD COLUMN \"tipo\" varchar(15) NOT NULL DEFAULT 'FORNECEDOR'",
                reverse_sql=migrations.RunSQL.noop)],
            state_operations=[migrations.AddField(
                model_name="fornecedor", name="tipo",
                field=models.CharField(
                    choices=[("FORNECEDOR", "Fornecedor"), ("TRANSPORTADORA", "Transportadora")],
                    default="FORNECEDOR", max_length=15,
                    help_text="Papel do parceiro: Fornecedor ou Transportadora."))],
        ),
    ]
