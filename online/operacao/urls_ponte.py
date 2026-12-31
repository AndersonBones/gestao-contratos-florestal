from django.urls import path

from . import ponte

urlpatterns = [
    path("retrato", ponte.receber_retrato),
    path("apontamentos", ponte.entregar_apontamentos),
    path("operacao", ponte.entregar_operacao),
    path("fazendas", ponte.entregar_fazendas),
    path("tickets", ponte.entregar_tickets),
    path("complementos", ponte.entregar_complementos),
]
