"""
Motor de cálculo de bonificação por contrato.

Regras:
  MENSAL            → bonus no mês se SUM(vol_todas_filiais_mes) >= meta_volume_bonus
  VOLUME_ACUMULADO  → bonus a cada vez que o acumulado cruza meta_volume_bonus (zera após)
  FIM_CONTRATO      → bonus no último mês com volume se total >= quantidade_contrato

O preço é preco_bonificacao do contrato (igual para todas as filiais).
A distribuição por filial é proporcional ao volume de cada filial.

Retorna: dict[(pedido_filho_id, mes, ano)] = valor_bonus_rs_por_m3
  onde valor_bonus_rs_por_m3 é o R$/m³ de bonificação a ser somado ao custo do pedido
"""

from datetime import date as _date


def calcular_bonus(contrato, pedidos_do_contrato, proj_map, meses_fy,
                    pids_completo=None, proj_completo=None):
    """
    contrato           : instância de Contrato
    pedidos_do_contrato: lista de PedidoFilho do contrato
    proj_map           : dict[(pedido_filho_id, mes, ano)] = volume_m3
    meses_fy           : lista de (mes, ano)
    pids_completo/proj_completo: pré-carregados em bloco por
        `montar_bonus_map` para VOLUME_ACUMULADO/FIM_CONTRATO (evita 1 query
        de PedidoFilho + 1 de Projecao por contrato) — opcionais, None faz
        as funções de baixo buscarem sozinhas (usado pelos testes que chamam
        calcular_bonus diretamente, fora de montar_bonus_map).

    Retorna dict[(pedido_filho_id, mes, ano)] = preco_bonus_distribuido (R$/m³)
    """
    if not contrato.tem_bonificacao:
        return {}
    if not contrato.tipo_bonificacao or not contrato.preco_bonificacao:
        return {}

    # Vínculo de filiais (Contrato.filiais_bonificacao): quando preenchido, só
    # o volume dessas filiais entra na apuração da meta e só elas recebem
    # bônus. Vazio = todas — comportamento padrão e retrocompatível.
    #
    # Isto cobre MENSAL, que é o único que apura sobre a lista recebida.
    # VOLUME_ACUMULADO e FIM_CONTRATO ignoram esta lista e refazem o conjunto a
    # partir do histórico completo do contrato — neles o corte está em
    # _pids_bonus_do_contrato. NÃO retornar cedo com a lista vazia por isso:
    # com a tela filtrada numa filial fora do vínculo, `pedidos_do_contrato`
    # fica vazio mas os dois tipos históricos ainda têm o que apurar.
    fb = contrato.filiais_bonus
    if fb is not None:
        pedidos_do_contrato = [p for p in pedidos_do_contrato if (p.filial or "") in fb]

    tipo       = contrato.tipo_bonificacao
    meta       = contrato.meta_volume_bonus or 0.0
    preco_bon  = contrato.preco_bonificacao
    pids       = [p.id for p in pedidos_do_contrato]
    resultado  = {}

    if tipo == "MENSAL":
        resultado = _bonus_mensal(pids, proj_map, meses_fy, meta, preco_bon)

    elif tipo == "VOLUME_ACUMULADO":
        resultado = _bonus_volume_acumulado(contrato, meta, preco_bon, pids_completo, proj_completo)

    elif tipo == "FIM_CONTRATO":
        qtd_ct = contrato.quantidade_contrato or 0.0
        resultado = _bonus_fim_contrato(contrato, qtd_ct, preco_bon, pids_completo, proj_completo)

    return resultado


def _vol_contrato_mes(pids, proj_map, mes, ano):
    """Volume total do contrato (todas as filiais) em um mês."""
    return sum(proj_map.get((pid, mes, ano), 0.0) for pid in pids)


def _distribuir(pids, proj_map, mes, ano, valor_total_rs):
    """
    Distribui valor_total_rs proporcionalmente por filial no mês.
    Retorna dict[(pid, mes, ano)] = R$/m³ (bonus por m³ para aquele pedido)
    """
    vols = {pid: proj_map.get((pid, mes, ano), 0.0) for pid in pids}
    total_vol = sum(vols.values())
    if total_vol <= 0:
        return {}
    result = {}
    for pid, vol in vols.items():
        if vol > 0:
            # R$/m³ = valor_total_rs × (vol_filial / vol_total) / vol_filial
            #       = valor_total_rs / vol_total
            result[(pid, mes, ano)] = valor_total_rs / total_vol
    return result


def _bonus_mensal(pids, proj_map, meses_fy, meta, preco_bon):
    """Bonus no mês se vol_contrato >= meta."""
    resultado = {}
    for mes, ano in meses_fy:
        vol_ct = _vol_contrato_mes(pids, proj_map, mes, ano)
        if meta > 0 and vol_ct >= meta:
            # valor total do bonus = preco_bon × vol_contrato
            # distribuído por filial → R$/m³ = preco_bon (uniforme)
            for pid in pids:
                vol = proj_map.get((pid, mes, ano), 0.0)
                if vol > 0:
                    resultado[(pid, mes, ano)] = preco_bon
    return resultado


def _pids_bonus_do_contrato(contrato, pids_completo=None):
    """
    Ids dos PedidoFilho que entram na apuração do bônus deste contrato: todos,
    ou só os das filiais vinculadas (Contrato.filiais_bonificacao).

    `pids_completo`, quando vem de `montar_bonus_map`, JÁ chega filtrado — lá a
    filial sai de graça na mesma query em bloco. O ramo None é o das chamadas
    isoladas (testes, `calcular_bonus` fora de `montar_bonus_map`) e é o único
    que precisa da cláusula filial__in.

    Os dois ramos TÊM de dar o mesmo conjunto: se só um filtrasse, o bônus
    passaria a depender de quem chamou, e os testes que chamam calcular_bonus
    direto divergiriam da tela.
    """
    from core.models import PedidoFilho
    if pids_completo is not None:
        return list(pids_completo)
    qs = PedidoFilho.objects.filter(contrato_id=contrato.id)
    fb = contrato.filiais_bonus
    if fb is not None:
        qs = qs.filter(filial__in=fb)
    return list(qs.values_list("id", flat=True))


def _projecao_completa_ajustada_por_zcp015(contrato, pids=None, proj_completo=None):
    """
    Monta (pids, proj_map, todos_meses) com TODO o histórico de Projecao do
    contrato — todas as safras, não só a exibida na tela — e, nos meses já
    passados, substitui o volume projetado pelo efetivamente recebido via
    ZCP015 (não KOB1: mesma fonte usada em todo o resto do sistema para
    Entregue/Saldo/Saldo Projetado, ver romaneios.py::entregue_por_contrato_id).

    `pids`/`proj_completo`, quando informados por `montar_bonus_map`, já
    vêm de uma busca em bloco pra todos os contratos com bônus de uma vez
    (`proj_completo` é o dict global — filtra localmente pelos `pids` deste
    contrato, sem query nova); None faz esta função buscar sozinha (usado
    quando chamada isolada, ex. testes).

    Em ambos os casos os pids saem de `_pids_bonus_do_contrato`, que aplica o
    vínculo de filiais da bonificação — daí este caminho histórico respeitar o
    vínculo sem nenhuma outra mudança abaixo.
    """
    from core.models import Projecao
    from core.views.romaneios import zcp015_entregue_por_pedido_mes  # import tardio: evita ciclo

    pids = _pids_bonus_do_contrato(contrato, pids)
    if not pids:
        return pids, {}, []

    if proj_completo is None:
        proj_map = {
            (p.pedido_filho_id, p.mes, p.ano): p.volume_m3
            for p in Projecao.objects.filter(pedido_filho_id__in=pids)
        }
    else:
        pids_set = set(pids)
        proj_map = {k: v for k, v in proj_completo.items() if k[0] in pids_set}
    todos_meses = sorted({(m, a) for (_, m, a) in proj_map.keys()}, key=lambda t: (t[1], t[0]))
    if not todos_meses:
        return pids, proj_map, todos_meses

    hoje = _date.today()
    zcp015_map = zcp015_entregue_por_pedido_mes(pids, todos_meses)
    for pid, mes, ano in list(proj_map.keys()):
        if _date(ano, mes, 1) < _date(hoje.year, hoje.month, 1):
            v = zcp015_map.get((pid, mes, ano))
            if v is not None:
                proj_map[(pid, mes, ano)] = v
    return pids, proj_map, todos_meses


def _bonus_volume_acumulado(contrato, meta, preco_bon, pids_completo=None, proj_completo=None):
    """
    Bonus a cada vez que o acumulado do contrato (ZCP015 já recebido nos
    meses passados + projeção cadastrada nos demais, em TODO o histórico do
    contrato) cruza meta_volume_bonus. Zera após cada disparo.

    Roda sobre o histórico completo do contrato, não sobre o `meses_fy` da
    chamada (uma safra por vez): o acumulado não pode "recomeçar do zero" a
    cada troca de safra exibida na tela — senão um disparo que só ocorre ao
    cruzar de uma safra para a próxima (ex.: acumulado chega a 18.890 em
    mar/27, fim da safra 2026, e só cruza a meta de 20.000 em abr/27, já na
    safra 2027) nunca seria calculado.
    """
    if meta <= 0:
        return {}

    pids, proj_map, todos_meses = _projecao_completa_ajustada_por_zcp015(
        contrato, pids_completo, proj_completo)
    if not todos_meses:
        return {}

    resultado    = {}
    acumulado    = 0.0
    ultimo_bonus = 0.0  # acumulado no último disparo

    for mes, ano in todos_meses:
        vol_ct = _vol_contrato_mes(pids, proj_map, mes, ano)
        acumulado += vol_ct

        # Quantas vezes cruzou a meta desde o último disparo?
        vol_desde_ultimo = acumulado - ultimo_bonus
        disparos = int(vol_desde_ultimo // meta)

        if disparos > 0:
            # Registrar bonus neste mês — distribuir por filial
            # valor total = preco_bon × vol_ct (do mês do disparo)
            distrib = _distribuir(pids, proj_map, mes, ano,
                                  preco_bon * vol_ct * disparos)
            # converte R$ total em R$/m³
            for pid in pids:
                vol = proj_map.get((pid, mes, ano), 0.0)
                if vol > 0:
                    total_rs = distrib.get((pid, mes, ano), 0.0) * vol
                    resultado[(pid, mes, ano)] = total_rs / vol  # = preco_bon × disparos
            ultimo_bonus += meta * disparos

    return resultado


def _aplicar_realizado(proj_map, real_map, meses, pids, hoje):
    """Substitui volume projetado por realizado (KOB1 MATERIAL) nos meses passados."""
    resultado = dict(proj_map)
    for mes, ano in meses:
        if _date(ano, mes, 1) < _date(hoje.year, hoje.month, 1):
            for pid in pids:
                vr = real_map.get((pid, "MATERIAL", mes, ano))
                if vr and vr[0] > 0:
                    resultado[(pid, mes, ano)] = vr[0]
    return resultado


def _bonus_fim_contrato(contrato, qtd_contrato, preco_bon, pids_completo=None, proj_completo=None):
    """
    Bonus de fim de contrato: soma Entregue (ZCP015 — mesma fonte usada em
    todo o resto do sistema para Saldo/Saldo Projetado, ver
    core/views/romaneios.py::entregue_por_contrato_id) + a projeção futura
    ainda cadastrada (qualquer safra, mês atual em diante — mesma soma que
    já zera o "Saldo Projetado" exibido na tela). Não usa o realizado do
    KOB1: o apontamento de custo pode ficar defasado em relação ao romaneio
    de entrada (ZCP015), atrasando o bônus mesmo quando a tela já mostra o
    contrato com saldo projetado zerado. Quando o total atinge
    quantidade_contrato, o valor do bônus é preco_bonificacao × esse total
    (não só o volume do mês de fechamento), lançado de uma vez no último mês
    com volume projetado (usado só para ratear entre as filiais do mês).

    `pids_completo`/`proj_completo`: ver `_projecao_completa_ajustada_por_zcp015`
    — evita 1 query de PedidoFilho + 1 de Projecao por contrato quando vem
    de `montar_bonus_map` (já buscadas em bloco pra todos os contratos).
    """
    from core.models import Projecao
    # imports tardios: evitam ciclo
    from core.views.romaneios import (entregue_por_contrato_id,
                                      entregue_por_contrato_e_filial_id)
    from core.views.projecoes import (projecao_futura_por_contrato_id,
                                      projecao_futura_por_contrato_e_filial_id)

    if qtd_contrato <= 0:
        return {}

    # Portão: com vínculo de filiais, só o entregue/projetado dessas filiais
    # conta. Os mapas abertos são cacheados com chave fixa, igual aos por
    # contrato — o lookup continua O(1), sem query nova por contrato.
    #
    # `qtd_contrato` NÃO é rateada: continua sendo a do contrato inteiro, por
    # coerência com meta_volume_bonus. Consequência: um FIM_CONTRATO com
    # vínculo pode nunca atingir, e isso está no help_text do campo.
    fb = contrato.filiais_bonus
    if fb is None:
        entregue = entregue_por_contrato_id().get(contrato.id, 0.0)
        qtde_projecao_futura = projecao_futura_por_contrato_id().get(contrato.id, 0.0)
    else:
        entregue = sum(v for f, v in entregue_por_contrato_e_filial_id()
                       .get(contrato.id, {}).items() if f in fb)
        qtde_projecao_futura = sum(v for f, v in projecao_futura_por_contrato_e_filial_id()
                                   .get(contrato.id, {}).items() if f in fb)
    total = entregue + qtde_projecao_futura
    if total < qtd_contrato:
        return {}

    pids = _pids_bonus_do_contrato(contrato, pids_completo)
    if not pids:
        return {}

    if proj_completo is None:
        proj_map_completo = {
            (p.pedido_filho_id, p.mes, p.ano): p.volume_m3
            for p in Projecao.objects.filter(pedido_filho_id__in=pids)
        }
    else:
        pids_set = set(pids)
        proj_map_completo = {k: v for k, v in proj_completo.items() if k[0] in pids_set}
    todos_meses = sorted(
        {(m, a) for (_, m, a) in proj_map_completo.keys()},
        key=lambda t: (t[1], t[0]),
    )
    if not todos_meses:
        return {}

    # Encontrar o último mês com volume projetado, só para ratear o bônus
    # proporcionalmente entre as filiais que têm volume nesse mês.
    ultimo_mes = ultimo_ano = None
    for mes, ano in reversed(todos_meses):
        if _vol_contrato_mes(pids, proj_map_completo, mes, ano) > 0:
            ultimo_mes, ultimo_ano = mes, ano
            break

    if ultimo_mes is None:
        return {}

    valor_total_rs = preco_bon * total
    return _distribuir(pids, proj_map_completo, ultimo_mes, ultimo_ano, valor_total_rs)


def entregue_mensal_do_contrato(contrato, entregue_por_filial_map):
    """
    Colapsa o mapa (contrato_id, filial, mes, ano) de
    romaneios.py::entregue_por_contrato_filial_e_mes_filtrado no
    (contrato_id, mes, ano) que `calcular_bonus_calculado` e
    `calcular_bonus_calculado_por_mes` esperam — somando SÓ as filiais
    vinculadas à bonificação (todas, quando não há vínculo).

    É o ÚNICO ponto de entrada do vínculo no caminho do bônus "calculado": os
    dois endpoints trocam uma linha e tudo que consome esses endpoints — aba
    Bonificação, relatório do fornecedor, PDF, XLSX, cards e e-mail de
    fechamento — herda o vínculo sem alteração nenhuma.

    Devolve já restrito a UM contrato, o que também é mais rápido: antes cada
    contrato varria o mapa global inteiro dentro das duas funções.
    """
    fb = contrato.filiais_bonus
    resultado = {}
    for (cid, filial, mes, ano), vol in entregue_por_filial_map.items():
        if cid != contrato.id:
            continue
        if fb is not None and (filial or "") not in fb:
            continue
        chave = (cid, mes, ano)
        resultado[chave] = resultado.get(chave, 0.0) + vol
    return resultado


def _meses_do_contrato(contrato, mapa):
    """Chaves de `mapa` deste contrato, em ordem cronológica."""
    return sorted((chave for chave in mapa if chave[0] == contrato.id),
                  key=lambda k: (k[2], k[1]))


def calcular_bonus_calculado(contrato, entregue_mensal_map, historico_map=None):
    """
    Bônus "calculado" de um contrato: **preço de bonificação × volume REALMENTE
    ENTREGUE** (ZCP015/romaneio) — nunca KOB1/Projecao/projeção futura. Usado na
    aba Bonificação de Gestão de Contratos
    (core/views/contratos.py::bonus_calculado); independente do bônus
    dinâmico/projetado de `montar_bonus_map` (Projeção de Compra/Análises).

    A MESMA fórmula para os TRÊS tipos (decisão do usuário, 01/10/2026: "os não
    atingidos devem calcular bônus"). Antes só FIM_CONTRATO era linear; MENSAL
    só pagava no mês que batia a meta e VOLUME_ACUMULADO só no mês que cruzava
    um bloco, então contrato que entregou sem bater nada aparecia com R$ 0,00.

    **A meta e a quantidade do contrato não entram mais no VALOR — só no
    STATUS** ("Atingiu", ver `calcular_bonus_calculado_por_mes`). Consequência
    assumida: o bônus exibido é o que está ACUMULANDO, não o que já é devido;
    quem precisa dessa distinção lê o status.

    entregue_mensal_map: dict[(contrato_id, mes, ano)] -> volume entregue
        naquele mês, já restrito às filiais vinculadas à bonificação (todas,
        quando não há vínculo) — ver `entregue_mensal_do_contrato`. Vem pronto
        de quem chama; esta função não faz query.

    historico_map: aceito por simetria com `calcular_bonus_calculado_por_mes`,
        que precisa dele para o STATUS. O valor é linear e não depende de
        histórico nenhum.
    """
    if not contrato.tem_bonificacao or not contrato.tipo_bonificacao or not contrato.preco_bonificacao:
        return 0.0
    return contrato.preco_bonificacao * sum(
        entregue_mensal_map[chave]
        for chave in _meses_do_contrato(contrato, entregue_mensal_map))


def calcular_bonus_calculado_por_mes(contrato, entregue_mensal_map,
                                     historico_map=None):
    """
    Mesma fórmula de `calcular_bonus_calculado`, registrando o resultado de
    CADA mês em vez do total — usado pela quebra por mês da aba Bonificação.
    Retorna {(mes, ano): {"entregue": float, "bonus": float, "atingiu": bool}},
    um item por mês presente em entregue_mensal_map, em ordem cronológica.

    O BÔNUS é preço × entregue do mês, igual para os três tipos. O que varia
    entre eles é só o "atingiu":

      MENSAL            o volume DO MÊS bate a meta
      VOLUME_ACUMULADO  o acumulado cruzou um bloco de `meta` NESTE mês
      FIM_CONTRATO      o acumulado já alcançou `quantidade_contrato`

    `historico_map` (o mesmo mapa sem filtro de período) é obrigatório para os
    dois últimos estarem certos: o acumulado é do CONTRATO, não da janela que a
    tela está filtrando. Sem ele, selecionar um mês reiniciava a contagem do
    zero e nenhuma meta era cruzada — era o bug de 01/10/2026, em que os 5
    contratos VOLUME_ACUMULADO somavam R$ 2,78 mi no histórico e R$ 0,00 com o
    mês corrente selecionado. None mantém o comportamento de acumular só o que
    recebeu, correto quando não há filtro (os dois mapas são o mesmo).
    """
    if not contrato.tem_bonificacao or not contrato.tipo_bonificacao or not contrato.preco_bonificacao:
        return {}

    tipo = contrato.tipo_bonificacao
    preco_bon = contrato.preco_bonificacao
    meta = contrato.meta_volume_bonus or 0.0
    qtd_contrato = contrato.quantidade_contrato or 0.0

    janela = {(k[1], k[2]) for k in _meses_do_contrato(contrato, entregue_mensal_map)}
    base = historico_map if historico_map is not None else entregue_mensal_map

    resultado = {}
    acumulado = 0.0
    ultimo_bonus = 0.0
    for chave in _meses_do_contrato(contrato, base):
        acumulado += base[chave]

        # O estado do acumulado avança SEMPRE, inclusive em meses fora da
        # janela — senão o mesmo volume cruzaria a meta de novo quando o filtro
        # mudasse.
        disparou = False
        if tipo == "VOLUME_ACUMULADO" and meta > 0:
            disparos = int((acumulado - ultimo_bonus) // meta)
            if disparos > 0:
                disparou = True
                ultimo_bonus += meta * disparos

        mes_ano = (chave[1], chave[2])
        if mes_ano not in janela:
            continue

        # `entregue` sai da JANELA: é o volume que a tela está mostrando, e
        # fora dela o mapa filtrado pode nem ter o mês.
        vol_mes = entregue_mensal_map.get((contrato.id, chave[1], chave[2]),
                                          base[chave])
        if tipo == "MENSAL":
            atingiu = meta > 0 and vol_mes >= meta
        elif tipo == "VOLUME_ACUMULADO":
            atingiu = disparou
        else:                                    # FIM_CONTRATO
            atingiu = qtd_contrato > 0 and acumulado >= qtd_contrato

        resultado[mes_ano] = {
            "entregue": vol_mes,
            "bonus": preco_bon * vol_mes,
            "atingiu": atingiu,
        }
    return resultado


def montar_bonus_map(pedidos, proj_map, real_map, meses_fy):
    """
    Monta o mapa (pedido_filho_id, mes, ano) -> R$/m³ de bonificação para uma lista
    de pedidos, agrupando por contrato. Usa o volume REALIZADO (KOB1 MATERIAL) no
    lugar do projetado para meses passados — mesma regra de "projeção" usada em
    todo o resto do sistema. Fonte única para Projeção de Compra e Gestão de Custos
    calcularem bonificação de forma idêntica.
    """
    from core.models import Contrato, PedidoFilho, Projecao

    hoje = _date.today()
    pids = list({p.id for p in pedidos})
    proj_map_bonus = _aplicar_realizado(proj_map, real_map, meses_fy, pids, hoje)

    pedidos_por_contrato = {}
    for p in pedidos:
        pedidos_por_contrato.setdefault(p.contrato_id, []).append(p)

    bonus_map = {}
    contratos_obj = {ct.id: ct for ct in Contrato.objects.filter(id__in=list(pedidos_por_contrato.keys()))}

    # FIM_CONTRATO/VOLUME_ACUMULADO precisam do histórico COMPLETO do
    # contrato (todas as filiais/safras, não só os `pedidos` exibidos na
    # tela — ver _projecao_completa_ajustada_por_zcp015) — busca tudo em
    # bloco de uma vez em vez de 1 query de PedidoFilho + 1 de Projecao POR
    # contrato (antes desta otimização: até ~4 queries × contrato).
    contratos_hist_completo = [
        cid for cid, ct in contratos_obj.items()
        if ct.tem_bonificacao and ct.tipo_bonificacao in ("FIM_CONTRATO", "VOLUME_ACUMULADO")
    ]
    # Seed com lista vazia: contrato cujas filiais foram TODAS excluídas pelo
    # vínculo precisa chegar em calcular_bonus com [] e não com None — None cai
    # no ramo de query de _pids_bonus_do_contrato e gasta uma query para
    # descobrir o mesmo vazio.
    pids_por_contrato_completo = {cid: [] for cid in contratos_hist_completo}
    proj_completo_global = {}
    if contratos_hist_completo:
        # A filial sai de graça na mesma query em bloco — é o único lugar do
        # motor onde aplicar o vínculo não custa nada.
        filiais_bonus = {cid: contratos_obj[cid].filiais_bonus for cid in contratos_hist_completo}
        for pid, cid, filial in PedidoFilho.objects.filter(
            contrato_id__in=contratos_hist_completo
        ).values_list("id", "contrato_id", "filial"):
            fb = filiais_bonus.get(cid)
            if fb is not None and (filial or "") not in fb:
                continue          # filial fora do vínculo de bônus do contrato
            pids_por_contrato_completo.setdefault(cid, []).append(pid)
        todos_pids_completo = [pid for lst in pids_por_contrato_completo.values() for pid in lst]
        if todos_pids_completo:
            proj_completo_global = {
                (pid, mes, ano): vol
                for pid, mes, ano, vol in Projecao.objects.filter(
                    pedido_filho_id__in=todos_pids_completo
                ).values_list("pedido_filho_id", "mes", "ano", "volume_m3")
            }

    for cid, peds in pedidos_por_contrato.items():
        ct = contratos_obj.get(cid)
        if ct and ct.tem_bonificacao:
            bonus_map.update(calcular_bonus(
                ct, peds, proj_map_bonus, meses_fy,
                pids_completo=pids_por_contrato_completo.get(cid),
                proj_completo=proj_completo_global or None,
            ))
    return bonus_map
