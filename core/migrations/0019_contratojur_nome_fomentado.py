from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0018_preco_estradas_fixo'),
    ]

    operations = [
        migrations.AddField(
            model_name='contratojur',
            name='nome_fomentado',
            field=models.CharField(
                blank=True, null=True, max_length=200,
                help_text='Nome do fomentado / proprietário da fazenda.'
            ),
        ),
        migrations.AlterField(
            model_name='contratojur',
            name='fornecedor',
            field=models.ForeignKey(
                blank=True, null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='contratos_jur',
                to='core.fornecedor',
                help_text='Fornecedor SAP vinculado (opcional).',
            ),
        ),
    ]
