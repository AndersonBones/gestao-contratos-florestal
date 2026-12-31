from django.urls import path
from core.views import fbl1n as v
from core.permissoes_secao import secoes_urlpatterns

urlpatterns = [
    path("importar",  v.importar),
    path("historico", v.historico),
    path("limpar",    v.limpar),
    path("dados",     v.dados),
    # Relatório Financeiro (aba de Gestão de Contratos) — leitura dos
    # mesmos dados, agrupada por fornecedor.
    path("financeiro",                v.financeiro),
    path("financeiro/<int:conta>",    v.financeiro_notas),
    path("financeiro/<int:conta>/previa",   v.financeiro_previa),
    path("financeiro/<int:conta>/exportar", v.financeiro_exportar),
    path("financeiro/<int:conta>/email",    v.financeiro_email),
]
urlpatterns = secoes_urlpatterns(urlpatterns, "dados")
