from django.urls import path

from core.views.florestal import (abrir_portal, carregamento, descarga_clientes, endereco_online,
                                  ponte_sincronizar)

# Relatório "Carregamento" (Relatórios) e o botão que sincroniza com a
# aplicação online — fora do controle por seção, como a Operação de Colheita.
urlpatterns = [
    path("",                      carregamento),
    path("sincronizar-online",    ponte_sincronizar),
    path("endereco-online",       endereco_online),
    path("abrir-portal",          abrir_portal),
    path("descarga-clientes",     descarga_clientes),
]
