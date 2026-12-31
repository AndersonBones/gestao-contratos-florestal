"""
Configuração da aplicação online. Tudo o que muda entre a máquina de
desenvolvimento e o servidor vem de variáveis de ambiente (ONLINE_*):

  ONLINE_DEBUG            "1" em desenvolvimento (padrão), "0" no servidor
  ONLINE_SECRET_KEY       obrigatória com DEBUG=0
  ONLINE_ALLOWED_HOSTS    domínios separados por vírgula (ex.: colheita.exemplo.com.br)
  ONLINE_CSRF_ORIGINS     origens https separadas por vírgula
  ONLINE_DATABASE_URL     postgres://usuario:senha@host:5432/banco (sem ela: SQLite local)
  ONLINE_PONTE_TOKEN      chave que o app desktop manda na ponte (obrigatória com DEBUG=0)

E-mail (convite de primeiro acesso e "Esqueci minha senha"). Opcional: sem
ONLINE_EMAIL_HOST o Portal não envia e-mail e o administrador manda o link
copiando ou pelo WhatsApp (Acessos).
  ONLINE_EMAIL_HOST       servidor SMTP (ex.: smtp.gmail.com)
  ONLINE_EMAIL_PORT       587 (STARTTLS, padrão) ou 465 (SSL)
  ONLINE_EMAIL_USER       usuário do SMTP
  ONLINE_EMAIL_PASSWORD   senha (de app) do SMTP
  ONLINE_EMAIL_FROM       remetente (padrão: o usuário do SMTP)
"""
import os
import sys
from pathlib import Path
from urllib.parse import unquote, urlparse

BASE_DIR = Path(__file__).resolve().parent.parent

DEBUG = os.environ.get("ONLINE_DEBUG", "1") == "1"

SECRET_KEY = os.environ.get("ONLINE_SECRET_KEY") or (
    "dev-somente-local-nao-usar-no-servidor" if DEBUG else None)
if not SECRET_KEY:
    raise RuntimeError("Defina ONLINE_SECRET_KEY no servidor.")

PONTE_TOKEN = os.environ.get("ONLINE_PONTE_TOKEN") or ("dev-ponte" if DEBUG else "")
if not DEBUG and len(PONTE_TOKEN) < 32:
    raise RuntimeError("Defina ONLINE_PONTE_TOKEN (32+ caracteres) no servidor.")

ALLOWED_HOSTS = [h.strip() for h in os.environ.get(
    "ONLINE_ALLOWED_HOSTS", "127.0.0.1,localhost").split(",") if h.strip()]
CSRF_TRUSTED_ORIGINS = [o.strip() for o in os.environ.get("ONLINE_CSRF_ORIGINS", "").split(",")
                        if o.strip()]

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "acessos",
    "operacao",
    "apontamento",
    "descarga",
    "offline",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
try:   # arquivos estáticos servidos pelo próprio Django no servidor
    import whitenoise  # noqa: F401
    MIDDLEWARE.insert(1, "whitenoise.middleware.WhiteNoiseMiddleware")
except ImportError:
    pass

ROOT_URLCONF = "servidor.urls"
WSGI_APPLICATION = "servidor.wsgi.application"

TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "DIRS": [BASE_DIR / "templates"],
    "APP_DIRS": True,
    "OPTIONS": {"context_processors": [
        "django.template.context_processors.request",
        "django.contrib.auth.context_processors.auth",
        "django.contrib.messages.context_processors.messages",
        "acessos.contexto.perfil",
    ]},
}]


def _banco():
    url = os.environ.get("ONLINE_DATABASE_URL", "").strip()
    if not url:
        return {"ENGINE": "django.db.backends.sqlite3", "NAME": BASE_DIR / "online.db"}
    u = urlparse(url)
    if u.scheme not in ("postgres", "postgresql"):
        raise RuntimeError("ONLINE_DATABASE_URL: só postgres:// é aceito.")
    return {"ENGINE": "django.db.backends.postgresql", "NAME": u.path.lstrip("/"),
            "USER": unquote(u.username or ""), "PASSWORD": unquote(u.password or ""),
            "HOST": u.hostname or "", "PORT": str(u.port or 5432), "CONN_MAX_AGE": 60}


DATABASES = {"default": _banco()}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
     "OPTIONS": {"min_length": 8}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "pt-br"
TIME_ZONE = "America/Cuiaba"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"

# Fotos das placas (apontamento). NÃO são servidas como arquivo público:
# passam pela view apontamento:foto_placa, que confere o acesso. No
# servidor, ONLINE_MEDIA_ROOT deve apontar para um disco persistente.
MEDIA_ROOT = os.environ.get("ONLINE_MEDIA_ROOT") or (BASE_DIR / "media")
MEDIA_URL = "/arquivos/"
# Apontamento exige a foto da placa (com GPS). Desligável só em teste.
APONTAMENTO_EXIGE_FOTO = os.environ.get("ONLINE_EXIGE_FOTO", "1") == "1"
# Carga carregada há mais que isso sai da tela Cargas a apontar (13/12/2026):
# nota em aberto há meses é nota que nunca casou com a entrada (acerto de
# estoque, revenda), assunto do desktop, não caminhão saindo da fazenda. 0 =
# sem prazo. Nos testes fica desligado (as cargas de teste têm data fixa,
# 10/11/2026); o teste da regra liga com override_settings.
APONTAMENTO_DIAS_A_APONTAR = int(os.environ.get("ONLINE_DIAS_A_APONTAR", "90"))
if sys.argv[1:2] == ["test"]:
    APONTAMENTO_DIAS_A_APONTAR = 0
DATA_UPLOAD_MAX_NUMBER_FILES = 5

# Convite e nova senha: link com token do Django (vale uma vez; troca de
# senha ou novo login o invalidam).
EMAIL_HOST = os.environ.get("ONLINE_EMAIL_HOST", "")
EMAIL_PORT = int(os.environ.get("ONLINE_EMAIL_PORT") or 587)
EMAIL_HOST_USER = os.environ.get("ONLINE_EMAIL_USER", "")
EMAIL_HOST_PASSWORD = os.environ.get("ONLINE_EMAIL_PASSWORD", "")
EMAIL_USE_SSL = EMAIL_PORT == 465
EMAIL_USE_TLS = not EMAIL_USE_SSL
EMAIL_TIMEOUT = 20
_REMETENTE = os.environ.get("ONLINE_EMAIL_FROM") or EMAIL_HOST_USER or "portal@localhost"
DEFAULT_FROM_EMAIL = f"Portal de Campo <{_REMETENTE}>" if "<" not in _REMETENTE else _REMETENTE
EMAIL_ATIVO = bool(EMAIL_HOST)
PASSWORD_RESET_TIMEOUT = 60 * 60 * 24 * 3      # 3 dias

LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "inicio"
LOGOUT_REDIRECT_URL = "login"

# O app desktop abre a aplicação numa janela própria; fora isso, nada de
# iframe de terceiros.
X_FRAME_OPTIONS = "DENY"

if not DEBUG:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SECURE_SSL_REDIRECT = os.environ.get("ONLINE_SSL_REDIRECT", "1") == "1"
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = 60 * 60 * 24 * 30
    SECURE_CONTENT_TYPE_NOSNIFF = True

SESSION_COOKIE_AGE = 60 * 60 * 12   # um turno

# Tamanho do retrato que o desktop envia (descompactado).
DATA_UPLOAD_MAX_MEMORY_SIZE = 50 * 1024 * 1024
