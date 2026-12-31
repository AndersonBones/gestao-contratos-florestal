from django.urls import path
from core.views.romaneios import (
    zcp015_importar, zcp015_historico, zcp015_progresso, zcp015_volumes_por_pedido,
    zcp015_volumes_por_pedido_mes, zcp015_recebimento_diario,
    zcp015_volumes_por_contrato, zcp015_transportadoras_por_pedido, zcp015_notas_fiscais_por_pedido,
    zcp015_contagem_mes, zcp015_limpar,
    zsd033n_importar, zsd033n_historico, zsd033n_progresso,
    zsd033n_contagem_mes, zsd033n_limpar,
)
from core.views.export_recebimento_diario import exportar_recebimento_diario_xlsx, recebimento_diario_imagem
from core.permissoes_secao import secoes_urlpatterns

urlpatterns = [
    path("zcp015/importar",             zcp015_importar),
    path("zcp015/progresso",            zcp015_progresso),
    path("zcp015/historico",            zcp015_historico),
    path("zcp015/volumes-por-pedido",   zcp015_volumes_por_pedido),
    path("zcp015/volumes-por-pedido-mes", zcp015_volumes_por_pedido_mes),
    path("zcp015/recebimento-diario",   zcp015_recebimento_diario),
    path("zcp015/recebimento-diario/excel", exportar_recebimento_diario_xlsx),
    path("zcp015/recebimento-diario/imagem", recebimento_diario_imagem),   # PNG do 📷 Print
    path("zcp015/volumes-por-contrato", zcp015_volumes_por_contrato),
    path("zcp015/transportadoras-por-pedido", zcp015_transportadoras_por_pedido),
    path("zcp015/notas-fiscais-por-pedido", zcp015_notas_fiscais_por_pedido),
    path("zcp015/contagem-mes",         zcp015_contagem_mes),
    path("zcp015/limpar",               zcp015_limpar),
    path("zsd033n/importar",  zsd033n_importar),
    path("zsd033n/progresso", zsd033n_progresso),
    path("zsd033n/historico", zsd033n_historico),
    path("zsd033n/contagem-mes", zsd033n_contagem_mes),
    path("zsd033n/limpar",       zsd033n_limpar),
]
# escrita_apenas: leitura (histórico/progresso/volumes) é reusada por Gestão,
# Projeção de Compra e ZSD033N; escrita (importar/limpar) é exclusiva de Dados.
urlpatterns = secoes_urlpatterns(urlpatterns, "dados", escrita_apenas=True)
