from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0029_projecao_venda_grade_volume"),
    ]

    operations = [
        migrations.CreateModel(
            name="CronogramaVendaMes",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("ano", models.IntegerField()),
                ("mes", models.IntegerField()),
                ("criado_em", models.DateTimeField(auto_now_add=True)),
                ("contrato_venda_indu", models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE,
                    related_name="cronograma_meses",
                    to="core.contratovendaindu",
                )),
            ],
            options={"ordering": ["ano", "mes", "contrato_venda_indu"]},
        ),
        migrations.AddConstraint(
            model_name="cronogramavendames",
            constraint=models.UniqueConstraint(
                fields=["contrato_venda_indu", "ano", "mes"],
                name="unique_cronograma_venda_mes",
            ),
        ),
        migrations.CreateModel(
            name="CronogramaVendaDia",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("dia", models.IntegerField()),
                ("volume_proj", models.FloatField(blank=True, null=True)),
                ("volume_carr", models.FloatField(blank=True, null=True)),
                ("volume_real", models.FloatField(blank=True, null=True)),
                ("cronograma_mes", models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE,
                    related_name="dias",
                    to="core.cronogramavendames",
                )),
            ],
            options={"ordering": ["dia"]},
        ),
        migrations.AddConstraint(
            model_name="cronogramavendadia",
            constraint=models.UniqueConstraint(
                fields=["cronograma_mes", "dia"],
                name="unique_cronograma_venda_dia",
            ),
        ),
    ]
