from django.urls import path

from . import views

app_name = "contas"
urlpatterns = [
    path("convite/<str:token>/", views.aceitar_convite, name="convite"),
    path("termos/", views.termos, name="termos"),
]
