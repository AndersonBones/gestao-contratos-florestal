"""
Regras do ticket de descarga — as views só chamam estas funções.

Quem vê o quê (aba "descarga"):
- administrador: todas as notas de cliente;
- operador com a aba: as notas de cliente das fazendas dele;
- transportadora: as notas de cliente das cargas que ELA levou, de qualquer
  fazenda. Perfil.transportadoras guarda o BP do parceiro (a carga traz
  bp_transportadora, ligado no desktop); nome do SGF gravado antes de
  08/12/2026 continua valendo pelo nome.

lancar(): só nota de cliente da carga, ainda sem medição da planilha (status
EM_ABERTO, ou TICKET quando é correção); nº do ticket, data/hora da descarga
(não no futuro, não antes da nota), peso líquido e/ou volume com faixa de
valores plausível (pega kg digitado no lugar de t). Comprovante obrigatório
no lançamento — foto (câmera ou galeria) ou PDF; na correção, sem arquivo
novo fica o anterior.
"""
from datetime import datetime, timedelta

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from acessos.permissoes import fazendas_visiveis, perfil_de
from operacao.models import Carga

from .models import TicketDescarga

CLIENTE = "CLIENTE"
# Status da nota (calculado no desktop) que ainda aceitam ticket: sem medição
# do cliente (EM_ABERTO) ou já com ticket (TICKET, para corrigir).
ACEITA_TICKET = ("EM_ABERTO", "TICKET")
PESO_MAX_T = 80.0
VOLUME_MAX_M3 = 250.0
FOLGA_RELOGIO = timedelta(minutes=15)


class RegraTicket(Exception):
    pass


def _escopo(user, qs):
    p = perfil_de(user)
    if p is None or not p.pode("descarga"):
        return qs.none()
    if p.administrador:
        return qs
    if p.transportadora:
        escolhidas = p.transportadoras or []
        return qs.filter(Q(bp_transportadora__in=escolhidas) | Q(transportadora__in=escolhidas))
    return qs.filter(fazenda__in=fazendas_visiveis(user))


def cargas_visiveis(user, so_ativas=True):
    qs = Carga.objects.filter(tem_nota_cliente=True)
    if so_ativas:
        qs = qs.filter(ativa=True)
    return _escopo(user, qs)


def tickets_visiveis(user):
    return TicketDescarga.objects.filter(carga__in=cargas_visiveis(user, so_ativas=False))


def notas_cliente(carga):
    return [n for n in carga.notas or [] if n.get("tipo") == CLIENTE and n.get("nota")]


def nota_da_carga(carga, numero):
    return next((n for n in notas_cliente(carga) if n["nota"] == numero), None)


def pendentes(user, q=""):
    """[(carga, nota)] das notas de cliente sem ticket e ainda sem medição,
    mais antigas primeiro (são as que mais atrasam o fechamento)."""
    qs = (cargas_visiveis(user).select_related("fazenda", "apontamento")   # placa real (a do SGF é fictícia)
          .exclude(complemento__ativo=True))                               # nota de complemento: sem caminhão
    if q:
        qs = qs.filter(busca__contains=q.upper())
    com_ticket = set(TicketDescarga.objects.filter(carga__in=qs).values_list("carga_id", "nota"))
    itens = [(c, n) for c in qs for n in notas_cliente(c)
             if n.get("status") == "EM_ABERTO" and (c.pk, n["nota"]) not in com_ticket]
    itens.sort(key=lambda x: (x[1].get("data_nf") or "", x[0].id_sgf))
    return itens


def _numero(v, nome, maximo):
    txt = str(v or "").strip().replace(".", "").replace(",", ".") if "," in str(v or "") else str(v or "").strip()
    if not txt:
        return None
    try:
        x = float(txt)
    except ValueError:
        raise RegraTicket(f"{nome}: número inválido ({v}).")
    if x <= 0:
        raise RegraTicket(f"{nome} precisa ser maior que zero.")
    if x > maximo:
        raise RegraTicket(f"{nome} de {x:g} passa do máximo de {maximo:g} por carga. "
                          "Confira a unidade (toneladas e m³, não kg).")
    return x


def _data_hora(txt):
    """'AAAA-MM-DDTHH:MM' (campo datetime-local) → datetime com o fuso do servidor."""
    try:
        d = datetime.fromisoformat((txt or "").strip())
    except ValueError:
        raise RegraTicket("Informe a data e a hora da descarga.")
    return timezone.make_aware(d) if timezone.is_naive(d) else d


@transaction.atomic
def lancar(usuario, carga, numero_nota, dados, foto=None):
    """Lança (ou corrige) o ticket da nota. `dados`: descarregado_em
    ('AAAA-MM-DDTHH:MM'), peso_liquido_t, volume_m3, observacao e, opcional,
    numero_ticket. Nota vendida em m³ pede só a medição; em t, só o peso
    líquido; sem a unidade (retrato antigo), um dos dois. `foto`: dict de
    preparar_foto() (obrigatório no lançamento; na correção, None mantém o anterior)."""
    p = perfil_de(usuario)
    if p is None or not p.pode("descarga", escrita=True):
        raise RegraTicket("Seu acesso não permite lançar ticket.")
    if not cargas_visiveis(usuario).filter(pk=carga.pk).exists():
        raise RegraTicket("Esta carga não é de uma transportadora ou fazenda sob sua responsabilidade.")
    nota = nota_da_carga(carga, numero_nota)
    if nota is None:
        raise RegraTicket(f"A NF {numero_nota} não é uma nota de cliente desta carga.")
    if nota.get("status") not in ACEITA_TICKET:
        raise RegraTicket(f"A NF {numero_nota} já foi medida pelo cliente (planilha Medição Clientes): "
                          "o ticket não é mais necessário.")

    numero_ticket = (dados.get("numero_ticket") or "").strip()   # opcional (não é pedido na tela)
    if len(numero_ticket) > 30:
        raise RegraTicket("Número do ticket com mais de 30 caracteres.")
    quando = _data_hora(dados.get("descarregado_em"))
    if quando > timezone.now() + FOLGA_RELOGIO:
        raise RegraTicket("A data/hora da descarga está no futuro.")
    data_nf = _data_nf(nota)
    if data_nf and timezone.localtime(quando).date() < data_nf:
        raise RegraTicket(f"A descarga não pode ser antes da emissão da nota ({data_nf:%d/%m/%Y}).")
    unidade = unidade_da_nota(nota)
    peso = None if unidade == "M3" else _numero(dados.get("peso_liquido_t"), "Peso líquido", PESO_MAX_T)
    volume = None if unidade == "TO" else _numero(dados.get("volume_m3"), "Medição", VOLUME_MAX_M3)
    if unidade == "M3" and volume is None:
        raise RegraTicket("Informe a medição (m³) do ticket.")
    if unidade == "TO" and peso is None:
        raise RegraTicket("Informe o peso líquido (t) do ticket.")
    if peso is None and volume is None:
        raise RegraTicket("Informe o peso líquido (t) ou a medição (m³) do ticket.")

    ticket = (TicketDescarga.objects.select_for_update()
              .filter(carga=carga, nota=numero_nota).first())
    if foto is not None and foto.get("hash"):
        repetida = (TicketDescarga.objects.filter(foto_hash=foto["hash"]).exclude(carga=carga)
                    .select_related("carga").first())
        if repetida:
            raise RegraTicket(f"Esta foto já foi lançada como o ticket da NF {repetida.nota} (outra carga). "
                              "Tire a foto do ticket desta nota.")
    novo = ticket is None
    if foto is None and (novo or not ticket.foto):
        raise RegraTicket("Envie o comprovante do ticket: a foto ou o PDF.")
    if novo:
        ticket = TicketDescarga(carga=carga, nota=numero_nota, lancado_por=usuario)
    else:
        ticket.alterado_por = usuario
    ticket.data_nf = data_nf
    ticket.bp_cliente = nota.get("bp") or ""
    ticket.cliente = nota.get("cliente") or ""
    ticket.transportadora = carga.transportadora
    ticket.numero_ticket = numero_ticket
    ticket.descarregado_em = quando
    ticket.peso_liquido_t = peso
    ticket.volume_m3 = volume
    ticket.observacao = (dados.get("observacao") or "").strip()[:500]
    ticket.alerta_leitura = (dados.get("alerta_leitura") or "").strip()[:500]
    if foto is not None:
        ticket.latitude, ticket.longitude = foto["latitude"], foto["longitude"]
        ticket.precisao_m = foto["precisao"]
        ticket.foto_recebida_em = foto["recebida_em"]
        ticket.foto_hash = foto.get("hash") or ""
        ticket.foto.save(foto.get("nome") or "ticket.jpg", foto["arquivo"], save=False)
    ticket.save()
    return ticket, novo


def unidade_da_nota(nota):
    """'M3', 'TO' ou '' (retrato de antes do desktop mandar a unidade)."""
    u = (nota.get("unidade") or "").strip().upper()
    return u if u in ("M3", "TO") else ""


def _data_nf(nota):
    from datetime import date
    txt = nota.get("data_nf")
    try:
        return date.fromisoformat(txt[:10]) if txt else None
    except ValueError:
        return None


LIMITE_COMPROVANTE_MB = 15


def eh_pdf(dados):
    return dados[:5] == b"%PDF-"


def preparar_foto(arquivo, latitude, longitude, precisao, linhas):
    """Prepara o comprovante enviado: foto (câmera ou galeria), JPEG, PNG…
    ou PDF (22/11/2026).
    - Imagem: carimba data/hora e a localização (do aparelho ou, sem ela, do
      EXIF da foto) NA foto; sem localização, "Localização não obtida".
    - PDF: guardado como veio (o carimbo não se aplica).
    RegraTicket se o arquivo não for imagem nem PDF, ou for grande demais."""
    from django.core.files.base import ContentFile
    from apontamento.placa import abrir_imagem, carimbar, gps_do_exif

    import hashlib
    if not arquivo:
        raise RegraTicket("Anexe o comprovante do ticket.")
    arquivo.seek(0)
    dados = arquivo.read()
    arquivo.seek(0)
    if len(dados) > LIMITE_COMPROVANTE_MB * 1024 * 1024:
        raise RegraTicket(f"Arquivo maior que {LIMITE_COMPROVANTE_MB} MB.")
    hash_foto = hashlib.sha256(dados).hexdigest()
    if eh_pdf(dados):
        return {"arquivo": ContentFile(dados), "nome": "ticket.pdf", "latitude": latitude,
                "longitude": longitude, "precisao": precisao, "recebida_em": timezone.localtime(),
                "hash": hash_foto}
    try:
        img = abrir_imagem(arquivo)
    except ValueError:
        raise RegraTicket("O arquivo não é uma foto nem um PDF. Envie JPG, PNG ou PDF.")
    if latitude is None or longitude is None:
        latitude, longitude = gps_do_exif(img) or (None, None)
    agora = timezone.localtime()
    jpeg = carimbar(img, latitude, longitude, precisao or 0, agora, linhas)
    return {"arquivo": ContentFile(jpeg), "latitude": latitude, "longitude": longitude,
            "precisao": precisao, "recebida_em": agora, "hash": hash_foto, "nome": "ticket.jpg"}
