from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="contrato",
            name="numero_jur",
            field=models.CharField(
                max_length=20, blank=True, null=True,
                help_text="Número JUR (ex: N0327)",
            ),
        ),
    ]
