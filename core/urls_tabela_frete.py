from django.urls import path
from core.views.tabela_frete import lista, detalhe, zles018_previa, zles018_importar
from core.permissoes_secao import secoes_urlpatterns

urlpatterns = [
    path("",          lista),
    path("<int:pk>",  detalhe),
    path("zles018/previa",   zles018_previa),
    path("zles018/importar", zles018_importar),
]
# OR: editado tanto pela tela Cadastros (Tabela de Frete) quanto por
# Planejamento (Projeção de Compra) — quem tem EDICAO em qualquer uma passa.
# escrita_apenas: GET é lido por outras seções (Gestão etc.)
urlpatterns = secoes_urlpatterns(urlpatterns, "cadastros", "planejamento", escrita_apenas=True)
