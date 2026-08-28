import json
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"

    groq_api_key: str = ""
    groq_model: str = "llama-3.3-70b-versatile"

    # Ollama (local, no API key needed)
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "llama3.2"           # used for chat / tool-use agent
    ollama_vision_model: str = "llava"       # used for screenshot analysis during training

    # Set to "gemini", "groq", or "ollama"
    ai_provider: str = "gemini"

    # When primary provider fails (Ollama down/OOM), try this next. Empty = no fallback.
    ai_fallback_provider: str = "groq"

    mcp_command: str = "npx"
    mcp_args: list[str] = ["-y", "chrome-devtools-mcp@latest"]
    # --autoConnect attaches to the user's already-running, signed Chrome instead of
    # launching a fresh one. Defaulted here (not just in .env) because .env is never
    # read in the packaged app — its CWD differs from where .env lives.
    mcp_extra_args: list[str] = ["--autoConnect"]

    max_agent_iterations: int = 30
    workflow_max_iterations: int = 15   # lower cap for saved workflow runs (fewer API calls)

    database_url: str = "sqlite+aiosqlite:///./webcontrol.db"

    host: str = "127.0.0.1"
    port: int = 8000

    bolofy_base_url: str = "https://api.bolofy.com"
    bolofy_username: str = ""
    bolofy_password: str = ""

    google_client_id: str = ""
    google_client_secret: str = ""
    # Multi-account Gmail storage: JSON list of {email, access_token, refresh_token, token_expiry}
    gmail_accounts: str = "[]"
    gmail_active_account: str = ""


settings = Settings()

# Settings changed via the /api/settings endpoint (e.g. an AI provider key pasted into
# the Settings page) are persisted here so they survive a backend restart. Path is
# relative to cwd, same convention as `database_url` above, so it lands next to
# webcontrol.db in both dev mode (backend/) and the packaged app (resources/mcp-runtime/).
PERSISTED_SETTINGS_PATH = Path("settings.json")

PERSISTABLE_FIELDS = (
    "gemini_model",
    "max_agent_iterations",
    "gemini_api_key",
    "ai_provider",
    "groq_model",
    "groq_api_key",
    "ollama_base_url",
    "ollama_model",
    "ollama_vision_model",
    "gmail_accounts",
    "gmail_active_account",
)


def _load_persisted_settings() -> None:
    if not PERSISTED_SETTINGS_PATH.exists():
        return
    try:
        data = json.loads(PERSISTED_SETTINGS_PATH.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return
    for key, value in data.items():
        if key in PERSISTABLE_FIELDS:
            setattr(settings, key, value)


def save_persisted_settings(patch: dict) -> None:
    data: dict = {}
    if PERSISTED_SETTINGS_PATH.exists():
        try:
            data = json.loads(PERSISTED_SETTINGS_PATH.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            data = {}
    data.update({k: v for k, v in patch.items() if k in PERSISTABLE_FIELDS and v is not None})
    PERSISTED_SETTINGS_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")


_load_persisted_settings()

