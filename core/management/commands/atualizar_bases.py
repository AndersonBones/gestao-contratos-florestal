"""
Suíte de atualização das bases (core/services/suite_bases.py):

    python manage.py atualizar_bases                    todas as bases, agora
    python manage.py atualizar_bases --etapas SGF,ZCP015
    python manage.py atualizar_bases --vigiar           a vigia (em dev; na máquina da suíte é o app)
    python manage.py atualizar_bases --desinstalar-tarefa

Instalar a vigia numa máquina é pelo app da suíte (suite_app/, SuiteBiomassa.exe,
13/12/2026): ele cria a tarefa "Biomassa - Atualizar bases", que pega os pedidos
do painel de qualquer PC e roda os horários agendados.
"""
from django.core.management.base import BaseCommand, CommandError

from core.services import suite_bases as suite


class Command(BaseCommand):
    help = "Atualiza SGF, ZSD033N e ZCP015 (baixa/exporta e importa no app)."

    def add_arguments(self, parser):
        parser.add_argument("--etapas", default="", help="SGF,ZSD033N,ZCP015 (padrão: todas)")
        parser.add_argument("--origem", default="manual (comando)", help="Como aparece no histórico")
        parser.add_argument("--vigiar", action="store_true",
                            help="Fica no ar pegando os pedidos do painel e os horários agendados")
        parser.add_argument("--desinstalar-tarefa", action="store_true",
                            help="Tira a vigia desta máquina (para passar a suíte para outra)")

    def handle(self, etapas, origem, vigiar, desinstalar_tarefa, **opts):
        try:
            if desinstalar_tarefa:
                suite.desinstalar_tarefa()
                self.stdout.write("Tarefa removida; a vigia desta máquina para em alguns segundos.")
                return
            if vigiar:
                suite.vigiar(log=self.stdout.write)
                return
            lista = [e.strip().upper() for e in etapas.split(",") if e.strip()] or None
            execucao = suite.executar(lista, origem, log=self.stdout.write)
        except suite.FalhaSuite as e:
            raise CommandError(str(e))
        if execucao["situacao"] == "erro":
            raise CommandError("Alguma base não foi atualizada: veja o registro acima.")
