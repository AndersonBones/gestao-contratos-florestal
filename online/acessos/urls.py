from django.urls import path

from . import views

app_name = "acessos"
urlpatterns = [
    path("", views.usuarios, name="usuarios"),
    path("novo/", views.usuario_form, name="novo"),
    path("<int:pk>/", views.usuario_form, name="editar"),
    path("<int:pk>/link/", views.link_acesso, name="link"),
]
