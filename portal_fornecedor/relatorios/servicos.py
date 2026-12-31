"""Regras do fluxo do documento — as views e a ponte só chamam estas funções."""
import base64
import re

from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone

from . import assinatura as conf
from .models import Assinatura, Contestacao, Documento, Evento, Fornecedor

_RE_COMPETENCIA = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
TIPOS_VALIDOS = {t for t, _r in Documento.TIPOS}


class Recusado(Exception):
    """Pedido que não pode ser atendido — a mensagem vai para a tela/ponte."""


def _nome_usuario(user):
    if user is None:
        return ""
    return user.get_username() if hasattr(user, "get_username") else str(user)


def evento(doc, tipo, usuario="", ip="", detalhe=""):
    return Evento.objects.create(documento=doc, tipo=tipo, usuario=usuario[:150], ip=ip[:100],
                                 detalhe=detalhe)


def gravar_fornecedor(d):
    bp = str(d.get("bp") or "").strip()
    if not bp:
        raise Recusado("Fornecedor sem BP.")
    f, _ = Fornecedor.objects.update_or_create(bp=bp, defaults={
        "nome": (d.get("nome") or bp)[:200],
        "documento": re.sub(r"\D", "", d.get("documento") or "")[:14],
        "emails": ", ".join(d.get("emails") or [])[:2000] if isinstance(d.get("emails"), list)
        else (d.get("emails") or ""),
        "ativo": d.get("ativo", True) is not False,
    })
    return f


@transaction.atomic
def publicar(fornecedor_dados, competencia, recorte, documentos, publicado_por=""):
    """
    Publica os documentos do mês de um fornecedor. `documentos`:
    [{tipo, nome_arquivo, exige_assinatura, conteudo_b64}].

    Por (fornecedor, competência, recorte, tipo): conteúdo igual ao da versão
    ativa não muda nada; diferente cria a versão seguinte e a anterior vira
    SUBSTITUIDO (fica no histórico, com a assinatura que tiver).
    """
    if not _RE_COMPETENCIA.match(competencia or ""):
        raise Recusado(f"Competência inválida: {competencia!r} (use AAAA-MM).")
    if not documentos:
        raise Recusado("Nenhum documento para publicar.")
    f = gravar_fornecedor(fornecedor_dados)
    recorte = (recorte or "")[:200]
    agora = timezone.now()
    saida = []
    for d in documentos:
        tipo = d.get("tipo")
        if tipo not in TIPOS_VALIDOS:
            raise Recusado(f"Tipo de documento inválido: {tipo!r}.")
        try:
            conteudo = base64.b64decode(d.get("conteudo_b64") or "", validate=True)
        except (ValueError, TypeError):
            raise Recusado(f"{tipo}: conteúdo não é base64.")
        if not conteudo.startswith(b"%PDF-"):
            raise Recusado(f"{tipo}: o conteúdo não é PDF.")
        h = conf.sha256(conteudo)
        atual = (Documento.objects.select_for_update()
                 .filter(fornecedor=f, competencia=competencia, recorte=recorte, tipo=tipo,
                         substituido_em__isnull=True).first())
        if atual is not None and atual.sha256 == h:
            saida.append({"tipo": tipo, "id": atual.pk, "versao": atual.versao,
                          "situacao": atual.situacao, "novo": False, "substituiu": None})
            continue
        substituiu = None
        versao = 1
        if atual is not None:
            substituiu = {"id": atual.pk, "versao": atual.versao, "situacao": atual.situacao}
            versao = atual.versao + 1
            atual.marcar(Documento.SUBSTITUIDO, substituido_em=agora)
            evento(atual, Evento.SUBSTITUIDO, publicado_por, detalhe=f"Nova versão {versao}.")
        else:
            ultima = (Documento.objects.filter(fornecedor=f, competencia=competencia, recorte=recorte,
                                               tipo=tipo).order_by("-versao").first())
            versao = (ultima.versao + 1) if ultima else 1
        nome = (d.get("nome_arquivo") or f"{tipo}.pdf")[:200]
        novo = Documento(fornecedor=f, competencia=competencia, recorte=recorte, tipo=tipo,
                         versao=versao, nome_arquivo=nome, sha256=h, tamanho=len(conteudo),
                         exige_assinatura=bool(d.get("exige_assinatura")),
                         publicado_por=publicado_por[:150])
        novo.arquivo.save(nome, ContentFile(conteudo), save=False)
        novo.marcar(Documento.DISPONIVEL)
        evento(novo, Evento.PUBLICADO, publicado_por,
               detalhe=f"Versão {versao}" + (f" (substitui a {versao - 1})" if substituiu else ""))
        saida.append({"tipo": tipo, "id": novo.pk, "versao": versao, "situacao": novo.situacao,
                      "novo": True, "substituiu": substituiu})
    return f, saida


def marcar_visto(doc, user, ip=""):
    """Primeira abertura pelo FORNECEDOR. A equipe olhando não conta."""
    perfil = getattr(user, "perfil", None)
    if perfil is None or perfil.equipe or not doc.ativo:
        return
    with transaction.atomic():
        d = Documento.objects.select_for_update().get(pk=doc.pk)
        if d.situacao == Documento.DISPONIVEL:
            agora = timezone.now()
            d.marcar(Documento.VISTO, visto_em=agora,
                     concluido_em=None if d.exige_assinatura else agora)
            evento(d, Evento.VISTO, _nome_usuario(user), ip)
        else:
            evento(d, Evento.BAIXADO, _nome_usuario(user), ip)
    doc.refresh_from_db()


def verificar_pode_assinar(doc):
    """Levanta Recusado se o documento não aceita assinatura agora. Mesma
    regra para o PDF enviado e para a assinatura no portal."""
    if not doc.ativo:
        raise Recusado("Este documento foi substituído por uma versão nova. Assine a versão atual.")
    if not doc.exige_assinatura:
        raise Recusado("Este documento não pede assinatura.")
    if doc.situacao == Documento.ASSINADO:
        raise Recusado("Este documento já está assinado.")
    if doc.situacao == Documento.EM_ANALISE:
        raise Recusado("Já há uma assinatura em análise pela equipe da FS.")


def receber_assinatura(doc, user, nome_arquivo, dados, ip="", navegador="", forma=Assinatura.ARQUIVO):
    """Guarda o PDF assinado, confere e atualiza o documento. Devolve a Assinatura."""
    verificar_pode_assinar(doc)
    with doc.arquivo.open("rb") as fh:
        publicado = fh.read()
    r = conf.conferir(publicado, dados, doc.fornecedor.documento)
    usuario = _nome_usuario(user)
    with transaction.atomic():
        d = Documento.objects.select_for_update().get(pk=doc.pk)
        a = Assinatura(documento=d, nome_arquivo=(nome_arquivo or "assinado.pdf")[:200],
                       sha256=conf.sha256(dados), tamanho=len(dados), enviado_por=user,
                       ip=ip[:100], navegador=(navegador or "")[:300], situacao=r.situacao,
                       motivo=r.motivo, verificacao=r.detalhes, signatario_nome=r.signatario_nome[:300],
                       signatario_cpf=r.cpf, signatario_cnpj=r.cnpj, emissor=r.emissor[:300],
                       assinado_em=r.assinado_em, forma=forma)
        a.arquivo.save(a.nome_arquivo, ContentFile(dados), save=False)
        a.save()
        quem = f"{r.signatario_nome} ({r.cnpj or r.cpf})" if r.signatario_nome else ""
        evento(d, Evento.ASSINATURA_ENVIADA, usuario, ip,
               detalhe=("Assinado no portal com o certificado digital · " if forma == Assinatura.PORTAL else "")
               + a.nome_arquivo)
        if r.situacao == Assinatura.VALIDA:
            d.marcar(Documento.ASSINADO, concluido_em=timezone.now())
            evento(d, Evento.ASSINATURA_VALIDA, usuario, ip, detalhe=quem)
        elif r.situacao == Assinatura.EM_ANALISE:
            d.marcar(Documento.EM_ANALISE)
            evento(d, Evento.ASSINATURA_ANALISE, usuario, ip, detalhe=r.motivo)
        else:
            evento(d, Evento.ASSINATURA_RECUSADA, usuario, ip, detalhe=r.motivo)
    doc.refresh_from_db()
    return a


def decidir_analise(assinatura, aprovar, user, motivo=""):
    """Equipe decide a assinatura EM_ANALISE."""
    with transaction.atomic():
        a = Assinatura.objects.select_for_update().select_related("documento").get(pk=assinatura.pk)
        if a.situacao != Assinatura.EM_ANALISE:
            raise Recusado("Esta assinatura já foi decidida.")
        d = a.documento
        if not d.ativo:
            raise Recusado("O documento foi substituído por uma versão nova.")
        if not aprovar and not (motivo or "").strip():
            raise Recusado("Diga o motivo da reprovação — o fornecedor vai ler.")
        agora, quem = timezone.now(), _nome_usuario(user)
        a.situacao = Assinatura.VALIDA if aprovar else Assinatura.RECUSADA
        a.decidido_por, a.decidido_em = quem, agora
        if motivo:
            a.motivo = (a.motivo + "\n" if a.motivo else "") + f"Equipe: {motivo.strip()}"
        a.save()
        if aprovar:
            d.marcar(Documento.ASSINADO, concluido_em=agora)
            evento(d, Evento.ASSINATURA_APROVADA, quem, detalhe=motivo)
        else:
            d.marcar(Documento.VISTO)
            evento(d, Evento.ASSINATURA_REPROVADA, quem, detalhe=motivo)
    return a


def contestar(doc, user, texto, ip=""):
    texto = (texto or "").strip()
    if len(texto) < 10:
        raise Recusado("Explique o que não confere (pelo menos uma frase).")
    if not doc.ativo:
        raise Recusado("Este documento foi substituído por uma versão nova.")
    if doc.situacao in (Documento.ASSINADO, Documento.EM_ANALISE):
        raise Recusado("Documento já assinado ou com assinatura em análise.")
    with transaction.atomic():
        d = Documento.objects.select_for_update().get(pk=doc.pk)
        c = Contestacao.objects.create(documento=d, texto=texto[:5000], autor=user)
        d.marcar(Documento.CONTESTADO, concluido_em=None)
        evento(d, Evento.CONTESTADO, _nome_usuario(user), ip, detalhe=texto[:500])
    doc.refresh_from_db()
    return c


def responder(contestacao, user, resposta):
    """Equipe responde. O documento volta para o fornecedor (Visto): ele assina
    ou contesta de novo. Se a resposta é "vamos corrigir", a FS republica e a
    versão nova substitui esta."""
    resposta = (resposta or "").strip()
    if not resposta:
        raise Recusado("Escreva a resposta.")
    with transaction.atomic():
        c = Contestacao.objects.select_for_update().select_related("documento").get(pk=contestacao.pk)
        if c.respondido_em:
            raise Recusado("Esta contestação já foi respondida.")
        quem = _nome_usuario(user)
        c.resposta, c.respondido_por, c.respondido_em = resposta[:5000], quem, timezone.now()
        c.save()
        d = c.documento
        if d.ativo and d.situacao == Documento.CONTESTADO:
            d.marcar(Documento.VISTO,
                     concluido_em=None if d.exige_assinatura else timezone.now())
        evento(d, Evento.RESPONDIDO, quem, detalhe=resposta[:500])
    return c
