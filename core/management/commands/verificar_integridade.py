from django.core.management.base import BaseCommand
from django.db import connections

from core.db_router import alias_escrita


class Command(BaseCommand):
    help = (
        "Roda PRAGMA integrity_check no banco SQLite configurado (BIOMASSA_DB_PATH) "
        "e reporta o resultado. Detecção precoce de corrupção — relevante porque o "
        "banco é compartilhado por várias instalações via rede (ver análise de "
        "viabilidade multi-PC), cenário em que o SQLite não garante 100% de "
        "segurança mesmo com as travas de aplicação já em uso. Pensado para rodar "
        "periodicamente (ex. Task Scheduler, junto do scripts/backup_db.ps1)."
    )

    def handle(self, *args, **options):
        # O arquivo de REDE (fonte da verdade) — "default" no app instalado é a
        # cópia local, refeita a cada sincronização.
        with connections[alias_escrita()].cursor() as cursor:
            cursor.execute("PRAGMA integrity_check;")
            linhas = [row[0] for row in cursor.fetchall()]

        if linhas == ["ok"]:
            self.stdout.write(self.style.SUCCESS("Banco íntegro (PRAGMA integrity_check: ok)."))
            return

        self.stdout.write(self.style.ERROR(
            f"PRAGMA integrity_check encontrou {len(linhas)} problema(s):"
        ))
        for linha in linhas:
            self.stdout.write(self.style.ERROR(f"  - {linha}"))
        self.stdout.write(self.style.WARNING(
            "Restaure a partir do backup mais recente (scripts/backup_db.ps1) "
            "e investigue a causa (queda de rede durante escrita, etc.) antes "
            "de voltar a usar este arquivo."
        ))
