"""
Conferência do PDF assinado que o fornecedor devolve.

O fornecedor baixa o relatório, assina no computador dele com o certificado
digital ICP-Brasil (Adobe, Assinador SERPRO, o programa do token...) e envia o
PDF assinado. A assinatura PAdES é ACRESCENTADA ao fim do arquivo (salvamento
incremental), então o PDF publicado tem de ser, byte a byte, o COMEÇO do PDF
assinado — é assim que se prova que ele assinou exatamente o que a FS publicou,
e não uma cópia editada.

Só vira VALIDA (aceita sozinha) quando TUDO se confirma:
  1. é PDF e tem assinatura digital;
  2. o publicado é o começo do assinado e a assinatura cobre o publicado inteiro;
  3. a assinatura está íntegra e confere criptograficamente (pyHanko);
  4. o certificado encadeia numa AC Raiz da ICP-Brasil;
  5. o CNPJ (ou CPF, se o fornecedor é pessoa física) do certificado é o do
     fornecedor — ou a mesma raiz de CNPJ (outra filial da mesma empresa).

Sem assinatura nenhuma, ou assinatura quebrada → RECUSADA (o fornecedor vê o
motivo na hora e envia de novo). Qualquer outra dúvida — arquivo regravado,
certificado de pessoa física num fornecedor PJ (representante), cadeia não
confirmada, erro inesperado na conferência — vira EM_ANALISE: a equipe olha e
decide. Nunca se aceita por omissão.
"""
import hashlib
import io
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

from django.conf import settings

log = logging.getLogger("relatorios.assinatura")

VALIDA, EM_ANALISE, RECUSADA = "VALIDA", "EM_ANALISE", "RECUSADA"

_RE_BYTERANGE = re.compile(rb"/ByteRange\s*\[\s*(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s*\]")

# OIDs do "otherName" dos certificados ICP-Brasil (DOC-ICP-04).
OID_PF_DADOS = "2.16.76.1.3.1"        # e-CPF: nascimento(8) + CPF(11) + ...
OID_PJ_RESPONSAVEL = "2.16.76.1.3.4"  # e-CNPJ: dados do responsável: nascimento(8) + CPF(11) + ...
OID_PJ_CNPJ = "2.16.76.1.3.3"         # e-CNPJ: CNPJ(14)


@dataclass
class Resultado:
    situacao: str
    motivo: str = ""
    signatario_nome: str = ""
    cpf: str = ""
    cnpj: str = ""
    emissor: str = ""
    assinado_em: object = None
    detalhes: dict = field(default_factory=dict)


def sha256(dados):
    return hashlib.sha256(dados).hexdigest()


def faixas_assinadas(pdf):
    """[(a, b, c, d), ...] dos /ByteRange do arquivo, na ordem em que aparecem."""
    return [tuple(int(x) for x in m.groups()) for m in _RE_BYTERANGE.finditer(pdf)]


def cobre_publicado(br, tamanho_publicado, tamanho_enviado):
    """A faixa assinada começa no byte 0 e o primeiro trecho vai pelo menos
    até o fim do publicado (o /Contents da assinatura vem DEPOIS dele)."""
    a, b, c, d = br
    return a == 0 and b >= tamanho_publicado and c + d <= tamanho_enviado


def _so_digitos(texto):
    return re.sub(r"\D", "", texto or "")


def conteudo_primitivo(der):
    """Conteúdo do primeiro valor primitivo dentro de um TLV DER (desce pelos
    construídos, como a tag explícita [0] do otherName). Sem dependência."""
    i = 0
    while i < len(der):
        tag = der[i]
        i += 1
        if tag & 0x1F == 0x1F:              # tag longa
            while i < len(der) and der[i] & 0x80:
                i += 1
            i += 1
        if i >= len(der):
            return b""
        n = der[i]
        i += 1
        if n & 0x80:
            k = n & 0x7F
            n = int.from_bytes(der[i:i + k], "big")
            i += k
        if tag & 0x20:                      # construído: o conteúdo é outro TLV
            continue
        return der[i:i + n]
    return b""


def identidade_icp(cert):
    """(nome, cpf, cnpj, emissor) de um certificado ICP-Brasil (asn1crypto)."""
    nome = cpf = cnpj = ""
    try:
        nome = cert.subject.native.get("common_name", "") or ""
    except Exception:   # noqa: BLE001 — certificado estranho: segue sem nome
        pass
    try:
        emissor = cert.issuer.human_friendly
    except Exception:   # noqa: BLE001
        emissor = ""
    try:
        san = cert.subject_alt_name_value
    except Exception:   # noqa: BLE001
        san = None
    for gn in (san or []):
        if gn.name != "other_name":
            continue
        on = gn.chosen
        oid = on["type_id"].dotted
        dig = _so_digitos(conteudo_primitivo(on["value"].dump()).decode("latin-1", "replace"))
        if oid in (OID_PF_DADOS, OID_PJ_RESPONSAVEL) and len(dig) >= 19 and not cpf:
            cpf = dig[8:19]
        elif oid == OID_PJ_CNPJ and len(dig) >= 14:
            cnpj = dig[:14]
    # Sem otherName: o CN da ICP-Brasil é "NOME:documento".
    if not (cpf or cnpj) and ":" in nome:
        doc = _so_digitos(nome.rsplit(":", 1)[1])
        cnpj = doc if len(doc) == 14 else ""
        cpf = doc if len(doc) == 11 else ""
    if ":" in nome:
        nome = nome.rsplit(":", 1)[0].strip()
    return nome, cpf, cnpj, emissor


def confere_titular(documento_fornecedor, cpf, cnpj):
    """True: é o fornecedor. False: é outra pessoa/empresa (ou não dá para dizer)."""
    doc = _so_digitos(documento_fornecedor)
    if len(doc) == 14 and cnpj:
        return cnpj == doc or cnpj[:8] == doc[:8]      # mesma empresa (outra filial)
    if len(doc) == 11 and cpf:
        return cpf == doc
    return False


def raizes_icp():
    """Certificados das AC Raiz da ICP-Brasil, da pasta configurada."""
    pasta = Path(settings.RAIZES_ICP)
    if not pasta.is_dir():
        return []
    try:
        from pyhanko.keys import load_certs_from_pemder
    except ImportError:
        from pyhanko.sign.general import load_certs_from_pemder
    arquivos = sorted(str(p) for p in pasta.iterdir() if p.suffix.lower() in (".crt", ".cer", ".pem"))
    return list(load_certs_from_pemder(arquivos)) if arquivos else []


def _pyhanko_disponivel():
    try:
        import pyhanko  # noqa: F401
        return True
    except ImportError:
        return False


def _validar_cripto(enviado, tamanho_publicado):
    """Assinaturas do PDF conferidas pelo pyHanko: [{cobre, intacta, valida,
    confiavel, cert, quando, problema}]."""
    from pyhanko.pdf_utils.reader import PdfFileReader
    from pyhanko.sign.validation import validate_pdf_signature
    from pyhanko_certvalidator import ValidationContext

    raizes = raizes_icp()
    vc = ValidationContext(trust_roots=raizes, allow_fetching=True, revocation_mode="soft-fail")
    leitor = PdfFileReader(io.BytesIO(enviado), strict=False)
    saida = []
    for s in leitor.embedded_signatures:
        br = s.sig_object.get("/ByteRange")
        br = tuple(int(x) for x in br) if br is not None else (1, 0, 0, 0)
        st = validate_pdf_signature(s, signer_validation_context=vc)
        confiavel = getattr(st, "trusted", None)
        if confiavel is None:
            confiavel = getattr(st, "trust_problem_indic", "?") is None
        saida.append({
            "cobre": cobre_publicado(br, tamanho_publicado, len(enviado)),
            "intacta": bool(st.intact), "valida": bool(st.valid), "confiavel": bool(confiavel) and bool(raizes),
            "cert": st.signing_cert, "quando": getattr(st, "signer_reported_dt", None),
            "problema": str(getattr(st, "trust_problem_indic", "") or ""),
            "sem_raizes": not raizes,
        })
    return saida


def conferir(publicado, enviado, documento_fornecedor):
    """Resultado da conferência do PDF `enviado` contra o `publicado`."""
    det = {"sha256_publicado": sha256(publicado), "sha256_enviado": sha256(enviado),
           "tamanho_publicado": len(publicado), "tamanho_enviado": len(enviado)}
    if not enviado.startswith(b"%PDF-"):
        return Resultado(RECUSADA, "O arquivo enviado não é um PDF.", detalhes=det)
    faixas = faixas_assinadas(enviado)
    det["assinaturas_no_arquivo"] = len(faixas)
    if not faixas:
        return Resultado(RECUSADA, "O PDF não tem assinatura digital. Assine com o seu "
                                   "certificado digital (ICP-Brasil) e envie de novo.", detalhes=det)
    if enviado == publicado:
        return Resultado(RECUSADA, "Este é o PDF publicado, sem a sua assinatura.", detalhes=det)

    eh_copia = enviado.startswith(publicado)
    det["publicado_e_o_inicio_do_enviado"] = eh_copia
    det["alguma_assinatura_cobre_o_publicado"] = any(
        cobre_publicado(br, len(publicado), len(enviado)) for br in faixas)

    if not _pyhanko_disponivel():
        return Resultado(EM_ANALISE, "Conferência automática indisponível no servidor: "
                                     "a equipe confere a assinatura.", detalhes=det)
    try:
        sigs = _validar_cripto(enviado, len(publicado))
    except Exception as e:   # noqa: BLE001 — PDF que a biblioteca não lê: vai para a equipe
        log.exception("Falha ao conferir assinatura")
        det["erro"] = f"{type(e).__name__}: {e}"[:500]
        return Resultado(EM_ANALISE, "Não foi possível conferir a assinatura automaticamente: "
                                     "a equipe confere.", detalhes=det)

    det["assinaturas"] = [{k: v for k, v in s.items() if k not in ("cert", "quando")} for s in sigs]
    quebradas = [s for s in sigs if not (s["intacta"] and s["valida"])]
    if not sigs or len(quebradas) == len(sigs):
        return Resultado(RECUSADA, "A assinatura do PDF não confere: o arquivo foi alterado depois "
                                   "de assinado ou a assinatura está corrompida. Assine de novo o PDF "
                                   "baixado do portal.", detalhes=det)

    # A assinatura que vale é a íntegra que cobre o publicado; sem ela, a
    # primeira íntegra (para mostrar quem assinou) e a decisão fica com a equipe.
    boas = [s for s in sigs if s["intacta"] and s["valida"]]
    s = next((x for x in boas if x["cobre"]), boas[0])
    nome, cpf, cnpj, emissor = identidade_icp(s["cert"]) if s["cert"] is not None else ("", "", "", "")
    r = Resultado(EM_ANALISE, signatario_nome=nome, cpf=cpf, cnpj=cnpj, emissor=emissor,
                  assinado_em=s["quando"], detalhes=det)

    if not (eh_copia and s["cobre"]):
        r.motivo = ("O PDF assinado não é cópia exata do publicado (foi regravado ou é outro "
                    "arquivo): a equipe confere o conteúdo.")
    elif quebradas:
        r.motivo = "O PDF tem mais de uma assinatura e alguma não confere: a equipe confere."
    elif not s["confiavel"]:
        r.motivo = ("Não foi possível confirmar que o certificado é ICP-Brasil"
                    + (" (raízes da ICP-Brasil não instaladas no servidor)" if s.get("sem_raizes") else "")
                    + ": a equipe confere.")
    elif not confere_titular(documento_fornecedor, cpf, cnpj):
        quem = f"CPF {cpf}" if cpf and not cnpj else (f"CNPJ {cnpj}" if cnpj else "documento não identificado")
        r.motivo = (f"Assinado por {nome or 'titular não identificado'} ({quem}), que não é o "
                    "documento cadastrado do fornecedor: a equipe confirma se é representante.")
    else:
        r.situacao = VALIDA
    return r
