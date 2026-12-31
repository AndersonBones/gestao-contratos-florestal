from django.core.management.base import BaseCommand, CommandError

from core.services import ponte_online


class Command(BaseCommand):
    help = ("Ponte com a aplicação online: busca os apontamentos da fazenda e publica "
            "o retrato da Operação de Colheita (core/services/ponte_online.py).")

    def add_arguments(self, parser):
        parser.add_argument("acao", nargs="?", default="sincronizar",
                            choices=["sincronizar", "publicar", "buscar"])

    def handle(self, acao, **opts):
        try:
            if acao == "publicar":
                r = ponte_online.publicar()
                self.stdout.write(f"Retrato publicado: {r['cargas']} carga(s).")
            elif acao == "buscar":
                n = ponte_online.buscar_apontamentos()
                t = ponte_online.buscar_operacao()
                k = ponte_online.buscar_tickets()
                self.stdout.write(f"{n} apontamento(s) recebido(s); {t} talhão(ões) atualizado(s); "
                                  f"{k} ticket(s) de descarga.")
            else:
                r = ponte_online.sincronizar()
                self.stdout.write(f"{r['apontamentos_recebidos']} apontamento(s) recebido(s); "
                                  f"{r.get('tickets_recebidos', 0)} ticket(s) de descarga; "
                                  f"{r['talhoes_atualizados']} talhão(ões) com colhido/arrastado/estoque "
                                  f"atualizado(s); {r['cargas_publicadas']} carga(s) publicada(s).")
        except (ponte_online.PonteDesligada, ponte_online.FalhaPonte) as e:
            raise CommandError(str(e))
