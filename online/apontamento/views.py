from datetime import date, datetime, timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from acessos.permissoes import fazendas_visiveis, requer
from operacao.models import Carga

from .models import Apontamento, Notificacao
from .regras import vigentes
from .servicos import RegraApontamento, apontar, decidir, em_aprovacao

POR_PAGINA = 30


def limite_a_apontar():
    """Carregamento mais antigo que ainda aparece para apontar, ou None (sem
    prazo) — ver settings.APONTAMENTO_DIAS_A_APONTAR."""
    dias = settings.APONTAMENTO_DIAS_A_APONTAR
    return timezone.now() - timedelta(days=dias) if dias else None


def antiga(carga_ou_data, limite):
    """Carregada antes do limite (carga sem data, como a de fora do SGF, nunca é)."""
    d = getattr(carga_ou_data, "data_carregamento", carga_ou_data)
    return limite is not None and d is not None and d < limite


def cargas_a_apontar(fazendas):
    """Só as disponíveis: não apontadas, com a nota em aberto (não entregue),
    que não são nota de complemento (carimbo do Administrador) e carregadas
    dentro do prazo (limite_a_apontar; a carga de fora do SGF não tem data e
    fica). Fora do prazo ainda dá para apontar lendo a nota."""
    qs = (Carga.objects.filter(ativa=True, fazenda__in=fazendas, apontamento__isnull=True, em_aberto=True)
          .exclude(complemento__ativo=True))
    limite = limite_a_apontar()
    if limite is not None:
        qs = qs.filter(Q(data_carregamento__isnull=True) | Q(data_carregamento__gte=limite))
    return qs


_DIAS = ["segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo"]


@requer("apontar")
def inicio_campo(request):
    """Início de quem trabalha no campo: o botão de ler a nota e atalhos
    grandes com o que está pendente (cargas, tickets, aprovações)."""
    from operacao.models import Talhao
    p = request.perfil
    fazendas = fazendas_visiveis(request.user)
    nomes = list(fazendas.values_list("nome", flat=True)[:3])
    n_fazendas = fazendas.count()
    hoje = timezone.localdate()
    a_apontar = cargas_a_apontar(fazendas).count()
    ctx = {
        "titulo_fazenda": (nomes[0] if n_fazendas == 1 else f"{n_fazendas} fazendas") if n_fazendas else "Nenhuma fazenda",
        "dia": f"{_DIAS[hoje.weekday()]}, {hoje:%d/%m}",
        "hoje_iso": hoje.isoformat(),
        "pode_escrever": p.pode("apontar", escrita=True),
        "a_apontar": a_apontar,
        "apontadas_hoje": Apontamento.objects.filter(carga__fazenda__in=fazendas, apontado_em__date=hoje).count(),
        "bloqueados": Talhao.objects.filter(fazenda__in=fazendas, bloqueado=True).count(),
        "meus_pendentes": Apontamento.objects.filter(operador=request.user, situacao=Apontamento.PENDENTE).count(),
    }
    if p.pode("descarga"):
        from descarga.servicos import pendentes
        ctx["tickets_a_lancar"] = len(pendentes(request.user))
    return render(request, "apontamento/inicio.html", ctx)


SEM_DESTINO = "Sem destino"


def _destino(carga):
    return carga.cliente or SEM_DESTINO


@requer("apontar")
def cargas(request):
    """Cargas do SGF ainda sem apontamento, das fazendas do usuário,
    separadas por destino (cliente da nota; pedido de 12/12/2026), da mais
    recente para a mais antiga em cada um. Filtro por fazenda e destino;
    busca por nota, romaneio ou placa. Sem paginação: ela cortaria os grupos
    (eram ~230 cargas em aberto em 12/2026)."""
    from collections import Counter
    fazendas = fazendas_visiveis(request.user)
    qs = cargas_a_apontar(fazendas).select_related("fazenda")
    jur = request.GET.get("fazenda") or ""
    if jur.isdigit():
        qs = qs.filter(fazenda__jur_id=int(jur))
    todas = list(qs)
    por_destino = Counter(_destino(c) for c in todas)
    destino = request.GET.get("destino") or ""
    if destino not in por_destino:
        destino = ""
    q = (request.GET.get("q") or "").strip().upper()
    lista = [c for c in todas if (not destino or _destino(c) == destino) and (not q or q in c.busca)]
    grupos = {}
    for c in lista:
        grupos.setdefault(_destino(c), []).append(c)
    grupos = [{"destino": d, "cargas": cs, "m3": sum(c.volume_nf_m3 or 0 for c in cs)}
              for d, cs in sorted(grupos.items(), key=lambda kv: (kv[0] == SEM_DESTINO, kv[0]))]
    complementos = []
    if request.perfil.administrador:
        from .models import Complemento
        complementos = list(Complemento.objects.filter(ativo=True, carga__fazenda__in=fazendas)
                            .select_related("carga__fazenda", "marcado_por")[:50])
    return render(request, "apontamento/cargas.html", {
        "pode_escrever": request.perfil.pode("apontar", escrita=True), "cargas": lista, "grupos": grupos,
        "fazendas": fazendas, "fazenda_sel": jur, "q": q,
        "e_admin": request.perfil.administrador, "complementos": complementos,
        "destinos": sorted(por_destino.items(), key=lambda kv: (kv[0] == SEM_DESTINO, kv[0])),
        "destino_sel": destino,
    })


@requer("apontar")
def ler_chave(request):
    """Leitor do código de barras do DANFE (câmera, leitor USB/Bluetooth ou
    chave digitada): acha a carga da nota nas fazendas do usuário.
    - uma carga a apontar → abre o apontamento dela;
    - já apontada → avisa como ficou;
    - mais de uma (mesmo número e mês) → lista para escolher;
    - nenhuma → explica (a carga ainda não chegou do SGF, ou é de outra fazenda)."""
    from .chave_nfe import ChaveInvalida, cargas_da_chave, formatar_cnpj, ler_chave as ler

    texto = request.GET.get("chave") or ""
    try:
        chave = ler(texto)
    except ChaveInvalida as e:
        messages.error(request, str(e))
        return redirect("apontamento:cargas")
    fazendas = fazendas_visiveis(request.user)
    achadas = cargas_da_chave(chave, Carga.objects.filter(ativa=True, fazenda__in=fazendas)
                              .select_related("fazenda", "apontamento"))
    if not achadas:
        # Carga de outra fazenda (que o usuário não vê): não é dele.
        if cargas_da_chave(chave, Carga.objects.filter(ativa=True).exclude(fazenda__in=fazendas)):
            messages.warning(request, f"NF {chave.nota} (série {chave.serie}, emitida em {chave.mes_ano}) não está "
                                      "nas cargas do SGF das suas fazendas: é de uma carga de outra fazenda.")
            return redirect("apontamento:cargas")
        # Só nota emitida pela FS Florestal (CNPJs da ZSD033N).
        fs = emitentes_fs()
        if fs and chave.cnpj not in fs:
            messages.error(request, f"NF {chave.nota}: o emitente (CNPJ {formatar_cnpj(chave.cnpj)}) não é "
                                    "uma filial da FS Florestal. Confira se é a nota certa.")
            return redirect("apontamento:cargas")
        # Venda fora do SGF (ou carga do SGF que ainda não chegou): o operador
        # confirma e escolhe a fazenda.
        return redirect(f"{reverse('apontamento:fora_sgf')}?chave={chave.chave}")
    from .models import Complemento
    complementos = set(Complemento.objects.filter(carga__in=achadas, ativo=True).values_list("carga_id", flat=True))
    if len(achadas) == 1 and achadas[0].pk in complementos:
        messages.info(request, f"NF {chave.nota} está marcada como nota de complemento: não tem carga para apontar.")
        return redirect("apontamento:cargas")
    achadas = [c for c in achadas if c.pk not in complementos]
    pendentes = [c for c in achadas if not hasattr(c, "apontamento") and c.em_aberto]
    # Apontamento histórico (nota entregue, apontamento/historico.py) não é
    # "apontada por alguém": o que importa dizer é que já foi entregue.
    no_campo = lambda c: hasattr(c, "apontamento") and c.apontamento.origem != c.apontamento.HISTORICO
    if not pendentes and not any(no_campo(c) for c in achadas):
        messages.error(request, f"NF {chave.nota} não está disponível para apontamento: já foi entregue.")
        return redirect("apontamento:cargas")
    if len(achadas) == 1 and not pendentes:
        a = achadas[0].apontamento
        messages.info(request, f"NF {chave.nota} já foi apontada no talhão {a.talhao_apontado} "
                               f"({a.get_situacao_display().lower()}) por "
                               f"{a.operador.get_full_name() or a.operador.username}.")
        return redirect("apontamento:cargas")
    if len(pendentes) == 1 and len(achadas) == 1:
        return redirect("apontamento:apontar", id_sgf=pendentes[0].id_sgf)
    lista = pendentes or achadas
    return render(request, "apontamento/cargas.html", {
        "pode_escrever": request.perfil.pode("apontar", escrita=True),
        "cargas": lista, "grupos": [{"destino": "", "cargas": lista, "m3": None}],
        "fazendas": fazendas, "fazenda_sel": "", "q": "",
        "titulo_chave": f"NF {chave.nota} emitida em {chave.mes_ano}: {len(achadas)} cargas com esse número. "
                        "Escolha a carga.",
    })


def emitentes_fs():
    """CNPJs da FS Florestal: os que o desktop manda no retrato (pela ZSD033N);
    sem eles ainda, os das chaves que já vieram nas cargas."""
    from operacao.models import Retrato
    from .chave_nfe import emitentes
    r = Retrato.atual()
    return set(r.emitentes) if r and r.emitentes else emitentes(Carga.objects.all())


@requer("apontar", escrita=True)
def nota_fora_sgf(request):
    """Nota lida no DANFE que não está em nenhuma carga do SGF: venda da FS
    Florestal feita fora do SGF. O operador confirma e escolhe a fazenda; a
    carga é criada e segue o apontamento de sempre (talhão do inventário,
    foto da placa)."""
    from .chave_nfe import ChaveInvalida, cargas_da_chave, emitentes, formatar_cnpj, ler_chave as ler
    from .servicos import criar_carga_fora_sgf

    try:
        chave = ler(request.POST.get("chave") or request.GET.get("chave") or "")
    except ChaveInvalida as e:
        messages.error(request, str(e))
        return redirect("apontamento:cargas")
    fazendas = list(fazendas_visiveis(request.user).filter(ativa=True).order_by("nome"))
    ja = [c for c in cargas_da_chave(chave, Carga.objects.filter(ativa=True)) if c.fazenda in fazendas]
    if ja:
        return redirect("apontamento:apontar", id_sgf=ja[0].id_sgf)
    fs = emitentes_fs()
    if fs and chave.cnpj not in fs:
        messages.error(request, f"NF {chave.nota}: o emitente (CNPJ {formatar_cnpj(chave.cnpj)}) não é "
                                "uma filial da FS Florestal.")
        return redirect("apontamento:cargas")
    if not fazendas:
        messages.error(request, "Você não responde por nenhuma fazenda.")
        return redirect("apontamento:cargas")
    if request.method == "POST":
        faz = next((f for f in fazendas if str(f.jur_id) == request.POST.get("fazenda")), None)
        if faz is None:
            messages.error(request, "Escolha a fazenda.")
        else:
            carga = criar_carga_fora_sgf(chave, faz)
            return redirect("apontamento:apontar", id_sgf=carga.id_sgf)
    # Aviso: emitente que nunca faturou para a fazenda (pelas chaves das cargas dela).
    opcoes = []
    for f in fazendas:
        vistos = emitentes(Carga.objects.filter(fazenda=f))
        opcoes.append({"fazenda": f, "aviso": bool(vistos) and chave.cnpj not in vistos})
    return render(request, "apontamento/fora_sgf.html", {
        "chave": chave, "cnpj": formatar_cnpj(chave.cnpj), "opcoes": opcoes,
        "unica": opcoes[0]["fazenda"].jur_id if len(opcoes) == 1 else None,
    })


@requer("apontar")
def apontar_carga(request, id_sgf):
    from operacao.logbio import para_json, programados
    carga = get_object_or_404(Carga.objects.select_related("fazenda"), id_sgf=id_sgf,
                              fazenda__in=fazendas_visiveis(request.user))
    if not carga.em_aberto:
        messages.error(request, f"NF {carga.numeros_nf} não está disponível para apontamento: já foi entregue "
                                "ou ainda não tem nota emitida.")
        return redirect("apontamento:cargas")
    if hasattr(carga, "apontamento"):
        messages.info(request, "Esta carga já foi apontada.")
        return redirect("apontamento:cargas")
    talhoes = list(carga.fazenda.talhoes.all())
    escolhido = request.POST.get("talhao", carga.talhao_sgf)
    pode_escrever = request.perfil.pode("apontar", escrita=True)
    if request.method == "POST" and not pode_escrever:
        messages.error(request, "Seu acesso ao apontamento é só de leitura.")
    elif request.method == "POST":
        from .models import FotoPlaca
        foto = None
        if (request.POST.get("foto_id") or "").isdigit():
            foto = FotoPlaca.objects.filter(pk=int(request.POST["foto_id"]), carga=carga,
                                            usuario=request.user, apontamento__isnull=True).first()
        placa = (request.POST.get("placa") or "").strip()
        try:
            if settings.APONTAMENTO_EXIGE_FOTO and foto is None:
                raise RegraApontamento("Tire a foto da placa do caminhão (com a localização) antes de confirmar.")
            if settings.APONTAMENTO_EXIGE_FOTO and not placa:
                raise RegraApontamento("Informe a placa do caminhão.")
            a = apontar(request.user, carga, escolhido, request.POST.get("observacao"), placa=placa, foto=foto)
        except RegraApontamento as e:
            messages.error(request, str(e))
        else:
            if a.situacao == Apontamento.CONFIRMADO:
                messages.success(request, f"NF {carga.numeros_nf} confirmada no talhão {a.talhao_apontado}.")
            else:
                messages.warning(request, f"NF {carga.numeros_nf} enviada para aprovação: "
                                          f"{a.motivos_texto.lower()}.")
            return redirect("apontamento:cargas")
    return render(request, "apontamento/apontar.html", {
        "carga": carga, "talhoes": talhoes, "escolhido": escolhido, "pode_escrever": pode_escrever,
        # Bloqueados (fora o do SGF, que sempre pode ser escolhido): ficam recolhidos.
        "bloqueados": [t for t in talhoes if t.bloqueado and t.codigo != carga.talhao_sgf],
        "observacao": request.POST.get("observacao", ""),
        "placa": request.POST.get("placa", ""), "foto_id": request.POST.get("foto_id", ""),
        "exige_foto": settings.APONTAMENTO_EXIGE_FOTO,
        "avulsa_aprova": carga.avulsa and Apontamento.NOTA_FORA_SGF in vigentes(),
        "pode_complemento": request.perfil.administrador and not carga.avulsa,
        # Caminhão programado no LogBio (13/12/2026): sugestão de placa + aviso.
        "programados": para_json(programados(carga)),
    })


@require_POST
@requer("apontar")
def complemento(request, id_sgf):
    """Administrador carimba a carga como nota de complemento (ou desfaz)."""
    from .servicos import marcar_complemento
    carga = get_object_or_404(Carga, id_sgf=id_sgf, fazenda__in=fazendas_visiveis(request.user))
    ativo = request.POST.get("acao") != "desfazer"
    try:
        marcar_complemento(request.user, carga, ativo=ativo)
    except RegraApontamento as e:
        messages.error(request, str(e))
        return redirect("apontamento:apontar", id_sgf=id_sgf) if ativo else redirect("apontamento:cargas")
    if ativo:
        messages.success(request, f"NF {carga.numeros_nf} marcada como nota de complemento: saiu da lista "
                                  "de apontamento. O app recebe no próximo Atualizar.")
    else:
        messages.success(request, f"NF {carga.numeros_nf} voltou para a lista de apontamento.")
    return redirect("apontamento:cargas")


def _numero(v, minimo=None, maximo=None):
    try:
        v = float(str(v).replace(",", "."))
    except (TypeError, ValueError):
        return None
    if (minimo is not None and v < minimo) or (maximo is not None and v > maximo):
        return None
    return v


@require_POST
@requer("apontar", escrita=True)
def foto_placa(request, id_sgf):
    """Recebe a foto da placa tirada na câmera do app + o GPS do aparelho no
    momento da foto; lê a placa, carimba localização e data/hora NA foto
    (EXIF + faixa impressa) e guarda. Devolve a placa lida para preencher o
    campo."""
    from django.core.files.base import ContentFile
    from django.http import JsonResponse
    from .models import FotoPlaca
    from .placa import abrir_imagem, carimbar, formatar_placa, gps_do_exif, ler_placa_e_caixa

    carga = get_object_or_404(Carga.objects.select_related("fazenda"), id_sgf=id_sgf,
                              fazenda__in=fazendas_visiveis(request.user))
    if hasattr(carga, "apontamento") or not carga.em_aberto:
        return JsonResponse({"detail": "Esta carga não está disponível para apontamento."}, status=400)
    arquivo = request.FILES.get("foto")
    if not arquivo:
        return JsonResponse({"detail": "Foto não enviada."}, status=400)
    lat = _numero(request.POST.get("latitude"), -90, 90)
    lon = _numero(request.POST.get("longitude"), -180, 180)
    precisao = _numero(request.POST.get("precisao"), 0)
    try:
        img = abrir_imagem(arquivo)
    except ValueError as e:
        return JsonResponse({"detail": str(e)}, status=400)
    exif = gps_do_exif(img)
    # A localização é registro, não condição: sem ela (GPS negado, desligado
    # ou sem sinal) a placa é lida do mesmo jeito e a foto fica marcada.
    if (lat is None or lon is None) and exif is not None:
        lat, lon = exif
    if lat is None or lon is None:
        lat = lon = precisao = None
    tirada = _numero(request.POST.get("tirada_em"), 0)
    agora = timezone.localtime()
    placa, conf, caixa = ler_placa_e_caixa(img)
    flash = request.POST.get("flash") == "1"
    jpeg = carimbar(img, lat, lon, precisao or 0, agora, [
        f"{carga.fazenda.nome} - NF {carga.numeros_nf} - {request.user.get_full_name() or request.user.username}",
        f"Placa lida: {formatar_placa(placa) or 'não identificada'}" + ("  (flash)" if flash else ""),
    ], caixa_placa=caixa)
    foto = FotoPlaca(carga=carga, usuario=request.user, placa_lida=placa or "", confianca=conf,
                     latitude=lat, longitude=lon, precisao_m=precisao,
                     latitude_exif=exif[0] if exif else None, longitude_exif=exif[1] if exif else None,
                     tirada_em=(datetime.fromtimestamp(tirada / 1000, tz=timezone.get_current_timezone())
                                if tirada else None),
                     recebida_em=agora, flash=flash)
    foto.arquivo.save("placa.jpg", ContentFile(jpeg), save=False)
    foto.save()
    return JsonResponse({"id": foto.pk, "placa": placa or "", "confianca": conf,
                         "url": reverse("apontamento:ver_foto", args=[foto.pk]),
                         "recebida_em": agora.strftime("%d/%m/%Y %H:%M:%S"),
                         "latitude": lat, "longitude": lon, "precisao": precisao,
                         "sem_localizacao": lat is None})


@login_required
def ver_foto(request, pk):
    """A foto (carimbada) — só para quem enxerga a fazenda da carga."""
    from django.http import FileResponse, Http404
    from .models import FotoPlaca
    foto = get_object_or_404(FotoPlaca.objects.select_related("carga__fazenda"), pk=pk)
    if not fazendas_visiveis(request.user).filter(pk=foto.carga.fazenda_id).exists():
        raise Http404
    resp = FileResponse(foto.arquivo.open("rb"), content_type="image/jpeg")
    resp["Content-Disposition"] = f'inline; filename="placa_nf{foto.carga.numeros_nf.split(",")[0]}.jpg"'
    resp["Cache-Control"] = "private, max-age=86400"
    return resp


def _lista(request, qs, titulo, ajuda):
    """Lista de apontamentos com filtro por dia (do apontamento) e por
    situação, paginada. O dia vazio mostra todos."""
    dia_txt = request.GET.get("dia") or ""
    dia = None
    if dia_txt:
        try:
            dia = date.fromisoformat(dia_txt)
        except ValueError:
            messages.error(request, "Dia inválido.")
            dia_txt = ""
    if dia:
        qs = qs.filter(apontado_em__date=dia)
    situacao = request.GET.get("situacao") or ""
    if situacao in dict(Apontamento.SITUACOES):
        qs = qs.filter(situacao=situacao)
    else:
        situacao = ""
    filtros = {k: v for k, v in (("dia", dia_txt), ("situacao", situacao)) if v}
    return render(request, "apontamento/lista.html", {
        "titulo": titulo, "ajuda": ajuda, "dia": dia_txt, "situacao": situacao,
        "situacoes": Apontamento.SITUACOES, "filtros": filtros,
        "hoje": timezone.localdate().isoformat(),
        "pagina": Paginator(qs, POR_PAGINA).get_page(request.GET.get("pagina")),
    })


def _data_do_filtro(request, campo, rotulo):
    """date do parâmetro `campo` (AAAA-MM-DD) ou None; inválido avisa e ignora."""
    txt = request.GET.get(campo) or ""
    if not txt:
        return None
    try:
        return date.fromisoformat(txt)
    except ValueError:
        messages.error(request, f"{rotulo} inválida.")
        return None


@requer("apontamentos")
def equipe(request):
    """Apontamentos da equipe (supervisão, 29/11/2026): os de TODOS nas
    fazendas que o usuário enxerga, filtrados por operador, período, talhão
    (o apontado ou o do SGF), fazenda e situação, com o resumo por operador."""
    from django.contrib.auth import get_user_model
    from django.db.models import Count, F, Q, Sum

    fazendas = fazendas_visiveis(request.user)
    # Sem o registro HISTÓRICO (nota já entregue antes do apontamento existir):
    # não é conferência de ninguém no campo — o Dashboard também não o conta.
    base = (Apontamento.objects.filter(carga__fazenda__in=fazendas)
            .exclude(origem=Apontamento.HISTORICO))
    qs = base
    filtros = {}
    de = _data_do_filtro(request, "de", "Data inicial")
    ate = _data_do_filtro(request, "ate", "Data final")
    if de and ate and de > ate:
        de, ate = ate, de
    if de:
        qs = qs.filter(apontado_em__date__gte=de)
        filtros["de"] = de.isoformat()
    if ate:
        qs = qs.filter(apontado_em__date__lte=ate)
        filtros["ate"] = ate.isoformat()
    operador = request.GET.get("operador") or ""
    if operador.isdigit():
        qs = qs.filter(operador_id=int(operador))
        filtros["operador"] = operador
    talhao = (request.GET.get("talhao") or "").strip().upper()
    if talhao:
        qs = qs.filter(Q(talhao_apontado__iexact=talhao) | Q(talhao_sgf__iexact=talhao))
        filtros["talhao"] = talhao
    fazenda = request.GET.get("fazenda") or ""
    if fazenda.isdigit():
        qs = qs.filter(carga__fazenda__jur_id=int(fazenda))
        filtros["fazenda"] = fazenda
    situacao = request.GET.get("situacao") or ""
    if situacao in dict(Apontamento.SITUACOES):
        qs = qs.filter(situacao=situacao)
        filtros["situacao"] = situacao

    # Resumo por operador, no MESMO recorte da lista.
    resumo = list(qs.values("operador_id", "operador__first_name", "operador__last_name", "operador__username")
                  .annotate(total=Count("id"),
                            confirmados=Count("id", filter=Q(situacao=Apontamento.CONFIRMADO)),
                            pendentes=Count("id", filter=Q(situacao=Apontamento.PENDENTE)),
                            aprovados=Count("id", filter=Q(situacao=Apontamento.APROVADO)),
                            reprovados=Count("id", filter=Q(situacao=Apontamento.REPROVADO)),
                            talhao_diferente=Count("id", filter=~Q(talhao_apontado=F("talhao_sgf"))),
                            volume_m3=Sum("carga__volume_nf_m3"))
                  .order_by("-total"))
    for r in resumo:
        r["nome"] = (f"{r['operador__first_name']} {r['operador__last_name']}".strip()
                     or r["operador__username"])
    operadores = (get_user_model().objects.filter(pk__in=base.values("operador_id"))
                  .order_by("first_name", "username"))
    hoje = timezone.localdate()
    return render(request, "apontamento/equipe.html", {
        "filtros": filtros, "de": filtros.get("de", ""), "ate": filtros.get("ate", ""),
        "operador": operador, "talhao": talhao, "fazenda": fazenda, "situacao": situacao,
        "operadores": operadores, "fazendas": fazendas.order_by("nome"),
        "situacoes": Apontamento.SITUACOES, "resumo": resumo,
        "total": {k: sum(r[k] or 0 for r in resumo) for k in
                  ("total", "confirmados", "pendentes", "aprovados", "reprovados", "talhao_diferente", "volume_m3")},
        "hoje": hoje.isoformat(), "sete_dias": (hoje - timedelta(days=6)).isoformat(),
        "inicio_mes": hoje.replace(day=1).isoformat(),
        "pagina": Paginator(qs.select_related("carga__fazenda", "operador", "decidido_por", "foto_placa")
                            .order_by("-apontado_em"), POR_PAGINA).get_page(request.GET.get("pagina")),
    })


@requer("meus")
def meus(request):
    qs = Apontamento.objects.filter(operador=request.user).select_related("carga__fazenda", "decidido_por",
                                                                         "foto_placa")
    return _lista(request, qs, "Meus apontamentos", "Os apontamentos que você fez.")


@requer("aprovacoes")
def aprovacoes(request):
    """Quem aprova vê as solicitações das suas fazendas; quem só tem leitura
    vê apenas as que ele mesmo pediu (ver em_aprovacao)."""
    base = em_aprovacao(request.user)
    pendentes = (base.filter(situacao=Apontamento.PENDENTE)
                 .select_related("carga__fazenda", "operador", "foto_placa").order_by("apontado_em"))
    for a in pendentes:
        a.talhao_destino = a.carga.fazenda.talhoes.filter(codigo=a.talhao_apontado).first()
    decididos = (base.filter(decidido_em__isnull=False)
                 .select_related("carga__fazenda", "operador", "decidido_por").order_by("-decidido_em")[:20])
    return render(request, "apontamento/aprovacoes.html", {
        "pendentes": pendentes, "decididos": decididos,
        "pode_escrever": request.perfil.pode("aprovacoes", escrita=True)})


@require_POST
@requer("aprovacoes", escrita=True)
def decidir_apontamento(request, pk):
    a = get_object_or_404(Apontamento, pk=pk)
    aprovar = request.POST.get("decisao") == "aprovar"
    try:
        decidir(request.user, a, aprovar, request.POST.get("justificativa"))
    except RegraApontamento as e:
        messages.error(request, str(e))
    else:
        messages.success(request, f"Apontamento {'aprovado' if aprovar else 'reprovado'}.")
    return redirect("apontamento:aprovacoes")


@requer("aprovacoes")
def regras_aprovacao(request):
    """Regras que mandam o apontamento para aprovação. Todos com acesso a
    Aprovações veem; só o Administrador muda."""
    from .regras import linhas, salvar
    pode_editar = request.perfil.administrador
    if request.method == "POST":
        if not pode_editar:
            messages.error(request, "Só o Administrador muda as regras de aprovação.")
            return redirect("apontamento:regras")
        try:
            mudaram = salvar(request.user, request.POST)
        except ValueError as e:
            messages.error(request, str(e))
        else:
            if mudaram:
                messages.success(request, "Regras salvas: " + ", ".join(mudaram) + ".")
            else:
                messages.info(request, "Nada mudou.")
            return redirect("apontamento:regras")
    return render(request, "apontamento/regras.html", {"linhas": linhas(), "pode_editar": pode_editar})


@login_required
def notificacoes(request):
    qs = Notificacao.objects.filter(usuario=request.user)
    if request.method == "POST":
        qs.filter(lida_em__isnull=True).update(lida_em=timezone.now())
        return redirect("apontamento:notificacoes")
    return render(request, "apontamento/notificacoes.html", {"notificacoes": qs[:100]})
