"""Settings loaded from environment (.env locally, Render env vars in production)."""
import os
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

# Database: Neon Postgres in production; SQLite locally/tests unless DATABASE_URL is forced.
# Locally we default to SQLite even if .env has the Neon URL, unless USE_REMOTE_DB=1.
_env_db = os.getenv("DATABASE_URL", "")
if os.getenv("RENDER") or os.getenv("USE_REMOTE_DB") == "1":
    DATABASE_URL = _env_db
else:
    DATABASE_URL = os.getenv("LOCAL_DATABASE_URL") or f"sqlite:///{BASE_DIR / 'local.db'}"   # empty = unset

ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
ANTHROPIC_MODEL = os.getenv("ANTHROPIC_MODEL", "claude-opus-5-5")
AI_PROVIDER = os.getenv("AI_PROVIDER", "claude" if ANTHROPIC_API_KEY else "standin")
AI_TIMEOUT_SECONDS = float(os.getenv("AI_TIMEOUT_SECONDS", "90"))
AI_RETRY_DELAY_SECONDS = float(os.getenv("AI_RETRY_DELAY_SECONDS", "2"))   # pause before the one retry

IS_PROD = bool(os.getenv("RENDER"))
SESSION_SECRET = os.getenv("SESSION_SECRET") or ""
if not SESSION_SECRET:
    if IS_PROD:
        # Never sign production cookies with a known key. A random one is safe; sessions just reset on restart.
        import logging
        import secrets as _secrets

        SESSION_SECRET = _secrets.token_urlsafe(48)
        logging.getLogger("config").warning("SESSION_SECRET not set: using a random per-process secret")
    else:
        SESSION_SECRET = "dev-only-secret-change-me"

TZ = ZoneInfo("America/Chicago")  # US Central, R-TAT-03 / R-PLAT-13

TAT_TARGET_HOURS = 48
DUE_SOON_HOURS = 8
HOLD_AGE_ALERT_HOURS = 48  # 2 business days
MAX_CODES = 25
MAX_UPLOAD_BYTES = 10 * 1024 * 1024
MIN_NURSE_NOTE_CHARS = 20

# The five testers (R-AUTH-01). Passwords come from env: PASSWORD_MO, PASSWORD_KIT, ...
USERS = [
    ("mo", "Mo"),
    ("kit", "Kit"),
    ("barak", "Barak"),
    ("osama", "Osama"),
    ("ds", "DS"),
]

# Optional automated-test account for the live smoke test (scripts/smoke.py). Created only when PASSWORD_E2E is set;
# hidden from the Manager view, dashboards across agencies and the login page.
TEST_USER = ("e2e", "E2E Test")
TEST_USER_KEYS = {"e2e"}


def user_password(key: str) -> str:
    return os.getenv(f"PASSWORD_{key.upper()}", "")


def all_users() -> list[tuple[str, str]]:
    return USERS + ([TEST_USER] if user_password(TEST_USER[0]) else [])
