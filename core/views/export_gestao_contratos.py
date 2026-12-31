"""
Exporta em .xlsx as duas tabelas de nível de contrato da tela "Gestão de
Contratos" (frontend/src/screens/gestao_contratos.js) — abas Faturamento e
Bonificação. Uma linha por contrato (mesmo nível "recolhido" da tela, sem a
abertura por pedido/filial/transportadora/nota fiscal).

Reaproveita os mesmos endpoints já usados pela tela para os agregados do
ZCP015 e do bônus calculado (zcp015_volumes_por_pedido, bonus_calculado) —
chamando a função diretamente (com um request "limpo", ver _request_get), em
vez de duplicar a agregação aqui, pra nunca divergir do que a tela mostra.
"""
import re
from datetime import date

from django.test import RequestFactory
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from rest_framework.decorators import api_view
from django.http import HttpResponse

from core.models import Contrato, MaterialConversao, Filial
from core.services import tema
from core.views.romaneios import zcp015_volumes_por_pedido
from core.services.relatorio_faturamento import montar_linhas_contrato
from core.views.contratos import bonus_calculado


def _request_get(caminho, params=None):
    """
    Monta um HttpRequest "cru" (RequestFactory), nunca o `request` já
    envolvido pelo DRF que chega em exportar_faturamento_xlsx/
    exportar_bonificacao_xlsx — @api_view rejeita ser chamado de novo com um
    request que já é um rest_framework.request.Request (é o que aconteceria
    se passássemos o `request` recebido direto pra zcp015_volumes_por_pedido/
    bonus_calculado, que também são @api_view).
    """
    return RequestFactory().get(caminho, params or {})


# Cores de core/services/tema.py — as mesmas do relatorio e da tela.
_HDR_FILL  = PatternFill("solid", fgColor=tema.XLSX_CABECALHO_FUNDO)
_HDR_FONT  = Font(color=tema.XLSX_CABECALHO_TEXTO, bold=True, size=10)
_HDR_ALIGN = Alignment(horizontal="center", vertical="center", wrap_text=True)
_THIN      = Side(style="thin", color=tema.XLSX_GRADE)
_BORDER    = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)
_INDENT    = Alignment(indent=1)
# Subtotal de filial: era roxo, familia que nao existe na paleta da FS. Passa a
# usar a faixa de nivel 1 e o verde-medio, iguais aos do relatorio.
_SUB_FILL  = PatternFill("solid", fgColor=tema.FUNDO_NIVEL[1].lstrip("#"))
_SUB_FONT  = Font(bold=True, color=tema.VERDE_MEDIO.lstrip("#"), size=10)

_TIPO_BONUS_LABEL = {
    "MENSAL":           "Cadência mensal",
    "VOLUME_ACUMULADO": "A cada N m³ acumulados",
    "FIM_CONTRATO":     "Fim de contrato",
}


def _escrever_cabecalho(ws, headers):
    for col, h in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col, value=h)
        cell.fill, cell.font, cell.alignment, cell.border = _HDR_FILL, _HDR_FONT, _HDR_ALIGN, _BORDER
    ws.row_dimensions[1].height = 30


def _autoajustar_larguras(ws, headers):
    for col, h in enumerate(headers, 1):
        ws.column_dimensions[ws.cell(row=1, column=col).column_letter].width = max(12, len(h) * 1.1)


def _grupo_por_material():
    """codigo -> grupo, ver MaterialConversao (mesma fonte de
    _gcGrupoDoMaterial no frontend)."""
    return dict(MaterialConversao.objects.values_list("codigo", "grupo"))


def _casa_antecipacao(contrato, modo):
    """
    Mesma regra de _gcCasaAntecipacao (gestao_contratos.js) e de
    _aplicar_filtros (relatorio_faturamento.py): o saldo e' sempre derivado de
    antecipado - compensado, nunca um campo proprio.
    """
    antecipado = contrato.valor_antecipacao_financeira or 0.0
    saldo = antecipado - (contrato.valor_compensado or 0.0)
    if modo == "SEM":     return antecipado <= 0
    if modo == "COM":     return antecipado > 0
    if modo == "SALDO":   return antecipado > 0 and saldo > 0
    if modo == "QUITADA": return antecipado > 0 and saldo <= 0
    return True


def _contratos_filtrados(request):
    """
    Mesmo predicado de frontend/src/screens/gestao_contratos.js::
    _gcContratosFiltrados — espelhado aqui pra exportar exatamente o que a
    tela mostra com os filtros aplicados no momento. Query params:
    busca, fazenda, material, grupo, frete, fornecimento, status, tipo,
    tipo_bonificacao, filial (os dois últimos só usados pela aba Bonificação),
    antecipacao (COM/SEM/SALDO/QUITADA, ver `_casa_antecipacao`).
    """
    busca      = (request.GET.get("busca") or "").strip().lower()
    fazenda    = request.GET.get("fazenda") or ""
    material   = request.GET.get("material") or ""
    grupo      = request.GET.get("grupo") or ""
    frete      = request.GET.get("frete") or ""
    fornecimento = request.GET.get("fornecimento") or ""
    status     = request.GET.get("status") or ""
    tipo       = request.GET.get("tipo") or ""
    tipo_bonificacao = request.GET.get("tipo_bonificacao") or ""
    tem_bonus  = request.GET.get("tem_bonus") or ""
    filial     = request.GET.get("filial") or ""
    antecipacao = request.GET.get("antecipacao") or ""

    grupo_map = _grupo_por_material() if grupo else {}
    qs = Contrato.objects.select_related("fornecedor").prefetch_related("pedidos")

    def ok(c):
        if busca:
            # `pedidos` entra no alvo junto dos demais campos — mesmo conjunto
            # de _aplicar_filtros (SQL) e do predicado do JS. `pedidos` ja' vem
            # prefetched, iterar aqui nao custa query.
            alvo = " ".join(filter(None, [
                c.fornecedor.nome, c.fornecedor.bp, c.fazenda, c.numero_contrato,
                c.numero_jur, c.material_descricao, c.material_codigo,
                *(p.numero_pedido or "" for p in c.pedidos.all()),
            ])).lower()
            if busca not in alvo:
                return False
        if fazenda and c.fazenda != fazenda: return False
        if material and c.material_codigo != material: return False
        if grupo and grupo_map.get(c.material_codigo, "") != grupo: return False
        if frete and c.modalidade_transporte != frete: return False
        if fornecimento and c.tipo_fornecimento != fornecimento: return False
        if status and c.status_contrato != status: return False
        if tipo and c.tipo != tipo: return False
        if tem_bonus in ("COM", "SEM") and c.tem_bonificacao != (tem_bonus == "COM"):
            return False
        if tipo_bonificacao and c.tipo_bonificacao != tipo_bonificacao: return False
        if antecipacao and not _casa_antecipacao(c, antecipacao): return False
        # Contrato não tem filial própria — considera "da filial" se algum
        # PedidoFilho dele estiver nela (mesmo critério do frontend). `pedidos`
        # já vem prefetched acima, iterar aqui não custa query extra.
        if filial and not any(p.filial == filial for p in c.pedidos.all()): return False
        return True

    return [c for c in qs if ok(c)]


# Rotulos amigaveis dos filtros, para o consolidado dizer na capa sob que
# recorte foi gerado — um PDF sem isso vira "numeros de origem desconhecida"
# assim que sai da tela de quem gerou.
_ROTULO_FILTRO = {
    "busca": "Busca", "material": "Material", "grupo": "Grupo",
    "fazenda": "Fazenda", "fornecimento": "Fornecimento", "frete": "Frete",
    "filial": "Filial", "tipo_bonificacao": "Tipo Bonificação",
    "status_bonus": "Status Bônus", "com_entrega": "Entrega",
    "tem_bonus": "Bonificação", "cadencias": "Cadências",
}

# `status` (Ativo) e `tipo` (JURIDICO) ficam DE FORA de proposito: os dois ja'
# vem pre-selecionados na barra, entao apareciam em toda capa sem nunca variar.
# Filtro que nunca muda nao informa recorte nenhum — so' empurra para longe os
# que informam.

# "ATINGIU" na capa seria jargao de banco: a capa e' lida por quem assina.
_ROTULO_STATUS_BONUS = {"ATINGIU": "Atingiu", "NAO_ATINGIU": "Não atingiu"}


def _descricao_filtros(request):
    from core.services.relatorio_render import TIPO_BONUS_LABEL
    partes = []
    for chave, rotulo in _ROTULO_FILTRO.items():
        valor = (request.GET.get(chave) or "").strip()
        if not valor:
            continue
        if chave == "tipo_bonificacao":
            valor = TIPO_BONUS_LABEL.get(valor, valor)
        elif chave == "status_bonus":
            valor = _ROTULO_STATUS_BONUS.get(valor, valor)
        elif chave == "com_entrega":
            # Na capa, "com_entrega=1" seria jargao de URL.
            valor = "só contratos com entrega no período"
        elif chave == "cadencias":
            # "1,2,0" na capa seria jargão de URL.
            from core.services.relatorio_bonificacao import ler_cadencias
            nums = sorted(ler_cadencias(valor) or ())
            valor = ", ".join(f"{n}ª" for n in nums if n)
            if 0 in nums:
                valor = (valor + ", " if valor else "") + "sem cadência"
            valor += " (Fim do contrato e A cada N m³)"
        elif chave == "tem_bonus":
            valor = ("só contratos com bonificação" if valor == "COM"
                     else "só contratos sem bonificação")
        elif chave == "filial":
            # Codigo sozinho nao diz nada a quem le a folha assinada.
            nome = (Filial.objects.filter(codigo=valor)
                    .values_list("nome", flat=True).first())
            if nome:
                valor = f"{valor} - {nome}"
        partes.append(f"{rotulo}: {valor}")
    return " · ".join(partes)


@api_view(["GET"])
def exportar_bonificacao_pdf(request):
    """
    UM PDF com a bonificação de TODOS os fornecedores do filtro atual.

    Mesmo recorte do botão Excel ao lado (_contratos_filtrados) e as MESMAS
    árvores que a tela e o envio por e-mail usam — o consolidado é uma forma de
    empacotar, não um segundo cálculo.
    """
    from core.services.relatorio_bonificacao import (_dados_do_periodo,
                                                     montar_relatorio_bonificacao)
    from core.services.relatorio_render import (montar_pdf_bonificacao_consolidado,
                                                _rotulo_periodo)
    from core.views.relatorio_fornecedor import FILTROS, PERIODO, _params

    periodo, filtros = _params(request, PERIODO), _params(request, FILTROS)

    # Um fornecedor por vez, na mesma ordem da tela. `dados` sai daqui e nao de
    # dentro de cada arvore: sao os quatro agregados do periodo, iguais para
    # todos, e reler por fornecedor multiplicaria a leitura do cache por N.
    contratos = [c for c in _contratos_filtrados(request) if c.tem_bonificacao]
    # Fornecedores marcados na tela (23/12/2026): "12,34" = só esses entram.
    # Ausente = todos do filtro, como antes. NAO vai em FILTROS: escolhe o que
    # sai no PDF, nao muda cards nem a lista da tela.
    marcados = _ids_marcados(request.GET.get("fornecedores"))
    if marcados is not None:
        contratos = [c for c in contratos if c.fornecedor_id in marcados]
    fornecedores = {}
    for c in contratos:
        fornecedores.setdefault(c.fornecedor_id, c.fornecedor)

    dados = _dados_do_periodo(periodo) if fornecedores else None
    relatorios = [montar_relatorio_bonificacao(f, periodo=periodo, filtros=filtros,
                                               dados=dados)
                  for f in fornecedores.values()]
    # O filtro de status roda dentro da arvore: fornecedor que ficou sem
    # contrato nenhum nao vira linha vazia na folha de aprovacao.
    relatorios = [r for r in relatorios if r.contratos]

    descricao = _descricao_filtros(request)
    if marcados is not None:
        # Na capa: quem assina precisa saber que o consolidado NAO e' o filtro
        # inteiro, so' os fornecedores escolhidos.
        escolha = f"Fornecedores: {len(relatorios)} selecionado(s) na tela"
        descricao = f"{descricao} · {escolha}" if descricao else escolha
    pdf = montar_pdf_bonificacao_consolidado(relatorios, periodo, descricao)
    resp = HttpResponse(pdf, content_type="application/pdf")
    resp["Content-Disposition"] = (
        f'attachment; filename="{_nome_pdf_bonificacao(periodo, filtros)}"')
    return resp


def _ids_marcados(valor):
    """"12,34" -> {12, 34}; ausente/vazio -> None (sem escolha = todos).
    Lixo no meio é ignorado; só lixo vira conjunto vazio (PDF sem ninguém),
    nunca "todos" — melhor um PDF vazio do que um com quem não foi marcado."""
    if valor is None or not str(valor).strip():
        return None
    return {int(x) for x in str(valor).split(",") if x.strip().isdigit()}


def _nome_pdf_bonificacao(periodo, filtros):
    """
    Bonificacao_[FILIAL_]mes.pdf — a filial só entra quando há filtro dela.

    Vai no Content-Disposition e é DE LÁ que o frontend tira o nome sugerido no
    diálogo de salvar (ver _gcExportarBonificacaoPdf): nome montado nos dois
    lados divergiria no primeiro ajuste.
    """
    from core.models import Filial
    from core.services.relatorio_render import _rotulo_periodo
    from core.views.relatorio_fornecedor import _parte_arquivo_com_underscore

    partes = ["Bonificacao"]
    codigo = (filtros or {}).get("filial") or ""
    if codigo:
        # Sigla e nao codigo: e' o que a pessoa escolheu na barra e o que ela
        # reconhece depois, no arquivo salvo.
        sigla = (Filial.objects.filter(codigo=codigo)
                 .values_list("sigla", flat=True).first())
        partes.append(_parte_arquivo_com_underscore(sigla or codigo))
    partes.append(_parte_arquivo_com_underscore(_rotulo_periodo(periodo or {})))
    return "_".join(x for x in partes if x) + ".pdf"


@api_view(["GET"])
def exportar_faturamento_xlsx(request):
    """
    Uma linha por contrato — mesmos totais da linha-pai da tabela de
    Faturamento (ver _gcTotaisVolume): sempre histórico completo, o filtro
    de Mês/Ano da tela só afeta a abertura por pedido, não esta linha. Por
    isso busca os volumes SEM repassar exercicio/periodo do request (mesmo
    que a tela os inclua na querystring por vir do subbar compartilhado com
    a aba Bonificação) — request "limpo" via RequestFactory, igual ao GET
    sem filtro que a tela faz pra este mesmo agregado.
    """
    contratos = _contratos_filtrados(request)
    # "So' com entrega" e' o unico filtro da barra que depende do PERIODO, e
    # nao do cadastro — por isso vem depois de `_contratos_filtrados` e precisa
    # do exercicio/periodo do request, que os volumes acima descartam de
    # proposito. Sem isto o Excel traria linhas que a tela esconde, e a
    # promessa de "exporta o que a tela mostra" deixaria de valer.
    if request.GET.get("com_entrega"):
        from core.services.relatorio_faturamento import contratos_com_entrega
        from core.views.relatorio_fornecedor import PERIODO, _params
        contratos = contratos_com_entrega(contratos, _params(request, PERIODO),
                                          request.GET.get("filial") or "")
    # A aritmetica (Entregue/Fiscal/Saldo/a Faturar/Valor a Faturar) vive em
    # core/services/relatorio_faturamento.py, junto com a do relatorio por
    # fornecedor — antes estava inline aqui e duplicada la', o que fatalmente
    # divergiria. Este endpoint continua sendo global (todos os contratos
    # filtrados), por isso usa montar_linhas_contrato e nao a arvore completa.
    linhas = montar_linhas_contrato(contratos)

    wb = Workbook()
    ws = wb.active
    ws.title = "Faturamento"

    headers = [
        "Nº JUR", "Fornecedor", "Fazenda", "Material", "Unidade",
        "Volume Contrato", "Volume Entregue", "Volume Saldo",
        "Volume Faturado", "Volume à Faturar",
        "Valor Faturado (R$)", "Valor a Faturar (R$)",
        "Preço (R$/unid.)",
        "Antecipação (R$)", "Compensado (R$)", "Saldo a Compensar (R$)",
        "Fornecimento",
        "Início Vigência", "Fim Vigência", "Status",
    ]
    _escrever_cabecalho(ws, headers)

    fmt_data = lambda d: d.strftime("%d/%m/%Y") if d else ""
    row_idx = 2
    for n in linhas:
        valores = [
            n.numero_jur, n.fornecedor_nome, n.fazenda,
            n.material, n.unidade,
            n.volume_contrato if n.quantidade_informada else "",
            n.total_historico.entregue, n.saldo,
            n.total_historico.fiscal, n.total_historico.a_faturar,
            round(n.valor_faturado, 2), round(n.valor_a_faturar, 2),
            n.preco,
            n.antecipacao, n.compensado, n.saldo_antecipacao,
            n.tipo_fornecimento,
            fmt_data(n.data_inicio), fmt_data(n.data_fim), n.status,
        ]
        for col, val in enumerate(valores, 1):
            ws.cell(row=row_idx, column=col, value=val).border = _BORDER
        row_idx += 1

    _autoajustar_larguras(ws, headers)

    buf_resp = HttpResponse(
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    wb.save(buf_resp)
    buf_resp["Content-Disposition"] = (
        f'attachment; filename="faturamento_{date.today().isoformat()}.xlsx"'
    )
    return buf_resp


@api_view(["GET"])
def exportar_bonificacao_xlsx(request):
    """
    Uma linha por contrato com bonificação (mesmos valores da linha-pai da
    tabela de Bonificação), seguida da abertura por filial/pedido. As linhas de
    detalhe ficam num grupo de estrutura de tópicos do Excel (outline),
    recolhido por padrão — clique no "+" à esquerda da linha do contrato.

    Os números saem da MESMA árvore que a tela, o PDF e o e-mail usam
    (core/services/relatorio_bonificacao.py). Até 01/10/2026 esta função
    reimplementava o rateio por pedido aqui dentro, e o resultado era que todo
    recorte novo precisava ser escrito duas vezes: o filtro de busca por pedido
    passou a estreitar a árvore e o Excel continuou exportando o contrato
    inteiro, divergindo do que estava na tela.

    Filtro de período (?exercicio=&periodo=) e os demais filtros da barra vão
    para a árvore, que é quem sabe aplicá-los.
    """
    from core.services.relatorio_bonificacao import (_dados_do_periodo,
                                                     montar_relatorio_bonificacao)
    # Mesma regra de meta da tela e do PDF: FIM_CONTRATO nao preenche
    # `meta_volume_bonus`, e o campo cru deixaria a coluna vazia nesse tipo.
    from core.services.relatorio_render import meta_do_bonus
    from core.views.relatorio_fornecedor import FILTROS, PERIODO, _params

    periodo, filtros = _params(request, PERIODO), _params(request, FILTROS)

    # Um fornecedor por vez, na mesma ordem da tela — mesmo preâmbulo de
    # exportar_bonificacao_pdf. `dados` sai daqui e não de dentro de cada
    # árvore: são os quatro agregados do período, iguais para todos.
    contratos = [c for c in _contratos_filtrados(request) if c.tem_bonificacao]
    fornecedores = {}
    for c in contratos:
        fornecedores.setdefault(c.fornecedor_id, c.fornecedor)

    dados = _dados_do_periodo(periodo) if fornecedores else None
    relatorios = [montar_relatorio_bonificacao(f, periodo=periodo, filtros=filtros,
                                               dados=dados)
                  for f in fornecedores.values()]

    filial_nomes = dict(Filial.objects.values_list("codigo", "nome"))

    def filial_label(codigo):
        if not codigo:
            return "—"
        nome = filial_nomes.get(codigo)
        return f"{codigo} – {nome}" if nome else codigo

    wb = Workbook()
    ws = wb.active
    ws.title = "Bonificação"
    # summaryBelow=False: o grupo recolhível fica ABAIXO da linha do
    # contrato (que atua como "resumo") — combinação padrão do Excel pra
    # árvores resumo-em-cima/detalhe-embaixo como esta.
    ws.sheet_properties.outlinePr.summaryBelow = False

    headers = [
        "Nº JUR", "Fornecedor", "Fazenda", "Material", "Unidade",
        "Tipo de Bônus", "Preço Bônus (R$/unid.)",
        "Volume Contrato", "Volume Fiscal", "Volume Entregue",
        "Meta (m³)", "Bônus Calculado (R$)",
    ]
    _escrever_cabecalho(ws, headers)

    row_idx = 2
    for rel in relatorios:
        for c in rel.contratos:
            valores = [
                c.numero_jur or "", rel.fornecedor_nome, c.fazenda or "",
                c.material, c.unidade or "",
                _TIPO_BONUS_LABEL.get(c.tipo_bonificacao, c.tipo_bonificacao or ""),
                c.preco_bonificacao, c.quantidade_contrato, c.peso_nf, c.entregue,
                meta_do_bonus(c), round(c.bonus, 2),
            ]
            for col, val in enumerate(valores, 1):
                ws.cell(row=row_idx, column=col, value=val).border = _BORDER
            row_idx += 1

            # A árvore é contrato -> MÊS -> filial -> pedido; o Excel abre por
            # filial/pedido. Achatar somando os meses é só mudar o nível de
            # agregação — o rateio mês a mês (que é o que torna MENSAL e
            # VOLUME_ACUMULADO corretos) já aconteceu lá dentro.
            por_filial = {}
            for m in c.meses:
                for f in m.filiais:
                    acc = por_filial.setdefault(f.codigo, {})
                    for ped in f.pedidos:
                        e, pn, b = acc.get(ped.numero_pedido, (0.0, 0.0, 0.0))
                        acc[ped.numero_pedido] = (e + ped.entregue,
                                                  pn + ped.peso_nf,
                                                  b + ped.bonus)

            for filial, peds in por_filial.items():
                for numero, (ped_entregue, ped_peso, bonus_ped) in peds.items():
                    linha = [
                        None, filial_label(filial), f"Pedido {numero or '—'}", None, None,
                        None, c.preco_bonificacao, None, ped_peso or None, ped_entregue or None,
                        None, round(bonus_ped, 2) if bonus_ped else None,
                    ]
                    for col, val in enumerate(linha, 1):
                        cell = ws.cell(row=row_idx, column=col, value=val)
                        cell.border = _BORDER
                        if col == 2:
                            cell.alignment = _INDENT
                    ws.row_dimensions[row_idx].outlineLevel = 1
                    ws.row_dimensions[row_idx].hidden = True
                    row_idx += 1

                if len(peds) > 1:
                    peso_fil     = sum(v[1] for v in peds.values())
                    entregue_fil = sum(v[0] for v in peds.values())
                    bonus_fil    = sum(v[2] for v in peds.values())
                    linha = [
                        None, f"Subtotal {filial_label(filial)}", None, None, None,
                        None, None, None, peso_fil, entregue_fil, None, round(bonus_fil, 2),
                    ]
                    for col, val in enumerate(linha, 1):
                        cell = ws.cell(row=row_idx, column=col, value=val)
                        cell.border = _BORDER
                        cell.fill, cell.font = _SUB_FILL, _SUB_FONT
                    ws.row_dimensions[row_idx].outlineLevel = 1
                    ws.row_dimensions[row_idx].hidden = True
                    row_idx += 1

    _autoajustar_larguras(ws, headers)

    resp = HttpResponse(
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    wb.save(resp)
    resp["Content-Disposition"] = (
        f'attachment; filename="bonificacao_{date.today().isoformat()}.xlsx"'
    )
    return resp
