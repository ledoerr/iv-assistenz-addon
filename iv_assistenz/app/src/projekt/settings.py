"""Einstellungen. Konfiguration über Umgebungsvariablen (für Home-Assistant-Add-on, Etappe 2)."""

import os
import secrets
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("IV_DATA_DIR", BASE_DIR.parent / "data"))
DATA_DIR.mkdir(parents=True, exist_ok=True)


def _secret_key() -> str:
    if os.environ.get("IV_SECRET_KEY"):
        return os.environ["IV_SECRET_KEY"]
    datei = DATA_DIR / "secret_key"
    if not datei.exists():
        datei.write_text(secrets.token_urlsafe(50))
        datei.chmod(0o600)
    return datei.read_text().strip()


SECRET_KEY = _secret_key()
DEBUG = os.environ.get("IV_DEBUG", "0") == "1"
ALLOWED_HOSTS = [h for h in os.environ.get("IV_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",") if h]
CSRF_TRUSTED_ORIGINS = [o for o in os.environ.get("IV_CSRF_TRUSTED_ORIGINS", "").split(",") if o]
BASIS_URL = os.environ.get("IV_BASIS_URL", "http://localhost:8000")
#: SEC-04: Zeit der täglichen Sicherung im Add-on (HH:MM, setzt options.py); leer = kein Zeitplan (lokal)
BACKUP_TIME = os.environ.get("BACKUP_TIME", "")
#: SEC-04: Kopie nach Proton Drive eingerichtet und Ordner dort (nur zur Anzeige)
BACKUP_OFFSITE_FOLDER = os.environ.get("PROTON_FOLDER", "") if os.environ.get("PROTON_USERNAME") else ""

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.humanize",
    "storage.master_data",
    "storage.time_recording",
    "storage.payroll",
    "storage.helplessness_allowance",
    "storage.planning",
    "cli",  # NFA-07 Client: Management-Commands
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",  # NFA-01: statische Dateien im Add-on (collectstatic beim Start)
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "projekt.urls"
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            # Template-Filter der Clients (keine Django-App nötig)
            "libraries": {"chf": "web.common.templatetags.chf", "date_extras": "web.common.templatetags.date_extras",
                          "planung": "web.common.templatetags.planung"},
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "utilities.version.build_template_context",
                "web.common.security.tenant_switcher",
                "web.common.security.navigation",
                "web.common.security.elevation",
            ],
        },
    },
]
WSGI_APPLICATION = "projekt.wsgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": DATA_DIR / "iv_assistenz.sqlite3",
    }
}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 10}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
]

LANGUAGE_CODE = "de-ch"
TIME_ZONE = "Europe/Zurich"
USE_I18N = True
USE_TZ = True
USE_THOUSAND_SEPARATOR = True

STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = DATA_DIR / "static"
STATIC_ROOT.mkdir(exist_ok=True)  # WhiteNoise warnt sonst, solange collectstatic nicht lief
MEDIA_ROOT = DATA_DIR / "archiv"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "start"
LOGOUT_REDIRECT_URL = "login"
SESSION_COOKIE_AGE = 60 * 60 * 24 * 30  # 30 Tage angemeldet bleiben (Handy)
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SECURE = not DEBUG and os.environ.get("IV_HTTPS", "1") == "1"
CSRF_COOKIE_SECURE = SESSION_COOKIE_SECURE
# SEC-03: Browser rufen die App nur noch per HTTPS auf (nur auf HTTPS-Antworten gesendet; Gunicorn übernimmt
# X-Forwarded-Proto des Tailscale-Funnels, --forwarded-allow-ips 127.0.0.1). Ohne Subdomains und Preload.
SECURE_HSTS_SECONDS = 365 * 24 * 60 * 60 if SESSION_COOKIE_SECURE else 0

# E-Mail für Login-Links (SEC-01). Ohne SMTP-Konfiguration werden Links in die Konsole geschrieben.
if os.environ.get("IV_EMAIL_HOST"):
    EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
    EMAIL_HOST = os.environ["IV_EMAIL_HOST"]
    EMAIL_PORT = int(os.environ.get("IV_EMAIL_PORT", "587"))
    EMAIL_HOST_USER = os.environ.get("IV_EMAIL_USER", "")
    EMAIL_HOST_PASSWORD = os.environ.get("IV_EMAIL_PASSWORD", "")
    EMAIL_USE_TLS = os.environ.get("IV_EMAIL_TLS", "1") == "1"
else:
    EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"
DEFAULT_FROM_EMAIL = os.environ.get("IV_EMAIL_FROM", "iv-assistenz@localhost")
LOGIN_LINK_GUELTIG_SEKUNDEN = 15 * 60
