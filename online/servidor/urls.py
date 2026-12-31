from django.contrib.auth import views as auth_views
from django.shortcuts import redirect, render
from django.urls import include, path

from acessos.forms import LoginComLimiteForm
from acessos.views import DefinirSenhaView, esqueci_senha
from acessos.permissoes import primeira_aba, tem_inicio
from offline import views as offline_views


def inicio(request):
    """Quem aponta carga começa no Início (atalhos do campo); os demais, na
    primeira aba que acessam (na ordem do menu)."""
    if not request.user.is_authenticated:
        return redirect("login")
    if tem_inicio(request.user):
        from apontamento.views import inicio_campo
        return inicio_campo(request)
    aba = primeira_aba(request.user)
    if aba is None:
        return render(request, "sem_acesso.html", status=403)
    return redirect(_INICIO_DA_ABA[aba])


_INICIO_DA_ABA = {"dashboard": "operacao:dashboard", "carregamento": "operacao:carregamento", "mapa": "operacao:mapa",
                  "apontar": "apontamento:cargas",
                  "meus": "apontamento:meus", "apontamentos": "apontamento:equipe",
                  "aprovacoes": "apontamento:aprovacoes", "acessos": "acessos:usuarios",
                  "descarga": "descarga:lista"}


urlpatterns = [
    path("", inicio, name="inicio"),
    path("entrar/", auth_views.LoginView.as_view(authentication_form=LoginComLimiteForm), name="login"),
    path("sair/", auth_views.LogoutView.as_view(), name="logout"),
    path("senha/", auth_views.PasswordChangeView.as_view(success_url="/"), name="password_change"),
    path("senha/esqueci/", esqueci_senha, name="senha_esqueci"),
    path("senha/criar/<uidb64>/<token>/", DefinirSenhaView.as_view(), name="senha_definir"),
    path("acessos/", include("acessos.urls")),
    path("operacao/", include("operacao.urls")),
    path("apontamento/", include("apontamento.urls")),
    path("descarga/", include("descarga.urls")),
    path("api/ponte/", include("operacao.urls_ponte")),
    path("campo/", include("offline.urls")),
    path("sw.js", offline_views.service_worker, name="service_worker"),
    path("manifest.webmanifest", offline_views.manifest, name="manifest"),
]
