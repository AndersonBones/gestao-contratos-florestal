"""
Link de acesso: convite de primeiro acesso e nova senha.

O usuário criado sem senha (senha inutilizável) recebe um link para criar a
dele; quem esqueceu recebe um link para criar outra. É o mesmo link do Django
(uid + token): vale por PASSWORD_RESET_TIMEOUT, uma vez só (a troca de senha
muda o token) e cai também se o usuário entrar de novo antes de usar.

Entrega: por e-mail quando o servidor tem SMTP (settings.EMAIL_ATIVO) e o
usuário tem e-mail; em qualquer caso o administrador vê o link em Acessos
para copiar ou mandar pelo WhatsApp (o telefone do cadastro).
"""
import logging
import re
from urllib.parse import quote

from django.conf import settings
from django.contrib.auth.tokens import default_token_generator
from django.core.mail import send_mail
from django.urls import reverse
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

log = logging.getLogger(__name__)


def validade_dias():
    return max(1, settings.PASSWORD_RESET_TIMEOUT // 86400)


def primeiro_acesso(user):
    """Ainda não criou a senha (convite pendente)."""
    return not user.has_usable_password()


def gerar_link(request, user):
    uid = urlsafe_base64_encode(force_bytes(user.pk))
    token = default_token_generator.make_token(user)
    return request.build_absolute_uri(reverse("senha_definir", args=[uid, token]))


def texto(user, link):
    """(assunto, corpo) — o mesmo texto vai no e-mail e no WhatsApp."""
    nome = user.first_name or user.username
    dias = validade_dias()
    if primeiro_acesso(user):
        assunto = "Portal de Campo: crie sua senha"
        corpo = (f"Olá, {nome}!\n\n"
                 f"Seu acesso ao Portal de Campo da FS foi criado. Login: {user.username}\n\n"
                 f"Para criar a sua senha, abra o link abaixo:\n{link}\n\n"
                 f"O link vale por {dias} dia(s) e só pode ser usado uma vez.")
    else:
        assunto = "Portal de Campo: nova senha"
        corpo = (f"Olá, {nome}!\n\n"
                 f"Para criar uma nova senha no Portal de Campo (login: {user.username}), "
                 f"abra o link abaixo:\n{link}\n\n"
                 f"O link vale por {dias} dia(s) e só pode ser usado uma vez. "
                 f"Se você não pediu, ignore esta mensagem: a senha atual continua valendo.")
    return assunto, corpo


def enviar_email(user, link):
    """(enviado, motivo). Nunca levanta: sem e-mail o link segue na tela."""
    if not settings.EMAIL_ATIVO:
        return False, "O envio de e-mail não está configurado no servidor."
    if not user.email:
        return False, "O usuário não tem e-mail no cadastro."
    assunto, corpo = texto(user, link)
    try:
        send_mail(assunto, corpo, None, [user.email])
    except Exception as e:      # SMTP fora, senha do SMTP errada etc.
        log.warning("Falha ao enviar o link de acesso de %s: %s", user.username, e)
        return False, f"Falha ao enviar o e-mail ({e.__class__.__name__})."
    return True, ""


def numero_whatsapp(telefone):
    """Só dígitos, com o 55 do Brasil; None se não parece celular."""
    d = re.sub(r"\D", "", telefone or "")
    if len(d) in (10, 11):
        d = "55" + d
    return d if len(d) in (12, 13) and d.startswith("55") else None


def link_whatsapp(user, link, telefone):
    numero = numero_whatsapp(telefone)
    if not numero:
        return None
    _assunto, corpo = texto(user, link)
    return f"https://wa.me/{numero}?text={quote(corpo)}"
