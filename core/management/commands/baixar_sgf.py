"""
Baixa o relatório de romaneios do SGF e importa (core/services/sgf_robo.py):

    python manage.py baixar_sgf                  baixa e importa
    python manage.py baixar_sgf --sem-importar   só baixa
    python manage.py baixar_sgf --visivel        mostra a janela do Edge

Na primeira vez (e quando a Microsoft pedir login de novo) a janela do Edge
abre para entrar com a conta da FS; depois roda sem janela. O arquivo fica em
Downloads\\SGF (ou --pasta). Importa no banco configurado: em produção, rode
com BIOMASSA_DB_PATH apontando para o banco da rede.
"""
import threading
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from core.services import sgf_robo


def _existe(caminho, segundos=20):
    """Path.exists() com limite de tempo: numa unidade de rede mapeada e
    desconectada (F: sem VPN) o Windows fica tentando reconectar e a
    checagem trava por muitos minutos em vez de responder "não"."""
    resultado = []
    t = threading.Thread(target=lambda: resultado.append(Path(caminho).exists()), daemon=True)
    t.start()
    t.join(segundos)
    return bool(resultado and resultado[0])


class Command(BaseCommand):
    help = "Baixa o relatório de romaneios do SGF (Inflor) e importa no app."

    def add_arguments(self, parser):
        parser.add_argument("--pasta", default=str(Path.home() / "Downloads" / "SGF"))
        parser.add_argument("--sem-importar", action="store_true")
        parser.add_argument("--visivel", action="store_true")

    def handle(self, pasta, sem_importar, visivel, **opts):
        try:
            arquivo = sgf_robo.baixar(pasta, visivel=visivel, log=lambda t: self.stdout.write(t))
        except sgf_robo.FalhaRobo as e:
            raise CommandError(str(e))
        self.stdout.write(f"Baixado: {arquivo}")
        # Um arquivo de ~5 MB por dia: guarda só os dos últimos 15 dias.
        import time as _t
        for velho in Path(pasta).glob("SGF_*.xls*"):
            try:
                if velho != Path(arquivo) and _t.time() - velho.stat().st_mtime > 15 * 86400:
                    velho.unlink()
            except OSError:
                pass
        if sem_importar:
            return
        # Banco da rede fora do ar (F: sem VPN/desconectado): fica só o
        # download — o próximo, que também traz os últimos 30 dias, importa.
        from django.conf import settings
        from django.db.utils import OperationalError
        banco = str(settings.DATABASES["default"]["NAME"])
        if not _existe(banco):
            self.stdout.write(f"Banco indisponível ({banco}): baixado, mas NÃO importado. "
                              "Importa na próxima execução.")
            return
        self.stdout.write(f"Importando em {banco}…")
        from core.views.sgf import ErroImportacao, importar_planilha
        try:
            r = importar_planilha(str(arquivo), Path(arquivo).name)
        except ErroImportacao as e:
            raise CommandError(f"Baixou, mas não importou: {e}")
        except OperationalError as e:
            self.stdout.write(f"Banco indisponível ({e}): baixado, mas NÃO importado. "
                              "Importa na próxima execução.")
            return
        self.stdout.write(f"Importado: {r['total_lidas']} linhas · {r['inseridas']} novas · "
                          f"{r['atualizadas']} atualizadas · {r['sem_alteracao']} sem alteração · "
                          f"{r['duracao_segundos']} s")
        for a in r.get("avisos") or []:
            self.stdout.write(f"  aviso: {a}")
