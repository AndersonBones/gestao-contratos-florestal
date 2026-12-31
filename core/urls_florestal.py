from django.urls import path
from core.views.florestal import (jur_lista, jur_detalhe, jur_saldo, venda_lista, venda_detalhe, colheita,
                                  colheita_relatorio)
from core.permissoes_secao import secoes_urlpatterns

urlpatterns = [
    # Relatório "Operação de Colheita" (Relatórios) — só leitura.
    path("colheita",             colheita),
    path("colheita/relatorio",   colheita_relatorio),   # Excel completo de uma fazenda
    path("jur",                  jur_lista),
    path("jur/<int:pk>",         jur_detalhe),
    path("jur/<int:pk>/saldo",   jur_saldo),
    path("venda",                venda_lista),
    path("venda/<int:pk>",       venda_detalhe),
]
# escrita_apenas: GET é lido por outras seções (Gestão, ZSD033N etc.)
urlpatterns = secoes_urlpatterns(urlpatterns, "cadastros", escrita_apenas=True)
