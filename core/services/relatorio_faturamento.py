"""
Árvore de dados do relatório de Faturamento por fornecedor.

Fonte ÚNICA da aritmética de Faturamento (Entregue/Fiscal/a Faturar/Saldo/
Valor a Faturar). Antes disso a conta vivia inline em
core/views/export_gestao_contratos.py::exportar_faturamento_xlsx e duplicada no
JS da tela; agora existe só aqui, e tela, PDF, XLSX e corpo de e-mail consomem a
mesma árvore (ver core/services/relatorio_render.py).

Estrutura produzida, espelhando o layout de 3 tabelas:

    RelatorioFornecedor
      contratos[]  ...................... Tabela 1 (totais, SEM filtro de período)
        filiais[]  ...................... Tabelas 2 e 3 (COM filtro de período)
          pedidos[]
            transportadoras[]  .......... folha da Tabela 2
              notas[]  .................. folha da Tabela 3

Por que a Tabela 1 ignora o período: é o total do contrato, que não muda quando
o usuário troca o mês na tela — mesma regra que a linha-pai da tela já usa hoje
(_gcVolumesPorPedidoTotal, buscado sem filtro, versus _gcVolumesPorPedido).
"""
from dataclasses import dataclass, field
from datetime import date

from django.test import RequestFactory


# -- Métricas -----------------------------------------------------------------

@dataclass(frozen=True)
class Metricas:
    """
    As grandezas de volume que aparecem em todos os níveis.

    entregue : ZCP015 "Quantidade"          (o que chegou fisicamente)
    fiscal   : ZCP015 "Peso na Nota Fiscal" (o que já foi faturado)

    Apesar do nome "peso", `fiscal` está na mesma escala de m3 da Quantidade —
    não é peso em kg (ver ZCP015_MAP em core/views/romaneios.py).
    """
    entregue: float = 0.0
    fiscal: float = 0.0

    @property
    def a_faturar(self) -> float:
        return self.entregue - self.fiscal

    def __add__(self, outra):
        return Metricas(self.entregue + outra.entregue, self.fiscal + outra.fiscal)


def somar(metricas) -> Metricas:
    total = Metricas()
    for m in metricas:
        total = total + m
    return total


# -- Nós da árvore ------------------------------------------------------------

@dataclass
class NotaNo:
    nr_nota_fiscal: str
    data_pesagem: str | None      # ISO (YYYY-MM-DD) ou None
    metricas: Metricas


@dataclass
class TransportadoraNo:
    bp: str
    nome: str
    metricas: Metricas
    notas: list = field(default_factory=list)

    @property
    def rotulo(self) -> str:
        if self.nome:
            return f"{self.bp or '-'} - {self.nome}"
        # Sem BP nenhum não é uma transportadora com cadastro incompleto: são
        # as linhas de faturamento sem romaneio de entrada do ZCP015. Rótulo
        # explícito porque elas entram no total do pedido e quem confere o
        # fechamento precisa saber de onde vem a diferença.
        return self.bp or "(sem transportadora)"


@dataclass
class PedidoNo:
    numero_pedido: str
    metricas: Metricas
    transportadoras: list = field(default_factory=list)


@dataclass
class FilialNo:
    codigo: str
    nome: str
    metricas: Metricas
    pedidos: list = field(default_factory=list)

    @property
    def rotulo(self) -> str:
        if self.nome:
            return f"{self.codigo} - {self.nome}"
        return self.codigo or "-"


@dataclass
class ContratoNo:
    """Uma linha da Tabela 1 mais a subárvore das Tabelas 2 e 3."""
    contrato_id: int
    fornecedor_id: int          # redundante de propósito: usado na checagem de vazamento
    fornecedor_nome: str
    numero_jur: str
    numero_contrato: str
    fazenda: str
    material: str
    unidade: str
    preco: float
    tipo_fornecimento: str
    status: str
    data_inicio: date | None
    data_fim: date | None
    volume_contrato: float
    # False quando quantidade_contrato é NULL no cadastro. O export interno
    # imprime célula vazia nesse caso (e não zero), e isso é observável.
    quantidade_informada: bool
    total_historico: Metricas   # Tabela 1: histórico completo, ignora o período
    valor_faturado: float
    # Antecipação financeira: vem do CADASTRO do contrato, não do ZCP015 —
    # é o adiantamento em R$ ao fornecedor e quanto dele já foi compensado.
    # Mora na Tabela 1 porque é por contrato e, como os demais totais dela,
    # não muda com o filtro de Mês/Ano.
    antecipacao: float = 0.0
    compensado: float = 0.0
    filiais: list = field(default_factory=list)   # Tabelas 2 e 3: recorte do período

    @property
    def saldo(self) -> float:
        return self.volume_contrato - self.total_historico.entregue

    @property
    def valor_a_faturar(self) -> float:
        return self.total_historico.a_faturar * (self.preco or 0.0)

    @property
    def total_periodo(self) -> Metricas:
        return somar(f.metricas for f in self.filiais)

    @property
    def saldo_antecipacao(self) -> float:
        """Quanto da antecipação ainda falta compensar (espelha
        Contrato.saldo_antecipacao)."""
        return self.antecipacao - self.compensado

    @property
    def tem_movimento_no_periodo(self) -> bool:
        return bool(self.filiais)


@dataclass
class RelatorioFornecedor:
    fornecedor_id: int
    fornecedor_nome: str
    fornecedor_bp: str
    periodo: dict                # {"exercicio": "2026", "periodo": "8"} ou {}
    contratos: list

    @property
    def total_historico(self) -> Metricas:
        return somar(c.total_historico for c in self.contratos)

    @property
    def total_periodo(self) -> Metricas:
        return somar(c.total_periodo for c in self.contratos)

    @property
    def volume_contrato(self) -> float:
        return sum(c.volume_contrato for c in self.contratos)

    @property
    def valor_faturado(self) -> float:
        return sum(c.valor_faturado for c in self.contratos)

    @property
    def valor_a_faturar(self) -> float:
        return sum(c.valor_a_faturar for c in self.contratos)

    @property
    def antecipacao(self) -> float:
        return sum(c.antecipacao for c in self.contratos)

    @property
    def compensado(self) -> float:
        return sum(c.compensado for c in self.contratos)

    @property
    def saldo_antecipacao(self) -> float:
        return self.antecipacao - self.compensado

    @property
    def tem_negativos(self) -> bool:
        """
        Saldo ou "a faturar" negativos são legítimos (entrega acima do
        contratado; faturamento à frente da entrega), mas assustam quem recebe o
        documento sem contexto — o render usa isto para decidir se imprime a
        nota de rodapé explicativa.
        """
        return any(c.saldo < 0 or c.total_historico.a_faturar < 0
                   for c in self.contratos)


# -- Acesso às agregações do ZCP015 -------------------------------------------
# As views abaixo são @api_view e já carregam o cache em disco (ver
# core/views/romaneios.py). Chamá-las com um request "limpo" — em vez de
# reimplementar a agregação aqui — garante que tela, export e documento somem
# exatamente os mesmos números, e reaproveita esse cache de graça. Mesmo padrão
# de core/views/export_gestao_contratos.py::_request_get.

def _request(params=None):
    return RequestFactory().get("/interno", params or {})


def _agregados(periodo=None, com_detalhe=True):
    """
    (volumes_por_pedido, transportadoras, notas) para o período informado.
    `periodo=None` traz o histórico completo.

    `com_detalhe=False` devolve só os volumes por pedido e PULA as agregações
    por transportadora e por nota fiscal — as duas mais caras, e as únicas com
    granularidade fina. Quem só precisa de total (cards do topo, Tabela 1) não
    deve pagar por elas: sem esse corte, abrir a aba disparava as três
    agregações no banco mesmo sem ninguém expandir fornecedor nenhum.

    Não filtra por fornecedor no SQL de propósito: essas agregações são
    cacheadas e compartilhadas por TODOS os blocos de fornecedor da tela, então
    uma query grande reaproveitada sai mais barata que N pequenas. O recorte por
    fornecedor é feito em memória, por numero_pedido.
    """
    from core.views.romaneios import (
        zcp015_volumes_por_pedido, zcp015_transportadoras_por_pedido,
        zcp015_notas_fiscais_por_pedido,
    )
    req = _request(periodo)

    volumes = {v["numero_pedido"]: v
               for v in zcp015_volumes_por_pedido(req).data
               if v.get("numero_pedido")}
    if not com_detalhe:
        return volumes, {}, {}

    transp = {}
    for t in zcp015_transportadoras_por_pedido(req).data:
        transp.setdefault(t["numero_pedido"], []).append(t)

    notas = {}
    for n in zcp015_notas_fiscais_por_pedido(req).data:
        notas.setdefault((n["numero_pedido"], n["bp_transportador"]), []).append(n)

    return volumes, transp, notas


def _metricas_de(registro) -> Metricas:
    if not registro:
        return Metricas()
    return Metricas(entregue=registro.get("volume_entregue") or 0.0,
                    fiscal=registro.get("peso_faturado") or 0.0)


# -- Montagem -----------------------------------------------------------------

def montar_relatorio_fornecedor(fornecedor, periodo=None, filtros=None):
    """
    Monta a árvore completa de um fornecedor.

    ISOLAMENTO — o ponto mais sensível deste módulo. A busca parte de
    `fornecedor.contratos` (manager reverso), NUNCA de `Contrato.objects`: assim
    não existe forma de expressar "todos os contratos" a partir daqui, e o
    isolamento vira propriedade do ponto de partida, não de um filtro que alguém
    pode esquecer de aplicar num refactor futuro. Vazar preço de um fornecedor
    para outro é incidente comercial, não bug de tela.
    """
    from core.models import Filial

    periodo = periodo or {}
    qs = (fornecedor.contratos
          .select_related("fornecedor")
          .prefetch_related("pedidos")
          .order_by("numero_jur", "numero_contrato"))
    qs = _aplicar_filtros(qs, filtros or {})

    vol_hist, _, _ = _agregados(None, com_detalhe=False)   # Tabela 1: so' totais
    vol_per, transp_per, notas_per = _agregados(periodo)   # Tabelas 2 e 3
    filial_nomes = dict(Filial.objects.values_list("codigo", "nome"))
    filial = (filtros or {}).get("filial") or ""
    if filial:
        # Mesma razao da arvore de bonificacao: `filial` recorta pedidos, mas
        # contrato sem nenhum pedido nela nao pertence ao recorte e so' rendia
        # uma linha "Sem movimentacao no periodo".
        qs = [c for c in qs
              if any(p.filial == filial for p in c.pedidos.all())]

    contratos = [
        _montar_contrato(c, vol_hist, vol_per, transp_per, notas_per, filial_nomes,
                         filial)
        for c in qs
    ]

    # "Só com entrega" (subbar): esconde o contrato sem nenhuma entrada ZCP015
    # no período. Mesmo nome e mesma semântica da aba Bonificação (ver
    # relatorio_bonificacao.py) — o select é o mesmo componente nas duas abas,
    # e filtrar diferente em cada uma seria pior do que não ter o filtro.
    #
    # Fica DEPOIS da montagem, e não em `_aplicar_filtros`: "teve entrega" não
    # é coluna de Contrato, é o agregado do ZCP015 no período. Fornecedor cujos
    # contratos somem todos desaparece da lista junto, porque quem chama
    # descarta o relatório vazio.
    if (filtros or {}).get("com_entrega"):
        contratos = [c for c in contratos if c.total_periodo.entregue > 0]

    relatorio = RelatorioFornecedor(
        fornecedor_id=fornecedor.id, fornecedor_nome=fornecedor.nome,
        fornecedor_bp=fornecedor.bp, periodo=periodo, contratos=contratos,
    )
    _garantir_isolamento(relatorio, fornecedor.id)
    return relatorio


def _aplicar_filtros(qs, filtros):
    """Espelha os filtros do subbar da tela, aplicados no queryset (SQL)."""
    if filtros.get("busca"):
        # Precisa cobrir os MESMOS campos de _gcContratosFiltrados no JS
        # (gestao_contratos.js), inclusive nome e BP do fornecedor: a tela
        # encontra o fornecedor pelo nome e mostra a linha dele, e se o bloco
        # nao procurar nos mesmos campos, expande e nao acha contrato nenhum.
        from django.db.models import Q
        b = filtros["busca"].strip()
        # `pedidos__numero_pedido`: achar o contrato pelo numero do PEDIDO
        # (pedido do usuario, 01/10/2026). Vale nas duas abas — o campo de
        # pesquisa e' o mesmo componente, e uma busca que acha pedido numa aba
        # e nao na outra seria pior que nao achar em nenhuma.
        #
        # `.distinct()` e' obrigatorio: o JOIN com pedidos repete o contrato uma
        # vez por pedido que casa, e sem ele o mesmo contrato apareceria
        # duplicado na tela e somaria duas vezes nos cards.
        qs = qs.filter(Q(fornecedor__nome__icontains=b)
                       | Q(fornecedor__bp__icontains=b)
                       | Q(numero_jur__icontains=b) | Q(numero_contrato__icontains=b)
                       | Q(material_descricao__icontains=b)
                       | Q(material_codigo__icontains=b) | Q(fazenda__icontains=b)
                       | Q(pedidos__numero_pedido__icontains=b)).distinct()
    if filtros.get("material"):
        qs = qs.filter(material_codigo=filtros["material"])
    if filtros.get("fazenda"):
        qs = qs.filter(fazenda=filtros["fazenda"])
    if filtros.get("status"):
        qs = qs.filter(status_contrato=filtros["status"])
    if filtros.get("tipo"):
        qs = qs.filter(tipo=filtros["tipo"])
    if filtros.get("fornecimento"):
        qs = qs.filter(tipo_fornecimento=filtros["fornecimento"])
    if filtros.get("frete"):
        qs = qs.filter(modalidade_transporte=filtros["frete"])
    if filtros.get("tem_bonus") in ("COM", "SEM"):
        # Campo de CADASTRO (Contrato.tem_bonificacao), diferente de
        # `com_entrega` e `status_bonus`, que dependem da apuração do período e
        # por isso não cabem no SQL. Este cabe, então fica junto dos demais —
        # e vale para as duas abas, ainda que só a de Acompanhamento ofereça o
        # select (na de Bonificação o queryset já nasce só com quem tem bônus).
        qs = qs.filter(tem_bonificacao=filtros["tem_bonus"] == "COM")
    if filtros.get("tipo_bonificacao"):
        # Restringe aos contratos daquele tipo de bonus — logo, esconde os sem
        # bonus nenhum. Vale para as duas abas: o relatorio de Bonificacao reusa
        # esta funcao, e la' o queryset ja' vem filtrado por tem_bonificacao.
        qs = qs.filter(tipo_bonificacao=filtros["tipo_bonificacao"])
    # `filial` NAO entra aqui: ela recorta pedidos, nao contratos (ver
    # _montar_contrato_t1). Filtrar contratos por filial esconderia o contrato
    # inteiro em vez de mostrar so' a parte dele naquela filial.
    if filtros.get("antecipacao"):
        # Espelha _gcCasaAntecipacao no JS (gestao_contratos.js). O saldo NAO
        # existe como coluna — e' derivado (antecipado - compensado), entao o
        # filtro compara os dois campos no SQL em vez de ler um terceiro que
        # poderia estar desatualizado. COALESCE porque os dois sao nullable.
        from django.db.models import F, Value
        from django.db.models.functions import Coalesce
        qs = qs.annotate(
            _antecipado=Coalesce("valor_antecipacao_financeira", Value(0.0)),
            _compensado=Coalesce("valor_compensado", Value(0.0)),
        )
        modo = filtros["antecipacao"]
        if modo == "SEM":
            qs = qs.filter(_antecipado__lte=0)
        elif modo == "COM":
            qs = qs.filter(_antecipado__gt=0)
        elif modo == "SALDO":
            qs = qs.filter(_antecipado__gt=0).filter(_antecipado__gt=F("_compensado"))
        elif modo == "QUITADA":
            qs = qs.filter(_antecipado__gt=0, _compensado__gte=F("_antecipado"))
    if filtros.get("grupo"):
        from core.models import MaterialConversao
        codigos = (MaterialConversao.objects
                   .filter(grupo=filtros["grupo"]).values_list("codigo", flat=True))
        qs = qs.filter(material_codigo__in=codigos)
    return qs


def contratos_com_entrega(contratos, periodo=None, filial=""):
    """
    Dos contratos dados, os que tiveram entrega (ZCP015) no período.

    Mesmo recorte que `montar_relatorio_fornecedor` aplica com
    `filtros["com_entrega"]`, só que SEM montar a árvore: os cards do topo, a
    lista de ids que a tela usa para filtrar e o Excel precisam do conjunto,
    não das Tabelas 2 e 3. Os dois leem o mesmo `_agregados(periodo)` por
    número de pedido, com o mesmo recorte de filial — um teste trava que não
    divirjam, porque card dizendo 120 contratos sobre uma lista de 30 é o tipo
    de divergência que ninguém reporta como bug, só desconfia do sistema.
    """
    vol, _, _ = _agregados(periodo or {}, com_detalhe=False)

    def entregou(c):
        for pedido in c.pedidos.all():
            if filial and pedido.filial != filial:
                continue
            v = vol.get(pedido.numero_pedido)
            if v and (v.get("volume_entregue") or 0.0) > 0:
                return True
        return False

    return [c for c in contratos if entregou(c)]


def totais_faturamento(contratos, periodo=None, filial=""):
    """
    Números dos cards do topo da aba Faturamento.

    Devolve dois conjuntos, como a tela mostra hoje: `historico` (não muda com
    o filtro de Mês/Ano) e `periodo` (o recorte do mês). Existe para a tela
    parar de baixar o dataset por pedido só para somar no cliente — agora
    recebe ~13 números prontos.
    """
    vol_hist, _, _ = _agregados(None, com_detalhe=False)
    vol_per, _, _ = _agregados(periodo or {}, com_detalhe=False)

    def somatorio(vol):
        entregue = fiscal = valor = 0.0
        for c in contratos:
            for pedido in c.pedidos.all():
                if filial and pedido.filial != filial:
                    continue
                v = vol.get(pedido.numero_pedido)
                if not v:
                    continue
                entregue += v.get("volume_entregue") or 0.0
                fiscal += v.get("peso_faturado") or 0.0
                valor += v.get("valor_faturado") or 0.0
        return entregue, fiscal, valor

    def bloco(vol, com_contrato):
        entregue, fiscal, valor = somatorio(vol)
        a_faturar = entregue - fiscal
        # valor a faturar usa o preço de cada contrato, então recalcula por contrato
        valor_a_faturar = 0.0
        for c in contratos:
            e = f = 0.0
            for pedido in c.pedidos.all():
                if filial and pedido.filial != filial:
                    continue
                v = vol.get(pedido.numero_pedido)
                if not v:
                    continue
                e += v.get("volume_entregue") or 0.0
                f += v.get("peso_faturado") or 0.0
            valor_a_faturar += (e - f) * float(c.preco_material or 0.0)
        dados = {"entregue": entregue, "faturado": fiscal, "aFaturar": a_faturar,
                 "valorFaturado": round(valor, 2),
                 "valorAFaturar": round(valor_a_faturar, 2)}
        if com_contrato:
            total_contrato = sum(float(c.quantidade_contrato or 0.0) for c in contratos)
            dados["contrato"] = total_contrato
            dados["saldo"] = total_contrato - entregue
            # Antecipacao financeira: sai do CADASTRO do contrato, nao do
            # ZCP015, e por isso entra so' no bloco historico — nao existe
            # "antecipacao do mes" para recortar por periodo. O saldo e'
            # derivado aqui pelo mesmo motivo que em ContratoNo: dois lugares
            # calculando iam divergir.
            antecipacao = sum(float(c.valor_antecipacao_financeira or 0.0)
                              for c in contratos)
            compensado = sum(float(c.valor_compensado or 0.0) for c in contratos)
            dados["antecipacao"] = round(antecipacao, 2)
            dados["compensado"] = round(compensado, 2)
            dados["saldoAntecipacao"] = round(antecipacao - compensado, 2)
        return dados

    return {"historico": bloco(vol_hist, True), "periodo": bloco(vol_per, False)}


def montar_linhas_contrato(contratos, vol_hist=None):
    """
    Só a Tabela 1 (sem a subárvore de filial/pedido/transportadora/nota) para
    uma lista arbitrária de contratos.

    Existe para o export interno /contratos/exportar-faturamento-xlsx, que é
    global (todos os contratos filtrados) e não por fornecedor — mas precisa da
    MESMA aritmética. Sem isso a conta viveria em dois lugares de novo.
    """
    if vol_hist is None:
        vol_hist, _, _ = _agregados(None, com_detalhe=False)
    return [_montar_contrato_t1(c, vol_hist) for c in contratos]


def _montar_contrato_t1(c, vol_hist, filial=""):
    # filial recorta PEDIDOS, não contratos: um contrato pode ter pedidos em
    # mais de uma filial, e somar todos ao filtrar por uma delas inflaria o
    # total (mesma regra de _gcTotaisVolumeFiltrado na tela).
    pedidos = [p for p in c.pedidos.all() if not filial or p.filial == filial]
    hist = somar(_metricas_de(vol_hist.get(p.numero_pedido)) for p in pedidos)
    valor_faturado = sum(
        (vol_hist.get(p.numero_pedido) or {}).get("valor_faturado") or 0.0
        for p in pedidos
    )
    return ContratoNo(
        contrato_id=c.id, fornecedor_id=c.fornecedor_id,
        fornecedor_nome=c.fornecedor.nome,
        numero_jur=c.numero_jur or "", numero_contrato=c.numero_contrato or "",
        fazenda=c.fazenda or "",
        material=c.material_descricao or c.material_codigo or "",
        unidade=c.unidade_medida or "", preco=float(c.preco_material or 0.0),
        tipo_fornecimento=c.tipo_fornecimento or "",
        status=c.status_contrato or "",
        data_inicio=c.data_inicio, data_fim=c.data_fim,
        volume_contrato=float(c.quantidade_contrato or 0.0),
        quantidade_informada=c.quantidade_contrato is not None,
        total_historico=hist, valor_faturado=round(valor_faturado, 2),
        antecipacao=float(c.valor_antecipacao_financeira or 0.0),
        compensado=float(c.valor_compensado or 0.0),
    )


def _montar_contrato(c, vol_hist, vol_per, transp_per, notas_per, filial_nomes,
                     filial=""):
    no = _montar_contrato_t1(c, vol_hist, filial)
    pedidos = [p for p in c.pedidos.all() if not filial or p.filial == filial]

    # Tabelas 2 e 3: só entram na árvore os pedidos com movimento no período —
    # nível vazio vira ruído no documento e linha em branco na tela.
    por_filial = {}
    for p in pedidos:
        m_pedido = _metricas_de(vol_per.get(p.numero_pedido))
        transportadoras = _montar_transportadoras(p.numero_pedido, transp_per, notas_per)
        if not transportadoras and not (m_pedido.entregue or m_pedido.fiscal):
            continue
        por_filial.setdefault(p.filial or "", []).append(
            PedidoNo(numero_pedido=p.numero_pedido or "-", metricas=m_pedido,
                     transportadoras=transportadoras))

    no.filiais = [
        FilialNo(codigo=cod, nome=filial_nomes.get(cod, ""),
                 metricas=somar(pn.metricas for pn in peds), pedidos=peds)
        for cod, peds in sorted(por_filial.items())
    ]
    return no


def _montar_transportadoras(numero_pedido, transp_per, notas_per):
    resultado = []
    for t in transp_per.get(numero_pedido, []):
        bp = t.get("bp_transportador") or ""
        notas = [
            NotaNo(nr_nota_fiscal=n.get("nr_nota_fiscal") or "-",
                   data_pesagem=n.get("data_pesagem"),
                   metricas=_metricas_de(n))
            for n in sorted(notas_per.get((numero_pedido, bp), []),
                            key=lambda n: (n.get("data_pesagem") or "",
                                           n.get("nr_nota_fiscal") or ""))
        ]
        resultado.append(TransportadoraNo(
            bp=bp, nome=t.get("nome_transportador") or "",
            metricas=_metricas_de(t), notas=notas))
    # "(sem transportadora)" por último: é resto de fechamento, não uma
    # transportadora — ordená-lo junto das outras o jogaria para o topo.
    resultado.sort(key=lambda t: (not t.bp, t.rotulo))
    return resultado


def _garantir_isolamento(relatorio, fornecedor_id):
    """
    Última barreira contra vazamento entre fornecedores.

    RuntimeError e não `assert`: assert é removido quando o Python roda com -O,
    e esta checagem não pode sumir num build otimizado.
    """
    outros = {c.fornecedor_id for c in relatorio.contratos} - {fornecedor_id}
    if outros:
        raise RuntimeError(
            f"Vazamento entre fornecedores: relatorio do fornecedor "
            f"{fornecedor_id} contem contratos de {sorted(outros)}"
        )
