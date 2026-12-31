from django.urls import path
from core.views.contratos_troca import lista, detalhe
from core.permissoes_secao import secoes_urlpatterns

urlpatterns = [
    path('', lista),
    path('<int:pk>', detalhe),
]
# escrita_apenas: GET é lido por outras seções (Gestão etc.)
urlpatterns = secoes_urlpatterns(urlpatterns, "cadastros", escrita_apenas=True)
