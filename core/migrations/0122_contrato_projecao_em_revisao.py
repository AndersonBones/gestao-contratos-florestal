from django.db import migrations, models

# Contratos que o usuário pôs em revisão em 02/12/2026: projeção muito acima do
# saldo, provável cadastro errado. Ficam fora do corte automático do Saldo á
# Projetar até ele desmarcar no cadastro do contrato.
EM_REVISAO = ["4600000710", "4600000645", "460000021", "46000200000"]


def marcar(apps, schema_editor):
    Contrato = apps.get_model("core", "Contrato")
    (Contrato.objects.using(schema_editor.connection.alias)
     .filter(numero_contrato__in=EM_REVISAO).update(projecao_em_revisao=True))


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0121_publicacao_portal_por_portal"),
    ]

    # ADD COLUMN direto: no SQLite o AddField recria a tabela (cópia de todas
    # as linhas), o que pela VPN trava a 1ª abertura (ver
    # MigracaoNaoRecriaTabelaGrandeTests).
    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RunSQL(
                'ALTER TABLE "core_contrato" ADD COLUMN "projecao_em_revisao" bool NOT NULL DEFAULT 0',
                reverse_sql=migrations.RunSQL.noop)],
            state_operations=[migrations.AddField(
                model_name="contrato", name="projecao_em_revisao",
                field=models.BooleanField(default=False, help_text="Projeção em revisão: fica fora do corte automático do Saldo á Projetar."))],
        ),
        migrations.RunPython(marcar, migrations.RunPython.noop),
    ]
