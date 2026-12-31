import os
import sys
from pathlib import Path

if getattr(sys, "frozen", False):
    # Sidecar empacotado via PyInstaller: os `datas` (frontend/, core/static/)
    # ficam extraídos em sys._MEIPASS, não ao lado deste arquivo.
    BASE_DIR = Path(sys._MEIPASS)
else:
    BASE_DIR = Path(__file__).resolve().parent.parent

# Cada instalação (usuário/máquina) pode sobrescrever via variável de ambiente
# BIOMASSA_SECRET_KEY; sem isso, usa a chave abaixo (gerada uma vez para este
# projeto — nunca a chave placeholder "change-in-prod" antiga).
SECRET_KEY = os.environ.get(
    "BIOMASSA_SECRET_KEY",
    "g*rcw7m*!!8!6h!!czc)fqs)ha9*o1x+w2^*fn+tq9f&twc4xa",
)

# Builds empacotados (sys.frozen, o app distribuído) rodam com DEBUG=False
# por padrão — evita expor stack trace/dados sensíveis num app já em uso por
# vários PCs; `manage.py runserver` local (dev) continua com DEBUG=True.
# BIOMASSA_DEBUG sobrescreve os dois casos, se precisar depurar um build.
DEBUG = os.environ.get(
    "BIOMASSA_DEBUG",
    "0" if getattr(sys, "frozen", False) else "1",
) == "1"

ALLOWED_HOSTS = ["127.0.0.1", "localhost"]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "rest_framework.authtoken",
    "corsheaders",
    "core.apps.CoreConfig",
]

MIDDLEWARE = [
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "core.middleware.RoteamentoBancoMiddleware",
    "core.middleware.BancoOcupadoMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

# "default" (LOCAL) é sempre usado pra leitura — cópia própria da máquina,
# nunca a de rede, ver core/db_router.py. "rede" é sempre usado pra escrita —
# a fonte da verdade, onde toda edição/importação realmente acontece.
# BIOMASSA_DB_PATH (nome antigo, de antes de existirem duas cópias) continua
# valendo como fallback dos dois — sem BIOMASSA_DB_PATH_LOCAL/_REDE
# configurados (dev, teste, instalação single-machine), os dois apontam pro
# MESMO arquivo e o roteamento fica desativado (ver DUAL_DB_ATIVO).
_DB_PATH_PADRAO = os.environ.get("BIOMASSA_DB_PATH", str(BASE_DIR / "biomassa.db"))
_DB_PATH_LOCAL  = os.environ.get("BIOMASSA_DB_PATH_LOCAL", _DB_PATH_PADRAO)
_DB_PATH_REDE   = os.environ.get("BIOMASSA_DB_PATH_REDE", _DB_PATH_PADRAO)

# Lido por core/db_router.py e core/db_sync.py. Calculado a partir das env
# vars diretamente (não comparando DATABASES[...]["NAME"] depois) porque o
# test runner do Django reescreve ["NAME"] de CADA alias pra um banco de
# teste próprio (";memory:" ou "test_...") — mesmo "default" e "rede" tendo
# começado com o mesmo caminho, ficariam com nomes diferentes depois disso,
# o que ligaria o roteamento à toa durante os testes (e todo teste quebraria,
# já que TestCase só permite acesso a "default" sem declarar `databases`).
DUAL_DB_ATIVO = bool(os.environ.get("BIOMASSA_DB_PATH_REDE")) and _DB_PATH_REDE != _DB_PATH_LOCAL

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": _DB_PATH_LOCAL,
    },
    "rede": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": _DB_PATH_REDE,
        "OPTIONS": {
            # Várias instalações acessam o mesmo arquivo por rede (SMB) —
            # tempo de espera por lock antes de "database is locked".
            "timeout": 20,
        },
    },
}

DATABASE_ROUTERS = ["core.db_router.RoteadorLeituraLocalEscritaRede"]


def _caminho_em_rede(caminho):
    """
    True se `caminho` está numa unidade de rede (UNC \\\\servidor\\pasta ou
    drive mapeado, ex. Z:\\ mapeado pra um compartilhamento SMB) — usado pra
    decidir o modo de journal do SQLite (ver _ativar_wal). GetDriveTypeW
    identifica DRIVE_REMOTE mesmo quando o caminho parece local (drive
    mapeado), diferente de só checar o prefixo "\\\\".
    """
    if caminho.startswith("\\\\"):
        return True
    unidade = os.path.splitdrive(caminho)[0]
    if not unidade:
        return False
    try:
        import ctypes
        return ctypes.windll.kernel32.GetDriveTypeW(unidade + "\\") == 4  # DRIVE_REMOTE
    except Exception:
        return False


# journal_mode=wal já esteve ativo no arquivo biomassa.db (ligado manualmente
# no passado) — WAL exige memória compartilhada entre processos para
# coordenar o wal-index, o que sistemas de arquivo de rede (SMB/NFS) não
# garantem de forma confiável (a própria documentação do SQLite desaconselha
# WAL sobre rede). Decidido POR CONEXÃO (não mais um único valor global) desde
# que passou a existir "default" (cópia local — sempre WAL, seguro porque
# nunca é de rede) e "rede" (o arquivo compartilhado de verdade — DELETE, como
# sempre foi, se o caminho dele estiver numa unidade de rede).
from django.db.backends.signals import connection_created


def _ativar_wal(sender, connection, **kwargs):
    if connection.vendor == "sqlite":
        cursor = connection.cursor()
        em_rede = _caminho_em_rede(connection.settings_dict["NAME"])
        cursor.execute("PRAGMA journal_mode=%s;" % ("DELETE" if em_rede else "WAL"))
        # Reforça o busy-timeout (ms) em toda conexão nova — mesma motivação
        # do OPTIONS.timeout acima, explícito aqui pra não depender de como
        # o driver sqlite3 do Python mapeia esse OPTIONS internamente.
        cursor.execute("PRAGMA busy_timeout=20000;")


connection_created.connect(_ativar_wal)

LANGUAGE_CODE = "pt-br"
TIME_ZONE     = "America/Cuiaba"
USE_I18N      = True
USE_TZ        = True

STATIC_URL = "/static/"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# ── DRF ──────────────────────────────────────────────────────────────────────
REST_FRAMEWORK = {
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_PARSER_CLASSES": [
        "rest_framework.parsers.JSONParser",
        "rest_framework.parsers.MultiPartParser",
        "rest_framework.parsers.FormParser",
    ],
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework.authentication.TokenAuthentication",
    ],
    # Leitura (GET) liberada sem login em todo o app — modo "somente
    # leitura" (ver core/permissoes_secao.py, que restringe Administração
    # mesmo pra leitura). Escrita sempre exige login; o NÍVEL de acesso
    # (visualização/edição por seção) continua sendo aplicado nas rotas
    # gateadas — este é só o padrão para as rotas SEM secao_view (Gestão,
    # Análises, frontend).
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticatedOrReadOnly",
    ],
}

# ── CORS — permitir Tauri e dev local ─────────────────────────────────────────
CORS_ALLOWED_ORIGINS = [
    "tauri://localhost",
    "http://localhost",
    "http://localhost:1420",
    "http://127.0.0.1:1420",
]
CORS_ALLOW_ALL_ORIGINS = DEBUG   # em dev, aceita tudo

APPEND_SLASH = False             # não redirecionar /foo → /foo/

# ── Cache ────────────────────────────────────────────────────────────────────
# Usado para cachear agregações caras sobre KOB1/ZCP015 (ver
# core/views/romaneios.py). FileBasedCache (arquivo em disco, LOCAL da
# máquina — nunca no compartilhamento de rede onde fica o banco) em vez de
# LocMemCache: o app desktop mata e sobe um processo novo a cada
# fechar/abrir (ver src-tauri/src/lib.rs::kill_backend/start_backend), o
# que zerava um cache em memória toda vez — sem persistir em disco, a tela
# restaurada ao abrir o app (Projeção de Compra, normalmente) sempre pagava
# o custo total das agregações sobre KOB1/ZCP015 de novo. CACHE_TTL_SEGUNDOS
# = None (sem expiração automática — ver romaneios.py) faz o dado ficar em
# cache até o usuário clicar em "Atualizar"/importar de novo, que já limpam
# o cache explicitamente; não há mais um TTL curto limitando a defasagem
# entre PCs, então uma máquina só vê o que outra importou depois de alguém
# clicar em "Atualizar" nela também — troca deliberada, pedida assim.
# Em teste, vira DummyCache (no-op): o cache é global ao processo e não é
# resetado entre TestCase (só o banco é, via rollback), então testes que rodam
# depois de outros no mesmo processo pegariam dados cacheados de um teste
# anterior sem isso.
# Ao importar SGF/ZSD033N/ZCP015/Medição Clientes, o Portal de Campo é
# atualizado sozinho (core/services/ponte_online.py::agendar_apos_importacao,
# 12/12/2026). Nunca nos testes: eles não podem chamar o Portal de verdade.
PONTE_APOS_IMPORTACAO = "test" not in sys.argv

if "test" in sys.argv:
    CACHES = {"default": {"BACKEND": "django.core.cache.backends.dummy.DummyCache"}}
    # Hasher rápido (inseguro) só em teste — cada TestCase cria um superusuário
    # de teste (ver core/tests.py::_get_test_superuser), e o hasher padrão
    # (PBKDF2, propositalmente lento) deixaria a suíte perceptivelmente mais lenta.
    PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
else:
    _CACHE_DIR = Path(os.environ.get("LOCALAPPDATA", BASE_DIR)) / "Biomassa" / "cache"
    CACHES = {
        "default": {
            # FileBasedCache que não grava resultado calculado sobre dados que
            # mudaram no meio da requisição — ver core/cache_backend.py.
            "BACKEND": "core.cache_backend.FileBasedCacheVersaoDados",
            "LOCATION": str(_CACHE_DIR),
        }
    }
