from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password

from operacao.models import Fazenda

from .models import ABAS, ABAS_PADRAO_OPERADOR, NIVEIS, Perfil

User = get_user_model()

SEM_ACESSO = ""
# Acesso total: o nível máximo de cada aba (o administrador sem abas escolhidas).
ABAS_TOTAL = {k: niveis[-1] for k, _r, niveis in ABAS}


def opcoes_transportadora(atuais=()):
    """[(valor, rótulo)] do campo Transportadora(s) do usuário.

    Com o desktop novo (o retrato traz as transportadoras do cadastro Parceiros
    de Negócio), o valor é o BP: as ativas, mais as já gravadas no usuário.
    Desktop antigo (retrato sem a lista): os nomes do SGF, como antes. Valor
    gravado que não está nas opções (nome do SGF de antes, transportadora que
    saiu) aparece com o próprio texto, para poder desmarcar."""
    from operacao.models import Carga, Retrato
    r = Retrato.atual()
    if r and r.transportadoras:
        nomes = {t["bp"]: t.get("nome") or t["bp"] for t in r.transportadoras}
        valores = {t["bp"] for t in r.transportadoras if t.get("ativa", True)} | set(atuais)
        return sorted(((v, f"{nomes[v]} ({v})" if v in nomes else v) for v in valores),
                      key=lambda o: o[1].upper())
    nomes = set(Carga.objects.exclude(transportadora="").values_list("transportadora", flat=True))
    return [(n, n) for n in sorted(nomes | set(atuais), key=str.upper)]


def _campo_aba(chave):
    return f"aba_{chave}"


class UsuarioForm(forms.Form):
    username = forms.CharField(label="Login", max_length=150)
    nome = forms.CharField(label="Nome", max_length=150)
    email = forms.EmailField(label="E-mail", required=False)
    telefone = forms.CharField(label="Telefone", max_length=30, required=False)
    papel = forms.ChoiceField(label="Perfil", choices=Perfil.PAPEIS)
    todas_fazendas = forms.BooleanField(label="Todas as fazendas", required=False)
    fazendas = forms.ModelMultipleChoiceField(
        label="Fazendas sob responsabilidade", queryset=Fazenda.objects.filter(ativa=True),
        required=False, widget=forms.CheckboxSelectMultiple)
    transportadoras = forms.MultipleChoiceField(
        label="Transportadora(s)", required=False, widget=forms.CheckboxSelectMultiple,
        help_text="Do cadastro Parceiros de Negócio do app desktop. O usuário só vê as notas "
                  "das cargas destas transportadoras.")
    ativo = forms.BooleanField(label="Ativo", required=False, initial=True)
    senha = forms.CharField(label="Senha", required=False, widget=forms.PasswordInput,
                            help_text="Na edição, deixe vazio para manter a atual.")

    def __init__(self, *a, usuario=None, editor=None, **kw):
        """usuario: o editado (None = novo). editor: o Perfil de quem edita —
        quem não é administrador não cria nem promove administrador."""
        self.usuario = usuario
        self.editor = editor
        super().__init__(*a, **kw)
        if usuario is None:
            self.fields["senha"].help_text = ("Deixe vazio para mandar um link de primeiro acesso "
                                              "(e-mail ou WhatsApp): o próprio usuário cria a senha.")
        if editor is not None and not editor.administrador:
            self.fields["papel"].choices = [(Perfil.OPERADOR, "Operador"),
                                            (Perfil.TRANSPORTADORA, "Transportadora")]
        self.fields["transportadoras"].choices = opcoes_transportadora(
            (self.initial or {}).get("transportadoras") or [])
        for chave, rotulo, niveis in ABAS:
            self.fields[_campo_aba(chave)] = forms.ChoiceField(
                label=rotulo, required=False,
                choices=[(SEM_ACESSO, "Sem acesso")] + [(n, r) for n, r in NIVEIS if n in niveis])

    @staticmethod
    def iniciais_das_abas(abas):
        return {_campo_aba(k): (abas or {}).get(k, SEM_ACESSO) for k, _r, _n in ABAS}

    @classmethod
    def iniciais_do_perfil(cls, perfil):
        """Abas de um perfil existente. Administrador sem abas escolhidas tem
        acesso total: aparece com o nível máximo de cada aba."""
        if perfil is None:
            return cls.iniciais_das_abas({})
        if perfil.administrador and not perfil.abas:
            return cls.iniciais_das_abas(ABAS_TOTAL)
        return cls.iniciais_das_abas(perfil.abas)

    @classmethod
    def iniciais_novo(cls):
        return {"papel": Perfil.OPERADOR, "ativo": True, **cls.iniciais_das_abas(ABAS_PADRAO_OPERADOR)}

    def campos_abas(self):
        """(rótulo, campo) na ordem do menu — para a tabela do template."""
        return [(r, self[_campo_aba(k)]) for k, r, _n in ABAS]

    def clean_username(self):
        u = self.cleaned_data["username"].strip().lower()
        qs = User.objects.filter(username__iexact=u)
        if self.usuario is not None:
            qs = qs.exclude(pk=self.usuario.pk)
        if qs.exists():
            raise forms.ValidationError("Já existe um usuário com esse login.")
        return u

    def clean_senha(self):
        s = self.cleaned_data.get("senha")
        if s:
            validate_password(s, self.usuario)
        return s

    def clean(self):
        d = super().clean()
        d["abas"] = {k: d.get(_campo_aba(k)) for k, _r, _n in ABAS if d.get(_campo_aba(k))}
        if d.get("papel") == Perfil.ADMINISTRADOR and d["abas"]:
            # Acessos é sempre escrita para o administrador; tudo no máximo
            # volta a ser "acesso total" (abas vazias), o padrão. Nenhuma aba
            # escolhida também é acesso total — nunca um administrador sem nada.
            d["abas"]["acessos"] = ABAS_TOTAL["acessos"]
            if d["abas"] == ABAS_TOTAL:
                d["abas"] = {}
        if d.get("papel") == Perfil.TRANSPORTADORA and not d.get("transportadoras"):
            raise forms.ValidationError("Escolha a(s) transportadora(s) do usuário.")
        if d.get("papel") == Perfil.OPERADOR:
            if not d["abas"]:
                raise forms.ValidationError("Dê acesso a pelo menos uma aba.")
            if not d.get("todas_fazendas") and not d.get("fazendas"):
                raise forms.ValidationError("O operador precisa de ao menos uma fazenda.")
        return d

    def salvar(self):
        d = self.cleaned_data
        u = self.usuario or User(username=d["username"])
        u.username = d["username"]
        partes = d["nome"].strip().split(" ", 1)
        u.first_name, u.last_name = partes[0], (partes[1] if len(partes) > 1 else "")
        u.email = d.get("email") or ""
        u.is_active = bool(d.get("ativo"))
        if d.get("senha"):
            u.set_password(d["senha"])
        elif u.pk is None:
            u.set_unusable_password()     # convite: a senha quem cria é ele (acessos.convite)
        u.save()
        p, _ = Perfil.objects.get_or_create(usuario=u)
        p.papel = d["papel"]
        admin = d["papel"] == Perfil.ADMINISTRADOR
        transp = d["papel"] == Perfil.TRANSPORTADORA
        # Transportadora tem aba fixa; administrador sem abas = acesso total
        # (ver Perfil.nivel).
        p.abas = {} if transp else d["abas"]
        p.todas_fazendas = admin or (not transp and bool(d.get("todas_fazendas")))
        p.transportadoras = sorted(d.get("transportadoras") or []) if transp else []
        p.telefone = d.get("telefone") or ""
        p.save()
        p.fazendas.set([] if p.todas_fazendas or transp else d.get("fazendas") or [])
        return u


# ── Login com limite de tentativas ───────────────────────────────────────────
from datetime import timedelta  # noqa: E402

from django.contrib.auth.forms import AuthenticationForm  # noqa: E402
from django.db import transaction  # noqa: E402
from django.utils import timezone  # noqa: E402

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
    """Até quando o login (ou o endereço) está barrado; None se liberado."""
    from .models import TentativaLogin
    agora = timezone.now()
    ate = (TentativaLogin.objects.filter(chave__in=[c for c, _m in _chaves(request, login)],
                                         bloqueado_ate__gt=agora)
           .order_by("-bloqueado_ate").values_list("bloqueado_ate", flat=True).first())
    return ate


@transaction.atomic
def registrar_falha(request, login):
    from .models import TentativaLogin
    agora = timezone.now()
    for chave, maximo in _chaves(request, login):
        t, _novo = TentativaLogin.objects.select_for_update().get_or_create(
            chave=chave, defaults={"primeira_em": agora})
        if t.primeira_em < agora - JANELA_FALHAS:       # janela venceu: recomeça a conta
            t.falhas, t.primeira_em, t.bloqueado_ate = 0, agora, None
        t.falhas += 1
        if t.falhas >= maximo:
            t.bloqueado_ate = agora + BLOQUEIO
        t.save()


def limpar_falhas(login):
    from .models import TentativaLogin
    TentativaLogin.objects.filter(chave=f"u:{(login or '').strip().lower()[:150]}").delete()


MAX_PEDIDOS_SENHA_USUARIO = 3   # "Esqueci minha senha": e-mails por usuário em 15 min
MAX_PEDIDOS_SENHA_IP = 10       # pedidos por endereço


@transaction.atomic
def _cabe_na_janela(chave, maximo):
    from .models import TentativaLogin
    agora = timezone.now()
    t, _novo = TentativaLogin.objects.select_for_update().get_or_create(
        chave=chave, defaults={"primeira_em": agora})
    if t.primeira_em < agora - JANELA_FALHAS:
        t.falhas, t.primeira_em = 0, agora
    t.falhas += 1
    t.save()
    return t.falhas <= maximo


def pedido_de_senha_do_ip(request):
    """Conta o pedido do endereço (pega quem varre logins/e-mails). Mesma
    tabela das senhas erradas, com chaves próprias: não bloqueia o login."""
    ip = ip_do_cliente(request)
    return _cabe_na_janela(f"senha-ip:{ip}", MAX_PEDIDOS_SENHA_IP) if ip else True


def email_de_senha_do_usuario(user):
    """Conta o e-mail para o usuário (a caixa dele não vira alvo de spam)."""
    return _cabe_na_janela(f"senha-u:{user.pk}", MAX_PEDIDOS_SENHA_USUARIO)


class EsqueciSenhaForm(forms.Form):
    login = forms.CharField(label="Login ou e-mail", max_length=254)

    def usuarios(self):
        """Ativos com e-mail que batem com o login ou o e-mail digitado."""
        v = self.cleaned_data["login"].strip()
        qs = User.objects.filter(is_active=True).exclude(email="")
        por_login = list(qs.filter(username__iexact=v))
        return por_login or list(qs.filter(email__iexact=v)) if v else []


class LoginComLimiteForm(AuthenticationForm):
    """Login do Django + limite de senhas erradas por login e por endereço.
    Barrado, nem confere a senha (a senha certa também espera)."""
    bloqueado = False

    def clean(self):
        login = self.data.get("username", "")
        ate = bloqueio_ativo(self.request, login)
        if ate:
            self.bloqueado = True
            minutos = max(1, int((ate - timezone.now()).total_seconds() // 60) + 1)
            raise forms.ValidationError(
                f"Muitas tentativas com senha errada. Tente de novo em {minutos} min.", code="bloqueado")
        try:
            dados = super().clean()
        except forms.ValidationError:
            registrar_falha(self.request, login)
            raise
        limpar_falhas(login)
        return dados
