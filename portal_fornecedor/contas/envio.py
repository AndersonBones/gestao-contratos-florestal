"""
E-mail do convite: o portal manda o link de acesso direto para a pessoa do
fornecedor (pedido do usuário em 01/12/2026: não copiar o link e mandar à mão).

O link só existe na memória: vai no corpo do e-mail e não fica no banco
(o convite guarda só o hash do token). Falhou o envio, quem convidou vê o
erro e o link na tela, para não perder o convite.
"""
import logging

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string
from django.utils import timezone

log = logging.getLogger("relatorios")


def envio_ligado():
    return bool(getattr(settings, "ENVIA_EMAIL", False))


def enviar_convite(convite, link):
    """Manda o e-mail do convite. True se saiu; False grava o erro no convite."""
    if not envio_ligado():
        convite.erro_envio = "Envio de e-mail não configurado no servidor."
        convite.save(update_fields=["erro_envio"])
        return False
    ctx = {"nome": convite.nome, "fornecedor": convite.fornecedor.nome, "link": link,
           "dias": settings.CONVITE_VALIDADE_DIAS, "email": convite.email}
    msg = EmailMultiAlternatives(
        subject=f"Acesso ao Portal do Fornecedor FS - {convite.fornecedor.nome}",
        body=render_to_string("contas/email_convite.txt", ctx),
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[convite.email],
        reply_to=list(getattr(settings, "EMAIL_RESPONDER", []) or []) or None)
    msg.attach_alternative(render_to_string("contas/email_convite.html", ctx), "text/html")
    try:
        msg.send(fail_silently=False)
    except Exception as e:  # noqa: BLE001 — SMTP recusou, sem rede, senha errada...
        log.warning("Convite %s para %s: e-mail não saiu: %s", convite.pk, convite.email, e)
        convite.erro_envio = (f"{type(e).__name__}: {e}")[:300]
        convite.save(update_fields=["erro_envio"])
        return False
    convite.enviado_em, convite.erro_envio = timezone.now(), ""
    convite.save(update_fields=["enviado_em", "erro_envio"])
    log.info("Convite %s enviado para %s", convite.pk, convite.email)
    return True
