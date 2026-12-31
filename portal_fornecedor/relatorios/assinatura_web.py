"""
Assinar no portal com o certificado A1 (29/11/2026).

O navegador não acessa os certificados instalados no Windows; quem assina
aqui escolhe o arquivo .pfx/.p12 e digita a senha. A chave privada NUNCA sai
do navegador: a assinatura é feita em duas etapas.

1. preparar — o navegador manda só o certificado (público). O servidor
   acrescenta ao PDF publicado uma página de assinatura (o relatório fica
   intacto no começo do arquivo, como a conferência exige), reserva o campo
   da assinatura PAdES e devolve os "atributos assinados" (DER) a assinar.
2. concluir — o navegador assina esses atributos com a chave do .pfx
   (RSA, SHA-256) e manda a assinatura. O servidor confere que ela bate com
   o certificado, encaixa no PDF e entrega o resultado à MESMA conferência
   do PDF enviado (servicos.receber_assinatura): só vira "assinado" sozinho
   com cadeia ICP-Brasil e o CNPJ/CPF do fornecedor.

Levantamento de 29/11/2026: os relatórios assinados em 2026 usaram todos
certificado A1, pelo Adobe — é o caso que esta tela cobre. Token A3 e
certificado em nuvem continuam pelo "Assinar no Adobe" (baixar e enviar).
"""
import asyncio
import base64
import io
import secrets
from datetime import timedelta

from django.utils import timezone

from . import servicos
from .models import Assinatura, PreparoAssinatura

VALIDADE = timedelta(minutes=15)
CAMPO = "AssinaturaFornecedor"
# Carimbo no estilo do Adobe, que é o que os fornecedores já conhecem.
TEXTO_CARIMBO = "Assinado de forma digital por %(signer)s\nDados: %(data)s"


class Falha(Exception):
    """Erro que vai para a tela, em português."""


def _certificados(lista_b64):
    from asn1crypto import x509
    if not lista_b64 or not isinstance(lista_b64, list):
        raise Falha("O certificado não veio. Escolha o arquivo do certificado de novo.")
    try:
        certs = [x509.Certificate.load(base64.b64decode(c)) for c in lista_b64[:10]]
    except Exception:   # noqa: BLE001 — qualquer coisa que não seja certificado
        raise Falha("O arquivo escolhido não traz um certificado digital válido.")
    titular = certs[0]
    if titular.public_key.algorithm != "rsa":
        raise Falha("Este tipo de certificado não é aceito para assinar aqui. Use o \"Assinar no Adobe\".")
    agora = timezone.now()
    validade = titular["tbs_certificate"]["validity"]
    if validade["not_after"].native < agora:
        raise Falha(f"O certificado venceu em {timezone.localtime(validade['not_after'].native):%d/%m/%Y}. "
                    "Renove o certificado com a sua certificadora.")
    if validade["not_before"].native > agora:
        raise Falha("O certificado ainda não está válido.")
    return certs


def _caixa(largura):
    """Retângulo do carimbo na página de assinatura (cabe em retrato e paisagem)."""
    return (48, 136, min(largura - 48, 596), 208)


def _pagina_assinatura(doc, largura, altura):
    """PDF de uma página: o que foi assinado e o espaço do carimbo."""
    from reportlab.lib.colors import HexColor
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(largura, altura))
    c.setTitle("Página de assinatura digital")
    x, y = 48, altura - 64
    c.setFont("Helvetica-Bold", 15)
    c.drawString(x, y, "Página de assinatura digital")
    c.setFont("Helvetica", 10)
    c.setFillColor(HexColor("#555555"))
    linhas = [
        f"Documento: {doc.get_tipo_display()} — {doc.rotulo_competencia} (versão {doc.versao})",
        f"Fornecedor: {doc.fornecedor.nome} · BP {doc.fornecedor.bp}",
        f"Arquivo publicado: {doc.nome_arquivo}",
        f"Publicado pela FS em {timezone.localtime(doc.publicado_em):%d/%m/%Y %H:%M}" if doc.publicado_em else "",
        f"SHA-256 do arquivo publicado: {doc.sha256}",
        "",
        "Assinado no Portal do Fornecedor da FS com o certificado digital abaixo. As páginas anteriores",
        "são o relatório publicado, sem nenhuma alteração; a assinatura cobre o arquivo inteiro.",
    ]
    for linha in linhas:
        y -= 16
        c.drawString(x, y, linha)
    c.setStrokeColor(HexColor("#BBBBBB"))
    x1, y1, x2, y2 = _caixa(largura)
    c.rect(x1 - 6, y1 - 6, x2 - x1 + 12, y2 - y1 + 12, stroke=1, fill=0)     # moldura do carimbo
    c.showPage()
    c.save()
    return buf.getvalue()


def _medidas_ultima_pagina(publicado):
    from pyhanko.pdf_utils.reader import PdfFileReader
    try:
        r = PdfFileReader(io.BytesIO(publicado), strict=False)
        ref, _res = r.find_page_for_modification(-1)
        mb = [float(v) for v in ref.get_object()["/MediaBox"]]
        return mb[2] - mb[0], mb[3] - mb[1]
    except Exception:   # noqa: BLE001 — MediaBox herdada ou estranha: A4 paisagem
        return 842.0, 595.0


async def _preparar_pdf(doc, publicado, certs):
    from asn1crypto import cms  # noqa: F401  (garante o módulo carregado)
    from pyhanko.pdf_utils import generic
    from pyhanko.pdf_utils.font.basic import SimpleFontEngineFactory
    from pyhanko.pdf_utils.incremental_writer import IncrementalPdfFileWriter
    from pyhanko.pdf_utils.layout import AxisAlignment, Margins, SimpleBoxLayoutRule
    from pyhanko.pdf_utils.text import TextBoxStyle
    from pyhanko.pdf_utils.reader import PdfFileReader
    from pyhanko.sign import fields, signers
    from pyhanko.stamp import TextStampStyle
    from pyhanko_certvalidator.registry import SimpleCertificateStore

    largura, altura = _medidas_ultima_pagina(publicado)
    w = IncrementalPdfFileWriter(io.BytesIO(publicado), strict=False)
    pagina_pdf = PdfFileReader(io.BytesIO(_pagina_assinatura(doc, largura, altura)))
    xobj = w.import_page_as_xobject(pagina_pdf, 0)
    nome = generic.pdf_name
    pagina = generic.DictionaryObject({
        nome("/Type"): nome("/Page"),
        nome("/MediaBox"): generic.ArrayObject([generic.FloatObject(v) for v in (0, 0, largura, altura)]),
        nome("/Resources"): generic.DictionaryObject({
            nome("/XObject"): generic.DictionaryObject({nome("/Pg"): xobj})}),
        nome("/Contents"): w.add_object(generic.StreamObject(stream_data=b"q /Pg Do Q")),
    })
    w.insert_page(pagina)
    fields.append_signature_field(w, fields.SigFieldSpec(CAMPO, on_page=-1, box=_caixa(largura)))

    titular = certs[0]
    tamanho = titular.public_key.bit_size // 8
    signer = signers.ExternalSigner(signing_cert=titular, cert_registry=SimpleCertificateStore.from_certs(certs),
                                    signature_value=bytes(tamanho))
    meta = signers.PdfSignatureMetadata(field_name=CAMPO, md_algorithm="sha256",
                                        subfilter=fields.SigSeedSubFilter.PADES,
                                        reason="Concordo com o relatório publicado pela FS",
                                        location="Portal do Fornecedor FS")
    # Helvetica (a Courier padrão do pyHanko parece máquina de escrever);
    # acentos da razão social ("SÃO JOSÉ") saem certos — conferido.
    estilo = TextStampStyle(
        stamp_text=TEXTO_CARIMBO, border_width=0,
        text_box_style=TextBoxStyle(font=SimpleFontEngineFactory("Helvetica", 0.52), font_size=13, leading=18),
        inner_content_layout=SimpleBoxLayoutRule(x_align=AxisAlignment.ALIGN_MIN, y_align=AxisAlignment.ALIGN_MID,
                                                 margins=Margins(left=14, right=14)))
    ps = signers.PdfSigner(meta, signer=signer, stamp_style=estilo)
    agora = timezone.localtime()
    data = agora.strftime("%Y.%m.%d %H:%M:%S ") + agora.strftime("%z")[:3] + "'" + agora.strftime("%z")[3:] + "'"
    prep, _tbs, output = await ps.async_digest_doc_for_signing(w, appearance_text_params={"data": data})
    atributos = await signer.signed_attrs(prep.document_digest, "sha256", use_pades=True)
    return prep, output.getvalue(), atributos.dump()


def preparar(doc, user, certificados_b64):
    """Passo 1. Devolve {token, atributos (base64), titular}."""
    servicos.verificar_pode_assinar(doc)
    certs = _certificados(certificados_b64)
    PreparoAssinatura.objects.filter(criado_em__lt=timezone.now() - VALIDADE).delete()
    with doc.arquivo.open("rb") as fh:
        publicado = fh.read()
    prep, pdf, atributos = asyncio.run(_preparar_pdf(doc, publicado, certs))
    p = PreparoAssinatura.objects.create(
        token=secrets.token_urlsafe(32), documento=doc, usuario=user, pdf=pdf, atributos=atributos,
        certificados=[base64.b64encode(c.dump()).decode() for c in certs], digest=prep.document_digest,
        regiao_inicio=prep.reserved_region_start, regiao_fim=prep.reserved_region_end)
    return {"token": p.token, "atributos": base64.b64encode(atributos).decode(),
            "titular": certs[0].subject.native.get("common_name", "")}


def _conferir_assinatura(cert, atributos, assinatura):
    """A assinatura feita no navegador bate com o certificado? (RSA PKCS#1 v1.5, SHA-256)."""
    from cryptography import x509
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding
    chave = x509.load_der_x509_certificate(cert.dump()).public_key()
    try:
        chave.verify(assinatura, atributos, padding.PKCS1v15(), hashes.SHA256())
    except InvalidSignature:
        raise Falha("A assinatura não confere com o certificado escolhido. Tente de novo.")


async def _concluir_pdf(p, certs, assinatura):
    from asn1crypto import cms
    from pyhanko.sign import signers
    from pyhanko.sign.signers.pdf_byterange import PreparedByteRangeDigest
    from pyhanko.sign.signers.pdf_signer import PdfTBSDocument
    from pyhanko_certvalidator.registry import SimpleCertificateStore

    signer = signers.ExternalSigner(signing_cert=certs[0], cert_registry=SimpleCertificateStore.from_certs(certs),
                                    signature_value=assinatura)
    cms_assinatura = await signer.async_sign_prescribed_attributes(
        "sha256", signed_attrs=cms.CMSAttributes.load(bytes(p.atributos)))
    prep = PreparedByteRangeDigest(document_digest=bytes(p.digest), reserved_region_start=p.regiao_inicio,
                                   reserved_region_end=p.regiao_fim)
    saida = io.BytesIO(bytes(p.pdf))
    await PdfTBSDocument.async_finish_signing(saida, prepared_digest=prep, signature_cms=cms_assinatura)
    return saida.getvalue()


def concluir(doc, user, token, assinatura_b64, ip="", navegador=""):
    """Passo 2. Encaixa a assinatura e confere. Devolve a Assinatura."""
    from asn1crypto import x509
    p = (PreparoAssinatura.objects.filter(token=token or "", documento=doc, usuario=user,
                                          criado_em__gte=timezone.now() - VALIDADE).first())
    if p is None:
        raise Falha("A preparação da assinatura expirou. Clique em Assinar de novo.")
    try:
        assinatura = base64.b64decode(assinatura_b64 or "", validate=True)
    except ValueError:
        raise Falha("A assinatura não veio completa. Tente de novo.")
    certs = [x509.Certificate.load(base64.b64decode(c)) for c in p.certificados]
    _conferir_assinatura(certs[0], bytes(p.atributos), assinatura)
    pdf = asyncio.run(_concluir_pdf(p, certs, assinatura))
    p.delete()
    base = (doc.nome_arquivo or "relatorio.pdf").rsplit(".", 1)[0]
    return servicos.receber_assinatura(doc, user, f"{base}_ASSINADO.pdf", pdf, ip=ip, navegador=navegador,
                                       forma=Assinatura.PORTAL)
