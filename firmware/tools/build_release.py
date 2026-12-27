#!/usr/bin/env python3
"""Builds one authorised firmware release for a hardware profile and writes its checksummed manifest entry.

Used by CI for compilation tests and by individual installations for their own releases. Never contains device credentials:
the output is the shared profile firmware, identical for every device of the same installation and profile.

  python3 firmware/tools/build_release.py --profile esp32-dht22-gpio4 --version 2.0.0 \
      --base-url https://mesural.example.com --out build/firmware-releases --changelog "First release"

Outputs in --out:
  <file>.ota.bin      image for remote OTA (activated only after SHA-256 verification on the device)
  <file>.factory.bin  full image for USB installation (ESP Web Tools, offset 0)
  manifest.json       list of releases: profile, version, sha256, size_bytes, file, changelog
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PROFILES = {
    "esp32-dht22-gpio4": {"yaml": ROOT / "firmware/profiles/esp32-dht22-gpio4/mesural-node.yaml",
                          "build_name": "mesural-e32-dht22"},
}
VERSION_RE = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+$")
URL_RE = re.compile(r"^https://[A-Za-z0-9.-]+(/[A-Za-z0-9._~/-]*)?$")


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--profile", required=True, choices=sorted(PROFILES))
    ap.add_argument("--version", required=True)
    ap.add_argument("--base-url", required=True)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--changelog", default="")
    ap.add_argument("--esphome", default="esphome", help="ESPHome command (pinned version in CI)")
    args = ap.parse_args()

    if not VERSION_RE.match(args.version):
        print("version must be MAJOR.MINOR.PATCH", file=sys.stderr)
        return 2
    if not URL_RE.match(args.base_url):
        print("base URL must be https", file=sys.stderr)
        return 2

    profile = PROFILES[args.profile]
    work = ROOT / "build" / f"esphome-{args.profile}-{args.version}"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    # Copy the profile and the component next to each other so the relative path in the YAML resolves.
    shutil.copytree(ROOT / "firmware/components", work / "components")
    (work / "profiles" / args.profile).mkdir(parents=True)
    shutil.copy(profile["yaml"], work / "profiles" / args.profile / "mesural-node.yaml")
    cfg = work / "profiles" / args.profile / "mesural-node.yaml"

    # ESPHome takes substitutions before the subcommand.
    cmd = [args.esphome, "-s", "firmware_version", args.version, "-s", "public_base_url", args.base_url,
           "compile", str(cfg)]
    subprocess.run(cmd, check=True, cwd=cfg.parent)

    build_dir = cfg.parent / ".esphome" / "build" / profile["build_name"] / "build"
    ota = build_dir / "firmware.ota.bin"
    factory = build_dir / "firmware.factory.bin"
    if not ota.is_file() or not factory.is_file():
        print("expected firmware images were not produced", file=sys.stderr)
        return 1

    args.out.mkdir(parents=True, exist_ok=True)
    stem = f"{args.profile}-{args.version}"
    ota_name, factory_name = f"{stem}.ota.bin", f"{stem}.factory.bin"
    shutil.copy(ota, args.out / ota_name)
    shutil.copy(factory, args.out / factory_name)

    manifest_path = args.out / "manifest.json"
    entries = json.loads(manifest_path.read_text()) if manifest_path.exists() else []
    entries = [e for e in entries if not (e["profile_id"] == args.profile and e["version"] == args.version)]
    entries.append({"profile_id": args.profile, "version": args.version, "sha256": sha256_of(args.out / ota_name),
                    "size_bytes": (args.out / ota_name).stat().st_size, "file": ota_name,
                    "factory_file": factory_name, "factory_sha256": sha256_of(args.out / factory_name),
                    "changelog": args.changelog})
    manifest_path.write_text(json.dumps(entries, indent=2, ensure_ascii=False) + "\n")
    print(f"release {stem}: {entries[-1]['sha256']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
