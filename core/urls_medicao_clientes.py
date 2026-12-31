from django.urls import path
from core.views import medicao_clientes as v
from core.permissoes_secao import secoes_urlpatterns

urlpatterns = [
    path("importar",  v.importar),
    path("historico", v.historico),
    path("limpar",    v.limpar),
    path("dados",     v.dados),
]
urlpatterns = secoes_urlpatterns(urlpatterns, "dados")
