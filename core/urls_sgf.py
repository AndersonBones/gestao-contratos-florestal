from django.urls import path
from core.views import sgf as v
from core.permissoes_secao import secoes_urlpatterns

urlpatterns = [
    path("importar",  v.importar),
    path("historico", v.historico),
    path("limpar",    v.limpar),
    path("limpar-previa", v.limpar_previa),
    path("dados",     v.dados),
    path("analise",   v.analise),
]
urlpatterns = secoes_urlpatterns(urlpatterns, "dados")
