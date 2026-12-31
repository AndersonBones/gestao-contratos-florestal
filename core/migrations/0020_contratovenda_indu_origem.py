from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0019_contratojur_nome_fomentado'),
    ]

    operations = [
        migrations.AddField(
            model_name='contratovendaindu',
            name='contrato_jur',
            field=models.ForeignKey(
                blank=True, null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='contratos_venda_indu',
                to='core.contratojur',
                help_text='Contrato de Origem Florestal (JUR) vinculado.',
            ),
        ),
        migrations.AddField(
            model_name='contratovendaindu',
            name='fornecedor',
            field=models.ForeignKey(
                blank=True, null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='contratos_venda_indu',
                to='core.fornecedor',
                help_text='Fornecedor SAP vinculado à origem.',
            ),
        ),
        migrations.AlterField(
            model_name='contratovendaindu',
            name='contrato_compra',
            field=models.ForeignKey(
                blank=True, null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='contratos_venda_indu',
                to='core.contrato',
                help_text='Contrato de compra INTERCOMPANY vinculado (opcional).',
            ),
        ),
    ]
