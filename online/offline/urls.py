from django.urls import path

from . import views

app_name = "campo"

urlpatterns = [
    path("", views.app, name="app"),
    path("dados/", views.dados, name="dados"),
    path("enviar/apontamento/", views.enviar_apontamento, name="enviar_apontamento"),
    path("enviar/ticket/", views.enviar_ticket, name="enviar_ticket"),
    path("ler-placa/", views.ler_placa, name="ler_placa"),
]
