from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0007_bonificacao"),
    ]

    operations = [
        migrations.CreateModel(
            name="ProjecaoGrade",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False)),
                ("pedido_filho", models.OneToOneField(
                    on_delete=django.db.models.deletion.CASCADE,
                    related_name="grade_projecao",
                    to="core.pedidofilho",
                )),
                ("criado_em", models.DateTimeField(auto_now_add=True)),
            ],
            options={"ordering": ["pedido_filho__contrato__fornecedor__nome"]},
        ),
    ]
