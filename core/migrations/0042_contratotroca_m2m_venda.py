from django.db import migrations, models


def migrar_fk_para_m2m(apps, schema_editor):
    ContratoTroca = apps.get_model('core', 'ContratoTroca')
    # .using(db) — obrigatório com `migrate --database=rede`; ver 0021.
    db = schema_editor.connection.alias
    for t in ContratoTroca.objects.using(db).filter(contrato_venda__isnull=False):
        t.contrato_vendas.add(t.contrato_venda_id)


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0041_contratotroca'),
    ]

    operations = [
        migrations.AddField(
            model_name='contratotroca',
            name='contrato_vendas',
            field=models.ManyToManyField(
                blank=True,
                related_name='trocas',
                to='core.ContratoVendaIndu',
            ),
        ),
        migrations.RunPython(migrar_fk_para_m2m, migrations.RunPython.noop),
        migrations.RemoveField(
            model_name='contratotroca',
            name='contrato_venda',
        ),
    ]
