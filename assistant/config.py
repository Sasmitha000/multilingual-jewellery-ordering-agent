"""Runtime settings, read from environment variables / .env (never hardcode secrets)."""
import os
from dataclasses import dataclass

from dotenv import load_dotenv

from . import netfix  # noqa: F401  (IPv4-only DNS; see netfix.py)

load_dotenv()  # must run before Settings is built so .env values are seen

DEFAULT_MODELS = {"gemini": "gemini-3.1-flash-lite", "anthropic": "claude-haiku-5-5"}
_provider = os.environ.get("ASSISTANT_PROVIDER", "gemini").strip().lower()


@dataclass(frozen=True)
class Settings:
    provider: str = _provider
    model: str = os.environ.get("ASSISTANT_MODEL") or DEFAULT_MODELS.get(_provider, "")
    max_tokens: int = int(os.environ.get("ASSISTANT_MAX_TOKENS", "800"))
    max_tool_rounds: int = 6
    catalog_path: str = os.environ.get("CATALOG_PATH", "data/catalog.json")


settings = Settings()
