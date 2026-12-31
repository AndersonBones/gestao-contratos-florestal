from django.urls import path
from core.views.fornecedores import lista, detalhe, importar_planilha, nomes_sgf, exportar
from core.permissoes_secao import secoes_urlpatterns

urlpatterns = [
    path("",                  lista),
    path("importar-planilha", importar_planilha),
    path("nomes-sgf",         nomes_sgf),
    path("exportar",          exportar),
    path("<int:pk>",          detalhe),
]
# escrita_apenas: GET é lido por outras seções (Gestão, Florestal etc.)
urlpatterns = secoes_urlpatterns(urlpatterns, "cadastros", escrita_apenas=True)
