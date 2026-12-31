from django.urls import path

from core.permissoes_secao import secoes_urlpatterns
from core.views import suite_bases as v

# Painel "Atualização das bases" (Base de Dados): ver pede a seção Dados;
# executar, configurar e mudar o agendamento pedem escrita nela.
urlpatterns = [
    path("",             v.painel),
    path("acompanhar",   v.acompanhar),
    path("status",       v.status),
    path("executar",     v.executar),
    path("configurar",   v.configurar),
    path("agendamento",  v.agendamento),
]
urlpatterns = secoes_urlpatterns(urlpatterns, "dados")
