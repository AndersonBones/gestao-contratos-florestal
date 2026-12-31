"""
Cadastro a partir da ZMM172 (a transação de contratos/pedidos do SAP).

Três coisas, todas revisadas pelo usuário antes de gravar (nada é criado em
silêncio — o cadastro é a base de custo e de projeção):

1. `pedidos_pendentes` — pedidos da ZMM172 sem PedidoFilho, com tudo o que dá
   para pré-preencher. `cadastrar` cria fornecedor (se o BP não existir),
   contrato (se o nº não existir), o pedido, a ordem e põe o pedido na grade
   de projeção. Filial e modalidade CIF/FOB vêm da tela, pré-preenchidas: desde
   o layout de 18/11/2026 a ZMM172 traz o Incoterms (modalidade) e às vezes o
   Centro (filial); sem eles, valem os romaneios da ZCP015 e a KOB1.

   `contratos_pendentes` — contratos da ZMM172 sem cadastro que NÃO aparecem
   na lista de pedidos: os que ainda não têm pedido no SAP e os que têm o(s)
   pedido(s) já cadastrado(s) em outro contrato. `cadastrar` também aceita
   item só com o contrato (cria fornecedor e contrato, sem pedido).

   Contrato novo já nasce com colheita/estradas (Sim/Não) e cadência mensal
   da ZMM172. Bônus, frete, os PREÇOS de colheita/estradas e as alíquotas
   ficam de fora (o código de bônus do SAP não bate com o cadastro — vem 0 em
   contratos com bônus) e o contrato nasce com uma observação pedindo para
   completá-los.

2. `vincular_ordens_pela_zmm172` / `vincular_ordens_pela_kob1` — a ordem de
   um pedido normalmente se consulta na ME22N/ME23N. Desde 18/11/2026 a
   própria ZMM172 traz a coluna Ordem (bate com o cadastro em 340 de 346): é a
   primeira fonte. Sem ela, a KOB1 traz em cada lançamento o pedido (documento
   de compras), a ordem e a divisão. Rodam no cadastro, a cada importação da
   ZMM172 e a cada importação da KOB1 (core/views/kob1.py).

3. `divergencias` / `aplicar_divergencias` — campos básicos do contrato já
   cadastrado que diferem da ZMM172, para o usuário escolher quais trazer.
"""
from collections import Counter, defaultdict
from datetime import date

from django.db import transaction
from django.db.models import Count

from core.db_router import alias_escrita
from core.models import (Contrato, Filial, Fornecedor, Kob1Lancamento, OrdemProducao,
                         PedidoFilho, ZCP015Lancamento, Zmm172Item)

STATUS_SAP = {"Ativo": "ATIVO", "Processo": "A_INICIAR",
              "Encerrado": "ENCERRADO", "Cancelado": "ENCERRADO"}
STATUS_EM_ANDAMENTO = ("Ativo", "Processo")
MODALIDADES = ("CIF", "FOB")

OBS_AUTOMATICO = ("Criado a partir da ZMM172 em {data}. Completar bônus, frete, preços de "
                  "colheita/estradas e alíquotas — a ZMM172 só traz os dados básicos.")


def tipo_do_jur(jur):
    """SPOT quando o nº JUR começa com "SPOT"; senão JURIDICO. Bate com 197
    dos 203 contratos cadastrados em 08/11/2026."""
    return "SPOT" if (jur or "").strip().upper().startswith("SPOT") else "JURIDICO"


def _num(v):
    return str(int(v)) if v is not None else None


def _linhas_por_pedido():
    """{nº pedido: [linhas da ZMM172]} — um pedido pode ter vários itens."""
    por_pedido = defaultdict(list)
    for z in Zmm172Item.objects.exclude(numero_pedido=None).order_by("numero_contrato", "item",
                                                                    "item_pedido"):
        por_pedido[_num(z.numero_pedido)].append(z)
    return por_pedido


def _linhas_por_contrato():
    """{nº contrato: [linhas da ZMM172]}, com e sem pedido."""
    por_contrato = defaultdict(list)
    for z in Zmm172Item.objects.order_by("numero_contrato", "item", "item_pedido"):
        por_contrato[_num(z.numero_contrato)].append(z)
    return por_contrato


def _modalidade_da_zmm172(linhas):
    inc = Counter(i for i in ((l.incoterms or "").strip().upper() for l in linhas)
                  if i in MODALIDADES)
    return inc.most_common(1)[0][0] if inc else None


def _qtd_contrato_por_numero():
    """Qtd. Contrato por nº de contrato. O SAP só preenche na 1ª linha de cada
    item (nas demais vem 0), então a soma é a quantidade do contrato."""
    tot = defaultdict(float)
    for nc, q in Zmm172Item.objects.values_list("numero_contrato", "qtd_contrato"):
        tot[_num(nc)] += q or 0.0
    return tot


def _kob1_por_pedido(pedidos):
    """{nº pedido: {(ordem, divisão)}} dos lançamentos KOB1 desses pedidos."""
    nums = [int(p) for p in pedidos if p and p.isdigit()]
    mapa = defaultdict(set)
    if not nums:
        return mapa
    for doc, ordem, div in (Kob1Lancamento.objects.filter(documento_compras__in=nums)
                            .exclude(ordem=None)
                            .values_list("documento_compras", "ordem", "divisao").distinct()):
        mapa[str(doc)].add((str(ordem), str(div) if div is not None else ""))
    return mapa


def _zcp_por_pedido(pedidos):
    """{nº pedido: {"filiais": Counter, "incoterms": Counter}} pelos romaneios
    da ZCP015 do pedido (contagem de romaneios)."""
    mapa = defaultdict(lambda: {"filiais": Counter(), "incoterms": Counter()})
    for ped, fil, inc, n in (ZCP015Lancamento.objects.filter(contrato_compra__in=list(pedidos))
                             .values_list("contrato_compra", "filial_destino", "incoterms")
                             .annotate(n=Count("id")).order_by()):
        if fil:
            mapa[str(ped)]["filiais"][str(fil)] += n
        if (inc or "").strip().upper() in MODALIDADES:
            mapa[str(ped)]["incoterms"][inc.strip().upper()] += n
    return mapa


def _sugestoes(ped, kob, zcp, filiais_validas, linhas=()):
    """
    Filial e modalidade sugeridas para o pedido, com a origem de cada uma.
    `linhas`: as linhas da ZMM172 do pedido.

    FILIAL: o Centro da ZMM172 (layout de 18/11/2026; vem em poucas linhas,
    mas bate com a filial cadastrada em todas); sem ele, a do histórico da
    ZCP015 (onde o pedido foi entregue — nenhum pedido aparece em mais de uma
    filial lá, medido em 08/11/2026); sem romaneio, a divisão da KOB1 quando
    for uma só; senão nenhuma.

    MODALIDADE (só usada em contrato NOVO — o pedido de contrato existente
    segue a modalidade do contrato): o Incoterms da ZMM172 (bate com a
    modalidade cadastrada em 328 de 342 linhas, 18/11/2026); sem ele, o
    incoterms dos romaneios da ZCP015 (272 de 279 pedidos).
    """
    centros = Counter(c for c in ((l.centro or "").strip() for l in linhas) if c in filiais_validas)
    inc_zmm = Counter(i for i in ((l.incoterms or "").strip().upper() for l in linhas)
                      if i in MODALIDADES)
    z = zcp.get(ped)
    filiais_zcp = [f for f, _n in z["filiais"].most_common() if f in filiais_validas] if z else []
    divisoes = sorted({d for _o, d in kob.get(ped, ())} & filiais_validas)
    if centros:
        filial, origem_filial = centros.most_common(1)[0][0], "ZMM172"
    elif filiais_zcp:
        filial, origem_filial = filiais_zcp[0], "ZCP015"
    elif len(divisoes) == 1:
        filial, origem_filial = divisoes[0], "KOB1"
    else:
        filial, origem_filial = None, None
    if inc_zmm:
        modal, origem_modal = inc_zmm.most_common(1)[0][0], "ZMM172"
    elif z and z["incoterms"]:
        modal, origem_modal = z["incoterms"].most_common(1)[0][0], "ZCP015"
    else:
        modal, origem_modal = None, None
    return {"filial": filial, "origem_filial": origem_filial,
            "filiais_vistas": sorted(set(centros) | set(filiais_zcp) | set(divisoes)),
            "modalidade": modal, "origem_modalidade": origem_modal}


def pedidos_pendentes(incluir_historico=False):
    cadastrados = {p.strip() for p in PedidoFilho.objects.exclude(numero_pedido=None)
                   .values_list("numero_pedido", flat=True) if p}
    por_pedido = {p: ls for p, ls in _linhas_por_pedido().items() if p not in cadastrados}
    if not incluir_historico:
        por_pedido = {p: ls for p, ls in por_pedido.items()
                      if ls[0].status_contrato in STATUS_EM_ANDAMENTO}

    contratos = {c.numero_contrato: c for c in Contrato.objects.select_related("fornecedor")
                 .filter(numero_contrato__in={_num(ls[0].numero_contrato)
                                              for ls in por_pedido.values()})}
    fornecedores = {f.bp: f for f in Fornecedor.objects.filter(
        bp__in={_num(ls[0].fornecedor) for ls in por_pedido.values() if ls[0].fornecedor})}
    kob = _kob1_por_pedido(por_pedido)
    zcp = _zcp_por_pedido(por_pedido)
    qtd_ctr = _qtd_contrato_por_numero()
    filiais_validas = set(Filial.objects.values_list("codigo", flat=True))

    resultado = []
    for ped, linhas in por_pedido.items():
        z = linhas[0]
        nc = _num(z.numero_contrato)
        contrato = contratos.get(nc)
        bp = _num(z.fornecedor)
        sug = _sugestoes(ped, kob, zcp, filiais_validas, linhas)
        ordens_vistas = sorted({o for o, _d in kob.get(ped, ())}
                               | {l.ordem for l in linhas if l.ordem})
        resultado.append({
            "numero_pedido":       ped,
            "numero_contrato":     nc,
            "numero_jur":          z.numero_jur,
            "status_sap":          z.status_contrato,
            "safra":               z.safra,
            "fornecedor_bp":       bp,
            "fornecedor_nome":     z.nome_fornecedor,
            "fornecedor_cadastrado": bp in fornecedores,
            "contrato_id":         contrato.id if contrato else None,
            "material_codigo":     z.material_codigo,
            "material_descricao":  z.material_descricao,
            "unidade":             z.unidade,
            "preco_bruto":         z.preco_bruto,
            "qtd_contrato":        round(qtd_ctr.get(nc, 0.0), 3),
            "qtd_pedido":          round(sum(l.qtd_pedido or 0 for l in linhas), 3),
            "qtd_entregue":        round(sum(l.qtd_entregue or 0 for l in linhas), 3),
            "inicio_validade":     z.inicio_validade,
            "fim_validade":        z.fim_validade,
            "fazenda":             z.fazenda_origem,
            "municipio":           z.municipio,
            "tipo":                contrato.tipo if contrato else tipo_do_jur(z.numero_jur),
            # Contrato existente: a modalidade é a DELE (não se pergunta).
            # Contrato novo: sugerida pelo Incoterms da ZMM172 (ou da ZCP015).
            "modalidade_transporte": contrato.modalidade_transporte if contrato else None,
            "modalidade_sugerida": None if contrato else sug["modalidade"],
            "origem_modalidade":   None if contrato else sug["origem_modalidade"],
            "filiais_vistas":      sug["filiais_vistas"],
            "filial_sugerida":     sug["filial"],
            "origem_filial":       sug["origem_filial"],
            "ordens_vistas":       ordens_vistas,
        })
    ordem_status = {s: i for i, s in enumerate(("Ativo", "Processo", "Encerrado", "Cancelado"))}
    resultado.sort(key=lambda r: (ordem_status.get(r["status_sap"], 9), r["safra"] or "",
                                  r["numero_jur"] or "", r["numero_pedido"]))
    return resultado


def contratos_pendentes(incluir_historico=False):
    """
    Contratos da ZMM172 sem Contrato cadastrado que a lista de pedidos não
    mostra (ela é por pedido sem cadastro):

    - "sem_pedido": o SAP ainda não tem pedido para o contrato;
    - "pedido_em_outro_contrato": todos os pedidos dele já estão cadastrados,
      mas ligados a outro nº de contrato (renovação/troca no SAP ou cadastro
      errado) — `pedidos_em_outro` diz onde.

    Contrato com algum pedido sem cadastro fica de fora: ele já aparece na
    lista de pedidos e é criado junto com o pedido.
    """
    cadastrados = set(Contrato.objects.exclude(numero_contrato=None)
                      .values_list("numero_contrato", flat=True))
    pedido_em = {p.strip(): nc for p, nc in PedidoFilho.objects.exclude(numero_pedido=None)
                 .values_list("numero_pedido", "contrato__numero_contrato") if p}
    qtd_ctr = _qtd_contrato_por_numero()
    candidatos = {}
    for nc, linhas in _linhas_por_contrato().items():
        if nc in cadastrados:
            continue
        if not incluir_historico and linhas[0].status_contrato not in STATUS_EM_ANDAMENTO:
            continue
        peds = sorted({_num(l.numero_pedido) for l in linhas if l.numero_pedido})
        if any(p not in pedido_em for p in peds):
            continue
        candidatos[nc] = (linhas, peds)

    fornecedores = set(Fornecedor.objects.filter(
        bp__in={_num(ls[0].fornecedor) for ls, _p in candidatos.values() if ls[0].fornecedor})
        .values_list("bp", flat=True))
    resultado = []
    for nc, (linhas, peds) in candidatos.items():
        z = linhas[0]
        bp = _num(z.fornecedor)
        modal = _modalidade_da_zmm172(linhas)
        resultado.append({
            "numero_contrato":     nc,
            "numero_jur":          z.numero_jur,
            "status_sap":          z.status_contrato,
            "safra":               z.safra,
            "fornecedor_bp":       bp,
            "fornecedor_nome":     z.nome_fornecedor,
            "fornecedor_cadastrado": bp in fornecedores,
            "material_codigo":     z.material_codigo,
            "material_descricao":  z.material_descricao,
            "unidade":             z.unidade,
            "preco_bruto":         z.preco_bruto,
            "qtd_contrato":        round(qtd_ctr.get(nc, 0.0), 3),
            "inicio_validade":     z.inicio_validade,
            "fim_validade":        z.fim_validade,
            "fazenda":             z.fazenda_origem,
            "tipo":                tipo_do_jur(z.numero_jur),
            "modalidade_sugerida": modal,
            "origem_modalidade":   "ZMM172" if modal else None,
            "motivo":              "pedido_em_outro_contrato" if peds else "sem_pedido",
            "pedidos_em_outro":    [{"numero_pedido": p, "numero_contrato": pedido_em[p]}
                                    for p in peds],
        })
    ordem_status = {s: i for i, s in enumerate(("Ativo", "Processo", "Encerrado", "Cancelado"))}
    resultado.sort(key=lambda r: (ordem_status.get(r["status_sap"], 9), r["safra"] or "",
                                  r["numero_jur"] or "", r["numero_contrato"]))
    return resultado


def _primeiro_movimento(numero_contrato):
    """Data do primeiro movimento (pesagem ZCP015 ou lançamento KOB1) dos
    pedidos desse contrato na ZMM172, ou None."""
    peds = {_num(p) for p in Zmm172Item.objects.filter(numero_contrato=int(numero_contrato))
            .exclude(numero_pedido=None).values_list("numero_pedido", flat=True)}
    if not peds:
        return None
    datas = [
        ZCP015Lancamento.objects.filter(contrato_compra__in=peds)
        .order_by("data_pesagem").values_list("data_pesagem", flat=True).first(),
        Kob1Lancamento.objects.filter(documento_compras__in=[int(p) for p in peds])
        .exclude(data_lancamento=None)
        .order_by("data_lancamento").values_list("data_lancamento", flat=True).first(),
    ]
    datas = [d for d in datas if d]
    return min(datas) if datas else None


def _novo_contrato(z, fornecedor, modalidade, qtd_contrato, hoje):
    # Início = o mais antigo entre a validade e o primeiro movimento: num
    # contrato aditivado, o "Início per.validade" da ZMM172 é a data do aditivo
    # (ver CAMPOS_DIVERGENCIA), e o contrato não pode começar depois das
    # próprias entregas.
    datas = [d for d in (z.inicio_validade, _primeiro_movimento(z.numero_contrato)) if d]
    inicio = min(datas) if datas else hoje
    return Contrato.objects.create(
        fornecedor=fornecedor,
        numero_contrato=_num(z.numero_contrato),
        numero_jur=z.numero_jur,
        tipo=tipo_do_jur(z.numero_jur),
        data_inicio=inicio,
        data_fim=z.fim_validade or z.inicio_validade or hoje,
        material_codigo=z.material_codigo,
        material_descricao=z.material_descricao,
        unidade_medida=z.unidade or "M3",
        preco_material=round(z.preco_bruto or 0.0, 2),
        base_ipca=z.data_ipca,
        modalidade_transporte=modalidade,
        quantidade_contrato=qtd_contrato or None,
        status_contrato=STATUS_SAP.get(z.status_contrato, "ATIVO"),
        fazenda=z.fazenda_origem,
        area_hectares=z.area_ha or None,
        # Layout de 18/11/2026: Sim/Não batem com o cadastro quando vêm; vazio
        # (layout antigo ou SAP sem a informação) fica como antes, sem.
        tem_colheita=(z.colheita_propria or "").strip().lower() == "sim",
        tem_estradas=(z.custo_estrada or "").strip().lower() == "sim",
        cadencia_mensal_m3=z.cadencia_mensal or None,
        observacoes=OBS_AUTOMATICO.format(data=hoje.strftime("%d/%m/%Y")),
    )


def cadastrar(itens):
    """
    `itens`: [{numero_pedido, filial, modalidade_transporte}]. Devolve o que foi
    criado e, por pedido, o motivo de cada um que ficou de fora.

    Item SEM numero_pedido e com numero_contrato ({numero_contrato,
    modalidade_transporte}) cria só o contrato (e o fornecedor) — é o caso de
    `contratos_pendentes`. Fica fora da grade: a grade é por pedido.
    """
    from core.views.grade import incluir_na_grade

    hoje = date.today()
    filiais = set(Filial.objects.values_list("codigo", flat=True))
    por_pedido = _linhas_por_pedido()
    qtd_ctr = _qtd_contrato_por_numero()
    # Filial/modalidade em branco = a do histórico (ZCP015, depois KOB1).
    pedidos_itens = {str(i.get("numero_pedido") or "").strip() for i in itens}
    kob = _kob1_por_pedido(pedidos_itens)
    zcp = _zcp_por_pedido(pedidos_itens)
    criados, ignorados = [], []
    forn_criados, ctr_criados = set(), set()
    novos_pedidos = []
    contratos_sem_pedido = []
    por_contrato = None

    def _fornecedor_de(z):
        bp = _num(z.fornecedor)
        fornecedor = Fornecedor.objects.filter(bp=bp).order_by("id").first()
        if fornecedor is None:
            fornecedor = Fornecedor.objects.create(
                nome=z.nome_fornecedor or f"BP {bp}", bp=bp, localizacao=z.municipio)
            forn_criados.add(bp)
        return fornecedor

    with transaction.atomic(using=alias_escrita()):
        for item in itens:
            ped = str(item.get("numero_pedido") or "").strip()
            nc_item = str(item.get("numero_contrato") or "").strip()
            if not ped and nc_item:
                if por_contrato is None:
                    por_contrato = _linhas_por_contrato()
                linhas_c = por_contrato.get(nc_item)
                modalidade = ((item.get("modalidade_transporte") or "").strip().upper()
                              or (_modalidade_da_zmm172(linhas_c or ()) or ""))
                if not linhas_c:
                    ignorados.append({"numero_contrato": nc_item, "motivo": "contrato não está na ZMM172"})
                elif Contrato.objects.filter(numero_contrato=nc_item).exists():
                    ignorados.append({"numero_contrato": nc_item, "motivo": "contrato já cadastrado"})
                elif modalidade not in MODALIDADES:
                    ignorados.append({"numero_contrato": nc_item,
                                      "motivo": "escolha a modalidade (CIF/FOB) do contrato novo"})
                else:
                    z = linhas_c[0]
                    contrato = _novo_contrato(z, _fornecedor_de(z), modalidade,
                                              qtd_ctr.get(nc_item), hoje)
                    ctr_criados.add(nc_item)
                    contratos_sem_pedido.append({"numero_contrato": nc_item, "contrato_id": contrato.id})
                continue
            linhas = por_pedido.get(ped)
            sug = _sugestoes(ped, kob, zcp, filiais, linhas or ())
            filial = str(item.get("filial") or "").strip() or (sug["filial"] or "")
            modalidade = ((item.get("modalidade_transporte") or "").strip().upper()
                          or (sug["modalidade"] or ""))
            if not linhas:
                ignorados.append({"numero_pedido": ped, "motivo": "pedido não está na ZMM172"})
                continue
            if PedidoFilho.objects.filter(numero_pedido=ped).exists():
                ignorados.append({"numero_pedido": ped, "motivo": "pedido já cadastrado"})
                continue
            if filial not in filiais:
                ignorados.append({"numero_pedido": ped, "motivo": "escolha a filial"})
                continue
            z = linhas[0]
            nc = _num(z.numero_contrato)
            contrato = Contrato.objects.filter(numero_contrato=nc).order_by("id").first()
            if contrato is None and modalidade not in MODALIDADES:
                ignorados.append({"numero_pedido": ped,
                                  "motivo": "escolha a modalidade (CIF/FOB) do contrato novo"})
                continue
            if contrato is None:
                contrato = _novo_contrato(z, _fornecedor_de(z), modalidade, qtd_ctr.get(nc), hoje)
                ctr_criados.add(nc)
            pedido = PedidoFilho.objects.create(contrato=contrato, filial=filial,
                                                numero_pedido=ped)
            novos_pedidos.append(pedido)
            criados.append({"numero_pedido": ped, "numero_contrato": nc, "filial": filial,
                            "pedido_filho_id": pedido.id})

        # Ordem ANTES da grade: ao entrar na grade o pedido é fechado nos meses
        # já fechados com o realizado da KOB1, que depende da ordem. A da
        # ZMM172 primeiro; a KOB1 só para quem continuar sem.
        ids = [p.id for p in novos_pedidos]
        ordens_zmm = vincular_ordens_pela_zmm172(ids)
        ordens = vincular_ordens_pela_kob1(ids)
        ordens["vinculadas"] = ordens_zmm["vinculadas"] + ordens["vinculadas"]
        for pedido in novos_pedidos:
            incluir_na_grade(pedido)

    return {
        "criados": criados,
        "ignorados": ignorados,
        "fornecedores_criados": sorted(forn_criados),
        "contratos_criados": sorted(ctr_criados),
        "contratos_sem_pedido": contratos_sem_pedido,
        "ordens": ordens,
    }


def vincular_ordens_pela_zmm172(pedido_ids=None):
    """
    Vincula a ordem da própria ZMM172 (coluna Ordem, layout de 18/11/2026) aos
    pedidos cadastrados que ainda não têm nenhuma. Só quando a ZMM172 traz UMA
    ordem para o pedido; nunca troca uma ordem já vinculada (6 pedidos têm na
    ZMM172 uma ordem diferente da cadastrada — ficam como estão).
    """
    qs = PedidoFilho.objects.exclude(numero_pedido=None).filter(ordens__isnull=True)
    if pedido_ids is not None:
        qs = qs.filter(id__in=pedido_ids)
    pedidos = list(qs)
    nums = [int(p.numero_pedido) for p in pedidos if (p.numero_pedido or "").strip().isdigit()]
    da_zmm = defaultdict(set)
    for i in range(0, len(nums), 500):
        for ped, ordem in (Zmm172Item.objects.filter(numero_pedido__in=nums[i:i + 500])
                           .exclude(ordem="").values_list("numero_pedido", "ordem")):
            da_zmm[_num(ped)].add(ordem.strip())
    vinculadas, ambiguas = [], []
    with transaction.atomic(using=alias_escrita()):
        for p in pedidos:
            ordens = sorted(da_zmm.get((p.numero_pedido or "").strip(), ()))
            if len(ordens) == 1:
                OrdemProducao.objects.create(pedido_filho=p, numero_ordem=ordens[0])
                vinculadas.append({"numero_pedido": p.numero_pedido, "filial": p.filial,
                                   "ordem": ordens[0], "origem": "ZMM172"})
            elif ordens:
                ambiguas.append({"numero_pedido": p.numero_pedido, "filial": p.filial,
                                 "ordens": ordens})
    return {"vinculadas": vinculadas, "ambiguas": ambiguas}


def vincular_ordens_pela_kob1(pedido_ids=None):
    """
    Vincula a ordem aos pedidos cadastrados que ainda não têm nenhuma, pelos
    lançamentos KOB1 do pedido (documento de compras) na DIVISÃO = filial do
    pedido — a mesma chave (ordem, filial) com que a KOB1 é atribuída aos
    pedidos (core/views/projecoes.py::_atribuidor_kob1). Mais de uma ordem
    para o mesmo pedido/filial fica para o usuário: escolher uma às cegas
    mandaria custo para o pedido errado.
    """
    qs = PedidoFilho.objects.exclude(numero_pedido=None).filter(ordens__isnull=True)
    if pedido_ids is not None:
        qs = qs.filter(id__in=pedido_ids)
    pedidos = list(qs)
    kob = _kob1_por_pedido({(p.numero_pedido or "").strip() for p in pedidos})

    vinculadas, ambiguas, outra_filial = [], [], []
    with transaction.atomic(using=alias_escrita()):
        for p in pedidos:
            vistos = kob.get((p.numero_pedido or "").strip())
            if not vistos:
                continue
            ordens = sorted({o for o, d in vistos if d == str(p.filial)})
            if len(ordens) == 1:
                OrdemProducao.objects.create(pedido_filho=p, numero_ordem=ordens[0])
                vinculadas.append({"numero_pedido": p.numero_pedido, "filial": p.filial,
                                   "ordem": ordens[0]})
            elif ordens:
                ambiguas.append({"numero_pedido": p.numero_pedido, "filial": p.filial,
                                 "ordens": ordens})
            else:
                outra_filial.append({"numero_pedido": p.numero_pedido, "filial": p.filial,
                                     "divisoes_kob1": sorted({d for _o, d in vistos})})
    return {"vinculadas": vinculadas, "ambiguas": ambiguas, "outra_filial": outra_filial}


# ── Divergências do cadastro com a ZMM172 ────────────────────────────────────

# campo do Contrato -> (rótulo, função que tira o valor da ZMM172, comparação)
def _igual_num(a, b, tol):
    return abs((a or 0.0) - (b or 0.0)) <= tol


def _sim_nao(v):
    """"Sim" → True, "Não" → False, vazio → None (sem informação)."""
    v = (v or "").strip().lower()
    return True if v == "sim" else False if v in ("não", "nao") else None


# INÍCIO: vale sempre o MAIS ANTIGO. Na ZMM172 o "Início per.validade" passa a
# ser a data do aditivo quando o contrato é renovado (4600000278: 20/03/2024 no
# export antigo, 22/10/2026 no novo), então uma data da ZMM172 POSTERIOR à do
# cadastro nunca aparece — trazê-la apagaria o início original e esconderia o
# histórico. Só aparece quando a ZMM172 é mais ANTIGA que o cadastro.
#
# Valor vazio no SAP não vira divergência nos campos obrigatórios: não há o que
# aplicar (ver aplicar_divergencias).
CAMPOS_DIVERGENCIA = {
    "numero_jur":          ("Nº JUR",        lambda z, q: z.numero_jur,
                            lambda a, b: (a or "").strip() == (b or "").strip()),
    "data_inicio":         ("Início",        lambda z, q: z.inicio_validade,
                            lambda a, b: b is None or a is None or b >= a),
    "data_fim":            ("Fim",           lambda z, q: z.fim_validade,
                            lambda a, b: b is None or a == b),
    "preco_material":      ("Preço bruto",   lambda z, q: round(z.preco_bruto or 0.0, 2),
                            lambda a, b: _igual_num(a, b, 0.005)),
    "material_codigo":     ("Material",      lambda z, q: z.material_codigo,
                            lambda a, b: not b or str(a or "").strip() == str(b).strip()),
    "quantidade_contrato": ("Qtd. contrato", lambda z, q: round(q, 3),
                            lambda a, b: _igual_num(a, b, 0.01)),
    "status_contrato":     ("Status",        lambda z, q: STATUS_SAP.get(z.status_contrato),
                            lambda a, b: b is None or a == b),
    # Layout de 18/11/2026. SAP vazio (ou o layout antigo) nunca vira
    # divergência — não há o que trazer.
    "modalidade_transporte": ("Modalidade (CIF/FOB)",
                              lambda z, q: (z.incoterms or "").strip().upper() or None,
                              lambda a, b: b not in MODALIDADES or a == b),
    "cadencia_mensal_m3":  ("Cadência mensal", lambda z, q: z.cadencia_mensal or None,
                            lambda a, b: not b or _igual_num(a, b, 0.01)),
    "tem_colheita":        ("Colheita",      lambda z, q: _sim_nao(z.colheita_propria),
                            lambda a, b: b is None or bool(a) == b),
    "tem_estradas":        ("Estradas",      lambda z, q: _sim_nao(z.custo_estrada),
                            lambda a, b: b is None or bool(a) == b),
}


def _zmm_por_contrato():
    primeira, qtd = {}, defaultdict(float)
    for z in Zmm172Item.objects.order_by("numero_contrato", "item", "numero_pedido"):
        nc = _num(z.numero_contrato)
        primeira.setdefault(nc, z)
        qtd[nc] += z.qtd_contrato or 0.0
    return primeira, qtd


def _valor_json(v):
    return v.isoformat() if hasattr(v, "isoformat") else v


def divergencias():
    primeira, qtd = _zmm_por_contrato()
    linhas = []
    for c in (Contrato.objects.select_related("fornecedor")
              .filter(numero_contrato__in=list(primeira)).order_by("numero_contrato")):
        z = primeira[c.numero_contrato]
        for campo, (rotulo, do_sap, iguais) in CAMPOS_DIVERGENCIA.items():
            sistema, sap = getattr(c, campo), do_sap(z, qtd[c.numero_contrato])
            if iguais(sistema, sap):
                continue
            linhas.append({
                "contrato_id": c.id, "numero_contrato": c.numero_contrato,
                "numero_jur": c.numero_jur, "fornecedor": c.fornecedor.nome,
                "status_sap": z.status_contrato,
                "campo": campo, "rotulo": rotulo,
                "valor_sistema": _valor_json(sistema), "valor_sap": _valor_json(sap),
            })
    return linhas


def aplicar_divergencias(itens):
    """`itens`: [{contrato_id, campo}]. O valor é recalculado aqui a partir da
    ZMM172 — nunca o que veio do navegador — e só campos da lista passam."""
    primeira, qtd = _zmm_por_contrato()
    aplicadas, ignoradas = 0, []
    qtde_mudou = set()
    with transaction.atomic(using=alias_escrita()):
        for item in itens:
            campo = item.get("campo")
            c = Contrato.objects.filter(pk=item.get("contrato_id")).first()
            if campo not in CAMPOS_DIVERGENCIA or c is None or c.numero_contrato not in primeira:
                ignoradas.append(item)
                continue
            _rotulo, do_sap, iguais = CAMPOS_DIVERGENCIA[campo]
            valor = do_sap(primeira[c.numero_contrato], qtd[c.numero_contrato])
            # Data e status são obrigatórios no cadastro: vazio no SAP não apaga.
            # E o que não é mais divergência (ex. início da ZMM172 posterior ao
            # do cadastro) não se aplica, mesmo que o navegador mande.
            if (valor in (None, "") and campo in ("data_inicio", "data_fim", "status_contrato",
                                                  "material_codigo")) \
                    or iguais(getattr(c, campo), valor):
                ignoradas.append(item)
                continue
            setattr(c, campo, valor)
            c.save(update_fields=[campo, "atualizado_em"])
            aplicadas += 1
            if campo == "quantidade_contrato":
                qtde_mudou.add(c.pk)
    if qtde_mudou:
        # Qtde Ctr menor pode deixar o Saldo á Projetar negativo.
        from core.services.saldo_projecao import ajustar_excesso_projecao
        ajustar_excesso_projecao(qtde_mudou)
    return {"aplicadas": aplicadas, "ignoradas": ignoradas}
