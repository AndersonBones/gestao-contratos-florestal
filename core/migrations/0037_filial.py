from django.db import migrations, models


FILIAIS_SEED = [
    ("1001", "Lucas do Rio Verde", "LRV"),
    ("1002", "Sorriso",            "SMT"),
    ("1004", "Nova Ubiratã",       "NUB"),
    ("2001", "Campo Novo",         "CNP"),
    ("2003", "Primavera do Leste", "PDL"),
]


def seed_filiais(apps, schema_editor):
    Filial = apps.get_model("core", "Filial")
    # .using(db) — obrigatório com `migrate --database=rede`; ver 0021.
    db = schema_editor.connection.alias
    for codigo, nome, sigla in FILIAIS_SEED:
        Filial.objects.using(db).get_or_create(codigo=codigo, defaults={"nome": nome, "sigla": sigla, "ativo": True})


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0036_alter_pedidocustomensal_tipo_custo"),
    ]

    operations = [
        migrations.CreateModel(
            name="Filial",
            fields=[
                ("codigo", models.CharField(max_length=10, primary_key=True, serialize=False)),
                ("nome",   models.CharField(max_length=100)),
                ("sigla",  models.CharField(max_length=10)),
                ("ativo",  models.BooleanField(default=True)),
            ],
            options={"ordering": ["codigo"]},
        ),
        migrations.RunPython(seed_filiais, migrations.RunPython.noop),
    ]
