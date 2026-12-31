from django.db import migrations, models
import django.db.models.deletion

# Escrita à mão: `makemigrations` detecta o par remove/add de `valor`→`volume` e
# PERGUNTA se foi um rename, o que trava sem stdin (o app roda com --noreload e
# os comandos aqui não têm console interativo). RenameField é o que se quer de
# qualquer forma — a coluna é a mesma, só muda o nome.
#
# `volume` e `custo_unitario` separam o que antes era um `valor` genérico: a
# seção Volume de Entrada passou a ter duas linhas por material. O rename é
# seguro porque a tabela nasceu na 0090, de hoje, e nunca foi publicada.


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0091_budget_grade'),
    ]

    operations = [
        migrations.RenameField(
            model_name='budgetvalormensal',
            old_name='valor',
            new_name='volume',
        ),
        migrations.AddField(
            model_name='budgetvalormensal',
            name='custo_unitario',
            field=models.FloatField(
                default=0,
                help_text='R$ por unidade NATIVA do material (não equivalente) — '
                          'é o preço que se digita e se negocia. A média da planta '
                          'é que converte (ver core/views/budget.py).'),
        ),
        migrations.AlterModelOptions(
            name='budgetvalormensal',
            options={'ordering': ['filial_id', 'material_codigo', 'ano', 'mes']},
        ),
        migrations.CreateModel(
            name='BudgetPremissaMensal',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True,
                                           serialize=False, verbose_name='ID')),
                ('premissa', models.CharField(
                    choices=[('CONSUMO_ESPECIFICO_VAPOR', 'Consumo Específico de Vapor'),
                             ('CONSUMO_VAPOR_TON', 'Consumo Vapor'),
                             ('CONSUMO_VAPOR_TON_HORA', 'Consumo Vapor'),
                             ('EFICIENCIA_CALDEIRAS', 'Eficiência Caldeiras')],
                    max_length=30)),
                ('ano', models.IntegerField()),
                ('mes', models.IntegerField()),
                ('valor', models.FloatField(default=0)),
                ('atualizado_em', models.DateTimeField(auto_now=True)),
                ('filial', models.ForeignKey(
                    on_delete=django.db.models.deletion.PROTECT,
                    related_name='premissas_budget', to='core.filial')),
            ],
            options={
                'ordering': ['filial_id', 'premissa', 'ano', 'mes'],
                'unique_together': {('premissa', 'filial', 'ano', 'mes')},
            },
        ),
    ]
