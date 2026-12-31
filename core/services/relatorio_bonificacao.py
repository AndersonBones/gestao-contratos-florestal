"""
Árvore de dados do relatório de Bonificação por fornecedor.

Estrutura, espelhando o layout de 2 tabelas:

    RelatorioBonificacao
      contratos[]  ....................... Tabela 1 (um contrato com bônus por linha)
        meses[]  ......................... Tabela 2 (quebra por mês)
          filiais[]
            pedidos[]

Diferença de negócio em relação ao Faturamento: aqui o **período faz parte da
apuração**. Um contrato MENSAL só gera bônus nos meses em que a meta foi batida,
e VOLUME_ACUMULADO só quando o acumulado cruza a meta — então tanto a linha do
contrato quanto a quebra respeitam o Mês/Ano do filtro, e não há "histórico
completo" separado como na Tabela 1 do Faturamento.

REGRA CRÍTICA — o rateio do bônus por filial/pedido é feito MÊS A MÊS, nunca
pela participação no total do período. O bônus não vem quebrado por filial do
backend (`entregue_por_contrato_e_mes_filtrado` agrupa por contrato/mês), então
é rateado pelo volume entregue; e ratear pelo período inteiro distribui valor
para filiais que entregaram em meses SEM bônus nenhum. Bug real já observado:
dava R$512,82/R$487,18 para duas filiais quando o correto era R$100/R$900.
"""
from dataclasses import dataclass, field

from core.services.relatorio_faturamento import _request


# `atingiu_meta` existia aqui e derivava o status do VALOR do bônus
# ("bonus > 0" nos tipos não-FIM_CONTRATO). Saiu em 01/10/2026, quando o bônus
# passou a ser linear (preço × entregue) para os três tipos: qualquer entrega
# passaria a gerar valor, e o badge diria "Atingiu" para todo mundo.
#
# O veredito agora vem dos MESES, onde core/views/bonus_engine.py::
# calcular_bonus_calculado_por_mes aplica a regra de cada tipo — ver
# ContratoBonusNo.atingiu.


@dataclass
class PedidoBonusNo:
    numero_pedido: str
    filial: str
    entregue: float
    peso_nf: float
    bonus: float          # rateio do bônus DO MÊS, proporcional ao volume
    # False quando a filial está FORA do vínculo de bonificação do contrato
    # (Contrato.filiais_bonificacao): o volume entregue continua real e
    # aparece, mas o bônus é zero. Ver _montar_meses.
    no_bonus: bool = True


@dataclass
class FilialBonusNo:
    codigo: str
    nome: str
    entregue: float
    peso_nf: float
    bonus: float
    pedidos: list = field(default_factory=list)
    no_bonus: bool = True

    @property
    def rotulo(self) -> str:
        return f"{self.codigo} - {self.nome}" if self.nome else (self.codigo or "-")


@dataclass
class MesBonusNo:
    mes: int
    ano: int
    entregue: float
    bonus: float
    atingiu: bool
    filiais: list = field(default_factory=list)

    @property
    def rotulo(self) -> str:
        return f"{self.mes:02d}/{self.ano}"


def netar(bruto, aliquota):
    """
    Desconta a alíquota de um valor bruto: `bruto × (1 - alíquota)`.

    Primeira função de netagem do projeto — até aqui a conta era sempre solta
    inline (core/views/projecoes.py::_custo_mes_pedido, projecoes.js). Só o
    caminho inverso tinha utilitário, e duplicado (`_grossup` em projecoes.py,
    `_bruto_equiv` em analises.py).

    Alíquota fora de [0, 1) devolve o BRUTO, mesma guarda de `_grossup`: um
    cadastro com 1.0 ou mais produziria zero ou valor negativo, que é pior que
    mostrar o bruto — o erro fica visível em vez de virar um número plausível.
    `None` cai no mesmo caminho.
    """
    try:
        a = float(aliquota)
    except (TypeError, ValueError):
        return bruto
    return bruto * (1 - a) if 0 <= a < 1 else bruto


# -- Cadências -----------------------------------------------------------------
# Tipos em que o pedido diz qual cadência cobre (PedidoFilho.cadencia_bonus).
# FIM_CONTRATO entrou em 22/12/2026, a pedido do usuário ("igual ao A cada N"):
# cada cadência é um ciclo do contrato, com a quantidade contratada de meta.
TIPOS_COM_CADENCIA = ("VOLUME_ACUMULADO", "FIM_CONTRATO")


def ler_cadencias(valor):
    """Filtro "cadencias" da tela ("1,2,0") -> {1, 2, 0}; 0 = sem cadência.
    Vazio ou inválido = None (sem filtro)."""
    nums = set()
    for parte in str(valor or "").split(","):
        parte = parte.strip()
        if parte.isdigit():
            nums.add(int(parte))
    return nums or None


def tamanhos_cadencia(c):
    """{número: tamanho} dos blocos de um VOLUME_ACUMULADO (quantidade/meta;
    sobra vira um bloco final menor). Vazio nos outros tipos."""
    tamanhos = {}
    if c.tipo_bonificacao != "VOLUME_ACUMULADO":
        return tamanhos
    meta = float(c.meta_volume_bonus or 0.0)
    qtd = float(c.quantidade_contrato or 0.0)
    if meta > 0 and qtd > 0:
        inteiras = int(qtd // meta)
        for i in range(1, inteiras + 1):
            tamanhos[i] = meta
        resto = qtd - inteiras * meta
        if resto > 0.0001:
            tamanhos[inteiras + 1] = resto
    return tamanhos


def cadencia_do_pedido(c, p, tamanhos=None):
    """Cadência que o pedido cobre, 0 = sem cadência. No VOLUME_ACUMULADO, nº
    fora dos blocos do contrato conta como sem cadência (erro de cadastro, ver
    _montar_cadencias); no FIM_CONTRATO não há blocos calculados, vale o nº."""
    n = p.cadencia_bonus or 0
    if c.tipo_bonificacao == "VOLUME_ACUMULADO":
        tamanhos = tamanhos_cadencia(c) if tamanhos is None else tamanhos
        return n if n in tamanhos else 0
    return n


def _na_cadencia(c, p, cad_filtro):
    """O pedido entra no filtro de cadências? Tipo sem cadência (MENSAL) não é
    recortado: o filtro é só dos dois tipos que têm."""
    if not cad_filtro or c.tipo_bonificacao not in TIPOS_COM_CADENCIA:
        return True
    return cadencia_do_pedido(c, p) in cad_filtro


@dataclass
class CadenciaBonusNo:
    """
    Um bloco de bônus de um contrato VOLUME_ACUMULADO.

    O contrato vale `quantidade_contrato` e o bônus dispara a cada
    `meta_volume_bonus`, então ele se divide em quantidade/meta blocos — p.ex.
    100.000 com meta 25.000 são 4 cadências de 25.000. Cada pedido cobre um
    bloco (PedidoFilho.cadencia_bonus).

    `numero=0` é a linha "Sem cadência": os pedidos ainda não atribuídos. Ela
    existe para o volume deles não sumir da tela — sem isso, a soma da tabela
    deixaria de bater com a linha do contrato e ninguém saberia por quê.

    VOLUMES DE VIDA INTEIRA, de propósito: a cadência é a estrutura do
    contrato, não um recorte de período (decisão do usuário, 02/10/2026).
    Consequência assumida: com filtro de mês, o bônus daqui diverge do bônus da
    linha do contrato, que é do período — por isso o cabeçalho da tabela diz
    que ela é do contrato inteiro.
    """
    numero: int
    volume: float               # tamanho do bloco (a meta); 0 na linha "sem cadência"
    entregue: float
    peso_nf: float
    bonus: float
    aliquota: float = 0.0
    pedidos: list = field(default_factory=list)

    @property
    def rotulo(self) -> str:
        return f"{self.numero}ª Cadência" if self.numero else "Sem cadência"

    @property
    def bonus_net(self) -> float:
        return netar(self.bonus, self.aliquota)

    @property
    def atingiu(self) -> bool:
        """O bloco foi completado. `volume=0` (sem cadência) nunca atinge."""
        return self.volume > 0 and self.entregue >= self.volume


@dataclass
class ContratoBonusNo:
    contrato_id: int
    fornecedor_id: int          # usado na checagem de vazamento entre fornecedores
    numero_jur: str
    numero_contrato: str
    fazenda: str
    material: str
    unidade: str
    tipo_bonificacao: str
    preco_bonificacao: float
    quantidade_contrato: float
    meta_volume_bonus: float
    entregue: float
    peso_nf: float
    bonus: float
    # Alíquota do BÔNUS (Contrato.aliquota_elemento("BONIFICACAO"), que é a
    # `aliquota_base` — só MATERIAL usa a efetiva). Guardada AQUI porque o
    # objeto Contrato não sobrevive à montagem da árvore, e sem ela nenhum
    # renderizador consegue netar.
    #
    # Guardar a alíquota, e não um `bonus_net` em cada nó: mês, filial e pedido
    # derivam dela no renderizador (`_tabela_bonus_meses` recebe este nó), e um
    # valor derivado gravado em quatro níveis divergiria no primeiro ajuste.
    aliquota: float = 0.0
    meses: list = field(default_factory=list)
    # Só em VOLUME_ACUMULADO: a divisão do contrato em blocos de bônus, que
    # SUBSTITUI a visão por mês na exibição desse tipo (decisão do usuário,
    # 02/10/2026). `meses` continua montado — é dele que sai o bônus do
    # período, e o motor depende dessa quebra.
    cadencias: list = field(default_factory=list)

    @property
    def bonus_net(self) -> float:
        """Bônus descontada a alíquota do contrato — leitura de CUSTO.

        O que o fornecedor fatura continua sendo `bonus` (bruto); é o valor da
        nota fiscal dele. Por isso o NET fica só na tela e no PDF consolidado
        interno (ver core/services/relatorio_render.py).
        """
        return netar(self.bonus, self.aliquota)

    @property
    def atingiu(self) -> bool:
        """
        Status do contrato inteiro: bateu a condição em ALGUM mês do recorte.

        Sai dos meses, e não do valor do bônus: desde que o bônus virou linear
        (preço × entregue para os três tipos, 01/10/2026) qualquer entrega gera
        valor, e "bonus > 0" diria "Atingiu" para todo mundo. A regra de cada
        tipo vive em core/views/bonus_engine.py::calcular_bonus_calculado_por_mes
        — aqui só se pergunta se algum mês a satisfez.
        """
        return any(m.atingiu for m in self.meses)


@dataclass
class RelatorioBonificacao:
    fornecedor_id: int
    fornecedor_nome: str
    fornecedor_bp: str
    periodo: dict
    contratos: list

    @property
    def total_entregue(self) -> float:
        return sum(c.entregue for c in self.contratos)

    @property
    def total_peso_nf(self) -> float:
        return sum(c.peso_nf for c in self.contratos)

    @property
    def total_bonus(self) -> float:
        return sum(c.bonus for c in self.contratos)

    @property
    def total_bonus_net(self) -> float:
        """Soma dos NET de cada contrato — nunca `total_bonus` netado por uma
        alíquota média: contratos do mesmo fornecedor podem ter alíquotas
        diferentes (9,25% e 9,26% convivem na base)."""
        return sum(c.bonus_net for c in self.contratos)


# -- Agregações (todas já cacheadas nas views que as produzem) -----------------

def _dados_do_periodo(periodo):
    """
    (volumes_por_pedido, volumes_por_pedido_mes, bonus_por_contrato,
     bonus_por_mes) para o período informado.

    Chama as mesmas views que a tela usava, com um request "limpo": garante que
    o relatório soma exatamente os números que o backend usou no cálculo do
    bônus, e reaproveita o cache em disco delas de graça.
    """
    from core.views.romaneios import (zcp015_volumes_por_pedido,
                                      zcp015_volumes_por_pedido_mes)
    from core.views.contratos import bonus_calculado, bonus_calculado_por_mes

    req = _request(periodo or {})
    volumes = {v["numero_pedido"]: v
               for v in zcp015_volumes_por_pedido(req).data if v.get("numero_pedido")}
    volumes_mes = {(v["numero_pedido"], v["mes"], v["ano"]): v
                   for v in zcp015_volumes_por_pedido_mes(req).data
                   if v.get("numero_pedido")}
    return (volumes, volumes_mes,
            bonus_calculado(req).data or {},
            bonus_calculado_por_mes(req).data or {})


def montar_relatorio_bonificacao(fornecedor, periodo=None, filtros=None, dados=None):
    """
    Árvore de bonificação de um fornecedor.

    ISOLAMENTO: parte de `fornecedor.contratos`, nunca de `Contrato.objects` —
    mesma razão de core/services/relatorio_faturamento.py.

    `dados`: a tupla de `_dados_do_periodo`, quando quem chama já a tem. Serve ao
    PDF consolidado, que monta dezenas de árvores do MESMO período — sem isso
    cada fornecedor releria os quatro agregados do cache em disco.
    """
    from core.models import Filial
    from core.services.relatorio_faturamento import _aplicar_filtros

    periodo = periodo or {}
    qs = (fornecedor.contratos.filter(tem_bonificacao=True)
          .select_related("fornecedor").prefetch_related("pedidos")
          .order_by("numero_jur", "numero_contrato"))
    qs = list(_aplicar_filtros(qs, filtros or {}))

    # Busca que casa com NUMERO DE PEDIDO recorta a arvore para aquele(s)
    # pedido(s) — "quero apenas a bonificacao do pedido X" (pedido do usuario,
    # 01/10/2026). Mesma mecanica do filtro de filial, logo abaixo.
    #
    # So' estreita quando o termo casa com algum pedido: buscar por fornecedor,
    # fazenda ou material tem de continuar mostrando o contrato inteiro. Sem
    # essa condicao, "BANDEIRANTES" esvaziaria a arvore.
    busca = ((filtros or {}).get("busca") or "").strip().lower()
    pedido_filtro = busca if busca and any(
        busca in (p.numero_pedido or "").lower()
        for c in qs for p in c.pedidos.all()) else ""

    filial_filtro = (filtros or {}).get("filial") or ""
    cad_filtro = ler_cadencias((filtros or {}).get("cadencias"))
    if cad_filtro:
        # Contrato de cadência sem nenhum pedido nas cadências escolhidas sai
        # (viraria linha vazia). MENSAL não tem cadência e fica como está.
        qs = [c for c in qs
              if c.tipo_bonificacao not in TIPOS_COM_CADENCIA
              or any(_na_cadencia(c, p, cad_filtro)
                     and (not filial_filtro or p.filial == filial_filtro)
                     and (not pedido_filtro or pedido_filtro in (p.numero_pedido or "").lower())
                     for p in c.pedidos.all())]
    if filial_filtro:
        # `filial` nao entra em _aplicar_filtros porque recorta PEDIDOS, nao
        # contratos — mas contrato sem nenhum pedido na filial nao faz parte do
        # recorte e viraria uma linha vazia no bloco. Mesmo criterio de
        # _contratos_filtrados e do predicado da tela.
        qs = [c for c in qs
              if any(p.filial == filial_filtro for p in c.pedidos.all())]
    if pedido_filtro:
        # Contrato que entrou por outro campo (o numero do pedido podia casar o
        # JUR de outro contrato, por exemplo) e nao tem pedido casando viraria
        # uma linha vazia no bloco.
        qs = [c for c in qs
              if any(pedido_filtro in (p.numero_pedido or "").lower()
                     for p in c.pedidos.all())]

    volumes, volumes_mes, bonus_contrato, bonus_mes = dados or _dados_do_periodo(periodo)
    filial_nomes = dict(Filial.objects.values_list("codigo", "nome"))

    # Volumes de VIDA INTEIRA, só para a tabela de cadências (ver
    # CadenciaBonusNo). Buscado uma vez por relatório e só quando há contrato
    # do tipo — é a mesma view que `_dados_do_periodo` usa, com um request
    # vazio, então reaproveita o cache em disco dela.
    volumes_vida = {}
    if any(c.tipo_bonificacao == "VOLUME_ACUMULADO" for c in qs):
        from core.views.romaneios import zcp015_volumes_por_pedido
        volumes_vida = {
            v["numero_pedido"]: v
            for v in zcp015_volumes_por_pedido(_request({})).data
            if v.get("numero_pedido")
        }

    # Com filtro de cadência, o status (Atingiu) é refeito só com as cadências
    # escolhidas — e o acumulado é do contrato inteiro, então precisa do
    # volume por mês SEM filtro de período (mesma view, request vazio).
    volumes_mes_vida = None
    if cad_filtro and any(c.tipo_bonificacao in TIPOS_COM_CADENCIA for c in qs):
        from core.views.romaneios import zcp015_volumes_por_pedido_mes
        volumes_mes_vida = {}          # pedido -> {(mes, ano): entregue}
        for v in zcp015_volumes_por_pedido_mes(_request({})).data:
            if v.get("numero_pedido"):
                volumes_mes_vida.setdefault(v["numero_pedido"], {})[(v["mes"], v["ano"])] = (
                    v.get("volume_entregue") or 0.0)

    contratos = [
        _montar_contrato(c, volumes, volumes_mes, bonus_contrato, bonus_mes,
                         filial_nomes, filial_filtro, pedido_filtro,
                         volumes_vida, cad_filtro, volumes_mes_vida)
        for c in qs
    ]

    # Status do bonus e' calculado, nao e' coluna: nao da' para filtrar no SQL
    # junto com os demais, so' depois que o bonus do periodo foi apurado.
    status = (filtros or {}).get("status_bonus") or ""
    if status:
        quer = status == "ATINGIU"
        contratos = [c for c in contratos if c.atingiu == quer]

    # "So' com entrega" — mesma natureza do filtro acima: o entregue do periodo
    # so' existe depois da apuracao. Recorta CONTRATO, e nao fornecedor: um
    # contrato sem entrega no periodo nao contribui com nada, e deixa-lo na
    # arvore so' acrescenta linha zerada. Fornecedor cujos contratos sumam
    # todos desaparece junto da lista, que e' o efeito pedido
    # (`relatorios = [r for r in relatorios if r.contratos]` em quem chama).
    if (filtros or {}).get("com_entrega"):
        contratos = [c for c in contratos if c.entregue > 0]
    relatorio = RelatorioBonificacao(
        fornecedor_id=fornecedor.id, fornecedor_nome=fornecedor.nome,
        fornecedor_bp=fornecedor.bp, periodo=periodo, contratos=contratos)
    _garantir_isolamento(relatorio, fornecedor.id)
    return relatorio


def _montar_contrato(c, volumes, volumes_mes, bonus_contrato, bonus_mes,
                     filial_nomes, filial_filtro, pedido_filtro="",
                     volumes_vida=None, cad_filtro=None, volumes_mes_vida=None):
    # Filtro de cadência só recorta os tipos que têm cadência.
    cad_filtro = cad_filtro if c.tipo_bonificacao in TIPOS_COM_CADENCIA else None
    pedidos = [p for p in c.pedidos.all()
               if (not filial_filtro or p.filial == filial_filtro)
               and (not pedido_filtro
                    or pedido_filtro in (p.numero_pedido or "").lower())
               and _na_cadencia(c, p, cad_filtro)]

    entregue = peso_nf = 0.0
    for p in pedidos:
        v = volumes.get(p.numero_pedido) or {}
        entregue += v.get("volume_entregue") or 0.0
        peso_nf += v.get("peso_faturado") or 0.0

    meses = _montar_meses(c, pedidos, volumes_mes, bonus_mes, filial_nomes)
    if cad_filtro:
        _status_das_cadencias(c, meses, volumes_mes, volumes_mes_vida or {}, cad_filtro)
    # Com filtro de filial, de pedido OU de cadência, o bônus do contrato é a
    # soma do que foi rateado para os pedidos que sobraram — não o total do
    # contrato, que incluiria volume de fora do recorte.
    bonus = (sum(m.bonus for m in meses) if (filial_filtro or pedido_filtro or cad_filtro)
             else float(bonus_contrato.get(c.id, 0.0) or 0.0))

    return ContratoBonusNo(
        contrato_id=c.id, fornecedor_id=c.fornecedor_id,
        numero_jur=c.numero_jur or "", numero_contrato=c.numero_contrato or "",
        fazenda=c.fazenda or "",
        material=c.material_descricao or c.material_codigo or "",
        unidade=c.unidade_medida or "",
        tipo_bonificacao=c.tipo_bonificacao or "",
        preco_bonificacao=float(c.preco_bonificacao or 0.0),
        quantidade_contrato=float(c.quantidade_contrato or 0.0),
        meta_volume_bonus=float(c.meta_volume_bonus or 0.0),
        entregue=entregue, peso_nf=peso_nf, bonus=bonus,
        aliquota=c.aliquota_elemento("BONIFICACAO"), meses=meses,
        cadencias=(_montar_cadencias(c, pedidos, volumes_vida or {}, filial_nomes, cad_filtro)
                   if c.tipo_bonificacao == "VOLUME_ACUMULADO" else []))


def _status_das_cadencias(c, meses, volumes_mes, volumes_mes_vida, cad_filtro):
    """Refaz o "Atingiu" de cada mês só com as cadências do filtro (decisão do
    usuário, 22/12/2026: cadência fora do filtro sai também do status). Mesma
    regra do motor (bonus_engine.calcular_bonus_calculado_por_mes), alimentada
    com o volume dos pedidos dessas cadências nas filiais do bônus: no "A cada
    N" o acumulado delas cruza um bloco; no "Fim do contrato" ele alcança a
    quantidade contratada (a meta de cada ciclo)."""
    from core.views.bonus_engine import calcular_bonus_calculado_por_mes

    sel = [p for p in c.pedidos.all()
           if c.filial_tem_bonus(p.filial) and _na_cadencia(c, p, cad_filtro)]
    janela, historico = {}, {}
    for p in sel:
        for (mes, ano), vol in (volumes_mes_vida.get(p.numero_pedido) or {}).items():
            k = (c.id, mes, ano)
            historico[k] = historico.get(k, 0.0) + vol
        for m in meses:
            v = volumes_mes.get((p.numero_pedido, m.mes, m.ano)) or {}
            k = (c.id, m.mes, m.ano)
            janela[k] = janela.get(k, 0.0) + (v.get("volume_entregue") or 0.0)
    por_mes = calcular_bonus_calculado_por_mes(c, janela, historico)
    for m in meses:
        m.atingiu = bool((por_mes.get((m.mes, m.ano)) or {}).get("atingiu"))


def _montar_cadencias(c, pedidos, volumes_vida, filial_nomes, cad_filtro=None):
    """
    Blocos de bônus de um contrato VOLUME_ACUMULADO, com os pedidos de cada um.

    `volumes_vida` é o mapa numero_pedido -> volumes SEM filtro de período (ver
    CadenciaBonusNo). O número de blocos sai de quantidade/meta; sobra vira um
    bloco final menor (hoje não ocorre — os 5 contratos da base dividem exato —
    mas um cadastro novo pode não dividir).
    """
    preco = float(c.preco_bonificacao or 0.0)
    aliq = c.aliquota_elemento("BONIFICACAO")
    tamanhos = tamanhos_cadencia(c)

    por_cadencia = {}
    for p in pedidos:
        # Cadência fora da faixa do contrato cai em "sem cadência" em vez de
        # criar um bloco fantasma: é erro de cadastro, e esconder não ajuda.
        por_cadencia.setdefault(cadencia_do_pedido(c, p, tamanhos), []).append(p)

    resultado = []
    numeros = set(tamanhos) | set(por_cadencia)
    if cad_filtro:          # só as cadências escolhidas, inclusive as sem pedido
        numeros &= set(cad_filtro)
    for numero in sorted(numeros):
        peds = []
        for p in por_cadencia.get(numero, []):
            v = volumes_vida.get(p.numero_pedido) or {}
            entregue = float(v.get("volume_entregue") or 0.0)
            peso = float(v.get("peso_faturado") or 0.0)
            no_bonus = c.filial_tem_bonus(p.filial)
            peds.append(PedidoBonusNo(
                numero_pedido=p.numero_pedido or "-", filial=p.filial or "",
                entregue=entregue, peso_nf=peso,
                bonus=preco * entregue if no_bonus else 0.0,
                no_bonus=no_bonus))
        # Bloco sem pedido atribuído ainda aparece: é o plano do contrato, e
        # some-lo esconderia justamente o que falta cadastrar.
        resultado.append(CadenciaBonusNo(
            numero=numero, volume=tamanhos.get(numero, 0.0),
            entregue=sum(x.entregue for x in peds),
            peso_nf=sum(x.peso_nf for x in peds),
            bonus=sum(x.bonus for x in peds),
            aliquota=aliq, pedidos=peds))
    return resultado


def _montar_meses(c, pedidos, volumes_mes, bonus_mes, filial_nomes):
    resultado = []
    for info in bonus_mes.get(c.id, []):
        mes, ano = info["mes"], info["ano"]
        bonus_do_mes = info.get("bonus") or 0.0

        # Denominador do rateio: volume do mês dos pedidos que ENTRAM na
        # apuração do bônus — todos, inclusive os fora do filtro de filial da
        # tela (é o que o backend usou para apurar o bônus daquele mês), mas
        # só os das filiais vinculadas quando há vínculo
        # (Contrato.filiais_bonificacao).
        #
        # Com vínculo, o numerador (bonus_do_mes) já vem apurado só sobre essas
        # filiais; dividir pelo volume de TODAS diluiria o bônus entre quem não
        # tem direito e a soma da árvore pararia de fechar com a linha do
        # contrato — o mesmo tipo de erro que a REGRA CRÍTICA no topo deste
        # módulo existe para impedir.
        pedidos_no_bonus = [p for p in c.pedidos.all() if c.filial_tem_bonus(p.filial)]
        total_mes = sum(
            (volumes_mes.get((p.numero_pedido, mes, ano)) or {}).get("volume_entregue") or 0.0
            for p in pedidos_no_bonus)

        por_filial = {}
        for p in pedidos:
            v = volumes_mes.get((p.numero_pedido, mes, ano)) or {}
            entregue = v.get("volume_entregue") or 0.0
            peso = v.get("peso_faturado") or 0.0
            if not entregue and not peso:
                continue
            # Filial fora do vínculo aparece com o volume real e bônus zero —
            # não some. O relatório vai para o fornecedor e é conferido contra
            # as notas: uma filial que entregou sumir sem explicação é pior que
            # aparecer zerada, e `entregue` do contrato soma todos os pedidos.
            no_bonus = c.filial_tem_bonus(p.filial)
            rateio = (bonus_do_mes * (entregue / total_mes)
                      if (no_bonus and total_mes) else 0.0)
            por_filial.setdefault(p.filial or "", []).append(
                PedidoBonusNo(numero_pedido=p.numero_pedido or "-",
                              filial=p.filial or "", entregue=entregue,
                              peso_nf=peso, bonus=rateio, no_bonus=no_bonus))

        filiais = [
            FilialBonusNo(codigo=cod, nome=filial_nomes.get(cod, ""),
                          entregue=sum(x.entregue for x in peds),
                          peso_nf=sum(x.peso_nf for x in peds),
                          bonus=sum(x.bonus for x in peds), pedidos=peds,
                          no_bonus=all(x.no_bonus for x in peds))
            for cod, peds in sorted(por_filial.items())
        ]
        if not filiais:
            continue
        resultado.append(MesBonusNo(
            mes=mes, ano=ano,
            entregue=sum(f.entregue for f in filiais),
            bonus=sum(f.bonus for f in filiais),
            atingiu=bool(info.get("atingiu")), filiais=filiais))

    resultado.sort(key=lambda m: (m.ano, m.mes))
    return resultado


def _garantir_isolamento(relatorio, fornecedor_id):
    """RuntimeError e não assert: assert some com -O, e esta checagem não pode."""
    outros = {c.fornecedor_id for c in relatorio.contratos} - {fornecedor_id}
    if outros:
        raise RuntimeError(
            f"Vazamento entre fornecedores: relatorio de bonificacao do "
            f"fornecedor {fornecedor_id} contem contratos de {sorted(outros)}")
