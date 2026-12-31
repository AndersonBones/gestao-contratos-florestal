from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0023_materialvenda_unidade_medida'),
    ]

    operations = [
        # Remove restrição antiga (material_venda, ano, mes)
        migrations.AlterUniqueTogether(
            name='fatorconversaoflorestal',
            unique_together=set(),
        ),
        # Adiciona FK para ContratoJUR
        migrations.AddField(
            model_name='fatorconversaoflorestal',
            name='contrato_jur',
            field=models.ForeignKey(
                default=None,
                null=True,
                help_text='Contrato JUR (fazenda) ao qual o fator se aplica.',
                on_delete=django.db.models.deletion.PROTECT,
                related_name='fatores_conversao',
                to='core.contratojur',
            ),
            preserve_default=False,
        ),
        # Nova restrição única incluindo contrato_jur
        migrations.AlterUniqueTogether(
            name='fatorconversaoflorestal',
            unique_together={('material_venda', 'contrato_jur', 'ano', 'mes')},
        ),
    ]
