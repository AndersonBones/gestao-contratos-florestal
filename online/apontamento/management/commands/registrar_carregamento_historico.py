"""
Registra como apontadas as cargas com a nota já entregue, no dia de emissão
da nota, e passa para esse dia os históricos gravados com outra data — ver
apontamento/historico.py (a mesma regra roda sozinha a cada retrato).

    python manage.py registrar_carregamento_historico [--simular]
"""
from django.core.management.base import BaseCommand

from apontamento.historico import registrar


class Command(BaseCommand):
    help = "Registra como apontadas (histórico, no dia de emissão da NF) as cargas com a nota já entregue."

    def add_arguments(self, parser):
        parser.add_argument("--simular", action="store_true", help="Só mostra o que faria.")

    def handle(self, simular=False, **opts):
        r = registrar(simular=simular)
        w = self.stdout.write
        w(("SIMULAÇÃO — nada foi gravado.\n" if simular else "")
          + f"{r['novas']} carga(s) com a nota entregue e sem apontamento "
          + ("serão registradas" if simular else "registradas") + " como apontadas no dia de emissão da NF; "
          + f"{r['ajustadas']} registro(s) histórico(s) " + ("mudarão" if simular else "mudaram")
          + " para o dia de emissão.")
        if r["sem_data"]:
            w(f"{r['sem_data']} carga(s) sem data da nota nem do carregamento ficaram de fora.")
        if not simular and (r["novas"] or r["ajustadas"]):
            w("Rode a ponte no desktop para elas chegarem lá.")
