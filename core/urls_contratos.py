from django.urls import path
from core.views.contratos import lista, detalhe, exportar_xlsx, bonus_calculado, bonus_calculado_por_mes
from core.views.export_gestao_contratos import (
    exportar_faturamento_xlsx, exportar_bonificacao_xlsx,
    exportar_bonificacao_pdf,
)
from core.views.relatorio_fornecedor import (
    bloco as rf_bloco, bloco_bonificacao as rf_bloco_bonif, totais as rf_totais, totais_bonificacao as rf_totais_bonif, previa as rf_previa,
    exportar as rf_exportar,
    enviar_email as rf_email, enviar_whatsapp as rf_whatsapp,
    confirmar_envio as rf_confirmar,
    previa_bonificacao as rf_previa_bonif,
    previa_financeiro as rf_previa_fin,
    aquecer as rf_aquecer,
    enviar_email_bonificacao as rf_email_bonif,
    exportar_bonificacao as rf_exportar_bonif,
)
from core.views import fechamento_bonificacao as fb
from core.views import portal_fornecedor as pf
from core.permissoes_secao import secoes_urlpatterns

urlpatterns = [
    path("",                lista),
    path("exportar-xlsx",   exportar_xlsx),
    path("exportar-faturamento-xlsx",  exportar_faturamento_xlsx),
    path("exportar-bonificacao-xlsx",  exportar_bonificacao_xlsx),
    path("exportar-bonificacao-pdf",   exportar_bonificacao_pdf),
    # Antes de "<int:pk>": senao o path generico captura "relatorio-fornecedor"
    # como se fosse um id de contrato.
    path("relatorio-fornecedor/totais",            rf_totais),
    path("relatorio-fornecedor/aquecer",           rf_aquecer),
    path("relatorio-fornecedor/totais-bonificacao", rf_totais_bonif),
    path("relatorio-fornecedor/<int:pk>/bloco",    rf_bloco),
    path("relatorio-fornecedor/<int:pk>/bloco-bonificacao", rf_bloco_bonif),
    path("relatorio-fornecedor/<int:pk>/previa",   rf_previa),
    path("relatorio-fornecedor/<int:pk>/previa-financeiro", rf_previa_fin),
    path("relatorio-fornecedor/<int:pk>/exportar", rf_exportar),
    path("relatorio-fornecedor/<int:pk>/exportar-bonificacao", rf_exportar_bonif),
    path("relatorio-fornecedor/<int:pk>/email",    rf_email),
    path("relatorio-fornecedor/<int:pk>/previa-bonificacao", rf_previa_bonif),
    path("relatorio-fornecedor/<int:pk>/email-bonificacao",  rf_email_bonif),
    path("relatorio-fornecedor/<int:pk>/whatsapp", rf_whatsapp),
    path("relatorio-fornecedor/envios/<int:pk>",   rf_confirmar),
    # Portal do Fornecedor (portal_fornecedor/): publicar o mês e a situação lá.
    path("relatorio-fornecedor/<int:pk>/publicar-portal", pf.publicar),
    path("relatorio-fornecedor/<int:pk>/convite-portal",  pf.convidar),
    path("portal-fornecedor/situacao",                    pf.situacao),
    path("portal-fornecedor/abrir",                       pf.abrir),
    # Fechamento de bonificação (aba Bonificação) — ver
    # core/services/fechamento_bonificacao.py.
    path("bonificacao-fechamentos",                          fb.lista),
    path("bonificacao-fechamentos/previa",                   fb.previa),
    path("bonificacao-fechamentos/sugerir",                  fb.sugerir),
    path("bonificacao-fechamentos/<int:pk>",                 fb.detalhe),
    path("bonificacao-fechamentos/<int:pk>/cancelar",        fb.cancelar),
    path("bonificacao-fechamentos/<int:pk>/reabrir",         fb.reabrir),
    path("bonificacao-fechamentos/pedidos/<int:pk>/candidatas",  fb.candidatas),
    path("bonificacao-fechamentos/pedidos/<int:pk>/vincular",    fb.vincular),
    path("bonificacao-fechamentos/pedidos/<int:pk>/desvincular", fb.desvincular),
    path("bonus-calculado", bonus_calculado),
    path("bonus-calculado-por-mes", bonus_calculado_por_mes),
    path("<int:pk>",        detalhe),
]
# escrita_apenas: GET é lido por outras seções (Gestão, Custos Mensais, Tabela de Frete etc.)
urlpatterns = secoes_urlpatterns(urlpatterns, "cadastros", escrita_apenas=True)
