"""ASGI entrypoint: runs Alembic migrations (controlled, idempotent) then builds the app."""
from __future__ import annotations

import logging
from pathlib import Path

from alembic import command
from alembic.config import Config

from .app import create_app
from .config import get_settings
from .db import Database

log = logging.getLogger("mesural")


def run_migrations(database_path: str, target: str = "head") -> None:
    root = Path(__file__).resolve().parent.parent
    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "migrations"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{database_path}")
    command.upgrade(cfg, target)
    log.info("database migrated to head")


def _start_demo_feed(db: Database) -> None:
    """Demo only: keeps simulated readings flowing once a minute (daemon thread)."""
    import threading
    import time

    from .demo import append_live

    def loop() -> None:
        while True:
            try:
                append_live(db)
            except Exception:  # noqa: BLE001 - demo feed must never crash the server
                log.exception("demo feed failed")
            time.sleep(60)

    threading.Thread(target=loop, name="demo-feed", daemon=True).start()


def application() -> object:
    """ASGI factory: `uvicorn mesural.server:application --factory`."""
    settings = get_settings()
    if settings.production:
        # Required secrets: MESURAL_USERNAME, MESURAL_PASSWORD, MESURAL_SESSION_SECRET (GitHub Environment `production`).
        required = {"MESURAL_USERNAME": settings.username, "MESURAL_PASSWORD": settings.password,
                    "MESURAL_SESSION_SECRET": settings.session_secret, "MESURAL_PUBLIC_BASE_URL": settings.public_base_url}
        missing = [name for name, value in required.items() if not value]
        if missing:
            raise RuntimeError("Missing required production settings: " + ", ".join(missing))
        if not settings.public_base_url.startswith("https://"):
            raise RuntimeError("MESURAL_PUBLIC_BASE_URL must use HTTPS in production")
        if len(settings.session_secret) < 32:
            raise RuntimeError("MESURAL_SESSION_SECRET must have at least 32 characters")
        if len(settings.password) < 12:
            raise RuntimeError("MESURAL_PASSWORD must have at least 12 characters")
    if settings.production and settings.allow_demo:
        raise RuntimeError("MESURAL_ALLOW_DEMO must be false in production")
    if settings.production and settings.dev_auth_bypass:
        raise RuntimeError("MESURAL_DEV_AUTH_BYPASS must be false in production")
    if settings.demo_mode:
        # Demo: explicit opt-in, development only, always its own file.
        from .demo import assert_demo_allowed
        assert_demo_allowed(settings)
        run_migrations(settings.demo_database_path)
        demo_db = Database(settings.demo_database_path, "demo")
        # Regenerate up to "now" on each start so the live views have fresh, deterministic data.
        from datetime import UTC, datetime
        from .demo import generate
        generate(demo_db, end=datetime.now(UTC).replace(tzinfo=None))
        _start_demo_feed(demo_db)
        return create_app(settings, demo_db)
    run_migrations(settings.database_path)
    return create_app(settings, Database(settings.database_path, "production"))

