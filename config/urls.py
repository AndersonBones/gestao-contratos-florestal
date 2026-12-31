from django.contrib import admin
from django.urls import path, include
from django.core.cache import cache
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

@api_view(["GET"])
@permission_classes([AllowAny])
def health(request):
    return Response({"status": "ok"})


@api_view(["POST"])
@permission_classes([AllowAny])
def limpar_cache(request):
    # Não muda dado nenhum — só força a próxima leitura a ir ao banco.
    # Liberado sem login (como /health) pra funcionar também no modo
    # "somente leitura", que não tem token.
    cache.clear()
    return Response({"status": "ok"})


@api_view(["POST"])
@permission_classes([AllowAny])
def sincronizar_banco(request):
    """
    Botão "Atualizar" (ver frontend/src/app.js) — puxa uma cópia fresca do
    banco de rede pra cópia local usada nas leituras (ver core/db_sync.py).
    Sem-op (só limpa cache) quando DUAL_DB_ATIVO é False. Liberado sem login,
    mesmo motivo de limpar_cache/health.
    """
    from core.db_sync import sincronizar_copia_local
    try:
        sincronizar_copia_local()
    except Exception as e:
        return Response({"detail": f"Falha ao sincronizar com o banco de rede: {e}"}, status=502)
    return Response({"status": "ok"})


@api_view(["GET"])
@permission_classes([AllowAny])
def sincronizar_progresso(request):
    """
    Consultado via polling pelo frontend enquanto uma sincronização roda
    (manual, via "Atualizar", ou automática após uma escrita) — ver
    core/db_sync.py::progresso_sync. Liberado sem login, mesmo motivo de
    sincronizar_banco (só informativo, não expõe dado nenhum do banco).
    """
    from core.db_sync import progresso_sync
    return Response(progresso_sync())


urlpatterns = [
    path("admin/",              admin.site.urls),
    path("health",              health),
    path("cache/limpar",        limpar_cache),
    path("db/sincronizar",      sincronizar_banco),
    path("db/sincronizar/progresso", sincronizar_progresso),
    path("auth/",             include("core.urls_auth")),
    # FS Indústria
    path("filiais/",          include("core.urls_filiais")),
    path("filiais",           include("core.urls_filiais")),
    path("usuarios/",         include("core.urls_usuarios")),
    path("usuarios",          include("core.urls_usuarios")),
    path("fornecedores/",     include("core.urls_fornecedores")),
    path("fornecedores",      include("core.urls_fornecedores")),
    path("contratos/",        include("core.urls_contratos")),
    path("contratos",         include("core.urls_contratos")),
    path("contratos-venda/",  include("core.urls_contratos_venda")),
    path("contratos-venda",   include("core.urls_contratos_venda")),
    path("contratos-venda-comercial/", include("core.urls_contratos_venda_comercial")),
    path("contratos-venda-comercial",  include("core.urls_contratos_venda_comercial")),
    path("contratos-troca/",           include("core.urls_contratos_troca")),
    path("contratos-troca",            include("core.urls_contratos_troca")),
    path("pedidos/",          include("core.urls_pedidos")),
    path("pedidos",           include("core.urls_pedidos")),
    path("custos-mensais/",   include("core.urls_custos_mensais")),
    path("custos-mensais",    include("core.urls_custos_mensais")),
    path("tabela-frete/",     include("core.urls_tabela_frete")),
    path("tabela-frete",      include("core.urls_tabela_frete")),
    path("projecoes/",        include("core.urls_projecoes")),
    path("projecoes",         include("core.urls_projecoes")),
    path("kob1/",             include("core.urls_kob1")),
    path("fbl1n/",            include("core.urls_fbl1n")),
    path("zmm172/",           include("core.urls_zmm172")),
    path("sgf/",              include("core.urls_sgf")),
    path("suite/",            include("core.urls_suite")),      # painel Atualização das bases
    path("operacoes/",        include("core.urls_operacoes")),  # fila de gravação (importar/remover)
    path("carregamento/",     include("core.urls_carregamento")),
    path("medicao-clientes/", include("core.urls_medicao_clientes")),
    path("importar/",         include("core.urls_importacao")),
    path("analises/",         include("core.urls_analises")),
    # FS Florestal
    path("materiais/",        include("core.urls_materiais")),
    path("clientes/",         include("core.urls_clientes")),
    path("clientes",          include("core.urls_clientes")),
    path("florestal/",        include("core.urls_florestal")),
    path("florestal",         include("core.urls_florestal")),
    path("romaneios/",        include("core.urls_romaneios")),
    path("fatores-conversao-florestal/",  include("core.urls_fatores_conversao_florestal")),
    path("fatores-conversao-florestal",   include("core.urls_fatores_conversao_florestal")),
    path("prestacao-servico/", include("core.urls_prestacao_servico")),
    path("prestacao-servico",  include("core.urls_prestacao_servico")),
    # Frontend
    path("",                  include("core.urls_frontend")),
]
