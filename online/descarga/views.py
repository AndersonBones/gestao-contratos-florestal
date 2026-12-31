import logging
from datetime import date

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from acessos.permissoes import requer

from .models import TicketDescarga
from .servicos import (RegraTicket, cargas_visiveis, lancar, nota_da_carga, pendentes,
                       preparar_foto, tickets_visiveis, unidade_da_nota)

POR_PAGINA = 30
log = logging.getLogger(__name__)


@requer("descarga")
def lista(request):
    """Duas listas: as notas de cliente ainda sem ticket (a lançar) e os
    tickets já lançados. Busca por nota, romaneio ou placa."""
    aba = "lancados" if request.GET.get("aba") == "lancados" else "pendentes"
    q = (request.GET.get("q") or "").strip()
    if aba == "pendentes":
        itens = pendentes(request.user, q)
    else:
        itens = tickets_visiveis(request.user).select_related("carga__fazenda", "lancado_por", "alterado_por")
        if q:
            itens = itens.filter(carga__busca__contains=q.upper()) | itens.filter(numero_ticket__icontains=q)
    pagina = Paginator(itens, POR_PAGINA).get_page(request.GET.get("pagina"))
    return render(request, "descarga/lista.html", {
        "aba": aba, "q": q, "pagina": pagina,
        "n_pendentes": len(pendentes(request.user)) if aba == "lancados" else pagina.paginator.count,
        "n_lancados": tickets_visiveis(request.user).count(),
        "pode_escrever": request.perfil.pode("descarga", escrita=True),
        "mostra_fazenda": not request.perfil.transportadora,
    })


def _numero_gps(v, minimo, maximo):
    try:
        x = float(str(v).replace(",", "."))
    except (TypeError, ValueError):
        return None
    return x if minimo <= x <= maximo else None


@requer("descarga")
def lancar_ticket(request, id_sgf, nota):
    carga = get_object_or_404(cargas_visiveis(request.user).select_related("fazenda"), id_sgf=id_sgf)
    n = nota_da_carga(carga, nota)
    if n is None:
        raise Http404
    ticket = TicketDescarga.objects.filter(carga=carga, nota=nota).first()
    pode_escrever = request.perfil.pode("descarga", escrita=True)
    quando = timezone.localtime(ticket.descarregado_em) if ticket else None
    dados = _com_descarregado_em(request.POST) if request.method == "POST" else {
        "descarregado_data": quando.strftime("%Y-%m-%d") if quando else "",
        "descarregado_hora": quando.strftime("%H:%M") if quando else "",
        "peso_liquido_t": _fmt(ticket.peso_liquido_t) if ticket else "",
        "volume_m3": _fmt(ticket.volume_m3) if ticket else "",
        "observacao": ticket.observacao if ticket else "",
    }
    if request.method == "POST" and not pode_escrever:
        messages.error(request, "Seu acesso aos tickets de descarga é só de leitura.")
    elif request.method == "POST":
        try:
            foto = None
            if request.FILES.get("foto"):
                foto = preparar_foto(
                    request.FILES["foto"],
                    _numero_gps(request.POST.get("latitude"), -90, 90),
                    _numero_gps(request.POST.get("longitude"), -180, 180),
                    _numero_gps(request.POST.get("precisao"), 0, 1e6),
                    [f"Ticket da NF {nota} - {carga.transportadora or 'transportadora'}",
                     f"{n.get('cliente') or ''} - {request.user.get_full_name() or request.user.username}"])
            t, novo = lancar(request.user, carga, nota, dados, foto=foto)
        except RegraTicket as e:
            messages.error(request, str(e))
        else:
            messages.success(request, f"Ticket da NF {nota} {'lançado' if novo else 'corrigido'}.")
            return redirect("descarga:lista")
    return render(request, "descarga/lancar.html", {
        "carga": carga, "nota": n, "ticket": ticket, "dados": dados, "pode_escrever": pode_escrever,
        "aceita": n.get("status") in ("EM_ABERTO", "TICKET"),
        "unidade": unidade_da_nota(n),
        "hoje": timezone.localdate().isoformat(),
    })


def _com_descarregado_em(post):
    """A tela manda data e hora em dois campos (a leitura do ticket acha a
    data sem a hora com frequência — 22/11/2026); o serviço recebe o
    'AAAA-MM-DDTHH:MM' de sempre. Sem os dois campos, vale descarregado_em."""
    dados = post.copy()
    data = (post.get("descarregado_data") or "").strip()
    if data:
        hora = (post.get("descarregado_hora") or "").strip()
        dados["descarregado_em"] = f"{data}T{hora}" if hora else data + "T"
    return dados


@require_POST
@requer("descarga", escrita=True)
def ler_ticket_foto(request, id_sgf, nota):
    """Lê a foto do ticket (OCR no servidor) e devolve os campos para a tela
    pré-preencher: data/hora, medição (nota em m³) ou peso líquido (em t), placa e
    se a nota da carga aparece no ticket. Não grava nada — quem lança é o
    formulário, depois que a pessoa confere."""
    from apontamento.placa import abrir_imagem
    from . import leitura
    carga = get_object_or_404(cargas_visiveis(request.user), id_sgf=id_sgf)
    n = nota_da_carga(carga, nota)
    if n is None:
        raise Http404
    if not request.FILES.get("foto"):
        return JsonResponse({"detail": "Envie a foto do ticket."}, status=400)
    try:
        img = leitura.abrir_comprovante(request.FILES["foto"], abrir_imagem)
    except ValueError as e:
        return JsonResponse({"detail": str(e)}, status=400)
    try:
        emissao = date.fromisoformat(str(n.get("data_nf") or "")[:10])
    except ValueError:
        emissao = None
    # Foto de perto de um campo só (segunda foto da câmera guiada).
    campo = request.POST.get("campo") or ""
    if campo in ("volume", "peso"):
        try:
            return JsonResponse(leitura.ler_campo(img, campo, n.get("volume_m3")))
        except Exception:
            log.exception("Falha ao ler o campo %s da NF %s", campo, nota)
            return JsonResponse({"detail": "Não foi possível ler agora: digite do ticket."}, status=503)
    apontamento = getattr(carga, "apontamento", None)
    placa_apontada = (apontamento.placa if apontamento else "") or ""
    try:
        r = leitura.ler_ticket(img, nota, emissao, unidade_da_nota(n), n.get("volume_m3"), placa_apontada)
    except Exception:   # leitura é ajuda: falhou, a pessoa digita
        log.exception("Falha ao ler o ticket da NF %s", nota)
        return JsonResponse({"detail": "Não foi possível ler o ticket agora: preencha à mão."}, status=503)
    # Ticket de outro cliente: só acusa quando os dois lados são reconhecidos.
    r["cliente_nota"] = leitura.cliente_da_nota(n.get("cliente") or "")
    r.setdefault("cliente_detectado", "")
    r["cliente_diverge"] = bool(r["cliente_detectado"] and r["cliente_nota"]
                                and r["cliente_detectado"] != r["cliente_nota"])
    r["placa_apontada"] = placa_apontada
    r["emissao_nf"] = emissao.isoformat() if emissao else ""
    # placa_confere vem da leitura: tolera as trocas do OCR (S=5, O=0…)
    return JsonResponse(r)


def _fmt(v):
    return "" if v is None else f"{v:g}".replace(".", ",")


@login_required
def ver_foto(request, pk):
    """A foto (carimbada) — só para quem enxerga a nota."""
    t = get_object_or_404(tickets_visiveis(request.user), pk=pk)
    if not t.foto:
        raise Http404
    ext, tipo = (".pdf", "application/pdf") if t.eh_pdf else (".jpg", "image/jpeg")
    resp = FileResponse(t.foto.open("rb"), content_type=tipo)
    resp["Content-Disposition"] = f'inline; filename="ticket_nf{t.nota}{ext}"'
    resp["Cache-Control"] = "private, max-age=86400"
    return resp
