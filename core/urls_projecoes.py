from django.urls import path
from core.views.projecoes import lista, atualizar, bulk, salvar_campo, salvar_fechamento, fiscal_year, fiscal_year_multi, kob1_nao_projetados, recalcular_realizados, fechar_mes, reabrir_mes, projecao_futura_por_contrato, distribuir_saldo_projetado
from core.views.grade import listar as grade_listar, adicionar as grade_add, remover as grade_rem
from core.views.export_projecoes import exportar_excel
from core.permissoes_secao import secoes_urlpatterns

urlpatterns = [
    path("",                                lista),
    path("<int:pk>",                        atualizar),
    path("<int:pedido_filho_id>/bulk",      bulk),
    path("<int:pedido_filho_id>/salvar-campo", salvar_campo),
    path("<int:pedido_filho_id>/fechamento",   salvar_fechamento),   # linha "Projeção de fechamento"
    path("fy/<int:ano_base>",               fiscal_year),
    # Modo "Todas" da tela: N safras num round trip (ver fiscal_year_multi).
    path("fy-multi",                        fiscal_year_multi),
    path("volumes-futuros-por-contrato/<int:ano_base>", projecao_futura_por_contrato),
    path("export/fy/<str:ano_base>",        exportar_excel),
    path("kob1-nao-projetados",            kob1_nao_projetados),
    path("fechar-mes",                     fechar_mes),
    path("reabrir-mes",                    reabrir_mes),
    path("distribuir-saldo-projetado",     distribuir_saldo_projetado),
    path("grade",                          grade_listar),
    path("grade/adicionar",                grade_add),
    path("grade/<int:pedido_filho_id>",    grade_rem),
]

# recalcular-realizados: escrita liberada mesmo sem login (modo "somente
# leitura") — não é edição manual do usuário, só sobrescreve o volume
# projetado dos MESES PASSADOS com o que já foi realizado no SAP (KOB1); o
# próprio recalcular_realizados nunca toca no mês corrente nem em meses
# futuros, então não dá pra usar isso pra alterar projeção manualmente. Ver
# também @permission_classes([AllowAny]) na view — precisa dos dois pra
# passar (secao_view aqui + DRF lá).
urlpatterns_recalculo = [
    path("recalcular-realizados", recalcular_realizados),
]

urlpatterns = (
    secoes_urlpatterns(urlpatterns, "planejamento")
    + secoes_urlpatterns(urlpatterns_recalculo, "planejamento", nivel_minimo_escrita="VISUALIZACAO",
                          escrita_anonima_ok=True)
)
