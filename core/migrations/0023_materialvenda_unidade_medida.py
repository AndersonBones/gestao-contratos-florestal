from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0022_fatorconversaoflorestal'),
    ]

    operations = [
        migrations.AddField(
            model_name='materialvenda',
            name='unidade_medida',
            field=models.CharField(
                choices=[('M3', 'm³'), ('TO', 'Toneladas'), ('KG', 'Quilogramas')],
                default='M3',
                help_text='Unidade de medida do material (M3, TO ou KG).',
                max_length=5,
            ),
            preserve_default=False,
        ),
    ]
