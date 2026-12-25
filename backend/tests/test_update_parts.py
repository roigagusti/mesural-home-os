"""USB update in place: the parts never touch NVS, phy_init or the second OTA slot."""
import hashlib
import json
import struct

import pytest
from fastapi.testclient import TestClient

from conftest import login_cookie
from mesural import provisioning as prov
from mesural.app import create_app

PROFILE = "esp32-dht22-gpio4"
FLASH = 0x400000
ENTRY = 0x9000  # ESPHome layout: otadata, phy_init, ota_0, ota_1, nvs (at the end of flash)


def _entry(ptype, subtype, offset, size, name):
    return struct.pack("<HBBII16sI", 0x50AA, ptype, subtype, offset, size, name.encode().ljust(16, b"\0"), 0)


def factory_image(app: bytes) -> bytes:
    """A full 4 MB image: bootloader at 0x1000, partition table at 0x8000, app in ota_0, NVS with device data."""
    img = bytearray(b"\xff" * FLASH)
    img[0x1000:0x1000 + 16] = b"BOOTLOADER-BYTES!"
    table = b"".join([
        _entry(0x01, 0x00, 0x9000, 0x2000, "otadata"),
        _entry(0x01, 0x01, 0xB000, 0x1000, "phy_init"),
        _entry(0x00, 0x10, 0x10000, 0x1C0000, "app0"),
        _entry(0x00, 0x11, 0x1D0000, 0x1C0000, "app1"),
        _entry(0x01, 0x02, 0x390000, 0x70000, "nvs"),
    ])
    table += b"\xeb\xeb" + b"\xff" * 14 + hashlib.md5(table).digest()
    img[0x8000:0x8000 + len(table)] = table
    img[0x10000:0x10000 + len(app)] = app
    img[0x390000:0x390000 + 12] = b"DEVICE-NVS!!"  # identity and Wi-Fi live here; must survive an update
    return bytes(img)


APP = b"MESURAL-FW|esp32-dht22-gpio4|2.0.1|END" + b"-app-bytes"


@pytest.fixture
def release(tmp_path, db, monkeypatch):
    src = tmp_path / "img"
    src.mkdir()
    factory = factory_image(APP)
    (src / "app.ota.bin").write_bytes(APP)
    (src / "app.factory.bin").write_bytes(factory)
    (src / "manifest.json").write_text(json.dumps([{
        "profile_id": PROFILE, "version": "2.0.1", "sha256": hashlib.sha256(APP).hexdigest(), "size_bytes": len(APP),
        "file": "app.ota.bin", "factory_file": "app.factory.bin",
        "factory_sha256": hashlib.sha256(factory).hexdigest(), "changelog": "test"}]))
    store = tmp_path / "store"
    with db.Session() as s:
        assert prov.load_firmware_releases(s, src, store) == [f"{PROFILE}@2.0.1"]
    monkeypatch.setattr("mesural.app.firmware_directory", lambda _settings: store)
    return store


@pytest.fixture
def app_client(settings, db):
    with TestClient(create_app(settings, db)) as c:
        yield c


@pytest.fixture
def panel(app_client, settings, db):
    app_client.cookies.set(settings.session_cookie_name, login_cookie(settings, db))
    return app_client


def test_partition_roles_are_read_from_type_not_name():
    layout = prov.partition_layout(factory_image(APP))
    assert layout == {"otadata": (0x9000, 0x2000), "ota_0": (0x10000, 0x1C0000), "ota_1": (0x1D0000, 0x1C0000),
                      "nvs": (0x390000, 0x70000)}


def test_update_parts_write_boot_otadata_and_app_only(release, db):
    with db.Session() as s:
        parts = prov.update_manifest(s, release, PROFILE, "2.0.1")
        assert [p["part"] for p in parts] == ["boot", "otadata", "app"]
        boot = prov.update_part(s, release, PROFILE, "2.0.1", "boot")
        erased = prov.update_part(s, release, PROFILE, "2.0.1", "otadata")
        app = prov.update_part(s, release, PROFILE, "2.0.1", "app")
    assert parts[0]["offset"] == 0x1000 and len(boot) == 0x8000
    assert boot[:16] == b"BOOTLOADER-BYTES"
    assert erased == b"\xff" * 0x2000 and parts[1]["offset"] == 0x9000
    assert app == APP and parts[2]["offset"] == 0x10000
    # Nothing written by the update overlaps NVS (0x390000), phy_init (0xB000) or the second slot (0x1D0000).
    written = [(p["offset"], p["offset"] + len(d)) for p, d in zip(parts, [boot, erased, app])]
    for start, end in written:
        for forbidden in ((0xB000, 0xC000), (0x1D0000, 0x1D0000 + 0x1C0000), (0x390000, 0x400000)):
            assert end <= forbidden[0] or start >= forbidden[1], (hex(start), hex(end))


def test_update_endpoints_require_a_panel_session(app_client, release):
    assert app_client.get(f"/api/firmware/{PROFILE}/2.0.1/update.json").status_code == 401
    assert app_client.get(f"/api/firmware/{PROFILE}/2.0.1/update/boot.bin").status_code == 401


def test_update_manifest_skips_nvs_and_is_served_to_the_panel(panel, release, settings):
    r = panel.get(f"/api/firmware/{PROFILE}/2.0.1/update.json")
    assert r.status_code == 200
    body = r.json()
    assert body["new_install_skip_erase"] is True
    parts = body["builds"][0]["parts"]
    assert [p["offset"] for p in parts] == [0x1000, 0x9000, 0x10000]
    data = panel.get(parts[2]["path"])
    assert data.status_code == 200 and data.content == APP


def test_unknown_part_and_unreleased_version_are_refused(panel, release):
    assert panel.get(f"/api/firmware/{PROFILE}/2.0.1/update/nvs.bin").status_code == 404
    assert panel.get(f"/api/firmware/{PROFILE}/9.9.9/update.json").status_code == 404
