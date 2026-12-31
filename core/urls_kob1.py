from django.urls import path
from core.views import kob1 as v
from core.permissoes_secao import secoes_urlpatterns

urlpatterns = [
    path("importar",              v.importar),
    path("historico",             v.historico),
    path("limpar",                v.limpar),
    path("previa-ordens",         v.previa_ordens),
    path("classes-nao-mapeadas",  v.classes_nao_mapeadas),
    path("ordens-nao-cadastradas",v.ordens_nao_cadastradas),
    path("valores-negativos",     v.valores_negativos),
    path("dados",                 v.dados),
]
urlpatterns = secoes_urlpatterns(urlpatterns, "dados")
