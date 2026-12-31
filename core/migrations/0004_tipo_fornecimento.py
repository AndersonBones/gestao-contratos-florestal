from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0003_florestal"),
    ]

    operations = [
        migrations.AddField(
            model_name="contrato",
            name="tipo_fornecimento",
            field=models.CharField(
                max_length=15,
                choices=[
                    ("EXTERNO",      "Fornecedor Externo"),
                    ("INTERCOMPANY", "Intercompany FS Florestal"),
                ],
                default="EXTERNO",
            ),
        ),
    ]
