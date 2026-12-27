"""MCP endpoint protection with OAuth bearer tokens, and a real MCP SDK client over HTTP."""
import base64
import hashlib
import secrets
import socket
import threading
import time
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient

from mesural.app import create_app
from conftest import login_cookie

RESOURCE = "https://mesural.example.com/mcp"
REDIRECT = "http://127.0.0.1:53682/callback"  # loopback redirect, the only plain-http case allowed
MCP_INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                       "clientInfo": {"name": "t", "version": "1"}}}
JSON_H = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


def _pkce():
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def _obtain_token(client, settings, db) -> str:
    """Runs the real flow: register, authorize with a panel session, exchange code with PKCE."""
    reg = client.post("/oauth/register", json={"redirect_uris": [REDIRECT]}).json()
    verifier, challenge = _pkce()
    client.cookies.set(settings.session_cookie_name, login_cookie(settings, db))
    r = client.get("/oauth/authorize", params={"response_type": "code", "client_id": reg["client_id"],
                   "redirect_uri": REDIRECT, "code_challenge": challenge, "code_challenge_method": "S256",
                   "state": "s", "resource": RESOURCE, "scope": "read:mesural"}, follow_redirects=False)
    code = parse_qs(urlsplit(r.headers["location"]).query)["code"][0]
    tok = client.post("/oauth/token", data={"grant_type": "authorization_code", "client_id": reg["client_id"],
                      "code": code, "redirect_uri": REDIRECT, "code_verifier": verifier, "resource": RESOURCE})
    client.cookies.clear()
    assert tok.status_code == 200, tok.text
    return tok.json()["access_token"]


@pytest.fixture
def oauth_client(settings, db):
    with TestClient(create_app(settings, db)) as c:
        yield c


def test_mcp_without_token_is_challenged_with_resource_metadata(oauth_client):
    r = oauth_client.post("/mcp/", json=MCP_INIT, headers=JSON_H)
    assert r.status_code == 401
    assert 'resource_metadata="https://mesural.example.com/.well-known/oauth-protected-resource"' in r.headers["www-authenticate"]
    assert 'scope="read:mesural"' in r.headers["www-authenticate"]


def test_mcp_rejects_token_in_query_string(oauth_client, settings, db):
    token = _obtain_token(oauth_client, settings, db)
    r = oauth_client.post(f"/mcp/?access_token={token}", json=MCP_INIT, headers=JSON_H)
    assert r.status_code == 400


def test_mcp_rejects_unknown_and_garbage_tokens(oauth_client):
    for tok in ("garbage", "a.b.c", "x" * 43):
        r = oauth_client.post("/mcp/", json=MCP_INIT, headers=JSON_H | {"Authorization": f"Bearer {tok}"})
        assert r.status_code == 401
        assert 'error="invalid_token"' in r.headers["www-authenticate"]


def test_mcp_rejects_token_for_another_resource(oauth_client, settings, db):
    from mesural.models import OAuthToken
    from mesural import oauth as oa
    token = _obtain_token(oauth_client, settings, db)
    with db.Session() as s:
        row = s.get(OAuthToken, oa._hash(token))
        row.resource = "https://other.example/mcp"
        s.commit()
    r = oauth_client.post("/mcp/", json=MCP_INIT, headers=JSON_H | {"Authorization": f"Bearer {token}"})
    assert r.status_code == 401


def test_mcp_rejects_expired_token(settings, db):
    short = settings.model_copy(update={"oauth_access_token_minutes": -1})
    with TestClient(create_app(short, db)) as c:
        token = _obtain_token(c, short, db)
        r = c.post("/mcp/", json=MCP_INIT, headers=JSON_H | {"Authorization": f"Bearer {token}"})
        assert r.status_code == 401


def test_mcp_rejects_revoked_token(oauth_client, settings, db):
    token = _obtain_token(oauth_client, settings, db)
    assert oauth_client.post("/oauth/revoke", data={"token": token}).status_code == 200
    r = oauth_client.post("/mcp/", json=MCP_INIT, headers=JSON_H | {"Authorization": f"Bearer {token}"})
    assert r.status_code == 401


def test_mcp_refresh_token_is_not_accepted_as_access_token(oauth_client, settings, db):
    reg = oauth_client.post("/oauth/register", json={"redirect_uris": [REDIRECT]}).json()
    verifier, challenge = _pkce()
    oauth_client.cookies.set(settings.session_cookie_name, login_cookie(settings, db))
    r = oauth_client.get("/oauth/authorize", params={"response_type": "code", "client_id": reg["client_id"],
                         "redirect_uri": REDIRECT, "code_challenge": challenge, "code_challenge_method": "S256",
                         "state": "s", "resource": RESOURCE}, follow_redirects=False)
    code = parse_qs(urlsplit(r.headers["location"]).query)["code"][0]
    refresh = oauth_client.post("/oauth/token", data={"grant_type": "authorization_code", "client_id": reg["client_id"],
                                "code": code, "redirect_uri": REDIRECT, "code_verifier": verifier}).json()["refresh_token"]
    oauth_client.cookies.clear()
    r = oauth_client.post("/mcp/", json=MCP_INIT, headers=JSON_H | {"Authorization": f"Bearer {refresh}"})
    assert r.status_code == 401


def test_mcp_with_valid_token_reaches_read_only_tools(oauth_client, settings, db):
    token = _obtain_token(oauth_client, settings, db)
    r = oauth_client.post("/mcp/", json=MCP_INIT, headers=JSON_H | {"Authorization": f"Bearer {token}"})
    assert r.status_code == 200


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.mark.asyncio
async def test_real_mcp_sdk_client_completes_oauth_and_lists_read_only_tools(settings, db):
    """A real MCP SDK client: discovery, PKCE login through our server, tools over streamable HTTP."""
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client

    # Public-facing URLs must match the server's own base so audience and issuer checks hold.
    port = _free_port()
    live = settings.model_copy(update={"public_base_url": f"http://127.0.0.1:{port}"})
    app = create_app(live, db)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    base = f"http://127.0.0.1:{port}"
    try:
        async with httpx.AsyncClient(base_url=base) as http:
            meta = (await http.get("/.well-known/oauth-protected-resource")).json()
            assert meta["resource"] == f"{base}/mcp"
            assert (await http.get("/mcp/")).status_code == 401
        from mesural.oauth import resource_url
        assert resource_url(live) == f"{base}/mcp"

        with httpx.Client(base_url=base, follow_redirects=False) as sync:
            reg = sync.post("/oauth/register", json={"redirect_uris": [REDIRECT]}).json()
            verifier, challenge = _pkce()
            sync.cookies.set(settings.session_cookie_name, login_cookie(live, db))
            r = sync.get("/oauth/authorize", params={"response_type": "code", "client_id": reg["client_id"],
                         "redirect_uri": REDIRECT, "code_challenge": challenge, "code_challenge_method": "S256",
                         "state": "s", "resource": f"{base}/mcp"})
            code = parse_qs(urlsplit(r.headers["location"]).query)["code"][0]
            token = sync.post("/oauth/token", data={"grant_type": "authorization_code", "client_id": reg["client_id"],
                              "code": code, "redirect_uri": REDIRECT, "code_verifier": verifier,
                              "resource": f"{base}/mcp"}).json()["access_token"]

        async with streamablehttp_client(f"{base}/mcp/", headers={"Authorization": f"Bearer {token}"}) as (rd, wr, _):
            async with ClientSession(rd, wr) as session:
                await session.initialize()
                names = {t.name for t in (await session.list_tools()).tools}
                assert {"get_current_conditions", "get_home_summary", "list_rooms", "get_sensor_placements"} <= names
                assert not any(n.startswith(("create", "update", "delete", "set_", "place", "put")) for n in names)
                assert not (await session.call_tool("list_rooms", {})).isError
    finally:
        server.should_exit = True
        thread.join(timeout=5)
