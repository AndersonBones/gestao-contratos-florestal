from django.urls import path
from core.views import zmm172 as v
from core.permissoes_secao import secoes_urlpatterns

urlpatterns = [
    path("importar",    v.importar),
    path("historico",   v.historico),
    path("limpar",      v.limpar),
    path("dados",       v.dados),
    path("pendentes",   v.pendentes),
    path("divergencias", v.divergencias),
]
urlpatterns = secoes_urlpatterns(urlpatterns, "dados")

# Criam e alteram CONTRATOS, fornecedores e pedidos: edição em Cadastros, não
# só em Dados (quem só importa as bases não ganha, por aqui, o poder de mexer
# no cadastro de contratos).
urlpatterns += secoes_urlpatterns([
    path("cadastrar",            v.cadastrar),
    path("vincular-ordens",      v.vincular_ordens),
    path("divergencias/aplicar", v.aplicar_divergencias),
], "cadastros")
