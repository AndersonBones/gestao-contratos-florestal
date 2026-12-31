from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0044_contratotroca_jur'),
    ]

    operations = [
        migrations.AddField(
            model_name='contratotroca',
            name='contrato_venda_mae',
            field=models.ForeignKey(
                blank=True, null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='trocas',
                to='core.contratovenda',
            ),
        ),
        migrations.AddField(
            model_name='contratotroca',
            name='volume',
            field=models.FloatField(blank=True, null=True),
        ),
    ]
