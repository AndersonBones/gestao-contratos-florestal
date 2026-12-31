from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0009_numero_contrato_opcional"),
    ]

    operations = [
        migrations.AddField(
            model_name="contrato",
            name="status_contrato",
            field=models.CharField(
                max_length=15,
                choices=[
                    ("ATIVO",     "Ativo"),
                    ("ENCERRADO", "Encerrado"),
                    ("A_INICIAR", "A iniciar"),
                ],
                default="ATIVO",
                help_text="Situação atual do contrato.",
            ),
        ),
    ]
