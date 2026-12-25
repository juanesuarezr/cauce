import os
from urllib.parse import parse_qsl, unquote, urlparse

from .paths import DATA, RESOURCES, ensure_data_dirs, secret_key

ensure_data_dirs()

VERSION = "0.1.0"
SERVER_MODE = os.environ.get("CAUCE_MODE", "personal") == "server"
# Hosted service: anyone can create an account, or try a disposable practice company. It has no disk and no worker.
DEMO = os.environ.get("CAUCE_DEMO") == "1"
# ChatGPT and Claude can only reach a server; on a personal computer the door does not exist.
MCP = SERVER_MODE
DEBUG = False
SECRET_KEY = secret_key()
ALLOWED_HOSTS = [h for h in os.environ.get("CAUCE_ALLOWED_HOSTS", "127.0.0.1,localhost").split(",") if h]
CSRF_TRUSTED_ORIGINS = [o for o in os.environ.get("CAUCE_TRUSTED_ORIGINS", "").split(",") if o]

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "rest_framework",
    "drf_spectacular",
    "core",
    "modules.files",
    "modules.ledger",
    "modules.finance",
    "modules.projects",
    "modules.lab",
    "modules.inventory",
    "modules.payroll",
    "modules.compliance",
    "modules.work",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "core.middleware.RequestContextMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "core.middleware.IdleTimeoutMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
ROOT_URLCONF = "cauce.urls"
TEMPLATES = [{"BACKEND": "django.template.backends.django.DjangoTemplates"}]
WSGI_APPLICATION = "cauce.wsgi.application"

if url := os.environ.get("DATABASE_URL"):
    db = urlparse(url)
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": db.path.lstrip("/"),
            "USER": unquote(db.username or ""),
            "PASSWORD": unquote(db.password or ""),
            "HOST": db.hostname,
            "PORT": db.port or 5432,
            "OPTIONS": dict(parse_qsl(db.query)),
            "DISABLE_SERVER_SIDE_CURSORS": DEMO,  # its connection pooler shares sessions between requests
        }
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": DATA / "cauce.sqlite3",
            "TEST": {"NAME": DATA / "tmp" / "test.sqlite3"},
            "OPTIONS": {
                # IMMEDIATE serializes writers up front, so read-then-write commands cannot interleave.
                "transaction_mode": "IMMEDIATE",
                "timeout": 20,
                "init_command": "PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL; PRAGMA foreign_keys=ON;",
            },
        }
    }

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
AUTH_USER_MODEL = "core.User"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 10}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
]
LANGUAGE_CODE = "es-co"
TIME_ZONE = "America/Bogota"
USE_TZ = True

SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Strict"
CSRF_COOKIE_SAMESITE = "Strict"
SESSION_COOKIE_NAME = "cauce_session"
CSRF_COOKIE_NAME = "cauce_csrf"
# Loopback is plain HTTP by design; the team deployment sits behind HTTPS.
SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = SERVER_MODE
if SERVER_MODE:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
IDLE_MINUTES = int(os.environ.get("CAUCE_IDLE_MINUTES", "60"))
ACCOUNT_IDLE_MINUTES = 60  # on the hosted service, where a visitor's session lasts as long as their company
SESSION_COOKIE_AGE = max(12 * 3600, IDLE_MINUTES * 60)
X_FRAME_OPTIONS = "SAMEORIGIN"
SECURE_REFERRER_POLICY = "same-origin"

DATA_DIR = DATA
FILES_DIR = DATA / "files"
FILE_UPLOAD_TEMP_DIR = DATA / "tmp"
DATA_UPLOAD_MAX_MEMORY_SIZE = 25 * 1024 * 1024
MAX_FILE_BYTES = (4 if DEMO else 20) * 1024 * 1024
# shortcut: files share the 512 MB of the free database; move them to object storage before raising these.
HOSTED_COMPANY_BYTES, HOSTED_TOTAL_BYTES = 50 * 1024 * 1024, 350 * 1024 * 1024
# Public half of the key that closes the daily copies of the hosted service. Not a secret.
HOSTED_COPY_KEY = os.environ.get("CAUCE_COPY_KEY", "")

WEB_DIST = RESOURCES / "apps" / "web" / "dist"
STATIC_URL = "/static/"
WHITENOISE_ROOT = WEB_DIST if WEB_DIST.exists() else None
WHITENOISE_INDEX_FILE = False

REST_FRAMEWORK = {
    # Reports use ?format=csv; without this DRF would answer 404 before reaching them.
    "URL_FORMAT_OVERRIDE": None,
    "DEFAULT_AUTHENTICATION_CLASSES": ["rest_framework.authentication.SessionAuthentication"],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_SCHEMA_CLASS": "core.schema.Schema",
    "EXCEPTION_HANDLER": "core.errors.exception_handler",
    "UNAUTHENTICATED_USER": "django.contrib.auth.models.AnonymousUser",
}
SPECTACULAR_SETTINGS = {
    "TITLE": "Cauce API",
    "VERSION": VERSION,
    "SERVE_INCLUDE_SCHEMA": False,
    # Choices stay inline: many models have their own «status» and shared names would only be numbers.
    "POSTPROCESSING_HOOKS": [],
}

# Technical log only: request ids and exception classes, never bodies, names or amounts.
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {
        "file": {
            "class": "logging.handlers.RotatingFileHandler",
            "filename": DATA / "config" / "cauce.log",
            "maxBytes": 1_000_000,
            "backupCount": 3,
            "delay": True,
        }
    },
    "loggers": {"cauce": {"handlers": ["file"], "level": "INFO"}, "django": {"handlers": ["file"], "level": "ERROR"}},
}
if DEMO:
    LOGGING["handlers"]["file"] = {"class": "logging.StreamHandler"}
