from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    JSON, Boolean, DateTime, Float, ForeignKey, Index, Integer, LargeBinary, String, Text, UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def utcnow() -> datetime:
    from datetime import UTC
    return datetime.now(UTC).replace(tzinfo=None)  # stored naive UTC


class PlanImage(Base):
    """The installation's private plan, backed up atomically with its SQLite geometry."""
    __tablename__ = "plan_images"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    data: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    width: Mapped[int] = mapped_column(Integer)
    height: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))


class Room(Base):
    __tablename__ = "rooms"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)  # stable svg id, e.g. "sala"
    name: Mapped[str] = mapped_column(String(120))
    polygon: Mapped[list | None] = mapped_column(JSON, nullable=True)  # [[x,y],...] normalised 0..1
    area_m2_manual: Mapped[float | None] = mapped_column(Float, nullable=True)  # explicit override
    ceiling_height_m: Mapped[float | None] = mapped_column(Float, nullable=True)  # never invented


class Device(Base):
    __tablename__ = "devices"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)  # e.g. "example-node"
    name: Mapped[str] = mapped_column(String(120))
    device_type: Mapped[str] = mapped_column(String(32), default="ESP32")  # ESP32 | ESP8266 | Apple Home
    sensor_type: Mapped[str] = mapped_column(String(32), default="DHT22")  # DHT22 | MCP9700 | other
    measurement_type: Mapped[str] = mapped_column(String(32), default="ambient_interior")
    room_id: Mapped[str | None] = mapped_column(ForeignKey("rooms.id"), nullable=True)
    position_x: Mapped[float | None] = mapped_column(Float, nullable=True)  # normalised 0..1 of plan width
    position_y: Mapped[float | None] = mapped_column(Float, nullable=True)  # normalised 0..1 of plan height
    position_height_m: Mapped[float | None] = mapped_column(Float, nullable=True)  # above finished floor
    color: Mapped[str] = mapped_column(String(16), default="#0a84ff")
    installation_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    firmware_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    expected_interval_seconds: Mapped[int] = mapped_column(Integer, default=60)
    temperature_offset: Mapped[float] = mapped_column(Float, default=0.0)
    humidity_offset: Mapped[float] = mapped_column(Float, default=0.0)
    has_humidity: Mapped[bool] = mapped_column(Boolean, default=True)
    is_exterior: Mapped[bool] = mapped_column(Boolean, default=False)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    # Hardware profile (catalogue key). Firmware updates must match it.
    profile_id: Mapped[str] = mapped_column(String(32), default="esp32-dht22-gpio4")
    # Remote update state. The target is set only by an explicit panel confirmation.
    target_firmware_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    update_state: Mapped[str | None] = mapped_column(String(16), nullable=True)
    update_state_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    update_detail: Mapped[str | None] = mapped_column(String(120), nullable=True)
    # Set by the panel; the device rotates its own key on its next configuration check.
    rotation_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)
    credentials: Mapped[list[DeviceCredential]] = relationship(back_populates="device", cascade="all, delete-orphan")
    placements: Mapped[list[Placement]] = relationship(back_populates="device", cascade="all, delete-orphan")


class DeviceCredential(Base):
    """Only the SHA-256 hash of the device key is stored."""
    __tablename__ = "device_credentials"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    device_id: Mapped[str] = mapped_column(ForeignKey("devices.id", ondelete="CASCADE"), index=True)
    key_hash: Mapped[str] = mapped_column(String(64), unique=True)
    key_prefix: Mapped[str] = mapped_column(String(12))  # for display only
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # A key created by a rotation stays pending until the device confirms it with a successful call.
    pending: Mapped[bool] = mapped_column(Boolean, default=False)
    device: Mapped[Device] = relationship(back_populates="credentials")


class DevicePairing(Base):
    """First-boot enrolment. The device generates its own key and sends only its SHA-256 hash."""
    __tablename__ = "device_pairings"
    pairing_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    key_hash: Mapped[str] = mapped_column(String(64))
    profile_id: Mapped[str] = mapped_column(String(32))
    firmware_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    claimed_device_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class FirmwareRelease(Base):
    """An authorised firmware build. Only rows loaded from the packaged, checksummed manifest exist."""
    __tablename__ = "firmware_releases"
    profile_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    version: Mapped[str] = mapped_column(String(32), primary_key=True)
    sha256: Mapped[str] = mapped_column(String(64))
    size_bytes: Mapped[int] = mapped_column(Integer)
    file_name: Mapped[str] = mapped_column(String(160))
    factory_file_name: Mapped[str | None] = mapped_column(String(160), nullable=True)
    factory_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    changelog: Mapped[str] = mapped_column(Text, default="")
    published_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    withdrawn: Mapped[bool] = mapped_column(Boolean, default=False)


class Placement(Base):
    """Location history: which room/position a device occupied from `valid_from` on."""
    __tablename__ = "placements"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    device_id: Mapped[str] = mapped_column(ForeignKey("devices.id", ondelete="CASCADE"), index=True)
    room_id: Mapped[str | None] = mapped_column(ForeignKey("rooms.id"), nullable=True)
    position_x: Mapped[float | None] = mapped_column(Float, nullable=True)
    position_y: Mapped[float | None] = mapped_column(Float, nullable=True)
    height_m: Mapped[float | None] = mapped_column(Float, nullable=True)
    is_exterior: Mapped[bool] = mapped_column(Boolean, default=False)
    room_manual: Mapped[bool] = mapped_column(Boolean, default=False)  # user overrode automatic room detection
    location_description: Mapped[str | None] = mapped_column(Text, nullable=True)
    valid_from: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    valid_to: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    device: Mapped[Device] = relationship(back_populates="placements")
    __table_args__ = (Index("ix_placements_device_from", "device_id", "valid_from"),)


class Reading(Base):
    """Raw, uncalibrated reading as received. Calibrated values are derived at query time."""
    __tablename__ = "readings"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    device_id: Mapped[str] = mapped_column(ForeignKey("devices.id", ondelete="CASCADE"))
    reading_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    measured_at: Mapped[datetime] = mapped_column(DateTime)  # UTC naive
    received_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    temperature_raw: Mapped[float | None] = mapped_column(Float, nullable=True)
    humidity_raw: Mapped[float | None] = mapped_column(Float, nullable=True)
    battery_voltage: Mapped[float | None] = mapped_column(Float, nullable=True)
    battery_percentage: Mapped[int | None] = mapped_column(Integer, nullable=True)
    wifi_rssi: Mapped[int | None] = mapped_column(Integer, nullable=True)
    uptime_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    firmware_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # snapshot of placement at measurement time, so history stays correct after moves
    room_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    placement_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    __table_args__ = (
        UniqueConstraint("device_id", "reading_id", name="uq_reading_device_reading_id"),
        Index("ix_readings_device_measured", "device_id", "measured_at"),
        Index("ix_readings_measured", "measured_at"),
    )


class Setting(Base):
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict] = mapped_column(JSON)


class AuditEvent(Base):
    __tablename__ = "audit_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    action: Mapped[str] = mapped_column(String(64))
    detail: Mapped[str] = mapped_column(Text, default="")


class PanelSession(Base):
    """Server-side record of a panel login; logout or expiry invalidates the cookie."""
    __tablename__ = "panel_sessions"
    sid: Mapped[str] = mapped_column(String(64), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime)
    expires_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class OAuthClient(Base):
    """Dynamically registered MCP client (RFC 7591). Public clients only: PKCE, no client secret."""
    __tablename__ = "oauth_clients"
    client_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    client_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    redirect_uris: Mapped[list] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime)


class OAuthCode(Base):
    """Authorization code; stored as SHA-256 hash, single use, short lived."""
    __tablename__ = "oauth_codes"
    code_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    client_id: Mapped[str] = mapped_column(String(64))
    redirect_uri: Mapped[str] = mapped_column(String(500))
    code_challenge: Mapped[str] = mapped_column(String(128))
    scope: Mapped[str] = mapped_column(String(200))
    resource: Mapped[str] = mapped_column(String(500))
    family_id: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class OAuthToken(Base):
    """Opaque access and refresh tokens, stored as SHA-256 hashes. Refresh tokens rotate within a family."""
    __tablename__ = "oauth_tokens"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    kind: Mapped[str] = mapped_column(String(16))  # access | refresh
    client_id: Mapped[str] = mapped_column(String(64), index=True)
    scope: Mapped[str] = mapped_column(String(200))
    resource: Mapped[str] = mapped_column(String(500))
    family_id: Mapped[str] = mapped_column(String(64), index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime)
