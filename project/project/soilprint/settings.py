"""Django settings for SoilPrint project."""

import os
from pathlib import Path
from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env", override=True)

SECRET_KEY = (os.getenv("SECRET_KEY") or os.getenv("DJANGO_SECRET_KEY") or "").strip().strip('"').strip("'")
if not SECRET_KEY:
    raise ImproperlyConfigured(
        "SECRET_KEY is not configured. Copy .env.example to .env and set SECRET_KEY."
    )

DEBUG = (os.getenv("DEBUG") or os.getenv("DJANGO_DEBUG") or "False").lower() in ("true", "1", "yes")
GEMINI_MODEL = (os.getenv("GEMINI_MODEL") or "gemini-3.5-flash-lite").strip().strip('"').strip("'")
ALLOWED_HOSTS = [
    h.strip()
    for h in (os.getenv("ALLOWED_HOSTS") or os.getenv("DJANGO_ALLOWED_HOSTS") or "127.0.0.1,localhost").split(",")
    if h.strip()
]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "rest_framework.authtoken",
    "accounts",
    "predictions.apps.PredictionsConfig",
    "adminpanel",
    "assistant",
    "thingspeak",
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

ROOT_URLCONF = "soilprint.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "assistant.context_processors.latest_soil_context",
            ],
        },
    },
]

WSGI_APPLICATION = "soilprint.wsgi.application"
ASGI_APPLICATION = "soilprint.asgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BASE_DIR / "db.sqlite3",
    }
}

AUTH_USER_MODEL = "accounts.User"

AUTHENTICATION_BACKENDS = [
    "accounts.backends.EmailOrUsernameBackend",
    "django.contrib.auth.backends.ModelBackend",
]

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 6}},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "Asia/Kolkata"
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"

MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

LOGIN_URL = "/accounts/login/"
LOGIN_REDIRECT_URL = "/dashboard/"
LOGOUT_REDIRECT_URL = "/accounts/login/"

# Upload & ML Paths
MAX_UPLOAD_SIZE_MB = int(os.getenv("MAX_UPLOAD_SIZE_MB", "5"))
DATA_UPLOAD_MAX_NUMBER_FILES = 10000
DATA_UPLOAD_MAX_MEMORY_SIZE = 104857600
FILE_UPLOAD_MAX_MEMORY_SIZE = 52428800
ALLOWED_IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
MODELS_DIR = MEDIA_ROOT / "models"
DATASETS_MEDIA_ROOT = MEDIA_ROOT / "datasets"
DATASET_DIR = BASE_DIR / "dataset"
SOIL_DATASET_DIR = DATASET_DIR / "soil"
CROP_CSV_PATH = DATASET_DIR / "crop_recommendation.csv"

# ThingSpeak Sensor Configuration
THINGSPEAK_CHANNEL_ID = (os.getenv("THINGSPEAK_CHANNEL_ID") or "").strip()
THINGSPEAK_READ_KEY = (os.getenv("THINGSPEAK_READ_KEY") or "").strip()
THINGSPEAK_WRITE_KEY = (os.getenv("THINGSPEAK_WRITE_KEY") or "").strip()
THINGSPEAK_OFFLINE_MINUTES = int(os.getenv("THINGSPEAK_OFFLINE_MINUTES", "5"))
THINGSPEAK_CACHE_TTL_SECONDS = 15

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework.authentication.TokenAuthentication",
        "rest_framework.authentication.SessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
    ],
}
