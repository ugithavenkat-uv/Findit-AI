"""Central configuration for FindIt AI.

All secrets and deployment-specific values come from environment variables
(see .env.example). No password, secret key or mail credential is hardcoded.
"""

from __future__ import annotations

import os
import secrets
from datetime import timedelta
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


def _env_bool(name: str, default: bool = False) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


class Config:
    """Base application configuration."""

    # A random ephemeral key is used only when .env is absent (development).
    # Production deployments MUST set SECRET_KEY explicitly.
    SECRET_KEY = os.environ.get("SECRET_KEY") or secrets.token_hex(32)
    if not os.environ.get("SECRET_KEY"):
        import warnings

        warnings.warn(
            "SECRET_KEY is not set in the environment; using a temporary random key. "
            "Sessions will be invalidated on restart. Copy .env.example to .env for development.",
            RuntimeWarning,
            stacklevel=2,
        )

    # Database (SQLite by default; foreign keys are enforced on every connection).
    # DATABASE_PATH allows a persistent disk path such as /data/findit.db in production.
    DATABASE_URL = os.environ.get("DATABASE_URL")
    DATABASE_PATH = os.environ.get("DATABASE_PATH") or str(BASE_DIR / "instance" / "findit.db")
    SQLALCHEMY_DATABASE_URI = DATABASE_URL or f"sqlite:///{DATABASE_PATH}"
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {"connect_args": {"check_same_thread": False, "timeout": 30}}

    # Local or persistent file storage. Private files are NEVER served from a static route.
    UPLOAD_ROOT = Path(os.environ.get("UPLOAD_ROOT") or (BASE_DIR / "uploads"))
    PUBLIC_UPLOAD_DIR = UPLOAD_ROOT / "public"
    PRIVATE_UPLOAD_DIR = UPLOAD_ROOT / "private"
    TEMP_UPLOAD_DIR = UPLOAD_ROOT / "tmp"
    BACKUP_DIR = Path(os.environ.get("BACKUP_DIR") or (BASE_DIR / "backups"))
    ALLOWED_IMAGE_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png", ".webp"})
    ALLOWED_IMAGE_MIMES = frozenset({"image/jpeg", "image/png", "image/webp"})
    MAX_IMAGE_BYTES = 5 * 1024 * 1024  # 5 MB (FR-13)
    MAX_CONTENT_LENGTH = 6 * 1024 * 1024  # File plus form fields

    # Public base URL for absolute links in emails and QR codes.
    APP_BASE_URL = os.environ.get("APP_BASE_URL", "")

    # Session & cookie security (NFR-05..10).
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = _env_bool("SESSION_COOKIE_SECURE", False)
    PERMANENT_SESSION_LIFETIME = timedelta(minutes=_env_int("SESSION_TIMEOUT_MINUTES", 30))
    SESSION_TIMEOUT_MINUTES = _env_int("SESSION_TIMEOUT_MINUTES", 30)
    WTF_CSRF_TIME_LIMIT = 3600
    WTF_CSRF_ENABLED = True
    MAX_FAILED_LOGINS = _env_int("MAX_FAILED_LOGINS", 5)
    LOGIN_LOCKOUT_MINUTES = _env_int("LOGIN_LOCKOUT_MINUTES", 15)

    # Email notifications (Flask-Mail, encrypted SMTP).
    MAIL_SERVER = os.environ.get("MAIL_SERVER", "")
    MAIL_PORT = _env_int("MAIL_PORT", 587)
    MAIL_USE_TLS = _env_bool("MAIL_USE_TLS", True)
    MAIL_USE_SSL = _env_bool("MAIL_USE_SSL", False)
    MAIL_USERNAME = os.environ.get("MAIL_USERNAME", "")
    MAIL_PASSWORD = os.environ.get("MAIL_PASSWORD", "")
    MAIL_DEFAULT_SENDER = os.environ.get("MAIL_DEFAULT_SENDER", MAIL_USERNAME or "noreply@findit.local")
    MAIL_SUPPRESS_SEND = _env_bool("MAIL_SUPPRESS_SEND", False)
    NOTIFICATIONS_EMAIL_ENABLED = _env_bool("NOTIFICATIONS_EMAIL_ENABLED", True)

    # AI models, scoring weights and versioning (SRS §7).
    LOAD_AI_MODELS = _env_bool("LOAD_AI_MODELS", True)
    IMAGE_MODEL_NAME = "mobilenet_v2_imagenet1k_v1"
    IMAGE_MODEL_VERSION = "MobileNetV2-IMAGENET1K_V1-224"
    TEXT_MODEL_NAME = os.environ.get("TEXT_MODEL_NAME", "sentence-transformers/all-MiniLM-L6-v2")
    TEXT_MODEL_VERSION = os.environ.get("TEXT_MODEL_VERSION", "all-MiniLM-L6-v2-v1")
    IMAGE_SIZE = 224
    IMAGE_WEIGHT = _env_float("IMAGE_WEIGHT", 0.50)
    TEXT_WEIGHT = _env_float("TEXT_WEIGHT", 0.35)
    CATEGORY_WEIGHT = _env_float("CATEGORY_WEIGHT", 0.10)
    LOCATION_WEIGHT = _env_float("LOCATION_WEIGHT", 0.05)
    MATCH_THRESHOLD = _env_float("MATCH_THRESHOLD", 0.60)
    DUPLICATE_THRESHOLD = _env_float("DUPLICATE_THRESHOLD", 0.90)
    MAX_MATCHES_DISPLAY = _env_int("MAX_MATCHES_DISPLAY", 5)
    MATCH_DATE_TOLERANCE_DAYS = 1

    # Business rules (SRS §6, §8, A-08).
    REPORT_EXPIRY_DAYS = _env_int("REPORT_EXPIRY_DAYS", 60)
    EXPIRY_REMINDER_DAYS = _env_int("EXPIRY_REMINDER_DAYS", 7)
    ARCHIVE_AFTER_DAYS = _env_int("ARCHIVE_AFTER_DAYS", 365)
    HANDOVER_TOKEN_HOURS = _env_int("HANDOVER_TOKEN_HOURS", 72)
    RETENTION_DESCRIPTION = "1 year (college policy approval required for deletion)"
    REWARD_POINTS_PER_RETURN = _env_int("REWARD_POINTS_PER_RETURN", 10)
    SENSITIVE_CATEGORIES = frozenset({"ID and Documents", "Wallets and Bags"})
    QR_SIGNING_KEY = os.environ.get("QR_SIGNING_KEY") or SECRET_KEY

    INITIAL_CATEGORIES = (
        "Electronics",
        "ID and Documents",
        "Wallets and Bags",
        "Keys",
        "Books and Stationery",
        "Clothing",
        "Accessories",
        "Other",
    )
    INITIAL_LOCATIONS = (
        "CSE Block",
        "Library",
        "Canteen",
        "Auditorium",
        "Laboratory",
        "Playground",
        "Parking Area",
    )


class ProductionConfig(Config):
    """HTTPS-aware production configuration for WSGI deployment (Render, Waitress)."""

    DEBUG = False
    TESTING = False
    SECRET_KEY = os.environ.get("SECRET_KEY")
    if not SECRET_KEY:
        raise RuntimeError("SECRET_KEY must be set in the environment for production deployment.")
    QR_SIGNING_KEY = os.environ.get("QR_SIGNING_KEY") or SECRET_KEY
    SESSION_COOKIE_SECURE = True
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    PREFERRED_URL_SCHEME = "https"
    # Single Gunicorn worker with threads loads the AI models once per process.
    LOAD_AI_MODELS = _env_bool("LOAD_AI_MODELS", True)


class DevelopmentConfig(Config):
    """Local laptop / Android-on-Wi-Fi development configuration."""

    DEBUG = _env_bool("FLASK_DEBUG", True)
    SESSION_COOKIE_SECURE = False


class TestingConfig(Config):
    """Fast, isolated configuration for automated tests."""

    TESTING = True
    LOAD_AI_MODELS = False
    WTF_CSRF_ENABLED = False
    MAIL_SUPPRESS_SEND = True
    NOTIFICATIONS_EMAIL_ENABLED = False
    SESSION_COOKIE_SECURE = False
    SQLALCHEMY_DATABASE_URI = os.environ.get("TEST_DATABASE_URL", "sqlite:///:memory:")
