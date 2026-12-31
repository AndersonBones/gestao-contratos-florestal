from django.urls import path
from core.views.materiais import (
    entradas, entrada_detalhe, grupos_entrada,
    vendas, venda_detalhe,
    classes_custo, classe_custo_detalhe,
    contas_contabeis, conta_contabil_detalhe,
)
from core.permissoes_secao import secoes_urlpatterns

urlpatterns = [
    path("entrada",              entradas),
    path("entrada/<str:codigo>", entrada_detalhe),
    path("grupos-entrada",       grupos_entrada),
    path("venda",                vendas),
    path("venda/<str:codigo>",   venda_detalhe),
    path("classes-custo",              classes_custo),
    path("classes-custo/<int:codigo>", classe_custo_detalhe),
    path("contas-contabeis",              contas_contabeis),
    path("contas-contabeis/<str:codigo>", conta_contabil_detalhe),
]
# escrita_apenas: GET é lido por outras seções (Análises, Gestão, ZSD033N etc.)
urlpatterns = secoes_urlpatterns(urlpatterns, "cadastros", escrita_apenas=True)
