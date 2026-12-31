import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0031_remove_contrato_preco_frete_fixo"),
    ]

    operations = [
        migrations.CreateModel(
            name="TarifaFrete",
            fields=[
                ("id",           models.AutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("filial",       models.CharField(max_length=10)),
                ("modalidade",   models.CharField(choices=[("REVERSA","Frete Reversa"),("BIO_PIRANHA","Bio de Piranha"),("DEDICADO","Dedicado")], max_length=20)),
                ("preco",        models.FloatField(help_text="R$/m³")),
                ("data_inicio",  models.DateField()),
                ("data_fim",     models.DateField()),
                ("atualizado_em",models.DateTimeField(auto_now=True)),
                ("contrato",     models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="tarifas_frete", to="core.contrato")),
            ],
            options={
                "ordering": ["contrato__fornecedor__nome", "filial", "modalidade", "data_inicio"],
            },
        ),
        migrations.AddConstraint(
            model_name="tarifafrete",
            constraint=models.UniqueConstraint(fields=("contrato", "filial", "modalidade", "data_inicio"), name="unique_tarifa_frete"),
        ),
    ]
