from django.urls import path
from core.views.importacao import (
    importar_template, importar_contratos_sap,
    importar_clientes, importar_materiais,
)
from core.permissoes_secao import secoes_urlpatterns

urlpatterns = [
    path("template",      importar_template),
    path("contratos-sap", importar_contratos_sap),
    path("clientes",      importar_clientes),
    path("materiais",     importar_materiais),
]
# escrita_apenas: "template" é GET (download), o resto é POST — todos exclusivos de Cadastros
urlpatterns = secoes_urlpatterns(urlpatterns, "cadastros", escrita_apenas=True)
