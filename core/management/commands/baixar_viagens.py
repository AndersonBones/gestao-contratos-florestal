"""
Baixa as viagens do LogBio e importa (core/services/viagens_robo.py):

    python manage.py baixar_viagens                  baixa e importa
    python manage.py baixar_viagens --sem-importar   só baixa
    python manage.py baixar_viagens --visivel        mostra a janela do Edge

Na primeira vez (e quando a sessão do LogBio expirar) a janela do Edge abre
para entrar; depois roda sem janela. Os arquivos ficam em Downloads\\LogBio
(ou --pasta). Importa no banco configurado. Na suíte de atualização, a etapa
"LogBio (viagens)" faz o mesmo.
"""
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from core.services import viagens, viagens_robo


class Command(BaseCommand):
    help = "Baixa as viagens do LogBio (status e horários) e importa no app."

    def add_arguments(self, parser):
        parser.add_argument("--pasta", default=str(Path.home() / "Downloads" / "LogBio"))
        parser.add_argument("--sem-importar", action="store_true")
        parser.add_argument("--visivel", action="store_true")

    def handle(self, pasta, sem_importar, visivel, **opts):
        try:
            arquivos, marcos, veiculos = viagens_robo.baixar(pasta, visivel=visivel, log=lambda t: self.stdout.write(t))
        except viagens_robo.FalhaRobo as e:
            raise CommandError(str(e))
        self.stdout.write(f"Baixado: {len(arquivos)} CSV, {len(marcos)} registro(s) de horários e "
                          f"{len(veiculos)} veículo(s)")
        if sem_importar:
            return
        try:
            r = viagens.importar(arquivos, marcos, veiculos)
        except viagens.ErroViagens as e:
            raise CommandError(f"Baixou, mas não importou: {e}")
        self.stdout.write(f"Importado: {r['total_lidas']} viagens · {r['inseridas']} novas · "
                          f"{r['atualizadas']} atualizadas")
