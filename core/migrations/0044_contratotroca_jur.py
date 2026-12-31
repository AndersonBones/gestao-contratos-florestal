from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0043_projecao_fechado'),
    ]

    operations = [
        migrations.AddField(
            model_name='contratotroca',
            name='contrato_jur',
            field=models.ForeignKey(
                blank=True, null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='trocas',
                to='core.contratojur',
            ),
        ),
    ]
