from django.db import migrations


def semear(apps, schema_editor):
    """Marca como fechado todo mês que já tem KKML0 importado.

    Sem isto, a troca do critério (de "mês passado do calendário" para
    "fechamento explícito") faria abr-jul/2026 — que têm ledger e hoje são
    lidos como realizados — virarem projeção de uma vez, mudando toda a tela.
    O estado desejado no momento da migração é exatamente: mês com ledger =
    fechado; ago/2026, que não tem, = projeção.
    """
    Kkml0Lancamento = apps.get_model("core", "Kkml0Lancamento")
    CogsMesFechado = apps.get_model("core", "CogsMesFechado")
    # .using(db) — obrigatório com `migrate --database=rede`; ver 0021.
    db = schema_editor.connection.alias
    meses = set(
        Kkml0Lancamento.objects.using(db).values_list("periodo", "exercicio").distinct()
    )
    CogsMesFechado.objects.using(db).bulk_create(
        [CogsMesFechado(mes=mes, ano=ano) for mes, ano in sorted(meses, key=lambda x: (x[1], x[0]))],
        ignore_conflicts=True,
    )


def desfazer(apps, schema_editor):
    db = schema_editor.connection.alias
    apps.get_model("core", "CogsMesFechado").objects.using(db).all().delete()


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0082_cogs_mes_fechado"),
    ]

    operations = [
        migrations.RunPython(semear, desfazer),
    ]
