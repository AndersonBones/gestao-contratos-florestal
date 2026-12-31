from django.urls import path

from . import views

app_name = "descarga"
urlpatterns = [
    path("", views.lista, name="lista"),
    path("carga/<int:id_sgf>/nf/<str:nota>/", views.lancar_ticket, name="lancar"),
    path("carga/<int:id_sgf>/nf/<str:nota>/ler/", views.ler_ticket_foto, name="ler_ticket"),
    path("foto/<int:pk>/", views.ver_foto, name="ver_foto"),
]
