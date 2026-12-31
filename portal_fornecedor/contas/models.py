"""
Quem entra no Portal do Fornecedor.

- EQUIPE: gente da FS (originação). Vê todos os fornecedores, o painel do mês,
  analisa assinatura que não passou sozinha, responde contestação e gera os
  convites. Criada só pela linha de comando (manage.py criar_equipe) — nenhuma
  tela do portal cria usuário da equipe, porque o portal fica na internet.
- FORNECEDOR: usuário EXTERNO, de UM fornecedor (BP). Vê só os documentos
  desse fornecedor. Entra por convite: o link (uma vez só, com validade) leva
  à tela em que ele cria a própria senha — a FS nunca escolhe nem vê a senha.

O login é o e-mail.
"""
import hashlib
import secrets
from datetime import timedelta

from django.conf import settings
from django.db import models
from django.utils import timezone


def hash_token(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class Perfil(models.Model):
    EQUIPE, FORNECEDOR = "EQUIPE", "FORNECEDOR"
    PAPEIS = [(EQUIPE, "Equipe FS"), (FORNECEDOR, "Fornecedor")]

    usuario = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                                   related_name="perfil")
    papel = models.CharField(max_length=12, choices=PAPEIS, default=FORNECEDOR)
    fornecedor = models.ForeignKey("relatorios.Fornecedor", null=True, blank=True,
                                   on_delete=models.PROTECT, related_name="usuarios")
    telefone = models.CharField(max_length=30, blank=True, default="")

    def __str__(self):
        return f"{self.usuario.get_full_name() or self.usuario.username} ({self.get_papel_display()})"

    @property
    def equipe(self):
        return self.papel == self.EQUIPE


class Convite(models.Model):
    """Link de primeiro acesso (ou de nova senha) de um usuário do fornecedor.

    Só o HASH do token fica no banco: quem lê o banco não consegue montar o
    link. Usado uma vez; vencido ou usado, a equipe gera outro."""
    token_hash = models.CharField(max_length=64, unique=True)
    fornecedor = models.ForeignKey("relatorios.Fornecedor", on_delete=models.CASCADE,
                                   related_name="convites")
    nome = models.CharField(max_length=150)
    email = models.EmailField()
    criado_em = models.DateTimeField(auto_now_add=True)
    criado_por = models.CharField(max_length=150, blank=True, default="")
    expira_em = models.DateTimeField()
    usado_em = models.DateTimeField(null=True, blank=True)
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                on_delete=models.SET_NULL, related_name="+")
    # E-mail do convite mandado pelo próprio portal (contas/envio.py).
    enviado_em = models.DateTimeField(null=True, blank=True)
    erro_envio = models.CharField(max_length=300, blank=True, default="")

    class Meta:
        ordering = ["-criado_em"]

    def __str__(self):
        return f"{self.email} ({self.fornecedor})"

    @classmethod
    def criar(cls, fornecedor, nome, email, criado_por=""):
        """(convite, token). O token só existe aqui: vai no link e some."""
        token = secrets.token_urlsafe(32)
        dias = getattr(settings, "CONVITE_VALIDADE_DIAS", 7)
        c = cls.objects.create(
            token_hash=hash_token(token), fornecedor=fornecedor, nome=nome.strip(),
            email=email.strip().lower(), criado_por=criado_por,
            expira_em=timezone.now() + timedelta(days=dias))
        return c, token

    @classmethod
    def pelo_token(cls, token):
        return cls.objects.select_related("fornecedor").filter(
            token_hash=hash_token(token or "")).first()

    @property
    def valido(self):
        return self.usado_em is None and self.expira_em > timezone.now()


class TentativaLogin(models.Model):
    """Senha errada no login, por chave ("u:<login>" ou "ip:<endereço>").
    Igual ao Portal de Campo: fica no banco para valer em todos os processos
    e sobreviver a reinício."""
    chave = models.CharField(max_length=200, unique=True)
    falhas = models.PositiveIntegerField(default=0)
    primeira_em = models.DateTimeField()
    bloqueado_ate = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"{self.chave}: {self.falhas}"
