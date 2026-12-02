"""Environment parsing and startup validation for PrivAI.

Keeping this logic out of ``settings.py`` makes the safety checks testable
without re-importing Django settings. Settings must call these helpers before
any production service starts.
"""

from __future__ import annotations

import os
import secrets
import sys
from collections.abc import Iterable, Mapping
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from django.core.exceptions import ImproperlyConfigured

# The old settings.py fallback was committed to the repository. It must never
# be accepted as a production signing key again.
LEGACY_INSECURE_SECRET_KEY = (
    "django-insecure-68+$n^@$(7vw^hhquh^6v@0uz*%@_4#4u2rj$w^jzr4#0!iz1#"
)

DEFAULT_ALLOWED_HOSTS = ("localhost", "127.0.0.1", ".onrender.com")
DEFAULT_CSRF_TRUSTED_ORIGINS = (
    "http://localhost:8000",
    "http://127.0.0.1:8000",
    "https://*.onrender.com",
)


def _env(env: Mapping[str, str] | None) -> Mapping[str, str]:
    return env if env is not None else os.environ


def env_bool(
    name: str,
    default: bool = False,
    env: Mapping[str, str] | None = None,
) -> bool:
    """Read a boolean environment variable without treating '' as False."""
    raw = _env(env).get(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def env_int(
    name: str,
    default: int,
    env: Mapping[str, str] | None = None,
) -> int:
    """Read an integer environment variable with a clear configuration error."""
    raw = _env(env).get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw.strip())
    except ValueError as exc:
        raise ImproperlyConfigured(
            f"{name} must be an integer, got {raw!r}."
        ) from exc


def env_float(
    name: str,
    default: float,
    env: Mapping[str, str] | None = None,
) -> float:
    """Read a float environment variable with a clear configuration error."""
    raw = _env(env).get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return float(raw.strip())
    except ValueError as exc:
        raise ImproperlyConfigured(
            f"{name} must be a number, got {raw!r}."
        ) from exc


def parse_csv(
    value: str | None,
    default: Iterable[str] = (),
) -> list[str]:
    """Split a comma-separated setting, trimming whitespace and empty items."""
    items = [item.strip() for item in (value or "").split(",") if item.strip()]
    return items or list(default)


def is_running_tests(
    argv: list[str] | None = None,
    env: Mapping[str, str] | None = None,
) -> bool:
    """Detect Django/pytest test runs so local tests need no production env."""
    args = list(sys.argv if argv is None else argv)
    if any(Path(arg).name in {"pytest", "py.test"} for arg in args):
        return True
    if "test" in args:
        return True
    if "pytest" in sys.modules:
        return True
    return bool(_env(env).get("PYTEST_CURRENT_TEST"))


def get_secret_key(
    *,
    debug: bool,
    running_tests: bool = False,
    env: Mapping[str, str] | None = None,
) -> str:
    """Return a signing key or fail closed in production.

    - Production without a key: raise ``ImproperlyConfigured``.
    - Production with the historical committed key: raise.
    - Debug/tests without a key: generate an ephemeral key.
    - Production with a key shorter than 32 characters: raise.
    """
    raw = (_env(env).get("DJANGO_SECRET_KEY") or "").strip()

    if raw == LEGACY_INSECURE_SECRET_KEY:
        raw = ""

    if not raw:
        if debug or running_tests:
            return secrets.token_urlsafe(50)
        raise ImproperlyConfigured(
            "DJANGO_SECRET_KEY must be set when DEBUG=False. "
            'Generate one with: python -c "import secrets; '
            'print(secrets.token_urlsafe(50))"'
        )

    if not (debug or running_tests) and len(raw) < 32:
        raise ImproperlyConfigured(
            "DJANGO_SECRET_KEY must be at least 32 characters in production."
        )

    return raw


def get_database_config(
    base_dir: str | Path,
    env: Mapping[str, str] | None = None,
) -> dict:
    """Return a Django DATABASES['default'] mapping.

    ``DATABASE_URL`` supports postgres:// and postgresql:// URLs. SQLite stays
    the local default and is configurable through ``SQLITE_PATH``.
    """
    values = _env(env)
    database_url = (values.get("DATABASE_URL") or "").strip()

    if database_url:
        parsed = urlparse(database_url)
        if parsed.scheme not in {"postgres", "postgresql"}:
            raise ImproperlyConfigured(
                "DATABASE_URL must use postgres:// or postgresql://."
            )
        if not parsed.path or parsed.path == "/":
            raise ImproperlyConfigured(
                "DATABASE_URL must include a database name."
            )
        try:
            port = parsed.port
        except ValueError as exc:
            raise ImproperlyConfigured(
                "DATABASE_URL contains an invalid port."
            ) from exc

        options = {}
        sslmode = parse_qs(parsed.query).get("sslmode")
        if sslmode:
            options["sslmode"] = sslmode[0]

        return {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": unquote(parsed.path.lstrip("/")),
            "USER": unquote(parsed.username or ""),
            "PASSWORD": unquote(parsed.password or ""),
            "HOST": parsed.hostname or "",
            "PORT": str(port) if port else "",
            "OPTIONS": options,
            "CONN_MAX_AGE": env_int("DB_CONN_MAX_AGE", 60, values),
            "CONN_HEALTH_CHECKS": True,
        }

    sqlite_path = (values.get("SQLITE_PATH") or "").strip()
    return {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": sqlite_path or str(Path(base_dir) / "db.sqlite3"),
        "OPTIONS": {"timeout": env_int("SQLITE_TIMEOUT", 20, values)},
    }
