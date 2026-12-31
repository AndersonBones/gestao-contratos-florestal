import hashlib
import json
import logging
from pathlib import Path

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render
from django.templatetags.static import static
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from acessos.permissoes import perfil_de, requer
from operacao.templatetags.formato import estatico

from .servicos import EnvioInvalido, dados_campo, receber_apontamento, receber_ticket

log = logging.getLogger(__name__)

# Arquivos que o service worker guarda na instalação (o app de campo abre
# sem sinal com eles). A versão de cada um (?v=data de modificação) entra na
# versão do service worker: mudou um arquivo, o celular troca o cache.
ESTATICOS_DO_APP = ["online.css", "colunas.js", "offline_db.js", "campo.js", "leitor_nfe.js", "foto_placa.js",
                    "caminhao_logbio.js",
                    "progresso_envio.js", "qualidade_foto.js", "vendor/zxing-library-0.21.3.min.js",
                    "icone-192.png", "icone-512.png"]


def _pode_campo(user):
    p = perfil_de(user)
    return bool(p and (p.pode("apontar", escrita=True) or p.pode("descarga", escrita=True)))


@login_required
def app(request):
    """O app de campo: apontamento e ticket de descarga que funcionam sem
    sinal (tudo desenhado no celular a partir dos dados guardados)."""
    if not _pode_campo(request.user):
        raise PermissionDenied("Seu usuário não aponta carga nem lança ticket.")
    request.perfil = p = perfil_de(request.user)
    return render(request, "offline/campo.html", {
        "zxing": static("vendor/zxing-library-0.21.3.min.js"),
        "pode_apontar": p.pode("apontar", escrita=True), "pode_descarga": p.pode("descarga", escrita=True),
    })


@never_cache
@login_required
def dados(request):
    if not _pode_campo(request.user):
        raise PermissionDenied
    return JsonResponse(dados_campo(request.user))


def _resposta(funcao, request):
    try:
        return JsonResponse(funcao(request.user, request.POST, request.FILES.get("foto")))
    except EnvioInvalido as e:
        return JsonResponse({"detail": str(e)}, status=400)


@never_cache
@require_POST
@requer("apontar", escrita=True)
def enviar_apontamento(request):
    return _resposta(receber_apontamento, request)


@never_cache
@require_POST
@requer("descarga", escrita=True)
def enviar_ticket(request):
    return _resposta(receber_ticket, request)


@never_cache
@require_POST
@requer("apontar", escrita=True)
def ler_placa(request):
    """Com sinal: lê a placa da foto para pré-preencher o campo (não grava
    nada — a foto vai junto do apontamento)."""
    from apontamento.placa import abrir_imagem, ler_placa as ler
    if not request.FILES.get("foto"):
        return JsonResponse({"detail": "Foto não enviada."}, status=400)
    try:
        placa, conf = ler(abrir_imagem(request.FILES["foto"]))
    except ValueError as e:
        return JsonResponse({"detail": str(e)}, status=400)
    return JsonResponse({"placa": placa or "", "confianca": conf})


def service_worker(request):
    """O service worker na raiz (escopo: o site inteiro), com a lista do que
    guardar e a versão. Sem cache no navegador: a versão nova é vista na
    hora em que muda."""
    texto = (Path(settings.BASE_DIR) / "static" / "sw.js").read_text(encoding="utf-8")
    urls = [estatico(a) for a in ESTATICOS_DO_APP]
    versao = hashlib.sha1("\n".join(urls + [texto]).encode("utf-8")).hexdigest()[:12]
    texto = (texto.replace("__VERSAO__", versao)
             .replace("__ESTATICOS__", json.dumps(urls)))
    resp = HttpResponse(texto, content_type="application/javascript; charset=utf-8")
    resp["Cache-Control"] = "no-cache"
    resp["Service-Worker-Allowed"] = "/"
    return resp


def manifest(request):
    resp = JsonResponse({
        "name": "FS Portal de Campo", "short_name": "Portal de Campo", "lang": "pt-BR",
        "start_url": "/", "scope": "/", "display": "standalone",
        "background_color": "#10241c", "theme_color": "#1B7754",
        "icons": [{"src": static("icone-192.png"), "sizes": "192x192", "type": "image/png"},
                  {"src": static("icone-512.png"), "sizes": "512x512", "type": "image/png",
                   "purpose": "any maskable"}],
    })
    resp["Content-Type"] = "application/manifest+json"
    return resp
