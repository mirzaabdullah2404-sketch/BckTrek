import os
from pathlib import Path

from dotenv import load_dotenv

_env_path = Path(__file__).resolve().parent.parent / ".env"
if _env_path.exists():
    load_dotenv(_env_path, override=False)

# Provide safe defaults for unit tests when .env is absent
os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault(
    "DATABASE_URL",
    "postgresql+psycopg://app_user:test@localhost:5432/membership_saas",
)
os.environ.setdefault("JWT_SECRET", "test-jwt-secret-minimum-32-characters-long")
os.environ.setdefault("AUTOMATION_SECRET", "test-automation-secret-32-characters")

import pytest

from app.core.config import get_settings
from app.core.database import reset_db_state


@pytest.fixture(autouse=True)
def _clear_caches():
    get_settings.cache_clear()
    reset_db_state()
    yield
    get_settings.cache_clear()
    reset_db_state()
