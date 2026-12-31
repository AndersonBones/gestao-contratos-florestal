"""
Cria (ou reativa) um usuário da EQUIPE FS no Portal do Fornecedor.

    python manage.py criar_equipe nome.sobrenome@fs.agr.br "Nome Sobrenome"

A senha é pedida no terminal (não vai no histórico do shell). Nenhuma tela do
portal cria usuário da equipe: o portal fica na internet.
"""
import getpass

from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from contas.models import Perfil

User = get_user_model()


class Command(BaseCommand):
    help = "Cria ou reativa um usuário da equipe FS (login = e-mail)."

    def add_arguments(self, parser):
        parser.add_argument("email")
        parser.add_argument("nome")
        parser.add_argument("--senha", help="Só para automação/teste; sem ela, é pedida no terminal.")

    def handle(self, email, nome, senha=None, **_):
        email = email.strip().lower()
        u = User.objects.filter(username__iexact=email).first()
        p = getattr(u, "perfil", None) if u else None
        if p is not None and not p.equipe:
            raise CommandError("Este e-mail é usuário de um fornecedor.")
        if senha is None:
            senha = getpass.getpass("Senha: ")
            if senha != getpass.getpass("Repita: "):
                raise CommandError("As senhas não são iguais.")
        u = u or User(username=email, email=email)
        u.first_name, _, u.last_name = nome.strip().partition(" ")
        try:
            validate_password(senha, u)
        except ValidationError as e:
            raise CommandError(" ".join(e.messages))
        u.is_active = True
        u.set_password(senha)
        u.save()
        Perfil.objects.update_or_create(usuario=u, defaults={"papel": Perfil.EQUIPE, "fornecedor": None})
        self.stdout.write(self.style.SUCCESS(f"Equipe: {email}"))
