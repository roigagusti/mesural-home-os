"""Backup and restore of the database together with the persistent firmware store."""
import hashlib
import json
import sqlite3
from pathlib import Path

import pytest

from mesural import backup as bk
from mesural import provisioning as prov
from mesural.models import FirmwareRelease

PROFILE = "esp32-dht22-gpio4"


def _manifest(directory: Path, version: str, payload: bytes, factory: bytes | None = None) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / f"{version}.bin").write_bytes(payload)
    entry = {"profile_id": PROFILE, "version": version, "sha256": hashlib.sha256(payload).hexdigest(),
             "size_bytes": len(payload), "file": f"{version}.bin", "changelog": f"release {version}"}
    if factory is not None:
        (directory / f"{version}.factory.bin").write_bytes(factory)
        entry.update(factory_file=f"{version}.factory.bin", factory_sha256=hashlib.sha256(factory).hexdigest())
    (directory / "manifest.json").write_text(json.dumps([entry]))


def _image(version: str) -> bytes:
    return f"MESURAL-FW|{PROFILE}|{version}|END".encode() + b"-body-" + version.encode()


@pytest.fixture
def production(tmp_path, db):
    """A production database with two published releases, stored next to it as in the server."""
    store = tmp_path / "data" / "firmware-store"
    with db.Session() as s:
        prov.load_firmware_releases(s, _ready(tmp_path / "img-200", "2.0.0", _image("2.0.0"), b"fac200"), store)
        prov.load_firmware_releases(s, _ready(tmp_path / "img-201", "2.0.1", _image("2.0.1"), b"fac201"), store)
    return Path(db.engine.url.database), store


def _ready(directory, version, payload, factory):
    _manifest(directory, version, payload, factory)
    return directory


def _store_sha(store: Path) -> dict[str, str]:
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(store.iterdir()) if p.is_file()}


def test_backup_copies_every_published_image_with_its_checksum(production, tmp_path):
    db_path, store = production
    dst = tmp_path / "backups" / "mesural-1.sqlite3"
    bk.backup(str(db_path), str(dst), store=store)
    sidecar = bk.sidecar_for(dst)
    assert sidecar.name == "mesural-1.firmware"
    listed = {e["name"]: e["sha256"] for e in json.loads((sidecar / "manifest.json").read_text())}
    assert listed == _store_sha(store)  # every published image, with the checksum it was published with
    assert {n: s for n, s in _store_sha(sidecar).items() if n != "manifest.json"} == listed


def test_restore_brings_back_database_images_and_release_records(production, tmp_path):
    db_path, store = production
    dst = tmp_path / "backups" / "mesural-2.sqlite3"
    bk.backup(str(db_path), str(dst), store=store)
    new_data = tmp_path / "restored"
    new_db = new_data / "mesural.sqlite3"
    bk.restore(str(dst), str(new_db), store=new_data / "firmware-store")
    restored = new_data / "firmware-store"
    assert _store_sha(restored) == _store_sha(store)
    with sqlite3.connect(new_db) as c:
        assert {r[0] for r in c.execute("SELECT version FROM firmware_releases")} == {"2.0.0", "2.0.1"}
    from mesural.db import Database
    with Database(str(new_db), "production").Session() as s:
        path = prov.firmware_file(s, restored, PROFILE, "2.0.1")
        assert path is not None and path.read_bytes() == _image("2.0.1")


def test_restore_refuses_a_store_that_holds_different_bytes_and_leaves_the_database_alone(production, tmp_path):
    db_path, store = production
    dst = tmp_path / "backups" / "mesural-3.sqlite3"
    bk.backup(str(db_path), str(dst), store=store)
    target = tmp_path / "live"
    target.mkdir()
    (target / "mesural.sqlite3").write_bytes(Path(db_path).read_bytes())
    live_store = target / "firmware-store"
    live_store.mkdir()
    (live_store / "2.0.0.bin").write_bytes(b"published differently")
    before = (target / "mesural.sqlite3").read_bytes()
    with pytest.raises(RuntimeError, match="immutable"):
        bk.restore(str(dst), str(target / "mesural.sqlite3"), store=live_store)
    assert (target / "mesural.sqlite3").read_bytes() == before
    assert (live_store / "2.0.0.bin").read_bytes() == b"published differently"


def test_backup_without_firmware_store_still_restores_the_database(tmp_path, db):
    """Compatibility: a database without releases produces the same single-file backup as before."""
    dst = tmp_path / "old.sqlite3"
    bk.backup(str(db.engine.url.database), str(dst))
    assert not bk.sidecar_for(dst).exists()
    bk.restore(str(dst), str(tmp_path / "again.sqlite3"))
    bk.verify(str(tmp_path / "again.sqlite3"))


def test_backup_refuses_to_leave_published_releases_out(production, tmp_path):
    db_path, store = production
    with pytest.raises(RuntimeError, match="refusing backup"):
        bk.backup(str(db_path), str(tmp_path / "x.sqlite3"), store=tmp_path / "empty-store")


def test_tampered_image_in_a_backup_fails_verification(production, tmp_path):
    db_path, store = production
    dst = tmp_path / "backups" / "mesural-4.sqlite3"
    bk.backup(str(db_path), str(dst), store=store)
    (bk.sidecar_for(dst) / "2.0.1.bin").write_bytes(b"swapped")
    with pytest.raises(RuntimeError, match="checksum mismatch"):
        bk.verify(str(dst))


def test_backup_missing_a_pinned_release_fails_verification(production, tmp_path):
    db_path, store = production
    dst = tmp_path / "backups" / "mesural-5.sqlite3"
    bk.backup(str(db_path), str(dst), store=store)
    sidecar = bk.sidecar_for(dst)
    (sidecar / "2.0.1.bin").unlink()
    entries = [e for e in json.loads((sidecar / "manifest.json").read_text()) if e["name"] != "2.0.1.bin"]
    (sidecar / "manifest.json").write_text(json.dumps(entries))
    with pytest.raises(RuntimeError, match="missing or different"):
        bk.verify(str(dst))


def test_restore_keeps_existing_images_that_the_backup_does_not_have(production, tmp_path):
    """Restoring never deletes a published image; an image the backup lacks stays where it is."""
    db_path, store = production
    dst = tmp_path / "backups" / "mesural-6.sqlite3"
    bk.backup(str(db_path), str(dst), store=store)
    extra_store = tmp_path / "other" / "firmware-store"
    extra_store.mkdir(parents=True)
    (extra_store / "2.0.9.bin").write_bytes(b"newer release")
    bk.restore(str(dst), str(tmp_path / "other" / "mesural.sqlite3"), store=extra_store)
    assert (extra_store / "2.0.9.bin").read_bytes() == b"newer release"
    assert (extra_store / "2.0.1.bin").is_file()
