"""Notificação ligada ao apontamento (para mostrar talhão do SGF × apontado e
a data da NF). As que já existiam são ligadas pelo "NF <números>" do título."""
import django.db.models.deletion
from django.db import migrations, models


def ligar_existentes(apps, schema_editor):
    alias = schema_editor.connection.alias
    Apontamento = apps.get_model("apontamento", "Apontamento")
    Notificacao = apps.get_model("apontamento", "Notificacao")
    por_nf = {}
    for a in Apontamento.objects.using(alias).select_related("carga"):
        nums = ", ".join(n["nota"] for n in (a.carga.notas or []) if n.get("nota"))
        if nums:
            por_nf[f"NF {nums}"] = a
    for n in Notificacao.objects.using(alias).filter(apontamento__isnull=True):
        a = next((a for chave, a in por_nf.items()
                  if f"{chave} " in n.titulo or f"{chave}:" in n.titulo), None)
        if a is not None:
            n.apontamento = a
            n.save(update_fields=["apontamento"])


class Migration(migrations.Migration):

    dependencies = [
        ('apontamento', '0001_initial'),
        ('operacao', '0001_initial'),
    ]

    operations = [
        migrations.AddField(
            model_name='notificacao',
            name='apontamento',
            field=models.ForeignKey(blank=True, help_text='O apontamento de que a notificação trata (mostra talhões e NF).', null=True, on_delete=django.db.models.deletion.CASCADE, related_name='notificacoes', to='apontamento.apontamento'),
        ),
        migrations.RunPython(ligar_existentes, migrations.RunPython.noop),
    ]
