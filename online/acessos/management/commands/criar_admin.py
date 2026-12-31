import getpass

from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from acessos.models import Perfil


class Command(BaseCommand):
    help = "Cria (ou promove) o primeiro administrador da aplicação online."

    def add_arguments(self, parser):
        parser.add_argument("login")
        parser.add_argument("--nome", default="")
        parser.add_argument("--senha", default=None,
                            help="Sem ela, a senha é pedida no terminal.")

    def handle(self, login, nome, senha, **opts):
        User = get_user_model()
        senha = senha or getpass.getpass("Senha: ")
        u = User.objects.filter(username=login.lower()).first() or User(username=login.lower())
        try:
            validate_password(senha, u)
        except ValidationError as e:
            raise CommandError(" ".join(e.messages))
        u.first_name = nome or u.first_name
        u.is_active = True
        u.set_password(senha)
        u.save()
        Perfil.objects.update_or_create(usuario=u, defaults={
            "papel": Perfil.ADMINISTRADOR, "todas_fazendas": True})
        self.stdout.write(f"Administrador {u.username} pronto.")
