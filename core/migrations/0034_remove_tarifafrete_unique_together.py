from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0033_cvc_unidade_medida"),
    ]

    operations = [
        migrations.AlterUniqueTogether(
            name="tarifafrete",
            unique_together=set(),
        ),
    ]
