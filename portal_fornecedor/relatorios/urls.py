from django.urls import path

from . import views

app_name = "relatorios"
urlpatterns = [
    path("", views.meus, name="meus"),
    path("<int:pk>/", views.documento, name="documento"),
    path("<int:pk>/pdf/", views.arquivo, name="arquivo"),
    path("<int:pk>/assinar/", views.enviar_assinado, name="enviar_assinado"),
    # "Assinar aqui" com o certificado A1 (relatorios/assinatura_web.py)
    path("<int:pk>/assinar/preparar/", views.assinar_preparar, name="assinar_preparar"),
    path("<int:pk>/assinar/concluir/", views.assinar_concluir, name="assinar_concluir"),
    path("<int:pk>/contestar/", views.contestar, name="contestar"),
    path("assinatura/<int:pk>/pdf/", views.arquivo_assinado, name="arquivo_assinado"),
    # equipe
    path("painel/", views.painel, name="painel"),
    path("analise/", views.analise, name="analise"),
    path("analise/<int:pk>/decidir/", views.decidir, name="decidir"),
    path("contestacoes/", views.contestacoes, name="contestacoes"),
    path("contestacoes/<int:pk>/responder/", views.responder, name="responder"),
    path("fornecedores/", views.fornecedores, name="fornecedores"),
    path("fornecedores/<int:pk>/convidar/", views.convidar, name="convidar"),
    path("fornecedores/<int:pk>/usuarios/<int:usuario_id>/desativar/", views.desativar_usuario,
         name="desativar_usuario"),
]
