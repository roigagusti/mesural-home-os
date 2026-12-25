"""Device enrolment, key rotation, configuration and authorised firmware updates.

Trust model (details in docs/provisioning.md):
- The device generates its own secret key on first boot and only sends SHA-256(key) to the server.
  The server never sees or generates a device key for a new device.
- A pairing is claimed by a logged-in panel user. Only a claimed pairing gives a device an identity.
- Key rotation is requested by the panel but performed by the device. The new key stays "pending" until the
  device confirms it with a successful call, and the old key stays valid until then, so a device cannot be locked out.
- Firmware updates are offered only when the panel explicitly sets a target version for a device. A target must be an
  authorised release of the device's own hardware profile, and the device verifies SHA-256 before activating it.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import secrets
import shutil
import struct
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .ingest import DEVICE_ID_RE, IngestError, authenticate_device, hash_key
from .models import Device, DeviceCredential, DevicePairing, FirmwareRelease, Placement

log = logging.getLogger("mesural")

PAIRING_TTL = timedelta(hours=24)
HEX64 = re.compile(r"^[0-9a-f]{64}$")
HEX32 = re.compile(r"^[0-9a-f]{32}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
FILE_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,158}\.bin$")
VERSION_RE = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+$")
UPDATE_STATES = ("requested", "downloading", "installing", "completed", "failed")


@dataclass(frozen=True)
class Profile:
    id: str
    name: str
    mcu: str
    sensor: str
    has_humidity: bool
    min_interval_seconds: int
    default_gpio: int
    firmware_built: bool  # true only when a compiled, verified firmware exists for this profile


# The catalogue is intentionally small. Only profiles with a compiled and tested firmware are marked built.
PROFILES: dict[str, Profile] = {
    "esp32-dht22-gpio4": Profile(
        id="esp32-dht22-gpio4", name="ESP32 + DHT22", mcu="ESP32", sensor="DHT22",
        has_humidity=True, min_interval_seconds=30, default_gpio=4, firmware_built=True,
    ),
}


class ProvisioningError(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _profile(profile_id: str) -> Profile:
    p = PROFILES.get(profile_id)
    if p is None:
        raise ProvisioningError(422, "unknown hardware profile")
    return p


# ---- enrolment ---------------------------------------------------------------

def enroll(s: Session, body: dict) -> dict:
    """Device side, unauthenticated: registers a pending pairing. Idempotent for the same key hash."""
    pairing_id = str(body.get("pairing_id", ""))
    key_hash = str(body.get("key_hash", ""))
    profile_id = str(body.get("profile_id", ""))
    if not HEX32.match(pairing_id) or not HEX64.match(key_hash):
        raise ProvisioningError(422, "invalid pairing payload")
    _profile(profile_id)
    fw = body.get("firmware_version")
    now = _now()
    row = s.get(DevicePairing, pairing_id)
    if row is not None:
        if row.key_hash != key_hash or row.profile_id != profile_id:
            raise ProvisioningError(409, "pairing already exists with different data")
        if row.claimed_device_id is None and row.expires_at < now:
            row.expires_at = now + PAIRING_TTL  # the device is still there and still waiting: renew
            s.commit()
        return {"status": "pending"}
    s.add(DevicePairing(pairing_id=pairing_id, key_hash=key_hash, profile_id=profile_id,
                        firmware_version=str(fw)[:32] if fw else None, created_at=now,
                        expires_at=now + PAIRING_TTL))
    s.commit()
    return {"status": "pending"}


def _pairing_for_key(s: Session, pairing_id: str, key: str | None) -> DevicePairing:
    if not key or not HEX32.match(pairing_id):
        raise ProvisioningError(401, "unauthorized")
    row = s.get(DevicePairing, pairing_id)
    if row is None or not secrets_equal(row.key_hash, hash_key(key)):
        raise ProvisioningError(401, "unauthorized")
    return row


def secrets_equal(a: str, b: str) -> bool:
    return secrets.compare_digest(a, b)


def pairing_status(s: Session, pairing_id: str, key: str | None, ingest_base: str) -> dict:
    """Device side: polls until a panel user claims the pairing, then returns its identity (no secrets)."""
    row = _pairing_for_key(s, pairing_id, key)
    if row.claimed_device_id is None:
        if row.expires_at < _now():
            return {"status": "expired"}
        return {"status": "pending"}
    return {"status": "claimed", "device_id": row.claimed_device_id,
            "ingest_url": f"{ingest_base.rstrip('/')}/ingest/{row.claimed_device_id}"}


# ---- panel: claim -----------------------------------------------------------

def claim(s: Session, body: dict, device_dict_fn) -> dict:
    """Panel side: binds a pending pairing to a device. Re-claiming an existing device id is the recovery path:
    it keeps the device, its history and its placements, and only replaces the key."""
    pairing_id = str(body.get("pairing_id", ""))
    device_id = str(body.get("device_id", ""))
    if not HEX32.match(pairing_id) or not DEVICE_ID_RE.match(device_id):
        raise ProvisioningError(422, "invalid claim payload")
    row = s.get(DevicePairing, pairing_id)
    if row is None or row.claimed_device_id is not None:
        raise ProvisioningError(404, "pairing not found or already claimed")
    if row.expires_at < _now():
        raise ProvisioningError(410, "pairing expired: restart the device setup")
    # Reserve the pairing atomically: only one concurrent claim can change claimed_device_id from NULL. A second
    # claim sees zero rows updated and is refused before it writes anything else.
    reserved = s.execute(
        update(DevicePairing)
        .where(DevicePairing.pairing_id == pairing_id, DevicePairing.claimed_device_id.is_(None))
        .values(claimed_device_id=device_id, claimed_at=_now())
    )
    if reserved.rowcount != 1:
        s.rollback()
        raise ProvisioningError(404, "pairing not found or already claimed")
    try:
        return _claim_reserved(s, row, device_id, body, device_dict_fn)
    except IntegrityError as e:
        s.rollback()
        raise ProvisioningError(409, "device or key already exists") from e


def _claim_reserved(s: Session, row: DevicePairing, device_id: str, body: dict, device_dict_fn) -> dict:
    d = s.get(Device, device_id)
    if d is None:
        name = str(body.get("name", "")).strip()
        if not name:
            raise ProvisioningError(422, "name is required for a new device")
        try:
            interval = int(body.get("interval_seconds") or 60)
        except (TypeError, ValueError):
            raise ProvisioningError(422, "interval_seconds must be an integer") from None
        if not 30 <= interval <= 86400:
            raise ProvisioningError(422, "interval_seconds must be between 30 and 86400")
        d = Device(id=device_id, name=name[:120], device_type="ESP32", sensor_type="DHT22",
                   color=str(body.get("color") or "#0a84ff"), profile_id=row.profile_id,
                   expected_interval_seconds=interval)
        s.add(d)
        s.flush()
        s.add(Placement(device_id=d.id, valid_from=_now(), is_exterior=False))
    else:
        if d.profile_id != row.profile_id:
            raise ProvisioningError(409, "hardware profile does not match the existing device")
        for cred in d.credentials:
            if cred.revoked_at is None:
                cred.revoked_at = _now()
    s.add(DeviceCredential(device_id=device_id, key_hash=row.key_hash, key_prefix=row.key_hash[:6]))
    d.rotation_requested = False
    s.commit()
    return {"device": device_dict_fn(s, d)}


def firmware_allowed_for_device(device: Device, version: str) -> bool:
    """A device may download only the release the panel has targeted for it, never any other authorised release."""
    return device.target_firmware_version is not None and device.target_firmware_version == version


# ---- device: configuration, rotation, status ---------------------------------

def device_config(s: Session, device: Device, ingest_base: str) -> dict:
    target = None
    if device.target_firmware_version:
        rel = s.get(FirmwareRelease, (device.profile_id, device.target_firmware_version))
        if rel is not None and not rel.withdrawn:
            target = {"version": rel.version,
                      "url": f"{ingest_base.rstrip('/')}/device/v1/{device.id}/firmware/{rel.version}.bin",
                      "sha256": rel.sha256, "size_bytes": rel.size_bytes, "profile_id": rel.profile_id}
    return {"device_id": device.id, "ingest_url": f"{ingest_base.rstrip('/')}/ingest/{device.id}",
            "interval_seconds": device.expected_interval_seconds,
            "rotation_requested": bool(device.rotation_requested),
            "firmware": {"profile_id": device.profile_id, "target": target}}


def rotate(s: Session, device: Device, new_key_hash: str) -> None:
    """Device side: adds a pending key. The current key keeps working until the new one is confirmed."""
    if not HEX64.match(new_key_hash):
        raise ProvisioningError(422, "invalid key hash")
    if s.execute(select(DeviceCredential).where(DeviceCredential.key_hash == new_key_hash)).first():
        raise ProvisioningError(409, "key hash already in use")
    s.add(DeviceCredential(device_id=device.id, key_hash=new_key_hash, key_prefix=new_key_hash[:6], pending=True))
    device.rotation_requested = False
    s.commit()


def confirm_rotation(s: Session, device: Device, key: str | None) -> None:
    """Device side: after a pending key works, promote it and revoke every other key of the device."""
    presented = hash_key(key) if key else ""
    new = None
    for cred in device.credentials:
        if cred.revoked_at is None and cred.pending and secrets.compare_digest(cred.key_hash, presented):
            new = cred
    if new is None:
        # Strict: only a key that is still pending can be confirmed. A device that lost power after a confirmation
        # learns from its next accepted reading that the promoted key works (see the firmware's on_ingest_status).
        raise ProvisioningError(401, "unauthorized")
    now = _now()
    for cred in device.credentials:
        if cred is not new and cred.revoked_at is None:
            cred.revoked_at = now
    new.pending = False
    s.commit()


def request_rotation(s: Session, device: Device) -> None:
    device.rotation_requested = True
    s.commit()


def device_status(s: Session, device: Device, state: str, version: str | None, detail: str | None) -> None:
    """Device side: reports a step it really performed. 'completed' is never reported by the device; the server
    derives it from a reading with the target version."""
    if state not in ("downloading", "installing", "failed"):
        raise ProvisioningError(422, "invalid state")
    if device.update_state not in ("requested", "downloading", "installing"):
        return  # no active update: ignore stale reports
    device.update_state = state
    device.update_state_at = _now()
    device.update_detail = (detail or "")[:120] or None
    s.commit()


def observe_firmware(device: Device, reported_version: str | None) -> None:
    """Called on every authenticated reading. Marks an update completed only when the reported version matches."""
    if device.target_firmware_version and reported_version == device.target_firmware_version:
        device.update_state = "completed"
        device.update_state_at = _now()
        device.update_detail = None
        device.target_firmware_version = None


# ---- panel: updates -----------------------------------------------------------

def request_update(s: Session, device: Device, version: str) -> None:
    if device.device_type == "Apple Home":
        raise ProvisioningError(422, "Apple Home does not use Mesural firmware")
    if not VERSION_RE.match(version):
        raise ProvisioningError(422, "invalid version")
    rel = s.get(FirmwareRelease, (device.profile_id, version))
    if rel is None or rel.withdrawn:
        raise ProvisioningError(422, "firmware is not an authorised release for this hardware profile")
    if device.firmware_version == version:
        raise ProvisioningError(409, "device already runs this version")
    device.target_firmware_version = version
    device.update_state = "requested"
    device.update_state_at = _now()
    device.update_detail = None
    s.commit()


def cancel_update(s: Session, device: Device) -> None:
    device.target_firmware_version = None
    device.update_state = None
    device.update_state_at = None
    device.update_detail = None
    s.commit()


# ---- firmware catalogue ---------------------------------------------------------

def _sha256_file(path: Path) -> str | None:
    if not path.is_file():
        return None
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _ensure_stored(source: Path, target: Path, sha: str) -> bool:
    """Makes sure the persistent store holds the bytes that the release record pins. Never stores unverified bytes."""
    if _sha256_file(target) == sha:
        return True
    if _sha256_file(source) != sha:
        return False
    if source.resolve() == target.resolve():
        return True
    tmp = target.with_name(target.name + ".tmp")
    shutil.copyfile(source, tmp)
    os.replace(tmp, target)  # atomic on the same volume: a power cut leaves the old file or the new one, never half
    return True


def load_firmware_releases(s: Session, source: Path, store: Path | None = None) -> list[str]:
    """Records released firmware from a packaged manifest and keeps a copy of each image in the persistent store.

    Releases are IMMUTABLE. A version already recorded keeps the checksum it was published with: a later image that
    carries different bytes under the same version is refused and logged, never silently swapped in. Images are
    copied into `store` (on the data volume), so a release stays downloadable after a deployment that no longer
    packages it. Every file must match its manifest checksum and carry its own identity marker.
    """
    manifest_path = source / "manifest.json"
    if not manifest_path.is_file():
        return []
    store = store or source
    store.mkdir(parents=True, exist_ok=True)
    entries = json.loads(manifest_path.read_text(encoding="utf-8"))
    loaded: list[str] = []
    for e in entries:
        profile_id, version = str(e["profile_id"]), str(e["version"])
        sha, file_name = str(e["sha256"]).lower(), str(e["file"])
        if profile_id not in PROFILES or not VERSION_RE.match(version) or not SHA256_RE.match(sha):
            continue
        if not FILE_RE.match(file_name):
            continue
        path = source / file_name
        if not path.is_file() or path.resolve().parent != source.resolve():
            continue
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != sha or len(data) != int(e["size_bytes"]):
            continue
        # The image must carry its own identity for this profile and version (written at build time). This ties
        # the manifest entry to the binary it describes, independently of the version string in the manifest.
        if f"MESURAL-FW|{profile_id}|{version}|END".encode() not in data:
            continue
        factory_name = e.get("factory_file")
        factory_sha = str(e.get("factory_sha256", "")).lower() or None
        if factory_name:
            fpath = source / str(factory_name)
            if (not FILE_RE.match(str(factory_name)) or not fpath.is_file() or factory_sha is None
                    or _sha256_file(fpath) != factory_sha):
                continue  # a release is authorised only with both of its images verified
        row = s.get(FirmwareRelease, (profile_id, version))
        if row is not None:
            if row.sha256 != sha or (row.factory_sha256 or None) != factory_sha:
                log.error("release %s@%s differs from the one already published: refused (releases are immutable)",
                          profile_id, version)
                continue
        else:
            row = FirmwareRelease(profile_id=profile_id, version=version, sha256=sha, size_bytes=len(data),
                                  file_name=file_name, factory_file_name=str(factory_name) if factory_name else None,
                                  factory_sha256=factory_sha, changelog=str(e.get("changelog", ""))[:4000])
            s.add(row)
        if not _ensure_stored(path, store / file_name, sha):
            continue
        if factory_name and not _ensure_stored(source / str(factory_name), store / str(factory_name), factory_sha):
            continue
        loaded.append(f"{profile_id}@{version}")
    s.commit()
    return loaded


def factory_file(s: Session, directory: Path, profile_id: str, version: str) -> Path | None:
    """Path of a released factory image, only if the stored bytes still match the checksum pinned at publication."""
    rel = s.get(FirmwareRelease, (profile_id, version))
    if rel is None or rel.withdrawn or not rel.factory_file_name or not rel.factory_sha256:
        return None
    path = directory / rel.factory_file_name
    return path if _sha256_file(path) == rel.factory_sha256 else None


# ---- USB update that keeps the device's identity and Wi-Fi ----------------------------------------------------------
#
# The factory image covers the whole flash, including the NVS partition (device key, pairing, Wi-Fi). Flashing it over a
# board that is already installed would erase all of that. The update parts below write only the bootloader and the
# partition table, an erased OTA-data partition (so the bootloader starts the OTA app slot) and the application. NVS,
# phy_init and the second OTA slot are never touched. Every byte comes from a file whose checksum is pinned in the DB.

PARTITION_TABLE_OFFSET = 0x8000
BOOTLOADER_OFFSET = 0x1000
UPDATE_PARTS = ("boot", "otadata", "app")


def partition_layout(image: bytes) -> dict[str, tuple[int, int]]:
    """Roles -> (offset, size) from the ESP-IDF partition table inside a full image.

    Roles come from the partition TYPE and SUBTYPE, not from names: the names used by ESPHome ("app0", "nvs", ...)
    are not guaranteed to match ESP-IDF's defaults.
    """
    by_type = {(0x01, 0x00): "otadata", (0x01, 0x02): "nvs", (0x00, 0x10): "ota_0", (0x00, 0x11): "ota_1"}
    layout: dict[str, tuple[int, int]] = {}
    for off in range(PARTITION_TABLE_OFFSET, PARTITION_TABLE_OFFSET + 0x1000, 32):
        magic, ptype, subtype, p_off, p_size, _name, _flags = struct.unpack_from("<HBBII16sI", image, off)
        if magic in (0xFFFF, 0xEBEB):
            break  # erased entry, or the MD5 entry that closes the table
        if magic != 0x50AA:
            raise ValueError("partition table is not valid")
        role = by_type.get((ptype, subtype))
        if role:
            layout[role] = (p_off, p_size)
    for required in ("nvs", "otadata", "ota_0"):
        if required not in layout:
            raise ValueError(f"partition {required} missing")
    return layout


def update_manifest(s: Session, directory: Path, profile_id: str, version: str) -> list[dict] | None:
    """ESP Web Tools parts for an in-place update. None when the release or its factory image is not authorised."""
    factory = factory_file(s, directory, profile_id, version)
    if factory is None:
        return None
    layout = partition_layout(factory.read_bytes())
    if layout["nvs"][0] < BOOTLOADER_OFFSET + 0x8000:
        raise ValueError("unexpected layout: the boot region overlaps NVS")
    return [
        {"part": "boot", "offset": BOOTLOADER_OFFSET},
        {"part": "otadata", "offset": layout["otadata"][0]},
        {"part": "app", "offset": layout["ota_0"][0]},
    ]


def update_part(s: Session, directory: Path, profile_id: str, version: str, part: str) -> bytes | None:
    if part not in UPDATE_PARTS:
        return None
    factory = factory_file(s, directory, profile_id, version)
    if factory is None:
        return None
    data = factory.read_bytes()
    layout = partition_layout(data)
    if part == "boot":
        return data[BOOTLOADER_OFFSET:PARTITION_TABLE_OFFSET + 0x1000]
    if part == "otadata":
        return b"\xff" * layout["otadata"][1]  # erased: no valid OTA selection, the bootloader starts ota_0
    app = firmware_file(s, directory, profile_id, version)
    return app.read_bytes() if app is not None else None


def firmware_file(s: Session, directory: Path, profile_id: str, version: str) -> Path | None:
    """Path of a released OTA image, only if the stored bytes still match the checksum pinned at publication."""
    rel = s.get(FirmwareRelease, (profile_id, version))
    if rel is None or rel.withdrawn:
        return None
    path = directory / rel.file_name
    return path if _sha256_file(path) == rel.sha256 else None



def authenticate_device_key(s: Session, device_id: str, key: str | None) -> Device:
    try:
        return authenticate_device(s, device_id, key)
    except IngestError as e:
        raise ProvisioningError(e.status, e.detail) from e
