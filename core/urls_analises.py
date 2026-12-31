from django.urls import path
from core.views import analises as v

urlpatterns = [
    path("mes",                                  v.analise_mes),
    path("fy/<int:ano_base>",                    v.analise_fy),
    path("pedido/<int:pedido_filho_id>",                      v.analise_pedido),
    path("pedido/<int:pedido_filho_id>/top-lancamentos",     v.top_lancamentos_elemento),
    path("conversao-materiais",                  v.conversao_materiais),
    path("resumo-contratos",                     v.resumo_contratos),
    path("zcp015",                               v.analise_zcp015),
    path("zsd033n",                              v.analise_zsd033n),
    path("zsd033n-realizado",                    v.zsd033n_realizado),
    path("zsd033n-diario",                       v.zsd033n_diario),
    path("zsd033n-contratos",                    v.zsd033n_contratos),
    path("zcp015-pedidos",                       v.zcp015_pedidos_nao_cadastrados),
]
