from django.urls import path

from . import ponte

urlpatterns = [
    path("fornecedores", ponte.fornecedores),
    path("publicar", ponte.publicar),
    path("situacao", ponte.situacao),
    path("assinatura/<int:pk>", ponte.assinatura),
    path("convite", ponte.convite),
    path("usuarios", ponte.usuarios),
]
