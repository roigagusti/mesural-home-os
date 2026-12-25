"""Local panel login: credentials, sessions, CSRF, brute force, expiry and protection of private routes."""
import time
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from mesural import auth
from mesural.app import create_app
from mesural.config import Settings
from mesural.models import PanelSession
from conftest import TEST_PASSWORD, login_cookie

H = {"X-Requested-With": "mesural"}


def test_correct_credentials_create_session_cookie(client, settings):
    r = client.post("/api/login", json={"username": "owner", "password": TEST_PASSWORD}, headers=H)
    assert r.status_code == 204
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "secure" in cookie and "samesite=lax" in cookie and "max-age=2592000" in cookie
    # httpx does not return Secure cookies over plain http://testserver; set the issued value explicitly.
    value = r.cookies.get(settings.session_cookie_name) or r.headers["set-cookie"].split(";")[0].split("=", 1)[1]
    client.cookies.set(settings.session_cookie_name, value)
    assert client.get("/api/me").json()["authenticated"] is True


@pytest.mark.parametrize("body", [
    {"username": "owner", "password": "wrong-password-here"},
    {"username": "other", "password": TEST_PASSWORD},
    {"username": "owner"},
    {},
])
def test_wrong_credentials_are_rejected_with_generic_message(client, body):
    r = client.post("/api/login", json=body, headers=H)
    assert r.status_code in (401, 422)
    assert "set-cookie" not in r.headers
    assert client.get("/api/me").json()["authenticated"] is False


def test_login_requires_csrf_header(client):
    r = client.post("/api/login", json={"username": "owner", "password": TEST_PASSWORD})
    assert r.status_code == 403


def test_bruteforce_is_throttled(settings, db):
    app = create_app(settings, db)
    with TestClient(app) as c:
        for _ in range(5):
            assert c.post("/api/login", json={"username": "owner", "password": "bad-password-x"}, headers=H).status_code == 401
        r = c.post("/api/login", json={"username": "owner", "password": TEST_PASSWORD}, headers=H)
        assert r.status_code == 429  # even the right password is refused while throttled


def test_logout_invalidates_the_session_server_side(settings, db, client):
    cookie = login_cookie(settings, db)
    client.cookies.set(settings.session_cookie_name, cookie)
    assert client.get("/api/devices").status_code == 200
    assert client.post("/api/logout", headers=H).status_code == 204
    # The old cookie value still has a valid signature, but the session is revoked in SQLite.
    client.cookies.set(settings.session_cookie_name, cookie)
    assert client.get("/api/devices").status_code == 401


def test_logout_requires_csrf_header(settings, db, client):
    client.cookies.set(settings.session_cookie_name, login_cookie(settings, db))
    assert client.post("/api/logout").status_code == 403


def test_expired_session_is_rejected(settings, db, client):
    cookie = login_cookie(settings, db)
    with db.Session() as s:
        row = s.query(PanelSession).one()
        row.expires_at = datetime.utcnow() - timedelta(seconds=1)
        s.commit()
    client.cookies.set(settings.session_cookie_name, cookie)
    assert client.get("/api/devices").status_code == 401


def test_session_lifetime_is_thirty_days(settings, db):
    cookie = login_cookie(settings, db)
    payload = auth.unsign(cookie, settings.session_secret)
    assert 29 * 86400 < payload["exp"] - time.time() <= 30 * 86400 + 5


def test_tampered_or_foreign_cookie_is_rejected(settings, db, client):
    cookie = login_cookie(settings, db)
    client.cookies.set(settings.session_cookie_name, cookie + "x")
    assert client.get("/api/devices").status_code == 401
    forged = auth.sign({"p": "panel", "sid": "nope", "exp": time.time() + 600}, settings.session_secret)
    client.cookies.set(settings.session_cookie_name, forged)
    assert client.get("/api/devices").status_code == 401
    client.cookies.set(settings.session_cookie_name, auth.sign({"p": "panel", "sid": "x", "exp": time.time() + 600}, "other-secret-value-0000000000000000"))
    assert client.get("/api/devices").status_code == 401


@pytest.mark.parametrize("path", ["/api/devices", "/api/rooms", "/api/plan", "/api/snapshot", "/api/summary",
                                  "/api/conditions", "/api/history?device_ids=x&start=2026-01-01T00:00:00Z&end=2026-01-02T00:00:00Z"])
def test_private_api_requires_session(client, path):
    assert client.get(path).status_code == 401


def test_health_is_public_and_reports_only_status_and_version(client, settings, monkeypatch):
    monkeypatch.setattr(settings, "app_version", "a" * 40)
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "version": "a" * 40}


def test_health_injects_version_from_build_env(tmp_path, monkeypatch):
    from mesural.config import get_settings
    monkeypatch.setenv("MESURAL_APP_VERSION", "b" * 40)
    monkeypatch.setenv("MESURAL_DATABASE_PATH", str(tmp_path / "h.sqlite3"))
    get_settings.cache_clear()
    try:
        assert get_settings().app_version == "b" * 40
    finally:
        get_settings.cache_clear()


def test_production_refuses_to_start_without_required_secrets(monkeypatch, tmp_path):
    from mesural import server
    monkeypatch.setenv("MESURAL_PRODUCTION", "true")
    monkeypatch.setenv("MESURAL_DATABASE_PATH", str(tmp_path / "p.sqlite3"))
    monkeypatch.setenv("MESURAL_USERNAME", "")
    monkeypatch.setenv("MESURAL_PASSWORD", "")
    monkeypatch.setenv("MESURAL_SESSION_SECRET", "")
    from mesural.config import get_settings
    get_settings.cache_clear()
    with pytest.raises(RuntimeError, match="MESURAL_USERNAME"):
        server.application()
    get_settings.cache_clear()


def test_production_refuses_short_password(monkeypatch, tmp_path):
    from mesural import server
    from mesural.config import get_settings
    monkeypatch.setenv("MESURAL_PRODUCTION", "true")
    monkeypatch.setenv("MESURAL_DATABASE_PATH", str(tmp_path / "p.sqlite3"))
    monkeypatch.setenv("MESURAL_USERNAME", "owner")
    monkeypatch.setenv("MESURAL_PASSWORD", "short")
    monkeypatch.setenv("MESURAL_SESSION_SECRET", "s" * 40)
    monkeypatch.setenv("MESURAL_PUBLIC_BASE_URL", "https://mesural.example.com")
    get_settings.cache_clear()
    with pytest.raises(RuntimeError, match="12 characters"):
        server.application()
    get_settings.cache_clear()
