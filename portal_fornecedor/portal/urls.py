from django.contrib.auth import views as auth_views
from django.urls import include, path

from contas.forms import LoginComLimiteForm
from relatorios.views import inicio

urlpatterns = [
    path("", inicio, name="inicio"),
    path("entrar/", auth_views.LoginView.as_view(authentication_form=LoginComLimiteForm), name="login"),
    path("sair/", auth_views.LogoutView.as_view(), name="logout"),
    path("senha/", auth_views.PasswordChangeView.as_view(success_url="/"), name="password_change"),
    path("contas/", include("contas.urls")),
    path("relatorios/", include("relatorios.urls")),
    path("api/ponte/", include("relatorios.urls_ponte")),
]
