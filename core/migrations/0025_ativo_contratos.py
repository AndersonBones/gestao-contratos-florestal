from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0024_fatorconversao_contrato_jur"),
    ]

    operations = [
        migrations.AddField(
            model_name="contratojur",
            name="ativo",
            field=models.BooleanField(default=True),
        ),
        migrations.AddField(
            model_name="contratovendaindu",
            name="ativo",
            field=models.BooleanField(default=True),
        ),
    ]
