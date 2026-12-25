"""FastAPI application: ingest, device/room/readings API, panel auth and static frontend."""

import hmac
import logging
import secrets
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated

import json
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import auth, queries
from .config import Settings, get_settings
from .db import Database
from .ingest import (
    DEVICE_ID_RE, IngestError, ReadingIn, authenticate_device, calibrated, create_device_key,
    revoke_all, store_reading,
)
from .placement import (
    apply_placement, current_placement, device_dict, placement_dict, plan_info, plan_width_m, plan_aspect, room_dict,
)
from .geometry import polygon_area_norm, width_from_calibration
from .models import Device, DeviceCredential, FirmwareRelease, Placement, PlanImage, Reading, Room, Setting
from .ratelimit import SlidingWindowLimiter

log = logging.getLogger("mesural")
MAX_BODY = 4096


def utc_naive() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def create_app(settings: Settings | None = None, db: Database | None = None) -> FastAPI:
    settings = settings or get_settings()
    if db is None:
        db = Database(settings.database_path, "production")
    from .models import Base
    Base.metadata.create_all(db.engine)  # Alembic migrations run on startup in production (see migrations/)
    from .plan import import_staged_plan
    import_staged_plan(db)
    from . import provisioning as _prov_boot
    with db.Session() as _s:
        _prov_boot.load_firmware_releases(_s, packaged_firmware_directory(settings), firmware_directory(settings))


    from contextlib import asynccontextmanager

    from .mcp_server import BearerAuthMiddleware, build_mcp

    login_throttle = auth.LoginThrottle()

    mcp = build_mcp(db, settings)
    mcp_app = mcp.streamable_http_app()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        async with mcp.session_manager.run():
            yield

    app = FastAPI(title="Mesural Home", version="1.0.0", docs_url=None, redoc_url=None, openapi_url=None,
                  lifespan=lifespan)
    app.state.settings = settings
    app.state.db = db
    limiter_device = SlidingWindowLimiter(settings.ingest_rate_per_minute)
    limiter_ip = SlidingWindowLimiter(60)
    app.state.limiter_device = limiter_device

    def get_session():
        with db.Session() as s:
            yield s

    SessionDep = Annotated[Session, Depends(get_session)]

    def panel_authenticated(request: Request, s: Session) -> bool:
        if settings.dev_auth_bypass and not settings.production:
            return True
        return auth.valid_session(s, settings, request.cookies.get(settings.session_cookie_name))

    def require_panel_user(request: Request, s: SessionDep) -> str:
        if not panel_authenticated(request, s):
            raise HTTPException(401, "login required")
        return "owner"

    PanelUser = Annotated[str, Depends(require_panel_user)]

    # ---- ingest ------------------------------------------------------------
    @app.post("/ingest/{device_id}", status_code=204)
    async def ingest(device_id: str, request: Request, session: SessionDep,
                     x_device_key: Annotated[str | None, Header()] = None,
                     content_type: Annotated[str | None, Header()] = None):
        client = request.client.host if request.client else "?"
        if not limiter_ip.allow(f"ip:{client}"):
            return JSONResponse({"detail": "rate limited"}, status_code=429, headers={"Retry-After": "60"})
        if content_type is None or not content_type.startswith("application/json"):
            raise HTTPException(415, "application/json required")
        body_bytes = await request.body()
        if len(body_bytes) > MAX_BODY:
            raise HTTPException(413, "payload too large")
        if not DEVICE_ID_RE.match(device_id):
            raise HTTPException(401, "unauthorized")
        try:
            device = authenticate_device(session, device_id, x_device_key)
        except IngestError as e:
            log.info("ingest rejected device=%s status=%s", device_id, e.status)  # never logs the key
            raise HTTPException(e.status, e.detail) from e
        if not limiter_device.allow(f"dev:{device_id}"):
            return JSONResponse({"detail": "rate limited"}, status_code=429, headers={"Retry-After": "60"})
        try:
            body = ReadingIn.model_validate_json(body_bytes)
        except ValueError as e:
            raise HTTPException(422, "invalid payload") from e
        try:
            store_reading(session, device, body)
            session.commit()
        except IngestError as e:
            session.rollback()
            raise HTTPException(e.status, e.detail) from e
        return Response(status_code=204)


    # ---- provisioning, firmware and remote updates (panel) -----------------------
    from . import provisioning as prov

    def _prov_error(e: prov.ProvisioningError):
        raise HTTPException(e.status, e.detail)

    @app.get("/api/provisioning/profiles")
    def provisioning_profiles(_: PanelUser):
        return [{"id": p.id, "name": p.name, "mcu": p.mcu, "sensor": p.sensor, "has_humidity": p.has_humidity,
                 "min_interval_seconds": p.min_interval_seconds, "default_gpio": p.default_gpio,
                 "firmware_built": p.firmware_built} for p in prov.PROFILES.values()]

    @app.post("/api/provisioning/claim", status_code=201)
    def provisioning_claim(body: dict, s: SessionDep, _: PanelUser):
        try:
            return prov.claim(s, body, device_dict)
        except prov.ProvisioningError as e:
            s.rollback()
            _prov_error(e)

    @app.get("/api/firmware/{profile_id}/{version}/factory.bin")
    def firmware_factory_image(profile_id: str, version: str, s: SessionDep, _: PanelUser):
        """Full image for USB installation from the browser (ESP Web Tools). Authorised releases only."""
        from . import provisioning as prov
        if not prov.VERSION_RE.match(version):
            raise HTTPException(404)
        path = prov.factory_file(s, firmware_directory(settings), profile_id, version)
        if path is None:
            raise HTTPException(404)
        return FileResponse(path, media_type="application/octet-stream", headers={"Cache-Control": "no-store"})

    @app.get("/api/firmware/{profile_id}/{version}/update.json")
    def firmware_update_manifest(profile_id: str, version: str, s: SessionDep, _: PanelUser):
        """ESP Web Tools manifest for a USB update that keeps NVS (device identity and Wi-Fi). Authorised releases only."""
        from . import provisioning as prov
        if not prov.VERSION_RE.match(version):
            raise HTTPException(404)
        try:
            parts = prov.update_manifest(s, firmware_directory(settings), profile_id, version)
        except ValueError:
            raise HTTPException(409, "this release cannot be installed in place")
        if parts is None:
            raise HTTPException(404)
        return {"name": f"Mesural {prov.PROFILES[profile_id].name} {version} (actualització)", "version": version,
                "new_install_skip_erase": True,
                "builds": [{"chipFamily": "ESP32",
                            "parts": [{"path": f"/api/firmware/{profile_id}/{version}/update/{p['part']}.bin",
                                       "offset": p["offset"]} for p in parts]}]}

    @app.get("/api/firmware/{profile_id}/{version}/update/{part}.bin")
    def firmware_update_part(profile_id: str, version: str, part: str, s: SessionDep, _: PanelUser):
        from . import provisioning as prov
        if not prov.VERSION_RE.match(version):
            raise HTTPException(404)
        try:
            data = prov.update_part(s, firmware_directory(settings), profile_id, version, part)
        except ValueError:
            raise HTTPException(409, "this release cannot be installed in place")
        if data is None:
            raise HTTPException(404)
        return Response(content=data, media_type="application/octet-stream", headers={"Cache-Control": "no-store"})

    @app.get("/api/firmware/{profile_id}/{version}/install.json")
    def firmware_install_manifest(profile_id: str, version: str, s: SessionDep, _: PanelUser):
        """ESP Web Tools manifest for USB installation: one part at offset 0 (the full factory image)."""
        from . import provisioning as prov
        if not prov.VERSION_RE.match(version) or prov.factory_file(s, firmware_directory(settings), profile_id, version) is None:
            raise HTTPException(404)
        return {"name": f"Mesural {prov.PROFILES[profile_id].name} {version}",
                "version": version,
                "builds": [{"chipFamily": "ESP32",
                            "parts": [{"path": f"/api/firmware/{profile_id}/{version}/factory.bin", "offset": 0}]}]}

    @app.get("/api/firmware")
    def firmware_list(s: SessionDep, _: PanelUser):
        rows = s.execute(select(FirmwareRelease).order_by(FirmwareRelease.profile_id, FirmwareRelease.version)).scalars()
        return [{"profile_id": r.profile_id, "version": r.version, "sha256": r.sha256, "size_bytes": r.size_bytes,
                 "factory_sha256": r.factory_sha256, "factory_available": r.factory_file_name is not None,
                 "changelog": r.changelog, "published_at": r.published_at.isoformat() + "Z", "withdrawn": r.withdrawn}
                for r in rows]

    class UpdateIn(BaseModel):
        version: str = Field(pattern=r"^[0-9]+\.[0-9]+\.[0-9]+$")
        confirm: bool

    @app.post("/api/devices/{device_id}/update", status_code=202)
    def request_device_update(device_id: str, body: UpdateIn, s: SessionDep, _: PanelUser):
        """Explicit authorisation of one release for one device. The device downloads it on its next check."""
        if not body.confirm:
            raise HTTPException(422, "explicit confirmation required")
        d = s.get(Device, device_id)
        if not d:
            raise HTTPException(404)
        try:
            prov.request_update(s, d, body.version)
        except prov.ProvisioningError as e:
            s.rollback()
            _prov_error(e)
        return device_dict(s, d)

    @app.post("/api/devices/{device_id}/update/cancel", status_code=204)
    def cancel_device_update(device_id: str, s: SessionDep, _: PanelUser):
        d = s.get(Device, device_id)
        if not d:
            raise HTTPException(404)
        prov.cancel_update(s, d)
        return Response(status_code=204)

    # ---- device API (authenticated by the device's own key, never by a panel session) ----
    device_limiter = SlidingWindowLimiter(limit=20, window_seconds=60)

    @app.post("/device/v1/pairing", status_code=202, include_in_schema=False)
    async def device_enroll(request: Request, s: SessionDep):
        client = request.client.host if request.client else "?"
        if not device_limiter.allow(f"enroll:{client}"):
            return JSONResponse({"detail": "rate limited"}, status_code=429, headers={"Retry-After": "60"})
        try:
            body = json.loads(await request.body() or b"{}")
        except ValueError:
            raise HTTPException(422, "invalid payload")
        try:
            return prov.enroll(s, body if isinstance(body, dict) else {})
        except prov.ProvisioningError as e:
            s.rollback()
            _prov_error(e)

    @app.get("/device/v1/pairing/{pairing_id}", include_in_schema=False)
    def device_pairing_status(pairing_id: str, s: SessionDep,
                              x_device_key: Annotated[str | None, Header()] = None):
        try:
            return prov.pairing_status(s, pairing_id, x_device_key, settings.public_base_url)
        except prov.ProvisioningError as e:
            _prov_error(e)

    @app.get("/device/v1/{device_id}/config", include_in_schema=False)
    def device_config(device_id: str, s: SessionDep, x_device_key: Annotated[str | None, Header()] = None):
        try:
            d = prov.authenticate_device_key(s, device_id, x_device_key)
        except prov.ProvisioningError as e:
            _prov_error(e)
        return prov.device_config(s, d, settings.public_base_url)

    @app.post("/device/v1/{device_id}/rotate", status_code=202, include_in_schema=False)
    async def device_rotate(device_id: str, request: Request, s: SessionDep,
                            x_device_key: Annotated[str | None, Header()] = None):
        try:
            d = prov.authenticate_device_key(s, device_id, x_device_key)
            body = json.loads(await request.body() or b"{}")
            prov.rotate(s, d, str(body.get("new_key_hash", "")))
        except prov.ProvisioningError as e:
            s.rollback()
            _prov_error(e)
        except ValueError:
            raise HTTPException(422, "invalid payload")
        return {"status": "pending"}

    @app.post("/device/v1/{device_id}/rotate/confirm", status_code=204, include_in_schema=False)
    def device_rotate_confirm(device_id: str, s: SessionDep, x_device_key: Annotated[str | None, Header()] = None):
        try:
            d = prov.authenticate_device_key(s, device_id, x_device_key)
            prov.confirm_rotation(s, d, x_device_key)
        except prov.ProvisioningError as e:
            s.rollback()
            _prov_error(e)
        return Response(status_code=204)

    @app.post("/device/v1/{device_id}/status", status_code=204, include_in_schema=False)
    async def device_status(device_id: str, request: Request, s: SessionDep,
                            x_device_key: Annotated[str | None, Header()] = None):
        try:
            d = prov.authenticate_device_key(s, device_id, x_device_key)
            body = json.loads(await request.body() or b"{}")
            prov.device_status(s, d, str(body.get("state", "")), body.get("version"), body.get("detail"))
        except prov.ProvisioningError as e:
            s.rollback()
            _prov_error(e)
        except ValueError:
            raise HTTPException(422, "invalid payload")
        return Response(status_code=204)

    @app.get("/device/v1/{device_id}/firmware/{version}.bin", include_in_schema=False)
    def device_firmware(device_id: str, version: str, s: SessionDep,
                        x_device_key: Annotated[str | None, Header()] = None):
        try:
            d = prov.authenticate_device_key(s, device_id, x_device_key)
        except prov.ProvisioningError as e:
            _prov_error(e)
        if not prov.VERSION_RE.match(version) or not prov.firmware_allowed_for_device(d, version):
            raise HTTPException(404)
        path = prov.firmware_file(s, firmware_directory(settings), d.profile_id, version)
        if path is None:
            raise HTTPException(404)
        return FileResponse(path, media_type="application/octet-stream", headers={"Cache-Control": "no-store"})

    # ---- rooms, plan geometry & devices (panel) -----------------------------
    @app.get("/api/rooms")
    def list_rooms(s: SessionDep, _: PanelUser):
        return [room_dict(r, plan_width_m(s), plan_aspect(s)) for r in s.execute(select(Room).order_by(Room.id)).scalars()]

    @app.post("/api/rooms", status_code=201)
    def create_room(body: dict, request: Request, s: SessionDep, _: PanelUser):
        if not _csrf_ok(request):
            raise HTTPException(403, "csrf")
        if not s.get(PlanImage, 1):
            raise HTTPException(422, "upload a floorplan first")
        if not isinstance(body.get("name"), str) or not body["name"].strip():
            raise HTTPException(422, "name required")
        rid = secrets.token_hex(12)
        s.add(Room(id=rid, name=body["name"].strip()[:120]))
        s.flush()
        return update_room(rid, body, s, _)

    @app.patch("/api/rooms/{room_id}")
    def update_room(room_id: str, body: dict, s: SessionDep, _: PanelUser):
        r = s.get(Room, room_id)
        if not r:
            raise HTTPException(404)
        allowed = {"name", "polygon", "area_m2", "ceiling_height_m"}
        if set(body) - allowed:
            raise HTTPException(422, f"unknown fields: {sorted(set(body) - allowed)}")
        if "name" in body:
            if not isinstance(body["name"], str) or not 1 <= len(body["name"].strip()) <= 120:
                raise HTTPException(422, "name must be 1..120 characters")
            r.name = body["name"].strip()
        if "polygon" in body:
            poly = body["polygon"]
            if poly is not None:
                if not isinstance(poly, list) or len(poly) < 3 or len(poly) > 200:
                    raise HTTPException(422, "polygon needs 3..200 points")
                for pt in poly:
                    if not (isinstance(pt, list) and len(pt) == 2 and all(isinstance(v, (int, float)) and 0 <= v <= 1 for v in pt)):
                        raise HTTPException(422, "polygon points are normalised [x, y] in 0..1")
                if polygon_area_norm(poly) < 1e-6:
                    raise HTTPException(422, "polygon has no area")
            r.polygon = poly
        if "area_m2" in body:
            v = body["area_m2"]
            if v is not None and not (isinstance(v, (int, float)) and 1 <= v <= 5000):
                raise HTTPException(422, "area_m2 must be between 1 and 5000 m²")
            r.area_m2_manual = v
        if "ceiling_height_m" in body:
            v = body["ceiling_height_m"]
            if v is not None and not (isinstance(v, (int, float)) and 1.5 <= v <= 6):
                raise HTTPException(422, "ceiling_height_m must be between 1.50 and 6.00 m")
            if v is not None:
                too_high = [d.id for d in s.execute(select(Device).where(Device.room_id == r.id)).scalars()
                            if d.position_height_m is not None and d.position_height_m > v]
                if too_high:
                    raise HTTPException(422, f"sensors above the new ceiling height: {sorted(too_high)}")
            r.ceiling_height_m = v
        s.commit()
        return room_dict(r, plan_width_m(s), plan_aspect(s))

    @app.get("/api/plan")
    def get_plan(s: SessionDep, _: PanelUser):
        return plan_info(s)

    @app.get("/api/plan/image")
    @app.get("/floorplan/apartment.webp", include_in_schema=False)
    def get_plan_image(s: SessionDep, _: PanelUser):
        plan = s.get(PlanImage, 1)
        if not plan:
            raise HTTPException(404, "no floorplan configured")
        return Response(plan.data, media_type="image/webp",
                        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})

    @app.put("/api/plan/image")
    async def upload_plan_image(request: Request, s: SessionDep, _: PanelUser, preserve_layout: bool = False):
        from .plan import MAX_PLAN_BYTES, save_plan
        if not _csrf_ok(request):
            raise HTTPException(403, "csrf")
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > MAX_PLAN_BYTES:
                raise HTTPException(413, "maximum plan image size is 5 MiB")
            raw.extend(chunk)
        try:
            save_plan(s, bytes(raw), preserve_layout=preserve_layout)
        except ValueError as exc:
            s.rollback()
            raise HTTPException(422, str(exc)) from exc
        s.commit()
        return plan_info(s)

    class PlanScaleIn(BaseModel):
        plan_width_m: float | None = Field(default=None, gt=0.5, lt=200)
        p1: list[float] | None = Field(default=None, min_length=2, max_length=2)
        p2: list[float] | None = Field(default=None, min_length=2, max_length=2)
        known_distance_m: float | None = Field(default=None, gt=0, lt=500)

    @app.put("/api/plan/scale")
    def set_plan_scale(body: PlanScaleIn, s: SessionDep, _: PanelUser):
        """Either the plan width in metres, or a calibration from two normalised points and their real distance."""
        aspect = plan_aspect(s)
        if aspect is None:
            raise HTTPException(422, "upload a floorplan first")
        if body.plan_width_m is not None:
            width = body.plan_width_m
        elif body.p1 and body.p2 and body.known_distance_m:
            for p in (body.p1, body.p2):
                if not all(0 <= v <= 1 for v in p):
                    raise HTTPException(422, "calibration points must be normalised 0..1")
            try:
                width = width_from_calibration(tuple(body.p1), tuple(body.p2), body.known_distance_m, aspect)
            except ValueError as e:
                raise HTTPException(422, str(e))
        else:
            raise HTTPException(422, "send plan_width_m, or p1, p2 and known_distance_m")
        row = s.get(Setting, "plan_scale") or Setting(key="plan_scale", value={})
        row.value = {"plan_width_m": round(width, 4)}
        s.add(row)
        s.commit()
        return plan_info(s)

    class PlacementIn(BaseModel):
        position_x: float | None = Field(default=None, ge=0, le=1)
        position_y: float | None = Field(default=None, ge=0, le=1)
        position_height_m: float | None = Field(default=None, ge=0, le=10)
        is_exterior: bool = False
        room_id: str | None = None  # explicit override of automatic room detection
        location_description: str | None = Field(default=None, max_length=300)
        valid_from: datetime | None = None

    @app.get("/api/devices/{device_id}/placements")
    def placement_history(device_id: str, s: SessionDep, _: PanelUser):
        if not s.get(Device, device_id):
            raise HTTPException(404)
        pw = plan_width_m(s)
        rows = s.execute(select(Placement).where(Placement.device_id == device_id)
                         .order_by(Placement.valid_from.desc())).scalars()
        return [placement_dict(p, pw, plan_aspect(s)) for p in rows]

    @app.post("/api/devices/{device_id}/placement", status_code=201)
    def place_device(device_id: str, body: PlacementIn, s: SessionDep, _: PanelUser):
        d = s.get(Device, device_id)
        if not d:
            raise HTTPException(404)
        apply_placement(s, d, body.model_dump(exclude_unset=True), explicit_room=("room_id" in body.model_fields_set))
        s.commit()
        return device_dict(s, d)

    class DeviceIn(BaseModel):
        id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,62}$")
        name: str = Field(min_length=1, max_length=120)
        device_type: str = Field(default="ESP32", pattern=r"^(ESP32|ESP8266|Apple Home)$")
        sensor_type: str = Field(default="DHT22", max_length=32)
        measurement_type: str = Field(default="ambient_interior", pattern=r"^(ambient_interior|ambient_exterior|surface|other)$")
        color: str = Field(default="#0a84ff", pattern=r"^#[0-9a-fA-F]{6}$")
        installation_notes: str | None = Field(default=None, max_length=4000)
        expected_interval_seconds: int = Field(default=60, ge=30, le=86400)
        temperature_offset: float = Field(default=0.0, ge=-10, le=10)
        humidity_offset: float = Field(default=0.0, ge=-30, le=30)
        has_humidity: bool = True
        enabled: bool = True

    PLACEMENT_FIELDS = {"position_x", "position_y", "position_height_m", "is_exterior", "room_id", "location_description"}

    @app.get("/api/devices")
    def list_devices(s: SessionDep, _: PanelUser):
        return [device_dict(s, d) for d in s.execute(select(Device).order_by(Device.id)).scalars()]

    @app.post("/api/devices", status_code=201)
    def create_device(body: DeviceIn, request: Request, s: SessionDep, _: PanelUser):
        if body.device_type == "Apple Home" and not _csrf_ok(request):
            raise HTTPException(403, "csrf")
        if s.get(Device, body.id):
            raise HTTPException(409, "device exists")
        values = body.model_dump()
        if body.device_type == "Apple Home":
            values.update(profile_id="apple-home", sensor_type="HomeKit")
        d = Device(**values)
        s.add(d)
        s.flush()
        s.add(Placement(device_id=d.id, valid_from=utc_naive(), is_exterior=False))
        key = create_device_key(s, d)
        s.commit()
        # The plain key is shown ONCE, here, and never stored.
        return JSONResponse({"device": device_dict(s, d), "device_key": key}, status_code=201,
                            headers={"Cache-Control": "no-store"})

    @app.patch("/api/devices/{device_id}")
    def update_device(device_id: str, body: dict, s: SessionDep, _: PanelUser):
        d = s.get(Device, device_id)
        if not d:
            raise HTTPException(404)
        allowed = set(DeviceIn.model_fields) - {"id"}
        bad = set(body) - allowed - PLACEMENT_FIELDS
        if bad:
            raise HTTPException(422, f"unknown fields: {sorted(bad)}")
        profile = {k: v for k, v in body.items() if k in allowed}
        if profile:
            # External push devices do not share the ESP pairing/firmware trust model.
            if "device_type" in profile and profile["device_type"] != d.device_type and (
                d.device_type == "Apple Home" or profile["device_type"] == "Apple Home"
            ):
                raise HTTPException(422, "cannot change an Apple Home device to or from another type")
            merged = DeviceIn(**{**device_dict(s, d), **profile, "id": d.id}).model_dump()
            if d.device_type == "Apple Home":
                merged["sensor_type"] = "HomeKit"
            for k, v in merged.items():
                if k != "id":
                    setattr(d, k, v)
        place = {k: v for k, v in body.items() if k in PLACEMENT_FIELDS}
        if place:
            apply_placement(s, d, place, explicit_room="room_id" in place)
        s.commit()
        return device_dict(s, d)

    @app.delete("/api/devices/{device_id}", status_code=204)
    def delete_device(device_id: str, s: SessionDep, _: PanelUser):
        """Permanently removes a device and its readings. Requires the device to be disabled first."""
        d = s.get(Device, device_id)
        if not d:
            raise HTTPException(404)
        if d.enabled:
            raise HTTPException(409, "disable the device before deleting it")
        s.delete(d)
        s.commit()
        return Response(status_code=204)

    @app.post("/api/devices/{device_id}/credentials", status_code=202)
    def rotate_credentials(device_id: str, s: SessionDep, _: PanelUser):
        """Asks the device to rotate its own key on its next configuration check. The browser never receives a
        device key: the device generates it and confirms it before the old one is revoked (no lockout)."""
        d = s.get(Device, device_id)
        if not d:
            raise HTTPException(404)
        if d.device_type == "Apple Home":
            raise HTTPException(422, "Apple Home requires manual key replacement")
        from . import provisioning as prov
        prov.request_rotation(s, d)
        return {"status": "requested"}

    @app.post("/api/devices/{device_id}/apple-home-key", status_code=201)
    def replace_apple_home_key(device_id: str, request: Request, s: SessionDep, _: PanelUser):
        """Apple Home Shortcuts cannot perform the firmware rotation protocol. Reissue explicitly."""
        if not _csrf_ok(request):
            raise HTTPException(403, "csrf")
        d = s.get(Device, device_id)
        if not d:
            raise HTTPException(404)
        if d.device_type != "Apple Home":
            raise HTTPException(422, "only Apple Home devices use manual key replacement")
        revoke_all(s, d)
        key = create_device_key(s, d)
        s.commit()
        return JSONResponse({"device_key": key}, status_code=201, headers={"Cache-Control": "no-store"})

    @app.post("/api/devices/{device_id}/revoke", status_code=204)
    def revoke(device_id: str, s: SessionDep, _: PanelUser):
        d = s.get(Device, device_id)
        if not d:
            raise HTTPException(404)
        revoke_all(s, d)
        s.commit()
        return Response(status_code=204)

    @app.get("/api/devices/{device_id}/readings")
    def device_readings(device_id: str, s: SessionDep, _: PanelUser,
                        since: datetime | None = None, until: datetime | None = None,
                        limit: int = Query(500, le=2000)):
        d = s.get(Device, device_id)
        if not d:
            raise HTTPException(404)
        q = select(Reading).where(Reading.device_id == device_id).order_by(Reading.measured_at.desc())
        if since:
            q = q.where(Reading.measured_at >= since.replace(tzinfo=None))
        if until:
            q = q.where(Reading.measured_at <= until.replace(tzinfo=None))
        rows = s.execute(q.limit(limit)).scalars().all()
        return [{
            "measured_at": r.measured_at.isoformat() + "Z", "received_at": r.received_at.isoformat() + "Z",
            "temperature_raw": r.temperature_raw, "humidity_raw": r.humidity_raw,
            "temperature": calibrated(r.temperature_raw, d.temperature_offset),
            "humidity": calibrated(r.humidity_raw, d.humidity_offset, True) if d.has_humidity else None,
            "room_id": r.room_id, "battery_percentage": r.battery_percentage, "wifi_rssi": r.wifi_rssi,
        } for r in rows]

    @app.get("/api/conditions")
    def conditions(s: SessionDep, _: PanelUser):
        return queries.current_conditions(s, utc_naive())

    @app.get("/api/summary")
    def summary(s: SessionDep, _: PanelUser):
        return queries.home_summary(s, utc_naive())

    @app.get("/api/snapshot")
    def snapshot(s: SessionDep, _: PanelUser, at: datetime | None = None):
        return queries.snapshot_at(s, at or utc_naive())

    @app.get("/api/history")
    def history(s: SessionDep, _: PanelUser, device_ids: str, start: datetime, end: datetime,
                bucket_minutes: int = Query(60, ge=1, le=1440)):
        ids = [x for x in device_ids.split(",") if x][:12]
        return {"series": [queries.history(s, did, start, end, bucket_minutes) for did in ids]}

    @app.get("/api/analytics/cooling")
    def cooling(s: SessionDep, _: PanelUser, device_id: str, start: datetime, end: datetime):
        return queries.cooling_stats(s, device_id, start, end)

    @app.get("/api/analytics/summary")
    def analytics_summary(s: SessionDep, _: PanelUser, device_ids: str, start: datetime, end: datetime,
                          temp_low: float = Query(18.0, ge=-20, le=40), hum_high: float = Query(65.0, ge=0, le=100),
                          loss_window_min: int = Query(60, ge=5, le=1440)):
        ids = [x for x in device_ids.split(",") if x][:12]
        return queries.analytics_summary(s, ids, start, end, temp_low, hum_high, loss_window_min)

    @app.get("/api/export.csv")
    def export_csv(s: SessionDep, _: PanelUser, device_ids: str, start: datetime, end: datetime):
        import csv
        import io
        ids = [x for x in device_ids.split(",") if x][:12]
        buf = io.StringIO()
        w = csv.writer(buf, delimiter=";")
        w.writerow(["device_id", "measured_at_utc", "received_at_utc", "temperature_raw_c",
                    "temperature_c", "humidity_pct"])
        for row in queries.export_csv_rows(s, ids, start, end):
            w.writerow(row)
        return Response(buf.getvalue(), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": "attachment; filename=mesural-export.csv",
                                 "Cache-Control": "no-store"})

    @app.get("/api/events")
    async def events(request: Request, _: PanelUser):
        """Server-Sent Events: pushes a 'reading' event when the reading count changes."""
        from fastapi.responses import StreamingResponse
        import asyncio
        import json as _json

        async def gen():
            last = None
            while not await request.is_disconnected():
                with db.Session() as s:
                    from sqlalchemy import func
                    cur = s.execute(select(func.max(Reading.id))).scalar()
                if cur != last:
                    last = cur
                    yield f"event: reading\ndata: {_json.dumps({'last_id': cur})}\n\n"
                yield ": keep-alive\n\n"
                await asyncio.sleep(5)

        return StreamingResponse(gen(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    @app.get("/api/health")
    def health(s: SessionDep):
        """Public liveness check. Returns only the deployed commit SHA (injected at build time as
        MESURAL_APP_VERSION); nothing about data, users, configuration or the database."""
        s.execute(select(1))
        return {"status": "ok", "version": settings.app_version}

    # ---- panel login (local, single owner) ------------------------------------
    @app.get("/api/me")
    def me(request: Request, s: SessionDep):
        authenticated = panel_authenticated(request, s)
        return {"authenticated": authenticated, "database": db.label if authenticated else None}

    def _csrf_ok(request: Request) -> bool:
        return request.headers.get("x-requested-with") == "mesural"

    @app.post("/api/login", status_code=204)
    async def login(request: Request, s: SessionDep):
        if not _csrf_ok(request):
            raise HTTPException(403, "csrf")
        ip = request.client.host if request.client else "?"
        if login_throttle.blocked(ip):
            return JSONResponse({"detail": "too many attempts, try again later"}, status_code=429,
                                headers={"Retry-After": "900"})
        raw = await request.body()
        if len(raw) > 2048:
            raise HTTPException(413, "payload too large")
        try:
            body = json.loads(raw or b"{}")
        except ValueError:
            raise HTTPException(422, "invalid payload")
        username = str(body.get("username", ""))[:200]
        password = str(body.get("password", ""))[:500]
        if not auth.credentials_ok(settings, username, password):
            login_throttle.failure(ip)
            log.info("panel login failed ip=%s", ip)  # never logs the username or password
            raise HTTPException(401, "Credencials incorrectes")
        login_throttle.success(ip)
        cookie = auth.create_session(s, settings)
        resp = Response(status_code=204)
        resp.set_cookie(settings.session_cookie_name, cookie, httponly=True, secure=True, samesite="lax",
                        max_age=settings.session_days * 86400, path="/")
        return resp

    @app.post("/api/logout", status_code=204)
    def logout(request: Request, s: SessionDep):
        if not _csrf_ok(request):
            raise HTTPException(403, "csrf")
        auth.revoke_session(s, settings, request.cookies.get(settings.session_cookie_name))
        resp = Response(status_code=204)
        resp.delete_cookie(settings.session_cookie_name, path="/", secure=True, httponly=True, samesite="lax")
        return resp

    # ---- OAuth 2.1 authorization server & MCP protected resource ----------------
    from urllib.parse import parse_qs, quote, urlencode, urlsplit

    from fastapi.responses import HTMLResponse, RedirectResponse

    from . import oauth

    def _oauth_json(payload: dict, status: int = 200) -> JSONResponse:
        return JSONResponse(payload, status_code=status, headers={"Cache-Control": "no-store", "Pragma": "no-cache"})

    @app.get("/.well-known/oauth-protected-resource", include_in_schema=False)
    @app.get("/.well-known/oauth-protected-resource/mcp", include_in_schema=False)
    def protected_resource_metadata():
        return _oauth_json(oauth.protected_resource_metadata(settings))

    @app.get("/.well-known/oauth-authorization-server", include_in_schema=False)
    def authorization_server_metadata():
        return _oauth_json(oauth.authorization_server_metadata(settings))

    @app.post("/oauth/register", status_code=201, include_in_schema=False)
    async def register(request: Request, s: SessionDep):
        try:
            body = json.loads(await request.body() or b"{}")
        except ValueError:
            return _oauth_json({"error": "invalid_client_metadata"}, 400)
        try:
            return _oauth_json(oauth.register_client(s, settings, body), 201)
        except oauth.OAuthError as e:
            return _oauth_json({"error": e.error, "error_description": e.description}, 400)

    @app.get("/oauth/authorize", include_in_schema=False)
    def authorize(request: Request, s: SessionDep):
        params = {k: v[-1] for k, v in parse_qs(urlsplit(str(request.url)).query, keep_blank_values=True).items()}
        try:
            oauth.validate_authorize(s, settings, params)
        except oauth.OAuthError as e:
            if e.error in ("invalid_client", "invalid_redirect_uri"):
                # The redirect URI cannot be trusted: show an error page instead of redirecting.
                return HTMLResponse("<h1>Sol·licitud no vàlida</h1><p>El client no està registrat per a aquesta adreça.</p>",
                                    status_code=400)
            return RedirectResponse(_redirect_with(params["redirect_uri"], {"error": e.error,
                                    "error_description": e.description, "state": params.get("state", ""),
                                    "iss": _base_url()}), status_code=302)
        if not panel_authenticated(request, s):
            nxt = "/oauth/authorize?" + urlencode(params)
            return RedirectResponse("/login?next=" + quote(nxt, safe=""), status_code=302)
        code = oauth.issue_code(s, settings, params)
        return RedirectResponse(_redirect_with(params["redirect_uri"], {"code": code,
                                "state": params.get("state", ""), "iss": _base_url()}), status_code=302)

    @app.post("/oauth/token", include_in_schema=False)
    async def token(request: Request, s: SessionDep):
        form = {k: v[-1] for k, v in parse_qs((await request.body()).decode("utf-8", "replace"),
                                               keep_blank_values=True).items()}
        try:
            grant = form.get("grant_type", "")
            if grant == "authorization_code":
                return _oauth_json(oauth.exchange_code(s, settings, form))
            if grant == "refresh_token":
                return _oauth_json(oauth.refresh_tokens(s, settings, form))
            raise oauth.OAuthError("unsupported_grant_type", "grant_type must be authorization_code or refresh_token")
        except oauth.OAuthError as e:
            return _oauth_json({"error": e.error, "error_description": e.description}, 400)

    @app.post("/oauth/revoke", include_in_schema=False)
    async def revoke(request: Request, s: SessionDep):
        form = {k: v[-1] for k, v in parse_qs((await request.body()).decode("utf-8", "replace"),
                                               keep_blank_values=True).items()}
        oauth.revoke_token(s, form.get("token", ""))
        return Response(status_code=200, headers={"Cache-Control": "no-store"})

    def _base_url() -> str:
        return settings.public_base_url.rstrip("/")

    def _redirect_with(uri: str, extra: dict) -> str:
        parts = urlsplit(uri)
        sep = "&" if parts.query else "?"
        return uri + sep + urlencode({k: v for k, v in extra.items() if v != ""})

    app.mount("/mcp", BearerAuthMiddleware(mcp_app, settings, db))

    # ---- static frontend ------------------------------------------------------
    static_dir = Path(__file__).resolve().parent / "static"
    if static_dir.exists():
        app.mount("/assets", StaticFiles(directory=static_dir / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str, request: Request):
            # The architectural floor plan is private, even if its URL is guessed.
            if path.startswith("floorplan/"):
                with db.Session() as s_auth:
                    if not panel_authenticated(request, s_auth):
                        raise HTTPException(401, "login required")
            candidate = (static_dir / path).resolve()
            if path and candidate.is_file() and static_dir in candidate.parents:
                if path.startswith("floorplan/"):
                    return FileResponse(candidate, headers={"Cache-Control": "private, no-store"})
                return FileResponse(candidate)
            return FileResponse(static_dir / "index.html", headers={"Cache-Control": "no-store"})

    return app


def packaged_firmware_directory(settings: Settings) -> Path:
    """Firmware shipped with this image: manifest.json plus one .bin per release (built by CI, see docs/provisioning.md)."""
    if settings.firmware_dir:
        return Path(settings.firmware_dir)
    return Path(__file__).parent / "firmware_releases"


def firmware_directory(settings: Settings) -> Path:
    """Persistent store of every released image. It lives on the data volume, next to the database, so releases
    survive new deployments; the image only adds releases, it never replaces a published one."""
    if settings.firmware_store_dir:
        return Path(settings.firmware_store_dir)
    return Path(settings.database_path).resolve().parent / "firmware-store"


