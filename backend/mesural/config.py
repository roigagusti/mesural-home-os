from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="MESURAL_", extra="ignore")

    database_path: str = "/data/mesural.sqlite3"
    demo_database_path: str = "/data/mesural-demo.sqlite3"
    demo_mode: bool = False          # serves the demo database; requires allow_demo and production=false
    allow_demo: bool = False         # hard guard: must be set explicitly for demo DB
    production: bool = True

    ingest_max_body_bytes: int = 4096
    ingest_rate_per_minute: int = 6  # per device

    # Local single-user authentication. Secrets come only from the environment (GitHub Environment `production`).
    username: str = ""               # MESURAL_USERNAME
    password: str = ""               # MESURAL_PASSWORD
    session_secret: str = ""         # MESURAL_SESSION_SECRET (>= 32 chars in production)
    session_days: int = 30
    session_cookie_name: str = "mesural_session"
    public_base_url: str = ""
    # OAuth 2.1 authorization server for MCP clients (ChatGPT, Claude). Tokens are opaque and stored hashed.
    oauth_access_token_minutes: int = 60
    oauth_refresh_token_days: int = 30
    oauth_code_seconds: int = 60
    oauth_allowed_redirect_hosts: str = "chatgpt.com,claude.ai,claude.com,localhost,127.0.0.1"
    # Packaged firmware releases (manifest.json + .bin). Empty = the default directory inside the package.
    firmware_dir: str = ""           # packaged releases (manifest.json); default: the image's own folder
    firmware_store_dir: str = ""     # persistent copy of released images; default: next to the database
    dev_auth_bypass: bool = False    # local development only, refused in production

    timezone: str = "Europe/Madrid"
    home_name: str = "Habitatge"
    app_version: str = "dev"


@lru_cache
def get_settings() -> Settings:
    return Settings()
