from django.urls import path
from core.views.pedidos import lista, detalhe, adicionar_ordem, remover_ordem
from core.permissoes_secao import secoes_urlpatterns

urlpatterns = [
    path("",                          lista),
    path("<int:pk>",                  detalhe),
    path("<int:pk>/ordens",           adicionar_ordem),
    path("<int:pk>/ordens/<int:ordem_id>", remover_ordem),
]
urlpatterns = secoes_urlpatterns(urlpatterns, "cadastros")
