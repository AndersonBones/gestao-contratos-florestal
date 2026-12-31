from django.urls import path
from core.views.custos_mensais import lista, detalhe
from core.permissoes_secao import secoes_urlpatterns

urlpatterns = [
    path("",          lista),
    path("<int:pk>",  detalhe),
]
urlpatterns = secoes_urlpatterns(urlpatterns, "cadastros")
