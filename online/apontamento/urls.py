from django.urls import path

from . import views

app_name = "apontamento"
urlpatterns = [
    path("", views.cargas, name="cargas"),
    path("chave/", views.ler_chave, name="ler_chave"),
    path("fora-sgf/", views.nota_fora_sgf, name="fora_sgf"),
    path("carga/<int:id_sgf>/", views.apontar_carga, name="apontar"),
    path("carga/<int:id_sgf>/foto-placa/", views.foto_placa, name="foto_placa"),
    path("carga/<int:id_sgf>/complemento/", views.complemento, name="complemento"),
    path("foto/<int:pk>/", views.ver_foto, name="ver_foto"),
    path("meus/", views.meus, name="meus"),
    path("equipe/", views.equipe, name="equipe"),
    path("aprovacoes/", views.aprovacoes, name="aprovacoes"),
    path("aprovacoes/<int:pk>/decidir/", views.decidir_apontamento, name="decidir"),
    path("aprovacoes/regras/", views.regras_aprovacao, name="regras"),
    path("notificacoes/", views.notificacoes, name="notificacoes"),
]
