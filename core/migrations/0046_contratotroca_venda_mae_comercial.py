from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0045_contratotroca_venda_mae_volume'),
    ]

    operations = [
        migrations.AlterField(
            model_name='contratotroca',
            name='contrato_venda_mae',
            field=models.ForeignKey(
                blank=True, null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='trocas',
                to='core.contratovendacomercial',
            ),
        ),
    ]
