"""
Configuração do Portal do Fornecedor. Tudo o que muda entre a máquina de
desenvolvimento e o servidor vem de variáveis de ambiente (PORTAL_*):

  PORTAL_DEBUG            "1" em desenvolvimento (padrão), "0" no servidor
  PORTAL_SECRET_KEY       obrigatória com DEBUG=0
  PORTAL_ALLOWED_HOSTS    domínios separados por vírgula
  PORTAL_CSRF_ORIGINS     origens https separadas por vírgula
  PORTAL_DATABASE_URL     postgres://usuario:senha@host:5432/banco (sem ela: SQLite local)
  PORTAL_PONTE_TOKEN      chave que o app desktop manda na ponte (obrigatória com DEBUG=0)
  PORTAL_MEDIA_ROOT       pasta dos PDFs (publicados e assinados) — disco persistente
  PORTAL_URL_PUBLICA      endereço que vai no link do convite (https://...)
  PORTAL_RAIZES_ICP       pasta com os certificados das AC Raiz da ICP-Brasil (.crt/.cer)

  E-mail do convite (o portal manda o link direto para o fornecedor):
  PORTAL_EMAIL_HOST       servidor SMTP (sem ele, no servidor, o link aparece na tela para copiar)
  PORTAL_EMAIL_PORTA      587 (padrão, STARTTLS) ou 465 (SSL)
  PORTAL_EMAIL_USUARIO    login do SMTP
  PORTAL_EMAIL_SENHA      senha do SMTP
  PORTAL_EMAIL_REMETENTE  remetente, ex.: Portal do Fornecedor FS <portal@...> (padrão: o login)
  PORTAL_EMAIL_RESPONDER  para onde vai a resposta do fornecedor (caixa da originação; vírgula separa)

Projeto separado do Portal de Campo (pasta online/): outro endereço, outro
banco. Fornecedor é terceiro externo e vê preço e volume — nada aqui alcança
os dados da operação de campo, e vice-versa.
"""
import os
from pathlib import Path
from urllib.parse import unquote, urlparse

BASE_DIR = Path(__file__).resolve().parent.parent

DEBUG = os.environ.get("PORTAL_DEBUG", "1") == "1"

SECRET_KEY = os.environ.get("PORTAL_SECRET_KEY") or (
    "dev-somente-local-nao-usar-no-servidor" if DEBUG else None)
if not SECRET_KEY:
    raise RuntimeError("Defina PORTAL_SECRET_KEY no servidor.")

PONTE_TOKEN = os.environ.get("PORTAL_PONTE_TOKEN") or ("dev-ponte-fornecedor" if DEBUG else "")
if not DEBUG and len(PONTE_TOKEN) < 32:
    raise RuntimeError("Defina PORTAL_PONTE_TOKEN (32+ caracteres) no servidor.")

ALLOWED_HOSTS = [h.strip() for h in os.environ.get(
    "PORTAL_ALLOWED_HOSTS", "127.0.0.1,localhost").split(",") if h.strip()]
CSRF_TRUSTED_ORIGINS = [o.strip() for o in os.environ.get("PORTAL_CSRF_ORIGINS", "").split(",")
                        if o.strip()]

# Endereço público, para o link do convite. Sem ele, o link sai com o host
# da requisição da ponte — que é o mesmo, mas visto de fora pode não ser.
URL_PUBLICA = os.environ.get("PORTAL_URL_PUBLICA", "").rstrip("/")

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "contas",
    "relatorios",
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

ROOT_URLCONF = "portal.urls"
WSGI_APPLICATION = "portal.wsgi.application"

TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "DIRS": [BASE_DIR / "templates"],
    "APP_DIRS": True,
    "OPTIONS": {"context_processors": [
        "django.template.context_processors.request",
        "django.contrib.auth.context_processors.auth",
        "django.contrib.messages.context_processors.messages",
        "contas.contexto.perfil",
    ]},
}]


def _banco():
    url = os.environ.get("PORTAL_DATABASE_URL", "").strip()
    if not url:
        return {"ENGINE": "django.db.backends.sqlite3", "NAME": BASE_DIR / "portal.db"}
    u = urlparse(url)
    if u.scheme not in ("postgres", "postgresql"):
        raise RuntimeError("PORTAL_DATABASE_URL: só postgres:// é aceito.")
    return {"ENGINE": "django.db.backends.postgresql", "NAME": u.path.lstrip("/"),
            "USER": unquote(u.username or ""), "PASSWORD": unquote(u.password or ""),
            "HOST": u.hostname or "", "PORT": str(u.port or 5432), "CONN_MAX_AGE": 60}


DATABASES = {"default": _banco()}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
     "OPTIONS": {"min_length": 10}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
]

LANGUAGE_CODE = "pt-br"
TIME_ZONE = "America/Cuiaba"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"

# PDFs publicados e assinados. NÃO são servidos como arquivo público: passam
# pelas views de download, que conferem se o documento é do fornecedor logado.
MEDIA_ROOT = os.environ.get("PORTAL_MEDIA_ROOT") or (BASE_DIR / "media")
MEDIA_URL = "/nao-servido/"

# Certificados das AC Raiz da ICP-Brasil (o instalador baixa do ITI).
RAIZES_ICP = Path(os.environ.get("PORTAL_RAIZES_ICP") or (BASE_DIR / "relatorios" / "raizes_icp"))

# PDF assinado devolvido pelo fornecedor (o relatório + a assinatura).
LIMITE_PDF_ASSINADO_MB = 25
DATA_UPLOAD_MAX_NUMBER_FILES = 1
# Publicação da ponte: os PDFs do mês de um fornecedor, em base64 e gzip.
DATA_UPLOAD_MAX_MEMORY_SIZE = 60 * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 5 * 1024 * 1024

# Convite: o link vale por estes dias e só uma vez.
CONVITE_VALIDADE_DIAS = 7

# E-mail do convite. Com PORTAL_EMAIL_HOST, o portal manda o link direto ao
# fornecedor (SMTP). Sem ele: em desenvolvimento o e-mail vira arquivo em
# emails_dev/ (para conferir); no servidor o envio fica desligado e a tela
# mostra o link para copiar, avisando que falta configurar.
EMAIL_HOST = os.environ.get("PORTAL_EMAIL_HOST", "").strip()
if EMAIL_HOST:
    EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
    EMAIL_PORT = int(os.environ.get("PORTAL_EMAIL_PORTA") or 587)
    EMAIL_USE_SSL = EMAIL_PORT == 465
    EMAIL_USE_TLS = not EMAIL_USE_SSL
    EMAIL_HOST_USER = os.environ.get("PORTAL_EMAIL_USUARIO", "")
    EMAIL_HOST_PASSWORD = os.environ.get("PORTAL_EMAIL_SENHA", "")
    EMAIL_TIMEOUT = 20
    DEFAULT_FROM_EMAIL = os.environ.get("PORTAL_EMAIL_REMETENTE", "").strip() or EMAIL_HOST_USER
elif DEBUG:
    EMAIL_BACKEND = "django.core.mail.backends.filebased.EmailBackend"
    EMAIL_FILE_PATH = BASE_DIR / "emails_dev"
    DEFAULT_FROM_EMAIL = "Portal do Fornecedor FS <nao-responda@localhost>"
ENVIA_EMAIL = bool(EMAIL_HOST) or DEBUG
EMAIL_RESPONDER = [e.strip() for e in os.environ.get("PORTAL_EMAIL_RESPONDER", "").split(",") if e.strip()]

LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "inicio"
LOGOUT_REDIRECT_URL = "login"

X_FRAME_OPTIONS = "SAMEORIGIN"   # o PDF abre num <iframe> da própria página

if not DEBUG:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SECURE_SSL_REDIRECT = os.environ.get("PORTAL_SSL_REDIRECT", "1") == "1"
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = 60 * 60 * 24 * 30
    SECURE_CONTENT_TYPE_NOSNIFF = True
    # Sem a biblioteca de assinatura, todo PDF devolvido cairia em análise
    # manual — no servidor isso é erro de instalação, não modo de operação.
    try:
        import pyhanko  # noqa: F401
    except ImportError:
        raise RuntimeError("Falta o pyhanko (pip install -r requirements.txt).")

SESSION_COOKIE_AGE = 60 * 60 * 8
SESSION_COOKIE_HTTPONLY = True

LOGGING = {
    "version": 1, "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "loggers": {"relatorios": {"handlers": ["console"], "level": "INFO"}},
}
