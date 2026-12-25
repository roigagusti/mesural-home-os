"""Read-only MCP server (Streamable HTTP) mounted under /mcp.

Auth: OAuth 2.1 bearer access tokens issued by this server's own authorization server (see oauth.py),
audience = <public_base_url>/mcp, scope read:mesural. Protected Resource Metadata is served at
/.well-known/oauth-protected-resource. No write or control tools exist in this version.
"""
from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from mcp.server.fastmcp import FastMCP
from sqlalchemy.orm import Session

from . import queries
import json
from .config import Settings
from .db import Database

MAX_POINTS = 500


def _parse(dt: str | None, default: datetime) -> datetime:
    if not dt:
        return default
    return datetime.fromisoformat(dt.replace("Z", "+00:00")).astimezone(UTC).replace(tzinfo=None)


def build_mcp(db: Database, settings: Settings) -> FastMCP:
    from urllib.parse import urlparse

    from mcp.server.transport_security import TransportSecuritySettings

    public_host = urlparse(settings.public_base_url).netloc
    mcp = FastMCP(
        "Mesural Home",
        instructions=("Dades ambientals del habitatge. Temperatures en °C, humitat en %RH, hores en UTC (ISO 8601). "
                      "Les lectures antigues s'indiquen amb is_current=false."),
        stateless_http=True,
        streamable_http_path="/",
        json_response=True,
        # DNS-rebinding protection: only the public host (behind Nginx) and local test hosts are accepted.
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=[public_host, "127.0.0.1:*", "localhost:*", "testserver"],
            allowed_origins=[settings.public_base_url],
        ),
    )

    def now() -> datetime:
        return datetime.now(UTC).replace(tzinfo=None)

    def run(fn):
        """Injects a DB session as the first argument; the MCP-visible signature excludes it."""
        import inspect

        sig = inspect.signature(fn)
        params = list(sig.parameters.values())[1:]

        def wrapper(*args, **kwargs):
            with db.Session() as s:
                return fn(s, *args, **kwargs)
        wrapper.__name__ = fn.__name__
        wrapper.__doc__ = fn.__doc__
        wrapper.__signature__ = sig.replace(parameters=params)
        wrapper.__annotations__ = {k: v for k, v in fn.__annotations__.items() if k != "s"}
        return wrapper

    @mcp.tool()
    @run
    def list_devices(s: Session) -> dict[str, Any]:
        """Llista els dispositius amb estat, estança i sensor."""
        from sqlalchemy import select
        from .models import Device
        from .placement import device_dict
        return {"devices": [device_dict(s, d) | {"sensor_type": d.sensor_type, "measurement_type": d.measurement_type}
                            for d in s.execute(select(Device).order_by(Device.id)).scalars()]}

    @mcp.tool()
    @run
    def get_sensor_placements(s: Session, device_id: str) -> dict[str, Any]:
        """Historial de col·locació d'un sensor: posició, alçada (m), estança i interval de validesa."""
        from sqlalchemy import select
        from .models import Placement
        from .placement import placement_dict, plan_width_m, plan_aspect
        pw = plan_width_m(s)
        rows = s.execute(select(Placement).where(Placement.device_id == device_id)
                         .order_by(Placement.valid_from.desc())).scalars()
        return {"device_id": device_id, "placements": [placement_dict(p, pw, plan_aspect(s)) for p in rows]}

    @mcp.tool()
    @run
    def list_rooms(s: Session) -> dict[str, Any]:
        """Llista les estances del plànol."""
        from sqlalchemy import select
        from .models import Room
        from .placement import plan_width_m, room_dict, plan_aspect
        pw = plan_width_m(s)
        return {"rooms": [room_dict(r, pw, plan_aspect(s)) for r in s.execute(select(Room).order_by(Room.id)).scalars()]}

    @mcp.tool()
    @run
    def get_current_conditions(s: Session, max_age_minutes: int = 30) -> dict[str, Any]:
        """Lectures actuals de tots els sensors, amb qualitat i indicador de frescor."""
        return queries.current_conditions(s, now(), max_age_minutes)

    @mcp.tool()
    @run
    def get_device_readings(s: Session, device_id: str, start: str | None = None, end: str | None = None,
                            limit: int = 200) -> dict[str, Any]:
        """Lectures recents d'un dispositiu (màxim 500), més recents primer."""
        from sqlalchemy import select
        from .models import Device, Reading
        limit = max(1, min(limit, MAX_POINTS))
        d = s.get(Device, device_id)
        if d is None:
            return {"error": "device_not_found"}
        q = select(Reading).where(Reading.device_id == device_id).order_by(Reading.measured_at.desc())
        q = q.where(Reading.measured_at >= _parse(start, now() - timedelta(hours=24)))
        q = q.where(Reading.measured_at <= _parse(end, now()))
        rows = s.execute(q.limit(limit)).scalars().all()
        return {"device_id": device_id, "readings": [{
            "measured_at": queries.iso(r.measured_at),
            "temperature_c": queries.calibrated(r.temperature_raw, d.temperature_offset),
            "humidity_pct": queries.calibrated(r.humidity_raw, d.humidity_offset, True) if d.has_humidity else None,
        } for r in rows]}

    @mcp.tool()
    @run
    def get_room_conditions(s: Session, room_id: str) -> dict[str, Any]:
        """Temperatura mitjana real d'una estança (només sensors interiors amb lectura)."""
        return queries.room_conditions(s, room_id, now())

    @mcp.tool()
    @run
    def get_temperature_history(s: Session, device_id: str, start: str, end: str | None = None,
                                bucket_minutes: int = 60) -> dict[str, Any]:
        """Temperatura agregada (min, max, mitjana) per interval. Per defecte fins ara."""
        return queries.history(s, device_id, _parse(start, now() - timedelta(hours=24)), _parse(end, now()),
                               bucket_minutes, MAX_POINTS)

    @mcp.tool()
    @run
    def get_humidity_history(s: Session, device_id: str, start: str, end: str | None = None,
                             bucket_minutes: int = 60) -> dict[str, Any]:
        """Humitat relativa agregada per interval. Retorna error si el sensor no té humitat."""
        from .models import Device
        d = s.get(Device, device_id)
        if d is None:
            return {"error": "device_not_found"}
        if not d.has_humidity:
            return {"error": "no_humidity_sensor", "device_id": device_id}
        return queries.history(s, device_id, _parse(start, now() - timedelta(hours=24)), _parse(end, now()),
                               bucket_minutes, MAX_POINTS) | {"unit": "%RH"}

    @mcp.tool()
    @run
    def compare_rooms(s: Session, room_ids: list[str]) -> dict[str, Any]:
        """Compara la temperatura actual de diverses estances."""
        rooms = [queries.room_conditions(s, r, now()) for r in room_ids[:20]]
        return {"rooms": sorted(rooms, key=lambda r: (r["temperature_c"] is None, r["temperature_c"] or 0))}

    @mcp.tool()
    @run
    def get_cooling_rate(s: Session, device_id: str, start: str | None = None, end: str | None = None) -> dict[str, Any]:
        """Velocitat de refredament (°C/h) i temps per perdre 1 i 2 °C."""
        return queries.cooling_stats(s, device_id, _parse(start, now() - timedelta(hours=12)), _parse(end, now()))

    @mcp.tool()
    @run
    def get_dew_point(s: Session, device_id: str) -> dict[str, Any]:
        """Punt de rosada actual (fórmula de Magnus)."""
        return queries.dew_point_for(s, device_id)

    @mcp.tool()
    @run
    def get_condensation_risk(s: Session, surface_device_id: str, air_device_id: str) -> dict[str, Any]:
        """Compara una superfície amb l'ambient. Indici, no diagnòstic."""
        from . import calc
        surf = next((c for c in queries.current_conditions(s, now())["devices"] if c["device_id"] == surface_device_id), None)
        air = next((c for c in queries.current_conditions(s, now())["devices"] if c["device_id"] == air_device_id), None)
        if not surf or not air or surf["temperature_c"] is None or air["temperature_c"] is None or air["humidity_pct"] is None:
            return {"error": "insufficient_data"}
        risk = calc.condensation_risk(surf["temperature_c"], air["temperature_c"], air["humidity_pct"])
        return {"surface": surf["device_id"], "air": air["device_id"], "risk": risk.__dict__ if risk else None}

    @mcp.tool()
    @run
    def get_home_summary(s: Session) -> dict[str, Any]:
        """Resum: mitjana interior, exterior, estança més freda, dispositius en línia."""
        return queries.home_summary(s, now())

    @mcp.tool()
    @run
    def get_device_status(s: Session) -> dict[str, Any]:
        """Estat de connexió de cada dispositiu i quins han deixat d'enviar dades."""
        return queries.device_status_list(s, now())

    return mcp


class BearerAuthMiddleware:
    """ASGI guard for the MCP endpoint: OAuth 2.1 bearer access tokens issued by this server.

    - No token, or a token in the query string: 401 with a challenge pointing at the protected resource metadata.
    - Invalid, expired, revoked or foreign-audience token: 401 (invalid_token).
    - Valid token without read:mesural: 403 (insufficient_scope).
    """

    def __init__(self, app, settings: Settings, db) -> None:
        self.app = app
        self.settings = settings
        self.db = db

    def _challenge(self, error: str | None, scope: bool = False) -> str:
        from . import oauth
        parts = [f'resource_metadata="{self.settings.public_base_url.rstrip("/")}/.well-known/oauth-protected-resource"']
        if scope:
            parts.append(f'scope="{oauth.SCOPE}"')
        if error:
            parts.append(f'error="{error}"')
        return "Bearer " + ", ".join(parts)

    async def __call__(self, scope, receive, send):
        from . import oauth
        from sqlalchemy.orm import Session as _Session

        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        if b"access_token=" in scope.get("query_string", b""):
            return await _respond(send, 400, self._challenge(None), "invalid_request")
        headers = {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}
        auth_header = headers.get("authorization", "")
        if not auth_header.lower().startswith("bearer "):
            return await _respond(send, 401, self._challenge(None, scope=True), "unauthorized")
        token = auth_header.split(" ", 1)[1].strip()
        with self.db.Session() as s:
            try:
                oauth.validate_access_token(s, token, oauth.resource_url(self.settings))
            except oauth.OAuthError as e:
                status = 403 if e.error == "insufficient_scope" else 401
                return await _respond(send, status, self._challenge(e.error, scope=True), e.error)
        return await self.app(scope, receive, send)


async def _respond(send, status: int, www_auth: str, error: str = "unauthorized") -> None:
    body = json.dumps({"error": error}).encode()
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"www-authenticate", www_auth.encode()), (b"content-type", b"application/json"),
                            (b"cache-control", b"no-store")]})
    await send({"type": "http.response.body", "body": body})
