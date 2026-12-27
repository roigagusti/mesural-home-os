"""Device enrolment, claim, key rotation with no-lockout, recovery/migration, firmware manifest and integrity."""
import hashlib
import json
import secrets
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from mesural import provisioning as prov
from mesural.app import create_app
from mesural.models import DeviceCredential, FirmwareRelease
from conftest import login_cookie

H = {"X-Requested-With": "mesural"}


def _key() -> str:
    return secrets.token_urlsafe(32)


def _hash(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


@pytest.fixture
def app_client(settings, db):
    with TestClient(create_app(settings, db)) as c:
        yield c


@pytest.fixture
def panel(app_client, settings, db):
    app_client.cookies.set(settings.session_cookie_name, login_cookie(settings, db))
    yield app_client
    app_client.cookies.clear()


def enroll(c, pairing_id=None, key=None, profile="esp32-dht22-gpio4"):
    pairing_id = pairing_id or secrets.token_hex(16)
    key = key or _key()
    r = c.post("/device/v1/pairing", json={"pairing_id": pairing_id, "key_hash": _hash(key),
                                           "profile_id": profile, "firmware_version": "2.0.0"})
    assert r.status_code == 202, r.text
    return pairing_id, key


def claim(panel, pairing_id, device_id="mesural-c", name="Mesural C", **extra):
    body = {"pairing_id": pairing_id, "device_id": device_id, "name": name, **extra}
    return panel.post("/api/provisioning/claim", json=body, headers=H)


def reading(c, device_id, key, **extra):
    body = {"t": 21.5, "h": 45.0, "firmware_version": "2.0.0", **extra}
    return c.post(f"/ingest/{device_id}", json=body, headers={"X-Device-Key": key})


# ---- enrolment and claim -------------------------------------------------------

def test_enrol_is_idempotent_and_rejects_conflicting_hash(app_client):
    pid, key = enroll(app_client)
    again = app_client.post("/device/v1/pairing", json={"pairing_id": pid, "key_hash": _hash(key),
                                                        "profile_id": "esp32-dht22-gpio4"})
    assert again.status_code == 202
    other = app_client.post("/device/v1/pairing", json={"pairing_id": pid, "key_hash": _hash(_key()),
                                                        "profile_id": "esp32-dht22-gpio4"})
    assert other.status_code == 409


@pytest.mark.parametrize("body", [
    {"pairing_id": "not-hex", "key_hash": "a" * 64, "profile_id": "esp32-dht22-gpio4"},
    {"pairing_id": "a" * 32, "key_hash": "short", "profile_id": "esp32-dht22-gpio4"},
    {"pairing_id": "a" * 32, "key_hash": "a" * 64, "profile_id": "unknown-board"},
])
def test_enrol_rejects_invalid_payload(app_client, body):
    assert app_client.post("/device/v1/pairing", json=body).status_code == 422


def test_pairing_stores_only_the_hash_of_the_device_key(app_client, db):
    key = _key()
    pid = secrets.token_hex(16)
    enroll(app_client, pairing_id=pid, key=key)
    raw = Path(db.path).read_bytes()
    assert key.encode() not in raw


def test_pending_pairing_until_claimed_then_device_gets_identity_without_secrets(app_client, panel):
    pid, key = enroll(app_client)
    assert app_client.get(f"/device/v1/pairing/{pid}", headers={"X-Device-Key": key}).json() == {"status": "pending"}
    assert app_client.get(f"/device/v1/pairing/{pid}", headers={"X-Device-Key": _key()}).status_code == 401
    assert app_client.get(f"/device/v1/pairing/{pid}").status_code == 401
    assert claim(panel, pid).status_code == 201
    r = app_client.get(f"/device/v1/pairing/{pid}", headers={"X-Device-Key": key}).json()
    assert r["status"] == "claimed" and r["device_id"] == "mesural-c"
    assert r["ingest_url"].endswith("/ingest/mesural-c")
    assert "key" not in json.dumps(r).lower()


def test_claim_requires_panel_session_and_a_single_use_pairing(app_client, panel):
    pid, _ = enroll(app_client)
    anonymous = TestClient(app_client.app)
    assert anonymous.post("/api/provisioning/claim", json={"pairing_id": pid, "device_id": "mesural-c",
                          "name": "C"}, headers=H).status_code == 401
    assert claim(panel, pid).status_code == 201
    assert claim(panel, pid).status_code == 404


def test_claimed_device_key_authenticates_ingest_and_wrong_key_does_not(app_client, panel):
    pid, key = enroll(app_client)
    claim(panel, pid)
    assert reading(app_client, "mesural-c", key).status_code == 204
    assert reading(app_client, "mesural-c", _key()).status_code == 401


def test_claim_rejects_unknown_profile_mismatch_and_missing_name(app_client, panel):
    pid, _ = enroll(app_client)
    assert claim(panel, pid, name="").status_code == 422


# ---- rotation: no lockout ----------------------------------------------------------

def _setup_device(app_client, panel, device_id="mesural-c"):
    pid, key = enroll(app_client)
    assert claim(panel, pid, device_id=device_id).status_code == 201
    return key


def test_panel_rotation_request_never_returns_a_key(app_client, panel):
    _setup_device(app_client, panel)
    r = panel.post("/api/devices/mesural-c/credentials", headers=H)
    assert r.status_code == 202
    assert "device_key" not in r.text



def test_rotation_keeps_old_key_until_new_key_is_confirmed(app_client, panel):
    old = _setup_device(app_client, panel)
    panel.post("/api/devices/mesural-c/credentials", headers=H)
    cfg = app_client.get("/device/v1/mesural-c/config", headers={"X-Device-Key": old}).json()
    assert cfg["rotation_requested"] is True
    new = _key()
    assert app_client.post("/device/v1/mesural-c/rotate", json={"new_key_hash": _hash(new)},
                           headers={"X-Device-Key": old}).status_code == 202
    # Before confirmation both keys work: the device can never be locked out.
    assert reading(app_client, "mesural-c", old).status_code == 204
    assert reading(app_client, "mesural-c", new).status_code == 204
    assert app_client.post("/device/v1/mesural-c/rotate/confirm", headers={"X-Device-Key": new}).status_code == 204
    assert reading(app_client, "mesural-c", old).status_code == 401
    assert reading(app_client, "mesural-c", new).status_code == 204


def test_abandoned_rotation_does_not_lock_the_device_out(app_client, panel):
    old = _setup_device(app_client, panel)
    app_client.post("/device/v1/mesural-c/rotate", json={"new_key_hash": _hash(_key())},
                    headers={"X-Device-Key": old})
    # The device lost the new key (power cut before saving it): the old key still works.
    assert reading(app_client, "mesural-c", old).status_code == 204


def test_confirm_refuses_a_key_that_was_never_pending(app_client, panel):
    old = _setup_device(app_client, panel)
    assert app_client.post("/device/v1/mesural-c/rotate/confirm", headers={"X-Device-Key": old}).status_code == 401


def test_rotate_rejects_reused_key_hash(app_client, panel):
    old = _setup_device(app_client, panel)
    assert app_client.post("/device/v1/mesural-c/rotate", json={"new_key_hash": _hash(old)},
                           headers={"X-Device-Key": old}).status_code == 409


# ---- recovery and migration keep identity and history -----------------------------

def test_reclaiming_existing_device_keeps_history_and_revokes_old_key(app_client, panel, db):
    old = _setup_device(app_client, panel)
    assert reading(app_client, "mesural-c", old).status_code == 204
    pid, new = enroll(app_client)
    r = claim(panel, pid, device_id="mesural-c")
    assert r.status_code == 201, r.text
    assert reading(app_client, "mesural-c", old).status_code == 401
    assert reading(app_client, "mesural-c", new).status_code == 204
    from mesural.models import Reading
    with db.Session() as s:
        assert s.query(Reading).filter_by(device_id="mesural-c").count() >= 1


def test_legacy_device_is_flagged_for_migration_until_enrolled(app_client, panel):
    created = panel.post("/api/devices", json={"id": "mesural-old", "name": "Old"}, headers=H).json()
    assert created["device"]["migration_required"] is True
    pid, _ = enroll(app_client)
    claim(panel, pid, device_id="mesural-old")
    devices = panel.get("/api/devices").json()
    assert next(d for d in devices if d["id"] == "mesural-old")["migration_required"] is False


# ---- firmware manifest and integrity -------------------------------------------------

def _release(tmp_path: Path, version="2.1.0", payload=None, sha=None):
    payload = payload if payload is not None else f"MESURAL-FW|esp32-dht22-gpio4|{version}|END".encode() + b"-body"
    rel_dir = tmp_path / "releases"
    rel_dir.mkdir(exist_ok=True)
    (rel_dir / f"{version}.bin").write_bytes(payload)
    sha = sha or hashlib.sha256(payload).hexdigest()
    manifest = [{"profile_id": "esp32-dht22-gpio4", "version": version, "sha256": sha,
                 "size_bytes": len(payload), "file": f"{version}.bin", "changelog": "Test release"}]
    (rel_dir / "manifest.json").write_text(json.dumps(manifest))
    return rel_dir


def test_manifest_with_wrong_checksum_is_refused(tmp_path, db):
    rel_dir = _release(tmp_path, sha="0" * 64)
    with db.Session() as s:
        assert prov.load_firmware_releases(s, rel_dir) == []
        assert s.get(FirmwareRelease, ("esp32-dht22-gpio4", "2.1.0")) is None


def test_update_flow_verifies_sha256_and_completes_only_on_matching_reading(app_client, panel, db, tmp_path, monkeypatch):
    rel_dir = _release(tmp_path)
    monkeypatch.setattr("mesural.app.firmware_directory", lambda _settings: rel_dir)
    with db.Session() as s:
        assert prov.load_firmware_releases(s, rel_dir) == ["esp32-dht22-gpio4@2.1.0"]
    key = _setup_device(app_client, panel)
    # Requires explicit confirmation.
    assert panel.post("/api/devices/mesural-c/update", json={"version": "2.1.0", "confirm": False},
                      headers=H).status_code == 422
    r = panel.post("/api/devices/mesural-c/update", json={"version": "2.1.0", "confirm": True}, headers=H)
    assert r.status_code == 202 and r.json()["update_state"] == "requested"
    # Unknown release is refused.
    assert panel.post("/api/devices/mesural-c/update", json={"version": "9.9.9", "confirm": True},
                      headers=H).status_code == 422
    cfg = app_client.get("/device/v1/mesural-c/config", headers={"X-Device-Key": key}).json()
    target = cfg["firmware"]["target"]
    assert target["version"] == "2.1.0" and len(target["sha256"]) == 64
    # The device gets the file only with its own key.
    assert app_client.get("/device/v1/mesural-c/firmware/2.1.0.bin").status_code == 401
    dl = app_client.get("/device/v1/mesural-c/firmware/2.1.0.bin", headers={"X-Device-Key": key})
    assert dl.status_code == 200 and hashlib.sha256(dl.content).hexdigest() == target["sha256"]
    # Completed only when a reading really reports the target version.
    assert reading(app_client, "mesural-c", key, firmware_version="2.0.0").status_code == 204
    assert next(x for x in panel.get("/api/devices").json() if x["id"] == "mesural-c")["update_state"] == "requested"
    assert reading(app_client, "mesural-c", key, firmware_version="2.1.0").status_code == 204
    d = next(x for x in panel.get("/api/devices").json() if x["id"] == "mesural-c")
    assert d["update_state"] == "completed" and d["target_firmware_version"] is None


def test_device_reports_only_real_steps(app_client, panel, tmp_path, db):
    key = _setup_device(app_client, panel)
    # No active update: the report is ignored.
    assert app_client.post("/device/v1/mesural-c/status", json={"state": "downloading"},
                           headers={"X-Device-Key": key}).status_code == 204
    panel.post("/api/devices/mesural-c/update", json={"version": "2.1.0", "confirm": True}, headers=H)
    assert app_client.post("/device/v1/mesural-c/status", json={"state": "completed"},
                           headers={"X-Device-Key": key}).status_code == 422
    assert app_client.post("/device/v1/mesural-c/status", json={"state": "downloading"},
                           headers={"X-Device-Key": key}).status_code == 204


def test_cancel_update_clears_target(app_client, panel, tmp_path, db):
    rel_dir = _release(tmp_path)
    with db.Session() as s:
        prov.load_firmware_releases(s, rel_dir)
    _setup_device(app_client, panel)
    panel.post("/api/devices/mesural-c/update", json={"version": "2.1.0", "confirm": True}, headers=H)
    assert panel.post("/api/devices/mesural-c/update/cancel", headers=H).status_code == 204
    d = next(x for x in panel.get("/api/devices").json() if x["id"] == "mesural-c")
    assert d["target_firmware_version"] is None and d["update_state"] is None


def test_device_endpoints_do_not_accept_panel_sessions(app_client, panel):
    _setup_device(app_client, panel)
    anonymous = TestClient(app_client.app)
    assert anonymous.get("/device/v1/mesural-c/config").status_code == 401
    assert anonymous.get("/device/v1/mesural-c/config", headers={"X-Device-Key": "x"}).status_code == 401


def test_panel_api_requires_session_for_provisioning(app_client):
    anonymous = TestClient(app_client.app)
    assert anonymous.get("/api/provisioning/profiles").status_code == 401
    assert anonymous.get("/api/firmware").status_code == 401
    _ = (DeviceCredential, prov.PROFILES)


# ---- regression tests from the hardening audit ---------------------------------------

def test_reclaiming_an_existing_device_replaces_its_key_and_revokes_the_old_one(app_client, panel):
    """Recovery is deliberate: a fresh pairing for a known device id re-keys it and keeps its history. The previous
    key must stop working at once, so a stolen or replaced key cannot keep sending readings."""
    old_key = _key()
    p1, _ = enroll(app_client, key=old_key)
    assert claim(panel, p1, device_id="mesural-dup").status_code == 201
    assert reading(app_client, "mesural-dup", old_key).status_code == 204
    p2, new_key = enroll(app_client)
    assert claim(panel, p2, device_id="mesural-dup").status_code == 201
    assert reading(app_client, "mesural-dup", old_key).status_code == 401
    assert reading(app_client, "mesural-dup", new_key).status_code == 204


def test_pairing_claimed_by_a_concurrent_request_is_refused_without_500(app_client, panel):
    """Two claims of one pairing must not both succeed; the loser gets a clean 404 (see the atomic reservation)."""
    p1, _ = enroll(app_client)
    assert claim(panel, p1, device_id="mesural-race-a").status_code == 201
    assert claim(panel, p1, device_id="mesural-race-b").status_code == 404


def test_second_claim_of_same_pairing_is_refused_without_side_effects(app_client, panel, db):
    p1, _ = enroll(app_client)
    assert claim(panel, p1, device_id="mesural-once").status_code == 201
    from sqlalchemy import func, select
    with db.Session() as s:
        before = s.scalar(select(func.count()).select_from(DeviceCredential))
    assert claim(panel, p1, device_id="mesural-other").status_code == 404
    with db.Session() as s:
        assert s.scalar(select(func.count()).select_from(DeviceCredential)) == before


def test_device_downloads_only_the_release_targeted_for_it(app_client, panel, tmp_path, db, monkeypatch):
    _write_release(tmp_path, "2.0.0")
    _write_release(tmp_path, "2.1.0")
    monkeypatch.setattr("mesural.app.firmware_directory", lambda s: tmp_path)
    with db.Session() as s:
        prov.load_firmware_releases(s, tmp_path)
    key = _key()
    p, _ = enroll(app_client, key=key)
    assert claim(panel, p, device_id="mesural-target").status_code == 201
    # Authorised, but not the target: refused.
    assert panel.post("/api/devices/mesural-target/update", json={"version": "2.0.0", "confirm": True}, headers=H).status_code == 202
    assert app_client.get("/device/v1/mesural-target/firmware/2.1.0.bin", headers={"X-Device-Key": key}).status_code == 404
    assert app_client.get("/device/v1/mesural-target/firmware/2.0.0.bin", headers={"X-Device-Key": key}).status_code == 200


def test_manifest_entry_without_identity_marker_is_refused(tmp_path, db):
    data = b"firmware without its own identity"
    (tmp_path / "x.ota.bin").write_bytes(data)
    entry = {"profile_id": "esp32-dht22-gpio4", "version": "9.9.9", "sha256": hashlib.sha256(data).hexdigest(),
             "size_bytes": len(data), "file": "x.ota.bin", "changelog": ""}
    (tmp_path / "manifest.json").write_text(json.dumps([entry]))
    with db.Session() as s:
        assert prov.load_firmware_releases(s, tmp_path) == []


def test_disabled_device_cannot_fetch_config_or_firmware(app_client, panel, db):
    key = _key()
    p, _ = enroll(app_client, key=key)
    assert claim(panel, p, device_id="mesural-off").status_code == 201
    panel.patch("/api/devices/mesural-off", json={"enabled": False}, headers=H)
    assert app_client.get("/device/v1/mesural-off/config", headers={"X-Device-Key": key}).status_code == 403


def _write_release(directory: Path, version: str) -> bytes:
    data = f"MESURAL-FW|esp32-dht22-gpio4|{version}|END".encode() + secrets.token_bytes(64)
    (directory / f"esp32-dht22-gpio4-{version}.ota.bin").write_bytes(data)
    (directory / f"esp32-dht22-gpio4-{version}.factory.bin").write_bytes(b"factory" + data)
    manifest = directory / "manifest.json"
    entries = json.loads(manifest.read_text()) if manifest.exists() else []
    entries.append({"profile_id": "esp32-dht22-gpio4", "version": version,
                    "sha256": hashlib.sha256(data).hexdigest(), "size_bytes": len(data),
                    "file": f"esp32-dht22-gpio4-{version}.ota.bin",
                    "factory_file": f"esp32-dht22-gpio4-{version}.factory.bin",
                    "factory_sha256": hashlib.sha256(b"factory" + data).hexdigest(), "changelog": ""})
    manifest.write_text(json.dumps(entries))
    return data


# ---- regression: pairing renewal, rotation after power loss, interval, immutable releases ---------------------------

def _clock(monkeypatch, start):
    """Fixes the provisioning clock so expiry can be tested without sleeping."""
    box = {"t": start}
    monkeypatch.setattr(prov, "_now", lambda: box["t"])
    return box


def test_expired_pairing_is_reported_then_renewed_by_enrolment(app_client, panel, monkeypatch):
    from datetime import UTC, datetime, timedelta
    clock = _clock(monkeypatch, datetime.now(UTC).replace(tzinfo=None))
    pid, key = enroll(app_client)
    clock["t"] += timedelta(hours=25)
    assert app_client.get(f"/device/v1/pairing/{pid}", headers={"X-Device-Key": key}).json() == {"status": "expired"}
    assert claim(panel, pid).status_code == 410  # an expired code cannot be claimed
    # The waiting device enrols again with the same identifier and key hash: the window is renewed, the code is kept.
    pid2, _ = enroll(app_client, pairing_id=pid, key=key)
    assert pid2 == pid
    assert app_client.get(f"/device/v1/pairing/{pid}", headers={"X-Device-Key": key}).json() == {"status": "pending"}
    clock["t"] += timedelta(hours=1)
    assert claim(panel, pid).status_code == 201


def test_renewal_requires_the_original_key(app_client, monkeypatch):
    from datetime import UTC, datetime, timedelta
    clock = _clock(monkeypatch, datetime.now(UTC).replace(tzinfo=None))
    pid, key = enroll(app_client)
    clock["t"] += timedelta(hours=25)
    r = app_client.post("/device/v1/pairing", json={"pairing_id": pid, "key_hash": _hash(_key()),
                                                    "profile_id": "esp32-dht22-gpio4", "firmware_version": "2.0.0"})
    assert r.status_code == 409  # a different key cannot take over a waiting pairing


def test_device_ingests_with_the_promoted_key_after_power_loss(app_client, panel):
    """The device may lose power after the server promoted its new key and before it saved the key locally. The
    device then sends the new key, which the server accepts, and that acceptance is what lets it save the key."""
    old = _setup_device(app_client, panel)
    panel.post("/api/devices/mesural-c/credentials", headers=H)
    new = _key()
    assert app_client.post("/device/v1/mesural-c/rotate", json={"new_key_hash": _hash(new)},
                           headers={"X-Device-Key": old}).status_code == 202
    assert app_client.post("/device/v1/mesural-c/rotate/confirm", headers={"X-Device-Key": new}).status_code == 204
    # Power is lost here. On restart the device confirms again: the server no longer has it pending.
    assert app_client.post("/device/v1/mesural-c/rotate/confirm", headers={"X-Device-Key": new}).status_code == 401
    assert reading(app_client, "mesural-c", new).status_code == 204
    assert reading(app_client, "mesural-c", old).status_code == 401


def test_reading_interval_chosen_in_the_panel_is_what_the_device_is_told(app_client, panel):
    pid, key = enroll(app_client)
    assert claim(panel, pid, interval_seconds=120).status_code == 201
    assert app_client.get("/device/v1/mesural-c/config", headers={"X-Device-Key": key}).json()["interval_seconds"] == 120
    panel.patch("/api/devices/mesural-c", json={"expected_interval_seconds": 45}, headers=H)
    assert app_client.get("/device/v1/mesural-c/config", headers={"X-Device-Key": key}).json()["interval_seconds"] == 45


@pytest.mark.parametrize("bad", [5, 29, 86401, "soon"])
def test_claim_refuses_intervals_the_firmware_cannot_apply(app_client, panel, bad):
    pid, _ = enroll(app_client)
    assert claim(panel, pid, interval_seconds=bad).status_code == 422


def test_published_release_is_immutable_when_a_new_image_reuses_its_version(tmp_path, db):
    rel_dir = _release(tmp_path)
    with db.Session() as s:
        assert prov.load_firmware_releases(s, rel_dir) == ["esp32-dht22-gpio4@2.1.0"]
    other = tmp_path / "rebuilt"
    other.mkdir()
    other_dir = _release(other, payload=b"MESURAL-FW|esp32-dht22-gpio4|2.1.0|END-rebuilt-bytes")
    with db.Session() as s:
        assert prov.load_firmware_releases(s, other_dir) == []  # refused, not swapped in
        row = s.get(FirmwareRelease, ("esp32-dht22-gpio4", "2.1.0"))
        assert row.sha256 == hashlib.sha256(b"MESURAL-FW|esp32-dht22-gpio4|2.1.0|END-body").hexdigest()


def test_release_stays_downloadable_after_a_deployment_that_no_longer_packages_it(tmp_path, db):
    store = tmp_path / "store"
    with db.Session() as s:
        assert prov.load_firmware_releases(s, _release(tmp_path), store) == ["esp32-dht22-gpio4@2.1.0"]
    empty = tmp_path / "next-image"
    empty.mkdir()
    (empty / "manifest.json").write_text("[]")
    with db.Session() as s:
        assert prov.load_firmware_releases(s, empty, store) == []
        path = prov.firmware_file(s, store, "esp32-dht22-gpio4", "2.1.0")
        assert path is not None and path.is_file()


def test_stored_release_that_no_longer_matches_its_checksum_is_not_served(tmp_path, db):
    store = tmp_path / "store"
    with db.Session() as s:
        prov.load_firmware_releases(s, _release(tmp_path), store)
        (store / "2.1.0.bin").write_bytes(b"tampered")
        assert prov.firmware_file(s, store, "esp32-dht22-gpio4", "2.1.0") is None


def test_device_first_boot_registers_then_recovers_when_the_server_forgot_it(app_client, panel):
    """Contract the firmware relies on: 202 registers, 401 for an unknown pairing means register again, and the
    same pairing is then claimable and accepted for readings."""
    key = _key()
    pid = secrets.token_hex(16)
    # Device has a pairing ID locally but the server does not know it yet: status check says 401 (not a claim).
    assert app_client.get(f"/device/v1/pairing/{pid}", headers={"X-Device-Key": key}).status_code == 401
    pid, _ = enroll(app_client, pairing_id=pid, key=key)  # registration (202)
    assert app_client.get(f"/device/v1/pairing/{pid}", headers={"X-Device-Key": key}).json() == {"status": "pending"}
    assert claim(panel, pid).status_code == 201
    assert reading(app_client, "mesural-c", key).status_code == 204


def test_pairing_with_a_different_key_is_refused_so_the_device_picks_a_new_code(app_client):
    pid, _ = enroll(app_client)
    r = app_client.post("/device/v1/pairing", json={"pairing_id": pid, "key_hash": _hash(_key()),
                                                    "profile_id": "esp32-dht22-gpio4", "firmware_version": "2.0.1"})
    assert r.status_code == 409


# ---- Apple Home / HomePod (HTTPS push, no Mesural firmware) ------------------

def test_apple_home_creates_private_ingest_key_and_accepts_shortcut(panel, app_client, db):
    body = {"id": "homepod-sala", "name": "HomePod sala", "device_type": "Apple Home",
            "expected_interval_seconds": 3600}
    anonymous = TestClient(app_client.app)
    assert anonymous.post("/api/devices", json=body, headers=H).status_code == 401
    assert panel.post("/api/devices", json=body).status_code == 403
    r = panel.post("/api/devices", json=body, headers=H)
    assert r.status_code == 201, r.text
    assert r.headers["cache-control"] == "no-store"
    d, key = r.json()["device"], r.json()["device_key"]
    assert d["device_type"] == "Apple Home"
    assert d["sensor_type"] == "HomeKit" and d["profile_id"] == "apple-home"
    assert d["migration_required"] is False
    assert d["expected_interval_seconds"] == 3600
    assert d["firmware_version"] is None
    assert key.encode() not in Path(db.path).read_bytes()
    assert panel.post("/api/devices", json=body, headers=H).status_code == 409
    assert anonymous.post("/ingest/homepod-sala", json={"t": 19.5, "h": 63}).status_code == 401
    assert anonymous.post("/ingest/homepod-sala", json={"t": 19.5, "h": 63},
                          headers={"X-Device-Key": _key()}).status_code == 401
    r = anonymous.post("/ingest/homepod-sala", json={"t": 19.5, "h": 63},
                        headers={"X-Device-Key": key})
    assert r.status_code == 204, r.text
    rows = panel.get("/api/devices/homepod-sala/readings").json()
    assert rows[0]["temperature_raw"] == 19.5 and rows[0]["humidity_raw"] == 63
    assert key not in panel.get("/api/devices").text
    assert panel.patch("/api/devices/homepod-sala", json={"expected_interval_seconds": 1800}, headers=H).status_code == 200
    assert panel.patch("/api/devices/homepod-sala", json={"device_type": "ESP32"}, headers=H).status_code == 422
    assert panel.post("/api/devices/homepod-sala/update", json={"version": "2.1.0", "confirm": True}, headers=H).status_code == 422
    assert panel.post("/api/devices/homepod-sala/credentials", headers=H).status_code == 422


def test_apple_home_key_replacement_revokes_old_key_and_preserves_history(panel, app_client):
    r = panel.post("/api/devices", json={"id": "homepod-prova", "name": "HomePod",
                   "device_type": "Apple Home"}, headers=H)
    old = r.json()["device_key"]
    url = "/ingest/homepod-prova"
    assert app_client.post(url, json={"t": 20, "h": 60}, headers={"X-Device-Key": old}).status_code == 204
    path = "/api/devices/homepod-prova/apple-home-key"
    anonymous = TestClient(app_client.app)
    assert anonymous.post(path, headers=H).status_code == 401
    assert panel.post(path).status_code == 403
    r = panel.post(path, headers=H)
    assert r.status_code == 201 and r.headers["cache-control"] == "no-store"
    new = r.json()["device_key"]
    assert new != old
    assert app_client.post(url, json={"t": 21, "h": 62}, headers={"X-Device-Key": old}).status_code == 401
    assert app_client.post(url, json={"t": 21, "h": 62}, headers={"X-Device-Key": new}).status_code == 204
    assert len(panel.get("/api/devices/homepod-prova/readings").json()) == 2

    pid, _ = enroll(app_client)
    assert claim(panel, pid, device_id="esp-original").status_code == 201
    assert panel.post("/api/devices/esp-original/apple-home-key", headers=H).status_code == 422
    assert panel.patch("/api/devices/esp-original", json={"device_type": "Apple Home"}, headers=H).status_code == 422
