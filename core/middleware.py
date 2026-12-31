import threading

from django.db.utils import OperationalError
from django.http import JsonResponse

# Thread-local lido por core/db_router.py — guarda se a requisição ATUAL pode
# ler da cópia LOCAL. Padrão (atributo nem existe) é NÃO — ou seja, qualquer
# código rodando FORA de uma requisição HTTP passada por este middleware
# (management command, `migrate`, `manage.py shell`, testes) lê da "rede" por
# segurança/consistência, nunca da cópia local (que pode nem ter as tabelas
# ainda — foi exatamente isso que quebrou `migrate --database=rede`: uma
# RunPython de alguma migração consulta o ORM sem `.using(...)` explícito, e
# sem essa marca a leitura caía na cópia local vazia). Só uma requisição
# GET/HEAD/OPTIONS de verdade, processada por este middleware, liga a marca.
#
# Isso também é o que resolve get_or_create/update_or_create (57 usos
# espalhados pelo app): dentro de uma requisição de ESCRITA a marca fica
# desligada, então a leitura interna do get_or_create vai pra "rede" — a
# MESMA conexão da escrita que vem em seguida — nunca lendo uma cópia local
# desatualizada e criando um registro duplicado.
_contexto_requisicao = threading.local()

_METODOS_ESCRITA = {"POST", "PUT", "PATCH", "DELETE"}

# /db/sincronizar (botão "Atualizar", ver config/urls.py::sincronizar_banco)
# já chama sincronizar_copia_local() ela mesma, de forma síncrona, antes de
# responder — sem essa exceção, o auto-sync abaixo dispararia uma SEGUNDA
# cópia completa logo em seguida (a checagem de "escrita bem-sucedida" não
# sabe que essa escrita EM PARTICULAR já É a sincronização), dobrando à toa
# o tempo/tráfego de rede de cada clique em "Atualizar".
#
# Login e logout também: são POST, mas só mexem no Token (authtoken), que é
# SEMPRE lido da rede (core/db_router.py::_APP_LABELS_SEMPRE_REDE) — a cópia
# local não precisa dele. Sem esta exceção, todo login disparava uma cópia
# inteira do banco e, até ela terminar, mandava TODA leitura para a rede: na
# VPN, as primeiras telas depois de entrar ficavam lentas (era a "segunda
# sincronização" logo depois de entrar, relatada em 11/2026).
_ROTAS_SEM_AUTO_SYNC = {"/db/sincronizar", "/auth/login", "/auth/logout", "/carregamento/abrir-portal",
                        "/contratos/portal-fornecedor/abrir"}

# POSTs que funcionam no modo offline (rede fora do ar, ver
# core/rede_status.py): entrar e sair do app não gravam nada offline — o login
# reaproveita o token que já está na cópia local, e o logout só limpa a sessão
# no navegador (ver core/views/auth.py). "↗ Portal de Campo" e "↗ Portal do
# Fornecedor" são POST só para o backend abrir o navegador — não gravam nada e
# funcionam sem o F: (09/12/2026). Toda outra escrita é recusada.
_ROTAS_OFFLINE_OK = {"/auth/login", "/auth/logout", "/carregamento/abrir-portal",
                     "/contratos/portal-fornecedor/abrir"}

# Cabeçalho de toda resposta com o modo atual — a tela mostra/esconde o aviso
# de "modo somente leitura" a partir dele (frontend/src/api.js).
CABECALHO_OFFLINE = "X-Biomassa-Offline"


def em_modo_offline():
    return getattr(_contexto_requisicao, "offline", False)


def _resposta_offline():
    from core.rede_status import MSG_OFFLINE
    resp = JsonResponse({"detail": MSG_OFFLINE, "offline": True}, status=503)
    resp[CABECALHO_OFFLINE] = "1"
    return resp


def forcar_leitura_rede(request):
    """
    `?ao_vivo=1` — desliga a marca de leitura local desta requisição, mandando
    tudo o que ela ler para o banco de REDE.

    Usado pelas janelas-espelho (COGS e Gestão de Custos de Entrada, abertas
    por frontend/src/screens/projecoes.js::window._abrirEspelho), que
    redesenham a cada célula salva na Projeção de Compra. Um GET normal lê da
    CÓPIA LOCAL (ver RoteamentoBancoMiddleware abaixo), e a cópia local só é
    trocada quando o backup do banco inteiro termina — na prática o espelho
    mostraria o número de ANTES da edição por um tempo imprevisível.

    Sem-op quando DUAL_DB_ATIVO é False: "rede" e "default" são o mesmo
    arquivo (ver core/db_router.py).
    """
    if request.GET.get("ao_vivo") == "1":
        _contexto_requisicao.leitura_local_ok = False


class RoteamentoBancoMiddleware:
    """
    Marca no thread-local acima se a requisição atual PODE ler da cópia local
    (ver core/db_router.py::RoteadorLeituraLocalEscritaRede, que lê essa
    marca) e, depois de uma escrita bem-sucedida, dispara a sincronização da
    cópia local em segundo plano (ver core/db_sync.py) — assim quem editou vê
    a própria mudança refletida nas telas de listagem pouco depois de salvar,
    sem precisar clicar em "Atualizar" manualmente. A escrita em si já foi
    confirmada direto no banco de rede antes disso; esse sync só atualiza o
    que as PRÓXIMAS leituras (locais) vão enxergar.
    """
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        from core.db_sync import (
            copia_local_em_dia, disparar_sync_em_background, marcar_escrita, versao_dados,
        )
        from core.rede_status import rede_disponivel
        eh_escrita = request.method in _METODOS_ESCRITA

        # MODO OFFLINE: rede fora do ar. Lê tudo da cópia local (mesmo
        # atrasada — é o que existe) e recusa escrita antes de a view tocar o
        # banco de rede. Sem isto, uma VPN caída virava "Internal Server
        # Error" até no login.
        if not rede_disponivel():
            if eh_escrita and request.path not in _ROTAS_OFFLINE_OK:
                return _resposta_offline()
            _contexto_requisicao.offline = True
            _contexto_requisicao.leitura_local_ok = True
            _contexto_requisicao.versao_dados = versao_dados()
            try:
                response = self.get_response(request)
            finally:
                _contexto_requisicao.offline = False
                _contexto_requisicao.leitura_local_ok = False
                _contexto_requisicao.versao_dados = None
            response[CABECALHO_OFFLINE] = "1"
            return response

        sincroniza = eh_escrita and request.path not in _ROTAS_SEM_AUTO_SYNC
        # Marca ANTES da view: a escrita é confirmada na rede no meio da view,
        # e uma leitura concorrente (ex. a tela consultando enquanto a
        # importação da ZCP015 roda) já não pode confiar na cópia local.
        if sincroniza:
            marcar_escrita()
        # Ler da cópia local só se ela já tem todas as escritas desta máquina.
        # Sem isso, a tela recarregada logo depois de importar lia a cópia
        # antiga, porque a cópia nova ainda estava rodando em segundo plano.
        _contexto_requisicao.leitura_local_ok = (not eh_escrita) and copia_local_em_dia()
        # Versão dos dados no início da requisição — se mudar até o fim, o
        # resultado não vai para o cache (ver core/cache_backend.py).
        _contexto_requisicao.versao_dados = None if eh_escrita else versao_dados()
        try:
            response = self.get_response(request)
        finally:
            _contexto_requisicao.leitura_local_ok = False
            _contexto_requisicao.versao_dados = None
        # Marca DE NOVO, agora com a escrita já confirmada na rede. A marca do
        # início só desvia as leituras; uma cópia que rodou DURANTE a view (ex.
        # a disparada por uma escrita anterior, que repete ao ver a marca do
        # início) fotografou a rede antes do commit e se declarou em dia com
        # ela. Visto no teste de "remover a KOB1 e reimportar": a reimportação
        # estava na rede e a cópia local seguia vazia. Esta segunda marca deixa
        # qualquer cópia feita no meio da view para trás.
        #
        # Mesmo com erro: só uma cópia nova desmarca (senão as leituras
        # ficariam na rede até a próxima escrita).
        if sincroniza:
            marcar_escrita()
            disparar_sync_em_background()
        response[CABECALHO_OFFLINE] = "0"
        return response


class BancoOcupadoMiddleware:
    """
    Traduz um `OperationalError` de "database is locked" (SQLite, sob
    concorrência entre PCs que compartilham o mesmo arquivo por rede) num
    503 com mensagem amigável, em vez do 500 padrão do Django. O
    `busy_timeout` (ver config/settings.py::_ativar_wal) já faz o SQLite
    esperar antes de levantar esse erro — aqui só cuida da resposta que o
    usuário vê quando, mesmo assim, o tempo de espera se esgota.

    Sem retry automático: o busy_timeout já é a espera; repetir a operação
    aqui arriscaria reexecutar escritas não-idempotentes.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_exception(self, request, exception):
        # A rede caiu DEPOIS da sondagem do início da requisição (VPN
        # oscilando): mesma resposta do modo offline, e as próximas
        # requisições já começam offline (ver core/rede_status.py).
        from django.conf import settings
        from core.rede_status import eh_erro_de_rede, marcar_rede_fora
        if (settings.DUAL_DB_ATIVO and isinstance(exception, OperationalError)
                and eh_erro_de_rede(exception)):
            marcar_rede_fora()
            return _resposta_offline()
        if isinstance(exception, OperationalError) and "locked" in str(exception).lower():
            return JsonResponse(
                {"detail": "Banco de dados ocupado por outro usuário, tente novamente em alguns segundos."},
                status=503,
            )
        return None
