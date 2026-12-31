from rest_framework import serializers
from .models import (
    Fornecedor, Contrato, PedidoFilho, OrdemProducao,
    ContratoCustoMensal, Projecao, ClasseCusto, Kob1ImportLog,
    ContratoVendaIndu, FatorConversaoFlorestal, ContratoVendaComercial,
    TarifaFrete, ContratoJUR, ContratoTroca, ContaContabil,
    ContratoPrestacaoServico, PrestacaoServicoAlvo,
)


def _arredondar_monetarios(attrs, *campos, casas=2):
    """Normaliza campos monetários (R$) pra N casas decimais no momento em
    que chegam do cliente — evita persistir artefatos de ponto flutuante do
    input (ex: 12.339999999999999) que se acumulam em somas posteriores
    (relatórios anuais de custo, conciliação com o SAP). Não resolve
    arredondamento feito em Sum() do SQLite, só a entrada."""
    for campo in campos:
        v = attrs.get(campo)
        if v is not None:
            attrs[campo] = round(v, casas)
    return attrs


class FornecedorSerializer(serializers.ModelSerializer):
    # Aceita com pontuação (até 18 caracteres); validate_cnpj_cpf guarda só os dígitos.
    cnpj_cpf = serializers.CharField(required=False, allow_blank=True, max_length=18)

    class Meta:
        model  = Fornecedor
        fields = ["id", "nome", "tipo", "bp", "cnpj_cpf", "status", "localizacao", "email", "telefone",
                  "nomes_sgf", "criado_em"]
        read_only_fields = ["id", "criado_em"]

    nomes_sgf = serializers.ListField(child=serializers.CharField(max_length=200, allow_blank=True),
                                      required=False)

    def validate_cnpj_cpf(self, value):
        from django.core.exceptions import ValidationError as DjangoValidationError
        from core.models import normalizar_cnpj_cpf
        try:
            return normalizar_cnpj_cpf(value)
        except DjangoValidationError as e:
            raise serializers.ValidationError(e.messages)

    def validate(self, attrs):
        """Nome do SGF só em transportadora, e cada um em um parceiro só
        (senão a carga teria duas donas no Portal de Campo)."""
        from core.services.transportadoras import limpar_nomes, nomes_em_outro_parceiro
        tipo = attrs.get("tipo", getattr(self.instance, "tipo", Fornecedor.TIPO_FORNECEDOR))
        if tipo != Fornecedor.TIPO_TRANSPORTADORA:
            if "nomes_sgf" in attrs or "tipo" in attrs:
                attrs["nomes_sgf"] = []
            return attrs
        if "nomes_sgf" in attrs:
            nomes = limpar_nomes(attrs["nomes_sgf"])
            outros = nomes_em_outro_parceiro(nomes, getattr(self.instance, "id", None))
            if outros:
                raise serializers.ValidationError({"nomes_sgf": [
                    f'"{n}" já é de {f.nome} ({f.bp}).' for n, f in sorted(outros.items())]})
            attrs["nomes_sgf"] = nomes
        return attrs


# ── PedidoFilho ───────────────────────────────────────────────────────────────

class OrdemProducaoSerializer(serializers.ModelSerializer):
    class Meta:
        model  = OrdemProducao
        fields = ["id", "numero_ordem", "descricao"]


class PedidoFilhoSerializer(serializers.ModelSerializer):
    ordens = OrdemProducaoSerializer(many=True, read_only=True)

    class Meta:
        model  = PedidoFilho
        fields = ["id", "contrato_id", "filial", "numero_pedido",
                  "data_inicio", "data_fim", "cadencia_bonus",
                  "observacoes", "criado_em", "atualizado_em", "ordens"]
        read_only_fields = ["id", "criado_em", "atualizado_em", "ordens"]

    def validate_filial(self, v):
        from core.models import Filial
        if not Filial.objects.filter(pk=v).exists():
            raise serializers.ValidationError(f"Filial '{v}' não cadastrada")
        return v


class PedidoFilhoCreateSerializer(serializers.ModelSerializer):
    contrato_id = serializers.IntegerField()
    ordens      = serializers.ListField(child=serializers.CharField(), write_only=True, default=list)

    class Meta:
        model  = PedidoFilho
        fields = ["contrato_id", "filial", "numero_pedido",
                  "data_inicio", "data_fim",
                  "observacoes", "ordens"]

    def validate_filial(self, v):
        from core.models import Filial
        if not Filial.objects.filter(pk=v).exists():
            raise serializers.ValidationError(f"Filial '{v}' não cadastrada")
        return v

    def create(self, validated_data):
        ordens      = validated_data.pop("ordens", [])
        contrato_id = validated_data.pop("contrato_id")
        pedido      = PedidoFilho.objects.create(contrato_id=contrato_id, **validated_data)
        for num in ordens:
            num = num.strip()
            if num:
                OrdemProducao.objects.get_or_create(pedido_filho=pedido, numero_ordem=num)
        return pedido


# ── Contrato ──────────────────────────────────────────────────────────────────

class _FiliaisBonificacaoMixin:
    """
    Normalização e validação de Contrato.filiais_bonificacao, compartilhada
    pelos dois serializers de contrato (o de criação e o de leitura/PATCH) —
    um campo que valesse só num deles salvaria no criar e sumiria no editar.
    """

    def validate_filiais_bonificacao(self, v):
        """
        Normaliza para "CODIGO,CODIGO" ordenado e sem repetição, e valida que
        cada código existe. Sem a ordenação, "1002, 1001" e "1001,1002" seriam
        dois valores diferentes do MESMO vínculo — mesma razão do
        ','.join(sorted(...)) de Projecao.custos_fechados.

        Vazio vira None: é o valor que significa "todas as filiais".
        """
        codigos = sorted({c.strip() for c in (v or "").split(",") if c.strip()})
        if not codigos:
            return None
        from core.models import Filial
        existentes = set(Filial.objects.filter(pk__in=codigos).values_list("codigo", flat=True))
        faltando = [c for c in codigos if c not in existentes]
        if faltando:
            raise serializers.ValidationError(
                f"Filial(is) não cadastrada(s): {', '.join(faltando)}")
        return ",".join(codigos)


class ContratoSerializer(_FiliaisBonificacaoMixin, serializers.ModelSerializer):
    pedidos          = PedidoFilhoSerializer(many=True, read_only=True)
    fornecedor_id    = serializers.IntegerField(required=False)
    fornecedor_nome  = serializers.CharField(source='fornecedor.nome', read_only=True)
    aliquota_efetiva = serializers.ReadOnlyField()
    saldo_antecipacao = serializers.ReadOnlyField()

    class Meta:
        model  = Contrato
        fields = [
            "id", "fornecedor_id", "fornecedor_nome", "numero_jur", "numero_contrato", "tipo",
            "data_inicio", "data_fim", "material_codigo", "material_descricao",
            "unidade_medida", "preco_material", "base_ipca", "modalidade_transporte",
            "tem_frete",
            "frete_reversa", "frete_dedicado", "frete_bio_piranha",
            "tem_colheita", "preco_colheita_fixo", "tem_estradas", "preco_estradas_fixo", "outros_como",
            "tem_bonificacao",
            "aliquota_imposto", "desconta_credito_pis_cofins", "credito_pis_cofins_pct", "aliquota_efetiva",
            "quantidade_contrato", "cadencia_mensal_m3",
            "tipo_fornecimento", "pre_contrato", "projecao_em_revisao", "status_contrato",
            "tipo_bonificacao", "meta_volume_bonus", "preco_bonificacao", "filiais_bonificacao",
            "fazenda", "area_hectares", "volume_estimado_m3",
            "valor_antecipacao_financeira", "parcela_compensacao", "qtde_parcelas",
            "valor_compensado", "saldo_antecipacao",
            "observacoes", "criado_em", "atualizado_em", "pedidos",
        ]
        read_only_fields = ["id", "criado_em", "atualizado_em", "pedidos"]

    def validate(self, attrs):
        return _arredondar_monetarios(
            attrs, "preco_material", "preco_colheita_fixo", "preco_estradas_fixo",
            "preco_bonificacao", "valor_antecipacao_financeira",
            "parcela_compensacao", "valor_compensado",
        )


class ContratoCreateSerializer(_FiliaisBonificacaoMixin, serializers.ModelSerializer):
    fornecedor_id   = serializers.IntegerField()
    numero_contrato = serializers.CharField(required=False, allow_blank=True, allow_null=True, default=None)

    class Meta:
        model  = Contrato
        fields = [
            "fornecedor_id", "numero_jur", "numero_contrato", "tipo",
            "data_inicio", "data_fim", "material_codigo", "material_descricao",
            "unidade_medida", "preco_material", "base_ipca", "modalidade_transporte",
            "tem_frete",
            "frete_reversa", "frete_dedicado", "frete_bio_piranha",
            "tem_colheita", "preco_colheita_fixo", "tem_estradas", "preco_estradas_fixo", "outros_como",
            "tem_bonificacao",
            "aliquota_imposto", "desconta_credito_pis_cofins", "credito_pis_cofins_pct",
            "quantidade_contrato", "cadencia_mensal_m3",
            "tipo_fornecimento", "pre_contrato", "projecao_em_revisao", "status_contrato",
            "tipo_bonificacao", "meta_volume_bonus", "preco_bonificacao", "filiais_bonificacao",
            "fazenda", "area_hectares", "volume_estimado_m3",
            "valor_antecipacao_financeira", "parcela_compensacao", "qtde_parcelas", "valor_compensado",
            "observacoes",
        ]

    def validate_tipo(self, v):
        if v not in ("SPOT", "JURIDICO"):
            raise serializers.ValidationError("tipo deve ser SPOT ou JURIDICO")
        return v

    def validate_modalidade_transporte(self, v):
        if v not in ("CIF", "FOB"):
            raise serializers.ValidationError("modalidade deve ser CIF ou FOB")
        return v

    def validate(self, attrs):
        return _arredondar_monetarios(
            attrs, "preco_material", "preco_colheita_fixo", "preco_estradas_fixo",
            "preco_bonificacao", "valor_antecipacao_financeira",
            "parcela_compensacao", "valor_compensado",
        )

    def create(self, validated_data):
        fornecedor_id = validated_data.pop("fornecedor_id")
        return Contrato.objects.create(fornecedor_id=fornecedor_id, **validated_data)


# ── Custos mensais ────────────────────────────────────────────────────────────

class CustoMensalSerializer(serializers.ModelSerializer):
    contrato_id = serializers.IntegerField()

    class Meta:
        model  = ContratoCustoMensal
        fields = ["id", "contrato_id", "ano", "mes", "tipo_custo",
                  "preco", "meta_volume", "observacoes", "criado_em", "atualizado_em"]
        read_only_fields = ["id", "criado_em", "atualizado_em"]

    def create(self, validated_data):
        contrato_id = validated_data.pop("contrato_id")
        return ContratoCustoMensal.objects.create(contrato_id=contrato_id, **validated_data)

    def validate_mes(self, v):
        if not 1 <= v <= 12:
            raise serializers.ValidationError("mes deve ser entre 1 e 12")
        return v

    def validate_tipo_custo(self, v):
        validos = ("FRETE", "COLHEITA", "ESTRADAS", "BONIFICACAO", "OUTROS")
        if v not in validos:
            raise serializers.ValidationError(f"tipo_custo deve ser um de: {validos}")
        return v

    def validate(self, attrs):
        return _arredondar_monetarios(attrs, "preco")


# ── Projeção ──────────────────────────────────────────────────────────────────

class ProjecaoSerializer(serializers.ModelSerializer):
    pedido_filho_id = serializers.IntegerField()

    class Meta:
        model  = Projecao
        fields = ["id", "pedido_filho_id", "ano", "mes", "volume_m3", "atualizado_em"]
        read_only_fields = ["id", "atualizado_em"]

    def create(self, validated_data):
        pedido_filho_id = validated_data.pop("pedido_filho_id")
        return Projecao.objects.create(pedido_filho_id=pedido_filho_id, **validated_data)


# ── Classes de custo ──────────────────────────────────────────────────────────

class ClasseCustoSerializer(serializers.ModelSerializer):
    class Meta:
        model  = ClasseCusto
        fields = ["codigo", "descricao", "elemento_custo"]


class ContaContabilSerializer(serializers.ModelSerializer):
    class Meta:
        model  = ContaContabil
        fields = ["codigo", "descricao", "elemento_custo"]


class Kob1ImportLogSerializer(serializers.ModelSerializer):
    class Meta:
        model  = Kob1ImportLog
        fields = ["id", "nome_arquivo", "total_lidas", "inseridas",
                  "atualizadas", "ignoradas", "avisos", "duracao_segundos", "importado_em"]


# ── Contrato de Venda Indústria ───────────────────────────────────────────────

class ContratoVendaInduSerializer(serializers.ModelSerializer):
    cliente_id                   = serializers.IntegerField()
    material_venda_id            = serializers.CharField()
    contrato_jur_id              = serializers.IntegerField(required=False, allow_null=True)
    fornecedor_id                = serializers.IntegerField(required=False, allow_null=True)
    contrato_compra_id           = serializers.IntegerField(required=False, allow_null=True)
    # Opcional desde 14/11/2026 (antes obrigatório): contrato sem comercial
    # cadastrado também entra, e o vínculo pode ser feito depois.
    contrato_venda_comercial_id  = serializers.IntegerField(required=False, allow_null=True)

    class Meta:
        model  = ContratoVendaIndu
        fields = [
            "id", "contrato_jur_id", "fornecedor_id",
            "cliente_id", "centro", "numero_contrato_sap",
            "material_venda_id", "tipo_cliente", "preco_unitario", "contrato_compra_id",
            "contrato_venda_comercial_id",
            "ativo", "criado_em", "atualizado_em",
        ]
        read_only_fields = ["id", "criado_em", "atualizado_em"]

    def validate(self, attrs):
        return _arredondar_monetarios(attrs, "preco_unitario")

    def create(self, validated_data):
        return ContratoVendaIndu.objects.create(**validated_data)


# ── Contrato de Venda Comercial ───────────────────────────────────────────────

class ContratoVendaComercialSerializer(serializers.ModelSerializer):
    cliente_id   = serializers.IntegerField()
    cliente_nome = serializers.CharField(source='cliente.nome', read_only=True, default=None)

    class Meta:
        model  = ContratoVendaComercial
        fields = [
            "id", "numero_jur", "cliente_id", "cliente_nome",
            "unidade_medida", "quantidade_total", "preco_unitario",
            "data_inicio", "data_fim", "ativo",
            "criado_em", "atualizado_em",
        ]
        read_only_fields = ["id", "criado_em", "atualizado_em"]

    def validate(self, attrs):
        return _arredondar_monetarios(attrs, "preco_unitario")

    def create(self, validated_data):
        return ContratoVendaComercial.objects.create(**validated_data)


# ── Fator de Conversão Florestal ──────────────────────────────────────────────

class FatorConversaoFlorestalSerializer(serializers.ModelSerializer):
    material_venda_id = serializers.CharField()
    contrato_jur_id   = serializers.IntegerField()

    class Meta:
        model  = FatorConversaoFlorestal
        fields = [
            "id", "material_venda_id", "contrato_jur_id", "ano", "mes",
            "fator_conversao", "observacoes", "criado_em", "atualizado_em",
        ]
        read_only_fields = ["id", "criado_em", "atualizado_em"]

    def validate_mes(self, v):
        if not 1 <= v <= 12:
            raise serializers.ValidationError("mes deve ser entre 1 e 12")
        return v

    def validate_fator_conversao(self, v):
        if v <= 0:
            raise serializers.ValidationError("fator_conversao deve ser maior que zero")
        return v

    def create(self, validated_data):
        return FatorConversaoFlorestal.objects.create(**validated_data)


# ── Tarifa de Frete ───────────────────────────────────────────────────────────

class TarifaFreteSerializer(serializers.ModelSerializer):
    contrato_id      = serializers.IntegerField()
    fornecedor_nome  = serializers.CharField(source="contrato.fornecedor.nome",  read_only=True)
    numero_contrato  = serializers.CharField(source="contrato.numero_contrato",   read_only=True)
    numero_jur       = serializers.CharField(source="contrato.numero_jur",         read_only=True)
    fazenda          = serializers.SerializerMethodField()
    modalidade_label = serializers.CharField(source="get_modalidade_display",      read_only=True)

    def get_fazenda(self, obj):
        c = obj.contrato
        fazenda_map = self.context.get("fazenda_map")
        if fazenda_map is not None:
            return fazenda_map.get(c.id) or c.fazenda or ""
        jur_fazenda = ""
        if c.numero_jur:
            jur_fazenda = ContratoJUR.objects.filter(numero_jur=c.numero_jur) \
                .values_list("fazenda", flat=True).first() or ""
        return jur_fazenda or c.fazenda or ""

    def validate(self, attrs):
        return _arredondar_monetarios(attrs, "preco")

    class Meta:
        model  = TarifaFrete
        fields = [
            "id", "contrato_id", "fornecedor_nome", "numero_contrato", "numero_jur", "fazenda",
            "filial", "modalidade", "modalidade_label", "preco",
            "data_inicio", "data_fim", "atualizado_em",
        ]
        read_only_fields = [
            "id", "fornecedor_nome", "numero_contrato", "numero_jur",
            "modalidade_label", "atualizado_em",
        ]


# -- Prestacao de Servico (colheita / estradas) ------------------------------

# Mais de um contrato de prestação pode cobrir o mesmo (contrato de compra,
# tipo) no mesmo período — o custo projetado usa a MÉDIA dos preços, como a
# Tabela de Frete (ver core/views/projecoes.py::_prestacao_map). Até 11/2026
# havia uma trava de sobreposição aqui (validar_sobreposicao_prestacao).


class PrestacaoServicoAlvoSerializer(serializers.ModelSerializer):
    contrato_compra_id = serializers.IntegerField()
    numero_contrato = serializers.CharField(source="contrato_compra.numero_contrato", read_only=True)
    numero_jur = serializers.CharField(source="contrato_compra.numero_jur", read_only=True)
    fornecedor_nome = serializers.CharField(source="contrato_compra.fornecedor.nome", read_only=True)
    material_codigo = serializers.CharField(source="contrato_compra.material_codigo", read_only=True)
    tipo_label = serializers.CharField(source="get_tipo_display", read_only=True)
    fazenda = serializers.SerializerMethodField()

    def get_fazenda(self, obj):
        # Mesma resolucao de TarifaFreteSerializer.get_fazenda: o JUR vence o
        # campo do contrato, com fallback pra quando o contexto nao vem.
        c = obj.contrato_compra
        fazenda_map = self.context.get("fazenda_map")
        if fazenda_map is not None:
            return fazenda_map.get(c.id) or c.fazenda or ""
        jur_fazenda = ""
        if c.numero_jur:
            jur_fazenda = ContratoJUR.objects.filter(
                numero_jur=c.numero_jur).values_list("fazenda", flat=True).first() or ""
        return jur_fazenda or c.fazenda or ""

    class Meta:
        model = PrestacaoServicoAlvo
        fields = ["id", "contrato_compra_id", "tipo", "tipo_label",
                  "numero_contrato", "numero_jur", "fornecedor_nome",
                  "material_codigo", "fazenda"]
        read_only_fields = ["id", "tipo_label", "numero_contrato", "numero_jur",
                            "fornecedor_nome", "material_codigo", "fazenda"]


class ContratoPrestacaoServicoSerializer(serializers.ModelSerializer):
    prestador_id = serializers.IntegerField()
    prestador_nome = serializers.CharField(source="prestador.nome", read_only=True)
    prestador_bp = serializers.CharField(source="prestador.bp", read_only=True)
    alvos = PrestacaoServicoAlvoSerializer(many=True, read_only=True)

    def validate(self, attrs):
        ini = attrs.get("data_inicio", getattr(self.instance, "data_inicio", None))
        fim = attrs.get("data_fim", getattr(self.instance, "data_fim", None))
        if ini and fim and fim < ini:
            raise serializers.ValidationError("data_fim nao pode ser anterior a data_inicio.")
        pc = attrs.get("preco_colheita", getattr(self.instance, "preco_colheita", None))
        pe = attrs.get("preco_estradas", getattr(self.instance, "preco_estradas", None))
        if pc is None and pe is None:
            raise serializers.ValidationError(
                "Preencha ao menos um preco - de colheita ou de estradas.")
        return _arredondar_monetarios(attrs, "preco_colheita", "preco_estradas")

    class Meta:
        model = ContratoPrestacaoServico
        fields = ["id", "prestador_id", "prestador_nome", "prestador_bp",
                  "numero_contrato", "data_inicio", "data_fim",
                  "preco_colheita", "preco_estradas", "ativo", "observacoes",
                  "alvos", "criado_em", "atualizado_em"]
        read_only_fields = ["id", "prestador_nome", "prestador_bp", "alvos",
                            "criado_em", "atualizado_em"]


class ContratoPrestacaoServicoCreateSerializer(ContratoPrestacaoServicoSerializer):
    """
    Escrita com os alvos junto, no molde de PedidoFilhoCreateSerializer: o pai
    e as linhas filhas numa chamada so, em vez de N round-trips do cliente.
    """
    alvos = serializers.ListField(child=serializers.DictField(), write_only=True, default=list)

    class Meta(ContratoPrestacaoServicoSerializer.Meta):
        read_only_fields = ["id", "prestador_nome", "prestador_bp",
                            "criado_em", "atualizado_em"]

    def validate_alvos(self, alvos):
        vistos = set()
        for a in alvos:
            try:
                cid = int(a.get("contrato_compra_id"))
            except (TypeError, ValueError):
                raise serializers.ValidationError("Alvo sem contrato de compra.")
            tipo = a.get("tipo")
            if tipo not in dict(PrestacaoServicoAlvo.TIPOS):
                raise serializers.ValidationError("Tipo invalido: %r" % (tipo,))
            if (cid, tipo) in vistos:
                raise serializers.ValidationError(
                    "O mesmo contrato de compra aparece duas vezes no mesmo tipo.")
            vistos.add((cid, tipo))
        return alvos

    def create(self, validated_data):
        alvos = validated_data.pop("alvos", [])
        contrato = ContratoPrestacaoServico.objects.create(**validated_data)
        for a in alvos:
            PrestacaoServicoAlvo.objects.create(
                contrato_prestacao=contrato,
                contrato_compra_id=int(a["contrato_compra_id"]),
                tipo=a["tipo"])
        return contrato


class ContratoTrocaSerializer(serializers.ModelSerializer):
    contrato_compra_id      = serializers.IntegerField(allow_null=True, required=False)
    contrato_compra_num     = serializers.CharField(
        source='contrato_compra.numero_contrato', read_only=True, default=None)
    contrato_compra_jur     = serializers.CharField(
        source='contrato_compra.numero_jur', read_only=True, default=None)
    contrato_compra_forn    = serializers.CharField(
        source='contrato_compra.fornecedor.nome', read_only=True, default=None)
    contrato_compra_fazenda = serializers.CharField(
        source='contrato_compra.fazenda', read_only=True, default=None)
    contrato_compra_volume  = serializers.FloatField(
        source='contrato_compra.quantidade_contrato', read_only=True, default=None)
    contrato_jur_id         = serializers.IntegerField(allow_null=True, required=False)
    contrato_jur_num        = serializers.CharField(
        source='contrato_jur.numero_jur', read_only=True, default=None)
    contrato_jur_fazenda    = serializers.CharField(
        source='contrato_jur.fazenda', read_only=True, default=None)
    contrato_jur_forn       = serializers.CharField(
        source='contrato_jur.nome_fomentado', read_only=True, default=None)
    contrato_jur_volume     = serializers.FloatField(
        source='contrato_jur.volume_estimado_m3', read_only=True, default=None)
    contrato_venda_mae_id   = serializers.IntegerField(allow_null=True, required=False)
    contrato_venda_mae_jur  = serializers.CharField(
        source='contrato_venda_mae.numero_jur', read_only=True, default=None)
    contrato_venda_mae_cli  = serializers.CharField(
        source='contrato_venda_mae.cliente.nome', read_only=True, default=None)
    contrato_venda_ids      = serializers.ListField(
        child=serializers.IntegerField(), write_only=True, required=False, default=list)
    vendas                  = serializers.SerializerMethodField()

    def get_vendas(self, obj):
        sap_map = self.context.get('sap_volume_map', {})
        result = []
        for v in obj.contrato_vendas.all():
            if v.contrato_jur_id:
                jur_num = v.contrato_jur.numero_jur
                fazenda = v.contrato_jur.fazenda
            elif v.contrato_compra_id:
                jur_num = v.contrato_compra.numero_jur
                fazenda = v.contrato_compra.fazenda
            else:
                jur_num = fazenda = None
            result.append({
                'id':                  v.id,
                'numero_contrato_sap': v.numero_contrato_sap,
                'cliente_nome':        v.cliente.nome if v.cliente_id else None,
                'jur_numero':          jur_num,
                'fazenda':             fazenda,
                'volume':              sap_map.get(v.numero_contrato_sap),
            })
        return result

    def create(self, validated_data):
        ids = validated_data.pop('contrato_venda_ids', [])
        troca = ContratoTroca.objects.create(**validated_data)
        if ids:
            troca.contrato_vendas.set(ids)
        return troca

    def update(self, instance, validated_data):
        ids = validated_data.pop('contrato_venda_ids', None)
        for attr, val in validated_data.items():
            setattr(instance, attr, val)
        instance.save()
        if ids is not None:
            instance.contrato_vendas.set(ids)
        return instance

    class Meta:
        model  = ContratoTroca
        fields = [
            'id',
            'contrato_compra_id', 'contrato_compra_num',
            'contrato_compra_jur', 'contrato_compra_forn',
            'contrato_compra_fazenda', 'contrato_compra_volume',
            'contrato_jur_id', 'contrato_jur_num',
            'contrato_jur_fazenda', 'contrato_jur_forn', 'contrato_jur_volume',
            'contrato_venda_mae_id', 'contrato_venda_mae_jur', 'contrato_venda_mae_cli',
            'volume',
            'contrato_venda_ids', 'vendas',
            'numero_referencia', 'descricao', 'status',
            'observacoes', 'criado_em', 'atualizado_em',
        ]
        read_only_fields = ['id', 'criado_em', 'atualizado_em']
