import os
from pathlib import Path
from decouple import config, Config, RepositoryEnv

# In Docker the editable env file lives in a mounted directory (ENV_FILE) so the
# admin "API Key Management" panel can rewrite it atomically. Real environment
# variables still take priority, exactly like python-decouple's default.
_ENV_FILE = os.environ.get('ENV_FILE', '')
if _ENV_FILE and os.path.isfile(_ENV_FILE):
    config = Config(RepositoryEnv(_ENV_FILE))

BASE_DIR = Path(__file__).resolve().parent.parent

SECRET_KEY = config('SECRET_KEY', default='django-insecure-default-key')

# API Key Management: optional dedicated master key used to encrypt stored
# credentials. When blank, SECRET_KEY is used. Leave blank to keep working
# with the existing .env file; set it only when you want key rotation.
API_KEYS_ENCRYPTION_KEY = config('API_KEYS_ENCRYPTION_KEY', default='')

# Optional override for the .env file managed by the admin panel.
API_KEYS_ENV_FILE = config('API_KEYS_ENV_FILE', default='')

DEBUG = config('DEBUG', default=True, cast=bool)

if not DEBUG and SECRET_KEY.startswith('django-insecure'):
    from django.core.exceptions import ImproperlyConfigured
    raise ImproperlyConfigured('Set a real SECRET_KEY when DEBUG is False.')

GROQ_API_KEY = config('GROQ_API_KEY', default='')
GROQ_MODEL = config('GROQ_MODEL', default='openai/gpt-oss-120b')

# ---- Store identity: shown on Contact/Help pages, in the chatbot and in search-engine data ----
# Leave a value empty and it is simply not shown. Nothing is invented.
STORE_NAME = config('STORE_NAME', default='OWNEATMART')
# Top-of-page message. Empty = no bar. Only advertise things the business really offers.
STORE_ANNOUNCEMENT = config('STORE_ANNOUNCEMENT', default='')
STORE_PHONE = config('STORE_PHONE', default='')
STORE_EMAIL = config('STORE_EMAIL', default='')
STORE_ADDRESS = config('STORE_ADDRESS', default='')
STORE_CITY = config('STORE_CITY', default='')
STORE_HOURS = config('STORE_HOURS', default='')
STORE_WHATSAPP = config('STORE_WHATSAPP', default='')
STORE_INSTAGRAM = config('STORE_INSTAGRAM', default='')
STORE_FACEBOOK = config('STORE_FACEBOOK', default='')
BASE_URL = config('BASE_URL', default='https://owneatmart.shop')

ALLOWED_HOSTS = [
    h.strip() for h in config('ALLOWED_HOSTS', default='localhost,127.0.0.1,0.0.0.0').split(',')
    if h.strip()
]
# Loopback must stay allowed: the container healthcheck calls Gunicorn on 127.0.0.1.
if '127.0.0.1' not in ALLOWED_HOSTS and '*' not in ALLOWED_HOSTS:
    ALLOWED_HOSTS.append('127.0.0.1')
# Needed for HTTPS / non-default ports behind Nginx, e.g. https://shop.example.com,http://localhost:8080
CSRF_TRUSTED_ORIGINS = [
    o.strip() for o in config('CSRF_TRUSTED_ORIGINS', default='').split(',') if o.strip()
]
# Turn on only when Nginx (or a load balancer in front of it) terminates HTTPS.
if config('USE_X_FORWARDED_PROTO', default=False, cast=bool):
    SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
# HTTP Strict Transport Security (set e.g. 2592000 once HTTPS works; 0 = off)
SECURE_HSTS_SECONDS = config('SECURE_HSTS_SECONDS', default=0, cast=int)
if config('SECURE_COOKIES', default=False, cast=bool):
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'django.contrib.humanize',
    'store',
    'rest_framework',
    'corsheaders',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'corsheaders.middleware.CorsMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'store.rbac_middleware.StoreDashboardAccessMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'watch_store.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'store.context_processors.cart_count',
                'store.context_processors.wishlist_count',
                'store.context_processors.categories',
                'store.context_processors.gender_nav',
                'store.context_processors.admin_locations',
                'store.context_processors.seo_data',
                'store.context_processors.store_contact',
            ],
        },
    },
]

WSGI_APPLICATION = 'watch_store.wsgi.application'

if config('DB_HOST', default=''):
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.postgresql',
            'NAME': config('POSTGRES_DB', default='watch_store'),
            'USER': config('POSTGRES_USER', default='watch_store'),
            'PASSWORD': config('POSTGRES_PASSWORD', default=''),
            'HOST': config('DB_HOST'),
            'PORT': config('DB_PORT', default='5432'),
            'CONN_MAX_AGE': 60,
        }
    }
else:
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.sqlite3',
            'NAME': BASE_DIR / 'db.sqlite3',
            'OPTIONS': {
                'timeout': 60,
            },
        }
    }

# PostgreSQL role used by admin AI SQL reports (create it with
# `python manage.py create_report_role`). Leave blank to disable them on Postgres.
REPORT_DB_ROLE = config('REPORT_DB_ROLE', default='')

# SQLite bulk import optimizations (set at module level)
import sqlite3
def _set_sqlite_pragma(sender, connection, **kwargs):
    if connection.vendor == 'sqlite':
        cursor = connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.execute("PRAGMA cache_size=-64000")
        cursor.execute("PRAGMA temp_store=MEMORY")
        cursor.execute("PRAGMA mmap_size=268435456")
        cursor.execute("PRAGMA page_size=4096")

from django.db.backends.signals import connection_created
connection_created.connect(_set_sqlite_pragma)

AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
        'OPTIONS': {
            'min_length': 8,
        }
    },
    {
        'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator',
    },
]

LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'UTC'
USE_I18N = True
USE_TZ = True

STATIC_URL = '/static/'
STATICFILES_DIRS = [BASE_DIR / 'static']
STATIC_ROOT = BASE_DIR / 'staticfiles'

MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# Store that receives catalog stock when an import has a Stock value but no
# Store column. Leave blank to use the first active store.
DEFAULT_STORE_ID = config('DEFAULT_STORE_ID', default='')

LOGIN_URL = '/login/'
LOGIN_REDIRECT_URL = '/'
LOGOUT_REDIRECT_URL = '/'

CASHFREE_SECRET_KEY = config('CASHFREE_SECRET_KEY', default='')
CASHFREE_APP_ID = config('CASHFREE_APP_ID', default='')
# Cashfree PG v2 endpoints (legacy .../api/v1 values are upgraded in code).
CASHFREE_API_URL = config('CASHFREE_API_URL', default='https://api.cashfree.com/pg')
CASHFREE_PG_URL = config('CASHFREE_PG_URL', default=CASHFREE_API_URL)
CASHFREE_API_VERSION = config('CASHFREE_API_VERSION', default='2023-08-01')
# Public HTTPS origin used for Cashfree return_url/notify_url callbacks. Set
# this when Django runs behind a proxy (e.g. https://shop.example.com).
CASHFREE_CALLBACK_BASE_URL = config('CASHFREE_CALLBACK_BASE_URL', default='')


SHIPROCKET_EMAIL = config('SHIPROCKET_EMAIL', default='')
SHIPROCKET_PASSWORD = config('SHIPROCKET_PASSWORD', default='')
SHIPROCKET_API_TOKEN = config('SHIPROCKET_API_TOKEN', default='')
SHIPROCKET_PICKUP_LOCATION = config('SHIPROCKET_PICKUP_LOCATION', default='Home')
SHIPROCKET_PICKUP_POSTCODE = config('SHIPROCKET_PICKUP_POSTCODE', default='110001')
SHIPROCKET_PACKAGE_LENGTH = config('SHIPROCKET_PACKAGE_LENGTH', default=10, cast=int)
SHIPROCKET_PACKAGE_BREADTH = config('SHIPROCKET_PACKAGE_BREADTH', default=10, cast=int)
SHIPROCKET_PACKAGE_HEIGHT = config('SHIPROCKET_PACKAGE_HEIGHT', default=10, cast=int)
SHIPROCKET_PACKAGE_WEIGHT = config('SHIPROCKET_PACKAGE_WEIGHT', default=0.5, cast=float)

# ── Smart Returns & Reverse Pickup ──────────────────────────────────────────
# Hidden platform/service charge. It is added to the logistics rate before the
# customer-facing price is shown; it is never displayed as a separate line item.
RETURN_PLATFORM_CHARGE = config('RETURN_PLATFORM_CHARGE', default='20.00', cast=float)
# Dotted paths to provider classes implementing the return-shipping interface.
# Add more integrated logistics partners here to include them in live quotes.
RETURN_SHIPPING_PROVIDERS = [
    'store.services.return_shipping.ShiprocketReturnProvider',
]
SHIPROCKET_REVERSE_PICKUP_LOCATION = config(
    'SHIPROCKET_REVERSE_PICKUP_LOCATION', default=SHIPROCKET_PICKUP_LOCATION
)
# Optional: Shiprocket accounts that require the registered warehouse ID when
# creating a return order. The warehouse name is always sent as well.
SHIPROCKET_REVERSE_PICKUP_LOCATION_ID = config(
    'SHIPROCKET_REVERSE_PICKUP_LOCATION_ID', default=''
)
SHIPROCKET_REVERSE_WAREHOUSE_NAME = config(
    'SHIPROCKET_REVERSE_WAREHOUSE_NAME', default='Warehouse'
)
SHIPROCKET_REVERSE_WAREHOUSE_ADDRESS = config(
    'SHIPROCKET_REVERSE_WAREHOUSE_ADDRESS', default=''
)
SHIPROCKET_REVERSE_WAREHOUSE_CITY = config(
    'SHIPROCKET_REVERSE_WAREHOUSE_CITY', default=''
)
SHIPROCKET_REVERSE_WAREHOUSE_STATE = config(
    'SHIPROCKET_REVERSE_WAREHOUSE_STATE', default=''
)
SHIPROCKET_REVERSE_WAREHOUSE_COUNTRY = config(
    'SHIPROCKET_REVERSE_WAREHOUSE_COUNTRY', default='India'
)
SHIPROCKET_REVERSE_WAREHOUSE_PHONE = config(
    'SHIPROCKET_REVERSE_WAREHOUSE_PHONE', default=''
)
SHIPROCKET_REVERSE_WAREHOUSE_EMAIL = config(
    'SHIPROCKET_REVERSE_WAREHOUSE_EMAIL', default=''
)

# ── Twilio SMS OTP ────────────────────────────────────────────────────────
# OTP login sends the code by email and, when the user has a mobile number on
# their profile, by SMS. Use either an API Key SID/secret or the account auth
# token. A Twilio phone number or Messaging Service SID is required to send.
TWILIO_ACCOUNT_SID = config('TWILIO_ACCOUNT_SID', default='')
TWILIO_API_KEY_SID = config('TWILIO_API_KEY_SID', default='')
TWILIO_API_KEY_SECRET = config('TWILIO_API_KEY_SECRET', default='')
TWILIO_AUTH_TOKEN = config('TWILIO_AUTH_TOKEN', default='')
TWILIO_PHONE_NUMBER = config('TWILIO_PHONE_NUMBER', default='')
TWILIO_MESSAGING_SERVICE_SID = config('TWILIO_MESSAGING_SERVICE_SID', default='')
TWILIO_DEFAULT_COUNTRY_CODE = config('TWILIO_DEFAULT_COUNTRY_CODE', default='+91')
TWILIO_OTP_MESSAGE = config(
    'TWILIO_OTP_MESSAGE',
    default=(
        'Your login OTP is {otp}. It is valid for {minutes} minutes. '
        'Do not share this code with anyone.'
    ),
)

EMAIL_BACKEND = 'django.core.mail.backends.smtp.EmailBackend'
# These remain overridable through .env so the admin Integrations panel can
# update them without editing settings.py.
EMAIL_HOST = config('EMAIL_HOST', default='smtp.gmail.com')
EMAIL_PORT = config('EMAIL_PORT', default=587, cast=int)
EMAIL_USE_TLS = config('EMAIL_USE_TLS', default=True, cast=bool)
EMAIL_HOST_USER = config('EMAIL_HOST_USER', default='test@gmail.com')
EMAIL_HOST_PASSWORD = config('EMAIL_HOST_PASSWORD', default='xxxx xxxx xxxx xxxx')
DEFAULT_FROM_EMAIL = EMAIL_HOST_USER
ADMIN_EMAIL = config('ADMIN_EMAIL', default='Test@gmail.com')

# ── Django REST Framework ─────────────────────────────────────────────────
REST_FRAMEWORK = {
    'DEFAULT_PERMISSION_CLASSES': [
        'rest_framework.permissions.IsAuthenticatedOrReadOnly',
    ],
    'DEFAULT_AUTHENTICATION_CLASSES': [
        'rest_framework.authentication.SessionAuthentication',
        'rest_framework.authentication.BasicAuthentication',
    ],
    'DEFAULT_PAGINATION_CLASS': 'rest_framework.pagination.PageNumberPagination',
    'PAGE_SIZE': 20,
    'DEFAULT_THROTTLE_CLASSES': [
        'rest_framework.throttling.AnonRateThrottle',
        'rest_framework.throttling.UserRateThrottle',
    ],
    'DEFAULT_THROTTLE_RATES': {
        'anon': '100/day',
        'user': '1000/day',
        # Connection tests and credential reveals are rate limited separately.
        'integration_sensitive': '10/minute',
    },
}

# ── CORS ─────────────────────────────────────────────────────────────────
CORS_ALLOW_ALL_ORIGINS = config('CORS_ALLOW_ALL_ORIGINS', default=True, cast=bool)  # set False in production
CORS_ALLOWED_ORIGINS = [
    o.strip() for o in config('CORS_ALLOWED_ORIGINS', default='').split(',') if o.strip()
]

# ── Abandoned Carts ─────────────────────────────────────────────────────
# A cart is considered abandoned if it has had no activity for this many minutes.
ABANDONMENT_THRESHOLD_MINUTES = 30
