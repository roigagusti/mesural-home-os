"""Read-side queries shared by the panel API and the MCP tools.

All timestamps are UTC internally; responses include ISO-8601 with 'Z' and an
explicit Europe/Madrid rendering is left to the client.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from statistics import mean

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import calc
from .ingest import calibrated
from .ingest import placement_at
from .models import Device, Reading, Room

FRESH_FACTOR = 3  # a device is "stale" after 3x its expected interval


def _naive(dt: datetime) -> datetime:
    return dt.astimezone(UTC).replace(tzinfo=None) if dt.tzinfo else dt


def iso(dt: datetime | None) -> str | None:
    return dt.isoformat() + "Z" if dt else None


def device_status(d: Device, now: datetime) -> str:
    if not d.enabled:
        return "disabled"
    if d.last_seen_at is None:
        return "never_seen"
    age = (now - d.last_seen_at).total_seconds()
    return "online" if age <= d.expected_interval_seconds * FRESH_FACTOR else "stale"


def latest_reading(s: Session, device: Device) -> Reading | None:
    return s.execute(select(Reading).where(Reading.device_id == device.id)
                     .order_by(Reading.measured_at.desc()).limit(1)).scalars().first()


def current_conditions(s: Session, now: datetime | None = None, max_age_minutes: int = 30) -> dict:
    """Latest calibrated values per device. Old readings are flagged, never presented as current."""
    now = now or datetime.now(UTC).replace(tzinfo=None)
    out = []
    for d in s.execute(select(Device).order_by(Device.id)).scalars():
        r = latest_reading(s, d)
        if r is None:
            out.append({"device_id": d.id, "name": d.name, "room_id": d.room_id, "status": "never_seen",
                        "temperature_c": None, "humidity_pct": None, "measured_at": None,
                        "is_exterior": d.is_exterior, "measurement_type": d.measurement_type})
            continue
        temp = calibrated(r.temperature_raw, d.temperature_offset)
        hum = calibrated(r.humidity_raw, d.humidity_offset, True) if d.has_humidity else None
        age = (now - r.measured_at).total_seconds()
        out.append({
            "device_id": d.id, "name": d.name, "room_id": r.room_id or d.room_id,
            "status": device_status(d, now), "temperature_c": temp, "humidity_pct": hum,
            "dew_point_c": round(calc.dew_point(temp, hum), 2) if temp is not None and hum is not None and calc.dew_point(temp, hum) is not None else None,
            "measured_at": iso(r.measured_at), "age_seconds": int(age),
            "is_current": age <= max_age_minutes * 60,
            "is_exterior": d.is_exterior, "measurement_type": d.measurement_type,
            "quality": {"battery_percentage": r.battery_percentage, "wifi_rssi": r.wifi_rssi},
        })
    return {"generated_at": iso(now), "unit_temperature": "°C", "unit_humidity": "%RH", "devices": out}


def _series(s: Session, device: Device, start: datetime, end: datetime) -> list[tuple[datetime, float]]:
    rows = s.execute(select(Reading.measured_at, Reading.temperature_raw).where(
        Reading.device_id == device.id, Reading.measured_at >= start, Reading.measured_at <= end,
        Reading.temperature_raw.is_not(None)).order_by(Reading.measured_at)).all()
    return [(t, calibrated(v, device.temperature_offset)) for t, v in rows]


def interior_devices(s: Session) -> list[Device]:
    return [d for d in s.execute(select(Device).where(Device.enabled.is_(True))).scalars()
            if not d.is_exterior and d.measurement_type != "ambient_exterior"]


def room_conditions(s: Session, room_id: str, now: datetime | None = None) -> dict:
    now = now or datetime.now(UTC).replace(tzinfo=None)
    room = s.get(Room, room_id)
    devs = [d for d in interior_devices(s) if d.room_id == room_id]
    temps = []
    for d in devs:
        r = latest_reading(s, d)
        if r and r.temperature_raw is not None:
            temps.append(calibrated(r.temperature_raw, d.temperature_offset))
    return {"room_id": room_id, "name": room.name if room else room_id,
            "sensor_count": len(devs), "temperature_c": round(mean(temps), 2) if temps else None,
            "is_real_reading": bool(temps), "generated_at": iso(now)}


def history(s: Session, device_id: str, start: datetime, end: datetime, bucket_minutes: int = 60,
            max_points: int = 500) -> dict:
    """Aggregated history with min/max/avg per bucket. Empty buckets are omitted, never invented."""
    d = s.get(Device, device_id)
    if d is None:
        return {"error": "device_not_found", "device_id": device_id}
    start, end = _naive(start), _naive(end)
    bucket_minutes = max(1, bucket_minutes)
    if (end - start) / timedelta(minutes=bucket_minutes) > max_points:
        bucket_minutes = int((end - start) / timedelta(minutes=max_points)) + 1
    buckets: dict[datetime, list[float]] = {}
    for t, v in _series(s, d, start, end):
        key = t.replace(minute=(t.minute // bucket_minutes) * bucket_minutes, second=0, microsecond=0)
        buckets.setdefault(key, []).append(v)
    points = [{"at": iso(k), "min": min(v), "max": max(v), "avg": round(mean(v), 2), "samples": len(v)}
              for k, v in sorted(buckets.items())]
    total = sum(len(v) for v in buckets.values())
    expected = max(1, int((end - start).total_seconds() // max(d.expected_interval_seconds, 1)))
    return {"device_id": device_id, "unit": "°C", "bucket_minutes": bucket_minutes,
            "from": iso(start), "to": iso(end), "points": points,
            "coverage_pct": round(min(100.0, 100 * total / expected), 1), "samples": total}


def cooling_stats(s: Session, device_id: str, start: datetime, end: datetime) -> dict:
    d = s.get(Device, device_id)
    if d is None:
        return {"error": "device_not_found"}
    series = _series(s, d, _naive(start), _naive(end))
    pts = [((t - series[0][0]).total_seconds(), v) for t, v in series] if series else []
    rate = calc.cooling_rate_per_hour(pts) if pts else None
    return {"device_id": device_id, "samples": len(series), "cooling_rate_c_per_h": round(rate, 3) if rate is not None else None,
            "time_to_drop_1c_min": _minutes(calc.time_to_drop(pts, 1.0)),
            "time_to_drop_2c_min": _minutes(calc.time_to_drop(pts, 2.0)),
            "insufficient_data": len(series) < 10}


def _minutes(sec: float | None) -> float | None:
    return round(sec / 60, 1) if sec is not None else None


def dew_point_for(s: Session, device_id: str) -> dict:
    cur = next((x for x in current_conditions(s)["devices"] if x["device_id"] == device_id), None)
    if cur is None:
        return {"error": "device_not_found"}
    return {"device_id": device_id, "temperature_c": cur["temperature_c"], "humidity_pct": cur["humidity_pct"],
            "dew_point_c": cur.get("dew_point_c"), "method": "Magnus (b=17.62, c=243.12 °C)"}


def home_summary(s: Session, now: datetime | None = None) -> dict:
    now = now or datetime.now(UTC).replace(tzinfo=None)
    cur = current_conditions(s, now)["devices"]
    interior = [c for c in cur if not c["is_exterior"] and c["temperature_c"] is not None and c["is_current"]]
    exterior = [c for c in cur if c["is_exterior"] and c["temperature_c"] is not None and c["is_current"]]
    hums = [c["humidity_pct"] for c in interior if c["humidity_pct"] is not None]
    coldest = min(interior, key=lambda c: c["temperature_c"]) if interior else None
    return {
        "generated_at": iso(now),
        "interior_mean_c": round(mean(c["temperature_c"] for c in interior), 2) if interior else None,
        "interior_mean_humidity_pct": round(mean(hums), 1) if hums else None,
        "exterior_c": exterior[0]["temperature_c"] if exterior else None,
        "coldest_device": {"device_id": coldest["device_id"], "name": coldest["name"],
                           "temperature_c": coldest["temperature_c"]} if coldest else None,
        "devices_online": sum(1 for c in cur if c["status"] == "online"),
        "devices_total": len(cur),
        "note": "Només lectures recents; els sensors exteriors no entren a la mitjana interior.",
    }


def device_status_list(s: Session, now: datetime | None = None) -> dict:
    now = now or datetime.now(UTC).replace(tzinfo=None)
    rows = []
    for d in s.execute(select(Device).order_by(Device.id)).scalars():
        rows.append({"device_id": d.id, "name": d.name, "status": device_status(d, now),
                     "last_seen_at": iso(d.last_seen_at), "expected_interval_seconds": d.expected_interval_seconds,
                     "enabled": d.enabled, "firmware_version": d.firmware_version})
    return {"generated_at": iso(now), "devices": rows,
            "stale_or_never_seen": [r["device_id"] for r in rows if r["status"] in ("stale", "never_seen")]}


def snapshot_at(s: Session, at: datetime, max_age_factor: int = 3) -> dict:
    """Conditions as they were at `at`: for each device the last reading not older than
    max_age_factor * expected interval. Missing data is reported as null, never filled."""
    at = _naive(at)
    out = []
    for d in s.execute(select(Device).order_by(Device.id)).scalars():
        r = s.execute(select(Reading).where(Reading.device_id == d.id, Reading.measured_at <= at)
                      .order_by(Reading.measured_at.desc()).limit(1)).scalars().first()
        fresh = r is not None and (at - r.measured_at).total_seconds() <= d.expected_interval_seconds * max_age_factor
        temp = calibrated(r.temperature_raw, d.temperature_offset) if fresh else None
        hum = calibrated(r.humidity_raw, d.humidity_offset, True) if fresh and d.has_humidity else None
        # Position and height as they were at `at` (placement interval containing it), not the current ones.
        pl = placement_at(s, d.id, at)
        out.append({"device_id": d.id, "name": d.name, "room_id": (r.room_id if r else None) if r else (pl.room_id if pl else None),
                    "position_x": pl.position_x if pl else None, "position_y": pl.position_y if pl else None,
                    "height_m": pl.height_m if pl else None, "is_exterior": bool(pl.is_exterior) if pl else False,
                    "measurement_type": d.measurement_type,
                    "temperature_c": temp, "humidity_pct": hum,
                    "measured_at": iso(r.measured_at) if r else None,
                    "age_seconds": int((at - r.measured_at).total_seconds()) if r else None,
                    "is_real_reading": temp is not None})
    return {"at": iso(at), "devices": out}


def export_csv_rows(s: Session, device_ids: list[str], start: datetime, end: datetime):
    """Yields CSV rows: device_id, measured_at_utc, received_at_utc, temperature_raw, temperature_c, humidity_pct."""
    start, end = _naive(start), _naive(end)
    for did in device_ids:
        d = s.get(Device, did)
        if d is None:
            continue
        q = select(Reading).where(Reading.device_id == did, Reading.measured_at >= start,
                                  Reading.measured_at <= end).order_by(Reading.measured_at)
        for r in s.execute(q).scalars():
            yield [did, iso(r.measured_at), iso(r.received_at), r.temperature_raw,
                   calibrated(r.temperature_raw, d.temperature_offset),
                   calibrated(r.humidity_raw, d.humidity_offset, True) if d.has_humidity else ""]


MADRID = "Europe/Madrid"


def _local_day(dt: datetime) -> str:
    from zoneinfo import ZoneInfo
    return dt.replace(tzinfo=UTC).astimezone(ZoneInfo(MADRID)).strftime("%Y-%m-%d")


def analytics_summary(s: Session, device_ids: list[str], start: datetime, end: datetime,
                      temp_low: float = 18.0, hum_high: float = 65.0, loss_window_min: int = 60) -> dict:
    """Threshold times, daily extremes and temperature loss per device.

    Time-above/below estimates use the gap-aware duration between consecutive readings, and a gap longer
    than 3x the expected interval is never counted as time in state (it is reported as missing data).
    Daily values are grouped by Europe/Madrid calendar day; extremes keep their timestamp.
    """
    start, end = _naive(start), _naive(end)
    out = []
    for did in device_ids[:12]:
        d = s.get(Device, did)
        if d is None:
            out.append({"device_id": did, "error": "device_not_found"})
            continue
        rows = s.execute(select(Reading.measured_at, Reading.temperature_raw, Reading.humidity_raw)
                         .where(Reading.device_id == did, Reading.measured_at >= start, Reading.measured_at <= end)
                         .order_by(Reading.measured_at)).all()
        max_gap = timedelta(seconds=d.expected_interval_seconds * 3)
        below_s = above_hum_s = missing_s = 0.0
        temps = [(t, calibrated(v, d.temperature_offset)) for t, v, _h in rows if v is not None]
        hums = [(t, calibrated(h, d.humidity_offset, True)) for t, _v, h in rows if h is not None and d.has_humidity]
        for (t0, v0), (t1, _v1) in zip(temps, temps[1:]):
            gap = t1 - t0
            if gap > max_gap:
                missing_s += gap.total_seconds()
                continue
            if v0 < temp_low:
                below_s += gap.total_seconds()
        for (t0, h0), (t1, _h1) in zip(hums, hums[1:]):
            gap = t1 - t0
            if gap <= max_gap and h0 > hum_high:
                above_hum_s += gap.total_seconds()
        days: dict[str, dict] = {}
        for t, v in temps:
            key = _local_day(t)
            day = days.setdefault(key, {"day": key, "min": v, "min_at": t, "max": v, "max_at": t, "samples": 0})
            day["samples"] += 1
            if v < day["min"]:
                day["min"], day["min_at"] = v, t
            if v > day["max"]:
                day["max"], day["max_at"] = v, t
        # temperature loss over a configurable window: largest fall within any loss_window_min span
        worst_loss = None
        window = timedelta(minutes=loss_window_min)
        j = 0
        for i, (ti, vi) in enumerate(temps):
            while j < len(temps) and temps[j][0] - ti <= window:
                j += 1
            seg = temps[i:j]
            if len(seg) >= 2:
                drop = vi - min(v for _, v in seg)
                if worst_loss is None or drop > worst_loss[0]:
                    worst_loss = (round(drop, 2), iso(ti))
        out.append({
            "device_id": did, "name": d.name, "room_id": d.room_id, "samples": len(temps),
            "thresholds": {"temp_below_c": temp_low, "humidity_above_pct": hum_high},
            "minutes_below_temp": round(below_s / 60, 1),
            "minutes_above_humidity": round(above_hum_s / 60, 1),
            "minutes_missing_data": round(missing_s / 60, 1),
            "largest_loss_in_window": {"window_minutes": loss_window_min, "loss_c": worst_loss[0],
                                       "starts_at": worst_loss[1]} if worst_loss else None,
            "daily": [{"day": v["day"], "min_c": round(v["min"], 2), "min_at": iso(v["min_at"]),
                       "max_c": round(v["max"], 2), "max_at": iso(v["max_at"]), "samples": v["samples"]}
                      for _, v in sorted(days.items())],
        })
    return {"from": iso(start), "to": iso(end), "devices": out,
            "note": "Els temps es calculen entre lectures consecutives; buits superiors a 3× l'interval esperat es compten com a dades absents."}
