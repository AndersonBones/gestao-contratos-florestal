from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth import views as auth_views
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse_lazy
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from operacao.models import Fazenda, Retrato

from . import convite
from .forms import (EsqueciSenhaForm, UsuarioForm, email_de_senha_do_usuario, limpar_falhas,
                    pedido_de_senha_do_ip)
from .models import Perfil
from .permissoes import requer

User = get_user_model()


@requer("acessos")
def usuarios(request):
    """Usuários (com as abas e o nível de cada um) e, embaixo, quem opera
    cada fazenda (os administradores respondem por todas)."""
    perfis = list(Perfil.objects.select_related("usuario").prefetch_related("fazendas"))
    matriz = [{"fazenda": f,
               "operadores": [p for p in perfis if p.papel == Perfil.OPERADOR and p.usuario.is_active
                              and (p.todas_fazendas or f in p.fazendas.all())]}
              for f in Fazenda.objects.filter(ativa=True)]
    admins = [p for p in perfis if p.administrador and p.usuario.is_active]
    editor = request.perfil
    # Transportadora gravada pelo BP: mostra o nome do cadastro do desktop.
    nome_transp = Retrato.nomes_transportadoras()
    for p in perfis:
        p.rotulos_transportadoras = [nome_transp.get(v, v) for v in p.transportadoras or []]
        p.aguardando_senha = convite.primeiro_acesso(p.usuario)
        p.editavel = editor.pode("acessos", escrita=True) and (
            editor.administrador or (not p.administrador and p.usuario_id != request.user.pk))
    return render(request, "acessos/usuarios.html", {
        "perfis": perfis, "matriz": matriz, "admins": admins,
        "pode_editar": editor.pode("acessos", escrita=True),
    })


def _checar_edicao(request, usuario):
    """Quem não é administrador cuida só de operadores — e não de si mesmo
    (senão se daria mais acesso)."""
    p = getattr(usuario, "perfil", None)
    if not request.perfil.administrador:
        if usuario == request.user:
            raise PermissionDenied("Peça a um administrador para alterar o seu acesso.")
        if p is not None and p.administrador:
            raise PermissionDenied("Só um administrador altera outro administrador.")
    return p


@requer("acessos", escrita=True)
def usuario_form(request, pk=None):
    editor = request.perfil
    usuario = get_object_or_404(User, pk=pk) if pk else None
    p = _checar_edicao(request, usuario) if usuario else None
    if usuario is None:
        inicial = UsuarioForm.iniciais_novo()
    else:
        inicial = {"username": usuario.username, "nome": usuario.get_full_name(),
                   "email": usuario.email, "ativo": usuario.is_active,
                   "papel": p.papel if p else Perfil.OPERADOR,
                   "todas_fazendas": p.todas_fazendas if p else False,
                   "telefone": p.telefone if p else "",
                   "transportadoras": list(p.transportadoras or []) if p else [],
                   "fazendas": list(p.fazendas.all()) if p else [],
                   **UsuarioForm.iniciais_do_perfil(p)}
    form = UsuarioForm(request.POST or None, usuario=usuario, editor=editor, initial=inicial)
    if request.method == "POST" and form.is_valid():
        if usuario == request.user and (form.cleaned_data["papel"] != Perfil.ADMINISTRADOR
                                        or not form.cleaned_data["ativo"]):
            form.add_error(None, "Você não pode tirar o seu próprio acesso de administrador.")
        else:
            u = form.salvar()
            if usuario is None and not form.cleaned_data.get("senha"):
                return _tela_link(request, u)
            messages.success(request, f"Usuário {u.username} salvo.")
            return redirect("acessos:usuarios")
    return render(request, "acessos/usuario_form.html", {
        "form": form, "usuario_editado": usuario,
        "aguardando_senha": usuario is not None and convite.primeiro_acesso(usuario),
        "pode_gerar_link": usuario is not None and usuario != request.user and usuario.is_active,
    })


@never_cache
def _tela_link(request, u):
    """Link de acesso de `u`: manda por e-mail (se der) e mostra para copiar
    ou mandar pelo WhatsApp. O link é segredo: página sem cache."""
    link = convite.gerar_link(request, u)
    enviado, motivo = convite.enviar_email(u, link)
    p = getattr(u, "perfil", None)
    return render(request, "acessos/link_acesso.html", {
        "alvo": u, "link": link, "primeiro": convite.primeiro_acesso(u),
        "enviado": enviado, "motivo": motivo, "dias": convite.validade_dias(),
        "whatsapp": convite.link_whatsapp(u, link, p.telefone if p else ""),
    })


@requer("acessos", escrita=True)
@require_POST
def link_acesso(request, pk):
    """Novo link (reenviar convite ou nova senha), gerado por quem edita."""
    usuario = get_object_or_404(User, pk=pk)
    _checar_edicao(request, usuario)
    if usuario == request.user:
        raise PermissionDenied("Para trocar a sua senha use \"Trocar senha\".")
    if not usuario.is_active:
        messages.error(request, "Usuário inativo: ative-o antes de gerar o link.")
        return redirect("acessos:editar", pk=usuario.pk)
    return _tela_link(request, usuario)


# ── Sem login: "Esqueci minha senha" e a página do link ──────────────────────

@never_cache
def esqueci_senha(request):
    """Manda o link para o e-mail do cadastro. A resposta é sempre a mesma
    (não revela se o login/e-mail existe); pedidos demais são ignorados."""
    form = EsqueciSenhaForm(request.POST or None)
    pedido = False
    if settings.EMAIL_ATIVO and request.method == "POST" and form.is_valid():
        if pedido_de_senha_do_ip(request):
            for u in form.usuarios():
                if email_de_senha_do_usuario(u):
                    convite.enviar_email(u, convite.gerar_link(request, u))
        pedido = True
    return render(request, "registration/esqueci_senha.html", {
        "form": form, "pedido": pedido, "email_ativo": settings.EMAIL_ATIVO,
        "dias": convite.validade_dias()})


class DefinirSenhaView(auth_views.PasswordResetConfirmView):
    """Primeiro acesso (cria a senha) ou nova senha; já entra logado."""
    template_name = "registration/senha_definir.html"
    post_reset_login = True
    success_url = reverse_lazy("inicio")

    def get_user(self, uidb64):
        u = super().get_user(uidb64)
        return u if u is not None and u.is_active else None

    def get_context_data(self, **kw):
        ctx = super().get_context_data(**kw)
        ctx["primeiro"] = self.user is not None and convite.primeiro_acesso(self.user)
        ctx["email_ativo"] = settings.EMAIL_ATIVO
        return ctx

    def form_valid(self, form):
        primeiro = convite.primeiro_acesso(form.user)
        resposta = super().form_valid(form)
        limpar_falhas(form.user.username)
        messages.success(self.request, "Senha criada. Bem-vindo ao Portal de Campo!" if primeiro
                         else "Senha alterada.")
        return resposta
