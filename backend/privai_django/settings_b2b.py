"""
Standalone settings for the PrivAI B2B SaaS product.

The legacy PrivAI application keeps ``privai_django.settings`` and stays
operational. The new product runs on its own settings module so it can own
``AUTH_USER_MODEL = core_app.User`` without disturbing legacy migrations.

Run the new product with:

    DJANGO_SETTINGS_MODULE=privai_django.settings_b2b python manage.py ...

or use the convenience entry point ``backend/manage_b2b.py``.
"""

import os
from datetime import timedelta
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

from privai_django.config import (
    DEFAULT_ALLOWED_HOSTS,
    DEFAULT_CSRF_TRUSTED_ORIGINS,
    env_bool,
    env_int,
    get_database_config,
    get_secret_key,
    is_running_tests,
    parse_csv,
)

BASE_DIR = Path(__file__).resolve().parent.parent

load_dotenv(os.path.join(BASE_DIR.parent, '.env'))

RUNNING_TESTS = is_running_tests()
DEBUG = env_bool('DEBUG', False)
SECRET_KEY = get_secret_key(debug=DEBUG, running_tests=RUNNING_TESTS)

ALLOWED_HOSTS = parse_csv(os.getenv('ALLOWED_HOSTS'), DEFAULT_ALLOWED_HOSTS)
CSRF_TRUSTED_ORIGINS = parse_csv(
    os.getenv('CSRF_TRUSTED_ORIGINS'), DEFAULT_CSRF_TRUSTED_ORIGINS
)

# ---------------------------------------------------------------------------
# Applications: new product only. Legacy apps are intentionally excluded so
# their migrations (which bind AUTH_USER_MODEL to auth_app.UserProfile) never
# run in this settings module.
# ---------------------------------------------------------------------------

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'rest_framework',
    'rest_framework_simplejwt',
    'corsheaders',
    'core_app',
    'knowledge_app',
    'support_app',
    'billing_app',
    'jobs_app',
    'migration_app',
    'drf_spectacular',
]

AUTH_USER_MODEL = 'core_app.User'

PASSWORD_HASHERS = [
    'django.contrib.auth.hashers.Argon2PasswordHasher',
    'django.contrib.auth.hashers.PBKDF2PasswordHasher',
    'django.contrib.auth.hashers.PBKDF2SHA1PasswordHasher',
    'django.contrib.auth.hashers.BCryptSHA256PasswordHasher',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'corsheaders.middleware.CorsMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'privai_django.urls_b2b'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'privai_django.wsgi.application'

DATABASES = {'default': get_database_config(BASE_DIR)}

# --- Legacy migration source -----------------------------------------------
# The inventory/migration tooling reads the old PrivAI tables. If the legacy
# database is separate, set LEGACY_DATABASE_URL and it is exposed as the
# ``legacy`` alias. Otherwise the tables are expected in ``default``.
LEGACY_DATABASE_ALIAS = os.getenv('LEGACY_DATABASE_ALIAS', 'default')
_legacy_database_url = (os.getenv('LEGACY_DATABASE_URL') or '').strip()
if _legacy_database_url:
    DATABASES['legacy'] = get_database_config(
        BASE_DIR, {'DATABASE_URL': _legacy_database_url}
    )
    LEGACY_DATABASE_ALIAS = 'legacy'


AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
        'OPTIONS': {'min_length': 8},
    },
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'UTC'
USE_I18N = True
USE_TZ = True

MEDIA_URL = '/media/'
MEDIA_ROOT = os.getenv('MEDIA_ROOT', os.path.join(BASE_DIR, 'media'))

# Original files for legacy documents live under the legacy media root.
LEGACY_MEDIA_ROOT = os.getenv('LEGACY_MEDIA_ROOT', MEDIA_ROOT)

STATIC_URL = '/static/'
STATIC_ROOT = os.path.join(BASE_DIR, 'staticfiles')
STATICFILES_DIRS = [os.path.join(BASE_DIR, 'static')]

STORAGES = {
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'whitenoise.storage.CompressedManifestStaticFilesStorage'},
}

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

SIMPLE_JWT = {
    'ACCESS_TOKEN_LIFETIME': timedelta(
        minutes=env_int('JWT_ACCESS_LIFETIME_MINUTES', 60)
    ),
    'REFRESH_TOKEN_LIFETIME': timedelta(
        days=env_int('JWT_REFRESH_LIFETIME_DAYS', 7)
    ),
}

REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': [
        'rest_framework_simplejwt.authentication.JWTAuthentication',
        'rest_framework.authentication.SessionAuthentication',
    ],
    # Fail closed: every endpoint opts in to public access explicitly.
    'DEFAULT_PERMISSION_CLASSES': [
        'rest_framework.permissions.IsAuthenticated',
    ],
    'DEFAULT_PAGINATION_CLASS': 'rest_framework.pagination.PageNumberPagination',
    'PAGE_SIZE': env_int('API_PAGE_SIZE', 20),
    'EXCEPTION_HANDLER': 'core_app.errors.api_exception_handler',
    'DEFAULT_SCHEMA_CLASS': 'drf_spectacular.openapi.AutoSchema',
}

SPECTACULAR_SETTINGS = {
    'TITLE': 'PrivAI B2B SaaS API',
    'DESCRIPTION': 'API for PrivAI B2B SaaS support platform',
    'VERSION': '1.0.0',
    'SERVE_INCLUDE_SCHEMA': False,
}

# --- Security ---------------------------------------------------------------
if not DEBUG:
    SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')

SECURE_SSL_REDIRECT = env_bool('SECURE_SSL_REDIRECT', not DEBUG and not RUNNING_TESTS)
SECURE_REDIRECT_EXEMPT = [r'^ready/$', r'^health/$']
SECURE_HSTS_SECONDS = env_int(
    'SECURE_HSTS_SECONDS', 31536000 if not DEBUG and not RUNNING_TESTS else 0
)
SECURE_HSTS_INCLUDE_SUBDOMAINS = env_bool(
    'SECURE_HSTS_INCLUDE_SUBDOMAINS', not DEBUG and not RUNNING_TESTS
)
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = 'same-origin'
X_FRAME_OPTIONS = 'DENY'

SESSION_COOKIE_SECURE = env_bool(
    'SESSION_COOKIE_SECURE', not DEBUG and not RUNNING_TESTS
)
CSRF_COOKIE_SECURE = env_bool(
    'CSRF_COOKIE_SECURE', not DEBUG and not RUNNING_TESTS
)
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = 'Lax'
CSRF_COOKIE_SAMESITE = 'Lax'

if DEBUG:
    CORS_ALLOW_ALL_ORIGINS = True
    CORS_ALLOW_CREDENTIALS = True
else:
    CORS_ALLOWED_ORIGINS = parse_csv(os.getenv('CORS_ALLOWED_ORIGINS'), [])

# --- Email ------------------------------------------------------------------
EMAIL_BACKEND = os.getenv(
    'EMAIL_BACKEND', 'django.core.mail.backends.console.EmailBackend'
)
EMAIL_HOST = os.getenv('EMAIL_HOST', '')
EMAIL_PORT = env_int('EMAIL_PORT', 587)
EMAIL_USE_TLS = env_bool('EMAIL_USE_TLS', True)
EMAIL_HOST_USER = os.getenv('EMAIL_HOST_USER', '')
EMAIL_HOST_PASSWORD = os.getenv('EMAIL_HOST_PASSWORD', '')
DEFAULT_FROM_EMAIL = os.getenv('DEFAULT_FROM_EMAIL', 'noreply@privai.example.com')

# --- Providers --------------------------------------------------------------
DEMO_MODE = env_bool('DEMO_MODE', False)
OPENAI_API_KEY = os.getenv('OPENAI_API_KEY', '')
OPENAI_EMBEDDING_MODEL = os.getenv('OPENAI_EMBEDDING_MODEL', 'text-embedding-3-small')
OPENAI_EMBEDDING_DIMENSIONS = env_int('OPENAI_EMBEDDING_DIMENSIONS', 1536)
OPENAI_GENERATION_MODEL = os.getenv('OPENAI_GENERATION_MODEL', 'gpt-4o')

GENERATION_PROVIDER = os.getenv('GENERATION_PROVIDER', 'auto')
EMBEDDING_PROVIDER = os.getenv('EMBEDDING_PROVIDER', 'auto')

# Validation
ALLOWED_GENERATION_PROVIDERS = ['auto', 'openai', 'deterministic']
ALLOWED_EMBEDDING_PROVIDERS = ['auto', 'openai', 'hashing']

if GENERATION_PROVIDER not in ALLOWED_GENERATION_PROVIDERS:
    raise ImproperlyConfigured(f'Unknown GENERATION_PROVIDER: {GENERATION_PROVIDER}')
if EMBEDDING_PROVIDER not in ALLOWED_EMBEDDING_PROVIDERS:
    raise ImproperlyConfigured(f'Unknown EMBEDDING_PROVIDER: {EMBEDDING_PROVIDER}')

if not DEBUG and not DEMO_MODE:
    if GENERATION_PROVIDER == 'deterministic':
        raise ImproperlyConfigured('Deterministic generation is not allowed in production.')
    if EMBEDDING_PROVIDER == 'hashing':
        raise ImproperlyConfigured('Hashing embeddings are not allowed in production.')
    if not OPENAI_API_KEY:
        raise ImproperlyConfigured('OPENAI_API_KEY is required in production.')

GENERATION_MAX_OUTPUT_TOKENS = env_int('GENERATION_MAX_OUTPUT_TOKENS', 1200)
GENERATION_TIMEOUT_SECONDS = env_int('GENERATION_TIMEOUT_SECONDS', 45)
GENERATION_MAX_ATTEMPTS = env_int('GENERATION_MAX_ATTEMPTS', 2)
GENERATION_MAX_CONCURRENCY = env_int('GENERATION_MAX_CONCURRENCY', 2)

STRIPE_SECRET_KEY = os.getenv('STRIPE_SECRET_KEY', '')
STRIPE_PUBLISHABLE_KEY = os.getenv('STRIPE_PUBLISHABLE_KEY', '')
STRIPE_WEBHOOK_SECRET = os.getenv('STRIPE_WEBHOOK_SECRET', '')

# --- Platform policy --------------------------------------------------------
# Comma-separated roles permitted to reach the API; empty means all roles.
API_ALLOWED_ROLES = parse_csv(os.getenv('API_ALLOWED_ROLES'), [])

EMAIL_VERIFICATION_TOKEN_LIFETIME_HOURS = env_int(
    'EMAIL_VERIFICATION_TOKEN_LIFETIME_HOURS', 24
)
PASSWORD_RESET_TOKEN_LIFETIME_HOURS = env_int(
    'PASSWORD_RESET_TOKEN_LIFETIME_HOURS', 2
)
INVITATION_TOKEN_LIFETIME_DAYS = env_int('INVITATION_TOKEN_LIFETIME_DAYS', 7)

MAX_LOGIN_ATTEMPTS = env_int('MAX_LOGIN_ATTEMPTS', 5)
LOGIN_ATTEMPT_WINDOW_MINUTES = env_int('LOGIN_ATTEMPT_WINDOW_MINUTES', 15)

JOB_LEASE_SECONDS = env_int('JOB_LEASE_SECONDS', 300)
JOB_HEARTBEAT_SECONDS = env_int('JOB_HEARTBEAT_SECONDS', 60)
JOB_MAX_ATTEMPTS = env_int('JOB_MAX_ATTEMPTS', 3)
JOB_POLL_INTERVAL_SECONDS = env_int('JOB_POLL_INTERVAL_SECONDS', 5)
JOB_RETRY_BACKOFF_SECONDS = env_int('JOB_RETRY_BACKOFF_SECONDS', 5)
JOB_RETRY_BACKOFF_MAX_SECONDS = env_int('JOB_RETRY_BACKOFF_MAX_SECONDS', 300)
JOB_HEALTHCHECK_FILE = os.getenv(
    'JOB_HEALTHCHECK_FILE', '/tmp/privai-b2b-worker-heartbeat'
)

# --- Retrieval --------------------------------------------------------------
RETRIEVAL_CANDIDATES = env_int('RETRIEVAL_CANDIDATES', 40)
RETRIEVAL_FINAL_LIMIT = env_int('RETRIEVAL_FINAL_LIMIT', 10)
RETRIEVAL_VECTOR_CANDIDATES = env_int('RETRIEVAL_VECTOR_CANDIDATES', 2000)
RETRIEVAL_VECTOR_ENABLED = env_bool('RETRIEVAL_VECTOR_ENABLED', True)

# --- Ingestion --------------------------------------------------------------
# Long parser work runs in a subprocess so a pathological file can time out
# without blocking the web process. Tests and debug shells may run inline.
INGESTION_SUBPROCESS = env_bool('INGESTION_SUBPROCESS', not DEBUG)
INGESTION_SUBPROCESS_TIMEOUT_SECONDS = env_int(
    'INGESTION_SUBPROCESS_TIMEOUT_SECONDS', 300
)
INGESTION_MAX_EXTRACTED_CHARS = env_int(
    'INGESTION_MAX_EXTRACTED_CHARS', 8_000_000
)
INGESTION_CHUNK_TOKENS = env_int('INGESTION_CHUNK_TOKENS', 400)
INGESTION_CHUNK_OVERLAP_TOKENS = env_int('INGESTION_CHUNK_OVERLAP_TOKENS', 60)
INGESTION_EMBEDDING_BATCH_SIZE = env_int(
    'INGESTION_EMBEDDING_BATCH_SIZE', 64
)
INGESTION_EMBEDDING_MAX_RETRIES = env_int(
    'INGESTION_EMBEDDING_MAX_RETRIES', 2
)
INGESTION_EMBEDDING_TIMEOUT_SECONDS = env_int(
    'INGESTION_EMBEDDING_TIMEOUT_SECONDS', 60
)
INGESTION_OCR_ENABLED = env_bool('INGESTION_OCR_ENABLED', False)
# auto: Docling when installed, pdfplumber fallback for text PDFs.
PDF_EXTRACTOR = os.getenv('PDF_EXTRACTOR', 'auto')
# hashing is deterministic and offline; never use it in production.
EMBEDDING_PROVIDER = os.getenv(
    'EMBEDDING_PROVIDER',
    'auto' if OPENAI_API_KEY else 'hashing',
)

QUOTA_RESERVATION_TIMEOUT_MINUTES = env_int(
    'QUOTA_RESERVATION_TIMEOUT_MINUTES', 30
)

DOCUMENT_MAX_BYTES = env_int('DOCUMENT_MAX_BYTES', 10 * 1024 * 1024)
DOCUMENT_MAX_PDF_PAGES = env_int('DOCUMENT_MAX_PDF_PAGES', 200)
DOCUMENT_MAX_DOCX_BYTES = env_int('DOCUMENT_MAX_DOCX_BYTES', 40 * 1024 * 1024)

if env_bool('REQUIRE_SHARED_BUCKET', False) and not os.getenv('AWS_STORAGE_BUCKET_NAME'):
    raise ImproperlyConfigured('Shared media requires AWS_STORAGE_BUCKET_NAME.')
if os.getenv('AWS_STORAGE_BUCKET_NAME'):
    STORAGES['default'] = {'BACKEND': 'storages.backends.s3.S3Storage'}
    AWS_STORAGE_BUCKET_NAME = os.environ['AWS_STORAGE_BUCKET_NAME']
    AWS_S3_REGION_NAME = os.getenv('AWS_S3_REGION_NAME')
    AWS_S3_ENDPOINT_URL = os.getenv('AWS_S3_ENDPOINT_URL') or None
