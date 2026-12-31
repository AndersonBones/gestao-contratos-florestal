"""
Carga com a nota ENTREGUE conta como apontada (12/12/2026, pedido do
usuário): toda carga do SGF cuja nota já chegou (entrada na FS ou
medida/complementar/ticket no cliente) e que não tem apontamento ganha um
apontamento de origem HISTORICO, no DIA DE EMISSÃO da nota.

- talhão = o do SGF; situação = confirmado; operador = "Histórico" (usuário
  de sistema, inativo — não entra no app);
- não dispara notificação nem regra de apontamento; não conta como
  "conferida no campo" (dashboard);
- roda no fim de cada retrato (operacao.ponte.gravar_retrato), então as notas
  que forem sendo entregues entram sozinhas; e pelo comando
  `manage.py registrar_carregamento_historico`;
- históricos gravados antes com outra data (a da entrega, até 12/12/2026)
  passam para o dia de emissão — o save() avança a sequência da ponte e o
  desktop recebe a data nova.

Apontamento feito no campo (origem CAMPO) nunca é mexido.
"""
from datetime import date, datetime, time

from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone

from operacao.carregamento import nf_entregue
from operacao.models import Carga

from .models import Apontamento

LOGIN_SISTEMA = "historico.sistema"


def _data(txt):
    try:
        return date.fromisoformat(str(txt)[:10]) if txt else None
    except ValueError:
        return None


def dia_de_emissao(carga):
    """Dia de emissão da nota (a primeira, se a carga tiver mais de uma);
    sem data na nota, o dia do carregamento no SGF."""
    datas = [d for d in (_data(n.get("data_nf")) for n in carga.notas or []) if d]
    if datas:
        return min(datas)
    return timezone.localtime(carga.data_carregamento).date() if carga.data_carregamento else None


def _quando(d):
    return timezone.make_aware(datetime.combine(d, time(12, 0)), timezone.get_current_timezone())


def _observacao(d):
    return f"Registro histórico: nota entregue; carregamento = dia de emissão da NF ({d:%d/%m/%Y})."


def _usuario_sistema():
    User = get_user_model()
    u, criado = User.objects.get_or_create(username=LOGIN_SISTEMA, defaults={
        "first_name": "Histórico", "last_name": "(nota entregue)", "is_active": False})
    if criado:
        u.set_unusable_password()
        u.save()
    return u


def registrar(simular=False):
    """{"novas", "ajustadas", "sem_data"}: cargas entregues registradas agora
    e históricos que mudaram de dia."""
    novas, sem_data = [], 0
    for c in (Carga.objects.filter(ativa=True, apontamento__isnull=True)
              .exclude(complemento__ativo=True)):
        if not nf_entregue(c.notas):
            continue
        d = dia_de_emissao(c)
        if d is None:
            sem_data += 1
        else:
            novas.append((c, d))
    ajustar = []
    for a in Apontamento.objects.filter(origem=Apontamento.HISTORICO).select_related("carga"):
        d = dia_de_emissao(a.carga)
        if d is not None and (a.apontado_em is None or timezone.localtime(a.apontado_em).date() != d):
            ajustar.append((a, d))
    if not simular and (novas or ajustar):
        sistema = _usuario_sistema()
        with transaction.atomic():
            for c, d in novas:
                a = Apontamento.objects.create(
                    carga=c, talhao_sgf=c.talhao_sgf, talhao_apontado=c.talhao_sgf or "—",
                    situacao=Apontamento.CONFIRMADO, origem=Apontamento.HISTORICO, operador=sistema,
                    observacao=_observacao(d))
                Apontamento.objects.filter(pk=a.pk).update(apontado_em=_quando(d))
            for a, d in ajustar:
                a.apontado_em, a.observacao = _quando(d), _observacao(d)
                a.save()                              # avança o seq: o desktop recebe a data nova
    return {"novas": len(novas), "ajustadas": len(ajustar), "sem_data": sem_data}
