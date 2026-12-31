from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0047_fagll03'),
    ]

    operations = [
        migrations.CreateModel(
            name='ContaContabil',
            fields=[
                ('codigo',         models.CharField(max_length=20, primary_key=True, serialize=False)),
                ('descricao',      models.CharField(max_length=200)),
                ('elemento_custo', models.CharField(
                    blank=True, max_length=20, null=True,
                    choices=[
                        ('MATERIAL', 'Material'), ('FRETE', 'Frete'),
                        ('COLHEITA', 'Colheita/Picagem'), ('ESTRADAS', 'Estradas'),
                        ('VOLUME_ESTOQUE', 'Volume p/ Estoque'), ('OUTROS', 'Outros'),
                    ]
                )),
            ],
            options={'ordering': ['codigo']},
        ),
    ]
