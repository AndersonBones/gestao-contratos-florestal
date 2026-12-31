"""
API da ponte com o app desktop (core/services/ponte_fornecedor.py).

  POST /api/ponte/fornecedores            espelho do cadastro (BP, nome, CNPJ/CPF, e-mails)
  POST /api/ponte/publicar                PDFs do mês de UM fornecedor (base64, gzip)
  GET  /api/ponte/situacao?depois_de=N    documentos que mudaram depois do seq N
  GET  /api/ponte/assinatura/<id>         PDF assinado (o desktop arquiva na rede)
  POST /api/ponte/convite                 gera o link de primeiro acesso

Autenticação: "Authorization: Bearer <PORTAL_PONTE_TOKEN>". Usuário logado no
navegador NÃO acessa a ponte. A rede da FS não é alcançável pela internet:
é sempre o desktop que chama.
"""
import gzip
import hmac
import json

from django.conf import settings
from django.http import FileResponse, JsonResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from contas.models import Convite

from . import servicos
from .models import Assinatura, Documento, Fornecedor

LIMITE_SITUACAO = 500


def _autorizado(request):
    cab = request.headers.get("Authorization", "")
    token = cab[7:] if cab.startswith("Bearer ") else ""
    return bool(settings.PONTE_TOKEN) and hmac.compare_digest(token, settings.PONTE_TOKEN)


def _negado():
    return JsonResponse({"detail": "Chave da ponte inválida."}, status=401)


def _corpo(request):
    corpo = request.body
    if request.headers.get("Content-Encoding", "").lower() == "gzip":
        corpo = gzip.decompress(corpo)
    return json.loads(corpo.decode("utf-8") or "{}")


def _protegida(metodo):
    def deco(view):
        @csrf_exempt
        @metodo
        def _v(request, *a, **kw):
            if not _autorizado(request):
                return _negado()
            try:
                return view(request, *a, **kw)
            except servicos.Recusado as e:
                return JsonResponse({"detail": str(e)}, status=400)
            except (ValueError, KeyError, OSError) as e:
                return JsonResponse({"detail": f"Pedido inválido: {e}"}, status=400)
        return _v
    return deco


@_protegida(require_POST)
def fornecedores(request):
    lista = _corpo(request).get("fornecedores") or []
    for f in lista:
        servicos.gravar_fornecedor(f)
    return JsonResponse({"ok": True, "fornecedores": len(lista)})


@_protegida(require_POST)
def publicar(request):
    d = _corpo(request)
    f, docs = servicos.publicar(d.get("fornecedor") or {}, d.get("competencia"), d.get("recorte", ""),
                                d.get("documentos") or [], publicado_por=d.get("publicado_por", ""))
    return JsonResponse({"ok": True, "bp": f.bp, "documentos": docs,
                         "tem_usuario": f.usuarios.filter(usuario__is_active=True).exists()})


@_protegida(require_GET)
def situacao(request):
    depois_de = int(request.GET.get("depois_de") or 0)
    qs = (Documento.objects.filter(seq__gt=depois_de).select_related("fornecedor")
          .order_by("seq")[:LIMITE_SITUACAO + 1])
    lista = list(qs)
    tem_mais = len(lista) > LIMITE_SITUACAO
    lista = lista[:LIMITE_SITUACAO]
    return JsonResponse({"documentos": [d.para_ponte() for d in lista], "tem_mais": tem_mais})


@_protegida(require_GET)
def assinatura(request, pk):
    a = get_object_or_404(Assinatura, pk=pk)
    return FileResponse(a.arquivo.open("rb"), content_type="application/pdf",
                        as_attachment=True, filename=a.nome_arquivo)


@_protegida(require_POST)
def convite(request):
    """O desktop gera o convite. Com "enviar": true o portal manda o e-mail
    (contas/envio.py) e responde "enviado"; sem ele, ou se o e-mail não sair,
    o desktop abre o rascunho no Outlook com o link (como antes de 01/12/2026)."""
    from contas.envio import enviar_convite
    from .views import link_convite
    d = _corpo(request)
    f = servicos.gravar_fornecedor(d.get("fornecedor") or {})
    email = (d.get("email") or "").strip().lower()
    nome = (d.get("nome") or "").strip()
    if not email or "@" not in email:
        raise servicos.Recusado("E-mail inválido.")
    from contas.forms import ConvidarForm
    form = ConvidarForm({"nome": nome or email, "email": email}, fornecedor=f)
    if not form.is_valid():
        raise servicos.Recusado("; ".join(m for ms in form.errors.values() for m in ms))
    c, token = Convite.criar(f, form.cleaned_data["nome"], email, criado_por=d.get("criado_por", ""))
    url = link_convite(request, token)
    enviado = bool(d.get("enviar")) and enviar_convite(c, url)
    return JsonResponse({"ok": True, "url": url, "expira_em": c.expira_em.isoformat(),
                         "enviado": enviado, "erro_envio": c.erro_envio})


@_protegida(require_GET)
def usuarios(request):
    """Quem já tem acesso, por BP (o desktop mostra no modal de publicação)."""
    saida = {}
    for f in Fornecedor.objects.prefetch_related("usuarios__usuario"):
        ativos = [p.usuario.email for p in f.usuarios.all() if p.usuario.is_active]
        if ativos:
            saida[f.bp] = ativos
    return JsonResponse({"usuarios": saida})
