from django.contrib import messages
from django.contrib.auth import get_user_model, login
from django.db import transaction
from django.shortcuts import redirect, render
from django.utils import timezone

from .forms import AceitarConviteForm
from .models import Convite, Perfil

User = get_user_model()


def aceitar_convite(request, token):
    """Primeiro acesso (ou nova senha) pelo link do convite. O usuário é o
    e-mail do convite; se já existe (mesmo fornecedor), troca a senha."""
    convite = Convite.pelo_token(token)
    if convite is None or not convite.valido:
        return render(request, "contas/convite_invalido.html", {"convite": convite}, status=410)
    form = AceitarConviteForm(request.POST or None, convite=convite,
                              initial={"nome": convite.nome})
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            c = Convite.objects.select_for_update().get(pk=convite.pk)
            if not c.valido:      # dois cliques ao mesmo tempo
                return render(request, "contas/convite_invalido.html", {"convite": c}, status=410)
            u = User.objects.filter(username__iexact=c.email).first()
            if u is None:
                u = User(username=c.email, email=c.email)
            elif getattr(u, "perfil", None) and u.perfil.fornecedor_id != c.fornecedor_id:
                return render(request, "contas/convite_invalido.html", {"convite": c}, status=410)
            nome = form.cleaned_data["nome"].strip()
            u.first_name, _, u.last_name = nome.partition(" ")
            u.first_name, u.last_name = u.first_name[:150], u.last_name[:150]
            u.is_active = True
            u.set_password(form.cleaned_data["senha"])
            u.save()
            Perfil.objects.update_or_create(usuario=u, defaults={
                "papel": Perfil.FORNECEDOR, "fornecedor": c.fornecedor})
            c.usado_em, c.usuario = timezone.now(), u
            c.save(update_fields=["usado_em", "usuario"])
        login(request, u, backend="django.contrib.auth.backends.ModelBackend")
        messages.success(request, "Acesso criado. Os relatórios publicados para você estão abaixo.")
        return redirect("inicio")
    return render(request, "contas/aceitar_convite.html", {"form": form, "convite": convite})


def termos(request):
    return render(request, "contas/termos.html")
