"""
Uso sem sinal (offline-first) — 13/12/2026.

O app de campo (/campo/, static/campo.js) guarda no celular o que o operador
e a transportadora precisam para trabalhar sem sinal (dados_campo) e grava o
apontamento e o ticket numa fila local; quando há sinal, manda cada item para
receber_apontamento / receber_ticket.

Decisões do usuário (13/12/2026):
- placa: no apontamento sem sinal o operador DIGITA a placa; no envio o
  servidor lê a foto e, se a leitura for outra, fica registrado como
  corrigida à mão (placa × placa_lida, como no online);
- hora: vale a do CELULAR (quando o operador apontou); a chegada ao servidor
  também fica registrada (EnvioOffline.recebido_em) e sai no carimbo da foto;
- conflito (a carga foi apontada por outro, entregue, virou complemento… ou
  o ticket já foi lançado): RECUSA e avisa — volta para "Pendências de envio"
  no celular com o motivo, e uma notificação para quem enviou. A foto fica
  guardada no servidor.

As regras são as MESMAS do online: este módulo só chama apontamento.servicos.
apontar e descarga.servicos.lancar.
"""
import re
from datetime import datetime, timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from acessos.permissoes import fazendas_visiveis, perfil_de

from .models import EnvioOffline

# Relógio do celular adiantado além disto: vale a hora do servidor.
FOLGA_FUTURO = timedelta(minutes=5)
# Hora do celular mais antiga que isto: vale a do servidor (relógio errado,
# ou um envio esquecido no celular por semanas).
MAIS_ANTIGO = timedelta(days=15)
_UUID = re.compile(r"^[A-Za-z0-9-]{8,40}$")


class EnvioInvalido(ValueError):
    """Pedido mal formado (não é recusa de regra: o celular não reenvia)."""


# ── O que o celular guarda ────────────────────────────────────────────────────

def _iso(d):
    return d.isoformat() if d else None


def dados_campo(user):
    """Tudo o que o app de campo precisa para trabalhar sem sinal, conforme o
    acesso do usuário: fazendas com talhões e cargas a apontar (aba
    "apontar") e notas a lançar ticket (aba "descarga", escrita)."""
    from apontamento.models import Apontamento
    from apontamento.regras import vigentes
    from apontamento.views import cargas_a_apontar, emitentes_fs

    p = perfil_de(user)
    out = {"gerado_em": timezone.now().isoformat(), "usuario": user.pk,
           "nome": user.get_full_name() or user.username,
           "apontar": bool(p and p.pode("apontar", escrita=True)),
           "descarga": bool(p and p.pode("descarga", escrita=True)),
           "fazendas": [], "cargas": [], "tickets": []}
    if out["apontar"]:
        from operacao.logbio import _caminhoes, a_caminho, para_json, programados
        caminhoes = _caminhoes()          # caminhão programado no LogBio (13/12/2026)
        fazendas = list(fazendas_visiveis(user).prefetch_related("talhoes"))
        out["fazendas"] = [{
            "jur_id": f.jur_id, "nome": f.nome or f.numero_jur, "numero_jur": f.numero_jur,
            "talhoes": [{"codigo": t.codigo, "bloqueado": t.bloqueado, "saldo_m3": t.saldo_ate_bloqueio_m3}
                        for t in f.talhoes.all()],
            # nota fora do SGF (lida pela chave): os caminhões a caminho da fazenda
            "caminhoes": para_json(a_caminho(f.jur_id, caminhoes, todos=True)),
        } for f in fazendas]
        out["cargas"] = [{
            "id_sgf": c.id_sgf, "fazenda": c.fazenda.jur_id, "nf": c.numeros_nf,
            "notas": [{"nota": (n.get("nota") or "").lstrip("0"), "data_nf": n.get("data_nf"),
                       "chave": n.get("chave") or ""} for n in c.notas or []],
            "talhao_sgf": c.talhao_sgf, "volume_m3": c.volume_nf_m3, "cliente": c.cliente,
            "transportadora": c.transportadora, "avulsa": c.avulsa, "carregamento": _iso(c.data_carregamento),
            "programados": para_json(programados(c, caminhoes)),
        } for c in cargas_a_apontar(fazendas).select_related("fazenda").order_by("-data_carregamento", "id_sgf")]
        out["emitentes"] = sorted(emitentes_fs())
        out["exige_foto"] = settings.APONTAMENTO_EXIGE_FOTO
        out["avulsa_aprova"] = Apontamento.NOTA_FORA_SGF in vigentes()
    if out["descarga"]:
        from descarga.servicos import pendentes, unidade_da_nota
        out["tickets"] = [{
            "id_sgf": c.id_sgf, "nota": n["nota"], "nf": c.numeros_nf, "cliente": n.get("cliente") or "",
            "data_nf": n.get("data_nf"), "unidade": unidade_da_nota(n), "volume_m3": n.get("volume_m3"),
            "fazenda": c.fazenda.nome or c.fazenda.numero_jur, "transportadora": c.transportadora,
            "placa": (c.apontamento.placa if getattr(c, "apontamento", None) else "") or "",
        } for c, n in pendentes(user)]
    return out


# ── Recebimento ───────────────────────────────────────────────────────────────

def hora_do_aparelho(texto, agora=None):
    """A hora do celular (ISO com fuso, do JavaScript) — ou a do servidor
    quando falta, está no futuro (relógio adiantado) ou antiga demais."""
    agora = agora or timezone.now()
    try:
        d = datetime.fromisoformat((texto or "").strip().replace("Z", "+00:00"))
    except ValueError:
        return agora
    if timezone.is_naive(d):
        d = timezone.make_aware(d)
    if d > agora + FOLGA_FUTURO or d < agora - MAIS_ANTIGO:
        return agora
    return min(d, agora)


def _ja_recebido(uuid, usuario):
    e = EnvioOffline.objects.filter(uuid=uuid).first()
    if e is None:
        return None
    if e.usuario_id != usuario.pk:
        raise EnvioInvalido("Identificador de envio já usado por outro usuário.")
    return {**e.resposta, "repetido": True}


def _conferir_uuid(uuid):
    if not _UUID.match(uuid or ""):
        raise EnvioInvalido("Envio sem identificador válido.")


def _numero(v, minimo, maximo):
    try:
        x = float(str(v).replace(",", "."))
    except (TypeError, ValueError):
        return None
    return x if minimo <= x <= maximo else None


def _avisar_recusa(usuario, titulo, texto, link):
    from apontamento.servicos import notificar
    notificar([usuario], titulo[:200], texto, link)


def _carga_do_envio(usuario, campos):
    """A carga do apontamento: pelo id do SGF (carga que estava no celular)
    ou, nota fora do SGF, pela chave + fazenda escolhida (cria a carga, como
    no online). (carga, None) ou (None, motivo)."""
    from apontamento.chave_nfe import ChaveInvalida, cargas_da_chave, formatar_cnpj, ler_chave
    from apontamento.servicos import criar_carga_fora_sgf
    from apontamento.views import emitentes_fs
    from operacao.models import Carga

    fazendas = fazendas_visiveis(usuario)
    id_sgf = str(campos.get("id_sgf") or "").strip()
    if id_sgf:
        if not id_sgf.lstrip("-").isdigit():
            raise EnvioInvalido("Carga inválida.")
        carga = Carga.objects.select_related("fazenda").filter(id_sgf=int(id_sgf), fazenda__in=fazendas).first()
        return (carga, None) if carga else (None, "A carga não está nas suas fazendas (ou saiu do SGF).")
    try:
        chave = ler_chave(campos.get("chave") or "")
    except ChaveInvalida as e:
        return None, str(e)
    ja = cargas_da_chave(chave, Carga.objects.filter(ativa=True, fazenda__in=fazendas).select_related("fazenda"))
    if ja:
        return ja[0], None
    fs = emitentes_fs()
    if fs and chave.cnpj not in fs:
        return None, (f"NF {chave.nota}: o emitente (CNPJ {formatar_cnpj(chave.cnpj)}) não é uma filial "
                      "da FS Florestal.")
    if cargas_da_chave(chave, Carga.objects.filter(ativa=True).exclude(fazenda__in=fazendas)):
        return None, f"NF {chave.nota} é de uma carga de outra fazenda."
    faz = fazendas.filter(jur_id=_numero(campos.get("fazenda"), -1e12, 1e12) or 0).first()
    if faz is None:
        return None, "Escolha a fazenda da nota fora do SGF."
    return criar_carga_fora_sgf(chave, faz), None


def receber_apontamento(usuario, campos, arquivo_foto=None):
    """Apontamento feito no celular (talvez sem sinal). `campos`: uuid,
    id_sgf (ou chave + fazenda, nota fora do SGF), talhao, observacao, placa,
    feito_em (hora do celular), latitude/longitude/precisao e tirada_em da
    foto. Devolve a resposta para o celular: {"ok", "situacao", "mensagem",
    ...}; a mesma resposta nas repetições do mesmo uuid."""
    from django.core.files.base import ContentFile
    from django.urls import reverse
    from apontamento.models import Apontamento, FotoPlaca
    from apontamento.placa import abrir_imagem, carimbar, formatar_placa, gps_do_exif, ler_placa_e_caixa
    from apontamento.servicos import RegraApontamento, apontar

    uuid = (campos.get("uuid") or "").strip()
    _conferir_uuid(uuid)
    repetido = _ja_recebido(uuid, usuario)
    if repetido is not None:
        return repetido
    agora = timezone.now()
    feito = hora_do_aparelho(campos.get("feito_em"), agora)
    carga, motivo = _carga_do_envio(usuario, campos)

    foto = None
    if carga is not None and arquivo_foto is not None:
        try:
            img = abrir_imagem(arquivo_foto)
        except ValueError as e:
            raise EnvioInvalido(str(e))
        lat = _numero(campos.get("latitude"), -90, 90)
        lon = _numero(campos.get("longitude"), -180, 180)
        precisao = _numero(campos.get("precisao"), 0, 1e6)
        exif = gps_do_exif(img)
        if (lat is None or lon is None) and exif is not None:
            lat, lon = exif
        if lat is None or lon is None:
            lat = lon = precisao = None
        tirada = hora_do_aparelho(campos.get("tirada_em"), agora) if campos.get("tirada_em") else feito
        placa_lida, conf, caixa = ler_placa_e_caixa(img)
        local = timezone.localtime(agora)
        linhas = [f"{carga.fazenda.nome} - NF {carga.numeros_nf} - {usuario.get_full_name() or usuario.username}",
                  f"Placa lida: {formatar_placa(placa_lida) or 'não identificada'}"
                  + ("  (flash)" if campos.get("flash") == "1" else "")]
        if feito < agora - timedelta(minutes=2):
            linhas.append(f"Apontada sem sinal às {timezone.localtime(feito):%d/%m/%Y %H:%M} (relógio do celular); "
                          f"recebida às {local:%H:%M}")
        jpeg = carimbar(img, lat, lon, precisao or 0, local, linhas, caixa_placa=caixa)
        foto = FotoPlaca(carga=carga, usuario=usuario, placa_lida=placa_lida or "", confianca=conf,
                         latitude=lat, longitude=lon, precisao_m=precisao,
                         latitude_exif=exif[0] if exif else None, longitude_exif=exif[1] if exif else None,
                         tirada_em=tirada, recebida_em=local, flash=campos.get("flash") == "1")
        foto.arquivo.save("placa.jpg", ContentFile(jpeg), save=False)
        foto.save()

    nf = carga.numeros_nf if carga is not None else (campos.get("nf") or "")
    a = None
    if motivo is None:
        try:
            with transaction.atomic():
                if settings.APONTAMENTO_EXIGE_FOTO and foto is None:
                    raise RegraApontamento("Tire a foto da placa do caminhão antes de confirmar.")
                placa = (campos.get("placa") or "").strip()
                if settings.APONTAMENTO_EXIGE_FOTO and not placa:
                    raise RegraApontamento("Informe a placa do caminhão.")
                a = apontar(usuario, carga, campos.get("talhao"), campos.get("observacao"), placa=placa, foto=foto)
                if feito < agora:
                    Apontamento.objects.filter(pk=a.pk).update(apontado_em=feito)
        except RegraApontamento as e:
            motivo, a = str(e), None
    if a is not None:
        resposta = {"ok": True, "situacao": a.situacao, "nf": nf, "talhao": a.talhao_apontado,
                    "placa": a.placa, "placa_lida": a.placa_lida,
                    "mensagem": (f"NF {nf} confirmada no talhão {a.talhao_apontado}."
                                 if a.situacao == Apontamento.CONFIRMADO
                                 else f"NF {nf} enviada para aprovação: {a.motivos_texto.lower()}.")}
    else:
        resposta = {"ok": False, "nf": nf, "mensagem": motivo}
    try:
        with transaction.atomic():
            EnvioOffline.objects.create(uuid=uuid, tipo=EnvioOffline.APONTAMENTO, usuario=usuario,
                                        feito_no_aparelho=feito, ok=a is not None, resposta=resposta,
                                        apontamento=a, foto_placa=foto)
    except IntegrityError:            # o mesmo envio chegou duas vezes ao mesmo tempo
        return _ja_recebido(uuid, usuario) or resposta
    if a is None:
        _avisar_recusa(usuario, f"Apontamento sem sinal não gravado: NF {nf or '—'}", motivo,
                       reverse("campo:app") + "#pendencias")
    return resposta


def receber_ticket(usuario, campos, arquivo=None):
    """Ticket de descarga lançado no celular (talvez sem sinal). `campos`:
    uuid, id_sgf, nota, descarregado_data/hora, peso_liquido_t ou volume_m3,
    observacao, feito_em, latitude/longitude/precisao. Só lançamento novo:
    se a nota já ganhou ticket enquanto o celular estava sem sinal, recusa
    (não sobrescreve o de outra pessoa)."""
    from django.urls import reverse
    from descarga.models import TicketDescarga
    from descarga.servicos import RegraTicket, cargas_visiveis, lancar, nota_da_carga, preparar_foto

    uuid = (campos.get("uuid") or "").strip()
    _conferir_uuid(uuid)
    repetido = _ja_recebido(uuid, usuario)
    if repetido is not None:
        return repetido
    agora = timezone.now()
    feito = hora_do_aparelho(campos.get("feito_em"), agora)
    numero = (campos.get("nota") or "").strip()
    id_sgf = str(campos.get("id_sgf") or "").strip()
    if not id_sgf.lstrip("-").isdigit() or not numero:
        raise EnvioInvalido("Nota inválida.")
    carga = cargas_visiveis(usuario).select_related("fazenda").filter(id_sgf=int(id_sgf)).first()
    motivo, t = None, None
    if carga is None or nota_da_carga(carga, numero) is None:
        motivo = f"A NF {numero} não está mais entre as suas notas de cliente."
    else:
        existente = TicketDescarga.objects.filter(carga=carga, nota=numero).select_related("lancado_por").first()
        if existente is not None:
            quem = existente.lancado_por.get_full_name() or existente.lancado_por.username
            motivo = (f"O ticket da NF {numero} já foi lançado por {quem} em "
                      f"{timezone.localtime(existente.lancado_em):%d/%m/%Y %H:%M}.")
    if motivo is None:
        try:
            foto = None
            if arquivo is not None:
                linhas = [f"Ticket da NF {numero} - {carga.transportadora or 'transportadora'}",
                          f"{nota_da_carga(carga, numero).get('cliente') or ''} - "
                          f"{usuario.get_full_name() or usuario.username}"]
                if feito < agora - timedelta(minutes=2):
                    linhas.append(f"Lançado sem sinal às {timezone.localtime(feito):%d/%m/%Y %H:%M} "
                                  f"(relógio do celular); recebido às {timezone.localtime(agora):%H:%M}")
                foto = preparar_foto(arquivo, _numero(campos.get("latitude"), -90, 90),
                                     _numero(campos.get("longitude"), -180, 180),
                                     _numero(campos.get("precisao"), 0, 1e6), linhas)
            data = (campos.get("descarregado_data") or "").strip()
            hora = (campos.get("descarregado_hora") or "").strip()
            dados = {"descarregado_em": f"{data}T{hora}" if data else "",
                     "peso_liquido_t": campos.get("peso_liquido_t"), "volume_m3": campos.get("volume_m3"),
                     "observacao": campos.get("observacao")}
            with transaction.atomic():
                t, _novo = lancar(usuario, carga, numero, dados, foto=foto)
        except RegraTicket as e:
            motivo, t = str(e), None
    resposta = ({"ok": True, "nota": numero, "mensagem": f"Ticket da NF {numero} lançado."} if t is not None
                else {"ok": False, "nota": numero, "mensagem": motivo})
    try:
        with transaction.atomic():
            EnvioOffline.objects.create(uuid=uuid, tipo=EnvioOffline.TICKET, usuario=usuario,
                                        feito_no_aparelho=feito, ok=t is not None, resposta=resposta, ticket=t)
    except IntegrityError:
        return _ja_recebido(uuid, usuario) or resposta
    if t is None:
        _avisar_recusa(usuario, f"Ticket sem sinal não gravado: NF {numero}", motivo,
                       reverse("campo:app") + "#pendencias")
    return resposta
