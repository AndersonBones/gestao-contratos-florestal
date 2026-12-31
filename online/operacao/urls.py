from django.urls import path

from . import views

app_name = "operacao"
urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("carregamento/", views.carregamento, name="carregamento"),
    path("notas-pendentes/", views.notas_pendentes, name="notas_pendentes"),
    path("mapa/", views.mapa, name="mapa"),
    path("talhao/<int:jur_id>/<str:talhao>/", views.editar_talhao, name="editar_talhao"),
    path("talhao/<int:jur_id>/<str:talhao>/cargas/", views.cargas_do_talhao, name="cargas_talhao"),
    path("fazenda/<int:jur_id>/", views.editar_fazenda, name="editar_fazenda"),
    path("fazenda/<int:jur_id>/talhao-novo/", views.criar_talhao, name="criar_talhao"),
]
