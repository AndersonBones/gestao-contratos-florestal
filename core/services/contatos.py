"""
Normalização dos contatos do fornecedor para uso em envio.

`Fornecedor.email` e `.telefone` são multi-valor separados por vírgula (ver
core/models.py::validar_emails / validar_telefones) e guardados como o usuário
digitou — convivem "66999877684" e "(66) 99963-3833" no mesmo registro, e o DDI
nunca é armazenado.

Regra que atravessa o módulo: NUNCA adivinhar. Um número que não dá para
normalizar com segurança volta como inválido, com o motivo — mandar dado
comercial para o telefone errado é o mesmo tipo de incidente que vazar dado
entre fornecedores.
"""
import re

from django.core.validators import EmailValidator
from django.core.exceptions import ValidationError

_validar_email = EmailValidator()

# Celular no Brasil começa com 9 e o DDD tem 2 dígitos; fixo começa com 2-5.
_DDD_CELULAR_LEGADO = "6789"   # 8 dígitos iniciando nestes = celular antigo, ganha o 9
_INICIO_FIXO = "2345"


def emails_do_fornecedor(fornecedor):
    """
    Lista de e-mails válidos, sem duplicata (case-insensitive) e preservando a
    ordem de cadastro. E-mail inválido é descartado silenciosamente aqui: o
    campo já é validado na escrita, então lixo aqui é resíduo antigo.
    """
    return _emails(fornecedor.email)


def _emails(bruto):
    vistos, resultado = set(), []
    for parte in (bruto or "").split(","):
        email = parte.strip()
        if not email:
            continue
        try:
            _validar_email(email)
        except ValidationError:
            continue
        if email.lower() in vistos:
            continue
        vistos.add(email.lower())
        resultado.append(email)
    return resultado


def normalizar_telefone_br(bruto):
    """
    (e164_sem_mais, motivo). `e164` None quando não dá para usar no WhatsApp.

    Ex.: "(66) 99963-3833" -> ("5566999633833", "")
         "66 3333-4444"    -> (None, "telefone fixo")
    """
    digitos = re.sub(r"\D", "", bruto or "")
    if not digitos:
        return None, "vazio"

    # Já veio com DDI: remove para não gerar "5555..." ao prefixar adiante.
    if len(digitos) in (12, 13) and digitos.startswith("55"):
        digitos = digitos[2:]

    if len(digitos) == 11:
        if digitos[2] != "9":
            return None, "11 dígitos sem o 9 do celular"
        return "55" + digitos, ""

    if len(digitos) == 10:
        if digitos[2] in _INICIO_FIXO:
            # WhatsApp praticamente não existe em fixo — melhor recusar do que
            # abrir uma conversa que nunca será lida.
            return None, "telefone fixo"
        if digitos[2] in _DDD_CELULAR_LEGADO:
            return "55" + digitos[:2] + "9" + digitos[2:], ""
        return None, "formato não reconhecido"

    return None, f"{len(digitos)} dígitos (esperado 10 ou 11)"


def telefones_do_fornecedor(fornecedor):
    """
    [{"bruto", "e164", "motivo"}] — inclui os inválidos de propósito: a tela
    mostra o número com o motivo no tooltip, em vez de simplesmente sumir com
    ele e deixar o usuário sem entender por que não dá para enviar.
    """
    resultado, vistos = [], set()
    for parte in (fornecedor.telefone or "").split(","):
        bruto = parte.strip()
        if not bruto:
            continue
        e164, motivo = normalizar_telefone_br(bruto)
        if e164 and e164 in vistos:
            continue
        if e164:
            vistos.add(e164)
        resultado.append({"bruto": bruto, "e164": e164, "motivo": motivo})
    return resultado


def tem_contato(fornecedor):
    """Se o botão de envio deve nascer habilitado para este fornecedor."""
    return bool(emails_do_fornecedor(fornecedor)
                or [t for t in telefones_do_fornecedor(fornecedor) if t["e164"]])
