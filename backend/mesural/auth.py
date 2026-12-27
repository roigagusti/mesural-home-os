"""Local single-user authentication for the panel, plus signed session cookies backed by SQLite.

Credentials come only from MESURAL_USERNAME / MESURAL_PASSWORD. Sessions are random ids signed with
MESURAL_SESSION_SECRET (HMAC-SHA256) and stored in `panel_sessions`, so logout and expiry invalidate them server-side.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import Settings
from .models import PanelSession

SESSION_PURPOSE = "panel"


def _digest(value: str) -> bytes:
    return hashlib.sha256(value.encode("utf-8")).digest()


def credentials_ok(settings: Settings, username: str, password: str) -> bool:
    """Constant-time comparison of SHA-256 digests; both fields are always compared (no short circuit)."""
    if not settings.username or not settings.password:
        return False
    user_ok = hmac.compare_digest(_digest(username), _digest(settings.username))
    pass_ok = hmac.compare_digest(_digest(password), _digest(settings.password))
    return user_ok and pass_ok


def sign(payload: dict, secret: str) -> str:
    body = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode()).rstrip(b"=").decode()
    mac = hmac.new(secret.encode(), body.encode(), hashlib.sha256).hexdigest()
    return f"{body}.{mac}"


def unsign(value: str, secret: str) -> dict | None:
    try:
        body, mac = value.rsplit(".", 1)
    except ValueError:
        return None
    expected = hmac.new(secret.encode(), body.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(mac, expected):
        return None
    try:
        padded = body + "=" * (-len(body) % 4)
        return json.loads(base64.urlsafe_b64decode(padded))
    except ValueError:
        return None


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def create_session(s: Session, settings: Settings) -> str:
    sid = secrets.token_urlsafe(32)
    expires = _now() + timedelta(days=settings.session_days)
    s.add(PanelSession(sid=sid, created_at=_now(), expires_at=expires))
    s.commit()
    return sign({"p": SESSION_PURPOSE, "sid": sid, "exp": int(time.time()) + settings.session_days * 86400},
                settings.session_secret)


def valid_session(s: Session, settings: Settings, cookie: str | None) -> bool:
    if not cookie or not settings.session_secret:
        return False
    payload = unsign(cookie, settings.session_secret)
    if not payload or payload.get("p") != SESSION_PURPOSE or payload.get("exp", 0) < time.time():
        return False
    row = s.execute(select(PanelSession).where(PanelSession.sid == payload.get("sid", ""))).scalars().first()
    return row is not None and row.revoked_at is None and row.expires_at > _now()


def revoke_session(s: Session, settings: Settings, cookie: str | None) -> None:
    payload = unsign(cookie, settings.session_secret) if cookie and settings.session_secret else None
    if not payload:
        return
    row = s.execute(select(PanelSession).where(PanelSession.sid == payload.get("sid", ""))).scalars().first()
    if row and row.revoked_at is None:
        row.revoked_at = _now()
        s.commit()


class LoginThrottle:
    """Brute-force protection: failed attempts per client IP in a sliding window (in memory, one process)."""

    def __init__(self, max_failures: int = 5, window_seconds: int = 900) -> None:
        self.max_failures = max_failures
        self.window = window_seconds
        self._failures: dict[str, list[float]] = {}

    def _recent(self, ip: str) -> list[float]:
        now = time.monotonic()
        recent = [t for t in self._failures.get(ip, []) if now - t < self.window]
        self._failures[ip] = recent
        return recent

    def blocked(self, ip: str) -> bool:
        return len(self._recent(ip)) >= self.max_failures

    def failure(self, ip: str) -> None:
        self._recent(ip).append(time.monotonic())

    def success(self, ip: str) -> None:
        self._failures.pop(ip, None)
