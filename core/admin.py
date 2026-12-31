from django.contrib import admin
from .models import (
    Fornecedor, Contrato, PedidoFilho, OrdemProducao,
    ContratoCustoMensal, Projecao, ClasseCusto,
    Kob1Lancamento, Kob1ImportLog, MaterialConversao,
    TarifaFrete,
)


@admin.register(Fornecedor)
class FornecedorAdmin(admin.ModelAdmin):
    list_display  = ["bp", "nome", "status", "criado_em"]
    search_fields = ["nome", "bp"]
    list_filter   = ["status"]


class OrdemInline(admin.TabularInline):
    model  = OrdemProducao
    extra  = 1
    fields = ["numero_ordem", "descricao"]


class PedidoFilhoInline(admin.TabularInline):
    model  = PedidoFilho
    extra  = 0
    fields = ["filial", "numero_pedido", "data_inicio", "data_fim"]
    show_change_link = True


class CustoMensalInline(admin.TabularInline):
    model    = ContratoCustoMensal
    extra    = 0
    fields   = ["ano", "mes", "tipo_custo", "preco", "meta_volume"]
    ordering = ["ano", "mes", "tipo_custo"]


@admin.register(Contrato)
class ContratoAdmin(admin.ModelAdmin):
    list_display  = ["numero_jur", "numero_contrato", "fornecedor", "material_codigo", "tipo",
                     "get_aliquota", "data_inicio", "data_fim"]
    search_fields = ["numero_jur", "numero_contrato", "fornecedor__nome", "fornecedor__bp"]
    list_filter   = ["tipo", "material_codigo"]
    list_select_related = ["fornecedor"]
    inlines       = [PedidoFilhoInline, CustoMensalInline]

    @admin.display(description="Alíquota")
    def get_aliquota(self, obj):
        if obj.desconta_credito_pis_cofins and obj.credito_pis_cofins_pct:
            return f"{obj.aliquota_base * 100:.3f}% (MATERIAL: {obj.aliquota_efetiva * 100:.3f}%)"
        return f"{obj.aliquota_base * 100:.3f}%"


@admin.register(PedidoFilho)
class PedidoFilhoAdmin(admin.ModelAdmin):
    list_display  = ["__str__", "contrato", "filial", "numero_pedido", "data_inicio", "data_fim"]
    search_fields = ["numero_pedido", "contrato__numero_contrato", "contrato__fornecedor__nome"]
    list_filter   = ["filial"]
    list_select_related = ["contrato", "contrato__fornecedor"]
    inlines       = [OrdemInline]


@admin.register(OrdemProducao)
class OrdemProducaoAdmin(admin.ModelAdmin):
    list_display        = ["numero_ordem", "pedido_filho", "descricao"]
    search_fields       = ["numero_ordem", "pedido_filho__contrato__numero_contrato"]
    list_select_related = ["pedido_filho", "pedido_filho__contrato"]


@admin.register(ClasseCusto)
class ClasseCustoAdmin(admin.ModelAdmin):
    list_display = ["codigo", "descricao", "elemento_custo"]
    list_filter  = ["elemento_custo"]


@admin.register(Kob1Lancamento)
class Kob1LancamentoAdmin(admin.ModelAdmin):
    list_display        = ["nr_doc_referencia", "divisao", "ordem", "get_elemento",
                           "valor", "quantidade", "unidade", "periodo", "exercicio"]
    search_fields       = ["nr_doc_referencia", "ordem", "denom_objeto"]
    list_filter         = ["divisao", "exercicio", "periodo"]
    list_select_related = ["classe_custo"]
    ordering            = ["-importado_em"]

    @admin.display(description="Elemento", ordering="classe_custo__elemento_custo")
    def get_elemento(self, obj):
        return obj.classe_custo.elemento_custo


@admin.register(Kob1ImportLog)
class Kob1ImportLogAdmin(admin.ModelAdmin):
    list_display    = ["nome_arquivo", "total_lidas", "inseridas", "atualizadas",
                       "ignoradas", "duracao_segundos", "importado_em"]
    readonly_fields = ["nome_arquivo", "total_lidas", "inseridas", "atualizadas",
                       "ignoradas", "duracao_segundos", "importado_em"]
    ordering        = ["-importado_em"]

    def has_add_permission(self, request):
        return False


@admin.register(MaterialConversao)
class MaterialConversaoAdmin(admin.ModelAdmin):
    list_display  = ["codigo", "descricao", "label", "grupo", "unidade_medida", "fator_conversao"]
    search_fields = ["codigo", "descricao", "label", "grupo"]
    list_editable = ["fator_conversao"]

# ── Módulo FS Florestal ───────────────────────────────────────────────────────
from .models import (
    MaterialEntrada, MaterialVenda, Cliente,
    ContratoJUR, ContratoVenda,
    ZCP015Lancamento, ZCP015ImportLog,
    ZSD033NLancamento, ZSD033NImportLog,
    FatorConversaoFlorestal,
)

@admin.register(MaterialEntrada)
class MaterialEntradaAdmin(admin.ModelAdmin):
    list_display  = ["codigo", "descricao"]
    search_fields = ["codigo", "descricao"]

@admin.register(MaterialVenda)
class MaterialVendaAdmin(admin.ModelAdmin):
    list_display  = ["codigo", "descricao"]
    search_fields = ["codigo", "descricao"]

@admin.register(Cliente)
class ClienteAdmin(admin.ModelAdmin):
    list_display  = ["bp", "nome", "tipo", "status", "criado_em"]
    search_fields = ["bp", "nome"]
    list_filter   = ["tipo", "status"]


class ContratoVendaInline(admin.TabularInline):
    model  = ContratoVenda
    extra  = 0
    fields = ["numero_contrato", "tipo", "bp_cliente", "nome_cliente",
              "unidade_venda", "volume_contratado", "centro_vendedor", "pedido_compra_industria"]
    show_change_link = True


@admin.register(ContratoJUR)
class ContratoJURAdmin(admin.ModelAdmin):
    list_display  = ["numero_jur", "fazenda", "fornecedor",
                     "area_hectares", "volume_estimado_m3", "data_inicio", "data_fim"]
    search_fields = ["numero_jur", "fazenda", "fornecedor__nome"]
    list_select_related = ["fornecedor"]
    inlines       = [ContratoVendaInline]


@admin.register(ContratoVenda)
class ContratoVendaAdmin(admin.ModelAdmin):
    list_display  = ["numero_contrato", "contrato_jur", "tipo", "bp_cliente",
                     "nome_cliente", "unidade_venda", "volume_contratado", "centro_vendedor"]
    search_fields = ["numero_contrato", "bp_cliente", "nome_cliente",
                     "contrato_jur__numero_jur"]
    list_filter   = ["tipo", "unidade_venda"]
    list_select_related = ["contrato_jur", "cliente", "pedido_compra_industria"]


@admin.register(ZCP015Lancamento)
class ZCP015Admin(admin.ModelAdmin):
    list_display  = ["nr_romaneio", "contrato_compra", "bp_fornecedor",
                     "nome_fornecedor", "filial_destino", "material_codigo",
                     "volume_m3", "nr_nota_fiscal", "data_pesagem", "exercicio", "periodo"]
    search_fields = ["nr_romaneio", "contrato_compra", "bp_fornecedor", "nr_nota_fiscal"]
    list_filter   = ["exercicio", "periodo", "filial_destino"]

@admin.register(ZCP015ImportLog)
class ZCP015ImportLogAdmin(admin.ModelAdmin):
    list_display    = ["nome_arquivo", "total_lidas", "inseridas", "atualizadas",
                       "ignoradas", "duracao_segundos", "importado_em"]
    readonly_fields = ["nome_arquivo", "total_lidas", "inseridas", "atualizadas",
                       "ignoradas", "duracao_segundos", "importado_em"]
    def has_add_permission(self, request): return False

@admin.register(ZSD033NLancamento)
class ZSD033NAdmin(admin.ModelAdmin):
    list_display  = ["nr_romaneio", "nr_documento", "contrato_venda", "bp_cliente",
                     "nome_cliente", "material_codigo", "volume_m3", "unidade",
                     "valor_total", "nr_nota_fiscal", "data_documento", "exercicio", "periodo"]
    search_fields = ["nr_romaneio", "nr_documento", "contrato_venda",
                     "bp_cliente", "nr_nota_fiscal"]
    list_filter   = ["exercicio", "periodo", "centro_vendedor"]

@admin.register(ZSD033NImportLog)
class ZSD033NImportLogAdmin(admin.ModelAdmin):
    list_display    = ["nome_arquivo", "total_lidas", "inseridas", "atualizadas",
                       "ignoradas", "duracao_segundos", "importado_em"]
    readonly_fields = ["nome_arquivo", "total_lidas", "inseridas", "atualizadas",
                       "ignoradas", "duracao_segundos", "importado_em"]
    def has_add_permission(self, request): return False


@admin.register(FatorConversaoFlorestal)
class FatorConversaoFlorestalAdmin(admin.ModelAdmin):
    list_display        = ["material_venda", "get_tipo_material", "mes", "ano",
                           "fator_conversao", "atualizado_em"]
    list_filter         = ["material_venda__tipo", "ano", "mes"]
    search_fields       = ["material_venda__codigo", "material_venda__descricao"]
    list_select_related = ["material_venda"]
    list_editable       = ["fator_conversao"]
    ordering            = ["material_venda", "ano", "mes"]

    @admin.display(description="Tipo", ordering="material_venda__tipo")
    def get_tipo_material(self, obj):
        return obj.material_venda.tipo


@admin.register(TarifaFrete)
class TarifaFreteAdmin(admin.ModelAdmin):
    list_display        = ["contrato", "filial", "modalidade", "preco", "data_inicio", "data_fim", "atualizado_em"]
    list_filter         = ["filial", "modalidade"]
    search_fields       = ["contrato__fornecedor__nome", "contrato__numero_contrato"]
    list_select_related = ["contrato__fornecedor"]
    ordering            = ["contrato__fornecedor__nome", "filial", "modalidade", "data_inicio"]


from .models import EnvioRelatorioFornecedor


@admin.register(EnvioRelatorioFornecedor)
class EnvioRelatorioFornecedorAdmin(admin.ModelAdmin):
    """Log de auditoria: somente leitura, nunca editavel pela interface."""
    list_display = ("enviado_em", "fornecedor", "canal", "status", "usuario",
                    "qtd_contratos", "valor_a_faturar")
    list_filter = ("canal", "status", "enviado_em")
    search_fields = ("fornecedor__nome", "fornecedor__bp", "destinatarios",
                     "contratos_jur", "usuario")
    date_hierarchy = "enviado_em"

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
