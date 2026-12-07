"""
COGNIQ - central configuration.

Everything that differs between "my laptop" and "a real deployment" lives
here and is read from environment variables (optionally via a `.env` file
next to this module), so moving to production is a configuration change, not
a code change:

  DATABASE_URL   sqlalchemy URL. Default: local SQLite file. For real load use
                 PostgreSQL, e.g. postgresql+psycopg2://user:pass@host/cogniq
  SECRET_KEY     JWT signing key. REQUIRED when COGNIQ_ENV=production.
  COGNIQ_ENV     development (default) | production
  CORS_ORIGINS   comma-separated allowed origins (default "*", fine because the
                 bundled frontend is served from the same origin)
  ...plus the tuning knobs below.
"""
import os
import logging
from pathlib import Path

log = logging.getLogger("cogniq.config")


def _load_dotenv() -> None:
    """Minimal .env reader (no extra dependency). Real env vars always win."""
    path = Path(__file__).resolve().parent / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv()


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        log.warning("Invalid integer for %s, using default %s", name, default)
        return default


ENV = os.environ.get("COGNIQ_ENV", "development").lower()
IS_PRODUCTION = ENV == "production"

# COGNIQ_TEST_DB is the older, SQLite-only override used by early test code;
# kept so existing scripts keep working.
_legacy_sqlite = os.environ.get("COGNIQ_TEST_DB")
DATABASE_URL = (
    os.environ.get("DATABASE_URL")
    or (f"sqlite:///{_legacy_sqlite}" if _legacy_sqlite else "sqlite:///./cogniq.db")
)

_DEV_KEY = "cogniq-development-only-key-do-not-use-in-production"
SECRET_KEY = os.environ.get("SECRET_KEY")
if not SECRET_KEY:
    if IS_PRODUCTION:
        raise RuntimeError(
            "SECRET_KEY must be set when COGNIQ_ENV=production "
            "(generate one with: python -c \"import secrets; print(secrets.token_urlsafe(48))\")"
        )
    SECRET_KEY = _DEV_KEY
    log.warning("SECRET_KEY not set - using an insecure development key. Set SECRET_KEY before deploying.")

ACCESS_TOKEN_EXPIRE_MINUTES = _int("ACCESS_TOKEN_EXPIRE_MINUTES", 60 * 12)
CORS_ORIGINS = [o.strip() for o in os.environ.get("CORS_ORIGINS", "*").split(",") if o.strip()]

MIN_PASSWORD_LENGTH = _int("MIN_PASSWORD_LENGTH", 8)

# Brute-force protection on /auth/login
LOGIN_MAX_ATTEMPTS = _int("LOGIN_MAX_ATTEMPTS", 5)            # per (ip, email)
LOGIN_IP_MAX_ATTEMPTS = _int("LOGIN_IP_MAX_ATTEMPTS", 30)     # per ip, any email
LOGIN_LOCKOUT_SECONDS = _int("LOGIN_LOCKOUT_SECONDS", 15 * 60)

# Database connection pool (ignored for SQLite)
DB_POOL_SIZE = _int("DB_POOL_SIZE", 10)
DB_MAX_OVERFLOW = _int("DB_MAX_OVERFLOW", 20)

# Student code runs are CPU-heavy; cap how many execute at once so a burst of
# submissions queues instead of exhausting the machine.
CODE_EXEC_MAX_CONCURRENCY = _int("CODE_EXEC_MAX_CONCURRENCY", 4)
CODE_EXEC_QUEUE_WAIT_SECONDS = _int("CODE_EXEC_QUEUE_WAIT_SECONDS", 60)

# Live monitor thresholds (seconds since last heartbeat)
LIVE_ONLINE_SECONDS = _int("LIVE_ONLINE_SECONDS", 25)
LIVE_IDLE_SECONDS = _int("LIVE_IDLE_SECONDS", 90)

SLOW_REQUEST_SECONDS = float(os.environ.get("SLOW_REQUEST_SECONDS", "1.5"))
APP_VERSION = "0.4.0"

# In a real deployment, set this to false so only admins can create teacher
# accounts (via the admin portal). Left on by default so the demo works.
ALLOW_TEACHER_SELF_REGISTRATION = os.environ.get("ALLOW_TEACHER_SELF_REGISTRATION", "true").lower() == "true"

# bcrypt work factor. 12 is a sound default. Each +1 doubles the CPU cost of
# every login/registration: lowering it speeds up a burst of simultaneous
# logins (exam start) at some cost in resistance to offline cracking if the
# database ever leaks. OWASP's floor is 10. The test-suite uses 4 for speed.
BCRYPT_ROUNDS = _int("BCRYPT_ROUNDS", 12)
