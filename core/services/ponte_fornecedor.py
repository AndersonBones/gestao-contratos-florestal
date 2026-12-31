"""
Ponte entre o app desktop e o Portal do Fornecedor (portal_fornecedor/ no
repositório) — o mesmo desenho da ponte do Portal de Campo
(core/services/ponte_online.py): a base fica na rede da FS, que a internet não
alcança, então é sempre o DESKTOP que chama, por HTTPS, com uma chave secreta.

  desktop ── POST /api/ponte/publicar ──────────► portal   (PDFs do mês de um fornecedor)
  desktop ◄─ GET  /api/ponte/situacao?depois_de ─ portal   (visto, assinado, contestado...)
  desktop ◄─ GET  /api/ponte/assinatura/<id> ──── portal   (PDF assinado → pasta da rede)
  desktop ── POST /api/ponte/convite ───────────► portal   (link de primeiro acesso)

Configuração (a primeira que existir):
  - variáveis BIOMASSA_PORTAL_FORNECEDOR_URL e BIOMASSA_PORTAL_FORNECEDOR_TOKEN;
  - portal_fornecedor.json na pasta da base da rede: {"url": "...", "token": "..."}.
Sem URL a ponte fica desligada (o botão avisa).

A chave NUNCA vai no código nem no repositório.
"""
import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path

from django.conf import settings
from django.db import transaction
from django.utils.dateparse import parse_datetime

from core.services.ponte_online import FalhaPonte, PonteDesligada, _chamar, contexto_tls

_TIMEOUT_S = 120

# Que documento pede assinatura. Decisão do usuário (26/11/2026): todos.
# Tipo novo que não esteja aqui também pede (ver o .get em publicar):
# na dúvida, cobra a assinatura em vez de dar por ciente.
EXIGE_ASSINATURA = {"FATURAMENTO": True, "FINANCEIRO": True, "BONIFICACAO": True}

ARQUIVO_CONFIG = "portal_fornecedor.json"


def _pasta_base():
    base = settings.DATABASES.get("rede", settings.DATABASES["default"])["NAME"]
    return Path(str(base)).parent


def _ler_url_token():
    """(url, token) como estão configurados — qualquer um pode vir vazio.
    Levanta FalhaPonte se o portal_fornecedor.json estiver ilegível."""
    url = os.environ.get("BIOMASSA_PORTAL_FORNECEDOR_URL", "").strip()
    token = os.environ.get("BIOMASSA_PORTAL_FORNECEDOR_TOKEN", "").strip()
    if not url:
        arq = _pasta_base() / ARQUIVO_CONFIG
        if arq.exists():
            try:
                cfg = json.loads(arq.read_text(encoding="utf-8"))
            except (OSError, ValueError) as e:
                raise FalhaPonte(f"{ARQUIVO_CONFIG} inválido: {e}")
            url, token = (cfg.get("url") or "").strip(), (cfg.get("token") or "").strip()
    return url.rstrip("/"), token


def chave_portal(url):
    """Qual portal é este, para o espelho: o endereço sem a barra final, em
    minúsculas. O espelho guarda isso em cada linha porque o `id` e o `seq` são
    do portal — num portal de teste (127.0.0.1) e no de verdade os números se
    repetem, e misturar os dois trocaria a situação de um fornecedor pela de
    outro e faria o cursor pular o que o portal novo ainda tem a mandar."""
    return (url or "").strip().rstrip("/").lower()


def portal_atual():
    """chave_portal do portal configurado agora, ou None sem portal."""
    url = url_portal()
    return chave_portal(url) if url else None


def configuracao():
    """{"url", "token"}; levanta PonteDesligada sem URL e FalhaPonte sem chave."""
    url, token = _ler_url_token()
    if not url:
        raise PonteDesligada("Portal do Fornecedor não configurado "
                             f"({ARQUIVO_CONFIG} na pasta da base ou BIOMASSA_PORTAL_FORNECEDOR_URL).")
    if not token:
        raise FalhaPonte("Falta a chave do Portal do Fornecedor (BIOMASSA_PORTAL_FORNECEDOR_TOKEN).")
    return {"url": url, "token": token}


def pasta_assinados():
    """Onde o PDF assinado é arquivado: junto da base, na rede."""
    return _pasta_base() / "Portal do Fornecedor" / "Assinados"


def dados_fornecedor(fornecedor):
    from core.services import contatos
    return {"bp": str(fornecedor.bp or "").strip(), "nome": fornecedor.nome,
            "documento": re.sub(r"\D", "", fornecedor.cnpj_cpf or ""),
            "emails": contatos.emails_do_fornecedor(fornecedor),
            "ativo": (fornecedor.status or "Ativo") != "Inativo"}


# ── Publicar ─────────────────────────────────────────────────────────────────

def publicar(fornecedor, competencia, recorte, documentos, usuario="", cfg=None):
    """
    `documentos`: [(tipo, nome_arquivo, bytes_do_pdf)]. Devolve a resposta do
    portal ({documentos: [{tipo, id, versao, novo, substituiu}], tem_usuario})
    e já traz a situação atualizada para o espelho local.
    """
    import base64
    cfg = cfg or configuracao()
    corpo = {
        "fornecedor": dados_fornecedor(fornecedor), "competencia": competencia,
        "recorte": recorte or "", "publicado_por": usuario or "",
        "documentos": [{"tipo": t, "nome_arquivo": n, "exige_assinatura": EXIGE_ASSINATURA.get(t, True),
                        "conteudo_b64": base64.b64encode(dados).decode("ascii")}
                       for t, n, dados in documentos],
    }
    r = _chamar("POST", "/api/ponte/publicar", corpo, cfg=cfg)
    sincronizar(cfg=cfg, baixar=False)
    return r


# ── Situação (portal → desktop) ──────────────────────────────────────────────

def _cursor(portal):
    """Até onde já se buscou DESTE portal (o seq de outro não vale aqui)."""
    from django.db.models import Max
    from core.db_router import alias_escrita
    from core.models import PublicacaoPortal
    return (PublicacaoPortal.objects.using(alias_escrita()).filter(portal=portal)
            .aggregate(m=Max("seq_portal"))["m"] or 0)


def _dt(v):
    return parse_datetime(v) if v else None


def gravar_situacao(lista, portal):
    """Grava no espelho o que veio do portal `portal` (chave_portal). Documento
    de BP que o desktop não conhece é ignorado (não deveria acontecer: quem
    publica é o desktop)."""
    from core.db_router import alias_escrita
    from core.models import Fornecedor, PublicacaoPortal
    alias = alias_escrita()
    bps = {d["bp"] for d in lista}
    forn = {f.bp: f for f in Fornecedor.objects.using(alias).filter(bp__in=bps)}
    gravados = 0
    with transaction.atomic(using=alias):
        for d in lista:
            f = forn.get(d["bp"])
            if f is None:
                continue
            a = d.get("assinatura") or {}
            c = d.get("contestacao") or {}
            PublicacaoPortal.objects.using(alias).update_or_create(portal=portal, portal_id=d["id"], defaults={
                "fornecedor": f, "competencia": d["competencia"], "recorte": d.get("recorte") or "",
                "tipo": d["tipo"], "versao": d.get("versao") or 1,
                "nome_arquivo": d.get("nome_arquivo") or "", "sha256": d.get("sha256") or "",
                "exige_assinatura": bool(d.get("exige_assinatura")), "situacao": d["situacao"],
                "publicado_em": _dt(d.get("publicado_em")), "visto_em": _dt(d.get("visto_em")),
                "concluido_em": _dt(d.get("concluido_em")),
                "substituido_em": _dt(d.get("substituido_em")),
                "signatario": " · ".join(filter(None, [a.get("signatario"), a.get("cnpj") or a.get("cpf")])),
                "assinatura_portal_id": a.get("id"),
                "contestacao": "" if not c else (c.get("texto") or "")
                + (f"\n\nResposta FS: {c['resposta']}" if c.get("resposta") else ""),
                "seq_portal": d["seq"],
            })
            gravados += 1
    return gravados


def _baixar(caminho, cfg):
    req = urllib.request.Request(cfg["url"] + caminho, headers={"Authorization": f"Bearer {cfg['token']}"})
    try:
        with urllib.request.urlopen(req, timeout=_TIMEOUT_S, context=contexto_tls()) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        raise FalhaPonte(f"GET {caminho}: HTTP {e.code}")
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise FalhaPonte(f"GET {caminho}: sem conexão com o Portal do Fornecedor ({e})")


def _nome_seguro(texto):
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", texto or "").strip() or "assinado.pdf"


def baixar_assinados(cfg=None):
    """Arquiva na rede o PDF assinado de cada publicação assinada que ainda não
    tem arquivo local — só as DESTE portal (o id da assinatura é de lá).
    Falha de um não impede os outros."""
    from core.db_router import alias_escrita
    from core.models import PublicacaoPortal
    alias = alias_escrita()
    cfg = cfg or configuracao()
    pendentes = (PublicacaoPortal.objects.using(alias).select_related("fornecedor")
                 .filter(portal=chave_portal(cfg["url"]), situacao="ASSINADO",
                         assinatura_portal_id__isnull=False, arquivo_assinado=""))
    if not pendentes.exists():
        return 0, []
    feitos, erros = 0, []
    for p in pendentes:
        try:
            dados = _baixar(f"/api/ponte/assinatura/{p.assinatura_portal_id}", cfg)
            pasta = pasta_assinados() / p.competencia
            pasta.mkdir(parents=True, exist_ok=True)
            base = Path(_nome_seguro(p.nome_arquivo)).stem
            destino = pasta / f"{base}_v{p.versao}_ASSINADO.pdf"
            destino.write_bytes(dados)
            PublicacaoPortal.objects.using(alias).filter(pk=p.pk).update(arquivo_assinado=str(destino))
            feitos += 1
        except (FalhaPonte, OSError) as e:
            erros.append(f"{p.fornecedor.nome} {p.competencia}: {e}")
    return feitos, erros


def sincronizar(cfg=None, baixar=True):
    """Traz tudo o que mudou no portal desde o último seq. {"atualizados", "arquivados", "erros"}."""
    cfg = cfg or configuracao()
    portal = chave_portal(cfg["url"])
    total = 0
    for _ in range(200):                 # trava contra laço infinito
        r = _chamar("GET", f"/api/ponte/situacao?depois_de={_cursor(portal)}", cfg=cfg)
        lista = r.get("documentos") or []
        total += gravar_situacao(lista, portal)
        if not r.get("tem_mais") or not lista:
            break
    feitos, erros = baixar_assinados(cfg) if baixar else (0, [])
    return {"atualizados": total, "arquivados": feitos, "erros": erros}


# ── Convite ──────────────────────────────────────────────────────────────────

def convidar(fornecedor, nome, email, usuario="", cfg=None, enviar=False):
    """Gera no portal o link de primeiro acesso. Com enviar, o PORTAL manda o
    e-mail com o link. {"url", "expira_em", "enviado", "erro_envio"} — portal
    antigo não devolve "enviado" (= não mandou)."""
    return _chamar("POST", "/api/ponte/convite", {
        "fornecedor": dados_fornecedor(fornecedor), "nome": nome, "email": email,
        "criado_por": usuario or "", "enviar": bool(enviar)}, cfg=cfg or configuracao())


def url_portal():
    """Endereço configurado (sem a chave) — o link abre mesmo sem a chave da ponte."""
    try:
        return _ler_url_token()[0] or None
    except FalhaPonte:
        return None


def _arquivo_url_local():
    """Último endereço lido do portal_fornecedor.json, guardado NESTA máquina
    (só o endereço; a chave nunca sai do F:)."""
    return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "Biomassa" / "portal_fornecedor_url.txt"


def url_para_abrir(sem_rede=False):
    """Endereço para o botão "↗ Portal do Fornecedor" — abre também sem o F:
    (09/12/2026, como o Portal de Campo). Ordem: variável → portal_fornecedor.json
    na pasta da base (pulado com `sem_rede`) → o último lido nesta máquina.
    None se esta máquina nunca viu o endereço. Não muda url_portal(), que o
    espelho usa para saber de qual portal é cada situação."""
    url = os.environ.get("BIOMASSA_PORTAL_FORNECEDOR_URL", "").strip().rstrip("/")
    if url:
        return url
    local = _arquivo_url_local()
    if not sem_rede:
        try:
            url = _ler_url_token()[0]
        except (FalhaPonte, OSError):
            url = ""
        if url:
            try:
                if not local.is_file() or local.read_text(encoding="utf-8").strip() != url:
                    local.parent.mkdir(parents=True, exist_ok=True)
                    local.write_text(url, encoding="utf-8")
            except OSError:
                pass
            return url
    try:
        return local.read_text(encoding="utf-8").strip().rstrip("/") or None
    except OSError:
        return None


__all__ = ["FalhaPonte", "PonteDesligada", "publicar", "sincronizar", "convidar", "configuracao",
           "url_portal", "url_para_abrir", "portal_atual", "chave_portal", "EXIGE_ASSINATURA"]
