"""
API da ponte com o app desktop (core/services/ponte_online.py do desktop).

  POST /api/ponte/retrato                 recebe o retrato da colheita + cargas
  GET  /api/ponte/apontamentos?depois_de  entrega o que mudou nos apontamentos
  GET  /api/ponte/operacao?depois_de      colhido/arrastado/estoque, status, limite do
                                          talhão e talhão novo, editados no Portal
  GET  /api/ponte/fazendas?depois_de      bloqueio de transporte padrão da fazenda
  GET  /api/ponte/tickets?depois_de       tickets de descarga lançados/corrigidos

Autenticação: "Authorization: Bearer <ONLINE_PONTE_TOKEN>". Só o desktop
conhece a chave; usuário logado no navegador NÃO acessa a ponte.
"""
import gzip
import hmac
import json

from django.conf import settings
from django.db import transaction
from django.http import JsonResponse
from django.utils.dateparse import parse_datetime
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from .limites import aplicar_portal
from .models import Carga, Fazenda, Retrato, Talhao, nf_em_aberto

LIMITE_APONTAMENTOS = 500


def _autorizado(request):
    cab = request.headers.get("Authorization", "")
    token = cab[7:] if cab.startswith("Bearer ") else ""
    return bool(settings.PONTE_TOKEN) and hmac.compare_digest(token, settings.PONTE_TOKEN)


def _negado():
    return JsonResponse({"detail": "Chave da ponte inválida."}, status=401)


def _ler_corpo(request):
    corpo = request.body
    if request.headers.get("Content-Encoding", "").lower() == "gzip":
        corpo = gzip.decompress(corpo)
    return json.loads(corpo.decode("utf-8"))


@transaction.atomic
def gravar_retrato(r):
    """Substitui o retrato. Fazenda e carga que sumiram ficam inativas (não
    são apagadas: podem ter apontamento)."""
    col = r["colheita"]
    meta = {
        "versao": r.get("versao", 1),
        "gerado_em": parse_datetime(r["gerado_em"]) if r.get("gerado_em") else None,
        "resumo": col.get("resumo") or {}, "por_status": col.get("por_status") or [],
    }
    if "emitentes" in r:          # desktop antigo não manda: mantém o que havia
        meta["emitentes"] = r["emitentes"] or []
    if "caminhoes" in r:          # idem (caminhão programado do LogBio, 13/12/2026)
        meta["caminhoes"] = [c for c in r["caminhoes"] or [] if c.get("jur_id") and c.get("placa")]
    if "transportadoras" in r:    # idem
        meta["transportadoras"] = [
            {"bp": str(t["bp"]), "nome": t.get("nome") or "", "ativa": t.get("ativa", True) is not False}
            for t in r["transportadoras"] or [] if t.get("bp")]
    Retrato.objects.update_or_create(pk=1, defaults=meta)

    fazendas = {}
    for f in col.get("fazendas", []):
        faz, _ = Fazenda.objects.update_or_create(jur_id=f["jur_id"], defaults={
            "numero_jur": f.get("numero_jur") or "", "nome": f.get("fazenda") or "",
            "projeto_sgf": f.get("projeto_sgf") or "", "totais": f.get("totais") or {},
            "limite_transporte_pct": f.get("limite_transporte_pct"), "ativa": True,
        })
        fazendas[f["jur_id"]] = faz
        faz.talhoes.all().delete()
        Talhao.objects.bulk_create([Talhao(
            fazenda=faz, codigo=(t["talhao"] or "").upper(), status=t.get("status") or "",
            bloqueado=bool(t.get("bloqueado")), saldo_ate_bloqueio_m3=t.get("saldo_ate_bloqueio_m3"),
            dados=t) for t in f.get("talhoes", [])])
        # O que é do Portal (limites e talhão criado aqui que o desktop ainda
        # não mandou) vale por cima do retrato.
        aplicar_portal(faz)
    Fazenda.objects.exclude(jur_id__in=list(fazendas)).update(ativa=False)

    existentes = {c.id_sgf: c for c in Carga.objects.filter(
        id_sgf__in=[c["id_sgf"] for c in r.get("cargas", [])])}
    novas, alteradas, vistas = [], [], set()
    campos = ["fazenda", "talhao_sgf", "romaneio_sap", "romaneio_sgf", "data_carregamento", "placa",
              "transportadora", "bp_transportadora", "volume_sgf_m3", "volume_nf_m3", "notas", "busca",
              "ativa", "em_aberto",
              "tem_nota_cliente", "avulsa", "chave"]
    for c in r.get("cargas", []):
        faz = fazendas.get(c["jur_id"])
        if faz is None:
            continue
        vistas.add(c["id_sgf"])
        notas = c.get("notas") or []
        valores = {
            "fazenda": faz, "talhao_sgf": (c.get("talhao_sgf") or "").upper(),
            "romaneio_sap": c.get("romaneio_sap") or "",
            "romaneio_sgf": str(c.get("romaneio_sgf") or ""),
            "data_carregamento": parse_datetime(c["data_carregamento"]) if c.get("data_carregamento") else None,
            "placa": c.get("placa") or "", "transportadora": c.get("transportadora") or "",
            "bp_transportadora": str(c.get("bp_transportadora") or ""),
            "volume_sgf_m3": c.get("volume_sgf_m3"), "volume_nf_m3": c.get("volume_nf_m3"),
            "notas": notas, "ativa": True, "em_aberto": nf_em_aberto(notas),
            "tem_nota_cliente": any(n.get("tipo") == "CLIENTE" for n in notas),
            "avulsa": bool(c.get("avulsa")), "chave": c.get("chave") or "",
            "busca": " ".join([*(n.get("nota") or "" for n in notas),
                               *(n.get("chave") or "" for n in notas), c.get("romaneio_sap") or "",
                               str(c.get("romaneio_sgf") or ""),
                               c.get("placa") or ""]).upper(),
        }
        atual = existentes.get(c["id_sgf"])
        if atual is None:
            novas.append(Carga(id_sgf=c["id_sgf"], **valores))
        else:
            for k, v in valores.items():
                setattr(atual, k, v)
            alteradas.append(atual)
    Carga.objects.bulk_create(novas, batch_size=500)
    Carga.objects.bulk_update(alteradas, campos, batch_size=500)
    # A carga fora do SGF é criada aqui e só volta no retrato depois que o
    # desktop buscar o apontamento: não desativa.
    Carga.objects.filter(ativa=True, avulsa=False).exclude(id_sgf__in=vistas).update(ativa=False)
    # Nota entregue sem apontamento conta como apontada, no dia de emissão
    # (apontamento/historico.py, 12/12/2026).
    from apontamento.historico import registrar
    hist = registrar()
    return {"fazendas": len(fazendas), "cargas_novas": len(novas), "cargas_atualizadas": len(alteradas),
            "historico_novas": hist["novas"], "historico_ajustadas": hist["ajustadas"]}


@csrf_exempt
@require_POST
def receber_retrato(request):
    if not _autorizado(request):
        return _negado()
    try:
        r = _ler_corpo(request)
        if not isinstance(r.get("colheita"), dict):
            raise ValueError("retrato sem 'colheita'")
    except (ValueError, OSError, UnicodeDecodeError) as e:
        return JsonResponse({"detail": f"Retrato inválido: {e}"}, status=400)
    return JsonResponse({"ok": True, **gravar_retrato(r)})


@require_GET
def entregar_apontamentos(request):
    """O que mudou depois de `depois_de` (seq), em ordem; o desktop guarda o
    maior seq recebido e pede de novo até tem_mais=false."""
    if not _autorizado(request):
        return _negado()
    from apontamento.models import Apontamento
    try:
        depois_de = int(request.GET.get("depois_de") or 0)
    except ValueError:
        return JsonResponse({"detail": "depois_de inválido."}, status=400)
    qs = (Apontamento.objects.filter(seq__gt=depois_de).order_by("seq")
          .select_related("carga__fazenda", "operador", "decidido_por"))
    lista = list(qs[:LIMITE_APONTAMENTOS + 1])
    tem_mais = len(lista) > LIMITE_APONTAMENTOS
    return JsonResponse({
        "apontamentos": [a.para_ponte() for a in lista[:LIMITE_APONTAMENTOS]],
        "tem_mais": tem_mais,
    })


@require_GET
def entregar_operacao(request):
    """Colhido/arrastado/estoque editados no online depois de `depois_de`
    (seq), em ordem — o desktop aplica no inventário do JUR."""
    if not _autorizado(request):
        return _negado()
    from .models import OperacaoTalhao
    try:
        depois_de = int(request.GET.get("depois_de") or 0)
    except ValueError:
        return JsonResponse({"detail": "depois_de inválido."}, status=400)
    lista = list(OperacaoTalhao.objects.filter(seq__gt=depois_de).order_by("seq")
                 .select_related("fazenda", "alterado_por")[:LIMITE_APONTAMENTOS + 1])
    return JsonResponse({"talhoes": [o.para_ponte() for o in lista[:LIMITE_APONTAMENTOS]],
                         "tem_mais": len(lista) > LIMITE_APONTAMENTOS})


@require_GET
def entregar_fazendas(request):
    """Bloqueio de transporte padrão das fazendas editado no Portal depois de
    `depois_de` (seq), em ordem — o desktop aplica no JUR."""
    if not _autorizado(request):
        return _negado()
    from .models import OperacaoFazenda
    try:
        depois_de = int(request.GET.get("depois_de") or 0)
    except ValueError:
        return JsonResponse({"detail": "depois_de inválido."}, status=400)
    lista = list(OperacaoFazenda.objects.filter(seq__gt=depois_de).order_by("seq")
                 .select_related("fazenda", "alterado_por")[:LIMITE_APONTAMENTOS + 1])
    return JsonResponse({"fazendas": [o.para_ponte() for o in lista[:LIMITE_APONTAMENTOS]],
                         "tem_mais": len(lista) > LIMITE_APONTAMENTOS})


@require_GET
def entregar_tickets(request):
    """Tickets de descarga lançados ou corrigidos depois de `depois_de`
    (seq), em ordem — o desktop usa como medição do cliente até a planilha
    Medição Clientes chegar."""
    if not _autorizado(request):
        return _negado()
    from descarga.models import TicketDescarga
    try:
        depois_de = int(request.GET.get("depois_de") or 0)
    except ValueError:
        return JsonResponse({"detail": "depois_de inválido."}, status=400)
    lista = list(TicketDescarga.objects.filter(seq__gt=depois_de).order_by("seq")
                 .select_related("carga", "lancado_por", "alterado_por")[:LIMITE_APONTAMENTOS + 1])
    return JsonResponse({"tickets": [t.para_ponte() for t in lista[:LIMITE_APONTAMENTOS]],
                         "tem_mais": len(lista) > LIMITE_APONTAMENTOS})


@require_GET
def entregar_complementos(request):
    """Cargas carimbadas (ou desfeitas) como nota de complemento depois de
    `depois_de` (seq), em ordem — o desktop conta a nota de cliente como
    entregue com o próprio volume (status COMPLEMENTAR)."""
    if not _autorizado(request):
        return _negado()
    from apontamento.models import Complemento
    try:
        depois_de = int(request.GET.get("depois_de") or 0)
    except ValueError:
        return JsonResponse({"detail": "depois_de inválido."}, status=400)
    lista = list(Complemento.objects.filter(seq__gt=depois_de).order_by("seq")
                 .select_related("carga", "marcado_por")[:LIMITE_APONTAMENTOS + 1])
    return JsonResponse({"complementos": [c.para_ponte() for c in lista[:LIMITE_APONTAMENTOS]],
                         "tem_mais": len(lista) > LIMITE_APONTAMENTOS})
