from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0011_preco_frete_fixo"),
    ]

    operations = [
        migrations.AddField(
            model_name="materialconversao",
            name="label",
            field=models.CharField(blank=True, default="", max_length=100),
        ),
        migrations.AddField(
            model_name="materialconversao",
            name="grupo",
            field=models.CharField(blank=True, default="", max_length=50),
        ),
        migrations.RenameField(
            model_name="materialconversao",
            old_name="unidade_base",
            new_name="unidade_medida",
        ),
    ]
