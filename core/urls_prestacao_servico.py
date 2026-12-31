from django.urls import path
from core.views.prestacao_servico import lista, detalhe, adicionar_alvo, remover_alvo
from core.permissoes_secao import secoes_urlpatterns

urlpatterns = [
    path("",                             lista),
    path("<int:pk>",                     detalhe),
    path("<int:pk>/alvos",               adicionar_alvo),
    path("<int:pk>/alvos/<int:alvo_id>", remover_alvo),
]
urlpatterns = secoes_urlpatterns(urlpatterns, "cadastros")
