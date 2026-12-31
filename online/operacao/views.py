import json
from collections import Counter, defaultdict

from django.conf import settings
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render
from django.views.decorators.http import require_POST

from acessos.permissoes import fazendas_visiveis, requer, responde_pela_fazenda

from .calculo import DESTINOS, so_destino, somar
from .limites import aplicar_portal, ler_pct
from .models import Carga, Fazenda, OperacaoFazenda, OperacaoTalhao, Retrato

STATUS = [
    ("EM_PE", "Em pé", "gray"), ("DERRUBANDO", "Derrubando", "amber"),
    ("DERRUBADO", "Derrubado", "blue"), ("ARRASTANDO", "Arrastando", "amber"),
    ("ARRASTADO", "Arrastado", "blue"), ("PICANDO", "Picando", "amber"),
    ("TRANSPORTANDO", "Transportando", "amber"), ("FINALIZADO", "Finalizado", "green"),
]
_ROTULO = {k: (r, c) for k, r, c in STATUS}


def _status_efetivo(talhao, operacao):
    """O status do campo (OperacaoTalhao) vale por cima do que veio do desktop:
    desde 29/11/2026 o status só muda aqui."""
    return (operacao.status if operacao is not None and operacao.status else "") or talhao.status


def _apontamentos_por_talhao(fazenda_ids, destino=""):
    """{(jur_id, talhão do SGF): Counter(total, a_apontar, sem_nota, confirmado,
    pendente, aprovado, reprovado, historico, campo, conferidas)} — o andamento
    da conferência no campo. "a_apontar" é o mesmo que a tela Cargas a apontar
    mostra (nota em aberto); a carga sem apontamento e sem nota em aberto
    (romaneio do SGF sem NF na ZSD033N, ou nota sem situação do desktop) é
    "sem_nota": não dá para apontar, então não entra no "a apontar" nem no
    "campo" (13/12/2026: 118 a apontar no painel × 95 na tela; 30 eram sem
    nota — e não entregues: a entregue vira histórico no retrato). Em aberto
    e carregada fora do prazo da tela (apontamento.views.limite_a_apontar) é
    "antigas": também fica fora do "a apontar" e do "campo". destino
    "FS"/"EXTERNO": só as cargas para filial da FS / para cliente externo."""
    from apontamento.views import antiga, limite_a_apontar
    limite = limite_a_apontar()
    por = defaultdict(Counter)
    # Nota de complemento (carimbo do Administrador) não é carga: fica fora.
    cargas = Carga.objects.filter(ativa=True, fazenda_id__in=fazenda_ids).exclude(complemento__ativo=True)
    if destino:
        cargas = cargas.filter(tem_nota_cliente=destino == "EXTERNO")
    for jur, talhao, situacao, origem, em_aberto, data in cargas.values_list(
            "fazenda__jur_id", "talhao_sgf", "apontamento__situacao", "apontamento__origem", "em_aberto",
            "data_carregamento"):
        c = por[(jur, talhao)]
        c["total"] += 1
        if not situacao and not em_aberto:
            c["sem_nota"] += 1
            continue
        if not situacao and antiga(data, limite):
            c["antigas"] += 1
            continue
        c[(situacao or "A_APONTAR").lower()] += 1
        # Conferida = apontada pelo operador no campo; o registro histórico
        # (nota já entregue antes do apontamento existir) não conta. "campo" =
        # as que se conferem no campo (total − histórico): é a base do "X / Y"
        # (13/12/2026: "1 / 1699" parecia 1.698 a apontar; eram 1.598 histórico).
        if origem == "HISTORICO":
            c["historico"] += 1
        else:
            c["campo"] += 1
            if situacao:
                c["conferidas"] += 1
    return por


@requer("dashboard")
def dashboard(request):
    fazendas = list(fazendas_visiveis(request.user).prefetch_related("talhoes"))
    jur = request.GET.get("fazenda") or ""
    status = request.GET.get("status") or ""
    destino = _ler_destino(request)
    sel = [f for f in fazendas if not jur.isdigit() or f.jur_id == int(jur)]
    apont = _apontamentos_por_talhao([f.pk for f in sel], destino)
    # Colhido/arrastado/estoque editados aqui valem por cima do que veio do
    # desktop (o online é o dono desses três campos).
    do_campo = {(o.fazenda_id, o.talhao): o for o in
                OperacaoTalhao.objects.filter(fazenda__in=sel).select_related("alterado_por")}

    blocos, todas = [], []
    for f in sel:
        linhas = []
        for t in f.talhoes.all():
            o = do_campo.get((f.pk, t.codigo))
            st = _status_efetivo(t, o)
            if status and st != status:
                continue
            d = dict(t.dados)
            d["status"] = st
            d["rotulo_status"], d["cor_status"] = _ROTULO.get(st, (st, "gray"))
            d["apont"] = apont.get((f.jur_id, t.codigo), Counter())
            if o is not None:
                d.update({c: getattr(o, c) for c in OperacaoTalhao.CAMPOS})
                d["editado"] = o
            d["campos_op"] = [(c, r, d.get(c)) for c, r in
                              (("colhido_m3", "Colhido"), ("arrastado_m3", "Arrastado"), ("estoque_m3", "Estoque"))]
            linhas.append(so_destino(d, destino) if destino else d)
        if linhas:
            tot = somar(linhas)
            tot["apont"] = sum((l["apont"] for l in linhas), Counter())
            blocos.append({"fazenda": f, "linhas": linhas, "totais": tot})
            todas += linhas

    por_status = []
    contagem = Counter()
    area = Counter()
    for f in sel:
        for t in f.talhoes.all():
            st = _status_efetivo(t, do_campo.get((f.pk, t.codigo)))
            contagem[st] += 1
            area[st] += float(t.dados.get("area_ha") or 0)
    for k, r, c in STATUS:
        por_status.append({"status": k, "rotulo": r, "cor": c, "talhoes": contagem[k], "area_ha": area[k]})

    t = somar(todas)
    t["apont"] = sum((l["apont"] for l in todas), Counter())
    if request.GET.get("formato") == "xlsx":
        # "Relatório" (como o "Relatório da fazenda" do desktop): talhões
        # como na tela (mesmos filtros) + as cargas das fazendas escolhidas.
        from .exportar import resposta_xlsx, xlsx_dashboard
        cargas, _ = linhas_de_cargas(sel, destino=destino)
        nome = sel[0].nome if len(sel) == 1 else "todas as fazendas"
        return resposta_xlsx(xlsx_dashboard(blocos, t, cargas, destino), f"Operacao de Colheita - {nome}.xlsx")
    return render(request, "operacao/dashboard.html", {
        "retrato": Retrato.atual(), "fazendas": fazendas, "fazenda_sel": jur, "status_sel": status,
        "destino_sel": destino, "destino_opcoes": DESTINOS,
        "blocos": blocos, "t": t, "por_status": por_status, "status_opcoes": STATUS,
        "dias_a_apontar": settings.APONTAMENTO_DIAS_A_APONTAR,
        "pode_editar": request.perfil.pode("dashboard", escrita=True),
        # Limites de transporte e talhão novo: só o administrador (10/12/2026).
        "pode_configurar": request.perfil.administrador,
    })


def _ler_volume(v):
    """None para vazio; senão número ≥ 0 (aceita vírgula decimal)."""
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    try:
        v = float(str(v).strip().replace(".", "").replace(",", ".")) if isinstance(v, str) and "," in v             else float(v)
    except (TypeError, ValueError):
        raise ValueError("informe um número")
    if v < 0:
        raise ValueError("não pode ser negativo")
    return round(v, 3)


def _corpo(request):
    try:
        corpo = json.loads(request.body or b"{}")
    except ValueError:
        return None
    return corpo if isinstance(corpo, dict) else None


def _so_administrador():
    return JsonResponse({"detail": "Só o administrador configura os talhões."}, status=403)


@requer("dashboard")
def notas_pendentes(request):
    """Notas pendentes (13/12/2026, só o Administrador): notas não entregues
    há mais de alguns dias, pela causa provável (operacao/pendencias.py).
    POST carimba as cargas marcadas como nota de complemento."""
    from django.contrib import messages
    from django.core.exceptions import PermissionDenied
    from django.shortcuts import redirect

    from apontamento.servicos import RegraApontamento, marcar_complemento
    from . import pendencias as pd
    if not request.perfil.administrador:
        raise PermissionDenied("Só o Administrador vê as notas pendentes.")
    fazendas = list(fazendas_visiveis(request.user))
    if request.method == "POST":
        ids = [int(x) for x in request.POST.getlist("id_sgf") if x.isdigit()]
        feitas, erros = 0, []
        for c in Carga.objects.filter(id_sgf__in=ids, fazenda__in=fazendas):
            try:
                marcar_complemento(request.user, c, ativo=True)
                feitas += 1
            except RegraApontamento as e:
                erros.append(str(e))
        if feitas:
            messages.success(request, f"{feitas} carga(s) carimbada(s) como nota de complemento. "
                                      "O app recebe no próximo Atualizar.")
        for e in erros:
            messages.error(request, e)
        if not ids:
            messages.error(request, "Marque as cargas a carimbar.")
        return redirect(request.get_full_path())
    jur = request.GET.get("fazenda") or ""
    causa = request.GET.get("causa") or ""
    try:
        dias = int(request.GET.get("dias", pd.DIAS_PADRAO))
    except ValueError:
        dias = pd.DIAS_PADRAO
    if dias not in pd.DIAS_OPCOES:
        dias = pd.DIAS_PADRAO
    sel = [f for f in fazendas if not jur.isdigit() or f.jur_id == int(jur)]
    todas = pd.pendentes(sel, dias)
    linhas = [l for l in todas if not causa or l["causa"] == causa]
    if request.GET.get("formato") == "xlsx":
        from .exportar import resposta_xlsx, xlsx_pendencias
        return resposta_xlsx(xlsx_pendencias(linhas, dias), "Notas pendentes.xlsx")
    return render(request, "operacao/notas_pendentes.html", {
        "linhas": linhas, "resumo": pd.resumo(todas), "total": len(todas),
        "total_m3": sum(l["carga"].volume_nf_m3 or 0 for l in todas),
        "fazendas": fazendas, "fazenda_sel": jur, "causa_sel": causa, "rotulo_causa": pd.ROTULO.get(causa, ""),
        "dias_sel": dias, "dias_opcoes": pd.DIAS_OPCOES,
        "algum_carimbavel": any(l["pode_carimbar"] for l in linhas),
    })


@require_POST
@requer("dashboard", escrita=True)
def editar_talhao(request, jur_id, talhao):
    """Grava colhido/arrastado/estoque, o status e (só o administrador) o
    bloqueio de transporte de um talhão — os campos que vierem no JSON; os
    outros ficam como estão."""
    fazenda = get_object_or_404(Fazenda, jur_id=jur_id, ativa=True)
    if not responde_pela_fazenda(request.user, fazenda):
        return JsonResponse({"detail": "Esta fazenda não está sob sua responsabilidade."}, status=403)
    t = get_object_or_404(fazenda.talhoes, codigo=talhao.upper())
    corpo = _corpo(request)
    if corpo is None:
        return JsonResponse({"detail": "Requisição inválida."}, status=400)
    if "limite_transporte_pct" in corpo and not request.perfil.administrador:
        return _so_administrador()
    rotulos = {"colhido_m3": "Colhido", "arrastado_m3": "Arrastado", "estoque_m3": "Estoque"}
    o = OperacaoTalhao.objects.filter(fazenda=fazenda, talhao=t.codigo).first()
    if o is None:   # primeira edição: parte do que veio do desktop
        o = OperacaoTalhao(fazenda=fazenda, talhao=t.codigo, status=t.status or "",
                           **{c: t.dados.get(c) for c in OperacaoTalhao.CAMPOS})
    mudou = False
    for campo in OperacaoTalhao.CAMPOS:
        if campo in corpo:
            try:
                v = _ler_volume(corpo[campo])
            except ValueError as e:
                return JsonResponse({"detail": f"{rotulos[campo]}: {e}."}, status=400)
            mudou = mudou or v != getattr(o, campo)
            setattr(o, campo, v)
    if "status" in corpo:
        novo = str(corpo["status"] or "").strip().upper()
        if novo not in _ROTULO:
            return JsonResponse({"detail": "Status inválido."}, status=400)
        mudou = mudou or novo != o.status
        o.status = novo
    if "limite_transporte_pct" in corpo:
        try:
            lim = ler_pct(corpo["limite_transporte_pct"], "Bloqueio de transporte")
        except ValueError as e:
            return JsonResponse({"detail": str(e)}, status=400)
        mudou = mudou or not o.limite_definido or lim != o.limite_transporte_pct
        o.limite_transporte_pct, o.limite_definido = lim, True
    if mudou or o.pk is None:
        o.alterado_por = request.user
        o.save()
    if "limite_transporte_pct" in corpo:
        aplicar_portal(fazenda)
        t.refresh_from_db()
    st = _status_efetivo(t, o)
    return JsonResponse({"talhao": t.codigo, **{c: getattr(o, c) for c in OperacaoTalhao.CAMPOS},
                         "status": st, "rotulo_status": _ROTULO.get(st, (st, "gray"))[0],
                         "cor_status": _ROTULO.get(st, (st, "gray"))[1],
                         "alterado_por": request.user.get_full_name() or request.user.username,
                         "bloqueado": t.bloqueado, "saldo_ate_bloqueio_m3": t.saldo_ate_bloqueio_m3})


def _fazenda_do_admin(request, jur_id):
    """(fazenda, None) ou (None, resposta de erro)."""
    if not request.perfil.administrador:
        return None, _so_administrador()
    fazenda = get_object_or_404(Fazenda, jur_id=jur_id, ativa=True)
    return fazenda, None


@require_POST
@requer("dashboard", escrita=True)
def editar_fazenda(request, jur_id):
    """Bloqueio de transporte padrão da fazenda (vale para os talhões sem
    limite próprio). Só o administrador."""
    fazenda, erro = _fazenda_do_admin(request, jur_id)
    if erro:
        return erro
    corpo = _corpo(request)
    if corpo is None or "limite_transporte_pct" not in corpo:
        return JsonResponse({"detail": "Requisição inválida."}, status=400)
    try:
        lim = ler_pct(corpo["limite_transporte_pct"], "Bloqueio de transporte padrão")
    except ValueError as e:
        return JsonResponse({"detail": str(e)}, status=400)
    o = OperacaoFazenda.objects.filter(fazenda=fazenda).first() or OperacaoFazenda(fazenda=fazenda)
    if o.pk is None or o.limite_transporte_pct != lim:
        o.limite_transporte_pct, o.alterado_por = lim, request.user
        o.save()
    aplicar_portal(fazenda)
    return JsonResponse({"jur_id": fazenda.jur_id, "limite_transporte_pct": lim,
                         "bloqueados": fazenda.talhoes.filter(bloqueado=True).count()})


def _ler_positivo(v, rotulo, zero_ok):
    try:
        v = float(str(v).strip().replace(",", "."))
    except (TypeError, ValueError):
        raise ValueError(f"{rotulo}: informe um número.")
    if v < 0 or (v == 0 and not zero_ok):
        raise ValueError(f"{rotulo}: deve ser maior que zero." if not zero_ok
                         else f"{rotulo}: não pode ser negativo.")
    return round(v, 4)


@require_POST
@requer("dashboard", escrita=True)
def criar_talhao(request, jur_id):
    """Talhão novo, criado no Portal pelo administrador: código, área (ha),
    volume do inventário (m³/ha) e, opcional, o bloqueio de transporte. Vale
    na hora aqui; o desktop o cria na próxima sincronização e, a partir daí,
    área e m³/ha são do desktop."""
    fazenda, erro = _fazenda_do_admin(request, jur_id)
    if erro:
        return erro
    corpo = _corpo(request)
    if corpo is None:
        return JsonResponse({"detail": "Requisição inválida."}, status=400)
    codigo = str(corpo.get("talhao") or "").strip().upper()
    if not codigo:
        return JsonResponse({"detail": "Informe o talhão."}, status=400)
    if len(codigo) > 30:
        return JsonResponse({"detail": "Talhão: no máximo 30 caracteres."}, status=400)
    if fazenda.talhoes.filter(codigo=codigo).exists():
        return JsonResponse({"detail": f"O talhão {codigo} já existe nesta fazenda."}, status=400)
    try:
        area = _ler_positivo(corpo.get("area_ha"), "Área (ha)", zero_ok=False)
        vol_ha = _ler_positivo(corpo.get("volume_m3_ha"), "Volume do inventário (m³/ha)", zero_ok=True)
        lim = ler_pct(corpo.get("limite_transporte_pct"), "Bloqueio de transporte")
    except ValueError as e:
        return JsonResponse({"detail": str(e)}, status=400)
    # Talhão que existiu e saiu do inventário do desktop pode ter sobrado aqui.
    o = OperacaoTalhao.objects.filter(fazenda=fazenda, talhao=codigo).first() \
        or OperacaoTalhao(fazenda=fazenda, talhao=codigo)
    o.novo, o.area_ha, o.volume_m3_ha, o.status = True, area, vol_ha, "EM_PE"
    o.limite_transporte_pct, o.limite_definido = lim, lim is not None
    o.alterado_por = request.user
    o.save()
    aplicar_portal(fazenda)
    return JsonResponse({"jur_id": fazenda.jur_id, "talhao": codigo, "area_ha": area,
                         "volume_m3_ha": vol_ha, "limite_transporte_pct": lim}, status=201)


# Situação da nota, a mesma classificação do desktop (florestal.py::_colheita_notas).
SITUACOES_NF = [
    ("ENTREGUE", "Entregue", "green", "FS: entrada na ZCP015 · Cliente: medida na Medição Clientes"),
    ("TICKET", "Entregue (ticket)", "blue", "Cliente: ainda fora da Medição Clientes, com ticket de descarga lançado"),
    ("COMPLEMENTAR", "Complementar", "blue", "Nota complementar: entregue com o próprio volume faturado"),
    ("EM_ABERTO", "Em aberto", "amber", "FS: sem entrada na ZCP015 · Cliente: sem medição nem ticket"),
    ("SEM_FATOR", "Sem fator", "red", "Nota em tonelada sem fator de conversão: fora dos volumes"),
    ("SEM_NOTA", "Sem nota", "gray", "Romaneio do SGF ainda sem nota na ZSD033N"),
]
_SIT_NF = {k: (r, c, d) for k, r, c, d in SITUACOES_NF}


def _situacao_nf(notas):
    """Situação da carga pelas notas: uma nota em aberto deixa a carga em
    aberto; sem nota (ou nota sem situação, retrato antigo) = SEM_NOTA."""
    sts = {n.get("status") for n in notas if n.get("status") in _SIT_NF}
    if not sts:
        return "SEM_NOTA"
    for k in ("SEM_FATOR", "EM_ABERTO"):
        if k in sts:
            return k
    # Todas entregues (medição, ticket ou complementar): uma só, ela; misturadas, "Entregue".
    return sts.pop() if len(sts) == 1 else "ENTREGUE"


def _ler_destino(request):
    d = request.GET.get("destino") or ""
    return d if d in dict(DESTINOS) else ""


def linhas_de_cargas(fazendas, codigo="", destino="", sit=""):
    """(linhas, contagem por situação da NF) das cargas das fazendas — de um
    talhão (`codigo`: as do SGF nele + as que um apontamento aprovado trouxe
    de outro) ou de todos. Base da abertura do talhão e dos Excel."""
    from django.db.models import Q

    from apontamento.models import Apontamento

    qs = (Carga.objects.filter(fazenda__in=fazendas, ativa=True)
          .select_related("fazenda", "apontamento__operador", "complemento")
          .order_by("fazenda__nome", "-data_carregamento", "-id_sgf"))
    if codigo:
        qs = qs.filter(Q(talhao_sgf=codigo) | Q(apontamento__talhao_apontado=codigo,
                                                apontamento__situacao=Apontamento.APROVADO))
    if destino:
        qs = qs.filter(tem_nota_cliente=destino == "EXTERNO")
    linhas, cont = [], Counter()
    for c in qs:
        a = getattr(c, "apontamento", None)
        comp = getattr(c, "complemento", None)
        s = _situacao_nf(c.notas)
        cont[s] += 1
        if sit and s != sit:
            continue
        aprovado = a.talhao_apontado if a and a.situacao == Apontamento.APROVADO else ""
        # O talhão em que a carga conta: o aprovado, senão o do SGF.
        talhao = aprovado or c.talhao_sgf
        entregas = [n["data_entrega"] for n in c.notas if n.get("data_entrega")]
        linhas.append({
            "carga": c, "apontamento": a, "situacao_nf": s, "sit": _SIT_NF[s], "talhao": talhao,
            "complemento": bool(comp and comp.ativo),
            "fs": bool(c.notas) and not c.tem_nota_cliente,
            "entrega": max(entregas) if entregas else None,
            # Apontamento aprovado em outro talhão: na abertura do talhão do
            # SGF ela aparece com "foi para"; no talhão aprovado, "veio de".
            "veio_de": (c.talhao_sgf if aprovado and c.talhao_sgf != aprovado
                        and codigo in ("", aprovado) else ""),
            "foi_para": aprovado if codigo and aprovado and aprovado != codigo else "",
        })
    return linhas, cont


@requer("dashboard")
def cargas_do_talhao(request, jur_id, talhao):
    """Abertura do talhão (12/12/2026, como o clique no talhão da Colheita do
    desktop): as cargas do SGF do talhão, com as notas, a situação de cada
    nota e a conferência no campo; ?formato=xlsx exporta o que está na tela."""
    from django.http import Http404

    fazenda = get_object_or_404(Fazenda, jur_id=jur_id, ativa=True)
    if not responde_pela_fazenda(request.user, fazenda):
        raise Http404
    codigo = talhao.upper()
    destino = _ler_destino(request)
    sit = request.GET.get("nf") or ""
    linhas, cont = linhas_de_cargas([fazenda], codigo, destino, sit)
    from apontamento.views import antiga, limite_a_apontar
    limite = limite_a_apontar()
    if request.GET.get("formato") == "xlsx":
        from .exportar import resposta_xlsx, xlsx_talhao
        return resposta_xlsx(xlsx_talhao(fazenda, codigo, linhas, destino),
                             f"Talhao {codigo} - {fazenda.nome}.xlsx")
    entregues = [l["carga"].volume_entregue_m3 for l in linhas if l["carga"].volume_entregue_m3 is not None]
    total = {"cargas": len(linhas), "m3": sum(l["carga"].volume_nf_m3 or 0 for l in linhas),
             "entregue_m3": sum(entregues), "entregues": len(entregues),
             "conferidas": sum(1 for l in linhas if l["apontamento"] and l["apontamento"].origem != "HISTORICO"),
             "campo": sum(1 for l in linhas if (l["apontamento"] and l["apontamento"].origem != "HISTORICO")
                          or (not l["apontamento"] and l["carga"].em_aberto and not antiga(l["carga"], limite)))}
    return render(request, "operacao/cargas_talhao.html", {
        "fazenda": fazenda, "talhao": codigo, "linhas": linhas, "total": total,
        "destino_sel": destino, "destino_opcoes": DESTINOS, "nf_sel": sit,
        "situacoes": [(k, r, cont[k]) for k, r, _c, _d in SITUACOES_NF if cont[k]],
        "todas": sum(cont.values()),
    })


@requer("mapa")
def mapa(request):
    """Mapa da fazenda e geolocalização dos talhões (12/12/2026). Por
    enquanto só a tela: o mapa espera o contorno dos talhões (KML, shapefile
    ou GeoJSON), que quem tem escrita vai subir na parte Geolocalização."""
    fazendas = list(fazendas_visiveis(request.user))
    jur = request.GET.get("fazenda") or ""
    fazenda = next((f for f in fazendas if jur.isdigit() and f.jur_id == int(jur)),
                   fazendas[0] if fazendas else None)
    return render(request, "operacao/mapa.html", {
        "fazendas": fazendas, "fazenda": fazenda,
        "pode_configurar": request.perfil.pode("mapa", escrita=True),
    })


@requer("carregamento")
def carregamento(request):
    """Carregamento diário e mensal das fazendas (as notas apontadas no
    campo) — ver operacao/carregamento.py."""
    from datetime import date

    from django.utils import timezone

    from apontamento.models import Apontamento

    from .carregamento import linhas_de, resumir

    fazendas = list(fazendas_visiveis(request.user))
    jur = request.GET.get("fazenda") or ""
    sel = [f for f in fazendas if not jur.isdigit() or f.jur_id == int(jur)]
    mes = request.GET.get("mes") or timezone.localdate().strftime("%Y-%m")
    try:
        ano, m = (int(x) for x in mes.split("-"))
        date(ano, m, 1)
    except ValueError:
        mes = timezone.localdate().strftime("%Y-%m")
    apontamentos = (Apontamento.objects.filter(carga__fazenda__in=sel)
                    .select_related("carga__fazenda", "operador", "foto_placa").order_by("apontado_em"))
    linhas = linhas_de(apontamentos)
    dados = resumir(linhas, mes)
    dia_txt = request.GET.get("dia") or ""
    notas_do_dia = []
    if dia_txt:
        try:
            dia = date.fromisoformat(dia_txt)
            notas_do_dia = [l for l in linhas if l["dia"] == dia]
        except ValueError:
            dia_txt = ""
    from .carregamento import texto_dia, texto_mes
    titulo = sel[0].nome if len(sel) == 1 else "todas as fazendas"
    return render(request, "operacao/carregamento.html", {
        **dados, "fazendas": fazendas, "fazenda_sel": jur, "dia_sel": dia_txt, "notas_do_dia": notas_do_dia,
        "varias_fazendas": len(sel) > 1,
        "texto_mes": texto_mes(dados, titulo),
        "texto_dia": texto_dia(notas_do_dia, date.fromisoformat(dia_txt), titulo) if dia_txt else "",
    })
