from django.urls import path
from core.views.contratos_venda import lista, detalhe, pendentes_zsd033n, cadastrar_zsd033n
from core.permissoes_secao import secoes_urlpatterns

urlpatterns = [
    path("",          lista),
    path("<int:pk>",  detalhe),
    # Cadastro rápido pela ZSD033N: GET aberto como o resto (a tela é da
    # seção Dados); gravar exige edição em Cadastros, como o da ZMM172.
    path("pendentes-zsd033n", pendentes_zsd033n),
    path("cadastrar-zsd033n", cadastrar_zsd033n),
]
# escrita_apenas: GET é lido por outras seções (Gestão, Cronograma de Venda, ZSD033N etc.)
urlpatterns = secoes_urlpatterns(urlpatterns, "cadastros", escrita_apenas=True)
