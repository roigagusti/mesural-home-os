"""OAuth 2.1 authorization server: discovery, registration, PKCE, codes, token rotation, revocation."""
import base64
import hashlib
import secrets
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from mesural.app import create_app
from conftest import login_cookie

CLIENT_REDIRECT = "https://chatgpt.com/connector_platform_oauth_redirect"
RESOURCE = "https://mesural.example.com/mcp"
H = {"X-Requested-With": "mesural"}


def pkce():
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


@pytest.fixture
def oauth(settings, db):
    app = create_app(settings, db)
    with TestClient(app) as c:
        yield c


def register(c, redirect=CLIENT_REDIRECT):
    r = c.post("/oauth/register", json={"client_name": "test", "redirect_uris": [redirect],
                                        "token_endpoint_auth_method": "none"})
    assert r.status_code == 201, r.text
    return r.json()["client_id"]


def authorize_params(client_id, challenge, redirect=CLIENT_REDIRECT, **extra):
    p = {"response_type": "code", "client_id": client_id, "redirect_uri": redirect, "code_challenge": challenge,
         "code_challenge_method": "S256", "state": "st-123", "resource": RESOURCE, "scope": "read:mesural"}
    p.update(extra)
    return p


def get_code(c, settings, db, params):
    c.cookies.set(settings.session_cookie_name, login_cookie(settings, db))
    r = c.get("/oauth/authorize", params=params, follow_redirects=False)
    assert r.status_code == 302, r.text
    q = parse_qs(urlsplit(r.headers["location"]).query)
    assert q["state"] == ["st-123"] and q["iss"] == ["https://mesural.example.com"]
    return q["code"][0]


def exchange(c, client_id, code, verifier, redirect=CLIENT_REDIRECT):
    return c.post("/oauth/token", data={"grant_type": "authorization_code", "client_id": client_id, "code": code,
                                        "redirect_uri": redirect, "code_verifier": verifier, "resource": RESOURCE})


# ---- discovery -----------------------------------------------------------------

def test_discovery_metadata_advertises_pkce_s256_and_endpoints(oauth):
    m = oauth.get("/.well-known/oauth-authorization-server").json()
    assert m["issuer"] == "https://mesural.example.com"
    assert m["code_challenge_methods_supported"] == ["S256"]
    assert m["authorization_endpoint"].endswith("/oauth/authorize")
    assert m["token_endpoint"].endswith("/oauth/token")
    assert m["registration_endpoint"].endswith("/oauth/register")
    assert m["revocation_endpoint"].endswith("/oauth/revoke")
    assert m["scopes_supported"] == ["read:mesural"]
    assert m["authorization_response_iss_parameter_supported"] is True


def test_protected_resource_metadata_points_to_the_authorization_server(oauth):
    for path in ("/.well-known/oauth-protected-resource", "/.well-known/oauth-protected-resource/mcp"):
        m = oauth.get(path).json()
        assert m["resource"] == RESOURCE
        assert m["authorization_servers"] == ["https://mesural.example.com"]


# ---- registration and redirect URIs ---------------------------------------------

@pytest.mark.parametrize("uri", [
    "https://evil.example/callback",           # host not allow-listed
    "http://chatgpt.com/callback",             # plain http to a remote host
    "https://chatgpt.com.evil.example/cb",     # look-alike host
    "https://user:pw@chatgpt.com/cb",          # userinfo
    "https://chatgpt.com/cb#fragment",         # fragment
    "javascript:alert(1)",
])
def test_registration_rejects_unsafe_redirect_uris(oauth, uri):
    r = oauth.post("/oauth/register", json={"redirect_uris": [uri]})
    assert r.status_code == 400
    assert r.json()["error"] == "invalid_redirect_uri"


def test_registration_allows_loopback_http_for_local_clients(oauth):
    assert oauth.post("/oauth/register", json={"redirect_uris": ["http://127.0.0.1:9999/cb"]}).status_code == 201


def test_registration_refuses_confidential_clients(oauth):
    r = oauth.post("/oauth/register", json={"redirect_uris": [CLIENT_REDIRECT], "token_endpoint_auth_method": "client_secret_post"})
    assert r.status_code == 400


def test_authorize_with_unregistered_redirect_shows_error_page_not_redirect(oauth, settings, db):
    cid = register(oauth)
    _, ch = pkce()
    oauth.cookies.set(settings.session_cookie_name, login_cookie(settings, db))
    r = oauth.get("/oauth/authorize", params=authorize_params(cid, ch, redirect="https://evil.example/cb"),
                  follow_redirects=False)
    assert r.status_code == 400
    assert "location" not in r.headers


def test_authorize_with_unknown_client_is_not_redirected(oauth):
    _, ch = pkce()
    r = oauth.get("/oauth/authorize", params=authorize_params("nope", ch), follow_redirects=False)
    assert r.status_code == 400 and "location" not in r.headers


# ---- authorization request validation (errors go back to the validated redirect) ------

def test_pkce_is_mandatory_and_plain_is_refused(oauth, settings, db):
    cid = register(oauth)
    _, ch = pkce()
    oauth.cookies.set(settings.session_cookie_name, login_cookie(settings, db))
    for extra in ({"code_challenge_method": "plain"}, {"code_challenge": ""}):
        r = oauth.get("/oauth/authorize", params=authorize_params(cid, ch, **extra), follow_redirects=False)
        assert r.status_code == 302 and "error=invalid_request" in r.headers["location"]


def test_wrong_resource_is_refused(oauth, settings, db):
    cid = register(oauth)
    _, ch = pkce()
    oauth.cookies.set(settings.session_cookie_name, login_cookie(settings, db))
    r = oauth.get("/oauth/authorize", params=authorize_params(cid, ch, resource="https://other.example/mcp"),
                  follow_redirects=False)
    assert "error=invalid_target" in r.headers["location"]


def test_write_scope_is_refused(oauth, settings, db):
    cid = register(oauth)
    _, ch = pkce()
    oauth.cookies.set(settings.session_cookie_name, login_cookie(settings, db))
    r = oauth.get("/oauth/authorize", params=authorize_params(cid, ch, scope="read:mesural write:everything"),
                  follow_redirects=False)
    assert "error=invalid_scope" in r.headers["location"]


def test_unauthenticated_authorize_goes_to_login_with_next(oauth):
    cid = register(oauth)
    _, ch = pkce()
    r = oauth.get("/oauth/authorize", params=authorize_params(cid, ch), follow_redirects=False)
    assert r.status_code == 302
    assert r.headers["location"].startswith("/login?next=")
    assert "code=" not in r.headers["location"]


# ---- code exchange: PKCE, single use, expiry -------------------------------------

def test_full_flow_issues_bearer_and_refresh_tokens(oauth, settings, db):
    cid = register(oauth)
    verifier, ch = pkce()
    code = get_code(oauth, settings, db, authorize_params(cid, ch))
    r = exchange(oauth, cid, code, verifier)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["token_type"] == "Bearer" and body["scope"] == "read:mesural"
    assert body["access_token"] and body["refresh_token"] and body["expires_in"] == 3600
    assert r.headers["cache-control"] == "no-store"


def test_wrong_pkce_verifier_is_rejected(oauth, settings, db):
    cid = register(oauth)
    _, ch = pkce()
    code = get_code(oauth, settings, db, authorize_params(cid, ch))
    r = exchange(oauth, cid, code, pkce()[0])
    assert r.status_code == 400 and r.json()["error"] == "invalid_grant"


def test_authorization_code_is_single_use(oauth, settings, db):
    cid = register(oauth)
    verifier, ch = pkce()
    code = get_code(oauth, settings, db, authorize_params(cid, ch))
    assert exchange(oauth, cid, code, verifier).status_code == 200
    replay = exchange(oauth, cid, code, verifier)
    assert replay.status_code == 400 and replay.json()["error"] == "invalid_grant"


def test_replayed_code_revokes_tokens_issued_from_it(oauth, settings, db):
    cid = register(oauth)
    verifier, ch = pkce()
    code = get_code(oauth, settings, db, authorize_params(cid, ch))
    access = exchange(oauth, cid, code, verifier).json()["access_token"]
    exchange(oauth, cid, code, verifier)  # replay
    from mesural.oauth import validate_access_token, OAuthError
    with db.Session() as s:
        with pytest.raises(OAuthError):
            validate_access_token(s, access, RESOURCE)


def test_code_bound_to_client_and_redirect_uri(oauth, settings, db):
    cid = register(oauth)
    other = register(oauth, redirect="https://claude.ai/api/mcp/auth_callback")
    verifier, ch = pkce()
    code = get_code(oauth, settings, db, authorize_params(cid, ch))
    assert exchange(oauth, other, code, verifier, redirect="https://claude.ai/api/mcp/auth_callback").status_code == 400
    code2 = get_code(oauth, settings, db, authorize_params(cid, ch))
    assert exchange(oauth, cid, code2, verifier, redirect="https://claude.ai/api/mcp/auth_callback").status_code == 400


def test_expired_code_is_rejected(settings, db):
    expired = settings.model_copy(update={"oauth_code_seconds": -1})
    with TestClient(create_app(expired, db)) as c:
        cid = register(c)
        verifier, ch = pkce()
        code = get_code(c, expired, db, authorize_params(cid, ch))
        r = exchange(c, cid, code, verifier)
        assert r.status_code == 400 and "expired" in r.json()["error_description"]


# ---- refresh rotation and revocation --------------------------------------------

def test_refresh_token_rotates_and_reuse_revokes_the_family(oauth, settings, db):
    cid = register(oauth)
    verifier, ch = pkce()
    code = get_code(oauth, settings, db, authorize_params(cid, ch))
    first = exchange(oauth, cid, code, verifier).json()
    rotated = oauth.post("/oauth/token", data={"grant_type": "refresh_token", "client_id": cid,
                                               "refresh_token": first["refresh_token"]})
    assert rotated.status_code == 200
    second = rotated.json()
    assert second["refresh_token"] != first["refresh_token"]
    reuse = oauth.post("/oauth/token", data={"grant_type": "refresh_token", "client_id": cid,
                                             "refresh_token": first["refresh_token"]})
    assert reuse.status_code == 400 and reuse.json()["error"] == "invalid_grant"
    # The family is compromised: the newest refresh token no longer works either.
    after = oauth.post("/oauth/token", data={"grant_type": "refresh_token", "client_id": cid,
                                             "refresh_token": second["refresh_token"]})
    assert after.status_code == 400


def test_revocation_invalidates_access_and_refresh(oauth, settings, db):
    cid = register(oauth)
    verifier, ch = pkce()
    code = get_code(oauth, settings, db, authorize_params(cid, ch))
    tokens = exchange(oauth, cid, code, verifier).json()
    assert oauth.post("/oauth/revoke", data={"token": tokens["refresh_token"]}).status_code == 200
    r = oauth.post("/oauth/token", data={"grant_type": "refresh_token", "client_id": cid,
                                         "refresh_token": tokens["refresh_token"]})
    assert r.status_code == 400
    from mesural.oauth import validate_access_token, OAuthError
    with db.Session() as s:
        with pytest.raises(OAuthError):
            validate_access_token(s, tokens["access_token"], RESOURCE)


def test_unknown_grant_type_is_rejected(oauth):
    r = oauth.post("/oauth/token", data={"grant_type": "client_credentials"})
    assert r.json()["error"] == "unsupported_grant_type"


def test_expired_refresh_token_is_rejected(settings, db):
    short = settings.model_copy(update={"oauth_refresh_token_days": -1})
    with TestClient(create_app(short, db)) as c:
        cid = register(c)
        verifier, ch = pkce()
        code = get_code(c, short, db, authorize_params(cid, ch))
        tokens = exchange(c, cid, code, verifier).json()
        r = c.post("/oauth/token", data={"grant_type": "refresh_token", "client_id": cid,
                                         "refresh_token": tokens["refresh_token"]})
        assert r.status_code == 400 and "expired" in r.json()["error_description"]


def test_stored_secrets_are_hashes_not_plaintext(oauth, settings, db):
    cid = register(oauth)
    verifier, ch = pkce()
    code = get_code(oauth, settings, db, authorize_params(cid, ch))
    tokens = exchange(oauth, cid, code, verifier).json()
    from mesural.models import OAuthCode, OAuthToken
    with db.Session() as s:
        stored = {t.token_hash for t in s.query(OAuthToken).all()}
        assert tokens["access_token"] not in stored and tokens["refresh_token"] not in stored
        assert all(len(h) == 64 for h in stored)
        assert code not in {c.code_hash for c in s.query(OAuthCode).all()}
