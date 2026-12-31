"""
Roteia CADA REQUISIÇÃO (não cada model/query isolada) entre a cópia local do
banco ("default", usada pra leitura) e o arquivo de rede ("rede", usado pra
escrita) — ver core/middleware.py::RoteamentoBancoMiddleware, que marca no
thread-local `_contexto_requisicao.leitura_local_ok` se a requisição atual
PODE ler da cópia local.

Padrão (marca ausente/False) é "rede" — cobre não só requisições de escrita
(POST/PUT/PATCH/DELETE) como também QUALQUER código rodando fora de uma
requisição HTTP (management command, `migrate`, `manage.py shell`, testes),
que nunca passa pelo middleware. Isso importa de dois jeitos:

1. get_or_create/update_or_create (57 usos espalhados pelo app) fazem uma
   leitura seguida de escrita — as duas precisam ir na MESMA conexão, senão
   uma leitura na cópia local (potencialmente atrasada) faria o código achar
   que um registro não existe e criar um duplicado na rede.
2. `migrate` (e qualquer RunPython de migração que consulte o ORM sem
   `.using(...)` explícito) precisa ler/escrever em "rede" mesmo rodando fora
   de request nenhum — sem esse padrão seguro, cairia na cópia local, que
   pode nem ter as tabelas ainda.
3. Autenticação (Token/User/Session) nunca pode ler da cópia local, mesmo em
   requisição de LEITURA (GET) — reproduzido na prática: login (POST) cria o
   Token na rede; o GET seguinte (ex. carregar a tela após logar) resolve
   `request.user` via `TokenAuthentication`, que roda dentro da view (depois
   do middleware já ter marcado a requisição como "pode ler local") — se
   ainda não rodou o sync em segundo plano (backup de um banco grande demora
   alguns segundos, não é instantâneo), o token novo não existe na cópia
   local ainda e a autenticação falha com "Token inválido", derrubando a
   sessão que acabou de logar. Por isso os models de auth abaixo são
   excluídos do roteamento por thread-local e sempre vão pra "rede".
"""
from django.conf import settings

# Sempre "rede" na leitura, independente da requisição ser GET ou não — ver
# ponto 3 acima. app_label, não modelo específico, porque cobre de uma vez
# Token (authtoken), User/Group/Permission (auth) e Session (sessions) sem
# precisar importar cada classe aqui.
_APP_LABELS_SEMPRE_REDE = {"auth", "authtoken", "sessions"}


def alias_escrita():
    """
    Alias onde escrever — para o que o router NÃO alcança: SQL cru
    (`connections[alias_escrita()].cursor()`) e transações
    (`transaction.atomic(using=alias_escrita())`).

    `django.db.connection` e `transaction.atomic()` sem `using` vão SEMPRE para
    "default", que no app instalado é a CÓPIA LOCAL. Era assim que a
    importação da KOB1 e da ZCP015 (INSERT/DELETE em SQL cru) gravava só no
    local.db da máquina — a sincronização seguinte copiava a rede por cima e a
    importação sumia — e que um `atomic()` envolvendo escritas na rede não
    protegia nada (nem o `set_rollback` do dry-run desfazia). Em dev/teste é
    o mesmo arquivo e nada disso aparece.
    """
    return "rede" if settings.DUAL_DB_ATIVO else "default"


def alias_leitura():
    """Alias de onde ler em SQL cru — a mesma decisão do router para o ORM
    (cópia local só quando a requisição pode e a cópia está em dia, ver
    core/middleware.py)."""
    if not settings.DUAL_DB_ATIVO:
        return "default"
    from core.middleware import _contexto_requisicao
    return "default" if getattr(_contexto_requisicao, "leitura_local_ok", False) else "rede"


def _em_modo_offline():
    """Requisição atual marcada como offline pelo middleware (rede fora do
    ar, ver core/rede_status.py) — então TUDO se lê da cópia local."""
    from core.middleware import _contexto_requisicao
    return getattr(_contexto_requisicao, "offline", False)


class RoteadorLeituraLocalEscritaRede:
    """
    `settings.DUAL_DB_ATIVO` é False em dev/teste/instalação single-machine
    (sem BIOMASSA_DB_PATH_REDE configurado) — nesse caso este router não faz
    nada (retorna None em tudo, deixa o Django resolver do jeito padrão de
    sempre). Isso evita ter que ensinar a suíte de testes (core/tests.py) e o
    fluxo de dev a lidar com dois aliases quando, na prática, é um banco só.
    """

    def db_for_read(self, model, **hints):
        if not settings.DUAL_DB_ATIVO:
            return None
        # Offline: nem a autenticação pode ir para a rede — senão o app não
        # loga nem reconhece o token sem VPN. O risco do ponto 3 acima (token
        # recém-criado ainda fora da cópia) não existe aqui: offline não se
        # cria token, só se reaproveita o que já veio na última cópia.
        if _em_modo_offline():
            return "default"
        if model._meta.app_label in _APP_LABELS_SEMPRE_REDE:
            return "rede"
        return alias_leitura()

    def db_for_write(self, model, **hints):
        if not settings.DUAL_DB_ATIVO:
            return None
        return "rede"

    def allow_relation(self, obj1, obj2, **hints):
        return True

    def allow_migrate(self, db, app_label, model_name=None, **hints):
        if not settings.DUAL_DB_ATIVO:
            return None
        # A cópia local não roda migrate sozinha — ela herda o schema via
        # cópia de arquivo inteira (ver core/db_sync.py). A exceção é o boot
        # depois de uma atualização (db_sync.migrar_copia_local): migra a
        # cópia para o app abrir na hora, enquanto a cópia inteira vem em
        # segundo plano.
        return db == "rede" or (db == "default" and MIGRANDO_COPIA_LOCAL)


# Ligado só por core/db_sync.py::migrar_copia_local, durante o migrate da
# cópia local no boot.
MIGRANDO_COPIA_LOCAL = False
