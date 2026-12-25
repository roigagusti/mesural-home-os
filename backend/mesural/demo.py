"""Deterministic demo data generator. Development only.

Writes into a SEPARATE SQLite file (settings.demo_database_path). Refused when
production is set, when allow_demo is false, or when the target is the production file.
"""
from __future__ import annotations

import math
import random
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select

from .config import Settings
from .db import Database
from .models import Base, Device, DeviceCredential, Placement, Reading, Room
from .ratelimit import SlidingWindowLimiter  # noqa: F401  (kept import-light)

DEMO_DEVICES = [
    # id, name, type, sensor, measurement, room, x, y, has_humidity, exterior, interrupted
    ("demo-sala", "Sala d'estar", "ESP32", "DHT22", "ambient_interior", "sala", 0.17, 0.24, True, False, False),
    ("demo-menjador", "Menjador", "ESP32", "DHT22", "ambient_interior", "menjador", 0.17, 0.74, True, False, False),
    ("demo-central", "Dormitori central", "ESP8266", "DHT22", "ambient_interior", "dormitori-central", 0.47, 0.22, True, False, True),
    ("demo-cuina", "Cuina", "ESP8266", "DHT22", "ambient_interior", "cuina", 0.43, 0.78, True, False, False),
    ("demo-principal", "Dormitori principal", "ESP8266", "MCP9700", "surface", "dormitori-principal", 0.82, 0.18, False, False, False),
    ("demo-exterior", "Exterior nord", "ESP8266", "DHT22", "ambient_exterior", None, None, None, True, True, False),
]


def _outdoor(t: datetime) -> float:
    h = t.hour + t.minute / 60
    return 6.5 + 3.5 * math.sin((h - 9) / 24 * 2 * math.pi)


def _indoor(base: float, t: datetime, heating: bool, lag: float, rng: random.Random) -> float:
    h = t.hour + t.minute / 60
    out = _outdoor(t)
    target = 19.5 if heating else 16.8
    if heating and 7 <= h <= 9:
        target += 0.8
    if heating and 19 <= h <= 23.5:
        target += 1.0
    drift = (target - base) * 0.08 + (out - 9) * (-0.015) * lag
    return base + drift + rng.gauss(0, 0.05)


def generate(db: Database, days: int = 7, seed: int = 20261215, end: datetime | None = None) -> dict:
    if db.label != "demo":
        raise RuntimeError("demo data require a separate demo database")
    rng = random.Random(seed)
    end = (end or datetime(2026, 12, 15, 12, 0, 0)).replace(second=0, microsecond=0)
    start = end - timedelta(days=days)
    Base.metadata.create_all(db.engine)
    with db.Session() as s:
        for table in (Reading, Placement, DeviceCredential, Device, Room):
            s.execute(delete(table))
        s.commit()
        from .demo_plan import seed_demo_plan
        seed_demo_plan(s)
        s.flush()
        counts = {}
        for (did, name, dtype, sensor, meas, room, x, y, hum, ext, interrupted) in DEMO_DEVICES:
            dev = Device(id=did, name=name, device_type=dtype, sensor_type=sensor, measurement_type=meas,
                         room_id=room, position_x=x, position_y=y, has_humidity=hum, is_exterior=ext,
                         expected_interval_seconds=60, installation_notes="Dades de demostració.",
                         firmware_version="1.0.0-demo")
            s.add(dev)
            s.flush()
            s.add(Placement(device_id=did, room_id=room, position_x=x, position_y=y, valid_from=start))
            base = 16.5 if not ext else 6.5
            n = 0
            t = start
            while t <= end:
                if interrupted and (t.hour == 3 or (t.day + t.hour) % 19 == 0 and t.hour < 12):
                    t += timedelta(minutes=1)
                    continue
                if ext:
                    temp = _outdoor(t) + rng.gauss(0, 0.2)
                else:
                    base = _indoor(base, t, heating=(6 <= t.hour < 23), lag=1.0 if not ext else 0, rng=rng)
                    temp = base + (0.3 if meas == "surface" else 0)
                hum = None
                if hum_flag := dev.has_humidity:
                    hum = max(20.0, min(80.0, 58 - (temp - 18) * 1.6 + rng.gauss(0, 0.4)))
                s.add(Reading(device_id=did, reading_id=f"demo-{did}-{int(t.timestamp())}",
                              measured_at=t, received_at=t, temperature_raw=round(temp, 2),
                              humidity_raw=round(hum, 2) if hum is not None and hum_flag else None,
                              room_id=room, battery_percentage=90, wifi_rssi=-60,
                              firmware_version="1.0.0-demo"))
                n += 1
                t += timedelta(minutes=1)
            counts[did] = n
            dev.last_seen_at = end if not interrupted else end - timedelta(minutes=17)
        s.commit()
    return {"seed": seed, "days": days, "readings": counts, "database": db.label}


def assert_demo_allowed(settings: Settings) -> None:
    if settings.production:
        raise RuntimeError("demo data cannot be generated in production")
    if not settings.allow_demo:
        raise RuntimeError("set ALLOW_DEMO=true to generate demo data")
    if settings.demo_database_path == settings.database_path:
        raise RuntimeError("demo database must differ from production database")


def append_live(db: Database, now: datetime | None = None, seed: int = 7) -> int:
    """Demo only: appends one simulated reading per minute since each device's last reading,
    so the live views keep moving. Never runs against the production database."""
    now = (now or datetime.now(UTC)).replace(tzinfo=None, second=0, microsecond=0)
    rng = random.Random(seed + int(now.timestamp()) // 60)
    added = 0
    with db.Session() as s:
        for (did, _n, _t, _s, meas, _room, _x, _y, hum, ext, interrupted) in DEMO_DEVICES:
            dev = s.get(Device, did)
            if dev is None:
                continue
            last = s.execute(select(Reading).where(Reading.device_id == did)
                             .order_by(Reading.measured_at.desc()).limit(1)).scalars().first()
            if last is None or last.temperature_raw is None:
                continue
            t = last.measured_at + timedelta(minutes=1)
            base = last.temperature_raw
            while t <= now:
                if interrupted and t.minute % 7 == 0:
                    t += timedelta(minutes=1)
                    continue
                if ext:
                    temp = _outdoor(t) + rng.gauss(0, 0.2)
                else:
                    base = _indoor(base, t, heating=(6 <= t.hour < 23), lag=1.0, rng=rng)
                    temp = base + (0.3 if meas == "surface" else 0)
                h = max(20.0, min(80.0, 58 - (temp - 18) * 1.6 + rng.gauss(0, 0.4))) if hum else None
                s.add(Reading(device_id=did, reading_id=f"demo-{did}-{int(t.timestamp())}", measured_at=t,
                              received_at=t, temperature_raw=round(temp, 2),
                              humidity_raw=round(h, 2) if h is not None else None,
                              room_id=dev.room_id, battery_percentage=90, wifi_rssi=-60,
                              firmware_version="1.0.0-demo"))
                dev.last_seen_at = t
                added += 1
                t += timedelta(minutes=1)
        s.commit()
    return added
