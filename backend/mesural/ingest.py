"""Validation and persistence of device readings.

Keys: device keys are random 32-byte tokens (secrets.token_urlsafe(32)); only their
SHA-256 hash is stored and compared with hmac.compare_digest.
"""
from __future__ import annotations

import hashlib
import hmac
import math
import re
import secrets
from datetime import UTC, datetime, timedelta

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import Device, DeviceCredential, Placement, Reading

TEMP_RANGE = (-40.0, 80.0)
HUM_RANGE = (0.0, 100.0)
MAX_FUTURE_SKEW = timedelta(minutes=5)
MAX_PAST = timedelta(days=30)
DEVICE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")


def new_device_key() -> str:
    return secrets.token_urlsafe(32)


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


class ReadingIn(BaseModel):
    model_config = ConfigDict(extra="ignore")
    t: float | None = None
    h: float | None = None
    battery_voltage: float | None = Field(default=None, ge=0, le=6)
    battery_percentage: int | None = Field(default=None, ge=0, le=100)
    wifi_rssi: int | None = Field(default=None, ge=-120, le=0)
    uptime_seconds: int | None = Field(default=None, ge=0, le=10 * 365 * 86400)
    firmware_version: str | None = Field(default=None, max_length=32)
    measured_at: datetime | None = None
    reading_id: str | None = Field(default=None, max_length=128)

    @field_validator("t", "h", "battery_voltage")
    @classmethod
    def finite(cls, v: float | None) -> float | None:
        if v is not None and not math.isfinite(v):
            raise ValueError("NaN and Infinity are rejected")
        return v

    @field_validator("t")
    @classmethod
    def temp_range(cls, v: float | None) -> float | None:
        if v is not None and not (TEMP_RANGE[0] <= v <= TEMP_RANGE[1]):
            raise ValueError("temperature out of range")
        return v

    @field_validator("h")
    @classmethod
    def hum_range(cls, v: float | None) -> float | None:
        if v is not None and not (HUM_RANGE[0] <= v <= HUM_RANGE[1]):
            raise ValueError("humidity out of range")
        return v

    @model_validator(mode="after")
    def need_value(self) -> ReadingIn:
        if self.t is None and self.h is None:
            raise ValueError("at least one of t or h is required")
        return self


def to_utc_naive(dt: datetime | None, now: datetime) -> datetime:
    if dt is None:
        return now
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC).replace(tzinfo=None)


class IngestError(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


def authenticate_device(session: Session, device_id: str, key: str | None) -> Device:
    """Returns the device or raises IngestError(401/403). Same error for unknown device and bad key."""
    if not key or not DEVICE_ID_RE.match(device_id):
        raise IngestError(401, "unauthorized")
    device = session.get(Device, device_id)
    presented = hash_key(key)
    valid = False
    if device is not None:
        for cred in device.credentials:
            if cred.revoked_at is None and hmac.compare_digest(cred.key_hash, presented):
                valid = True
    if not valid:
        raise IngestError(401, "unauthorized")
    if not device.enabled:
        raise IngestError(403, "device disabled")
    return device


def store_reading(session: Session, device: Device, body: ReadingIn, now: datetime | None = None) -> bool:
    """Persists a reading. Returns False when it was a duplicate (same reading_id)."""
    now = now or datetime.now(UTC).replace(tzinfo=None)
    measured = to_utc_naive(body.measured_at, now)
    if measured > now + MAX_FUTURE_SKEW or measured < now - MAX_PAST:
        raise IngestError(422, "measured_at outside accepted window")

    if body.reading_id:
        exists = session.execute(
            select(Reading.id).where(Reading.device_id == device.id, Reading.reading_id == body.reading_id)
        ).first()
        if exists:
            return False

    # The placement that was valid when the measurement was taken (measured_at), not when it arrived.
    placement = placement_at(session, device.id, measured)

    t = body.t
    h = body.h
    if t is not None:
        t = round(t + device.temperature_offset, 2)
    if h is not None and device.has_humidity:
        h = round(min(100.0, max(0.0, h + device.humidity_offset)), 2)
    elif h is not None and not device.has_humidity:
        h = None

    session.add(Reading(
        device_id=device.id,
        reading_id=body.reading_id,
        measured_at=measured,
        received_at=now,
        temperature_raw=body.t,
        humidity_raw=body.h,
        battery_voltage=body.battery_voltage,
        battery_percentage=body.battery_percentage,
        wifi_rssi=body.wifi_rssi,
        uptime_seconds=body.uptime_seconds,
        firmware_version=body.firmware_version,
        room_id=placement.room_id if placement else None,
        placement_id=placement.id if placement else None,
    ))
    device.last_seen_at = max(device.last_seen_at or now, now)
    if body.firmware_version:
        device.firmware_version = body.firmware_version
        from .provisioning import observe_firmware
        observe_firmware(device, body.firmware_version)
    return True


def placement_at(session, device_id: str, at: datetime) -> Placement | None:
    """Placement interval containing `at`: valid_from <= at < valid_to (valid_to NULL = open)."""
    return session.execute(
        select(Placement)
        .where(Placement.device_id == device_id, Placement.valid_from <= at)
        .where((Placement.valid_to.is_(None)) | (Placement.valid_to > at))
        .order_by(Placement.valid_from.desc())
    ).scalars().first()


def calibrated(raw: float | None, offset: float, is_humidity: bool = False) -> float | None:
    """Calibrated value derived from raw. Raw readings are never overwritten."""
    if raw is None:
        return None
    v = raw + offset
    return round(min(100.0, max(0.0, v)), 2) if is_humidity else round(v, 2)


def create_device_key(session: Session, device: Device) -> str:
    """Creates a new credential. The plain key is returned once and never stored."""
    key = new_device_key()
    session.add(DeviceCredential(device_id=device.id, key_hash=hash_key(key), key_prefix=key[:6]))
    return key


def revoke_all(session: Session, device: Device) -> int:
    now = datetime.now(UTC).replace(tzinfo=None)
    n = 0
    for cred in device.credentials:
        if cred.revoked_at is None:
            cred.revoked_at = now
            n += 1
    return n
