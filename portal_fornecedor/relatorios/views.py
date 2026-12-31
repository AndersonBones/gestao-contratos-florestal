from collections import OrderedDict

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from contas.forms import ConvidarForm, ip_do_cliente
from contas.models import Convite
from contas.permissoes import pode_ver, requer_equipe, requer_perfil

from . import servicos
from .models import Assinatura, Contestacao, Documento, Fornecedor, rotulo_competencia


def inicio(request):
    if not request.user.is_authenticated:
        return redirect("login")
    p = getattr(request.user, "perfil", None)
    if p is not None and p.equipe:
        return redirect("relatorios:painel")
    return redirect("relatorios:meus")


def _voltar(request, padrao):
    """Volta para a página de onde veio o POST — só se for deste site."""
    alvo = request.POST.get("voltar") or ""
    if alvo and url_has_allowed_host_and_scheme(alvo, {request.get_host()}, request.is_secure()):
        return alvo
    return padrao


def _ordem(d):
    return (Documento.ORDEM_TIPO.get(d.tipo, 9), d.recorte)


# ── Fornecedor ───────────────────────────────────────────────────────────────

@requer_perfil
def meus(request):
    """Relatórios do fornecedor por mês, o mais recente em cima. Pendências
    (abrir/assinar) destacadas; versões substituídas ficam no histórico."""
    p = request.perfil
    if p.equipe:
        return redirect("relatorios:painel")
    docs = list(Documento.objects.filter(fornecedor_id=p.fornecedor_id).select_related("fornecedor"))
    meses = OrderedDict()
    for d in docs:
        m = meses.setdefault(d.competencia, {"rotulo": d.rotulo_competencia, "ativos": [], "antigos": []})
        (m["ativos"] if d.ativo else m["antigos"]).append(d)
    for m in meses.values():
        m["ativos"].sort(key=_ordem)
        m["pendentes"] = sum(1 for d in m["ativos"] if d.pendente)
    return render(request, "relatorios/meus.html", {
        "fornecedor": p.fornecedor, "meses": meses,
        "docs_pendentes": [d for d in docs if d.pendente],
    })


def _doc_visivel(request, pk):
    doc = get_object_or_404(Documento.objects.select_related("fornecedor"), pk=pk)
    if not pode_ver(request.perfil, doc):
        raise Http404
    return doc


@requer_perfil
def documento(request, pk):
    doc = _doc_visivel(request, pk)
    versoes = (Documento.objects.filter(fornecedor=doc.fornecedor, competencia=doc.competencia,
                                        recorte=doc.recorte, tipo=doc.tipo).order_by("-versao"))
    atual = next((v for v in versoes if v.ativo), None)
    return render(request, "relatorios/documento.html", {
        "doc": doc, "versoes": versoes, "atual": atual,
        "assinaturas": doc.assinaturas.all(),
        "contestacoes": doc.contestacoes.all(),
        "eventos": doc.eventos.all(),
        "pode_agir": not request.perfil.equipe and doc.ativo,
        "limite_mb": settings.LIMITE_PDF_ASSINADO_MB,
    })


@requer_perfil
def arquivo(request, pk):
    """O PDF publicado. ?baixar=1 baixa; sem, abre no navegador. A primeira
    abertura pelo fornecedor marca o documento como Visto."""
    doc = _doc_visivel(request, pk)
    servicos.marcar_visto(doc, request.user, ip_do_cliente(request))
    return FileResponse(doc.arquivo.open("rb"), content_type="application/pdf",
                        as_attachment=bool(request.GET.get("baixar")), filename=doc.nome_arquivo)


@requer_perfil
def arquivo_assinado(request, pk):
    a = get_object_or_404(Assinatura.objects.select_related("documento"), pk=pk)
    if not pode_ver(request.perfil, a.documento):
        raise Http404
    nome = a.nome_arquivo if a.nome_arquivo.lower().endswith(".pdf") else a.nome_arquivo + ".pdf"
    return FileResponse(a.arquivo.open("rb"), content_type="application/pdf",
                        as_attachment=True, filename=nome)


@require_POST
@requer_perfil
def enviar_assinado(request, pk):
    doc = _doc_visivel(request, pk)
    if request.perfil.equipe:
        raise PermissionDenied("Quem assina é o fornecedor.")
    up = request.FILES.get("pdf")
    if up is None:
        messages.error(request, "Escolha o PDF assinado.")
        return redirect("relatorios:documento", pk=doc.pk)
    if up.size > settings.LIMITE_PDF_ASSINADO_MB * 1024 * 1024:
        messages.error(request, f"Arquivo acima de {settings.LIMITE_PDF_ASSINADO_MB} MB.")
        return redirect("relatorios:documento", pk=doc.pk)
    try:
        a = servicos.receber_assinatura(doc, request.user, up.name, up.read(),
                                        ip=ip_do_cliente(request),
                                        navegador=request.META.get("HTTP_USER_AGENT", ""))
    except servicos.Recusado as e:
        messages.error(request, str(e))
        return redirect("relatorios:documento", pk=doc.pk)
    if a.situacao == Assinatura.VALIDA:
        messages.success(request, "Assinatura conferida. Documento assinado — obrigado!")
    elif a.situacao == Assinatura.EM_ANALISE:
        messages.warning(request, "Recebemos o PDF assinado. " + a.motivo)
    else:
        messages.error(request, "Assinatura não aceita: " + a.motivo)
    return redirect("relatorios:documento", pk=doc.pk)


def _json_do_corpo(request):
    import json
    try:
        return json.loads(request.body or b"{}")
    except ValueError:
        return {}


@require_POST
@requer_perfil
def assinar_preparar(request, pk):
    """"Assinar aqui", passo 1: recebe só o certificado (público) e devolve
    os atributos que o navegador assina com a chave do .pfx."""
    from django.http import JsonResponse
    from . import assinatura_web
    doc = _doc_visivel(request, pk)
    if request.perfil.equipe:
        raise PermissionDenied("Quem assina é o fornecedor.")
    try:
        return JsonResponse(assinatura_web.preparar(doc, request.user,
                                                    _json_do_corpo(request).get("certificados")))
    except (servicos.Recusado, assinatura_web.Falha) as e:
        return JsonResponse({"detail": str(e)}, status=400)


@require_POST
@requer_perfil
def assinar_concluir(request, pk):
    """"Assinar aqui", passo 2: recebe a assinatura, encaixa no PDF e confere
    (a mesma conferência do PDF enviado). A mensagem fica para a página."""
    from django.http import JsonResponse
    from . import assinatura_web
    doc = _doc_visivel(request, pk)
    if request.perfil.equipe:
        raise PermissionDenied("Quem assina é o fornecedor.")
    corpo = _json_do_corpo(request)
    try:
        a = assinatura_web.concluir(doc, request.user, corpo.get("token"), corpo.get("assinatura"),
                                    ip=ip_do_cliente(request), navegador=request.META.get("HTTP_USER_AGENT", ""))
    except (servicos.Recusado, assinatura_web.Falha) as e:
        return JsonResponse({"detail": str(e)}, status=400)
    if a.situacao == Assinatura.VALIDA:
        messages.success(request, "Relatório assinado com o seu certificado digital. Obrigado!")
    elif a.situacao == Assinatura.EM_ANALISE:
        messages.warning(request, "Relatório assinado. " + a.motivo)
    else:
        messages.error(request, "Assinatura não aceita: " + a.motivo)
    return JsonResponse({"situacao": a.situacao, "motivo": a.motivo})


@require_POST
@requer_perfil
def contestar(request, pk):
    doc = _doc_visivel(request, pk)
    if request.perfil.equipe:
        raise PermissionDenied("Quem contesta é o fornecedor.")
    try:
        servicos.contestar(doc, request.user, request.POST.get("texto"), ip_do_cliente(request))
        messages.success(request, "Contestação enviada. A equipe da FS vai responder aqui.")
    except servicos.Recusado as e:
        messages.error(request, str(e))
    return redirect("relatorios:documento", pk=doc.pk)


# ── Equipe FS ────────────────────────────────────────────────────────────────

FILTROS_PAINEL = [
    ("", "Todos"), ("pendente", "Falta o fornecedor"), ("nao_visto", "Não abertos"),
    ("assinar", "Aguardando assinatura"), ("analise", "Em análise"),
    ("contestado", "Contestados"), ("concluido", "Concluídos"),
]


def _casa_filtro(d, filtro):
    return {
        "": True, "pendente": d.pendente, "nao_visto": d.situacao == Documento.DISPONIVEL,
        "assinar": d.exige_assinatura and d.situacao in (Documento.DISPONIVEL, Documento.VISTO),
        "analise": d.situacao == Documento.EM_ANALISE,
        "contestado": d.situacao == Documento.CONTESTADO, "concluido": d.concluido,
    }.get(filtro, True)


@requer_equipe
def painel(request):
    """Mês × fornecedor: a situação de cada documento ativo."""
    comps = list(Documento.objects.order_by("-competencia").values_list("competencia", flat=True).distinct())
    comp = request.GET.get("competencia") or (comps[0] if comps else "")
    filtro = request.GET.get("filtro", "")
    docs = list(Documento.objects.filter(competencia=comp, substituido_em__isnull=True)
                .select_related("fornecedor"))
    cont = {
        "total": len(docs),
        "nao_visto": sum(1 for d in docs if d.situacao == Documento.DISPONIVEL),
        "assinar": sum(1 for d in docs if _casa_filtro(d, "assinar")),
        "analise": sum(1 for d in docs if d.situacao == Documento.EM_ANALISE),
        "contestado": sum(1 for d in docs if d.situacao == Documento.CONTESTADO),
        "concluido": sum(1 for d in docs if d.concluido),
    }
    linhas = OrderedDict()
    for d in sorted(docs, key=lambda d: (d.fornecedor.nome, d.recorte, _ordem(d))):
        if not _casa_filtro(d, filtro):
            continue
        linhas.setdefault((d.fornecedor, d.recorte), []).append(d)
    com_usuario = set(Fornecedor.objects.filter(usuarios__usuario__is_active=True)
                      .values_list("pk", flat=True))
    return render(request, "relatorios/painel.html", {
        "competencias": [(c, rotulo_competencia(c)) for c in comps], "comp": comp,
        "comp_rotulo": rotulo_competencia(comp), "filtro": filtro, "filtros": FILTROS_PAINEL,
        "cont": cont, "linhas": [(f, r, ds, f.pk in com_usuario) for (f, r), ds in linhas.items()],
    })


@requer_equipe
def analise(request):
    pendentes = (Assinatura.objects.filter(situacao=Assinatura.EM_ANALISE,
                                           documento__substituido_em__isnull=True)
                 .select_related("documento", "documento__fornecedor", "enviado_por")
                 .order_by("enviado_em"))
    return render(request, "relatorios/analise.html", {"assinaturas": pendentes})


@require_POST
@requer_equipe
def decidir(request, pk):
    a = get_object_or_404(Assinatura, pk=pk)
    aprovar = request.POST.get("decisao") == "aprovar"
    try:
        servicos.decidir_analise(a, aprovar, request.user, request.POST.get("motivo", ""))
        messages.success(request, "Assinatura aprovada." if aprovar else
                         "Assinatura reprovada — o fornecedor vê o motivo e envia de novo.")
    except servicos.Recusado as e:
        messages.error(request, str(e))
    return redirect(_voltar(request, "relatorios:analise"))


@requer_equipe
def contestacoes(request):
    abertas = (Contestacao.objects.filter(respondido_em__isnull=True)
               .select_related("documento", "documento__fornecedor", "autor").order_by("criado_em"))
    return render(request, "relatorios/contestacoes.html", {"contestacoes": abertas})


@require_POST
@requer_equipe
def responder(request, pk):
    c = get_object_or_404(Contestacao, pk=pk)
    try:
        servicos.responder(c, request.user, request.POST.get("resposta"))
        messages.success(request, "Resposta enviada ao fornecedor.")
    except servicos.Recusado as e:
        messages.error(request, str(e))
    return redirect(_voltar(request, "relatorios:contestacoes"))


@requer_equipe
def fornecedores(request):
    busca = (request.GET.get("q") or "").strip()
    qs = Fornecedor.objects.filter(ativo=True).prefetch_related("usuarios__usuario", "convites")
    if busca:
        qs = qs.filter(Q(nome__icontains=busca) | Q(bp__icontains=busca))
    return render(request, "relatorios/fornecedores.html", {"fornecedores": qs, "q": busca})


def link_convite(request, token):
    caminho = reverse("contas:convite", args=[token])
    base = settings.URL_PUBLICA or request.build_absolute_uri("/").rstrip("/")
    return base + caminho


@requer_equipe
def convidar(request, pk):
    """Convida alguém do fornecedor (primeiro acesso ou nova senha): o portal
    manda o e-mail com o link (contas/envio.py). Só se o e-mail não sair o
    link aparece na tela — uma vez — para a equipe mandar por outro meio."""
    from contas.envio import enviar_convite, envio_ligado
    f = get_object_or_404(Fornecedor, pk=pk)
    form = ConvidarForm(request.POST or None, fornecedor=f,
                        initial={"email": (f.lista_emails() or [""])[0]})
    link = convite = None
    if request.method == "POST" and form.is_valid():
        convite, token = Convite.criar(f, form.cleaned_data["nome"], form.cleaned_data["email"],
                                       criado_por=request.user.get_username())
        link = link_convite(request, token)
        if enviar_convite(convite, link):
            messages.success(request, f"Convite enviado por e-mail para {convite.email}.")
            return redirect("relatorios:fornecedores")
    return render(request, "relatorios/convidar.html", {
        "f": f, "form": form, "link": link, "convite": convite, "envio_ligado": envio_ligado(),
        "dias": settings.CONVITE_VALIDADE_DIAS, "emails": f.lista_emails()})


@require_POST
@requer_equipe
def desativar_usuario(request, pk, usuario_id):
    f = get_object_or_404(Fornecedor, pk=pk)
    p = get_object_or_404(f.usuarios.select_related("usuario"), usuario_id=usuario_id)
    p.usuario.is_active = False
    p.usuario.save(update_fields=["is_active"])
    messages.success(request, f"Acesso de {p.usuario.email} desativado.")
    return redirect("relatorios:fornecedores")
