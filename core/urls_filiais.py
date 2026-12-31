from django.urls import path
from core.views.filiais import lista, detalhe
from core.permissoes_secao import secoes_urlpatterns

urlpatterns = [
    path("",          lista),
    path("<str:codigo>", detalhe),
]
# escrita_apenas: GET é lido por outras seções (Gestão, Projeção de Compra etc.)
urlpatterns = secoes_urlpatterns(urlpatterns, "cadastros", escrita_apenas=True)
