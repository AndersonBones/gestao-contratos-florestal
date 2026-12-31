from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0050_ordemproducaovenda'),
    ]

    operations = [
        migrations.DeleteModel(name='OrdemProducaoVenda'),
    ]
