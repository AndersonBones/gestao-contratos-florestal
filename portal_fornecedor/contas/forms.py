from datetime import timedelta

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.password_validation import validate_password
from django.db import transaction
from django.utils import timezone

User = get_user_model()

# ── Login com limite de tentativas (mesma regra do Portal de Campo) ──────────
JANELA_FALHAS = timedelta(minutes=15)
BLOQUEIO = timedelta(minutes=15)
MAX_FALHAS_LOGIN = 5      # por login: senha errada 5x em 15 min → 15 min parado
MAX_FALHAS_IP = 20        # por endereço: pega quem varre vários logins


def ip_do_cliente(request):
    """Endereço de quem acessa. Atrás do Caddy (mesma máquina) o REMOTE_ADDR é
    127.0.0.1 e o endereço real é o último do X-Forwarded-For, que o próprio
    Caddy acrescenta; fora disso o cabeçalho é ignorado (pode ser forjado)."""
    remoto = request.META.get("REMOTE_ADDR", "") if request else ""
    if remoto in ("127.0.0.1", "::1"):
        xff = request.META.get("HTTP_X_FORWARDED_FOR", "")
        if xff.strip():
            return xff.split(",")[-1].strip()[:100]
    return remoto[:100]


def _chaves(request, login):
    chaves = [(f"u:{(login or '').strip().lower()[:150]}", MAX_FALHAS_LOGIN)]
    ip = ip_do_cliente(request)
    if ip:
        chaves.append((f"ip:{ip}", MAX_FALHAS_IP))
    return chaves


def bloqueio_ativo(request, login):
    from .models import TentativaLogin
    agora = timezone.now()
    return (TentativaLogin.objects.filter(chave__in=[c for c, _m in _chaves(request, login)],
                                          bloqueado_ate__gt=agora)
            .order_by("-bloqueado_ate").values_list("bloqueado_ate", flat=True).first())


@transaction.atomic
def registrar_falha(request, login):
    from .models import TentativaLogin
    agora = timezone.now()
    for chave, maximo in _chaves(request, login):
        t, _novo = TentativaLogin.objects.select_for_update().get_or_create(
            chave=chave, defaults={"primeira_em": agora})
        if t.primeira_em < agora - JANELA_FALHAS:
            t.falhas, t.primeira_em, t.bloqueado_ate = 0, agora, None
        t.falhas += 1
        if t.falhas >= maximo:
            t.bloqueado_ate = agora + BLOQUEIO
        t.save()


def limpar_falhas(login):
    from .models import TentativaLogin
    TentativaLogin.objects.filter(chave=f"u:{(login or '').strip().lower()[:150]}").delete()


class LoginComLimiteForm(AuthenticationForm):
    """Login do Django (o login é o e-mail) + limite de senhas erradas por login
    e por endereço. Barrado, nem confere a senha."""
    username = forms.CharField(label="E-mail", max_length=254,
                               widget=forms.TextInput(attrs={"autofocus": True, "autocomplete": "email",
                                                             "inputmode": "email"}))

    def clean(self):
        login = (self.data.get("username", "") or "").strip().lower()
        ate = bloqueio_ativo(self.request, login)
        if ate:
            minutos = max(1, int((ate - timezone.now()).total_seconds() // 60) + 1)
            raise forms.ValidationError(
                f"Muitas tentativas com senha errada. Tente de novo em {minutos} min.", code="bloqueado")
        self.cleaned_data["username"] = login
        try:
            dados = super().clean()
        except forms.ValidationError:
            registrar_falha(self.request, login)
            raise
        limpar_falhas(login)
        return dados


# ── Convite: o fornecedor cria a própria senha ───────────────────────────────

class AceitarConviteForm(forms.Form):
    nome = forms.CharField(label="Seu nome", max_length=150)
    senha = forms.CharField(label="Crie uma senha", widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
                            help_text="Pelo menos 10 caracteres, sem ser só número.")
    senha2 = forms.CharField(label="Repita a senha", widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}))
    aceite = forms.BooleanField(
        label="Li e aceito os termos de uso do Portal do Fornecedor.", required=True)

    def __init__(self, *a, convite=None, **kw):
        self.convite = convite
        super().__init__(*a, **kw)

    def clean(self):
        d = super().clean()
        s1, s2 = d.get("senha"), d.get("senha2")
        if s1 and s2 and s1 != s2:
            self.add_error("senha2", "As senhas não são iguais.")
        elif s1:
            u = User(username=self.convite.email, email=self.convite.email,
                     first_name=(d.get("nome") or "")[:150])
            try:
                validate_password(s1, u)
            except forms.ValidationError as e:
                self.add_error("senha", e)
        return d


class ConvidarForm(forms.Form):
    """Equipe convida alguém do fornecedor (tela Fornecedores)."""
    nome = forms.CharField(label="Nome", max_length=150)
    email = forms.EmailField(label="E-mail")

    def __init__(self, *a, fornecedor=None, **kw):
        self.fornecedor = fornecedor
        super().__init__(*a, **kw)

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        outro = (User.objects.filter(username__iexact=email)
                 .exclude(perfil__fornecedor=self.fornecedor).first())
        if outro is not None:
            raise forms.ValidationError(
                "Este e-mail já é usuário de outro fornecedor ou da equipe.")
        return email
