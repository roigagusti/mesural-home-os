"""OAuth 2.1 authorization server for the MCP endpoint (single owner, read-only scope).

Implements what ChatGPT and Claude require from a remote MCP server (see docs/mcp.md):
- Authorization code flow with PKCE S256 only, exact redirect-URI matching, RFC 9207 `iss` in the response.
- Discovery: RFC 8414 (/.well-known/oauth-authorization-server) and RFC 9728 (protected resource metadata).
- Dynamic client registration (RFC 7591) for public clients (`token_endpoint_auth_method: none`).
- Resource indicators (RFC 8707): `resource` must be the MCP resource and is copied into the token audience.
- Single-use authorization codes (60 s); reuse revokes every token issued from that code.
- Opaque access tokens (60 min) and rotating refresh tokens (30 days); reuse of a rotated refresh token
  revokes its whole family. Revocation endpoint (RFC 7009). All tokens and codes are stored as SHA-256 hashes.

Only the random-token generation and the PKCE check are done here; no protocol state is kept outside SQLite.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from .config import Settings
from .models import OAuthClient, OAuthCode, OAuthToken

SCOPE = "read:mesural"
_VERIFIER_RE = re.compile(r"^[A-Za-z0-9._~-]{43,128}$")


class OAuthError(Exception):
    def __init__(self, error: str, description: str = "", status: int = 400) -> None:
        super().__init__(error)
        self.error = error
        self.description = description
        self.status = status


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def resource_url(settings: Settings) -> str:
    return f"{settings.public_base_url.rstrip('/')}/mcp"


def _base(settings: Settings) -> str:
    return settings.public_base_url.rstrip("/")


def authorization_server_metadata(settings: Settings) -> dict:
    b = _base(settings)
    return {
        "issuer": b,
        "authorization_endpoint": f"{b}/oauth/authorize",
        "token_endpoint": f"{b}/oauth/token",
        "registration_endpoint": f"{b}/oauth/register",
        "revocation_endpoint": f"{b}/oauth/revoke",
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "code_challenge_methods_supported": ["S256"],
        "token_endpoint_auth_methods_supported": ["none"],
        "revocation_endpoint_auth_methods_supported": ["none"],
        "scopes_supported": [SCOPE],
        "authorization_response_iss_parameter_supported": True,
        "client_id_metadata_document_supported": False,
    }


def protected_resource_metadata(settings: Settings) -> dict:
    return {
        "resource": resource_url(settings),
        "authorization_servers": [_base(settings)],
        "scopes_supported": [SCOPE],
        "bearer_methods_supported": ["header"],
    }


def redirect_uri_allowed(uri: str, settings: Settings) -> bool:
    """Only https to the allow-listed client hosts; plain http only for loopback (local clients)."""
    try:
        parts = urlsplit(uri)
    except ValueError:
        return False
    if parts.fragment or parts.username or parts.password or not parts.hostname:
        return False
    hosts = {h.strip().lower() for h in settings.oauth_allowed_redirect_hosts.split(",") if h.strip()}
    host = parts.hostname.lower()
    if host not in hosts:
        return False
    if parts.scheme == "https":
        return True
    return parts.scheme == "http" and host in {"localhost", "127.0.0.1"}


def register_client(s: Session, settings: Settings, body: dict) -> dict:
    uris = body.get("redirect_uris")
    if not isinstance(uris, list) or not 1 <= len(uris) <= 5 or not all(isinstance(u, str) for u in uris):
        raise OAuthError("invalid_redirect_uri", "redirect_uris must be a list of 1 to 5 URIs")
    if not all(redirect_uri_allowed(u, settings) for u in uris):
        raise OAuthError("invalid_redirect_uri", "redirect URI host or scheme is not allowed")
    method = body.get("token_endpoint_auth_method", "none")
    if method != "none":
        raise OAuthError("invalid_client_metadata", "only public clients (token_endpoint_auth_method none) are supported")
    name = str(body.get("client_name") or "MCP client")[:200]
    client_id = secrets.token_urlsafe(24)
    s.add(OAuthClient(client_id=client_id, client_name=name, redirect_uris=list(uris), created_at=_now()))
    s.commit()
    return {"client_id": client_id, "client_name": name, "redirect_uris": list(uris),
            "token_endpoint_auth_method": "none", "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"]}


def validate_authorize(s: Session, settings: Settings, p: dict) -> OAuthClient:
    """Checks every authorization request parameter. Raises OAuthError; the caller must NOT redirect on
    client/redirect errors (the redirect URI cannot be trusted)."""
    client = s.get(OAuthClient, p.get("client_id", ""))
    if client is None:
        raise OAuthError("invalid_client", "unknown client", 400)
    if p.get("redirect_uri") not in (client.redirect_uris or []):
        raise OAuthError("invalid_redirect_uri", "redirect URI is not registered for this client", 400)
    if p.get("response_type") != "code":
        raise OAuthError("unsupported_response_type", "response_type must be code")
    if p.get("code_challenge_method") != "S256" or not p.get("code_challenge"):
        raise OAuthError("invalid_request", "PKCE with code_challenge_method S256 is required")
    if not re.fullmatch(r"[A-Za-z0-9_-]{43}", p["code_challenge"]):
        raise OAuthError("invalid_request", "malformed code_challenge")
    if p.get("resource") not in (None, "", resource_url(settings)):
        raise OAuthError("invalid_target", "resource must be the MCP endpoint")
    scope = p.get("scope") or SCOPE
    if set(scope.split()) - {SCOPE}:
        raise OAuthError("invalid_scope", "only read:mesural is available")
    return client


def issue_code(s: Session, settings: Settings, p: dict) -> str:
    code = secrets.token_urlsafe(32)
    s.add(OAuthCode(code_hash=_hash(code), client_id=p["client_id"], redirect_uri=p["redirect_uri"],
                    code_challenge=p["code_challenge"], scope=SCOPE, resource=resource_url(settings),
                    family_id=secrets.token_urlsafe(16),
                    expires_at=_now() + timedelta(seconds=settings.oauth_code_seconds)))
    s.commit()
    return code


def _pkce_ok(verifier: str, challenge: str) -> bool:
    if not _VERIFIER_RE.fullmatch(verifier or ""):
        return False
    computed = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return hmac.compare_digest(computed, challenge)


def _issue_pair(s: Session, settings: Settings, client_id: str, family: str, resource: str) -> dict:
    now = _now()
    access = secrets.token_urlsafe(32)
    refresh = secrets.token_urlsafe(32)
    s.add(OAuthToken(token_hash=_hash(access), kind="access", client_id=client_id, scope=SCOPE, resource=resource,
                     family_id=family, created_at=now,
                     expires_at=now + timedelta(minutes=settings.oauth_access_token_minutes)))
    s.add(OAuthToken(token_hash=_hash(refresh), kind="refresh", client_id=client_id, scope=SCOPE, resource=resource,
                     family_id=family, created_at=now,
                     expires_at=now + timedelta(days=settings.oauth_refresh_token_days)))
    s.commit()
    return {"access_token": access, "token_type": "Bearer", "expires_in": settings.oauth_access_token_minutes * 60,
            "refresh_token": refresh, "scope": SCOPE}


def _revoke_family(s: Session, family: str) -> None:
    now = _now()
    s.execute(update(OAuthToken).where(OAuthToken.family_id == family, OAuthToken.revoked_at.is_(None))
              .values(revoked_at=now))
    s.commit()


def exchange_code(s: Session, settings: Settings, form: dict) -> dict:
    code = form.get("code", "")
    row = s.execute(select(OAuthCode).where(OAuthCode.code_hash == _hash(code))).scalars().first() if code else None
    if row is None:
        raise OAuthError("invalid_grant", "unknown authorization code")
    if row.used_at is not None:
        # Replay: a code may be used once. Revoke everything issued from it.
        _revoke_family(s, row.family_id)
        raise OAuthError("invalid_grant", "authorization code already used")
    if row.expires_at < _now():
        raise OAuthError("invalid_grant", "authorization code expired")
    if form.get("client_id") != row.client_id or form.get("redirect_uri") != row.redirect_uri:
        raise OAuthError("invalid_grant", "client or redirect URI does not match the code")
    if form.get("resource") not in (None, "", row.resource):
        raise OAuthError("invalid_target", "resource does not match")
    if not _pkce_ok(form.get("code_verifier", ""), row.code_challenge):
        raise OAuthError("invalid_grant", "PKCE verification failed")
    # Atomic single use: only the request that flips used_at from NULL wins.
    res = s.execute(update(OAuthCode).where(OAuthCode.code_hash == row.code_hash, OAuthCode.used_at.is_(None))
                    .values(used_at=_now()))
    s.commit()
    if res.rowcount != 1:
        _revoke_family(s, row.family_id)
        raise OAuthError("invalid_grant", "authorization code already used")
    return _issue_pair(s, settings, row.client_id, row.family_id, row.resource)


def refresh_tokens(s: Session, settings: Settings, form: dict) -> dict:
    token = form.get("refresh_token", "")
    row = s.execute(select(OAuthToken).where(OAuthToken.token_hash == _hash(token), OAuthToken.kind == "refresh")
                    ).scalars().first() if token else None
    if row is None or row.revoked_at is not None:
        raise OAuthError("invalid_grant", "invalid refresh token")
    if form.get("client_id") not in (None, "", row.client_id):
        raise OAuthError("invalid_grant", "refresh token belongs to another client")
    if row.used_at is not None:
        # A rotated refresh token was presented again: treat the family as compromised.
        _revoke_family(s, row.family_id)
        raise OAuthError("invalid_grant", "refresh token reuse detected")
    if row.expires_at < _now():
        raise OAuthError("invalid_grant", "refresh token expired")
    res = s.execute(update(OAuthToken).where(OAuthToken.token_hash == row.token_hash, OAuthToken.used_at.is_(None))
                    .values(used_at=_now()))
    s.commit()
    if res.rowcount != 1:
        _revoke_family(s, row.family_id)
        raise OAuthError("invalid_grant", "refresh token reuse detected")
    return _issue_pair(s, settings, row.client_id, row.family_id, row.resource)


def revoke_token(s: Session, token: str) -> None:
    """RFC 7009: always succeeds from the caller's point of view; revokes the token's whole family."""
    row = s.execute(select(OAuthToken).where(OAuthToken.token_hash == _hash(token))).scalars().first() if token else None
    if row is not None:
        _revoke_family(s, row.family_id)


def validate_access_token(s: Session, token: str, resource: str) -> str:
    """Returns the granted scope or raises OAuthError(invalid_token | insufficient_scope)."""
    row = s.execute(select(OAuthToken).where(OAuthToken.token_hash == _hash(token), OAuthToken.kind == "access")
                    ).scalars().first() if token else None
    if row is None or row.revoked_at is not None or row.expires_at < _now():
        raise OAuthError("invalid_token", "token is invalid or expired", 401)
    if row.resource != resource:
        raise OAuthError("invalid_token", "token was not issued for this resource", 401)
    if SCOPE not in row.scope.split():
        raise OAuthError("insufficient_scope", "read:mesural is required", 403)
    return row.scope
