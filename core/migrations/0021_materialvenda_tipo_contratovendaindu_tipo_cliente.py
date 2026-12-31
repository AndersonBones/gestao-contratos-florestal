from django.db import migrations, models


IC_CODIGOS = {'1300004', '1300009'}


def set_material_tipo(apps, schema_editor):
    MaterialVenda = apps.get_model('core', 'MaterialVenda')
    # db = alias que o `migrate` está usando de verdade. Pinar com .using(db)
    # é obrigatório porque o backend empacotado roda `migrate --database=rede`
    # (ver scripts/server_entry.py::_rodar_migrate_com_lock) enquanto
    # DUAL_DB_ATIVO é False numa instalação single-machine — aí o router
    # devolve None (ver core/db_router.py) e a query sem alias cai em
    # "default": MESMO arquivo, mas OUTRA conexão, que não vê o schema
    # alterado por esta migração porque a transação ainda não commitou.
    # Em dev (`manage.py migrate`, tudo em "default") nunca aparece.
    db = schema_editor.connection.alias
    for m in MaterialVenda.objects.using(db).all():
        m.tipo = 'INTERCOMPANY' if m.codigo in IC_CODIGOS else 'EXTERNO'
        m.save(using=db, update_fields=['tipo'])


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0020_contratovenda_indu_origem'),
    ]

    operations = [
        migrations.AddField(
            model_name='materialvenda',
            name='tipo',
            field=models.CharField(
                blank=True,
                choices=[('EXTERNO', 'Cliente Externo'), ('INTERCOMPANY', 'Intercompany FS Indústria')],
                default='EXTERNO',
                help_text='Tipo de cliente: Externo ou Intercompany.',
                max_length=15,
            ),
        ),
        migrations.RunPython(set_material_tipo, migrations.RunPython.noop),
        migrations.AddField(
            model_name='contratovendaindu',
            name='tipo_cliente',
            field=models.CharField(
                blank=True,
                choices=[('EXTERNO', 'Cliente Externo'), ('INTERCOMPANY', 'Intercompany FS Indústria')],
                default='',
                help_text='Preenchido automaticamente pelo material de venda.',
                max_length=15,
            ),
        ),
    ]
