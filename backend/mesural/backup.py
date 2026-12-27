"""Consistent backup and restore of the database AND the persistent firmware release store.

The database is copied with SQLite's online backup API (safe with WAL). The firmware store (released images, see
provisioning.load_firmware_releases) sits next to the database; every backup gets a sidecar folder named after it:

  mesural-<stamp>.sqlite3        database (unchanged format: older backups without a sidecar still restore)
  mesural-<stamp>.firmware/      copy of every stored image + manifest.json (name, sha256, size of each file)

Releases are immutable, so restore never overwrites a stored image with different bytes: it refuses first, before
the database is touched.

Usage:
  python -m mesural.backup backup  /data/mesural.sqlite3 /backups/mesural-YYYYmmdd.sqlite3
  python -m mesural.backup verify  /backups/mesural-....sqlite3
  python -m mesural.backup restore /backups/mesural-....sqlite3 /data/mesural.sqlite3   # stop the app first
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import sys
from pathlib import Path

SIDECAR_SUFFIX = ".firmware"
STORE_NAME = "firmware-store"
MANIFEST = "manifest.json"


def store_for(database: str | Path) -> Path:
    """The firmware store that belongs to a database file (same folder, same volume)."""
    return Path(database).resolve().parent / STORE_NAME


def sidecar_for(backup: str | Path) -> Path:
    return Path(backup).with_suffix(SIDECAR_SUFFIX)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _stored_files(store: Path) -> list[Path]:
    return sorted(p for p in store.iterdir() if p.is_file() and not p.name.endswith(".tmp")) if store.is_dir() else []


def _release_pins(db_path: Path) -> list[tuple[str, str]]:
    """(file name, sha256) pinned by every release of a database. Empty for a database without releases."""
    with sqlite3.connect(f"file:{db_path}?mode=ro", uri=True) as c:
        try:
            rows = c.execute("SELECT file_name, sha256, factory_file_name, factory_sha256 FROM firmware_releases").fetchall()
        except sqlite3.OperationalError:  # table absent: the database predates device provisioning
            return []
    pins: list[tuple[str, str]] = []
    for name, sha, factory_name, factory_sha in rows:
        pins.append((name, sha))
        if factory_name and factory_sha:
            pins.append((factory_name, factory_sha))
    return pins


def backup(src: str, dst: str, store: str | Path | None = None) -> None:
    Path(dst).parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(f"file:{src}?mode=ro", uri=True) as s, sqlite3.connect(dst) as d:
        s.backup(d)
    source_store = Path(store) if store is not None else store_for(src)
    files = _stored_files(source_store)
    if not files and _release_pins(Path(dst)):
        # Never write a backup that claims published releases while silently leaving their images out.
        raise RuntimeError("the database has published releases but the firmware store is empty: refusing backup")
    if files:
        sidecar = sidecar_for(dst)
        if sidecar.exists():
            raise FileExistsError(f"backup folder already exists: {sidecar}")
        sidecar.mkdir(parents=True)
        entries = []
        for f in files:
            target = sidecar / f.name
            shutil.copy2(f, target)
            sha = _sha256(target)
            if sha != _sha256(f):
                raise RuntimeError(f"copy of {f.name} does not match its source")
            entries.append({"name": f.name, "sha256": sha, "size_bytes": target.stat().st_size})
        (sidecar / MANIFEST).write_text(json.dumps(entries, indent=2), encoding="utf-8")
    verify(dst)


def _verify_sidecar(backup_path: Path) -> None:
    sidecar = sidecar_for(backup_path)
    if not sidecar.exists():
        return  # backup made before the store was included, or a database without releases
    entries = json.loads((sidecar / MANIFEST).read_text(encoding="utf-8"))
    listed = {e["name"]: e for e in entries}
    present = {p.name for p in _stored_files(sidecar) if p.name != MANIFEST}
    if present != set(listed):
        raise RuntimeError(f"firmware folder does not match its manifest: {sorted(present ^ set(listed))}")
    for name, entry in listed.items():
        if _sha256(sidecar / name) != entry["sha256"]:
            raise RuntimeError(f"firmware checksum mismatch in backup: {name}")
    # Every release pinned by the database must be in the backup with the same checksum: nothing published is lost.
    for name, sha in _release_pins(backup_path):
        if listed.get(name, {}).get("sha256") != sha:
            raise RuntimeError(f"published release {name} is missing or different in the backup")


def verify(path: str) -> None:
    with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as c:
        result = c.execute("PRAGMA integrity_check").fetchone()[0]
        if result != "ok":
            raise RuntimeError(f"integrity check failed: {result}")
    _verify_sidecar(Path(path))


def restore(src: str, dst: str, store: str | Path | None = None) -> None:
    verify(src)  # checks the database and the firmware folder before anything is changed
    target_store = Path(store) if store is not None else store_for(dst)
    sidecar = sidecar_for(src)
    pending: list[tuple[Path, Path]] = []
    if sidecar.exists():
        for entry in json.loads((sidecar / MANIFEST).read_text(encoding="utf-8")):
            target = target_store / entry["name"]
            if target.is_file():
                if _sha256(target) != entry["sha256"]:
                    raise RuntimeError(f"refusing to restore: {entry['name']} exists with different bytes (immutable)")
                continue
            pending.append((sidecar / entry["name"], target))
    Path(dst).parent.mkdir(parents=True, exist_ok=True)
    if Path(dst).exists():
        shutil.copy2(dst, dst + ".before-restore")
    for suffix in ("-wal", "-shm"):
        Path(dst + suffix).unlink(missing_ok=True)
    shutil.copy2(src, dst)
    if pending:
        target_store.mkdir(parents=True, exist_ok=True)
        for source, target in pending:
            tmp = target.with_name(target.name + ".tmp")
            shutil.copyfile(source, tmp)
            os.replace(tmp, target)
    verify_database_only(dst)  # last check on the restored database


def verify_database_only(path: str) -> None:
    with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as c:
        result = c.execute("PRAGMA integrity_check").fetchone()[0]
        if result != "ok":
            raise RuntimeError(f"integrity check failed: {result}")


if __name__ == "__main__":
    cmd, *args = sys.argv[1:]
    {"backup": backup, "restore": restore, "verify": verify}[cmd](*args)
