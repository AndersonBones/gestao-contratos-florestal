from django.db import migrations, models


def _add(tabela, coluna, tipo):
    return migrations.RunSQL(f'ALTER TABLE "{tabela}" ADD COLUMN "{coluna}" {tipo}', reverse_sql=migrations.RunSQL.noop)


class Migration(migrations.Migration):
    """Caminhão programado do LogBio (13/12/2026): cadastro de veículos,
    motorista da viagem e a placa sugerida no apontamento do Portal.

    ADD COLUMN direto: no SQLite o AddField recria a tabela (ver
    MigracaoNaoRecriaTabelaGrandeTests)."""

    dependencies = [
        ("core", "0128_viagem_logistica"),
    ]

    operations = [
        migrations.CreateModel(
            name="VeiculoLogistica",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("placa_cavalo", models.CharField(max_length=10, unique=True)),
                ("placa_carreta", models.CharField(blank=True, default="", max_length=10)),
                ("transportadora", models.CharField(blank=True, default="", max_length=200)),
                ("motorista", models.CharField(blank=True, default="", help_text="Motorista principal (só o nome).", max_length=120)),
                ("volume_reboque_m3", models.FloatField(blank=True, help_text="Capacidade da carreta (m³).", null=True)),
                ("peso_tara_kg", models.FloatField(blank=True, null=True)),
                ("peso_bruto_kg", models.FloatField(blank=True, null=True)),
                ("eixos", models.CharField(blank=True, default="", max_length=10)),
                ("tracao", models.CharField(blank=True, default="", max_length=10)),
                ("operacao", models.CharField(blank=True, default="", help_text="Ex.: spot, dedicado.", max_length=30)),
                ("ativo", models.BooleanField(default=True)),
                ("atualizado_em", models.DateTimeField(auto_now=True)),
            ],
            options={"ordering": ["placa_cavalo"]},
        ),
        migrations.SeparateDatabaseAndState(
            database_operations=[
                _add("core_viagemlogistica", "motorista", "varchar(120) NOT NULL DEFAULT ''"),
                _add("core_apontamentocampo", "placa_logbio", "varchar(40) NOT NULL DEFAULT ''"),
                _add("core_apontamentocampo", "placa_fora_logbio", "bool NOT NULL DEFAULT 0"),
            ],
            state_operations=[
                migrations.AddField(model_name="viagemlogistica", name="motorista", field=models.CharField(
                    blank=True, default="", max_length=120,
                    help_text="Nome do motorista da viagem (só o nome; CPF e telefone não vêm).")),
                migrations.AddField(model_name="apontamentocampo", name="placa_logbio",
                                    field=models.CharField(blank=True, default="", max_length=40)),
                migrations.AddField(model_name="apontamentocampo", name="placa_fora_logbio",
                                    field=models.BooleanField(default=False)),
            ],
        ),
    ]
