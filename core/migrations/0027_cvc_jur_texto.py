from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0026_contrato_venda_comercial'),
    ]

    operations = [
        migrations.RemoveField(
            model_name='contratovendacomercial',
            name='contrato_jur',
        ),
        migrations.AddField(
            model_name='contratovendacomercial',
            name='numero_jur',
            field=models.CharField(default='', max_length=50,
                                   help_text='Número do JUR informado manualmente.'),
            preserve_default=False,
        ),
        migrations.AlterModelOptions(
            name='contratovendacomercial',
            options={'ordering': ['numero_jur', 'cliente__nome']},
        ),
    ]
