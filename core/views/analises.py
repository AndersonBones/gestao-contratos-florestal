from datetime import date as _date

from rest_framework.decorators import api_view
from rest_framework.response import Response
from django.core.cache import cache
from django.db import connections
from core.db_router import alias_leitura
from django.db.models import Sum

from core.models import (
    Contrato, PedidoFilho, PedidoCustoMensal,
    Projecao, Kob1Lancamento, MaterialConversao, ZCP015Lancamento, ZSD033NLancamento,
    ContratoVendaIndu, FatorConversaoFlorestal, ProjecaoGrade,
    ContratoJUR, OrdemProducao,
)
from core.middleware import forcar_leitura_rede
from core.views.projecoes import (
    _tarifa_frete_map, _prestacao_map, _custo_mes_pedido, _elementos_ativos,
    _bonus_map_do_contrato, _materiais_cache, _realizado_bulk, _atribuidor_kob1,
    _elemento_efetivo_kob1,
)
from core.views.romaneios import _cache_key, CACHE_TTL_SEGUNDOS

ELEMENTOS       = ["MATERIAL", "FRETE", "COLHEITA", "ESTRADAS", "OUTROS", "BONIFICACAO"]


def meses_fy(ano_base):
    return [(m, ano_base) for m in range(4, 13)] + [(m, ano_base + 1) for m in range(1, 4)]


# ── Helpers bulk ──────────────────────────────────────────────────────────────

def _pcm_bulk(pids, meses_list):
    """PedidoCustoMensal: preços por pedido filho (salvos via Projeção de Compra).

    Devolve (precos, valores): `precos` é R$/unidade e multiplica volume;
    `valores` é o custo do mês em R$ CHEIO (PedidoCustoMensal.valor_total), que
    não passa por volume nenhum — é a única forma de representar mês sem volume
    de material (colheita sem entrega, frete de acerto, estorno). Mesma leitura
    de core/views/projecoes.py::fiscal_year (`cm_map`/`cmv_map`); sem ela, esse
    dinheiro aparece em Projeção de Compra e desaparece daqui.

    `None` e 0.0 não são a mesma coisa em valor_total: 0.0 é um montante zerado
    de propósito, None é "este elemento vai por preço unitário".
    """
    if not pids: return {}, {}
    anos  = list({a for _, a in meses_list})
    meses = list({m for m, _ in meses_list})
    qs = list(PedidoCustoMensal.objects.filter(
        pedido_filho_id__in=pids, mes__in=meses, ano__in=anos))
    precos = {(cm.pedido_filho_id, cm.mes, cm.ano, cm.tipo_custo): cm.preco for cm in qs}
    valores = {(cm.pedido_filho_id, cm.mes, cm.ano, cm.tipo_custo): cm.valor_total
               for cm in qs if cm.valor_total is not None}
    return precos, valores


def _real_bulk(pids, meses_list):
    """
    JOIN: kob1 → ordens_producao → pedido_filho → contrato.
    Um mesmo numero_ordem+filial pode estar cadastrado em vários PedidoFilho — tanto
    por duplicidade genuína quanto por uma ordem SAP real ser dividida entre
    pedidos/contratos diferentes do mesmo fornecedor/filial. Nesse segundo caso,
    o KOB1 já diz a quem cada lançamento pertence via `documento_compras` (bate
    com PedidoFilho.numero_pedido) — usar isso para desambiguar em vez de jogar
    tudo no pedido de menor id.
    Agrega por (pedido_filho_id, elemento_custo, periodo, exercicio).

    Cacheada por (pids, meses_list) como `projecoes._realizado_bulk`, e
    invalidada pelos mesmos `cache.clear()` (importação de KOB1, edição de
    pedido/ordem, sync da cópia local). Sem cache, "Total" agregava ~320 mil
    linhas do KOB1 a cada abertura da tela e a cada toggle.
    """
    if not pids: return {}
    cache_key = _cache_key("analises_real_bulk", pids, meses_list)
    cached = cache.get(cache_key)
    if cached is not None:
        return cached
    anos  = list({a for _, a in meses_list})
    meses = list({m for m, _ in meses_list})

    dono, ordens = _atribuidor_kob1(pids)
    if not ordens:
        cache.set(cache_key, {}, CACHE_TTL_SEGUNDOS)
        return {}

    # kl.quantidade já está na unidade bruta do contrato (M3/KG/TO); fator_conversao
    # (m³ eq.) é só para exibição no frontend, não deve ser aplicado aqui.
    # kl.divisao identifica a filial do lançamento — usada para desambigar ordens
    # cadastradas em múltiplas filiais.
    sql = """
        SELECT kl.ordem, kl.divisao, kl.documento_compras, cc.elemento_custo,
               kl.periodo, kl.exercicio,
               SUM(kl.quantidade) AS vol_m3,
               SUM(kl.valor) AS valor_rs
        FROM core_kob1lancamento kl
        JOIN core_classecusto    cc ON kl.classe_custo_id = cc.codigo
        WHERE kl.periodo   IN ({m})
          AND kl.exercicio IN ({a})
          AND kl.ordem     IN ({o})
          AND cc.elemento_custo NOT IN ('VOLUME_ESTOQUE')
        GROUP BY kl.ordem, kl.divisao, kl.documento_compras, cc.elemento_custo,
                 kl.periodo, kl.exercicio
    """.format(
        m=",".join(str(x) for x in meses),
        a=",".join(str(x) for x in anos),
        o=",".join(str(x) for x in ordens),
    )
    with connections[alias_leitura()].cursor() as cur:
        cur.execute(sql)
        rows = cur.fetchall()

    efetivo = _elemento_efetivo_kob1(pids)
    result = {}
    for ordem, divisao, documento_compras, elemento, mes, ano, qtd, valor in rows:
        pid = dono(ordem, divisao, documento_compras, mes, ano)
        if pid is None:
            continue
        key = (pid, efetivo(pid, elemento), mes, ano)
        qtd_acc, valor_acc = result.get(key, (0.0, 0.0))
        result[key] = (qtd_acc + float(qtd or 0), valor_acc + float(valor or 0))
    cache.set(cache_key, result, CACHE_TTL_SEGUNDOS)
    return result


def _real_do_lote(pedidos, meses_list):
    """`_real_bulk` dos `pedidos`, recortado da MESMA agregação que o bônus faz
    sobre os contratos inteiros (`projecoes._bonus_map_do_contrato` chama
    `_realizado_bulk` com todos os PedidoFilho dos contratos).

    Antes a tela agregava o KOB1 duas vezes por requisição — uma para o lote,
    outra (dentro do bônus) para o contrato inteiro. O dono de cada lançamento
    não depende do lote consultado (candidatos são globais; o lote só decide o
    que é descartado no fim), então o mapa do lote é o do contrato filtrado.
    Chamando `_realizado_bulk` com o mesmo conjunto que o bônus usa, a segunda
    chamada vira acerto de cache."""
    pids = {p.id for p in pedidos}
    if not pids:
        return {}
    cids = {p.contrato_id for p in pedidos}
    pids_contrato = list(PedidoFilho.objects.filter(contrato_id__in=cids)
                         .order_by().values_list("id", flat=True))
    real_contrato = _realizado_bulk(pids_contrato, meses_list)
    return {k: v for k, v in real_contrato.items() if k[0] in pids}


def _fechado_bulk(pids, meses_list):
    """
    (pedido_filho_id, mes, ano) de meses já fechados (Projecao.fechado=True).
    O bônus pago é lançado no SAP embutido no realizado de MATERIAL (não existe
    elemento contábil BONIFICACAO) — em mês fechado, o bônus calculado pelo
    bonus_engine nunca deve ser somado por cima do valor projetado/realizado.
    """
    if not pids: return set()
    anos  = list({a for _, a in meses_list})
    meses = list({m for m, _ in meses_list})
    return set(Projecao.objects.filter(
        pedido_filho_id__in=pids, mes__in=meses, ano__in=anos, fechado=True
    ).values_list("pedido_filho_id", "mes", "ano"))


def _projecao_bulk(pids, meses_list):
    """`(proj_map, fechado_set, custos_fechados_map)` de UMA leitura de
    Projecao — antes eram três funções, cada uma com a sua query sobre
    exatamente as mesmas linhas. Mesmo padrão de
    core/views/projecoes.py::_fy_mapas.

    `custos_fechados_map`: (pedido_filho_id, mes, ano) -> frozenset dos
    elementos travados ao realizado pelo "Fechar Mês" (Projecao.custos_fechados),
    repassado à fonte canônica (`_custo_mes_pedido`). Entra também a linha com
    `congelar_custos=True` e `custos_fechados` vazio, com conjunto vazio: é a
    PRESENÇA da chave que distingue "fechou pedindo custos" de "fechou só o
    volume" em _custo_mes_pedido. Ver a nota lá."""
    if not pids:
        return {}, set(), {}
    anos  = list({a for _, a in meses_list})
    meses = list({m for m, _ in meses_list})
    proj_map, fechado_set, custos_fechados_map = {}, set(), {}
    for p in Projecao.objects.filter(
            pedido_filho_id__in=pids, mes__in=meses, ano__in=anos).only(
            "pedido_filho_id", "mes", "ano", "volume_m3", "fechado",
            "custos_fechados", "congelar_custos"):
        k = (p.pedido_filho_id, p.mes, p.ano)
        proj_map[k] = p.volume_m3
        if p.fechado:
            fechado_set.add(k)
        if p.custos_fechados or p.congelar_custos:
            custos_fechados_map[k] = frozenset(e for e in p.custos_fechados.split(",") if e)
    return proj_map, fechado_set, custos_fechados_map


_ZERO_ELEM = {e: 0.0 for e in ELEMENTOS}   # só leitura — compartilhado entre meses vazios


def _pares_ativos(proj_map, pcv_map, real_map):
    """(pid, mes, ano) em que a fonte canônica pode devolver algo diferente de
    zero: volume projetado, montante do mês (PedidoCustoMensal.valor_total) ou
    lançamento KOB1 (que vira o volume efetivo em mês fechado). Fora disso todo
    elemento é preço × volume zero. Ver `_agregar(ativos=...)`."""
    ativos = {k for k, v in proj_map.items() if v}
    ativos.update((pid, m, a) for (pid, m, a, _e) in pcv_map)
    ativos.update((pid, m, a) for (pid, _e, m, a) in real_map)
    return ativos


def _nome_fornecedor(pedido):
    """Nome do fornecedor do pedido — já vem no `select_related` de
    `_buscar_pedidos`, sem precisar ler a tabela Fornecedor inteira."""
    c = pedido.contrato
    return c.fornecedor.nome if c.fornecedor_id else "—"


def _sem_meses(data):
    """Tira `meses` das linhas da visão geral. Só o drill (`analise_pedido`,
    endpoint próprio) lê essa série; aqui eram ~300 pedidos × até 162 meses de
    payload em "Total" que a tela descartava. Roda DEPOIS de
    `_consolidar_por_destino`, que ainda soma os meses ao juntar linhas."""
    for d in data:
        d.pop("meses", None)
    return data


def _vol_efetivo(vol_proj, pid, mes, ano, real_map, meses_fechados):
    """Volume do lado PROJETADO: mês FECHADO usa o realizado de MATERIAL do
    KOB1; mês em projeção usa o volume projetado.

    Quem separa realizado de projeção é o FECHAMENTO, nunca o calendário —
    mesma regra de frontend/src/screens/projecoes.js::_volEfetivo e de
    core/views/export_projecoes.py. A versão anterior desta função
    (`_vol_ajustado`) decidia pela data ("mês estritamente anterior ao
    corrente"), e era isso que fazia esta tela divergir de Projeção de Compra
    em mês vencido e ainda não fechado: em agosto/2026 o pedido 4700027829
    aparecia aqui com o realizado parcial (11.392,3) contra os 20.000,0
    projetados da tela de Projeção — R$ 5,28 mi de diferença na filial 1001.

    `meses_fechados` é um conjunto de (mes, ano): o mês está fechado quando
    ALGUM pedido da grade tem `fechado` nele, porque "Fechar Mês" pula pedido
    sem volume e sem custo (mesmo critério do cabeçalho da grade)."""
    if (mes, ano) not in meses_fechados:
        return vol_proj
    vr = real_map.get((pid, "MATERIAL", mes, ano), (None, None))[0]
    has = any(real_map.get((pid, e, mes, ano)) for e in ELEMENTOS)
    return float(vr) if (has and vr is not None) else vol_proj


def _unit(rs, vol):
    return round(rs / vol, 4) if vol else 0.0


def _bruto_equiv(valor_net, aliquota):
    """Bruto equivalente de um valor NET (KOB1 só fornece o NET, sem versão
    bruta): valor_net / (1 - aliquota) — só para o toggle "Preço: Bruto" do
    Realizado, nunca usado em custo_real/custo_unit_real (que ficam NET)."""
    if not valor_net:
        return 0.0
    if aliquota is None or aliquota >= 1:
        return valor_net
    return valor_net / (1 - aliquota)


def _fazenda_map(cids):
    """
    contrato_id → fazenda. Muitos contratos (ex.: intercompany) não têm o campo
    `fazenda` preenchido diretamente — o nome vem do JUR vinculado por numero_jur.
    Prioriza ContratoJUR.fazenda; cai para Contrato.fazenda.
    """
    contratos = Contrato.objects.filter(id__in=cids).only("id", "numero_jur", "fazenda")
    jur_nums = [c.numero_jur for c in contratos if c.numero_jur]
    jur_fazenda = {}
    if jur_nums:
        jur_fazenda = dict(ContratoJUR.objects.filter(numero_jur__in=jur_nums).values_list("numero_jur", "fazenda"))
    return {c.id: (jur_fazenda.get(c.numero_jur or "") or c.fazenda or "") for c in contratos}


def _projetado_do_mes(r, vol_efetivo):
    """R$ projetado por elemento a partir do retorno de `_custo_mes_pedido` —
    a FONTE CANÔNICA (core/views/projecoes.py).

    Devolve (bruto_exib, net): dois dicts elemento -> R$. Alíquota por
    elemento, congelamento por "Fechar Mês", bônus e custo do mês em R$ cheio
    (`PedidoCustoMensal.valor_total`) já vêm resolvidos da fonte — aqui não se
    recalcula regra nenhuma, só se multiplica pelo volume e soma o montante.

    Esta função substituiu `_precos_proj`, que era uma segunda implementação
    da regra de custo e mantinha três divergências conhecidas contra Projeção
    de Compra (bônus com base diferente, `_elementos_ativos` não aplicado, e o
    volume decidido pelo calendário) — R$ 5,44 mi no FY 2026.

    ── Por que o total é montado assim, e não somando os elementos ──────────

    O total do mês reproduz LITERALMENTE a aritmética da tela de Projeção
    (`projecoes.js::_calcMatTotais` sobre o payload de `fiscal_year`), que é
    o número que o usuário compara:

        NET:   unit = (round(total_net_rs, 2) − round(valor_mes_net, 2)) ÷ vol
               R$   = vol_efetivo × unit + round(valor_mes_net, 2)
        Bruto: R$   = vol_efetivo × round(Σ custos_bruto_exib, 4)
                      + round(valor_mes_bruto_exib, 2)

    Repare que o lado NET NÃO usa `custo_unit_net`: a tela deriva o unitário
    de `total_net_rs` (ver projecoes.js::_unitNetMes), tirando o montante
    antes de dividir para ele não ser escalado de novo pelo volume. Somar os
    elementos por conta própria, ou arredondar por elemento, deixava resíduo
    contra a tela — R$ 419,86 arredondando cada elemento e R$ 483,68
    arredondando a soma dos unitários, em R$ 534 mi (medidos em 07/09/2026).

    A diferença de arredondamento vai alocada no maior elemento do mês, para
    `Σ por_elemento` bater exatamente com o total da linha. A tela de Projeção
    não expõe R$ por elemento, então essa alocação não é comparada com nada
    de lá.
    """
    vol_pgto = r["vol"]
    vm_net   = round(r["valor_mes_net"], 2)
    vm_bruto = round(r["valor_mes_bruto_exib"], 2)
    # Unitário NET como a tela o deriva (_unitNetMes): só a parte que é
    # preço × volume, com o montante fora do numerador.
    unit_net = ((round(r["total_net_rs"], 2) - vm_net) / vol_pgto) if vol_pgto else 0.0
    alvo_net   = vol_efetivo * unit_net + vm_net
    alvo_bruto = vol_efetivo * round(sum(r["custos_bruto_exib"].values()), 4) + vm_bruto

    def _distribuir(unit_por_elem, montante_por_elem, alvo):
        rs = {e: unit_por_elem.get(e, 0.0) * vol_efetivo + montante_por_elem.get(e, 0.0)
              for e in ELEMENTOS}
        residuo = alvo - sum(rs.values())
        if residuo:
            maior = max(ELEMENTOS, key=lambda e: abs(rs[e]))
            rs[maior] += residuo
        return rs

    bruto = _distribuir(r["custos_bruto_exib"], r["valores_bruto_exib"], alvo_bruto)
    net   = _distribuir(r["custos_net"], r["valores_net"], alvo_net)
    return bruto, net


def _agregar(pedido, forn_nome, meses_list, proj_map, real_map, pcm_map=None,
             tarifa_map=None, fazenda_map=None, bonus_map=None, fechado_set=None,
             custos_fechados_map=None, pcv_map=None, detalhe_mensal=False,
             prestacao_map=None, memo_mes=None, ativos=None):
    """
    pedido: PedidoFilho instance.

    `ativos` (set de (pid, mes, ano), opcional — ver `_pares_ativos`): o
    (pedido, mês) fora dele não tem volume projetado, montante nem KOB1, e a
    fonte canônica só multiplicaria preço por volume zero — R$ 0 em tudo. Pular
    esse cálculo é o que deixa "Total (todos os FYs)" viável: ~300 pedidos ×
    162 meses, a imensa maioria fora da vigência de cada contrato. Ignorado com
    `detalhe_mensal`, que precisa da abertura de todo mês.

    `memo_mes` (dict, opcional) recebe `(pid, mes, ano) -> (vol_efetivo,
    bruto, net)` de cada mês calculado. `analise_fy` passa um para a série
    `evolucao` ler daqui em vez de chamar a fonte canônica de novo para o mesmo
    (pedido, mês) — os argumentos são idênticos, e em "Total" eram ~48 mil
    chamadas repetidas.

    `detalhe_mensal` abre cada item de `meses` por elemento (ver o loop abaixo),
    para a tabela histórica do drill. Desligado por padrão de propósito: esta
    função roda para TODOS os pedidos em `analise_fy` — 345 no FY 2026 — e a
    abertura são 12 meses × 6 elementos × 3 campos por pedido, ~74 mil números
    que a tela geral não lê. Só `analise_pedido` liga.

    O lado PROJETADO vem inteiro de `core/views/projecoes.py::_custo_mes_pedido`
    — a fonte canônica, a mesma que a tela de Projeção de Compra e o Excel
    usam. Esta função não decide preço, alíquota, precedência de override,
    bônus nem elemento ativo: só multiplica pelo volume, soma e agrega. O lado
    REALIZADO (KOB1, via `_real_bulk`) e os comparativos continuam sendo
    calculados aqui, porque são o que esta tela tem e Projeção não.
    Retorna valores com NET = bruto × (1 − aliquota). Campos "_real"/"_real_total"
    (custo_real, custo_real_total, custo_unit_real, preco_unit_real) são NET
    puro do KOB1. Os pares "_bruto" do lado real (custo_bruto_real,
    custo_unit_real_bruto, preco_unit_real_bruto) são um bruto EQUIVALENTE
    (net / (1 − aliquota_elemento)) só para o toggle "Preço: Bruto" — o KOB1
    não fornece valor bruto de fato, é sempre líquido de PIS/COFINS. Mesma
    regra vale para elemento travado por "Fechar Mês": é NET realizado assim
    como o "_real", então também recebe gross-up ao entrar no total "_bruto" —
    senão um mês fechado desapareceria do lado Bruto e o NET total poderia
    ficar maior que o Bruto total, o que não faz sentido (Bruto é sempre ≥
    NET). Esse gross-up vem pronto da fonte, em `custos_bruto_exib`.

    Campos "_ytd" (só do lado "proj", nunca "real" — ver abaixo) somam só os
    meses de `meses_list` até o mês corrente (inclusive) — mesmo corte usado
    em Projeção de Compra (`core/views/export_projecoes.py::idx_atual`): o
    mês corrente entra no YTD, YTG é só o que está estritamente no futuro.
    YTG nunca é campo à parte — é sempre derivado no chamador (FY − YTD),
    igual à convenção já usada no resto do sistema. Não existe "_real_ytd":
    "realizado" (KOB1) só existe pra mês já ocorrido, então YTD do real é
    sempre igual ao FY do real (YTG do real é sempre 0) — trivial, calculado
    direto no frontend sem precisar de campo novo aqui.
    """
    c        = pedido.contrato
    aliquota = c.aliquota_base
    # Dois buckets projetados (BRUTO de exibição e NET) mais o realizado. Os
    # antigos "rs_proj"/"rs_kob1" existiam só para o elemento travado por
    # "Fechar Mês" não sofrer alíquota duas vezes; `_custo_mes_pedido` já
    # resolve isso na fonte e devolve os dois lados prontos.
    # `rs_*_unit` é só a parte PREÇO × VOLUME, sem o montante do mês
    # (PedidoCustoMensal.valor_total). É o que alimenta o R$/m³ exibido — ver o
    # comentário em `por_elemento`, abaixo.
    ep       = {e: {"rs_bruto": 0.0, "rs_net": 0.0, "rs_real": 0.0,
                     "rs_bruto_ytd": 0.0, "rs_net_ytd": 0.0,
                     "rs_net_unit": 0.0, "rs_bruto_unit": 0.0,
                     "rs_net_unit_ytd": 0.0, "rs_bruto_unit_ytd": 0.0}
                for e in ELEMENTOS}
    vol_proj_total = vol_real_total = vol_proj_ytd_total = 0.0
    meses_data = []
    hoje = _date.today()

    # `_custo_mes_pedido` quer o fechamento como dict (pra zerar o bônus em mês
    # fechado) e `_vol_efetivo` quer o conjunto de MESES fechados — os dois saem
    # do mesmo `fechado_set` que esta função já recebe.
    fechado_map    = {k: True for k in (fechado_set or ())}
    meses_fechados = {(m, a) for (_p, m, a) in (fechado_set or ())}
    elementos      = _elementos_ativos(c)
    # `_custo_mes_pedido` conta com dicts de verdade (usa .get direto); os
    # params desta funcao sao opcionais, entao coage aqui em vez de afrouxar a
    # fonte canonica.
    pcm_map = pcm_map or {}
    pcv_map = pcv_map or {}
    tarifa_map = tarifa_map or {}
    prestacao_map = prestacao_map or {}
    bonus_map = bonus_map or {}
    custos_fechados_map = custos_fechados_map or {}

    pular_vazios = ativos is not None and not detalhe_mensal
    for mes, ano in meses_list:
        if pular_vazios and (pedido.id, mes, ano) not in ativos:
            # Mesmo resultado que a fonte daria (ver docstring): volume é o
            # projetado (0), R$ zero em todo elemento e nada realizado.
            vp = proj_map.get((pedido.id, mes, ano), 0.0)
            if memo_mes is not None:
                memo_mes[(pedido.id, mes, ano)] = (vp, _ZERO_ELEM, _ZERO_ELEM)
            meses_data.append({"mes": mes, "ano": ano, "vol_proj": vp, "vol_real": None})
            continue
        # FONTE CANÔNICA — mesma chamada de fiscal_year e do Excel. Preço por
        # elemento, alíquota, congelamento do "Fechar Mês", bônus e custo do mês
        # em R$ cheio saem todos daqui; esta tela não recalcula regra nenhuma.
        r = _custo_mes_pedido(pedido, c, mes, ano, elementos, proj_map, real_map,
                              pcm_map, tarifa_map, bonus_map, hoje,
                              custos_fechados_map, fechado_map, pcv_map,
                              prestacao_map)
        vp = _vol_efetivo(r["vol"], pedido.id, mes, ano, real_map, meses_fechados)
        bruto, net = _projetado_do_mes(r, vp)
        if memo_mes is not None:
            memo_mes[(pedido.id, mes, ano)] = (vp, bruto, net)
        eh_ytd = _date(ano, mes, 1) <= hoje
        for elem in ELEMENTOS:
            ep[elem]["rs_bruto"] += bruto[elem]
            ep[elem]["rs_net"]   += net[elem]
            # Parte unitária do mês, direto da fonte: preço do elemento × volume
            # efetivo, sem o montante que `_projetado_do_mes` já somou em
            # `net`/`bruto`.
            u_net   = r["custos_net"].get(elem, 0.0) * vp
            u_bruto = r["custos_bruto_exib"].get(elem, 0.0) * vp
            ep[elem]["rs_net_unit"]   += u_net
            ep[elem]["rs_bruto_unit"] += u_bruto
            if eh_ytd:
                ep[elem]["rs_bruto_ytd"] += bruto[elem]
                ep[elem]["rs_net_ytd"]   += net[elem]
                ep[elem]["rs_net_unit_ytd"]   += u_net
                ep[elem]["rs_bruto_unit_ytd"] += u_bruto
        vol_proj_total += vp
        if eh_ytd:
            vol_proj_ytd_total += vp

        vr_mat_tuple = real_map.get((pedido.id, "MATERIAL", mes, ano))
        vr_mat       = float(vr_mat_tuple[0]) if vr_mat_tuple else None
        has_real     = any(real_map.get((pedido.id, e, mes, ano)) for e in ELEMENTOS)
        for elem in ELEMENTOS:
            key = (pedido.id, elem, mes, ano)
            if key in real_map:
                ep[elem]["rs_real"] += real_map[key][1]
        if has_real and vr_mat is not None:
            vol_real_total += vr_mat

        mes_item = {
            "mes": mes, "ano": ano,
            "vol_proj": vp,
            "vol_real": vr_mat if has_real else None,
        }
        if detalhe_mensal:
            # Abertura mês × elemento para a tabela histórica do drill. Os
            # números já estão prontos aqui — `bruto`/`net` são o projetado
            # daquele mês por elemento e `real_map` é chaveado por mês —, só se
            # perdiam ao entrar nos acumuladores `ep`. Nenhuma query a mais.
            #
            # Guarda R$, não preço unitário: R$ é aditivo, então
            # `_consolidar_por_destino` soma os pedidos do mesmo contrato+filial
            # sem precisar ponderar médias, e os nomes abaixo são os que
            # `_PARES_BRUTO` (analises.js) já conhece — o toggle Bruto/NET passa
            # a valer nesta abertura sem código novo no front. Quem divide pelo
            # volume é a tela.
            mes_item["elementos"] = {
                elem: {
                    "custo_proj":       round(net[elem], 2),
                    "custo_bruto_proj": round(bruto[elem], 2),
                    "custo_real":       round(float(real_map.get((pedido.id, elem, mes, ano), (0.0, 0.0))[1]), 2),
                }
                for elem in ELEMENTOS
            }
        meses_data.append(mes_item)

    # Alíquota e gross-up do mês travado já vieram resolvidos da fonte (ver
    # _projetado_do_mes) — aqui é só soma.
    rs_bruto_proj  = sum(ep[e]["rs_bruto"] for e in ELEMENTOS)
    rs_bruto_real  = sum(ep[e]["rs_real"]  for e in ELEMENTOS)
    custo_proj_net = sum(ep[e]["rs_net"]   for e in ELEMENTOS)
    # Mesmas somas restritas aos meses YTD — YTG é sempre derivado (FY − YTD)
    # no chamador.
    rs_bruto_proj_ytd  = sum(ep[e]["rs_bruto_ytd"] for e in ELEMENTOS)
    custo_proj_net_ytd = sum(ep[e]["rs_net_ytd"]   for e in ELEMENTOS)
    # Desconto = Bruto - NET (igual à mesma ponte usada abaixo pro lado real,
    # desconto_real = rs_bruto_real_equiv - rs_bruto_real) — inclui tanto o
    # desconto normal dos meses abertos quanto o gross-up dos meses travados,
    # senão "Bruto - Desconto" pararia de bater com o NET total.
    desconto_proj  = rs_bruto_proj - custo_proj_net
    # KOB1 já é NET — sem dedução adicional de PIS/COFINS no realizado
    custo_real_net = rs_bruto_real  # KOB1 é NET direto
    # Bruto equivalente do realizado (net / (1 - aliquota), por elemento) — só
    # para o toggle "Preço: Bruto"; custo_real_net (acima) continua NET puro.
    rs_bruto_real_equiv = sum(_bruto_equiv(ep[e]["rs_real"], c.aliquota_elemento(e)) for e in ELEMENTOS)
    desconto_real = rs_bruto_real_equiv - rs_bruto_real

    por_elemento = []
    for elem in ELEMENTOS:
        rs_p_net   = ep[elem]["rs_net"]
        rs_p_bruto = ep[elem]["rs_bruto"]
        rs_r = ep[elem]["rs_real"]
        rs_r_bruto = _bruto_equiv(rs_r, c.aliquota_elemento(elem))
        # YTD por elemento — mesmas somas, restritas aos meses YTD.
        rs_p_net_ytd   = ep[elem]["rs_net_ytd"]
        rs_p_bruto_ytd = ep[elem]["rs_bruto_ytd"]
        # YTG por elemento — sempre derivado (FY − YTD), nunca acumulado à
        # parte, pra nunca divergir de "FY = YTD + YTG" por arredondamento.
        vol_proj_ytg_total = vol_proj_total - vol_proj_ytd_total
        rs_p_net_ytg   = rs_p_net - rs_p_net_ytd
        rs_p_bruto_ytg = rs_p_bruto - rs_p_bruto_ytd
        # R$/m³ sai da parte PREÇO × VOLUME, não do R$ total: um montante de mês
        # SEM volume entra no numerador e não tem volume para entrar no
        # denominador, e o resultado deixa de ser um preço. Em 4600000669 havia
        # um estorno de COLHEITA de −217.351,36 gravado em set-2026 (volume
        # zero): a coluna mostrava 30,91 R$/m³ onde o contrato de prestação diz
        # 35,00 bruto (31,76 NET), que é o que Projeção de Compra exibe — ela
        # pondera os unitários dos meses COM volume e por isso nunca viu o
        # problema. O montante continua somando normalmente nas colunas de R$
        # (`custo_proj`/`custo_bruto_proj`), que é onde ele é dinheiro de fato.
        u_net       = ep[elem]["rs_net_unit"]
        u_bruto     = ep[elem]["rs_bruto_unit"]
        u_net_ytd   = ep[elem]["rs_net_unit_ytd"]
        u_bruto_ytd = ep[elem]["rs_bruto_unit_ytd"]
        por_elemento.append({
            "elemento":              elem,
            "vol_proj":              round(vol_proj_total, 3),
            "custo_bruto_proj":      round(rs_p_bruto, 2),
            "custo_proj":            round(rs_p_net, 2),
            "preco_unit_proj":       _unit(u_net, vol_proj_total),
            "preco_unit_proj_bruto": _unit(u_bruto, vol_proj_total),
            # Base do R$/m³ (preço × volume, sem montante) — aditiva, para
            # `_consolidar_por_destino` poder refazer o unitário ao juntar
            # pedidos do mesmo contrato+filial sem cair no R$ total de novo.
            "rs_unit_proj":          round(u_net, 2),
            "rs_unit_proj_bruto":    round(u_bruto, 2),
            "rs_unit_proj_ytd":       round(u_net_ytd, 2),
            "rs_unit_proj_bruto_ytd": round(u_bruto_ytd, 2),
            "vol_proj_ytd":              round(vol_proj_ytd_total, 3),
            "custo_bruto_proj_ytd":      round(rs_p_bruto_ytd, 2),
            "custo_proj_ytd":            round(rs_p_net_ytd, 2),
            "preco_unit_proj_ytd":       _unit(u_net_ytd, vol_proj_ytd_total),
            "preco_unit_proj_bruto_ytd": _unit(u_bruto_ytd, vol_proj_ytd_total),
            "vol_proj_ytg":              round(vol_proj_ytg_total, 3),
            "custo_bruto_proj_ytg":      round(rs_p_bruto_ytg, 2),
            "custo_proj_ytg":            round(rs_p_net_ytg, 2),
            "preco_unit_proj_ytg":       _unit(u_net - u_net_ytd, vol_proj_ytg_total),
            "preco_unit_proj_bruto_ytg": _unit(u_bruto - u_bruto_ytd, vol_proj_ytg_total),
            "vol_real":              round(vol_real_total, 3),
            "custo_bruto_real":      round(rs_r_bruto, 2),        # gross-up p/ toggle Bruto
            "custo_real":            round(rs_r, 2),           # KOB1 já é NET
            "preco_unit_real":       _unit(rs_r, vol_real_total),  # KOB1 já é NET
            "preco_unit_real_bruto": _unit(rs_r_bruto, vol_real_total),
        })

    desconto = {
        "elemento":           "DESCONTO_IMPOSTO",
        "aliquota":           aliquota,
        "vol_proj":           round(vol_proj_total, 3),
        "custo_bruto_proj":   round(-desconto_proj, 2),
        "custo_proj":         round(-desconto_proj, 2),
        "preco_unit_proj":    _unit(-desconto_proj, vol_proj_total),
        "vol_real":           round(vol_real_total, 3),
        "custo_bruto_real":   round(-desconto_real, 2),
        "custo_real":         round(-desconto_real, 2),
        "preco_unit_real":    _unit(-desconto_real, vol_real_total),
    }

    return {
        "pedido_filho_id":    pedido.id,
        "contrato_id":        c.id,
        "numero_contrato":    c.numero_contrato,
        "numero_jur":         c.numero_jur,
        "numero_pedido":      pedido.numero_pedido,
        "fornecedor_id":      c.fornecedor_id,
        "fornecedor_nome":    forn_nome,
        "fazenda":            (fazenda_map.get(c.id) if fazenda_map else None) or c.fazenda or "",
        "material_descricao": c.material_descricao or c.material_codigo,
        "material_codigo":    c.material_codigo,
        "filial":             pedido.filial,
        "unidade_medida":     c.unidade_medida,
        "aliquota_imposto":   aliquota,
        "total_vol_proj":     round(vol_proj_total, 3),
        "total_vol_real":     round(vol_real_total, 3),
        "custo_bruto_proj":   round(rs_bruto_proj, 2),
        "custo_bruto_real":   round(rs_bruto_real_equiv, 2),   # gross-up p/ toggle Bruto
        "desconto_proj":      round(desconto_proj, 2),
        "desconto_real":      round(desconto_real, 2),
        "custo_proj_total":   round(custo_proj_net, 2),
        "custo_real_total":   round(custo_real_net, 2),
        "custo_unit_proj":    _unit(custo_proj_net, vol_proj_total),
        "custo_unit_proj_bruto": _unit(rs_bruto_proj, vol_proj_total),
        "custo_unit_real":    _unit(custo_real_net, vol_real_total),
        "custo_unit_real_bruto": _unit(rs_bruto_real_equiv, vol_real_total),
        # YTD — mês corrente incluso. Não existe "_real_ytd" (ver docstring).
        "total_vol_proj_ytd":      round(vol_proj_ytd_total, 3),
        "custo_bruto_proj_ytd":    round(rs_bruto_proj_ytd, 2),
        "custo_proj_total_ytd":    round(custo_proj_net_ytd, 2),
        "custo_unit_proj_ytd":       _unit(custo_proj_net_ytd, vol_proj_ytd_total),
        "custo_unit_proj_bruto_ytd": _unit(rs_bruto_proj_ytd, vol_proj_ytd_total),
        # YTG — sempre derivado (FY − YTD), nunca acumulado à parte.
        "total_vol_proj_ytg":      round(vol_proj_total - vol_proj_ytd_total, 3),
        "custo_bruto_proj_ytg":    round(rs_bruto_proj - rs_bruto_proj_ytd, 2),
        "custo_proj_total_ytg":    round(custo_proj_net - custo_proj_net_ytd, 2),
        "custo_unit_proj_ytg":       _unit(custo_proj_net - custo_proj_net_ytd, vol_proj_total - vol_proj_ytd_total),
        "custo_unit_proj_bruto_ytg": _unit(rs_bruto_proj - rs_bruto_proj_ytd, vol_proj_total - vol_proj_ytd_total),
        "por_elemento":       por_elemento,
        "desconto":           desconto,
        "meses":              meses_data,
        "fator_conversao":    None,
    }


def _geral(pedidos_data):
    ep = {e: {"rs_proj": 0.0, "rs_proj_bruto": 0.0, "rs_real": 0.0, "rs_real_bruto": 0.0,
              "rs_proj_ytd": 0.0, "rs_proj_bruto_ytd": 0.0} for e in ELEMENTOS}
    vol_proj = vol_real = custo_proj = custo_proj_bruto = custo_real = custo_real_bruto = desc_proj = desc_real = 0.0
    vol_proj_ytd = custo_proj_ytd = custo_proj_bruto_ytd = 0.0

    for d in pedidos_data:
        vol_proj        += d["total_vol_proj"]
        vol_real        += d["total_vol_real"]
        custo_proj       += d["custo_proj_total"]
        custo_proj_bruto += d["custo_bruto_proj"]
        custo_real       += d["custo_real_total"]
        # d["custo_bruto_real"] já é o gross-up (net/(1-aliq)) calculado por
        # elemento em _agregar/_consolidar_por_destino — só soma, nunca
        # reaplica alíquota aqui (pedidos do grupo podem ter alíquotas diferentes).
        custo_real_bruto += d["custo_bruto_real"]
        desc_proj        += d["desconto_proj"]
        desc_real        += d["desconto_real"]
        vol_proj_ytd        += d["total_vol_proj_ytd"]
        custo_proj_ytd       += d["custo_proj_total_ytd"]
        custo_proj_bruto_ytd += d["custo_bruto_proj_ytd"]
        for ep_item in d["por_elemento"]:
            e = ep_item["elemento"]
            ep[e]["rs_proj"]       += ep_item["custo_proj"]        # NET
            ep[e]["rs_proj_bruto"] += ep_item["custo_bruto_proj"]  # BRUTO
            ep[e]["rs_real"]       += ep_item["custo_real"]        # NET
            ep[e]["rs_real_bruto"] += ep_item["custo_bruto_real"]  # bruto equiv.
            ep[e]["rs_proj_ytd"]       += ep_item["custo_proj_ytd"]
            ep[e]["rs_proj_bruto_ytd"] += ep_item["custo_bruto_proj_ytd"]

    return {
        "vol_proj_total":         round(vol_proj, 3),
        "vol_real_total":         round(vol_real, 3),
        "desconto_proj":          round(desc_proj, 2),
        "desconto_real":          round(desc_real, 2),
        "custo_proj_total":       round(custo_proj, 2),
        "custo_bruto_proj":       round(custo_proj_bruto, 2),
        "custo_real_total":       round(custo_real, 2),
        "custo_bruto_real":       round(custo_real_bruto, 2),
        "custo_unit_proj":        _unit(custo_proj, vol_proj),
        "custo_unit_proj_bruto":  _unit(custo_proj_bruto, vol_proj),
        "custo_unit_real":        _unit(custo_real, vol_real),
        "custo_unit_real_bruto":  _unit(custo_real_bruto, vol_real),
        "vol_proj_total_ytd":       round(vol_proj_ytd, 3),
        "custo_proj_total_ytd":    round(custo_proj_ytd, 2),
        "custo_bruto_proj_ytd":    round(custo_proj_bruto_ytd, 2),
        "custo_unit_proj_ytd":       _unit(custo_proj_ytd, vol_proj_ytd),
        "custo_unit_proj_bruto_ytd": _unit(custo_proj_bruto_ytd, vol_proj_ytd),
        # YTG sempre derivado (FY − YTD), nunca acumulado à parte.
        "vol_proj_total_ytg":       round(vol_proj - vol_proj_ytd, 3),
        "custo_proj_total_ytg":    round(custo_proj - custo_proj_ytd, 2),
        "custo_bruto_proj_ytg":    round(custo_proj_bruto - custo_proj_bruto_ytd, 2),
        "custo_unit_proj_ytg":       _unit(custo_proj - custo_proj_ytd, vol_proj - vol_proj_ytd),
        "custo_unit_proj_bruto_ytg": _unit(custo_proj_bruto - custo_proj_bruto_ytd, vol_proj - vol_proj_ytd),
        "por_elemento": [
            {
                "elemento":              e,
                "vol_proj":              round(vol_proj, 3),
                "custo_proj":            round(ep[e]["rs_proj"], 2),
                "custo_bruto_proj":      round(ep[e]["rs_proj_bruto"], 2),
                "preco_unit_proj":       _unit(ep[e]["rs_proj"], vol_proj),
                "preco_unit_proj_bruto": _unit(ep[e]["rs_proj_bruto"], vol_proj),
                "vol_proj_ytd":              round(vol_proj_ytd, 3),
                "custo_proj_ytd":            round(ep[e]["rs_proj_ytd"], 2),
                "custo_bruto_proj_ytd":      round(ep[e]["rs_proj_bruto_ytd"], 2),
                "preco_unit_proj_ytd":       _unit(ep[e]["rs_proj_ytd"], vol_proj_ytd),
                "preco_unit_proj_bruto_ytd": _unit(ep[e]["rs_proj_bruto_ytd"], vol_proj_ytd),
                "vol_proj_ytg":              round(vol_proj - vol_proj_ytd, 3),
                "custo_proj_ytg":            round(ep[e]["rs_proj"] - ep[e]["rs_proj_ytd"], 2),
                "custo_bruto_proj_ytg":      round(ep[e]["rs_proj_bruto"] - ep[e]["rs_proj_bruto_ytd"], 2),
                "preco_unit_proj_ytg":       _unit(ep[e]["rs_proj"] - ep[e]["rs_proj_ytd"], vol_proj - vol_proj_ytd),
                "preco_unit_proj_bruto_ytg": _unit(ep[e]["rs_proj_bruto"] - ep[e]["rs_proj_bruto_ytd"], vol_proj - vol_proj_ytd),
                "vol_real":              round(vol_real, 3),
                "custo_real":            round(ep[e]["rs_real"], 2),
                "custo_bruto_real":      round(ep[e]["rs_real_bruto"], 2),
                "preco_unit_real":       _unit(ep[e]["rs_real"], vol_real),
                "preco_unit_real_bruto": _unit(ep[e]["rs_real_bruto"], vol_real),
            }
            for e in ELEMENTOS
        ],
    }


def _agregar_por_grupo(pedidos_data, campo):
    grupos = {}
    for d in pedidos_data:
        chave = d[campo]
        if chave not in grupos:
            grupos[chave] = {
                "label":      d["material_descricao"] if campo == "material_codigo" else chave,
                "vol_proj":   0.0, "vol_real":  0.0, "vol_proj_ytd": 0.0,
                "custo_proj": 0.0, "custo_proj_bruto": 0.0, "custo_real": 0.0, "custo_real_bruto": 0.0,
                "custo_proj_ytd": 0.0, "custo_proj_bruto_ytd": 0.0,
                "ep": {e: {"rs_proj": 0.0, "rs_proj_bruto": 0.0, "rs_real": 0.0, "rs_real_bruto": 0.0,
                           "rs_proj_ytd": 0.0, "rs_proj_bruto_ytd": 0.0} for e in ELEMENTOS},
            }
        g = grupos[chave]
        g["vol_proj"]         += d["total_vol_proj"]
        g["vol_real"]         += d["total_vol_real"]
        g["custo_proj"]       += d["custo_proj_total"]
        g["custo_proj_bruto"] += d["custo_bruto_proj"]
        g["custo_real"]       += d["custo_real_total"]
        # gross-up já calculado por pedido/elemento em _agregar — só soma.
        g["custo_real_bruto"] += d["custo_bruto_real"]
        g["vol_proj_ytd"]         += d["total_vol_proj_ytd"]
        g["custo_proj_ytd"]       += d["custo_proj_total_ytd"]
        g["custo_proj_bruto_ytd"] += d["custo_bruto_proj_ytd"]
        for ep in d["por_elemento"]:
            g["ep"][ep["elemento"]]["rs_proj"]       += ep["custo_proj"]        # NET
            g["ep"][ep["elemento"]]["rs_proj_bruto"] += ep["custo_bruto_proj"]  # BRUTO
            g["ep"][ep["elemento"]]["rs_real"]       += ep["custo_real"]        # NET
            g["ep"][ep["elemento"]]["rs_real_bruto"] += ep["custo_bruto_real"]  # bruto equiv.
            g["ep"][ep["elemento"]]["rs_proj_ytd"]       += ep["custo_proj_ytd"]
            g["ep"][ep["elemento"]]["rs_proj_bruto_ytd"] += ep["custo_bruto_proj_ytd"]

    result = []
    for chave, g in grupos.items():
        vp, vr, vp_ytd = g["vol_proj"], g["vol_real"], g["vol_proj_ytd"]
        vp_ytg = vp - vp_ytd
        # YTG sempre derivado (FY − YTD) aqui na montagem final, nunca
        # acumulado à parte — não precisa de mais um bucket no loop acima.
        rs_proj_ytg       = g["custo_proj"] - g["custo_proj_ytd"]
        rs_proj_bruto_ytg = g["custo_proj_bruto"] - g["custo_proj_bruto_ytd"]
        result.append({
            "chave":                 chave,
            "label":                 g["label"],
            "vol_proj":              round(vp, 3),
            "vol_real":              round(vr, 3),
            "custo_proj":            round(g["custo_proj"], 2),
            "custo_bruto_proj":      round(g["custo_proj_bruto"], 2),
            "custo_real":            round(g["custo_real"], 2),
            "custo_bruto_real":      round(g["custo_real_bruto"], 2),
            "custo_unit_proj":       _unit(g["custo_proj"], vp),
            "custo_unit_proj_bruto": _unit(g["custo_proj_bruto"], vp),
            "custo_unit_real":       _unit(g["custo_real"], vr),
            "custo_unit_real_bruto": _unit(g["custo_real_bruto"], vr),
            "vol_proj_ytd":              round(vp_ytd, 3),
            "custo_proj_ytd":            round(g["custo_proj_ytd"], 2),
            "custo_bruto_proj_ytd":      round(g["custo_proj_bruto_ytd"], 2),
            "custo_unit_proj_ytd":       _unit(g["custo_proj_ytd"], vp_ytd),
            "custo_unit_proj_bruto_ytd": _unit(g["custo_proj_bruto_ytd"], vp_ytd),
            "vol_proj_ytg":              round(vp_ytg, 3),
            "custo_proj_ytg":            round(rs_proj_ytg, 2),
            "custo_bruto_proj_ytg":      round(rs_proj_bruto_ytg, 2),
            "custo_unit_proj_ytg":       _unit(rs_proj_ytg, vp_ytg),
            "custo_unit_proj_bruto_ytg": _unit(rs_proj_bruto_ytg, vp_ytg),
            "por_elemento": [
                {
                    "elemento":              e,
                    "preco_unit_proj":       _unit(g["ep"][e]["rs_proj"], vp),
                    "preco_unit_proj_bruto": _unit(g["ep"][e]["rs_proj_bruto"], vp),
                    "preco_unit_real":       _unit(g["ep"][e]["rs_real"], vr),
                    "preco_unit_real_bruto": _unit(g["ep"][e]["rs_real_bruto"], vr),
                    "custo_proj":            round(g["ep"][e]["rs_proj"], 2),
                    "custo_bruto_proj":      round(g["ep"][e]["rs_proj_bruto"], 2),
                    "custo_real":            round(g["ep"][e]["rs_real"], 2),
                    "custo_bruto_real":      round(g["ep"][e]["rs_real_bruto"], 2),
                    "preco_unit_proj_ytd":       _unit(g["ep"][e]["rs_proj_ytd"], vp_ytd),
                    "preco_unit_proj_bruto_ytd": _unit(g["ep"][e]["rs_proj_bruto_ytd"], vp_ytd),
                    "custo_proj_ytd":            round(g["ep"][e]["rs_proj_ytd"], 2),
                    "custo_bruto_proj_ytd":      round(g["ep"][e]["rs_proj_bruto_ytd"], 2),
                    "preco_unit_proj_ytg":       _unit(g["ep"][e]["rs_proj"] - g["ep"][e]["rs_proj_ytd"], vp_ytg),
                    "preco_unit_proj_bruto_ytg": _unit(g["ep"][e]["rs_proj_bruto"] - g["ep"][e]["rs_proj_bruto_ytd"], vp_ytg),
                    "custo_proj_ytg":            round(g["ep"][e]["rs_proj"] - g["ep"][e]["rs_proj_ytd"], 2),
                    "custo_bruto_proj_ytg":      round(g["ep"][e]["rs_proj_bruto"] - g["ep"][e]["rs_proj_bruto_ytd"], 2),
                }
                for e in ELEMENTOS
            ],
        })
    return result


# ── Consolidação por destino ──────────────────────────────────────────────────

def _chave_consolidada(d):
    """
    Chave da visão CONSOLIDADA: o contrato, independente de filial.

    JUR + material, e não `contrato_id`: "F0006" é o que o usuário chama de
    contrato, e um mesmo JUR pode estar quebrado em vários Contrato (CG0414
    tem 4). O material entra na chave porque JUR com materiais diferentes tem
    unidades diferentes — somar m³ de um com TO do outro daria um R$/un. sem
    significado. Sem numero_jur (SPOT), cai no próprio contrato, senão todo
    avulso colapsaria numa linha só.

    Espelha analises.js::_chaveConsolidada — as duas precisam agrupar igual,
    ou o drill abriria um conjunto diferente do da linha clicada.
    """
    jur = (d.get("numero_jur") or "").strip()
    return (jur or f"#{d['contrato_id']}", d.get("material_codigo") or "")


def _consolidar_por_destino(data, por_contrato=False):
    """
    Garante uma linha por (Contrato JUR, Destino/filial).
    Quando há múltiplos pedidos para o mesmo contrato+filial, soma volumes e
    custos e recalcula preços unitários a partir dos totais consolidados.

    `por_contrato` troca a chave pela do contrato inteiro (ver
    `_chave_consolidada`): as filiais caem todas na MESMA linha, e `filial`
    sai como "1001+1002". É o que o toggle "Consolidado" da tela pede no
    drill — a tabela faz o mesmo agrupamento no cliente, sobre as linhas por
    filial que os gráficos continuam usando.
    """
    grupos = {}
    ordem = []

    for d in data:
        chave = _chave_consolidada(d) if por_contrato else (d["contrato_id"], d["filial"])
        if chave not in grupos:
            grupos[chave] = {**d, "pedido_filho_ids": [d["pedido_filho_id"]],
                             "filiais": [d["filial"]]}
            ordem.append(chave)
        else:
            g = grupos[chave]
            g["pedido_filho_ids"].append(d["pedido_filho_id"])
            if d["filial"] not in g["filiais"]:
                g["filiais"].append(d["filial"])
            g["total_vol_proj"]   += d["total_vol_proj"]
            g["total_vol_real"]   += d["total_vol_real"]
            g["custo_bruto_proj"] += d["custo_bruto_proj"]
            g["custo_bruto_real"] += d["custo_bruto_real"]
            g["desconto_proj"]    += d["desconto_proj"]
            g["desconto_real"]    += d["desconto_real"]
            g["custo_proj_total"] += d["custo_proj_total"]
            g["custo_real_total"] += d["custo_real_total"]
            g["total_vol_proj_ytd"]   += d["total_vol_proj_ytd"]
            g["custo_bruto_proj_ytd"] += d["custo_bruto_proj_ytd"]
            g["custo_proj_total_ytd"] += d["custo_proj_total_ytd"]

            for i, ep in enumerate(d["por_elemento"]):
                ge = g["por_elemento"][i]
                ge["custo_bruto_proj"] += ep["custo_bruto_proj"]
                ge["custo_bruto_real"] += ep["custo_bruto_real"]
                ge["custo_proj"]       += ep["custo_proj"]
                ge["custo_real"]       += ep["custo_real"]
                ge["custo_bruto_proj_ytd"] += ep["custo_bruto_proj_ytd"]
                ge["custo_proj_ytd"]       += ep["custo_proj_ytd"]
                ge["rs_unit_proj"]          += ep["rs_unit_proj"]
                ge["rs_unit_proj_bruto"]    += ep["rs_unit_proj_bruto"]
                ge["rs_unit_proj_ytd"]       += ep["rs_unit_proj_ytd"]
                ge["rs_unit_proj_bruto_ytd"] += ep["rs_unit_proj_bruto_ytd"]

            mes_idx = {(m["mes"], m["ano"]): m for m in g["meses"]}
            for m in d["meses"]:
                key = (m["mes"], m["ano"])
                if key in mes_idx:
                    alvo = mes_idx[key]
                    alvo["vol_proj"] += m["vol_proj"]
                    if m["vol_real"] is not None:
                        alvo["vol_real"] = (alvo["vol_real"] or 0) + m["vol_real"]
                    # Abertura por elemento (só quando detalhe_mensal): são R$,
                    # aditivos, então somam como o volume acima. Se fossem preços
                    # unitários seria preciso ponderar por volume aqui.
                    for elem, vals in (m.get("elementos") or {}).items():
                        destino = alvo.setdefault("elementos", {}).setdefault(
                            elem, {"custo_proj": 0.0, "custo_bruto_proj": 0.0, "custo_real": 0.0})
                        for campo, v in vals.items():
                            destino[campo] = round(destino.get(campo, 0.0) + v, 2)
                else:
                    g["meses"].append({**m})

    result = []
    for chave in ordem:
        g = grupos[chave]
        g["filiais"].sort()
        if por_contrato:
            # A coluna "Filial" da tabela e o badge do drill leem `filial` —
            # em consolidado ela passa a dizer QUAIS filiais entraram na conta.
            g["filial"] = "+".join(g["filiais"])
        vp, vr = g["total_vol_proj"], g["total_vol_real"]
        g["custo_unit_proj"]       = _unit(g["custo_proj_total"], vp)
        g["custo_unit_proj_bruto"] = _unit(g["custo_bruto_proj"], vp)
        g["custo_unit_real"]       = _unit(g["custo_real_total"], vr)
        g["custo_unit_real_bruto"] = _unit(g["custo_bruto_real"], vr)
        vp_ytd = g["total_vol_proj_ytd"]
        g["custo_unit_proj_ytd"]       = _unit(g["custo_proj_total_ytd"], vp_ytd)
        g["custo_unit_proj_bruto_ytd"] = _unit(g["custo_bruto_proj_ytd"], vp_ytd)
        # YTG sempre derivado (FY − YTD) aqui, depois de já ter os totais
        # consolidados — não precisa de acumulador próprio no loop acima.
        vp_ytg = vp - vp_ytd
        g["total_vol_proj_ytg"]      = round(vp_ytg, 3)
        g["custo_proj_total_ytg"]    = round(g["custo_proj_total"] - g["custo_proj_total_ytd"], 2)
        g["custo_bruto_proj_ytg"]    = round(g["custo_bruto_proj"] - g["custo_bruto_proj_ytd"], 2)
        g["custo_unit_proj_ytg"]       = _unit(g["custo_proj_total_ytg"], vp_ytg)
        g["custo_unit_proj_bruto_ytg"] = _unit(g["custo_bruto_proj_ytg"], vp_ytg)

        for ep in g["por_elemento"]:
            ep["vol_proj"]              = round(vp, 3)
            ep["vol_real"]              = round(vr, 3)
            # R$/m³ vem da base preço × volume — o R$ total inclui montante de
            # mês SEM volume, que não tem denominador e não é preço (ver o
            # comentário em `por_elemento`, em `_agregar`). Sem isto a
            # consolidação desfazia a correção: 4600000669/filial 1001 voltava a
            # 31,06 R$/m³ por causa de um estorno de colheita de −4.315,02 em
            # set-2026, num pedido de volume zero.
            ep["preco_unit_proj"]       = _unit(ep["rs_unit_proj"], vp)
            ep["preco_unit_proj_bruto"] = _unit(ep["rs_unit_proj_bruto"], vp)
            ep["preco_unit_real"]       = _unit(ep["custo_real"], vr)
            ep["preco_unit_real_bruto"] = _unit(ep["custo_bruto_real"], vr)
            ep["vol_proj_ytd"]              = round(vp_ytd, 3)
            ep["preco_unit_proj_ytd"]       = _unit(ep["rs_unit_proj_ytd"], vp_ytd)
            ep["preco_unit_proj_bruto_ytd"] = _unit(ep["rs_unit_proj_bruto_ytd"], vp_ytd)
            ep["vol_proj_ytg"]         = round(vp_ytg, 3)
            ep["custo_proj_ytg"]       = round(ep["custo_proj"] - ep["custo_proj_ytd"], 2)
            ep["custo_bruto_proj_ytg"] = round(ep["custo_bruto_proj"] - ep["custo_bruto_proj_ytd"], 2)
            ep["preco_unit_proj_ytg"]       = _unit(
                ep["rs_unit_proj"] - ep["rs_unit_proj_ytd"], vp_ytg)
            ep["preco_unit_proj_bruto_ytg"] = _unit(
                ep["rs_unit_proj_bruto"] - ep["rs_unit_proj_bruto_ytd"], vp_ytg)

        dp, dr = g["desconto_proj"], g["desconto_real"]
        g["desconto"].update({
            "vol_proj":         round(vp, 3),
            "vol_real":         round(vr, 3),
            "custo_bruto_proj": round(-dp, 2),
            "custo_proj":       round(-dp, 2),
            "preco_unit_proj":  _unit(-dp, vp),
            "custo_bruto_real": round(-dr, 2),
            "custo_real":       round(-dr, 2),
            "preco_unit_real":  _unit(-dr, vr),
        })
        result.append(g)

    return result


# ── Endpoints ─────────────────────────────────────────────────────────────────

def _kob1_extra_pedidos_ids(meses_list, grade_ids=None):
    """pedido_filho_ids com lançamento KOB1 em algum mês de meses_list que
    não estão na ProjecaoGrade (custo realizado sem projeção cadastrada).

    UMA query para todos os pares (mês, ano) — antes era uma por mês, 162 em
    "Total (todos os FYs)", cada uma uma ida ao banco (cara no SQLite em rede)."""
    if grade_ids is None:
        grade_ids = set(ProjecaoGrade.objects.values_list("pedido_filho_id", flat=True))
    if not meses_list:
        return set()
    with connections[alias_leitura()].cursor() as cur:
        cur.execute(f"""
            SELECT DISTINCT op.pedido_filho_id
            FROM core_kob1lancamento kl
            JOIN core_ordemproducao op ON kl.ordem = CAST(TRIM(op.numero_ordem) AS INTEGER)
            WHERE {_periodo_sql_kob1(meses_list)}
        """)
        extra = {r[0] for r in cur.fetchall()}
    return extra - grade_ids


def _pedido_ids_validos(meses_list):
    """pedido_filho_ids elegíveis: na ProjecaoGrade ou com KOB1 no período."""
    grade_ids = set(ProjecaoGrade.objects.values_list("pedido_filho_id", flat=True))
    return grade_ids | _kob1_extra_pedidos_ids(meses_list, grade_ids)


def _buscar_pedidos(filial, material, meses_list, grupo=None, fornecimento=None, frete=None):
    ids = _pedido_ids_validos(meses_list)
    qs = PedidoFilho.objects.select_related("contrato__fornecedor").filter(id__in=ids)
    if filial:   qs = qs.filter(filial=filial)
    if material: qs = qs.filter(contrato__material_codigo=material)
    if grupo:
        codigos = list(MaterialConversao.objects.filter(grupo=grupo).values_list("codigo", flat=True))
        qs = qs.filter(contrato__material_codigo__in=codigos)
    # INTERCOMPANY x EXTERNO (Contrato.tipo_fornecimento). Só os dois valores
    # conhecidos filtram: querystring adulterada não pode virar tela vazia em
    # silêncio — mesma regra do `tem_bonus` em Gestão de Contratos.
    if fornecimento in ("INTERCOMPANY", "EXTERNO"):
        qs = qs.filter(contrato__tipo_fornecimento=fornecimento)
    # CIF x FOB (Contrato.modalidade_transporte), com a mesma regra.
    if frete in ("CIF", "FOB"):
        qs = qs.filter(contrato__modalidade_transporte=frete)
    return list(qs)


@api_view(["GET"])
def analise_mes(request):
    # ?ao_vivo=1 — a janela-espelho da Gestão de Custos de Entrada precisa
    # ler do banco de REDE, e não da cópia local, pra ver a edição que a
    # Projeção acabou de gravar (ver core/middleware.py::forcar_leitura_rede).
    forcar_leitura_rede(request)
    mes      = int(request.GET.get("mes", 0))
    ano      = int(request.GET.get("ano", 0))
    filial   = request.GET.get("filial")
    material = request.GET.get("material")
    grupo    = request.GET.get("grupo")
    fornecimento = request.GET.get("fornecimento")
    frete    = request.GET.get("frete")
    if not mes or not ano:
        return Response({"detail": "mes e ano obrigatórios"}, status=400)

    ml = [(mes, ano)]
    pedidos = _buscar_pedidos(filial, material, ml, grupo, fornecimento, frete)
    if not pedidos:
        return Response({"detail": "Nenhum pedido encontrado"}, status=404)

    pids     = [p.id for p in pedidos]
    cids     = list({p.contrato_id for p in pedidos})
    meses_set, anos_set = {m for m, _a in ml}, {a for _m, a in ml}
    fatores  = _materiais_cache()[1]
    proj_map, fechado_set, custos_fechados_map = _projecao_bulk(pids, ml)
    pcm_map, pcv_map = _pcm_bulk(pids, ml)
    real_map    = _real_do_lote(pedidos, ml)
    filiais_lst = list({p.filial for p in pedidos})
    tarifa_map, _ = _tarifa_frete_map(cids, filiais_lst, ml)
    prestacao_map, _ = _prestacao_map(cids, ml)
    fazenda_map = _fazenda_map(cids)
    # Bônus na MESMA base de Projeção de Compra: o contrato inteiro, não a
    # lista filtrada desta tela. `montar_bonus_map(pedidos, ...)` direto fazia
    # o bônus depender do filtro — contrato que só bate a meta somando duas
    # filiais pagava aqui e não lá (R$ 137 mil na 2005, medido em 07/09/2026).
    bonus_map   = _bonus_map_do_contrato(pedidos, ml, meses_set, anos_set,
                                         proj_map, real_map)

    ativos = _pares_ativos(proj_map, pcv_map, real_map)
    data = []
    for p in pedidos:
        d = _agregar(p, _nome_fornecedor(p), ml,
                     proj_map, real_map, pcm_map=pcm_map, tarifa_map=tarifa_map, prestacao_map=prestacao_map,
                     fazenda_map=fazenda_map, bonus_map=bonus_map, fechado_set=fechado_set,
                     custos_fechados_map=custos_fechados_map, pcv_map=pcv_map,
                     ativos=ativos)
        d["fator_conversao"] = fatores.get(p.contrato.material_codigo)
        data.append(d)

    data = _consolidar_por_destino(data)
    _sem_meses(data)
    # No mês filtrado, contratos sem volume projetado/realizado E sem custo realizado não devem aparecer
    data = [d for d in data if d["total_vol_proj"] > 0 or d["total_vol_real"] > 0
            or any(ep["custo_real"] != 0 for ep in d["por_elemento"])]

    return Response({
        "periodo":      {"mes": mes, "ano": ano},
        "filial":       filial, "material": material, "grupo": grupo,
        "totais":       _com_vol_fiscal(_geral(data), pedidos, ml),
        "pedidos":      data,
        "por_filial":   _agregar_por_grupo(data, "filial"),
        "por_material": _agregar_por_grupo(data, "material_codigo"),
    })


def _meses_fy_total():
    """
    Todos os pares (mes, ano) com projeção OU realizado KOB1, em ordem
    CRONOLÓGICA.

    A chave `(ano, mes)` não é decorativa: os pares são `(mes, ano)`, então um
    `sorted()` simples ordena pelo MÊS primeiro — jan/2029 vinha antes de
    abr/2026. Quem consome isto lê a lista como uma linha do tempo (a série
    `evolucao` do gráfico e a tabela de resumo histórico do drill), e fora de
    ordem a leitura fica sem sentido.
    """
    proj = set(Projecao.objects.values_list("mes", "ano").distinct())
    kob1 = set(Kob1Lancamento.objects.values_list("periodo", "exercicio").distinct())
    pares = sorted(proj | kob1, key=lambda p: (p[1], p[0]))
    return pares or meses_fy(2025)


def _anos_do_request(request):
    """Safras escolhidas na multisseleção de FY da tela (`?anos=2025,2026`), em
    ordem. Lista vazia quando o parâmetro não veio — aí vale o `ano_base`."""
    bruto = request.GET.get("anos") or ""
    return sorted({int(a) for a in bruto.split(",") if a.strip().isdigit()})


def _meses_do_recorte(ano_base, anos):
    """Meses (mes, ano) do recorte de Ano fiscal, em ordem cronológica.

    `anos` (multisseleção) tem precedência: concatena os FYs escolhidos, que
    podem ter buraco entre si (25/26 + 27/28). Sem ele, `ano_base` 0 é o
    "todos os meses com dado" de antes e qualquer outro valor é um FY só."""
    if anos:
        return [par for a in anos for par in meses_fy(a)]
    return _meses_fy_total() if ano_base == 0 else meses_fy(ano_base)


@api_view(["GET"])
def analise_fy(request, ano_base):
    # ?ao_vivo=1 — a janela-espelho da Gestão de Custos de Entrada precisa
    # ler do banco de REDE, e não da cópia local, pra ver a edição que a
    # Projeção acabou de gravar (ver core/middleware.py::forcar_leitura_rede).
    forcar_leitura_rede(request)
    filial   = request.GET.get("filial")
    material = request.GET.get("material")
    grupo    = request.GET.get("grupo")
    fornecimento = request.GET.get("fornecimento")
    frete    = request.GET.get("frete")

    anos = _anos_do_request(request)
    ml = _meses_do_recorte(ano_base, anos)
    pedidos = _buscar_pedidos(filial, material, ml, grupo, fornecimento, frete)
    if not pedidos:
        return Response({"detail": "Nenhum pedido encontrado"}, status=404)

    pids     = [p.id for p in pedidos]
    cids     = list({p.contrato_id for p in pedidos})
    meses_set, anos_set = {m for m, _a in ml}, {a for _m, a in ml}
    fatores  = _materiais_cache()[1]
    proj_map, fechado_set, custos_fechados_map = _projecao_bulk(pids, ml)
    pcm_map, pcv_map = _pcm_bulk(pids, ml)
    real_map    = _real_do_lote(pedidos, ml)
    filiais_lst = list({p.filial for p in pedidos})
    tarifa_map, _ = _tarifa_frete_map(cids, filiais_lst, ml)
    prestacao_map, _ = _prestacao_map(cids, ml)
    fazenda_map = _fazenda_map(cids)
    # Bônus na MESMA base de Projeção de Compra: o contrato inteiro, não a
    # lista filtrada desta tela. `montar_bonus_map(pedidos, ...)` direto fazia
    # o bônus depender do filtro — contrato que só bate a meta somando duas
    # filiais pagava aqui e não lá (R$ 137 mil na 2005, medido em 07/09/2026).
    bonus_map   = _bonus_map_do_contrato(pedidos, ml, meses_set, anos_set,
                                         proj_map, real_map)

    ativos = _pares_ativos(proj_map, pcv_map, real_map)
    data = []
    memo_mes = {}
    for p in pedidos:
        d = _agregar(p, _nome_fornecedor(p), ml,
                     proj_map, real_map, pcm_map=pcm_map, tarifa_map=tarifa_map, prestacao_map=prestacao_map,
                     fazenda_map=fazenda_map, bonus_map=bonus_map, fechado_set=fechado_set,
                     custos_fechados_map=custos_fechados_map, pcv_map=pcv_map,
                     memo_mes=memo_mes, ativos=ativos)
        d["fator_conversao"] = fatores.get(p.contrato.material_codigo)
        data.append(d)

    data = _consolidar_por_destino(data)
    _sem_meses(data)

    # A série mensal usa a MESMA fonte de `_agregar` — `_custo_mes_pedido` mais
    # `_projetado_do_mes`. Antes este loop era uma TERCEIRA implementação da
    # regra de custo (alíquota, congelamento e montante recalculados aqui, com
    # um if/elif/else que não existia em `_agregar`). Hoje nem chama a fonte de
    # novo: lê o que `_agregar` acabou de calcular (`memo_mes`), com os mesmos
    # argumentos — fechamento, data de hoje, elementos e mapas.
    evolucao = []
    # Alíquota por elemento é do contrato e não muda entre meses — resolvida uma
    # vez por pedido em vez de 6 × pedidos × meses.
    aliq_por_ped = {p.id: {e: p.contrato.aliquota_elemento(e) for e in ELEMENTOS}
                    for p in pedidos}
    # (pid, mes, ano) com qualquer lançamento KOB1 — `has` do mês e atalho para
    # pular o laço de elementos do pedido sem realizado (só somaria zeros).
    com_real = {(pid, m, a) for (pid, _e, m, a) in real_map}
    for mes, ano in ml:
        has = any((p.id, mes, ano) in com_real for p in pedidos)
        vr  = 0

        vp = 0.0
        rs_net_proj = 0.0
        rs_bruto_proj = 0.0
        rs_net_real = 0.0
        rs_bruto_real = 0.0
        # Mesmos montantes, abertos por material. O gráfico de evolução precisa
        # deles para converter em "eq. eucalipto": o fator é POR MATERIAL, e uma
        # série já somada entre materiais não tem como ser convertida depois.
        # A regra de conversão continua só no frontend, que é quem conhece o
        # toggle — aqui só sai o dado para ela trabalhar.
        por_mat = {}
        for p in pedidos:
            c = p.contrato
            cod = c.material_codigo
            m = por_mat.setdefault(cod, {"vol_proj": 0.0, "vol_real": 0.0,
                                         "net_proj": 0.0, "bruto_proj": 0.0,
                                         "net_real": 0.0, "bruto_real": 0.0})
            vp_p, bruto_e, net_e = memo_mes[(p.id, mes, ano)]
            bp  = sum(bruto_e.values())
            np_ = sum(net_e.values())
            vp += vp_p
            rs_bruto_proj += bp
            rs_net_proj   += np_
            m["bruto_proj"] += bp
            m["net_proj"]   += np_
            m["vol_proj"]   += vp_p
            vr_p = real_map.get((p.id, "MATERIAL", mes, ano), (0.0, 0.0))[0]
            vr += vr_p
            m["vol_real"]   += vr_p
            if (p.id, mes, ano) not in com_real:
                continue
            # Bruto equivalente por elemento (não dá pra usar uma alíquota média —
            # MATERIAL usa aliquota_efetiva, diferente dos demais elementos).
            aliq_p = aliq_por_ped[p.id]
            for e in ELEMENTOS:
                val_net = real_map.get((p.id, e, mes, ano), (0, 0))[1]  # KOB1 já é NET
                bruto_eq = _bruto_equiv(val_net, aliq_p[e])
                rs_net_real   += val_net
                rs_bruto_real += bruto_eq
                m["net_real"]   += val_net
                m["bruto_real"] += bruto_eq

        evolucao.append({
            "mes": mes, "ano": ano,
            "vol_proj":              round(vp, 3),
            "vol_real":              round(vr, 3) if has else None,
            "custo_unit_proj":       _unit(rs_net_proj, vp),
            "custo_unit_proj_bruto": _unit(rs_bruto_proj, vp),
            "custo_unit_real":       _unit(rs_net_real, vr) if has else None,
            "custo_unit_real_bruto": _unit(rs_bruto_real, vr) if has else None,
            # Nomes iguais aos de `por_material` para o frontend normalizar
            # NET/BRUTO com os mesmos pares (_PARES_BRUTO em analises.js).
            "por_material": [
                {
                    "material_codigo":   cod,
                    "vol_proj":          round(m["vol_proj"], 3),
                    "vol_real":          round(m["vol_real"], 3) if has else None,
                    "custo_proj":        round(m["net_proj"], 2),
                    "custo_bruto_proj":  round(m["bruto_proj"], 2),
                    "custo_real":        round(m["net_real"], 2) if has else None,
                    "custo_bruto_real":  round(m["bruto_real"], 2) if has else None,
                }
                for cod, m in sorted(por_mat.items())
            ],
        })

    return Response({
        "ano_base":     ano_base,
        "anos":         anos,
        "filial":       filial, "material": material, "grupo": grupo,
        "totais":       _com_vol_fiscal(_geral(data), pedidos, ml),
        "pedidos":      data,
        "evolucao":     evolucao,
        "por_filial":   _agregar_por_grupo(data, "filial"),
        "por_material": _agregar_por_grupo(data, "material_codigo"),
    })


def _vol_fiscal_zcp015(pedidos, meses_list):
    """
    Volume FISCAL da ZCP015 (coluna SAP "Peso na Nota Fiscal" →
    `peso_nota_fiscal`, na escala de m³/Quantidade — ver
    romaneios.zcp015_volumes_por_pedido) dos `pedidos` nos meses de
    `meses_list`, para os cards totalizadores mostrarem ao lado do volume
    realizado do KOB1.

    Casa por (contrato_compra, filial_destino) = (numero_pedido, filial) — o
    mesmo nº de pedido existe em mais de uma filial — e pelo mês de
    exercicio/periodo da ZCP015 (Dt. Pesagem Inicial). Cada par entra uma vez
    só, mesmo que dois PedidoFilho o repitam.

    Devolve (total, {material_codigo: volume}) — aberto por material do
    contrato porque a conversão para eq. eucalipto é por material e só o
    frontend sabe se o toggle está ligado.
    """
    material_do_par = {}
    for p in pedidos:
        num = (p.numero_pedido or "").strip()
        if num:
            material_do_par.setdefault((num, str(p.filial)), p.contrato.material_codigo)
    if not material_do_par or not meses_list:
        return 0.0, {}

    periodos = {(a, m) for m, a in meses_list}
    rows = (ZCP015Lancamento.objects
            .filter(contrato_compra__in={n for n, _f in material_do_par},
                    exercicio__in={a for a, _m in periodos},
                    periodo__in={m for _a, m in periodos})
            .order_by()
            .values("contrato_compra", "filial_destino", "exercicio", "periodo")
            .annotate(v=Sum("peso_nota_fiscal")))
    por_material = {}
    for r in rows:
        if (r["exercicio"], r["periodo"]) not in periodos:
            continue
        mat = material_do_par.get((r["contrato_compra"], str(r["filial_destino"])))
        if mat is None:
            continue
        por_material[mat] = por_material.get(mat, 0.0) + (r["v"] or 0.0)
    por_material = {k: round(v, 3) for k, v in por_material.items()}
    return round(sum(por_material.values()), 3), por_material


def _com_vol_fiscal(totais, pedidos, meses_list):
    """`totais` com o volume fiscal da ZCP015 dos mesmos pedidos/meses."""
    total, por_material = _vol_fiscal_zcp015(pedidos, meses_list)
    totais["vol_fiscal_total"] = total
    totais["vol_fiscal_por_material"] = por_material
    return totais


def _pedidos_do_drill(pedido, meses_list, consolidado):
    """
    Os PedidoFilho que o drill de um fornecedor consolida — e os contratos deles.

    Sem `consolidado`: o par (contrato, filial) do pedido clicado, igual à linha
    da tabela "Por fornecedor". Com ele, o recorte é o CONTRATO inteiro: cai a
    amarra de filial e entram os Contrato irmãos do mesmo JUR+material, a mesma
    chave que a tabela usa para juntar as linhas (ver `_chave_consolidada` e
    analises.js::_chaveConsolidada).

    Existe para `analise_pedido` e `top_lancamentos_elemento` não poderem
    divergir: enquanto só o primeiro conhecia o `consolidado`, abrir um elemento
    que só tem lançamento em OUTRA filial devolvia "nenhum lançamento" embaixo
    de uma linha que mostrava o R$ dele (F0006: todo o OUTROS está na 1002, e a
    linha consolidada é semeada por um pedido da 1001).
    """
    c = pedido.contrato
    if consolidado and (c.numero_jur or "").strip():
        cids = list(Contrato.objects
                    .filter(numero_jur=c.numero_jur, material_codigo=c.material_codigo)
                    .values_list("id", flat=True))
    else:
        cids = [pedido.contrato_id]
    filtro_filial = {} if consolidado else {"filial": pedido.filial}
    qs = PedidoFilho.objects.filter(
        id__in=_pedido_ids_validos(meses_list), contrato_id__in=cids, **filtro_filial)
    return cids, qs


@api_view(["GET"])
def analise_pedido(request, pedido_filho_id):
    # ?ao_vivo=1 — o drill-down também é redesenhado pela janela-espelho
    # (ver core/middleware.py::forcar_leitura_rede).
    forcar_leitura_rede(request)
    try:
        pedido = PedidoFilho.objects.select_related("contrato__fornecedor").get(pk=pedido_filho_id)
    except PedidoFilho.DoesNotExist:
        return Response({"detail": "Pedido não encontrado"}, status=404)

    periodo  = request.GET.get("periodo", "mes")
    mes      = request.GET.get("mes")
    ano      = request.GET.get("ano")
    ano_base = request.GET.get("ano_base")
    # Toggle "Consolidado" da tela: a linha clicada já juntava as filiais do
    # contrato, então o drill tem de abrir o MESMO conjunto — sem isto o
    # detalhe mostraria só a filial do pedido que carregava o clique, e os
    # cards contradiriam a linha de onde ele veio.
    consolidado = request.GET.get("consolidado") in ("1", "true")

    if periodo == "mes":
        if not mes or not ano:
            return Response({"detail": "mes e ano obrigatórios"}, status=400)
        ml = [(int(mes), int(ano))]
    else:
        anos = _anos_do_request(request)
        if not ano_base and not anos:
            return Response({"detail": "ano_base obrigatório"}, status=400)
        ml = _meses_do_recorte(int(ano_base or 0), anos)

    # Mesmo recorte da linha clicada na tabela "Por fornecedor"
    # (_consolidar_por_destino) — e o mesmo que `top_lancamentos_elemento` usa
    # ao abrir um elemento.
    cids, qs_grupo = _pedidos_do_drill(pedido, ml, consolidado)
    pedidos_grupo = list(qs_grupo.select_related("contrato__fornecedor"))

    pids = [p.id for p in pedidos_grupo]
    meses_set, anos_set = {m for m, _a in ml}, {a for _m, a in ml}

    forn_nome   = pedido.contrato.fornecedor.nome
    proj_map, fechado_set, custos_fechados_map = _projecao_bulk(pids, ml)
    pcm_map, pcv_map = _pcm_bulk(pids, ml)
    real_map    = _real_bulk(pids, ml)
    filiais_grupo = sorted({p.filial for p in pedidos_grupo}) or [pedido.filial]
    tarifa_map, _ = _tarifa_frete_map(cids, filiais_grupo, ml)
    prestacao_map, _ = _prestacao_map(cids, ml)
    fazenda_map = _fazenda_map(cids)
    fatores     = _materiais_cache()[1]
    # Ver o comentário em analise_mes/analise_fy: a base do bônus é o contrato.
    bonus_map   = _bonus_map_do_contrato(pedidos_grupo, ml, meses_set, anos_set,
                                         proj_map, real_map)

    data_list = []
    for p in pedidos_grupo:
        d = _agregar(p, forn_nome, ml, proj_map, real_map,
                      pcm_map=pcm_map, tarifa_map=tarifa_map, fazenda_map=fazenda_map, prestacao_map=prestacao_map,
                      bonus_map=bonus_map, fechado_set=fechado_set,
                      custos_fechados_map=custos_fechados_map, pcv_map=pcv_map,
                      detalhe_mensal=True)   # a tabela histórica é só do drill
        d["fator_conversao"] = fatores.get(p.contrato.material_codigo)
        data_list.append(d)

    data = _consolidar_por_destino(data_list, por_contrato=consolidado)[0]

    # Cada degrau sai nas DUAS bases: `valor` (NET) e `valor_bruto`. O toggle
    # Bruto/NET da tela troca um pelo outro como faz com todo o resto do payload
    # (ver _PARES_BRUTO em analises.js) — antes a cascata era a unica parte do
    # drill presa em NET, e ficava contradizendo os cards ao lado em modo Bruto.
    #
    # O `tipo` (cor da barra) sai do valor NET: e' o sinal do desvio, e ele nao
    # muda de sinal entre as bases — so' de magnitude.
    cascata = [{
        "label": "Projetado",
        "valor": data["custo_unit_proj"],
        "valor_bruto": data["custo_unit_proj_bruto"],
        "tipo": "base",
    }]
    for ep in data["por_elemento"]:
        if ep["preco_unit_proj"] > 0 or ep["preco_unit_real"] > 0 or ep["elemento"] == "OUTROS":
            v = round(ep["preco_unit_real"] - ep["preco_unit_proj"], 4)
            vb = round(ep["preco_unit_real_bruto"] - ep["preco_unit_proj_bruto"], 4)
            cascata.append({
                "label": ep["elemento"].capitalize(), "valor": v, "valor_bruto": vb,
                "tipo": "positivo" if v > 0 else ("negativo" if v < 0 else "neutro"),
            })
    cascata.append({
        "label": "Realizado",
        "valor": data["custo_unit_real"],
        "valor_bruto": data["custo_unit_real_bruto"],
        "tipo": "base",
    })

    vol_colheita, unid_colheita = _vol_colheita_kob1(pids, ml)
    vol_fiscal, _por_mat = _vol_fiscal_zcp015(pedidos_grupo, ml)
    return Response({**data, "cascata": cascata,
                     "vol_colheita": vol_colheita, "unidade_colheita": unid_colheita,
                     "total_vol_fiscal": vol_fiscal})


# Classe de custo do KOB1 cuja `quantidade` é o volume COLHIDO ("Serviços
# agrícolas"). As outras classes de COLHEITA carregam quantidade também, e
# somá-las contaria o mesmo volume mais de uma vez — mesmo filtro da abertura
# do elemento no drill (analises.js, `volClasseFilter`).
_CLASSE_VOL_COLHEITA = 40120616


def _periodo_sql_kob1(ml):
    """Filtro SQL de `core_kob1lancamento kl` para os pares (mês, ano) de `ml`.

    Os PARES, nunca `periodo IN (meses) AND exercicio IN (anos)`: esse produto
    cartesiano arrasta meses de OUTRO ano fiscal — num FY (abr/N a mar/N+1) os
    meses são 1..12 e os anos {N, N+1}, então ele varre abr/N a mar/N+2
    inteiro. `_agregar` monta o R$ da linha lendo só os pares de `ml`, então a
    abertura vinha maior que a linha de onde saiu (F0006 FY 26/27 consolidado:
    COLHEITA 12,2 mi contra 8,1 mi, o excedente sendo jan–mar/2026 e
    abr–dez/2027).
    """
    por_ano = {}
    for m, a in ml:
        por_ano.setdefault(a, []).append(m)
    return " OR ".join(
        f"(kl.exercicio = {int(a)} AND kl.periodo IN ({','.join(str(int(m)) for m in ms)}))"
        for a, ms in sorted(por_ano.items())
    )


def _vol_colheita_kob1(pids, ml):
    """Volume colhido (Σ quantidade da classe _CLASSE_VOL_COLHEITA) dos pedidos
    `pids` nos meses `ml` -> (volume, unidade).

    Mesma atribuição de `_real_bulk`/`top_lancamentos_elemento` (via
    `_atribuidor_kob1`), para o card fechar com o "Total Geral" da abertura do
    elemento Colheita. Unidade é a do KOB1, crua — não passa pelo toggle Eq.
    Eucalipto, que só sabe converter a unidade do material.
    """
    if not pids or not ml:
        return 0.0, ""
    dono, ordens = _atribuidor_kob1(pids)
    if not ordens:
        return 0.0, ""
    sql = """
        SELECT kl.ordem, kl.divisao, kl.documento_compras, kl.quantidade, kl.unidade,
               kl.periodo, kl.exercicio
        FROM core_kob1lancamento kl
        WHERE kl.ordem IN ({o})
          AND ({per})
          AND kl.classe_custo_id = %s
    """.format(o=",".join(str(o) for o in ordens), per=_periodo_sql_kob1(ml))
    with connections[alias_leitura()].cursor() as cur:
        cur.execute(sql, [_CLASSE_VOL_COLHEITA])
        brutas = cur.fetchall()
    vol, unidade = 0.0, ""
    for ordem, divisao, doc, qtd, unid, periodo, exercicio in brutas:
        if dono(ordem, divisao, doc, periodo, exercicio) is None:
            continue
        vol += float(qtd or 0)
        unidade = unidade or (unid or "")
    return round(vol, 3), unidade


@api_view(["GET"])
def top_lancamentos_elemento(request, pedido_filho_id):
    """Top 10 lançamentos KOB1 de maior valor absoluto para um elemento no período."""
    try:
        pedido = PedidoFilho.objects.get(pk=pedido_filho_id)
    except PedidoFilho.DoesNotExist:
        return Response({"detail": "Pedido não encontrado"}, status=404)

    elemento = request.GET.get("elemento", "")
    periodo  = request.GET.get("periodo", "mes")
    mes      = request.GET.get("mes")
    ano      = request.GET.get("ano")
    ano_base = request.GET.get("ano_base")
    # Tem de acompanhar o drill (ver _pedidos_do_drill): a abertura do elemento
    # precisa enxergar o mesmo conjunto de pedidos que produziu o R$ da linha.
    consolidado = request.GET.get("consolidado") in ("1", "true")

    if periodo == "mes":
        if not mes or not ano:
            return Response({"detail": "mes e ano obrigatórios"}, status=400)
        ml = [(int(mes), int(ano))]
    else:
        anos = _anos_do_request(request)
        if not ano_base and not anos:
            return Response({"detail": "ano_base obrigatório"}, status=400)
        ml = _meses_do_recorte(int(ano_base or 0), anos)

    # Mesmo recorte de analise_pedido — inclusive o toggle "Consolidado".
    _cids, qs_grupo = _pedidos_do_drill(pedido, ml, consolidado)
    pids_grupo = list(qs_grupo.values_list("id", flat=True))
    if not pids_grupo:
        return Response({"elemento": elemento, "vol_real": 0.0, "lancamentos": []})

    # MESMA atribuição de `_real_bulk` (via `_atribuidor_kob1`), e não um
    # `MIN(pedido_filho_id)` por numero_ordem como antes: numa ordem SAP
    # compartilhada entre pedidos, o MIN puxava para cá lançamentos que o R$ da
    # linha atribui a outro pedido, e o subtotal da abertura não fechava com ela
    # (F0006 consolidado: COLHEITA 12,2 mi na abertura contra 8,1 mi na linha).
    dono, ordens = _atribuidor_kob1(pids_grupo)
    if not ordens:
        return Response({"elemento": elemento, "vol_real": 0.0, "lancamentos": []})

    ordens_s = ",".join(str(o) for o in ordens)
    periodo_sql = _periodo_sql_kob1(ml)

    sql = """
        SELECT kl.ordem, kl.divisao, kl.documento_compras, cc.elemento_custo,
               kl.denom_objeto, kl.classe_custo_id, cc.descricao, kl.tipo_documento,
               kl.data_documento, kl.valor, kl.quantidade, kl.unidade,
               kl.periodo, kl.exercicio, kl.nr_doc_referencia
        FROM core_kob1lancamento kl
        JOIN core_classecusto cc ON kl.classe_custo_id = cc.codigo
        WHERE kl.ordem IN ({o})
          AND ({per})
          AND cc.elemento_custo IN (%s, 'MATERIAL', 'OUTROS')
    """.format(o=ordens_s, per=periodo_sql)

    with connections[alias_leitura()].cursor() as cur:
        cur.execute(sql, [elemento])
        brutas = cur.fetchall()

    # 'OUTROS' entra sempre na consulta: com Contrato.outros_como ele pode estar
    # contando em outro elemento (ver projecoes._elemento_efetivo_kob1) — a
    # abertura filtra pelo elemento EFETIVO, como o R$ da linha.
    efetivo = _elemento_efetivo_kob1(pids_grupo)

    # Volume real (MATERIAL em M3) do MESMO conjunto — é o denominador do
    # custo unitário de cada lançamento.
    vol_real = 0.0
    rows = []
    for r in brutas:
        pid = dono(r[0], r[1], r[2], r[12], r[13])
        if pid is None:
            continue
        if r[3] == "MATERIAL" and r[11] == "M3":
            vol_real += float(r[10] or 0)
        if efetivo(pid, r[3]) == elemento:
            rows.append((r[0], r[4], r[5], r[6], r[7], r[8], float(r[9] or 0),
                         r[2], r[10], r[11], r[12], r[13], r[14]))
    rows.sort(key=lambda x: abs(x[6]), reverse=True)

    valor_top_total = sum(abs(float(r[6] or 0)) for r in rows)
    lancamentos = []
    for r in rows:
        valor_rs = float(r[6] or 0)
        lancamentos.append({
            "ordem":             r[0],
            "denom_objeto":      (r[1] or "").strip(),
            "classe_custo":      r[2],
            "classe_descricao":  (r[3] or "").strip(),
            "tipo_documento":    r[4] or "",
            "data_documento":    str(r[5]) if r[5] else None,
            "valor_rs":          round(valor_rs, 2),
            "custo_unit":        round(valor_rs / vol_real, 4) if vol_real else 0.0,
            "pct_top":           round(abs(valor_rs) / valor_top_total * 100, 1) if valor_top_total else 0.0,
            "documento_compras": r[7],
            "quantidade":        round(float(r[8] or 0), 3),
            "unidade":           r[9],
            "periodo":           r[10],
            "exercicio":         r[11],
            "nr_doc_referencia": (r[12] or "").strip(),
        })

    return Response({
        "elemento":    elemento,
        "vol_real":    round(vol_real, 3),
        "lancamentos": lancamentos,
    })


@api_view(["GET"])
def conversao_materiais(request):
    data = list(MaterialConversao.objects.values("codigo", "descricao", "label", "grupo", "unidade_medida", "fator_conversao"))
    return Response(data)


def _norm_pedido(raw):
    """Normaliza nº pedido SAP para string inteira — mesmo formato gravado pelo import ZCP015."""
    s = (raw or "").strip()
    if not s:
        return ""
    try:
        return str(int(float(s)))
    except (ValueError, TypeError):
        return s


@api_view(["GET"])
def resumo_contratos(request):
    """
    Quantidade contratada vs entregue (ZCP015) por contrato/fornecedor.

    Equivalente ao SOMASES:
      SOMASES(ZCP015[Quantidade];
              ZCP015[Contrato];  PedidoFilho.numero_pedido;
              ZCP015[Centro];    PedidoFilho.filial;
              ZCP015[Material];  Contrato.material_codigo)

    Para cada PedidoFilho com numero_pedido cadastrado, soma os romaneios ZCP015
    onde contrato_compra + filial_destino + material_codigo coincidem.
    """
    import functools
    import operator
    from django.db.models import Q

    material          = request.GET.get("material")
    tipo              = request.GET.get("tipo")
    tipo_fornecimento = request.GET.get("tipo_fornecimento")
    modalidade        = request.GET.get("modalidade")
    ano_fim           = request.GET.get("ano_fim")

    qs = Contrato.objects.select_related("fornecedor")
    if material:          qs = qs.filter(material_codigo=material)
    if tipo:              qs = qs.filter(tipo=tipo)
    if tipo_fornecimento: qs = qs.filter(tipo_fornecimento=tipo_fornecimento)
    if modalidade:        qs = qs.filter(modalidade_transporte=modalidade)
    if ano_fim:           qs = qs.filter(data_fim__year=int(ano_fim))

    contratos = list(
        qs.filter(quantidade_contrato__isnull=False)
        .order_by("fornecedor__nome", "numero_contrato")
    )
    if not contratos:
        return Response([])

    cids      = [c.id for c in contratos]
    mat_por_cid = {c.id: c.material_codigo for c in contratos}

    # ── Coletar chaves (pedido, filial, material) por contrato ───────────────
    # Cada PedidoFilho com numero_pedido vira uma chave de lookup no ZCP015.
    # Usa set para evitar duplicatas quando o mesmo pedido/filial aparece 2x.
    chaves_por_cid = {}   # contrato_id → {(pedido, filial, material)}
    pedido_total   = {}   # contrato_id → total PedidoFilho cadastrados
    sem_numero     = {}   # contrato_id → PedidoFilho sem numero_pedido

    for p in PedidoFilho.objects.filter(contrato_id__in=cids).values("contrato_id", "filial", "numero_pedido"):
        cid = p["contrato_id"]
        pedido_total[cid] = pedido_total.get(cid, 0) + 1
        num = _norm_pedido(p["numero_pedido"])
        if num:
            chave = (num, p["filial"], mat_por_cid[cid])
            chaves_por_cid.setdefault(cid, set()).add(chave)
        else:
            sem_numero[cid] = sem_numero.get(cid, 0) + 1

    # ── Buscar volumes ZCP015 em batch ───────────────────────────────────────
    # Uma única query com OR composto cobrindo todas as chaves necessárias.
    all_chaves = set().union(*chaves_por_cid.values()) if chaves_por_cid else set()

    zcp_vol = {}  # (pedido, filial, material) → volume_m3 total
    if all_chaves:
        q = functools.reduce(operator.or_, [
            Q(contrato_compra=num, filial_destino=filial, material_codigo=mat)
            for num, filial, mat in all_chaves
        ])
        for row in (
            ZCP015Lancamento.objects
            .filter(q)
            .values("contrato_compra", "filial_destino", "material_codigo")
            .annotate(vol=Sum("volume_m3"))
        ):
            key = (row["contrato_compra"], row["filial_destino"], row["material_codigo"])
            zcp_vol[key] = float(row["vol"] or 0)

    # Fazenda e ID via ContratoJUR
    jur_nums = [c.numero_jur for c in contratos if c.numero_jur]
    fazenda_map = {}
    jur_id_map  = {}
    if jur_nums:
        for j in ContratoJUR.objects.filter(numero_jur__in=jur_nums).values("id", "numero_jur", "fazenda"):
            fazenda_map[j["numero_jur"]] = j["fazenda"]
            jur_id_map[j["numero_jur"]]  = j["id"]

    result = []
    for c in contratos:
        chaves = chaves_por_cid.get(c.id, set())
        qtde_c = float(c.quantidade_contrato or 0)
        qtde_e = sum(zcp_vol.get(chave, 0.0) for chave in chaves)
        result.append({
            "contrato_id":        c.id,
            "tipo":               c.tipo,
            "numero_jur":         c.numero_jur or "",
            "jur_id":             jur_id_map.get(c.numero_jur or ""),
            "fazenda":            fazenda_map.get(c.numero_jur or "", "") or c.fazenda or "",
            "nome":               c.fornecedor.nome,
            "bp":                 c.fornecedor.bp,
            "tipo_fornecimento":  c.tipo_fornecimento,
            "material_codigo":    c.material_codigo,
            "material_descricao": c.material_descricao or c.material_codigo,
            "pedidos_count":      pedido_total.get(c.id, 0),
            "pedidos_sem_numero": sem_numero.get(c.id, 0),
            "qtde_contrato":      round(qtde_c, 3),
            "qtde_entregue":      round(qtde_e, 3),
            "saldo":              round(qtde_c - qtde_e, 3),
        })

    return Response(result)


@api_view(["GET"])
def analise_zcp015(request):
    """
    Análise dos romaneios ZCP015 com filtragem e colunas calculadas:
      - numero_jur: contrato_compra → PedidoFilho.numero_pedido → Contrato.numero_jur
      - tarifa_frete: valor_frete_bruto / peso_liquido (R$/kg)
    Paginado (limit/offset, igual core/views/kob1.py::dados) — sem filtro
    nenhum, a tabela tem ~170 mil linhas. Totais vêm de agregação no banco
    sobre TODOS os registros filtrados, não só a página atual.
    """
    exercicio  = request.GET.get("exercicio")
    periodo    = request.GET.get("periodo")
    filial     = request.GET.get("filial")      # filial_destino
    fornecedor = request.GET.get("fornecedor")  # bp_fornecedor
    material   = request.GET.get("material")    # material_codigo
    limit      = min(int(request.GET.get("limit", 500)), 2000)
    offset     = int(request.GET.get("offset", 0))

    qs = ZCP015Lancamento.objects.all()
    if exercicio:  qs = qs.filter(exercicio=int(exercicio))
    if periodo:    qs = qs.filter(periodo=int(periodo))
    if filial:     qs = qs.filter(filial_destino=filial)
    if fornecedor: qs = qs.filter(bp_fornecedor=fornecedor)
    if material:   qs = qs.filter(material_codigo=material)

    # Totais sobre todos os registros filtrados (agregação no banco, não em Python)
    agg = qs.aggregate(
        volume_m3=Sum("volume_m3"), peso_liquido=Sum("peso_liquido"),
        valor_total=Sum("valor_total"), valor_frete_bruto=Sum("valor_frete_bruto"),
        valor_frete_prov=Sum("valor_frete_prov"), valor_imp_frete=Sum("valor_imp_frete"),
    )
    total = qs.count()

    rows = list(
        qs.order_by("data_pesagem", "nr_romaneio").values(
            "nr_romaneio", "contrato_compra", "bp_fornecedor", "nome_fornecedor",
            "filial_destino", "material_codigo", "material_descricao",
            "volume_m3", "peso_liquido", "valor_total",
            "valor_frete_bruto", "valor_frete_prov", "valor_imp_frete",
            "nr_nota_fiscal", "data_pesagem",
        )[offset : offset + limit]
    )

    # JUR lookup: contrato_compra (= numero_pedido) → numero_jur — só da página atual
    all_contratos = list({r["contrato_compra"] for r in rows if r["contrato_compra"]})
    jur_map = {}
    if all_contratos:
        for pf in PedidoFilho.objects.filter(numero_pedido__in=all_contratos).select_related("contrato"):
            jur_map[pf.numero_pedido] = pf.contrato.numero_jur or ""

    result = []
    for r in rows:
        peso_liq   = float(r["peso_liquido"] or 0)
        frete_bruto= float(r["valor_frete_bruto"] or 0)
        tarifa     = round(frete_bruto / peso_liq, 4) if peso_liq else None
        result.append({
            **r,
            "data_pesagem":  r["data_pesagem"].isoformat() if r["data_pesagem"] else None,
            "numero_jur":    jur_map.get(r["contrato_compra"], ""),
            "tarifa_frete":  tarifa,
        })

    totais = {
        "volume_m3":         round(float(agg["volume_m3"]         or 0), 3),
        "peso_liquido":      round(float(agg["peso_liquido"]      or 0), 3),
        "valor_total":       round(float(agg["valor_total"]       or 0), 2),
        "valor_frete_bruto": round(float(agg["valor_frete_bruto"] or 0), 2),
        "valor_frete_prov":  round(float(agg["valor_frete_prov"]  or 0), 2),
        "valor_imp_frete":   round(float(agg["valor_imp_frete"]   or 0), 2),
    }
    peso_total = totais["peso_liquido"]
    totais["tarifa_frete"] = (
        round(totais["valor_frete_bruto"] / peso_total, 4) if peso_total else None
    )

    return Response({
        "rows": result, "totais": totais,
        "total": total, "offset": offset, "limit": limit,
    })


@api_view(["GET"])
def zsd033n_realizado(request):
    """
    Volume realizado do ZSD033N por (contrato_venda, periodo, exercicio) para o FY.
    Contratos cujo MaterialVenda.unidade_medida == 'TO' têm o volume convertido para
    m³ usando FatorConversaoFlorestal(material_venda, contrato_jur, ano, mes).
    """
    from django.db.models import Q

    try:
        ano_base = int(request.GET.get("ano_base", 0))
    except (TypeError, ValueError):
        ano_base = 0
    if not ano_base:
        return Response({"detail": "ano_base obrigatório"}, status=400)

    qs = (
        ZSD033NLancamento.objects
        .filter(
            Q(exercicio=ano_base,     periodo__gte=4) |
            Q(exercicio=ano_base + 1, periodo__lte=3)
        )
        .values("contrato_venda", "periodo", "exercicio")
        .annotate(volume_total=Sum("volume_m3"), receita_total=Sum("valor_total"))
        .order_by("contrato_venda", "exercicio", "periodo")
    )

    # Lookup: numero_contrato_sap → {material_venda_id, contrato_jur_id, unidade_medida}
    contrato_info = {
        c["numero_contrato_sap"]: c
        for c in ContratoVendaIndu.objects.values(
            "numero_contrato_sap",
            "material_venda_id",
            "contrato_jur_id",
            "material_venda__unidade_medida",
        )
    }

    # Lookup de fatores de conversão: (material_venda_id, contrato_jur_id, ano, mes) → fator
    contratos_to = [
        c for c in contrato_info.values()
        if c["material_venda__unidade_medida"] == "TO"
    ]
    fatores = {}
    if contratos_to:
        jur_ids = {c["contrato_jur_id"] for c in contratos_to}
        mat_ids = {c["material_venda_id"] for c in contratos_to}
        fatores = {
            (f["material_venda_id"], f["contrato_jur_id"], f["ano"], f["mes"]): f["fator_conversao"]
            for f in FatorConversaoFlorestal.objects.filter(
                material_venda_id__in=mat_ids,
                contrato_jur_id__in=jur_ids,
            ).filter(
                Q(ano=ano_base, mes__gte=4) | Q(ano=ano_base + 1, mes__lte=3)
            ).values("material_venda_id", "contrato_jur_id", "ano", "mes", "fator_conversao")
        }

    result = []
    for r in qs:
        sap      = r["contrato_venda"]
        mes      = r["periodo"]
        ano      = r["exercicio"]
        vol_bruto = float(r["volume_total"]  or 0)  # quantidade bruta ZSD033N
        vol      = vol_bruto
        rec      = float(r["receita_total"] or 0)

        info = contrato_info.get(sap)
        if info and info["material_venda__unidade_medida"] == "TO":
            fator = fatores.get((info["material_venda_id"], info["contrato_jur_id"], ano, mes))
            if fator:
                vol = vol * fator

        result.append({
            "contrato_venda":   sap,
            "mes":              mes,
            "ano":              ano,
            "volume_m3":        round(vol, 3),
            "quantidade_bruta": round(vol_bruto, 3),
            "receita":          round(rec, 2),
        })

    return Response(result)


@api_view(["GET"])
def zsd033n_diario(request):
    """
    Volume realizado diário do ZSD033N para um contrato/mês/ano.
    Retorna { "1": vol_m3, "2": vol_m3, ... } indexado pelo dia do mês.
    Contratos com unidade_medida == 'TO' têm volume convertido para m³.
    """
    from django.db.models.functions import ExtractDay

    contrato_sap = request.GET.get("contrato_sap", "").strip()
    try:
        mes = int(request.GET.get("mes", 0))
        ano = int(request.GET.get("ano", 0))
    except (TypeError, ValueError):
        mes = ano = 0

    if not contrato_sap or not mes or not ano:
        return Response({})

    qs = (
        ZSD033NLancamento.objects
        .filter(contrato_venda=contrato_sap, exercicio=ano, periodo=mes)
        .annotate(dia=ExtractDay("data_documento"))
        .values("dia")
        .annotate(volume=Sum("volume_m3"))
        .order_by("dia")
    )

    fator = 1.0
    try:
        info = ContratoVendaIndu.objects.values(
            "material_venda__unidade_medida",
            "material_venda_id",
            "contrato_jur_id",
        ).get(numero_contrato_sap=contrato_sap)
        if info["material_venda__unidade_medida"] == "TO":
            fobj = FatorConversaoFlorestal.objects.filter(
                material_venda_id=info["material_venda_id"],
                contrato_jur_id=info["contrato_jur_id"],
                ano=ano, mes=mes,
            ).first()
            if fobj:
                fator = fobj.fator_conversao
    except ContratoVendaIndu.DoesNotExist:
        pass

    result = {}
    for row in qs:
        if row["dia"] is not None:
            result[str(row["dia"])] = round((row["volume"] or 0) * fator, 3)

    return Response(result)


@api_view(["GET"])
def analise_zsd033n(request):
    """
    Análise dos romaneios ZSD033N com filtragem e subtotais. Paginado
    (limit/offset, igual core/views/kob1.py::dados) — a tabela tem ~47 mil
    linhas. Totais vêm de agregação no banco sobre TODOS os registros
    filtrados, não só a página atual.
    """
    data_inicio = request.GET.get("data_inicio")  # YYYY-MM-DD
    data_fim    = request.GET.get("data_fim")      # YYYY-MM-DD
    centro      = request.GET.get("centro")        # centro_vendedor
    cliente     = request.GET.get("cliente")       # bp_cliente
    material    = request.GET.get("material")      # material_codigo
    limit       = min(int(request.GET.get("limit", 500)), 2000)
    offset      = int(request.GET.get("offset", 0))

    qs = ZSD033NLancamento.objects.all()
    if data_inicio: qs = qs.filter(data_documento__gte=data_inicio)
    if data_fim:    qs = qs.filter(data_documento__lte=data_fim)
    if centro:      qs = qs.filter(centro_vendedor=centro)
    if cliente:     qs = qs.filter(bp_cliente=cliente)
    if material:    qs = qs.filter(material_codigo=material)

    # Totais sobre todos os registros filtrados (agregação no banco, não em Python)
    agg = qs.aggregate(volume_m3=Sum("volume_m3"), valor_total=Sum("valor_total"))
    total = qs.count()

    rows = list(
        qs.order_by("data_documento", "nr_romaneio").values(
            "nr_romaneio", "nr_documento", "contrato_venda", "referencia_cliente",
            "bp_cliente", "nome_cliente", "material_codigo", "material_descricao",
            "centro_vendedor", "volume_m3", "valor_unitario", "valor_total",
            "nr_nota_fiscal", "data_documento",
        )[offset : offset + limit]
    )

    for r in rows:
        r["data_documento"] = r["data_documento"].isoformat() if r["data_documento"] else None

    totais = {
        "volume_m3":   round(float(agg["volume_m3"]   or 0), 3),
        "valor_total": round(float(agg["valor_total"] or 0), 2),
    }

    return Response({
        "rows": rows, "totais": totais,
        "total": total, "offset": offset, "limit": limit,
    })


@api_view(["GET"])
def zsd033n_contratos(request):
    """
    Contratos de venda SAP únicos presentes no ZSD033N, cruzados com
    ContratoVendaIndu para indicar quais estão cadastrados no sistema.
    """
    from django.db.models import Count, Max

    data_inicio = request.GET.get("data_inicio")
    data_fim    = request.GET.get("data_fim")

    qs = ZSD033NLancamento.objects
    if data_inicio:
        qs = qs.filter(data_documento__gte=data_inicio)
    if data_fim:
        qs = qs.filter(data_documento__lte=data_fim)

    # Agrupar por contrato_venda
    zsd_rows = (
        qs
        .values("contrato_venda")
        .annotate(
            volume=Sum("volume_m3"),
            lancamentos=Count("nr_romaneio"),
            material=Max("material_descricao"),
            zsd_cliente=Max("nome_cliente"),
            zsd_centro=Max("centro_vendedor"),
        )
        .order_by("contrato_venda")
    )

    # Indexar ContratoVendaIndu por numero_contrato_sap
    cadastrados = {}
    for c in ContratoVendaIndu.objects.select_related(
        "cliente", "contrato_jur", "contrato_compra"
    ):
        if not c.numero_contrato_sap:
            continue
        jur_num = (
            c.contrato_jur.numero_jur  if c.contrato_jur_id  else
            c.contrato_compra.numero_jur if c.contrato_compra_id else None
        )
        fazenda = (
            c.contrato_jur.fazenda  if c.contrato_jur_id  else
            c.contrato_compra.fazenda if c.contrato_compra_id else None
        )
        cadastrados[c.numero_contrato_sap] = {
            "cliente": c.cliente.nome if c.cliente_id else None,
            "jur":     jur_num,
            "fazenda": fazenda,
            "centro":  c.centro,
        }

    result = []
    for row in zsd_rows:
        sap  = row["contrato_venda"]
        info = cadastrados.get(sap)
        result.append({
            "contrato_venda": sap,
            "volume":         round(float(row["volume"] or 0), 3),
            "lancamentos":    row["lancamentos"],
            "material":       row["material"],
            "cadastrado":     info is not None,
            "cliente":        info["cliente"] if info else row["zsd_cliente"],
            "jur":            info["jur"]     if info else None,
            "fazenda":        info["fazenda"] if info else None,
            "centro":         info["centro"]  if info else row["zsd_centro"],
        })

    return Response(result)


@api_view(["GET"])
def zcp015_pedidos_nao_cadastrados(request):
    """
    Pedidos (contrato_compra) únicos presentes no ZCP015, cruzados com
    PedidoFilho.numero_pedido pra indicar quais estão cadastrados no sistema
    — mesmo padrão de zsd033n_contratos (Análises → ZSD033N → Contratos de
    Venda), adaptado pra Pedidos de compra do ZCP015. Mesmos filtros de
    analise_zcp015 (exercicio/periodo/filial/fornecedor/material) — não usa
    _zcp015_filtrar (romaneios.py) porque esse só cobre período, e aqui
    também filtramos por filial/fornecedor/material.
    """
    from django.db.models import Count, Max

    exercicio  = request.GET.get("exercicio")
    periodo    = request.GET.get("periodo")
    filial     = request.GET.get("filial")      # filial_destino
    fornecedor = request.GET.get("fornecedor")  # bp_fornecedor
    material   = request.GET.get("material")    # material_codigo

    qs = ZCP015Lancamento.objects.all()
    if exercicio:  qs = qs.filter(exercicio=int(exercicio))
    if periodo:    qs = qs.filter(periodo=int(periodo))
    if filial:     qs = qs.filter(filial_destino=filial)
    if fornecedor: qs = qs.filter(bp_fornecedor=fornecedor)
    if material:   qs = qs.filter(material_codigo=material)

    zcp_rows = (
        qs
        .values("contrato_compra")
        .annotate(
            volume=Sum("volume_m3"),
            lancamentos=Count("nr_romaneio"),
            material=Max("material_descricao"),
            zcp_fornecedor=Max("nome_fornecedor"),
            zcp_filial=Max("filial_destino"),
        )
        .order_by("contrato_compra")
    )

    # Indexar PedidoFilho por numero_pedido — se o mesmo número estiver
    # cadastrado em mais de um PedidoFilho (ordem SAP compartilhada entre
    # pedidos/contratos, ver core/views/projecoes.py::_realizado_bulk), o
    # último encontrado vence; aqui só interessa "existe cadastro" + dados
    # de exibição, não a atribuição fina que _realizado_bulk resolve.
    cadastrados = {}
    for p in (PedidoFilho.objects.select_related("contrato__fornecedor")
              .exclude(numero_pedido__isnull=True).exclude(numero_pedido="")):
        cadastrados[p.numero_pedido] = {
            "fornecedor": p.contrato.fornecedor.nome,
            "jur":        p.contrato.numero_jur,
            "fazenda":    p.contrato.fazenda,
            "filial":     p.filial,
        }

    result = []
    for row in zcp_rows:
        pedido = row["contrato_compra"]
        info   = cadastrados.get(pedido)
        result.append({
            "pedido":      pedido,
            "volume":      round(float(row["volume"] or 0), 3),
            "lancamentos": row["lancamentos"],
            "material":    row["material"],
            "cadastrado":  info is not None,
            "fornecedor":  info["fornecedor"] if info else row["zcp_fornecedor"],
            "jur":         info["jur"]        if info else None,
            "fazenda":     info["fazenda"]    if info else None,
            "filial":      info["filial"]     if info else row["zcp_filial"],
        })

    return Response(result)
