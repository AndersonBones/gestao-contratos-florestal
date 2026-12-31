import io
from datetime import date

import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from django.http import HttpResponse
from django.core.cache import cache
from rest_framework.decorators import api_view
from rest_framework.response import Response
from django.shortcuts import get_object_or_404
from django.test import RequestFactory

from core.models import Contrato, Fornecedor
from core.serializers import ContratoSerializer, ContratoCreateSerializer


@api_view(["GET", "POST"])
def lista(request):
    if request.method == "GET":
        qs = Contrato.objects.select_related("fornecedor").prefetch_related(
            "pedidos__ordens"
        )
        if request.GET.get("fornecedor_id"):
            qs = qs.filter(fornecedor_id=request.GET["fornecedor_id"])
        if request.GET.get("material"):
            qs = qs.filter(material_codigo=request.GET["material"])
        if request.GET.get("numero_jur"):
            qs = qs.filter(numero_jur__iexact=request.GET["numero_jur"].strip())
        if request.GET.get("tipo_fornecimento"):
            qs = qs.filter(tipo_fornecimento=request.GET["tipo_fornecimento"])
        if request.GET.get("busca"):
            from django.db.models import Q
            b = request.GET["busca"].strip()
            qs = qs.filter(
                Q(numero_jur__icontains=b)       |
                Q(numero_contrato__icontains=b)  |
                Q(fornecedor__nome__icontains=b) |
                Q(fornecedor__bp__icontains=b)
            )
        return Response(ContratoSerializer(qs, many=True).data)

    ser = ContratoCreateSerializer(data=request.data)
    ser.is_valid(raise_exception=True)
    contrato = ser.save()
    # bonus_calculado/bonus_calculado_por_mes (abaixo) cacheiam o resultado
    # combinando isto com o mapa de entregue por contrato — um contrato novo/
    # editado (tem_bonificacao, tipo_bonificacao, preco_bonificacao,
    # meta_volume_bonus, quantidade_contrato) precisa invalidar essas
    # entradas. Mesmo padrão de cache.clear() de core/views/kob1.py::importar.
    cache.clear()
    return Response(ContratoSerializer(contrato).data, status=201)


@api_view(["GET"])
def bonus_calculado(request):
    """
    Bônus calculado (R$) de cada contrato com bonificação — ver
    core/views/bonus_engine.py::calcular_bonus_calculado (baseado no volume
    ZCP015 realmente entregue, não em Projeção de Compra/KOB1). Aceita os
    mesmos filtros de período de `_zcp015_filtrar`
    (?exercicio=YYYY&periodo=MM ou ?data_inicio=&data_fim=) — sem filtro,
    calcula sobre o histórico completo. Usado pela aba Bonificação de
    Gestão de Contratos. Bulk: 1 query agregada no total (via o mapa de
    romaneios.py), não 1 por contrato. Sempre inclui todo contrato com
    bonificação no resultado (mesmo com valor 0) — para FIM_CONTRATO, 0
    é uma informação válida ("nada entregue ainda nesse período"), não
    "ausência de bônus".

    Cacheada por período (mesma chave de entregue_por_contrato_e_mes_filtrado)
    — evita repetir a query de Contrato.objects.filter(tem_bonificacao=True)
    a cada troca de filtro/reabertura da aba Bonificação. Invalidada junto
    com o resto (cache.clear() em lista/detalhe deste módulo e em
    pedidos.py, além dos imports/limpezas de ZCP015).
    """
    from core.views.bonus_engine import calcular_bonus_calculado, entregue_mensal_do_contrato
    from core.views.romaneios import (entregue_por_contrato_filial_e_mes_filtrado,
                                      _cache_key, CACHE_TTL_SEGUNDOS)

    # _v2: o resultado passou a respeitar Contrato.filiais_bonificacao. O cache
    # é persistido em disco sem TTL, então sem o bump quem já abriu a aba
    # continuaria vendo o bônus calculado sem o vínculo até algum cache.clear()
    # alheio — salvar o contrato limpa, mas um deploy não.
    key = _cache_key(
        "bonus_calculado_v3",
        request.GET.get("exercicio") or "",
        request.GET.get("periodo") or "",
        request.GET.get("data_inicio") or "",
        request.GET.get("data_fim") or "",
    )
    cached = cache.get(key)
    if cached is not None:
        return Response(cached)

    entregue_por_filial = entregue_por_contrato_filial_e_mes_filtrado(request)
    # O historico COMPLETO (request sem periodo) alimenta o acumulador de
    # VOLUME_ACUMULADO: o acumulado e' do CONTRATO, nao da janela filtrada.
    # Sem isso, selecionar um mes reiniciava a contagem e nenhuma meta era
    # cruzada (ver bonus_engine.py::calcular_bonus_calculado). E' uma chamada
    # cacheada e compartilhada por todos os contratos, nao uma por contrato.
    historico = entregue_por_contrato_filial_e_mes_filtrado(
        RequestFactory().get("/bonus-historico"))

    resultado = {}
    for c in Contrato.objects.filter(tem_bonificacao=True):
        resultado[c.id] = calcular_bonus_calculado(
            c, entregue_mensal_do_contrato(c, entregue_por_filial),
            entregue_mensal_do_contrato(c, historico))
    cache.set(key, resultado, CACHE_TTL_SEGUNDOS)
    return Response(resultado)


@api_view(["GET"])
def bonus_calculado_por_mes(request):
    """
    Como bonus_calculado, mas com o detalhe mês a mês (entregue, bônus e se
    atingiu a meta naquele mês) em vez de só o total agregado — ver
    core/views/bonus_engine.py::calcular_bonus_calculado_por_mes. Usado pela
    quebra por mês da aba Bonificação: sem Mês/Ano filtrado,
    entregue_mensal_map traz todos os meses com movimento (histórico
    completo); com um Mês/Ano específico filtrado, traz só aquele mês — o
    detalhe por mês automaticamente acompanha o mesmo recorte, sem lógica
    condicional extra aqui.

    Aceita os mesmos filtros de período de `_zcp015_filtrar`. Resposta:
    {contrato_id: [{mes, ano, entregue, bonus, atingiu}, ...]}, um item por
    mês, em ordem cronológica.

    Cacheada (mesmo motivo/invalidação de bonus_calculado).
    """
    from core.views.bonus_engine import (calcular_bonus_calculado_por_mes,
                                         entregue_mensal_do_contrato)
    from core.views.romaneios import (entregue_por_contrato_filial_e_mes_filtrado,
                                      _cache_key, CACHE_TTL_SEGUNDOS)

    # _v2: ver o bump em bonus_calculado (vínculo de filiais da bonificação).
    key = _cache_key(
        "bonus_calculado_por_mes_v3",
        request.GET.get("exercicio") or "",
        request.GET.get("periodo") or "",
        request.GET.get("data_inicio") or "",
        request.GET.get("data_fim") or "",
    )
    cached = cache.get(key)
    if cached is not None:
        return Response(cached)

    entregue_por_filial = entregue_por_contrato_filial_e_mes_filtrado(request)
    # O historico COMPLETO (request sem periodo) alimenta o acumulador de
    # VOLUME_ACUMULADO: o acumulado e' do CONTRATO, nao da janela filtrada.
    # Sem isso, selecionar um mes reiniciava a contagem e nenhuma meta era
    # cruzada (ver bonus_engine.py::calcular_bonus_calculado). E' uma chamada
    # cacheada e compartilhada por todos os contratos, nao uma por contrato.
    historico = entregue_por_contrato_filial_e_mes_filtrado(
        RequestFactory().get("/bonus-historico"))

    resultado = {}
    for c in Contrato.objects.filter(tem_bonificacao=True):
        detalhe = calcular_bonus_calculado_por_mes(
            c, entregue_mensal_do_contrato(c, entregue_por_filial),
            entregue_mensal_do_contrato(c, historico))
        resultado[c.id] = [
            {"mes": mes, "ano": ano, **info}
            for (mes, ano), info in sorted(detalhe.items(), key=lambda kv: (kv[0][1], kv[0][0]))
        ]
    cache.set(key, resultado, CACHE_TTL_SEGUNDOS)
    return Response(resultado)


@api_view(["GET", "PATCH", "DELETE"])
def detalhe(request, pk):
    c = get_object_or_404(
        Contrato.objects.prefetch_related("pedidos__ordens"), pk=pk
    )
    if request.method == "GET":
        return Response(ContratoSerializer(c).data)
    if request.method == "PATCH":
        ser = ContratoSerializer(c, data=request.data, partial=True)
        ser.is_valid(raise_exception=True)
        ser.save()
        cache.clear()  # ver comentário em lista() acima
        # Qtde Ctr menor pode deixar o Saldo á Projetar negativo; tirar o
        # contrato da revisão libera o corte, que roda na hora.
        if "quantidade_contrato" in request.data or "projecao_em_revisao" in request.data:
            from core.services.saldo_projecao import ajustar_excesso_projecao
            ajustar_excesso_projecao([pk])
        return Response(ContratoSerializer(c).data)
    c.delete()
    cache.clear()  # ver comentário em lista() acima
    return Response(status=204)


@api_view(["GET"])
def exportar_xlsx(request):
    """
    Relatório da base de contratos — TODO o cadastro de Cadastro → Contratos.

    ?ids=1,2,3 limita aos contratos visíveis na tela (busca/filtros); sem ids,
    exporta a base inteira. Três abas:
      - Contratos: uma linha por contrato, com todos os campos do cadastro;
      - Pedidos e ordens: uma linha por pedido filho;
      - Tarifas de frete: uma linha por tarifa.

    Pedidos e tarifas ficam em abas próprias de propósito: até 11/2026 a
    tarifa ia na mesma aba e duplicava a linha do contrato por tarifa — quem
    somava Qtd. Contratada na planilha contava o contrato várias vezes.
    """
    from django.utils import timezone
    from core.models import Filial
    from core.services import tema

    raw = request.GET.get("ids", "")
    qs = Contrato.objects.select_related("fornecedor").prefetch_related(
        "tarifas_frete", "pedidos__ordens")
    if raw:
        try:
            ids = [int(x) for x in raw.split(",") if x.strip()]
        except ValueError:
            return Response({"detail": "ids inválidos"}, status=400)
        qs = qs.filter(id__in=ids)
    contratos = list(qs.order_by("fornecedor__nome", "numero_contrato"))
    filiais = {f.codigo: f for f in Filial.objects.all()}

    hdr_fill = PatternFill("solid", fgColor=tema.XLSX_CABECALHO_FUNDO)
    hdr_font = Font(color=tema.XLSX_CABECALHO_TEXTO, bold=True, size=10)
    hdr_align = Alignment(horizontal="center", vertical="center", wrap_text=True)
    thin = Side(style="thin", color=tema.XLSX_GRADE)
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    fill_even = PatternFill("solid", fgColor=tema.FUNDO_NIVEL[3].lstrip("#"))
    fonte = Font(size=10)
    alinh = Alignment(vertical="center")

    F_DATA, F_DATAHORA = "dd/mm/yyyy", "dd/mm/yyyy hh:mm"
    F_NUM, F_PRECO, F_PCT = "#,##0.00", "#,##0.0000", "0.00%"

    sim_nao = lambda v: "Sim" if v else "Não"
    num = lambda v: float(v) if v is not None else None
    # openpyxl não grava datetime com fuso; converte para o horário local antes
    sem_tz = lambda d: (timezone.localtime(d).replace(tzinfo=None)
                        if d and timezone.is_aware(d) else d)

    def escrever_aba(ws, colunas, linhas):
        # colunas: (cabeçalho, largura, formato|None); linhas: listas de valores
        for i, (h, larg, _f) in enumerate(colunas, 1):
            cell = ws.cell(row=1, column=i, value=h)
            cell.fill, cell.font, cell.alignment, cell.border = hdr_fill, hdr_font, hdr_align, border
            ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = larg
        ws.row_dimensions[1].height = 30
        for r, vals in enumerate(linhas, 2):
            for i, val in enumerate(vals, 1):
                cell = ws.cell(row=r, column=i, value=val if val != "" else None)
                cell.font, cell.border, cell.alignment = fonte, border, alinh
                if colunas[i - 1][2]:
                    cell.number_format = colunas[i - 1][2]
                if r % 2 == 0:
                    cell.fill = fill_even
        ws.freeze_panes = "B2"
        if linhas:
            ws.auto_filter.ref = ws.dimensions

    def filial_txt(cod):
        f = filiais.get(cod)
        return f"{cod} – {f.sigla or f.nome}" if f else (cod or "")

    # ── Aba 1: Contratos ────────────────────────────────────────────────────
    COL_CONTRATOS = [
        ("Nº Contrato SAP", 14, None), ("Nº JUR", 10, None),
        ("Fornecedor", 32, None), ("BP Fornecedor", 12, None),
        ("Localização Fornecedor", 18, None),
        ("Status", 11, None), ("Pré-contrato", 9, None),
        ("Tipo", 10, None), ("Tipo Fornecimento", 16, None),
        ("Fazenda", 22, None), ("Área (ha)", 11, F_NUM), ("Volume Estimado (m³)", 14, F_NUM),
        ("Material Código", 12, None), ("Material Descrição", 24, None),
        ("Unidade Medida", 8, None),
        ("Data Início Contrato", 12, F_DATA), ("Data Fim Contrato", 12, F_DATA),
        ("Modalidade Transporte", 11, None),
        ("Preço Material (R$/un)", 13, F_PRECO), ("Data-base IPCA", 12, F_DATA),
        ("Qtd. Contratada", 14, F_NUM), ("Cadência Mensal", 13, F_NUM),
        ("Alíquota PIS/COFINS", 11, F_PCT),
        ("Desconta Crédito PIS/COFINS", 12, None), ("Base de Incidência PIS/COFINS", 12, F_PCT),
        ("Alíquota Efetiva Material", 11, F_PCT),
        ("Tem Frete", 8, None), ("Frete Reversa", 8, None), ("Frete Dedicado", 8, None),
        ("Frete Bio de Piranha", 9, None),
        ("Tem Colheita", 8, None), ("Preço Colheita Fixo", 12, F_PRECO),
        ("Tem Estradas", 8, None), ("Preço Estradas Fixo", 12, F_PRECO),
        ("Outros (KOB1) contam como", 13, None),
        ("Tem Bonificação", 10, None), ("Tipo Bonificação", 20, None),
        ("Meta Volume Bônus", 13, F_NUM), ("Preço Bonificação (R$/m³)", 13, F_PRECO),
        ("Filiais Bonificação", 14, None),
        ("Valor Antecipação Financeira", 15, F_NUM), ("Parcela Compensação", 14, F_NUM),
        ("Qtde Parcelas", 9, None), ("Valor Compensado", 14, F_NUM),
        ("Saldo Antecipação", 14, F_NUM),
        ("Qtd. Pedidos", 9, None), ("Filiais (pedidos)", 22, None),
        ("Qtd. Tarifas de Frete", 10, None),
        ("Observações", 40, None),
        ("Criado em", 15, F_DATAHORA), ("Atualizado em", 15, F_DATAHORA),
    ]
    linhas_c = []
    for c in contratos:
        forn = c.fornecedor
        pedidos = list(c.pedidos.all())
        linhas_c.append([
            c.numero_contrato or "", c.numero_jur or "",
            forn.nome if forn else "", forn.bp if forn else "",
            (forn.localizacao or "") if forn else "",
            c.get_status_contrato_display() if c.status_contrato else "",
            sim_nao(c.pre_contrato),
            c.tipo or "", c.get_tipo_fornecimento_display() if c.tipo_fornecimento else "",
            c.fazenda or "", num(c.area_hectares), num(c.volume_estimado_m3),
            c.material_codigo or "", c.material_descricao or "", c.unidade_medida or "",
            c.data_inicio, c.data_fim, c.modalidade_transporte or "",
            num(c.preco_material), c.base_ipca,
            num(c.quantidade_contrato), num(c.cadencia_mensal_m3),
            num(c.aliquota_imposto),
            sim_nao(c.desconta_credito_pis_cofins), num(c.credito_pis_cofins_pct),
            num(c.aliquota_efetiva),
            sim_nao(c.tem_frete), sim_nao(c.frete_reversa), sim_nao(c.frete_dedicado),
            sim_nao(c.frete_bio_piranha),
            sim_nao(c.tem_colheita), num(c.preco_colheita_fixo),
            sim_nao(c.tem_estradas), num(c.preco_estradas_fixo),
            c.get_outros_como_display() if c.outros_como else "",
            sim_nao(c.tem_bonificacao),
            c.get_tipo_bonificacao_display() if c.tipo_bonificacao else "",
            num(c.meta_volume_bonus), num(c.preco_bonificacao),
            c.filiais_bonificacao or "",
            num(c.valor_antecipacao_financeira), num(c.parcela_compensacao),
            c.qtde_parcelas, num(c.valor_compensado), num(c.saldo_antecipacao),
            len(pedidos),
            ", ".join(sorted({p.filial for p in pedidos if p.filial})),
            len(c.tarifas_frete.all()),
            c.observacoes or "",
            sem_tz(c.criado_em), sem_tz(c.atualizado_em),
        ])
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Contratos"
    escrever_aba(ws, COL_CONTRATOS, linhas_c)

    # ── Aba 2: Pedidos e ordens ─────────────────────────────────────────────
    COL_PEDIDOS = [
        ("Nº Contrato SAP", 14, None), ("Fornecedor", 32, None), ("BP Fornecedor", 12, None),
        ("Material Descrição", 24, None), ("Status Contrato", 11, None),
        ("Filial", 14, None), ("Nº Pedido", 14, None),
        ("Data Início Pedido", 12, F_DATA), ("Data Fim Pedido", 12, F_DATA),
        ("Cadência Bônus", 9, None),
        ("Qtd. Ordens", 8, None), ("Ordens", 30, None), ("Descrição das Ordens", 30, None),
        ("Observações", 40, None),
        ("Criado em", 15, F_DATAHORA), ("Atualizado em", 15, F_DATAHORA),
    ]
    linhas_p = []
    for c in contratos:
        forn = c.fornecedor
        for p in sorted(c.pedidos.all(), key=lambda p: (p.filial or "", p.numero_pedido or "")):
            ordens = sorted(p.ordens.all(), key=lambda o: o.numero_ordem)
            linhas_p.append([
                c.numero_contrato or "", forn.nome if forn else "", forn.bp if forn else "",
                c.material_descricao or "",
                c.get_status_contrato_display() if c.status_contrato else "",
                filial_txt(p.filial), p.numero_pedido or "",
                p.data_inicio, p.data_fim, p.cadencia_bonus,
                len(ordens),
                ", ".join(o.numero_ordem for o in ordens),
                "; ".join(f"{o.numero_ordem}: {o.descricao}" for o in ordens if o.descricao),
                p.observacoes or "",
                sem_tz(p.criado_em), sem_tz(p.atualizado_em),
            ])
    escrever_aba(wb.create_sheet("Pedidos e ordens"), COL_PEDIDOS, linhas_p)

    # ── Aba 3: Tarifas de frete ─────────────────────────────────────────────
    COL_TARIFAS = [
        ("Nº Contrato SAP", 14, None), ("Fornecedor", 32, None), ("BP Fornecedor", 12, None),
        ("Filial", 14, None), ("Modalidade", 16, None), ("Preço (R$/m³)", 12, F_PRECO),
        ("Data Início", 12, F_DATA), ("Data Fim", 12, F_DATA),
        ("Atualizado em", 15, F_DATAHORA),
    ]
    linhas_t = []
    for c in contratos:
        forn = c.fornecedor
        for t in sorted(c.tarifas_frete.all(), key=lambda t: (t.filial, t.modalidade, t.data_inicio)):
            linhas_t.append([
                c.numero_contrato or "", forn.nome if forn else "", forn.bp if forn else "",
                filial_txt(t.filial), t.get_modalidade_display(), num(t.preco),
                t.data_inicio, t.data_fim, sem_tz(t.atualizado_em),
            ])
    escrever_aba(wb.create_sheet("Tarifas de frete"), COL_TARIFAS, linhas_t)

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)

    filename = f"contratos_{date.today().isoformat()}.xlsx"
    resp = HttpResponse(
        buf.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    resp["Content-Disposition"] = f'attachment; filename="{filename}"'
    return resp
