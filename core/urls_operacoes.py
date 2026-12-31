from django.urls import path

from core.views import operacoes as v

# Fila de gravação: qualquer usuário logado acompanha as operações que mandou
# rodar e vê quando cada base foi atualizada (só leitura).
urlpatterns = [
    path("",          v.lista),
    path("bases",     v.bases),
    path("<str:op_id>", v.detalhe),
]
