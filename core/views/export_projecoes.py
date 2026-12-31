import io
import json
from datetime import date
from itertools import groupby

from django.http import HttpResponse
from openpyxl import Workbook
from openpyxl.styles import PatternFill, Font, Alignment, Border, Side
from openpyxl.utils import get_column_letter

from core.models import (
    ProjecaoGrade, PedidoFilho, Projecao,
    PedidoCustoMensal, MaterialEntrada, MaterialConversao, ContratoJUR,
)
from core.views.projecoes import (
    _bonus_map_do_contrato,
    meses_fy, _realizado_bulk, _elementos_ativos, _tarifa_frete_map, _prestacao_map,
    _custo_mes_pedido,
    projecao_futura_por_contrato_id, _fy_overlap_filter, _meses_intervalo, _mes_mais_n,
)
from core.views.bonus_engine import montar_bonus_map
from core.views.romaneios import entregue_por_contrato_id, zcp015_entregue_por_pedido_mes

MESES_NOME = ['', 'Jan', 'Fev', 'Mar', 'Abr', 'Mai', 'Jun', 'Jul', 'Ago', 'Set', 'Out', 'Nov', 'Dez']
ELEM_LABEL = {
    'MATERIAL':          'Material',
    'FRETE':             'Frete',
    'FRETE_REVERSA':     'Fr. Reversa',
    'FRETE_DEDICADO':    'Fr. Dedicado',
    'FRETE_BIO_PIRANHA': 'Bio Piranha',
    'COLHEITA':          'Colheita',
    'ESTRADAS':          'Estradas',
    'BONIFICACAO':       'Bonificação',
    'OUTROS':            'Outros',
}

# Safras exibidas quando ano_base="todas" — mesmo escopo fixo já usado na tela
# (frontend/src/screens/projecoes.js::SAFRAS_CONSOLIDADO), não é dinâmico. As
# duas listas TÊM de andar juntas: divergindo, o XLSX sai com menos safras que
# a tela mostra, e em silêncio.
SAFRAS_TODAS = [2026, 2027, 2028, 2029, 2030, 2031, 2032]

# ── Estilos ───────────────────────────────────────────────────────────────────
_thin  = Side(style='thin',   color='CBD5E1')
_bord  = Border(left=_thin, right=_thin, top=_thin, bottom=_thin)
_right = Alignment(horizontal='right',  vertical='center')
_left  = Alignment(horizontal='left',   vertical='center')
_center= Alignment(horizontal='center', vertical='center')

_HDR_FILL = PatternFill('solid', fgColor='1E40AF')   # azul header
_HDR_FONT = Font(bold=True, color='FFFFFF', size=9)
_FIL_FILL = PatternFill('solid', fgColor='DBEAFE')   # azul claro — faixa filial
_FIL_FONT = Font(bold=True, color='1E3A8A', size=9)
_NET_FILL = PatternFill('solid', fgColor='EFF6FF')   # azul muito claro — linhas NET
_NET_FONT = Font(bold=True, size=9)
_MAT_FILL = PatternFill('solid', fgColor='DCFCE7')   # verde claro — subtotal material
_MAT_FONT = Font(bold=True, color='166534', size=9)
_GRP_FILL = PatternFill('solid', fgColor='FEF3C7')   # âmbar — subtotal grupo de material
_GRP_FONT = Font(bold=True, color='92400E', size=9)
_SUB_FILL = PatternFill('solid', fgColor='1D4ED8')   # azul médio — subtotal filial
_SUB_FONT = Font(bold=True, color='FFFFFF', size=9)
_TOT_FILL = PatternFill('solid', fgColor='0F172A')   # quase preto — total geral
_TOT_FONT = Font(bold=True, color='FFFFFF', size=9)
_VOL_FONT = Font(size=9)

FMT_VOL = '#,##0.000'
FMT_RS  = '#,##0.00'

N_FIXED = 6  # Filial | Material | Fornecedor | Fazenda | JUR | Elemento


UNIDADE_LABEL = {'M3': 'm³', 'TO': 'TO', 'KG': 'KG'}


def _rotulo_grupos(mats_conv):
    """Unidade NATIVA de cada grupo de material, pelo CADASTRO — mesma regra de
    `frontend/src/screens/projecoes.js::_unidadeLabelGrupo`.

    Grupo que reúne mais de uma `unidade_medida` ou mais de um
    `fator_conversao` fica FORA do dicionário: não existe unidade nativa comum
    (kg + m³), e nesse caso a linha não ganha o sub-rótulo nativo.

    A decisão vem do cadastro, não dos materiais que têm projeção na safra
    exportada: se dependesse do que está visível, o mesmo grupo apareceria com
    um rótulo numa filial e outro em outra, e mudaria a cada projeção nova sem
    preço nenhum mudar.
    """
    por_grupo = {}
    for m in mats_conv:
        por_grupo.setdefault(m.grupo or 'Sem Grupo', []).append(m)
    rotulo = {}
    for g, ms in por_grupo.items():
        unidades = {m.unidade_medida for m in ms}
        fatores = {round(m.fator_conversao or 0.0, 6) for m in ms}
        if len(unidades) == 1 and len(fatores) == 1:
            rotulo[g] = UNIDADE_LABEL.get(next(iter(unidades)), next(iter(unidades)))
    return rotulo


def _consolidar_por_contrato(pedidos_lista):
    """
    Agrupa pedidos com o mesmo contrato_id numa única linha,
    somando volumes e totais mensais — mesmo comportamento da tela (_agruparPorContrato).
    """
    grupos = {}
    ordem  = []
    for ped in pedidos_lista:
        cid = ped['contrato_id']
        if cid not in grupos:
            grupos[cid] = {
                **ped,
                'meses': [dict(m) for m in ped['meses']],
            }
            ordem.append(cid)
        else:
            g = grupos[cid]
            for i, m in enumerate(ped['meses']):
                vol_prev = g['meses'][i]['volume_m3']
                vol_novo = m['volume_m3']
                vol_total = vol_prev + vol_novo
                g['meses'][i]['volume_m3']    = vol_total
                g['meses'][i]['total_net_rs'] += m['total_net_rs']
                # Montante é R$, soma direto (média ponderada só vale p/ R$/un.)
                g['meses'][i]['valor_mes'] = (
                    g['meses'][i].get('valor_mes', 0.0) + m.get('valor_mes', 0.0)
                )
                for elem, val in (m.get('valores_net') or {}).items():
                    vn = g['meses'][i].setdefault('valores_net', {})
                    vn[elem] = vn.get(elem, 0.0) + val
                g['meses'][i]['entregue_zcp015'] = (
                    g['meses'][i].get('entregue_zcp015', 0.0) + m.get('entregue_zcp015', 0.0)
                )
                # custos_net: média ponderada pelo volume
                for elem, val in m['custos_net'].items():
                    prev = g['meses'][i]['custos_net'].get(elem, 0.0)
                    if vol_total > 0:
                        g['meses'][i]['custos_net'][elem] = (
                            prev * vol_prev + val * vol_novo
                        ) / vol_total
                    else:
                        g['meses'][i]['custos_net'][elem] = prev

    result = []
    for cid in ordem:
        g = grupos[cid]
        for m in g['meses']:
            vol = m['volume_m3']
            m['custo_unit_net'] = m['total_net_rs'] / vol if vol else 0.0
            m.setdefault('valor_mes', 0.0)
            m.setdefault('valores_net', {})
        result.append(g)
    return result


def _fmt_pt(v, casas=3):
    """Formata um número no padrão pt-BR (1.234,567) para embutir em rótulo
    de linha (não é célula de planilha, não tem number_format)."""
    return f'{v:,.{casas}f}'.translate(str.maketrans(',.', '.,'))


def _label_segmento(base, ano_seg, n_seg):
    """'YTD'/'YTG'/'FY' ganham o sufixo da safra só quando há mais de um
    segmento (modo "todas") — mesma regra do `_labelSegmento` do frontend."""
    if n_seg <= 1:
        return base
    return f"{base} {ano_seg}/{str(ano_seg + 1)[2:]}"


def _saldo_mensal(saldo_linha, data_inicio_contrato, data_fim_contrato, ml, hoje):
    """Linha 'Saldo': cadência de referência (saldo_linha ÷ nº de meses da
    janela) — mesma janela de distribuir_saldo_projetado (do mês seguinte ao
    atual, ou do mês de início do contrato se ele só começar no futuro, até
    data_fim, ou 6 meses a partir do mês seguinte ao atual se já vencido;
    nunca inclui o mês corrente). TODO mês dentro da janela mostra esse
    mesmo valor constante; fora da janela, 0. Não desconta o que já está
    lançado em Volume."""
    if not saldo_linha or saldo_linha <= 0 or not data_fim_contrato:
        return [0.0] * len(ml)
    vencido = (data_fim_contrato.year, data_fim_contrato.month) < (hoje.year, hoje.month)
    mes_seguinte, ano_seguinte = _mes_mais_n(hoje.year, hoje.month, 1)
    if vencido:
        fim_mes, fim_ano = _mes_mais_n(ano_seguinte, mes_seguinte, 5)
    else:
        fim_mes, fim_ano = data_fim_contrato.month, data_fim_contrato.year
    inicio_ano, inicio_mes = ano_seguinte, mes_seguinte
    if not vencido and data_inicio_contrato and (data_inicio_contrato.year, data_inicio_contrato.month) > (ano_seguinte, mes_seguinte):
        inicio_ano, inicio_mes = data_inicio_contrato.year, data_inicio_contrato.month
    janela = _meses_intervalo(inicio_ano, inicio_mes, fim_ano, fim_mes)
    if not janela:
        return [0.0] * len(ml)
    cadencia = saldo_linha / len(janela)
    janela_set = set(janela)
    return [cadencia if (m, a) in janela_set else 0.0 for m, a in ml]


def _calc_segmentos_saldo(valores, segmentos, idx_atual):
    """Cadência é um valor constante repetido — comportamento de fluxo,
    igual a Volume: YTD/FY somam os meses do segmento (YTD até idx_atual,
    FY o segmento inteiro); YTG = FY − YTD (sempre derivado)."""
    out = []
    for ini, fim, ano_seg in segmentos:
        ytd = fy = 0.0
        for i in range(ini, fim + 1):
            v = valores[i] or 0.0
            fy += v
            if i <= idx_atual:
                ytd += v
        out.append({'ano_base': ano_seg, 'ytd': ytd, 'ytg': fy - ytd, 'fy': fy})
    return out


# Escolhas do diálogo de exportação (projecoes.js::_dialogoExportarProjecoes).
# Tipos de linha que cada contrato e cada subtotal escrevem, e os níveis de
# subtotal. "elementos" cobre o custo por elemento do contrato (R$/un e valor
# cheio) e a abertura por elemento do Subtotal Filial e do TOTAL GERAL.
LINHAS_EXPORT = ('saldo', 'volume', 'entregue', 'elementos', 'custo_unit', 'total_rs')
SUBTOTAIS_EXPORT = ('material', 'grupo', 'filial', 'geral')


def _escolha(valor, validos):
    """Parâmetro ausente = tudo (export de sempre); presente, mesmo vazio,
    é a lista escolhida — o que não for válido é ignorado."""
    if valor is None:
        return set(validos)
    return {v.strip() for v in valor.split(',') if v.strip() in validos}


def exportar_excel(request, ano_base):
    filial     = request.GET.get('filial') or None
    material   = request.GET.get('material') or None
    grupo      = request.GET.get('grupo') or None
    modalidade = request.GET.get('modalidade_frete') or None
    tipo_contrato = request.GET.get('tipo_contrato') or None
    tipo_bonificacao = request.GET.get('tipo_bonificacao') or None
    status_contrato = request.GET.get('status_contrato') or None
    tipo_fornecimento = request.GET.get('tipo_fornecimento') or None
    custos_filtro = {e for e in (request.GET.get('custos') or '').split(',') if e}
    busca      = (request.GET.get('busca') or '').strip().lower()
    modo_vol   = request.GET.get('modo_vol') or 'bruto'
    # Rótulo global só do TÍTULO/cabeçalho: cada LINHA carrega o rótulo do seu
    # próprio nível (mat_label / grp_label / fil_label / g_label). Em
    # "Eq. Eucalipto" todos convertem; em "Unid. bruta" cada material fica na
    # sua unidade e o consolidado soma unidades diferentes (ver _seg_calc).
    unidade_label = ('m³ eq.' if modo_vol == 'eq' else 'unidade nativa')
    modo_preco = request.GET.get('modo_preco') or 'net'
    preco_label = 'Bruto' if modo_preco == 'bruto' else 'NET'
    # Espelha o que está colapsado na grade no momento da exportação (mesmas
    # chaves de `_collapsed`/`window._toggleForn` em projecoes.js): material
    # colapsado ("filial-mat_cod") ou grupo colapsado ("filial::grp::grupo")
    # saem do Excel só com a linha de subtotal, sem o detalhe por contrato.
    colapsados = set(json.loads(request.GET.get('colapsados') or '[]'))
    # Só muda o que é ESCRITO: os acúmulos rodam igual, então um subtotal que
    # aparece continua somando também as linhas que ficaram de fora.
    linhas = _escolha(request.GET.get('linhas'), LINHAS_EXPORT)
    subtotais = _escolha(request.GET.get('subtotais'), SUBTOTAIS_EXPORT)

    # "todas" = as safras fixas já usadas na tela (não é dinâmico); do
    # contrário, uma única safra (comportamento de sempre).
    todas = (str(ano_base) == 'todas')
    safras = SAFRAS_TODAS if todas else [int(ano_base)]

    grade_ids = list(ProjecaoGrade.objects.values_list('pedido_filho_id', flat=True))
    ml_list = [meses_fy(a) for a in safras]
    ml    = [m for sub in ml_list for m in sub]
    # segmentos: (índice inicial em `ml`, índice final, ano_base da safra)
    segmentos = []
    _offset = 0
    for a, sub in zip(safras, ml_list):
        segmentos.append((_offset, _offset + len(sub) - 1, a))
        _offset += len(sub)
    n_seg = len(segmentos)
    SUMMARY_WIDTH = 3 * n_seg  # YTD+YTG+FY por segmento (era fixo em 2 = YTD+FY)
    SUMMARY_END = N_FIXED + len(ml) + SUMMARY_WIDTH

    anos  = list({a for _, a in ml})
    meses = list({m for m, _ in ml})

    # Independe dos pedidos filtrados — construir antes para usar no filtro de busca.
    jur_fazenda = {
        j.numero_jur: j.fazenda or j.nome_fomentado
        for j in ContratoJUR.objects.all()
        if j.fazenda or j.nome_fomentado
    }

    qs = PedidoFilho.objects.select_related('contrato__fornecedor').filter(id__in=grade_ids)
    if filial:
        qs = qs.filter(filial=filial)
    if material:
        qs = qs.filter(contrato__material_codigo=material)
    if grupo:
        codigos = list(MaterialConversao.objects.filter(grupo=grupo).values_list('codigo', flat=True))
        qs = qs.filter(contrato__material_codigo__in=codigos)
    if modalidade:
        qs = qs.filter(contrato__modalidade_transporte=modalidade)
    if tipo_contrato:
        qs = qs.filter(contrato__tipo=tipo_contrato)
    if tipo_bonificacao:
        qs = qs.filter(contrato__tipo_bonificacao=tipo_bonificacao)
    if status_contrato:
        qs = qs.filter(contrato__status_contrato=status_contrato)
    if tipo_fornecimento:
        qs = qs.filter(contrato__tipo_fornecimento=tipo_fornecimento)
    # Só pedidos com período que se sobrepõe a pelo menos uma das safras (mesmo
    # critério da grade em `fiscal_year`) — sem isso, um contrato já encerrado
    # ou ainda não iniciado em NENHUMA das safras aparecia no relatório mas
    # não na tela. No modo "todas", um pedido que se sobrepõe só a uma das
    # safras ainda deve entrar (com os meses da outra safra em branco).
    if todas:
        from django.db.models import Q as _Q
        overlap = _Q()
        for a in safras:
            overlap |= _fy_overlap_filter(a)
    else:
        overlap = _fy_overlap_filter(safras[0])
    qs = qs.filter(overlap)
    pedidos = list(qs)

    if custos_filtro:
        # Mesma regra do checkbox "Custos" da tela: só entram pedidos cujo
        # contrato tem TODOS os elementos selecionados ativos (AND, não OR).
        pedidos = [p for p in pedidos if custos_filtro.issubset(set(_elementos_ativos(p.contrato)))]

    if busca:
        def _fazenda_de(p):
            return p.contrato.fazenda or jur_fazenda.get(p.contrato.numero_jur or '', '')
        pedidos = [
            p for p in pedidos
            if busca in (p.contrato.fornecedor.nome or '').lower()
            or busca in (_fazenda_de(p) or '').lower()
            or busca in (p.contrato.numero_jur or '').lower()
            or busca in str(p.id)
        ]

    wb = Workbook()
    ws = wb.active
    if todas:
        ws.title = f"FY{safras[0]}-{str(safras[-1] + 1)[2:]}"
    else:
        ws.title = f"FY{ano_base}-{str(int(ano_base) + 1)[2:]}"

    if not pedidos:
        ws.append(["Nenhum contrato encontrado para os filtros selecionados."])
        return _response(wb, safras, todas)

    pids = [p.id for p in pedidos]

    proj_qs = list(Projecao.objects.filter(pedido_filho_id__in=pids, mes__in=meses, ano__in=anos))
    proj_map = {(p.pedido_filho_id, p.mes, p.ano): p.volume_m3 for p in proj_qs}
    fechado_map = {(p.pedido_filho_id, p.mes, p.ano): p.fechado for p in proj_qs}
    # Meses FECHADOS, no mesmo critério da tela (projecoes.js::_mesFechado):
    # o mês está fechado quando ALGUM pedido da grade tem fechado nele —
    # "Fechar Mês" pula pedido sem volume e sem custo, então o flag de um
    # pedido isolado não serve como flag do mês. É o que decide se o volume
    # efetivo do mês é o realizado ou o projetado (ver _vol_efetivo abaixo).
    meses_fechados = {(m, a) for (_pid, m, a), fech in fechado_map.items() if fech}
    # `or p.congelar_custos` e o filtro de vazios: ver a nota gêmea em
    # core/views/projecoes.py::fiscal_year — a presença da chave é o que diz a
    # _custo_mes_pedido se o fechamento pediu custos ou só volume.
    custos_fechados_map = {
        (p.pedido_filho_id, p.mes, p.ano): frozenset(
            e for e in p.custos_fechados.split(",") if e)
        for p in proj_qs if p.custos_fechados or p.congelar_custos
    }
    _cms = list(PedidoCustoMensal.objects.filter(
        pedido_filho_id__in=pids, mes__in=meses, ano__in=anos))
    cm_map = {
        (cm.pedido_filho_id, cm.mes, cm.ano, cm.tipo_custo): cm.preco
        for cm in _cms
    }
    # Custo do mês em valor cheio (ver PedidoCustoMensal.valor_total) — o Excel
    # tem de somar o mesmo dinheiro que a tela, senão os dois divergem.
    cmv_map = {
        (cm.pedido_filho_id, cm.mes, cm.ano, cm.tipo_custo): cm.valor_total
        for cm in _cms if cm.valor_total is not None
    }
    real_map = _realizado_bulk(pids, ml)
    # Entregue (ZCP015) por destino/mês — distinto de entregue_map (por
    # contrato, todas as filiais, todo o histórico).
    zcp015_map = zcp015_entregue_por_pedido_mes(pids, ml)

    pedidos_por_contrato = {}
    for p in pedidos:
        pedidos_por_contrato.setdefault(p.contrato_id, []).append(p)

    # Fonte única de bonificação, compartilhada com fiscal_year/Gestão de Custos,
    # e com a MESMA base (o contrato inteiro, não o recorte filtrado) — senão o
    # Excel filtrado por filial divergiria da tela.
    bonus_map = _bonus_map_do_contrato(pedidos, ml, meses, anos, proj_map, real_map,
                                       overlap_q=overlap)

    filiais_lista = list({p.filial for p in pedidos})
    tarifa_frete_map, _ = _tarifa_frete_map(list(pedidos_por_contrato.keys()), filiais_lista, ml)
    prestacao_map, _ = _prestacao_map(list(pedidos_por_contrato.keys()), ml)
    hoje = date.today()
    mat_nomes  = {m.codigo: m.descricao for m in MaterialEntrada.objects.all()}
    mats_conv  = list(MaterialConversao.objects.all())
    fat_map    = {m.codigo: m.fator_conversao for m in mats_conv}
    unid_map   = {m.codigo: m.unidade_medida for m in mats_conv}
    grupo_map  = {m.codigo: (m.grupo or 'Sem Grupo') for m in mats_conv}
    # Unidade nativa de cada grupo homogêneo (ver _rotulo_grupos).
    rotulo_grupo = _rotulo_grupos(mats_conv)

    # Entregue (ZCP015) por contrato — soma de TODOS os pedidos filhos do
    # contrato em TODAS as filiais, independente do filtro de Filial da
    # exportação (mesma fonte usada na tela).
    entregue_map = entregue_por_contrato_id()
    # Qtde já projetada (qualquer mês futuro, em qualquer safra) por contrato —
    # já ignora ano_base internamente desde a correção anterior; usada para o
    # Saldo Projetado (Saldo − isso). Não repete por segmento: é por contrato.
    projecao_futura_map = projecao_futura_por_contrato_id(safras[0])
    # Total de PedidoFilho de cada contrato NA GRADE inteira (todas as
    # filiais/materiais, independente dos filtros desta exportação) — mesma
    # base usada por distribuir_saldo_projetado, para dividir o Saldo
    # igualmente entre os pedidos filhos do contrato (linha "Saldo").
    _pedidos_por_contrato_grade = {}
    for cid in PedidoFilho.objects.filter(id__in=grade_ids).values_list('contrato_id', flat=True):
        _pedidos_por_contrato_grade[cid] = _pedidos_por_contrato_grade.get(cid, 0) + 1

    # Montar hierarquia: filial → material → pedidos
    hierarquia = {}
    for p in pedidos:
        c     = p.contrato
        f     = p.filial
        mc    = c.material_codigo
        elems = _elementos_ativos(c)

        hierarquia.setdefault(f, {})
        hierarquia[f].setdefault(mc, {
            'descricao': mat_nomes.get(mc, c.material_descricao or mc),
            'pedidos':   [],
        })

        meses_data = []
        for mes, ano in ml:
            # Mesma função usada por fiscal_year.
            r = _custo_mes_pedido(p, c, mes, ano, elems, proj_map, real_map,
                                   cm_map, tarifa_frete_map, bonus_map, hoje,
                                   custos_fechados_map, fechado_map, cmv_map,
                                   prestacao_map)
            # Volume efetivo: mês FECHADO usa o realizado do KOB1, mês em
            # projeção usa o volume projetado — mesma regra de
            # projecoes.js::_volEfetivo. Sem isso o Excel divergia da tela nos
            # meses fechados (R$ 269 em R$ 206 mi na filial 1001), porque lia
            # Projecao.volume_m3 mesmo onde a tela já mostra o realizado.
            # `vol_real` do payload da tela é o volume de MATERIAL realizado,
            # mas só quando o mês tem ALGUM elemento realizado (`_has`) —
            # mesma condição de fiscal_year, senão um mês sem nada no KOB1
            # entraria com None e zeraria o projetado.
            _vr = real_map.get((p.id, 'MATERIAL', mes, ano), (None, None))[0]
            _has = any(real_map.get((p.id, e, mes, ano))
                       for e in ('MATERIAL', 'FRETE', 'COLHEITA', 'ESTRADAS', 'OUTROS'))
            _vol_real = _vr if _has else None
            vol_efetivo = r['vol']
            if (mes, ano) in meses_fechados and _vol_real is not None:
                vol_efetivo = float(_vol_real)
            # Unitário NET só da parte que é preço × volume (tira o montante
            # antes de dividir, senão ele seria escalado de novo ao multiplicar
            # pelo volume efetivo) — igual a projecoes.js::_unitNetMes.
            _unit_net_mes = (((r['total_net_rs'] or 0.0) - (r['valor_mes_net'] or 0.0)) / r['vol']
                             if r['vol'] else 0.0)
            # Os campos abaixo (custos_net/custo_unit_net/total_net_rs) guardam o
            # valor de EXIBIÇÃO do relatório — NET por padrão, mas BRUTO (sem
            # desconto de alíquota) quando modo_preco='bruto'. O nome do campo
            # ficou "net" por herança histórica; o rótulo de coluna (preco_label)
            # é que reflete o modo escolhido de fato.
            if modo_preco == 'bruto':
                # r['custos_bruto_exib'] já vem de _custo_mes_pedido com o bruto
                # equivalente (net / (1 - aliquota)) nos elementos congelados ao
                # realizado — só para exibição, não é o valor bruto de fato do KOB1.
                custos_exib     = r['custos_bruto_exib']
                custo_unit_exib = r['custo_unit_bruto_exib']
                # O custo em valor cheio não passa pelo volume (ver
                # PedidoCustoMensal.valor_total) — soma por fora, senão o Excel
                # perde o mesmo dinheiro que a tela mostra.
                valores_exib    = r['valores_bruto_exib']
                valor_mes_exib  = r['valor_mes_bruto_exib']
                total_exib_rs   = vol_efetivo * r['custo_unit_bruto_exib'] + valor_mes_exib
            else:
                # r['custos_net'] já vem de _custo_mes_pedido sem desconto de alíquota
                # duplicado nos elementos congelados ao realizado (KOB1 já é NET).
                custos_exib     = r['custos_net']
                custo_unit_exib = r['custo_net']
                valores_exib    = r['valores_net']
                valor_mes_exib  = r['valor_mes_net']
                total_exib_rs   = vol_efetivo * _unit_net_mes + valor_mes_exib
            meses_data.append({
                'volume_m3':      vol_efetivo,
                'custos_net':     custos_exib,
                'custo_unit_net': custo_unit_exib,
                'valores_net':    valores_exib,
                'valor_mes':      valor_mes_exib,
                'total_net_rs':   total_exib_rs,
                'entregue_zcp015': zcp015_map.get((p.id, mes, ano), 0.0),
            })

        hierarquia[f][mc]['pedidos'].append({
            'contrato_id':         c.id,
            'numero_pedido':       p.numero_pedido or '',
            'fornecedor_nome':     c.fornecedor.nome,
            'fazenda':             c.fazenda or jur_fazenda.get(c.numero_jur or '') or '',
            'numero_jur':          c.numero_jur or '',
            'quantidade_contrato': c.quantidade_contrato or 0,
            'data_inicio':         c.data_inicio,
            'data_fim':            c.data_fim,
            # Valor Unit. Material para Valor Contrato/Saldo Contrato — bruto ou
            # NET conforme modo_preco, mesma regra usada nos custos do relatório.
            'preco_material': (c.preco_material or 0) * (1.0 if modo_preco == 'bruto' else (1 - c.aliquota_efetiva)),
            'elementos':           elems,
            'meses':               meses_data,
        })

    # Índice (em `ml`, cronológico mesmo concatenado entre safras) do mês
    # corrente (incluído no YTD — YTG é só o que ainda está estritamente no
    # futuro, nunca o mês corrente) — mesmo corte usado na tela (`_idxAtual`).
    idx_mes_atual = -1
    for i, (m, a) in enumerate(ml):
        if date(a, m, 1) <= hoje:
            idx_mes_atual = i
    idx_atual = idx_mes_atual

    # ── Helpers de YTD/YTG/FY por segmento (1 segmento = modo normal; N no
    # modo "todas") — substituem os cálculos ad-hoc de "sum(vols[:idx+1])"
    # espalhados pelo arquivo. Cada um devolve uma lista, um item por segmento.
    def _seg_sum(vals):
        """`vals`: lista paralela a `ml` (float). Soma YTD/FY por segmento;
        YTG = FY - YTD. Usado nas linhas somáveis (Volume, Total R$)."""
        out = []
        for ini, fim, ano_seg in segmentos:
            ytd = fy = 0.0
            for i in range(ini, fim + 1):
                v = vals[i] or 0.0
                fy += v
                if i <= idx_atual:
                    ytd += v
            out.append({'ano_base': ano_seg, 'ytd': ytd, 'ytg': fy - ytd, 'fy': fy})
        return out

    def _seg_pond(vals, pesos):
        """Média PONDERADA de `vals` por `pesos` (ambos paralelos a `ml`), por
        segmento e por recorte. É o que as linhas de PEDIDO usam para o custo
        por elemento e para o Total (R$/unidade) — mesma conta de
        `projecoes.js::aggElem/aggNet`. Antes era média aritmética (_seg_avg),
        e por isso as colunas YTD/YTG/FY do Excel divergiam da tela na linha do
        pedido."""
        out = []
        for ini, fim, ano_seg in segmentos:
            acc = {'ytd': [0.0, 0.0], 'ytg': [0.0, 0.0], 'fy': [0.0, 0.0]}
            for i in range(ini, fim + 1):
                v, w = vals[i], (pesos[i] or 0.0)
                if v is None or not w:
                    continue
                for k in ('fy', 'ytd' if i <= idx_atual else 'ytg'):
                    acc[k][0] += v * w
                    acc[k][1] += w
            out.append({
                'ano_base': ano_seg,
                **{k: (acc[k][0] / acc[k][1]) if acc[k][1] else None for k in ('ytd', 'ytg', 'fy')},
            })
        return out

    def _seg_calc(vols, rs, vols_eq, converte=False):
        """`vols` (nativo) / `rs` / `vols_eq` (convertido): paralelos a `ml`.

        Soma só grandezas ADITIVAS por segmento e deriva o unitário no fim:
        **Σ R$ ÷ Σ volume do nível**. `converte` diz qual volume é o
        denominador (e o exibido): o convertido nos níveis que consolidam
        materiais de unidades diferentes (grupo misto, filial, TOTAL GERAL, em
        modo eq.), o nativo nos demais.

        Não existe mais acumulador de "montante_eq" (unitário × volume
        convertido, com o fator entrando ao quadrado em material M3): o
        numerador é o dinheiro de verdade. É isso que faz `unitário × volume =
        R$` fechar em qualquer nível — mesma conta de
        `projecoes.js::_combinarSegmentos`.
        """
        out = []
        for ini, fim, ano_seg in segmentos:
            ytd_v = ytd_r = ytd_e = 0.0
            fy_v = fy_r = fy_e = 0.0
            for i in range(ini, fim + 1):
                v, r, ve = vols[i], rs[i], vols_eq[i]
                fy_v += v; fy_r += r; fy_e += ve
                if i <= idx_atual:
                    ytd_v += v; ytd_r += r; ytd_e += ve
            ytg_v, ytg_r, ytg_e = fy_v - ytd_v, fy_r - ytd_r, fy_e - ytd_e
            ytd_d, ytg_d, fy_d = ((ytd_e, ytg_e, fy_e) if converte else (ytd_v, ytg_v, fy_v))
            out.append({
                'ano_base': ano_seg,
                'ytd_vol': ytd_d, 'ytg_vol': ytg_d, 'fy_vol': fy_d,
                'ytd_rs':  ytd_r, 'ytg_rs':  ytg_r, 'fy_rs':  fy_r,
                'ytd_unit': (ytd_r / ytd_d) if ytd_d else None,
                'ytg_unit': (ytg_r / ytg_d) if ytg_d else None,
                'fy_unit':  (fy_r  / fy_d)  if fy_d  else None,
            })
        return out

    # ── Construção da planilha ─────────────────────────────────────────────────
    # SUMMARY_WIDTH = YTD+YTG+FY por segmento; +1 = espaço; +6 = Data Início/
    # Data Fim/Qtde Contrato/Qtde Entregue/Saldo/Saldo Projetado; +1 = espaço;
    # +1 = Valor Contrato; +1 = Saldo Contrato (R$)
    nc = SUMMARY_END + 10  # total de colunas
    # Colunas de espaço (em branco, sem cabeçalho/preenchimento) entre blocos
    _SPACER_COLS = {SUMMARY_END + 1, SUMMARY_END + 8}

    # Título
    if todas:
        titulo = f"Projeções de Compra  —  Todas as safras (FY {safras[0]}/{safras[0]+1} a FY {safras[-1]}/{safras[-1]+1})"
    else:
        titulo = f"Projeções de Compra  —  FY {safras[0]}/{safras[0] + 1}"
    if filial:
        titulo += f"  |  Filial {filial}"
    titulo += f"  |  Volume em {unidade_label}  |  Preço {preco_label}"
    ws.append([titulo])
    ws['A1'].font = Font(bold=True, size=13, color='1E3A8A')
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=nc)
    ws.row_dimensions[1].height = 24

    ws.append([f"Gerado em: {hoje.strftime('%d/%m/%Y')}"])
    ws['A2'].font = Font(italic=True, size=9, color='64748B')
    ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=nc)

    ws.append([])  # linha em branco

    # Cabeçalho de colunas
    cabecalho = ['Filial', 'Material', 'Fornecedor', 'Fazenda', 'JUR', 'Elemento']
    cabecalho += [f"{MESES_NOME[m]}/{str(a)[2:]}" for m, a in ml]
    for _, _, ano_seg in segmentos:
        cabecalho += [
            _label_segmento('YTD', ano_seg, n_seg),
            _label_segmento('YTG', ano_seg, n_seg),
            _label_segmento('FY',  ano_seg, n_seg),
        ]
    cabecalho += ['']
    cabecalho += [
        'Data Início', 'Data Fim',
        'Volume Contrato (un. do nível)', 'Volume Entregue (un. do nível)',
        'Saldo Volume Contrato (un. do nível)', 'Saldo á Projetar (un. do nível)', '',
    ]
    cabecalho += [f'Valor Contrato ({preco_label}) R$']
    cabecalho += [f'Saldo Contrato ({preco_label}) R$']
    ws.append(cabecalho)
    hdr_row = ws.max_row
    for col in range(1, nc + 1):
        if col in _SPACER_COLS:
            continue
        cell = ws.cell(hdr_row, col)
        cell.fill      = _HDR_FILL
        cell.font      = _HDR_FONT
        cell.alignment = _center
        cell.border    = _bord
    ws.row_dimensions[hdr_row].height = 20
    ws.freeze_panes = ws.cell(hdr_row + 1, N_FIXED + 1)

    # ── Helpers ───────────────────────────────────────────────────────────────
    def _avg(lst):
        return sum(lst) / len(lst) if lst else None

    def _fmt(r, col, val, fmt, fill=None, font=None):
        c = ws.cell(r, col, value=val)
        c.number_format = fmt
        c.alignment     = _right
        c.border        = _bord
        if fill: c.fill = fill
        if font: c.font = font

    def _write_seg_cols(r, seg_vals, fmt, fill, font, vol_key='ytd', ytg_key='ytg', fy_key='fy', round_digits=None):
        """Escreve os `SUMMARY_WIDTH` valores de resumo (YTD/YTG/FY × N
        segmentos) a partir de uma lista de dicts (uma por segmento).
        `round_digits`: mesma convenção de arredondamento já usada nos
        demais campos (3 p/ volume, 4 p/ custo unit., 2 p/ R$) — None
        preserva o valor bruto (linhas de pedido, que já eram assim)."""
        def _r(v):
            if v is None or round_digits is None:
                return v
            return round(v, round_digits)
        for si, sv in enumerate(seg_vals):
            base = N_FIXED + len(ml) + 1 + si * 3
            _fmt(r, base,     _r(sv.get(vol_key)) or None, fmt, fill=fill, font=font)
            _fmt(r, base + 1, _r(sv.get(ytg_key)) or None, fmt, fill=fill, font=font)
            _fmt(r, base + 2, _r(sv.get(fy_key))  or None, fmt, fill=fill, font=font)

    def _write_elem_rows(prefixo, elem_rs, vols, vols_eq, converte, unid_label,
                         fill, font, height, nivel):
        """
        Abertura por ELEMENTO de um nível consolidado (Subtotal Filial / TOTAL
        GERAL), duas linhas por elemento: custo unitário e R$.

        O denominador do unitário é o volume do NÍVEL — o mesmo das linhas
        "Custo Unit." e "Total" logo acima —, então os elementos somam o total
        na vertical, em qualquer recorte.

        O rótulo diz "Elemento X: Montante", e NÃO "... Total NET (R$)": terminar
        igual à linha de total do nível faria qualquer filtro da planilha por
        esse texto pegar as duas coisas somadas.

        A ordem segue ELEM_LABEL; elemento que o dicionário não conheça vai
        para o fim com a chave crua, em vez de sumir — some, e a soma deixaria
        de fechar sem ninguém perceber.

        NÃO recebe o `kw` de Qtde Ctr/Entregue/Saldo/Antecipação do nível: são
        valores do CONTRATO, não do elemento. Repeti-los aqui multiplicava cada
        um pelo número de elementos (6× no TOTAL GERAL — R$ 11,7 bi a mais numa
        coluna de R$ 2,3 bi).
        """
        if 'elementos' not in linhas or nivel not in subtotais:
            return
        ordem = list(ELEM_LABEL)
        chaves = sorted((e for e in elem_rs if any(elem_rs[e])),
                        key=lambda e: (ordem.index(e) if e in ordem else 99, e))
        vols_exib = vols_eq if converte else vols
        for elem in chaves:
            arr = elem_rs[elem]
            seg = _seg_calc(vols, arr, vols_eq, converte)
            unit = [(arr[i] / vols_exib[i]) if vols_exib[i] else None
                    for i in range(len(ml))]
            rot = ELEM_LABEL.get(elem, elem)
            _write_total_row(
                f"{prefixo}  —  Elemento {rot}: Custo Unit. {preco_label} (R$/{unid_label})",
                [round(v, 4) if v is not None else None for v in unit], seg,
                fmt=FMT_RS, fill=fill, font=font, height=height,
                seg_keys=('ytd_unit', 'ytg_unit', 'fy_unit'), round_digits=4,
            )
            _write_total_row(
                f"{prefixo}  —  Elemento {rot}: Montante {preco_label} (R$)",
                [round(v, 2) or None for v in arr], seg,
                fmt=FMT_RS, fill=fill, font=font, height=height,
                seg_keys=('ytd_rs', 'ytg_rs', 'fy_rs'), round_digits=2,
            )

    def _write_data_row(label, vals, seg_vals, forn, faz, jur, fil, mat,
                        qtde_ctr='', entregue='', saldo='', saldo_projetado='',
                        data_ini='', data_fim='',
                        valor_contrato='', saldo_contrato='',
                        fmt=FMT_VOL, fill=None, font=None, seg_keys=('ytd', 'ytg', 'fy'), round_digits=None,
                        tipo=None):
        if tipo is not None and tipo not in linhas:
            return
        ws.append([fil, mat, forn, faz, jur, label])
        r   = ws.max_row
        lf  = font or _VOL_FONT
        for col in range(1, N_FIXED + 1):
            c = ws.cell(r, col)
            c.font = lf; c.alignment = _left; c.border = _bord
            if fill: c.fill = fill
        for i, v in enumerate(vals):
            _fmt(r, N_FIXED + 1 + i, v, fmt, fill=fill, font=lf)
        _write_seg_cols(r, seg_vals, fmt, fill, lf, *seg_keys, round_digits=round_digits)

        for i, dv in enumerate((data_ini, data_fim)):
            c = ws.cell(r, SUMMARY_END + 2 + i, value=dv or None)
            c.font = lf; c.alignment = _left; c.border = _bord
            if fill: c.fill = fill
        _fmt(r, SUMMARY_END + 4, qtde_ctr or None, FMT_VOL, fill=fill, font=lf)
        _fmt(r, SUMMARY_END + 5, entregue or None, FMT_VOL, fill=fill, font=lf)
        _fmt(r, SUMMARY_END + 6, saldo    or None, FMT_VOL, fill=fill, font=lf)
        _fmt(r, SUMMARY_END + 7, saldo_projetado or None, FMT_VOL, fill=fill, font=lf)
        _fmt(r, SUMMARY_END + 9, valor_contrato or None, FMT_RS, fill=fill, font=lf)
        _fmt(r, SUMMARY_END + 10, saldo_contrato or None, FMT_RS, fill=fill, font=lf)

    def _write_total_row(label, vals, seg_vals, fmt, fill, font, height=16,
                          qtde_ctr='', entregue='', saldo='', saldo_projetado='',
                          data_ini='', data_fim='',
                          valor_contrato='', saldo_contrato='',
                          seg_keys=('ytd', 'ytg', 'fy'), round_digits=None,
                          tipo=None, nivel=None):
        """Linha de subtotal/total — colunas fixas mescladas. `tipo`/`nivel`
        decidem se ela sai, conforme as escolhas da exportação."""
        if tipo is not None and tipo not in linhas:
            return
        if nivel is not None and nivel not in subtotais:
            return
        ws.append([label] + [''] * (N_FIXED - 1))
        r = ws.max_row
        ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=N_FIXED)
        for col in range(1, N_FIXED + 1):
            c = ws.cell(r, col)
            c.fill = fill; c.font = font; c.border = _bord
        ws.cell(r, 1).alignment = _left
        for i, v in enumerate(vals):
            _fmt(r, N_FIXED + 1 + i, v or None, fmt, fill=fill, font=font)
        _write_seg_cols(r, seg_vals, fmt, fill, font, *seg_keys, round_digits=round_digits)

        for i, dv in enumerate((data_ini, data_fim)):
            c = ws.cell(r, SUMMARY_END + 2 + i, value=dv or None)
            c.font = font; c.alignment = _left; c.border = _bord
            if fill: c.fill = fill
        _fmt(r, SUMMARY_END + 4, qtde_ctr or None, FMT_VOL, fill=fill, font=font)
        _fmt(r, SUMMARY_END + 5, entregue or None, FMT_VOL, fill=fill, font=font)
        _fmt(r, SUMMARY_END + 6, saldo    or None, FMT_VOL, fill=fill, font=font)
        _fmt(r, SUMMARY_END + 7, saldo_projetado or None, FMT_VOL, fill=fill, font=font)
        _fmt(r, SUMMARY_END + 9, valor_contrato or None, FMT_RS, fill=fill, font=font)
        _fmt(r, SUMMARY_END + 10, saldo_contrato or None, FMT_RS, fill=fill, font=font)

        ws.row_dimensions[r].height = height

    # ── Dados ─────────────────────────────────────────────────────────────────
    # Volume nativo e convertido andam em paralelo em todos os níveis: o nativo
    # é o que a linha de material mostra, o convertido é o denominador dos
    # consolidados (ver _seg_calc). O R$ nunca converte.
    grand_vols = [0.0] * len(ml)
    grand_vols_eq = [0.0] * len(ml)
    grand_rs   = [0.0] * len(ml)
    # R$ por ELEMENTO, por mês — alimenta a abertura do TOTAL GERAL. Chave
    # criada sob demanda, porque o conjunto de elementos varia por contrato.
    grand_elem_rs = {}
    grand_saldo_mensal = [0.0] * len(ml)
    grand_saldo_mensal_eq = [0.0] * len(ml)
    grand_entregue_zcp015 = [0.0] * len(ml)
    grand_entregue_zcp015_eq = [0.0] * len(ml)
    grand_total_cadencia = 0.0  # total "real" da Saldo, sem o corte do período exibido
    grand_total_cadencia_eq = 0.0
    grand_unidades = set()
    # Qtde Ctr/Entregue/Datas por contrato são cross-filial por natureza — um
    # mesmo contrato com pedidos em 2+ filiais não pode ser contado 2x no Total
    # Geral, por isso guardamos uma única entrada por contrato_id aqui.
    contratos_globais = {}

    for fil_key in sorted(hierarquia.keys()):
        # Faixa de filial
        ws.append([f"  Filial {fil_key}"])
        r = ws.max_row
        ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=nc)
        c = ws.cell(r, 1)
        c.fill = _FIL_FILL; c.font = _FIL_FONT
        c.alignment = _left; c.border = _bord
        ws.row_dimensions[r].height = 18

        fil_vols = [0.0] * len(ml)
        fil_vols_eq = [0.0] * len(ml)
        fil_rs   = [0.0] * len(ml)
        fil_elem_rs = {}
        fil_saldo_mensal = [0.0] * len(ml)
        fil_saldo_mensal_eq = [0.0] * len(ml)
        fil_entregue_zcp015 = [0.0] * len(ml)
        fil_entregue_zcp015_eq = [0.0] * len(ml)
        fil_total_cadencia = fil_total_cadencia_eq = 0.0
        fil_saldo_sum = fil_saldo_projetado_sum = 0.0
        fil_saldo_sum_eq = fil_saldo_projetado_sum_eq = 0.0
        fil_qtde_ctr = fil_entregue = 0.0
        fil_qtde_ctr_eq = fil_entregue_eq = 0.0
        # Unidades nativas presentes — decidem o rótulo quando o nível NÃO
        # converte: com uma só unidade o rótulo é ela; com várias, a soma
        # mistura grandezas e o rótulo diz isso.
        fil_unidades = set()
        fil_data_ini = fil_data_fim = None
        fil_valor_contrato = fil_saldo_contrato = fil_qtde_projecao = 0.0

        mats_ordenados = sorted(
            hierarquia[fil_key].items(),
            key=lambda kv: (grupo_map.get(kv[0], 'Sem Grupo'), kv[0]),
        )
        for grupo_nome, mats_do_grupo in groupby(
            mats_ordenados, key=lambda kv: grupo_map.get(kv[0], 'Sem Grupo')
        ):
            grupo_colapsado = f"{fil_key}::grp::{grupo_nome}" in colapsados
            # Em "Eq. Eucalipto" todo nível converte (ver o bloco de conversão
            # de projecoes.js); o rótulo nativo serve ao outro modo.
            grp_converte = (modo_vol == 'eq')
            grp_label = 'm³ eq.' if grp_converte else rotulo_grupo.get(grupo_nome, 'm³')
            grp_vols = [0.0] * len(ml)
            grp_vols_eq = [0.0] * len(ml)
            grp_rs   = [0.0] * len(ml)
            grp_saldo_mensal = [0.0] * len(ml)
            grp_saldo_mensal_eq = [0.0] * len(ml)
            grp_entregue_zcp015 = [0.0] * len(ml)
            grp_entregue_zcp015_eq = [0.0] * len(ml)
            grp_total_cadencia = grp_total_cadencia_eq = 0.0
            grp_saldo_sum = grp_saldo_projetado_sum = 0.0
            grp_saldo_sum_eq = grp_saldo_projetado_sum_eq = 0.0
            grp_qtde_ctr = grp_entregue = 0.0
            grp_qtde_ctr_eq = grp_entregue_eq = 0.0
            grp_data_ini = grp_data_fim = None
            grp_valor_contrato = grp_saldo_contrato = grp_qtde_projecao = 0.0

            for mat_cod, mat in mats_do_grupo:
                material_colapsado = f"{fil_key}-{mat_cod}" in colapsados
                mat_desc = mat['descricao']
                # Em "Eq. Eucalipto" a linha de pedido e a de material também
                # exibem em m³ eq.: o volume MULTIPLICA pelo fator e o preço
                # DIVIDE ("m³ eq. por unidade bruta"), o que preserva
                # `preço × volume = R$` e faz o número da linha ser o mesmo
                # `R$ ÷ volume_eq` que soma no consolidado. `_veq` é o volume
                # convertido puro, que os níveis de cima usam como denominador
                # nos dois modos (ver o bloco de conversão de projecoes.js).
                fator_raw = fat_map.get(mat_cod, 1.0) or 1.0
                mat_converte = (modo_vol == 'eq')
                mat_label = ('m³ eq.' if mat_converte
                             else UNIDADE_LABEL.get(unid_map.get(mat_cod), 'm³'))
                fil_unidades.add(unid_map.get(mat_cod))
                grand_unidades.add(unid_map.get(mat_cod))
                _fexib = fator_raw if mat_converte else 1.0
                _vexib = lambda v: (v or 0.0) * _fexib
                _cexib = lambda v: (v or 0.0) / _fexib
                _veq   = lambda v: (v or 0.0) * fator_raw

                mat_vols = [0.0] * len(ml)
                mat_vols_eq = [0.0] * len(ml)
                mat_rs   = [0.0] * len(ml)
                mat_saldo_mensal = [0.0] * len(ml)
                mat_saldo_mensal_eq = [0.0] * len(ml)
                mat_entregue_zcp015 = [0.0] * len(ml)
                mat_entregue_zcp015_eq = [0.0] * len(ml)
                mat_total_cadencia = mat_total_cadencia_eq = 0.0
                mat_qtde_ctr = mat_entregue = 0.0
                mat_qtde_ctr_eq = mat_entregue_eq = 0.0
                mat_data_ini = mat_data_fim = None
                mat_valor_contrato = mat_saldo_contrato = 0.0
                mat_qtde_projecao = 0.0
                # Saldo/Saldo Projetado somados JÁ zerados por contrato (nunca
                # "soma bruta e zera só no final") — contrato com entregue >
                # qtde_ctr não pode abater o saldo de outro contrato diferente.
                mat_saldo_sum = mat_saldo_projetado_sum = 0.0
                mat_saldo_sum_eq = mat_saldo_projetado_sum_eq = 0.0

                # Nº de PedidoFilho deste contrato NESTE bucket (filial/material) —
                # para dividir o Saldo do contrato igualmente entre seus pedidos
                # filhos (linha "Saldo"), mesma regra de distribuir_saldo_projetado.
                _contagem_contrato_bucket = {}
                for _p in mat['pedidos']:
                    _contagem_contrato_bucket[_p['contrato_id']] = _contagem_contrato_bucket.get(_p['contrato_id'], 0) + 1

                for ped in _consolidar_por_contrato(mat['pedidos']):
                    forn = ped['fornecedor_nome']
                    faz  = ped['fazenda']
                    jur  = ped['numero_jur']
                    md   = ped['meses']

                    # Entregue (ZCP015) somado de todos os pedidos filhos do contrato,
                    # em todas as filiais; Saldo = Qtde Contrato - Entregue.
                    qtde_ctr = ped['quantidade_contrato'] or 0
                    entregue = entregue_map.get(ped['contrato_id'], 0) or 0
                    saldo    = max(0, qtde_ctr - entregue)
                    # Saldo Projetado = Saldo já descontando o que está projetado
                    # (qualquer mês futuro, em qualquer safra) na grade, contrato inteiro.
                    qtde_projecao = projecao_futura_map.get(ped['contrato_id'], 0) or 0
                    saldo_projetado = max(0, saldo - qtde_projecao)
                    data_ini = ped['data_inicio'].strftime('%d/%m/%Y') if ped['data_inicio'] else ''
                    data_fim = ped['data_fim'].strftime('%d/%m/%Y')   if ped['data_fim']    else ''
                    preco_mat = ped['preco_material'] or 0
                    valor_contrato           = qtde_ctr * preco_mat
                    valor_contrato_realizado = entregue * preco_mat
                    saldo_contrato           = max(0, valor_contrato - valor_contrato_realizado)

                    # Qtde Ctr/Entregue/Saldo/Saldo Projetado são VOLUMES e seguem
                    # a linha de Volume do nível: nativos aqui (pedido/material) e
                    # convertidos nos consolidados, por isso as duas versões.
                    # valor_contrato/saldo_contrato continuam em R$ (invariante à
                    # unidade), já calculados acima a partir da base bruta.
                    qtde_ctr_exib        = _vexib(qtde_ctr)
                    entregue_exib        = _vexib(entregue)
                    saldo_exib           = _vexib(saldo)
                    saldo_projetado_exib = _vexib(saldo_projetado)

                    mat_qtde_ctr += qtde_ctr_exib
                    mat_entregue += entregue_exib
                    mat_qtde_ctr_eq += _veq(qtde_ctr)
                    mat_entregue_eq += _veq(entregue)
                    mat_saldo_sum_eq += _veq(saldo)
                    mat_saldo_projetado_sum_eq += _veq(saldo_projetado)
                    if ped['data_inicio'] and (mat_data_ini is None or ped['data_inicio'] < mat_data_ini):
                        mat_data_ini = ped['data_inicio']
                    if ped['data_fim'] and (mat_data_fim is None or ped['data_fim'] > mat_data_fim):
                        mat_data_fim = ped['data_fim']
                    mat_valor_contrato += valor_contrato
                    mat_saldo_contrato += saldo_contrato
                    mat_qtde_projecao += qtde_projecao
                    mat_saldo_sum += saldo_exib
                    mat_saldo_projetado_sum += saldo_projetado_exib

                    # Linha "Saldo": divide o saldo do contrato igualmente entre
                    # seus pedidos filhos na grade (todas as filiais), aplica a
                    # cadência teórica constante e escala pelo fator de exibição.
                    n_pedidos_linha = _contagem_contrato_bucket.get(ped['contrato_id'], 1)
                    n_pedidos_contrato = _pedidos_por_contrato_grade.get(ped['contrato_id']) or n_pedidos_linha
                    saldo_linha = saldo * n_pedidos_linha / n_pedidos_contrato
                    _saldo_bruto_mensal = _saldo_mensal(saldo_linha, ped['data_inicio'], ped['data_fim'], ml, hoje)
                    valores_saldo = [_vexib(v) for v in _saldo_bruto_mensal]
                    valores_saldo_eq = [_veq(v) for v in _saldo_bruto_mensal]
                    # Total "real" (sem o corte do período de 3 safras exibido) —
                    # diferente de somar valores_saldo, que fica truncado quando a
                    # vigência do contrato passa do último mês exibido.
                    total_cadencia_ped = _vexib(saldo_linha)
                    total_cadencia_ped_eq = _veq(saldo_linha)
                    mat_total_cadencia += total_cadencia_ped
                    fil_total_cadencia += total_cadencia_ped
                    grand_total_cadencia += total_cadencia_ped
                    mat_total_cadencia_eq += total_cadencia_ped_eq
                    fil_total_cadencia_eq += total_cadencia_ped_eq
                    grand_total_cadencia_eq += total_cadencia_ped_eq
                    for i in range(len(ml)):
                        mat_saldo_mensal[i] += valores_saldo[i]
                        fil_saldo_mensal[i] += valores_saldo[i]
                        grand_saldo_mensal[i] += valores_saldo[i]
                        mat_saldo_mensal_eq[i] += valores_saldo_eq[i]
                        fil_saldo_mensal_eq[i] += valores_saldo_eq[i]
                        grand_saldo_mensal_eq[i] += valores_saldo_eq[i]

                    contratos_globais.setdefault(ped['contrato_id'], {
                        'qtde_ctr': qtde_ctr_exib, 'entregue': entregue_exib,
                        'data_ini': ped['data_inicio'], 'data_fim': ped['data_fim'],
                        'valor_contrato': valor_contrato, 'saldo_contrato': saldo_contrato,
                        'qtde_projecao': qtde_projecao,
                        'saldo': saldo_exib, 'saldo_projetado': saldo_projetado_exib,
                        # Versões em m³ eq. — o TOTAL GERAL consolida materiais
                        # de unidades diferentes e usa estas em modo eq.
                        'qtde_ctr_eq': _veq(qtde_ctr), 'entregue_eq': _veq(entregue),
                        'saldo_eq': _veq(saldo), 'saldo_projetado_eq': _veq(saldo_projetado),
                    })

                    kw = dict(
                        forn=forn, faz=faz, jur=jur, fil=fil_key, mat=mat_desc,
                        qtde_ctr=qtde_ctr_exib or '', entregue=round(entregue_exib, 3) or '',
                        saldo=round(saldo_exib, 3) if qtde_ctr_exib else '',
                        saldo_projetado=round(saldo_projetado_exib, 3) if qtde_ctr_exib else '',
                        data_ini=data_ini, data_fim=data_fim,
                        valor_contrato=round(valor_contrato, 2) or '',
                        saldo_contrato=round(saldo_contrato, 2) if valor_contrato else '',
                    )

                    # Acumular totais. O R$ (`total_net_rs`, que já inclui o custo
                    # do mês em valor cheio) é o numerador de todos os níveis e
                    # nunca converte; o volume vai em duas versões — nativa, para
                    # a linha do material, e convertida, para os consolidados.
                    for i, md_item in enumerate(md):
                        vol = _vexib(md_item['volume_m3'])
                        vol_eq = _veq(md_item['volume_m3'])
                        rs  = md_item['total_net_rs'] or 0.0
                        ent_zcp015 = _vexib(md_item.get('entregue_zcp015', 0.0))
                        ent_zcp015_eq = _veq(md_item.get('entregue_zcp015', 0.0))
                        fil_vols[i]   += vol
                        fil_vols_eq[i] += vol_eq
                        fil_rs[i]     += rs
                        fil_entregue_zcp015[i] += ent_zcp015
                        fil_entregue_zcp015_eq[i] += ent_zcp015_eq
                        grand_vols[i] += vol
                        grand_vols_eq[i] += vol_eq
                        grand_rs[i]   += rs
                        # Abertura por elemento do MESMO `rs`: unitário × volume
                        # mais o custo do mês em valor cheio, que não passa pelo
                        # volume. Somados, reproduzem `total_net_rs` — é o que
                        # faz as linhas de elemento fecharem com a linha Total.
                        _vol_el = md_item['volume_m3'] or 0.0
                        for _el, _un in (md_item.get('custos_net') or {}).items():
                            _parc = (_un or 0.0) * _vol_el
                            if _parc:
                                fil_elem_rs.setdefault(_el, [0.0] * len(ml))[i] += _parc
                                grand_elem_rs.setdefault(_el, [0.0] * len(ml))[i] += _parc
                        for _el, _mt in (md_item.get('valores_net') or {}).items():
                            if _mt:
                                fil_elem_rs.setdefault(_el, [0.0] * len(ml))[i] += _mt
                                grand_elem_rs.setdefault(_el, [0.0] * len(ml))[i] += _mt
                        grand_entregue_zcp015[i] += ent_zcp015
                        grand_entregue_zcp015_eq[i] += ent_zcp015_eq
                        mat_vols[i]   += vol
                        mat_vols_eq[i] += vol_eq
                        mat_rs[i]     += rs
                        mat_entregue_zcp015[i] += ent_zcp015
                        mat_entregue_zcp015_eq[i] += ent_zcp015_eq

                    # Linhas de detalhe do pedido — omitidas se o material (ou o
                    # grupo inteiro) estiver colapsado na grade; o acúmulo acima
                    # (mat_*/fil_*/grand_*/contratos_globais) já rodou de qualquer
                    # forma, então os subtotais continuam corretos.
                    if not (grupo_colapsado or material_colapsado):
                        # Saldo (evolução) — reta de referência teórica, não desconta
                        # o que está digitado em Volume.
                        _write_data_row(
                            f'Saldo ({mat_label}) — Total: {_fmt_pt(total_cadencia_ped)}', [v or None for v in valores_saldo],
                            _calc_segmentos_saldo(valores_saldo, segmentos, idx_atual),
                            tipo='saldo', fmt=FMT_VOL, round_digits=3, **kw,
                        )

                        # Volume
                        vols = [_vexib(m['volume_m3']) or None for m in md]
                        vol_por_mes = [_vexib(m['volume_m3']) for m in md]
                        _write_data_row(
                            f'Volume KOB1 | Projeção ({mat_label})', vols,
                            _seg_sum(vol_por_mes),
                            tipo='volume', fmt=FMT_VOL, **kw,
                        )

                        # Entregue (ZCP015) — volume efetivamente recebido (romaneio de
                        # entrada) por mês, específico deste destino/pedido — distinto
                        # de "entregue" (kw), que é o total do contrato em todas as
                        # filiais e todo o histórico.
                        ent_zcp015_por_mes = [_vexib(m.get('entregue_zcp015', 0.0)) for m in md]
                        _write_data_row(
                            f'Entregue ZCP015 ({mat_label})',
                            [v or None for v in ent_zcp015_por_mes],
                            _seg_sum(ent_zcp015_por_mes),
                            tipo='entregue', fmt=FMT_VOL, **kw,
                        )

                        # Custo por elemento (R$/unidade) — bruto ou NET conforme modo_preco
                        for elem in ped['elementos']:
                            label = f"{ELEM_LABEL.get(elem, elem)} {preco_label} (R$/{mat_label})"
                            vals  = [_cexib(m['custos_net'].get(elem)) if m['volume_m3'] else None for m in md]
                            elem_por_mes = [_cexib(m['custos_net'].get(elem, 0)) if m['volume_m3'] else None for m in md]
                            _write_data_row(label, vals, _seg_pond(elem_por_mes, vol_por_mes),
                                            tipo='elementos', fmt=FMT_RS, **kw)

                        # Custo em valor cheio (R$) — só aparece quando o
                        # pedido tem algum, para não poluir os demais.
                        if any(m.get('valor_mes') for m in md):
                            for elem in sorted({e for m in md
                                                for e in (m.get('valores_net') or {})}):
                                vals_el = [round(v, 2) or None if (v := (m.get('valores_net') or {})
                                                                   .get(elem, 0.0)) else None
                                           for m in md]
                                por_mes = [(m.get('valores_net') or {}).get(elem, 0.0) for m in md]
                                _write_data_row(
                                    f"{ELEM_LABEL.get(elem, elem)} {preco_label} (R$ valor)",
                                    vals_el, _seg_sum(por_mes), round_digits=2,
                                    tipo='elementos', fmt=FMT_RS, **kw,
                                )

                        # Total (R$/unidade) — destacado
                        net_u  = [round(_cexib(m['custo_unit_net']), 4) if m['volume_m3'] else None for m in md]
                        unit_por_mes = [_cexib(m['custo_unit_net']) if m['volume_m3'] else None for m in md]
                        _write_data_row(
                            f'Total {preco_label} (R$/{mat_label})', net_u, _seg_pond(unit_por_mes, vol_por_mes),
                            tipo='custo_unit', fmt=FMT_RS, fill=_NET_FILL, font=_NET_FONT, **kw,
                        )

                        # Total (R$) — destacado (invariante à unidade).
                        # Antes só escrevia o mês com volume; mês de custo em
                        # valor cheio (colheita sem entrega, frete de acerto,
                        # estorno) tem R$ e volume zero, e ficava de fora — o
                        # Excel somava menos que Gestão de Custos.
                        _tem_rs = [bool(m['volume_m3']) or bool(m.get('valor_mes')) for m in md]
                        net_rs = [round(m['total_net_rs'], 2) if t else None
                                  for m, t in zip(md, _tem_rs)]
                        rs_por_mes = [(m['total_net_rs'] if t else 0.0)
                                      for m, t in zip(md, _tem_rs)]
                        _write_data_row(
                            f'Total {preco_label} (R$)', net_rs,
                            _seg_sum(rs_por_mes), round_digits=2,
                            tipo='total_rs', fmt=FMT_RS, fill=_NET_FILL, font=_NET_FONT, **kw,
                        )

                # ── Subtotal do material ────────────────────────────────────────
                # O que a LINHA exibe segue o modo; o que sobe para o grupo
                # continua sendo o R$ e os volumes crus (mat_rs / mat_vols /
                # mat_vols_eq), então converter a linha não move o consolidado.
                mat_vols_exib = mat_vols_eq if mat_converte else mat_vols
                mat_saldo_mensal_exib = mat_saldo_mensal_eq if mat_converte else mat_saldo_mensal
                mat_entregue_zcp015_exib = (mat_entregue_zcp015_eq if mat_converte
                                            else mat_entregue_zcp015)
                mat_total_cadencia_exib = (mat_total_cadencia_eq if mat_converte
                                           else mat_total_cadencia)
                mat_qtde_ctr_exib = mat_qtde_ctr_eq if mat_converte else mat_qtde_ctr
                mat_entregue_exib = mat_entregue_eq if mat_converte else mat_entregue
                mat_seg_saldo = _calc_segmentos_saldo(mat_saldo_mensal_exib, segmentos, idx_atual)
                mat_seg = _seg_calc(mat_vols, mat_rs, mat_vols_eq, mat_converte)
                mat_unit    = [(mat_rs[i] / mat_vols_exib[i]) if mat_vols_exib[i] else None for i in range(len(ml))]
                mat_saldo   = mat_saldo_sum_eq if mat_converte else mat_saldo_sum
                mat_saldo_projetado = (mat_saldo_projetado_sum_eq if mat_converte
                                       else mat_saldo_projetado_sum)
                kw_mat = dict(
                    qtde_ctr=round(mat_qtde_ctr_exib, 3) or '',
                    entregue=round(mat_entregue_exib, 3) or '',
                    saldo=round(mat_saldo, 3) if mat_qtde_ctr else '',
                    saldo_projetado=round(mat_saldo_projetado, 3) if mat_qtde_ctr else '',
                    data_ini=mat_data_ini.strftime('%d/%m/%Y') if mat_data_ini else '',
                    data_fim=mat_data_fim.strftime('%d/%m/%Y') if mat_data_fim else '',
                    valor_contrato=round(mat_valor_contrato, 2) or '',
                    saldo_contrato=round(mat_saldo_contrato, 2) if mat_valor_contrato else '',
                )

                # Subtotal do material — omitido se o GRUPO inteiro estiver
                # colapsado na grade (replica o `if (!grupoAberto) return;`
                # do frontend, que também esconde os subtotais dos materiais).
                if not grupo_colapsado:
                    _write_total_row(
                        f"    Subtotal {mat_desc}  —  Saldo ({mat_label}) — Total: {_fmt_pt(mat_total_cadencia_exib)}",
                        [v or None for v in mat_saldo_mensal_exib], mat_seg_saldo,
                        tipo='saldo', nivel='material', fmt=FMT_VOL, fill=_MAT_FILL, font=_MAT_FONT, round_digits=3, **kw_mat,
                    )
                    _write_total_row(
                        f"    Subtotal {mat_desc}  —  Volume KOB1 | Projeção ({mat_label})",
                        [v or None for v in mat_vols_exib], mat_seg,
                        tipo='volume', nivel='material', fmt=FMT_VOL, fill=_MAT_FILL, font=_MAT_FONT, seg_keys=('ytd_vol', 'ytg_vol', 'fy_vol'), round_digits=3, **kw_mat,
                    )
                    _write_total_row(
                        f"    Subtotal {mat_desc}  —  Entregue ZCP015 ({mat_label})",
                        [v or None for v in mat_entregue_zcp015_exib], _seg_sum(mat_entregue_zcp015_exib),
                        tipo='entregue', nivel='material', fmt=FMT_VOL, fill=_MAT_FILL, font=_MAT_FONT, round_digits=3, **kw_mat,
                    )
                    _write_total_row(
                        f"    Subtotal {mat_desc}  —  Custo Unit. {preco_label} (R$/{mat_label})",
                        [round(v, 4) if v is not None else None for v in mat_unit], mat_seg,
                        tipo='custo_unit', nivel='material', fmt=FMT_RS, fill=_MAT_FILL, font=_MAT_FONT, seg_keys=('ytd_unit', 'ytg_unit', 'fy_unit'), round_digits=4, **kw_mat,
                    )
                    _write_total_row(
                        f"    Subtotal {mat_desc}  —  Total {preco_label} (R$)",
                        [round(v, 2) or None for v in mat_rs], mat_seg,
                        tipo='total_rs', nivel='material', fmt=FMT_RS, fill=_MAT_FILL, font=_MAT_FONT, seg_keys=('ytd_rs', 'ytg_rs', 'fy_rs'), round_digits=2, **kw_mat,
                    )

                grp_vols = [gv + mv for gv, mv in zip(grp_vols, mat_vols)]
                grp_rs   = [gr + mr for gr, mr in zip(grp_rs, mat_rs)]
                grp_vols_eq = [ge + me for ge, me in zip(grp_vols_eq, mat_vols_eq)]
                grp_saldo_mensal = [gs + ms for gs, ms in zip(grp_saldo_mensal, mat_saldo_mensal)]
                grp_saldo_mensal_eq = [gs + ms for gs, ms in zip(grp_saldo_mensal_eq, mat_saldo_mensal_eq)]
                grp_entregue_zcp015 = [ge + me for ge, me in zip(grp_entregue_zcp015, mat_entregue_zcp015)]
                grp_entregue_zcp015_eq = [ge + me for ge, me in zip(grp_entregue_zcp015_eq, mat_entregue_zcp015_eq)]
                grp_total_cadencia += mat_total_cadencia
                grp_total_cadencia_eq += mat_total_cadencia_eq
                grp_saldo_sum += mat_saldo_sum
                grp_saldo_sum_eq += mat_saldo_sum_eq
                grp_saldo_projetado_sum += mat_saldo_projetado_sum
                grp_saldo_projetado_sum_eq += mat_saldo_projetado_sum_eq
                grp_qtde_ctr += mat_qtde_ctr
                grp_entregue += mat_entregue
                grp_qtde_ctr_eq += mat_qtde_ctr_eq
                grp_entregue_eq += mat_entregue_eq
                if mat_data_ini and (grp_data_ini is None or mat_data_ini < grp_data_ini):
                    grp_data_ini = mat_data_ini
                if mat_data_fim and (grp_data_fim is None or mat_data_fim > grp_data_fim):
                    grp_data_fim = mat_data_fim
                grp_valor_contrato += mat_valor_contrato
                grp_saldo_contrato += mat_saldo_contrato
                grp_qtde_projecao += mat_qtde_projecao

            # ── Subtotal do grupo de material ────────────────────────────────
            grp_seg_saldo = _calc_segmentos_saldo(
                grp_saldo_mensal_eq if grp_converte else grp_saldo_mensal, segmentos, idx_atual)
            # Em "Eq. Eucalipto" o grupo converte (denominador em m³ eq.) e
            # bate com as linhas de material, que também convertem.
            grp_seg = _seg_calc(grp_vols, grp_rs, grp_vols_eq, grp_converte)
            grp_vols_exib = grp_vols_eq if grp_converte else grp_vols
            grp_unit    = [(grp_rs[i] / grp_vols_exib[i]) if grp_vols_exib[i] else None for i in range(len(ml))]
            grp_saldo_mensal_exib = grp_saldo_mensal_eq if grp_converte else grp_saldo_mensal
            grp_entregue_zcp015_exib = grp_entregue_zcp015_eq if grp_converte else grp_entregue_zcp015
            grp_total_cadencia_exib = grp_total_cadencia_eq if grp_converte else grp_total_cadencia
            grp_qtde_ctr_exib = grp_qtde_ctr_eq if grp_converte else grp_qtde_ctr
            grp_entregue_exib = grp_entregue_eq if grp_converte else grp_entregue
            grp_saldo   = grp_saldo_sum_eq if grp_converte else grp_saldo_sum
            grp_saldo_projetado = grp_saldo_projetado_sum_eq if grp_converte else grp_saldo_projetado_sum
            kw_grp = dict(
                qtde_ctr=round(grp_qtde_ctr_exib, 3) or '', entregue=round(grp_entregue_exib, 3) or '',
                saldo=round(grp_saldo, 3) if grp_qtde_ctr_exib else '',
                saldo_projetado=round(grp_saldo_projetado, 3) if grp_qtde_ctr_exib else '',
                data_ini=grp_data_ini.strftime('%d/%m/%Y') if grp_data_ini else '',
                data_fim=grp_data_fim.strftime('%d/%m/%Y') if grp_data_fim else '',
                valor_contrato=round(grp_valor_contrato, 2) or '',
                saldo_contrato=round(grp_saldo_contrato, 2) if grp_valor_contrato else '',
            )

            _write_total_row(
                f"  Subtotal Grupo {grupo_nome}  —  Saldo ({grp_label}) — Total: {_fmt_pt(grp_total_cadencia_exib)}",
                [v or None for v in grp_saldo_mensal_exib], grp_seg_saldo,
                tipo='saldo', nivel='grupo', fmt=FMT_VOL, fill=_GRP_FILL, font=_GRP_FONT, round_digits=3, **kw_grp,
            )
            _write_total_row(
                f"  Subtotal Grupo {grupo_nome}  —  Volume KOB1 | Projeção ({grp_label})",
                [v or None for v in grp_vols_exib], grp_seg,
                tipo='volume', nivel='grupo', fmt=FMT_VOL, fill=_GRP_FILL, font=_GRP_FONT, seg_keys=('ytd_vol', 'ytg_vol', 'fy_vol'), round_digits=3, **kw_grp,
            )
            _write_total_row(
                f"  Subtotal Grupo {grupo_nome}  —  Entregue ZCP015 ({grp_label})",
                [v or None for v in grp_entregue_zcp015_exib], _seg_sum(grp_entregue_zcp015_exib),
                tipo='entregue', nivel='grupo', fmt=FMT_VOL, fill=_GRP_FILL, font=_GRP_FONT, round_digits=3, **kw_grp,
            )
            _write_total_row(
                f"  Subtotal Grupo {grupo_nome}  —  Custo Unit. {preco_label} (R$/{grp_label})",
                [round(v, 4) if v is not None else None for v in grp_unit], grp_seg,
                tipo='custo_unit', nivel='grupo', fmt=FMT_RS, fill=_GRP_FILL, font=_GRP_FONT, seg_keys=('ytd_unit', 'ytg_unit', 'fy_unit'), round_digits=4, **kw_grp,
            )
            _write_total_row(
                f"  Subtotal Grupo {grupo_nome}  —  Total {preco_label} (R$)",
                [round(v, 2) or None for v in grp_rs], grp_seg,
                tipo='total_rs', nivel='grupo', fmt=FMT_RS, fill=_GRP_FILL, font=_GRP_FONT, seg_keys=('ytd_rs', 'ytg_rs', 'fy_rs'), round_digits=2, **kw_grp,
            )

            fil_total_cadencia += grp_total_cadencia
            fil_saldo_sum += grp_saldo_sum
            fil_saldo_projetado_sum += grp_saldo_projetado_sum
            fil_qtde_ctr += grp_qtde_ctr
            fil_entregue += grp_entregue
            if grp_data_ini and (fil_data_ini is None or grp_data_ini < fil_data_ini):
                fil_data_ini = grp_data_ini
            if grp_data_fim and (fil_data_fim is None or grp_data_fim > fil_data_fim):
                fil_data_fim = grp_data_fim
            fil_valor_contrato += grp_valor_contrato
            fil_saldo_contrato += grp_saldo_contrato
            fil_qtde_projecao += grp_qtde_projecao
            # Filial e TOTAL GERAL consolidam materiais de unidades diferentes
            # por definição: sempre convertem em modo eq. Recebem as duas
            # versões independente do que o grupo exibiu.
            fil_saldo_mensal_eq = [f + g for f, g in zip(fil_saldo_mensal_eq, grp_saldo_mensal_eq)]
            fil_total_cadencia_eq += grp_total_cadencia_eq
            fil_saldo_sum_eq += grp_saldo_sum_eq
            fil_saldo_projetado_sum_eq += grp_saldo_projetado_sum_eq
            fil_qtde_ctr_eq += grp_qtde_ctr_eq
            fil_entregue_eq += grp_entregue_eq

        # ── Subtotais da filial ────────────────────────────────────────────────
        fil_converte = (modo_vol == 'eq')
        fil_label = ('m³ eq.' if fil_converte
                     else (UNIDADE_LABEL.get(next(iter(fil_unidades)), 'm³')
                           if len(fil_unidades) == 1 else 'un. bruta'))
        fil_vols_exib = fil_vols_eq if fil_converte else fil_vols
        fil_saldo_mensal_exib = fil_saldo_mensal_eq if fil_converte else fil_saldo_mensal
        fil_entregue_zcp015_exib = fil_entregue_zcp015_eq if fil_converte else fil_entregue_zcp015
        fil_total_cadencia_exib = fil_total_cadencia_eq if fil_converte else fil_total_cadencia
        fil_qtde_ctr_exib = fil_qtde_ctr_eq if fil_converte else fil_qtde_ctr
        fil_entregue_exib = fil_entregue_eq if fil_converte else fil_entregue
        fil_seg_saldo = _calc_segmentos_saldo(fil_saldo_mensal_exib, segmentos, idx_atual)
        fil_seg = _seg_calc(fil_vols, fil_rs, fil_vols_eq, fil_converte)
        fil_unit    = [(fil_rs[i] / fil_vols_exib[i]) if fil_vols_exib[i] else None for i in range(len(ml))]
        fil_saldo   = fil_saldo_sum_eq if fil_converte else fil_saldo_sum
        fil_saldo_projetado = fil_saldo_projetado_sum_eq if fil_converte else fil_saldo_projetado_sum
        kw_fil = dict(
            qtde_ctr=round(fil_qtde_ctr_exib, 3) or '', entregue=round(fil_entregue_exib, 3) or '',
            saldo=round(fil_saldo, 3) if fil_qtde_ctr_exib else '',
            saldo_projetado=round(fil_saldo_projetado, 3) if fil_qtde_ctr_exib else '',
            data_ini=fil_data_ini.strftime('%d/%m/%Y') if fil_data_ini else '',
            data_fim=fil_data_fim.strftime('%d/%m/%Y') if fil_data_fim else '',
            valor_contrato=round(fil_valor_contrato, 2) or '',
            saldo_contrato=round(fil_saldo_contrato, 2) if fil_valor_contrato else '',
        )

        _write_total_row(
            f"  Subtotal Filial {fil_key}  —  Saldo ({fil_label}) — Total: {_fmt_pt(fil_total_cadencia_exib)}",
            [v or None for v in fil_saldo_mensal_exib], fil_seg_saldo,
            tipo='saldo', nivel='filial', fmt=FMT_VOL, fill=_SUB_FILL, font=_SUB_FONT, round_digits=3, **kw_fil,
        )
        _write_total_row(
            f"  Subtotal Filial {fil_key}  —  Volume KOB1 | Projeção ({fil_label})",
            [v or None for v in fil_vols_exib], fil_seg,
            tipo='volume', nivel='filial', fmt=FMT_VOL, fill=_SUB_FILL, font=_SUB_FONT, seg_keys=('ytd_vol', 'ytg_vol', 'fy_vol'), round_digits=3, **kw_fil,
        )
        _write_total_row(
            f"  Subtotal Filial {fil_key}  —  Entregue ZCP015 ({fil_label})",
            [v or None for v in fil_entregue_zcp015_exib], _seg_sum(fil_entregue_zcp015_exib),
            tipo='entregue', nivel='filial', fmt=FMT_VOL, fill=_SUB_FILL, font=_SUB_FONT, round_digits=3, **kw_fil,
        )
        _write_total_row(
            f"  Subtotal Filial {fil_key}  —  Custo Unit. {preco_label} (R$/{fil_label})",
            [round(v, 4) if v is not None else None for v in fil_unit], fil_seg,
            tipo='custo_unit', nivel='filial', fmt=FMT_RS, fill=_SUB_FILL, font=_SUB_FONT, seg_keys=('ytd_unit', 'ytg_unit', 'fy_unit'), round_digits=4, **kw_fil,
        )
        _write_total_row(
            f"  Subtotal Filial {fil_key}  —  Total {preco_label} (R$)",
            [round(v, 2) or None for v in fil_rs], fil_seg,
            tipo='total_rs', nivel='filial', fmt=FMT_RS, fill=_SUB_FILL, font=_SUB_FONT, seg_keys=('ytd_rs', 'ytg_rs', 'fy_rs'), round_digits=2, **kw_fil,
        )
        _write_elem_rows(
            f"  Subtotal Filial {fil_key}", fil_elem_rs, fil_vols, fil_vols_eq,
            fil_converte, fil_label, _SUB_FILL, _SUB_FONT, 16, 'filial',
        )

    # ── Total Geral ───────────────────────────────────────────────────────────
    g_converte = (modo_vol == 'eq')
    g_label = ('m³ eq.' if g_converte
               else (UNIDADE_LABEL.get(next(iter(grand_unidades)), 'm³')
                     if len(grand_unidades) == 1 else 'un. bruta'))
    grand_vols_exib = grand_vols_eq if g_converte else grand_vols
    grand_saldo_mensal_exib = grand_saldo_mensal_eq if g_converte else grand_saldo_mensal
    grand_entregue_zcp015_exib = grand_entregue_zcp015_eq if g_converte else grand_entregue_zcp015
    grand_total_cadencia_exib = grand_total_cadencia_eq if g_converte else grand_total_cadencia
    g_seg_saldo = _calc_segmentos_saldo(grand_saldo_mensal_exib, segmentos, idx_atual)
    g_seg = _seg_calc(grand_vols, grand_rs, grand_vols_eq, g_converte)
    g_unit  = [(grand_rs[i] / grand_vols_exib[i]) if grand_vols_exib[i] else None for i in range(len(ml))]

    # Qtde Ctr/Entregue/Saldo/Datas somados 1x por contrato distinto (contratos_globais),
    # nunca a partir dos subtotais de filial — evita duplicar contratos com pedidos
    # em mais de uma filial.
    _kc = (lambda k: k + '_eq') if g_converte else (lambda k: k)
    g_qtde_ctr = sum(c[_kc('qtde_ctr')] or 0 for c in contratos_globais.values())
    g_entregue = sum(c[_kc('entregue')] or 0 for c in contratos_globais.values())
    # Saldo/Saldo Projetado somados JÁ zerados por contrato (nunca "soma bruta
    # e zera só no final") — contrato com entregue > qtde_ctr não pode abater
    # o saldo de outro contrato diferente.
    g_saldo    = sum(c[_kc('saldo')] or 0 for c in contratos_globais.values())
    datas_ini  = [c['data_ini'] for c in contratos_globais.values() if c['data_ini']]
    datas_fim  = [c['data_fim'] for c in contratos_globais.values() if c['data_fim']]
    g_valor_contrato = sum(c['valor_contrato'] or 0 for c in contratos_globais.values())
    g_saldo_contrato = sum(c['saldo_contrato'] or 0 for c in contratos_globais.values())
    g_qtde_projecao  = sum(c['qtde_projecao'] or 0 for c in contratos_globais.values())
    g_saldo_projetado = sum(c[_kc('saldo_projetado')] or 0 for c in contratos_globais.values())
    kw_geral = dict(
        qtde_ctr=round(g_qtde_ctr, 3) or '', entregue=round(g_entregue, 3) or '',
        saldo_projetado=round(g_saldo_projetado, 3) if g_qtde_ctr else '',
        saldo=round(g_saldo, 3) if g_qtde_ctr else '',
        data_ini=min(datas_ini).strftime('%d/%m/%Y') if datas_ini else '',
        data_fim=max(datas_fim).strftime('%d/%m/%Y') if datas_fim else '',
        valor_contrato=round(g_valor_contrato, 2) or '',
        saldo_contrato=round(g_saldo_contrato, 2) if g_valor_contrato else '',
    )

    if 'geral' in subtotais:
        ws.append([])  # espaço antes do total geral

    _write_total_row(
        f"TOTAL GERAL  —  Saldo ({g_label}) — Total: {_fmt_pt(grand_total_cadencia_exib)}",
        [v or None for v in grand_saldo_mensal_exib], g_seg_saldo,
        tipo='saldo', nivel='geral', fmt=FMT_VOL, fill=_TOT_FILL, font=_TOT_FONT, height=18, round_digits=3, **kw_geral,
    )
    _write_total_row(
        f"TOTAL GERAL  —  Volume KOB1 | Projeção ({g_label})",
        [v or None for v in grand_vols_exib], g_seg,
        tipo='volume', nivel='geral', fmt=FMT_VOL, fill=_TOT_FILL, font=_TOT_FONT, height=18,
        seg_keys=('ytd_vol', 'ytg_vol', 'fy_vol'), round_digits=3, **kw_geral,
    )
    _write_total_row(
        f"TOTAL GERAL  —  Entregue ZCP015 ({g_label})",
        [v or None for v in grand_entregue_zcp015_exib], _seg_sum(grand_entregue_zcp015_exib),
        tipo='entregue', nivel='geral', fmt=FMT_VOL, fill=_TOT_FILL, font=_TOT_FONT, height=18, round_digits=3, **kw_geral,
    )
    _write_total_row(
        f"TOTAL GERAL  —  Custo Unit. {preco_label} (R$/{g_label})",
        [round(v, 4) if v is not None else None for v in g_unit], g_seg,
        tipo='custo_unit', nivel='geral', fmt=FMT_RS, fill=_TOT_FILL, font=_TOT_FONT, height=18,
        seg_keys=('ytd_unit', 'ytg_unit', 'fy_unit'), round_digits=4, **kw_geral,
    )
    _write_total_row(
        f"TOTAL GERAL  —  Total {preco_label} (R$)",
        [round(v, 2) or None for v in grand_rs], g_seg,
        tipo='total_rs', nivel='geral', fmt=FMT_RS, fill=_TOT_FILL, font=_TOT_FONT, height=18,
        seg_keys=('ytd_rs', 'ytg_rs', 'fy_rs'), round_digits=2, **kw_geral,
    )
    _write_elem_rows(
        "TOTAL GERAL", grand_elem_rs, grand_vols, grand_vols_eq,
        g_converte, g_label, _TOT_FILL, _TOT_FONT, 18, 'geral',
    )

    # ── Larguras de coluna ────────────────────────────────────────────────────
    ws.column_dimensions['A'].width = 8
    ws.column_dimensions['B'].width = 22
    ws.column_dimensions['C'].width = 30
    ws.column_dimensions['D'].width = 20
    ws.column_dimensions['E'].width = 10
    ws.column_dimensions['F'].width = 20
    for i in range(N_FIXED + 1, SUMMARY_END + 1):
        ws.column_dimensions[get_column_letter(i)].width = 10
    for i in _SPACER_COLS:                                          # espaço entre blocos
        ws.column_dimensions[get_column_letter(i)].width = 3
    for i in range(SUMMARY_END + 2, SUMMARY_END + 4):               # Data Início / Data Fim
        ws.column_dimensions[get_column_letter(i)].width = 12
    for i in range(SUMMARY_END + 4, SUMMARY_END + 8):                # Qtde Contrato / Entregue / Saldo / Saldo Projetado
        ws.column_dimensions[get_column_letter(i)].width = 14
    for i in range(SUMMARY_END + 9, nc + 1):                         # Valor Contrato / Saldo Contrato
        ws.column_dimensions[get_column_letter(i)].width = 16

    _aba_contratos(wb, pedidos, mat_nomes, proj_map, ml, hoje)
    return _response(wb, safras, todas)


_MES_ABREV = ("jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez")


def _aba_contratos(wb, pedidos, mat_nomes, proj_map, ml, hoje):
    """Segunda aba: os dados de contrato de cada fornecedor planejado — uma
    linha por pedido da grade, no MESMO recorte da primeira aba (filtros e
    busca da tela). Formatada como Tabela do Excel (filtro e listras).

    "Meses com projeção": os meses das safras exportadas (`ml`), do mês
    ATUAL em diante, em que o pedido tem volume projetado
    (Projecao.volume_m3 > 0), em ordem. Mês passado não entra.

    Pedido SEM projeção do mês atual em diante fica de fora da aba (só
    histórico — não é fornecedor planejado)."""
    from openpyxl.worksheet.table import Table, TableStyleInfo

    ws = wb.create_sheet("Contratos")
    cab = [("Fornecedor", 38), ("Nº JUR", 12), ("Contrato SAP", 14),
           ("Pedido", 14), ("Filial", 8), ("Código material", 15), ("Material", 32),
           ("Meses com projeção (mês atual em diante)", 60)]
    ws.append([c for c, _w in cab])
    linhas = []
    for pf in pedidos:
        c = pf.contrato
        meses = ", ".join(f"{_MES_ABREV[mes - 1]}/{str(ano)[2:]}" for mes, ano in ml
                          if (ano, mes) >= (hoje.year, hoje.month)
                          and (proj_map.get((pf.id, mes, ano)) or 0) > 0)
        if not meses:
            continue
        linhas.append([
            c.fornecedor.nome if c.fornecedor_id else "",
            c.numero_jur or "",
            c.numero_contrato or "",
            pf.numero_pedido or "",
            pf.filial or "",
            c.material_codigo or "",
            mat_nomes.get(c.material_codigo, c.material_descricao or "") or "",
            meses,
        ])
    linhas.sort(key=lambda l: (l[0].upper(), l[2], l[4], l[3]))   # fornecedor, contrato, filial, pedido
    for l in linhas:
        ws.append(l)
    # Códigos como TEXTO: pedido/contrato/material são identificadores (sem
    # isso o Excel mostraria 4,7E+09 e perderia zero à esquerda).
    for row in ws.iter_rows(min_row=2):
        for c in row[1:6]:
            c.number_format = "@"
    for i, (_c, w) in enumerate(cab, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "A2"
    if not linhas:
        # Tabela do Excel sem nenhuma linha de dados corrompe o arquivo.
        ws.append(["Nenhum pedido com projeção do mês atual em diante."])
        return
    tab = Table(displayName="ContratosPlanejados", ref=f"A1:{get_column_letter(len(cab))}{len(linhas) + 1}")
    tab.tableStyleInfo = TableStyleInfo(name="TableStyleMedium2", showRowStripes=True)
    ws.add_table(tab)


def _response(wb, safras, todas=False):
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    if todas:
        fname = f"projecoes_fy{safras[0]}_{safras[-1] + 1}_todas.xlsx"
    else:
        fname = f"projecoes_fy{safras[0]}_{safras[0] + 1}.xlsx"
    resp  = HttpResponse(
        buf.read(),
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    )
    resp['Content-Disposition'] = f'attachment; filename="{fname}"'
    return resp
