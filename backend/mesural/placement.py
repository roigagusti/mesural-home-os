"""Sensor placement and room geometry rules (persistence + validation, no HTTP here)."""
from __future__ import annotations

from datetime import datetime

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from .geometry import physical_xy, point_in_polygon, polygon_area_norm, room_area_calculated
from .models import Device, Placement, PlanImage, Room, Setting


def utc_naive() -> datetime:
    from datetime import UTC
    return datetime.now(UTC).replace(tzinfo=None)


def plan_width_m(s: Session) -> float | None:
    row = s.get(Setting, "plan_scale")
    if not row or not isinstance(row.value, dict):
        return None
    w = row.value.get("plan_width_m")
    return float(w) if isinstance(w, (int, float)) and w > 0 else None


def plan_aspect(s: Session) -> float | None:
    plan = s.get(PlanImage, 1)
    return plan.height / plan.width if plan else None


def plan_info(s: Session) -> dict:
    plan = s.get(PlanImage, 1)
    width = plan_width_m(s) if plan else None
    return {
        "image": f"/api/plan/image?v={plan.sha256}" if plan else None,
        "image_width": plan.width if plan else None,
        "image_height": plan.height if plan else None,
        "calibrated": width is not None,
        "plan_width_m": width,
        "plan_height_m": round(width * plan.height / plan.width, 4) if width and plan else None,
        "note": ("Escala no configurada: les superfícies i coordenades en metres no estan disponibles."
                 if width is None else "Escala calibrada: valors en metres derivats del plànol."),
    }


def room_dict(r: Room, width: float | None, aspect: float | None) -> dict:
    calc = room_area_calculated(r.polygon, width, aspect)
    if r.area_m2_manual is not None:
        area, source = r.area_m2_manual, "manual"
    elif calc is not None:
        area, source = calc, "calculated"
    else:
        area, source = None, None
    volume = round(area * r.ceiling_height_m, 2) if area is not None and r.ceiling_height_m else None
    return {
        "id": r.id, "name": r.name, "polygon": r.polygon,
        "area_m2": area, "area_source": source, "calculated_area_m2": calc,
        "ceiling_height_m": r.ceiling_height_m, "volume_m3": volume,
    }


def current_placement(s: Session, device_id: str) -> Placement | None:
    return s.execute(select(Placement).where(Placement.device_id == device_id, Placement.valid_to.is_(None))
                     .order_by(Placement.valid_from.desc())).scalars().first()


def placement_dict(p: Placement, width: float | None, aspect: float | None) -> dict:
    px, py = physical_xy(p.position_x, p.position_y, width, aspect)
    return {
        "id": p.id, "room_id": p.room_id, "position_x": p.position_x, "position_y": p.position_y,
        "physical_x_m": px, "physical_y_m": py, "height_m": p.height_m, "is_exterior": p.is_exterior,
        "room_manual": p.room_manual, "location_description": p.location_description,
        "valid_from": p.valid_from.isoformat() + "Z", "valid_to": p.valid_to.isoformat() + "Z" if p.valid_to else None,
    }


def detect_room(s: Session, x: float | None, y: float | None) -> str | None:
    if x is None or y is None:
        return None
    for r in s.execute(select(Room).order_by(Room.id)).scalars():
        if r.polygon and point_in_polygon(x, y, r.polygon):
            return r.id
    return None


def apply_placement(s: Session, d: Device, fields: dict, explicit_room: bool, now: datetime | None = None) -> Placement:
    """Creates a new placement interval when the location changes; the previous one is closed at valid_from.

    Past readings keep their own placement snapshot, so moving a sensor never rewrites history.
    """
    cur = current_placement(s, d.id)
    now = now or utc_naive()
    valid_from = fields.get("valid_from") or now
    if valid_from.tzinfo is not None:
        from datetime import UTC
        valid_from = valid_from.astimezone(UTC).replace(tzinfo=None)
    if cur and valid_from < cur.valid_from:
        raise HTTPException(422, "valid_from is before the current placement; history cannot be rewritten")
    if valid_from > now:
        raise HTTPException(422, "valid_from cannot be in the future")

    x = fields["position_x"] if "position_x" in fields else (cur.position_x if cur else d.position_x)
    y = fields["position_y"] if "position_y" in fields else (cur.position_y if cur else d.position_y)
    height = fields["position_height_m"] if "position_height_m" in fields else (cur.height_m if cur else None)
    exterior = bool(fields["is_exterior"]) if "is_exterior" in fields else bool(cur.is_exterior) if cur else False
    desc = fields["location_description"] if "location_description" in fields else (cur.location_description if cur else None)

    manual = False
    if exterior:
        room_id = None
    elif explicit_room and fields.get("room_id"):
        if not s.get(Room, fields["room_id"]):
            raise HTTPException(422, "unknown room_id")
        room_id, manual = fields["room_id"], True
    elif explicit_room:  # explicit null: back to automatic detection
        room_id = detect_room(s, x, y)
    else:
        room_id = detect_room(s, x, y) if ("position_x" in fields or "position_y" in fields or not cur) else (cur.room_id if cur else None)
        manual = bool(cur.room_manual) if cur and room_id == cur.room_id and not ("position_x" in fields or "position_y" in fields) else False

    if height is not None:
        if exterior:
            pass
        else:
            room = s.get(Room, room_id) if room_id else None
            if room and room.ceiling_height_m and height > room.ceiling_height_m:
                raise HTTPException(422, f"height {height} m is above the room ceiling ({room.ceiling_height_m} m)")

    same = cur is not None and (cur.position_x, cur.position_y, cur.room_id, cur.height_m, cur.is_exterior,
                                cur.location_description, cur.room_manual) == (x, y, room_id, height, exterior, desc, manual)
    if same:
        return cur
    if cur:
        cur.valid_to = valid_from
    p = Placement(device_id=d.id, room_id=room_id, position_x=x, position_y=y, height_m=height,
                  is_exterior=exterior, room_manual=manual, location_description=desc, valid_from=valid_from)
    s.add(p)
    d.position_x, d.position_y, d.position_height_m = x, y, height
    d.room_id = room_id
    s.flush()
    return p


def device_dict(s: Session, d: Device) -> dict:
    pw = plan_width_m(s)
    px, py = physical_xy(d.position_x, d.position_y, pw, plan_aspect(s))
    cur = current_placement(s, d.id)
    return {
        "id": d.id, "name": d.name, "device_type": d.device_type, "sensor_type": d.sensor_type,
        "measurement_type": d.measurement_type, "room_id": d.room_id,
        "position_x": d.position_x, "position_y": d.position_y, "position_height_m": d.position_height_m,
        "physical_x_m": px, "physical_y_m": py,
        "is_exterior": bool(cur.is_exterior) if cur else False,
        "room_manual": bool(cur.room_manual) if cur else False,
        "location_description": cur.location_description if cur else None,
        "placement_since": cur.valid_from.isoformat() + "Z" if cur else None,
        "color": d.color, "installation_notes": d.installation_notes,
        "firmware_version": d.firmware_version, "expected_interval_seconds": d.expected_interval_seconds,
        "temperature_offset": d.temperature_offset, "humidity_offset": d.humidity_offset,
        "has_humidity": d.has_humidity, "last_seen_at": d.last_seen_at.isoformat() + "Z" if d.last_seen_at else None,
        "enabled": d.enabled, "active_credentials": sum(1 for c in d.credentials if c.revoked_at is None),
        "profile_id": d.profile_id,
        "target_firmware_version": d.target_firmware_version,
        "update_state": d.update_state, "update_detail": d.update_detail,
        "update_state_at": d.update_state_at.isoformat() + "Z" if d.update_state_at else None,
        "rotation_requested": bool(d.rotation_requested),
        "pending_credentials": sum(1 for c in d.credentials if c.revoked_at is None and c.pending),
        "migration_required": d.device_type != "Apple Home" and not _is_enrolled(s, d.id),
    }


def _is_enrolled(s: Session, device_id: str) -> bool:
    from .models import DevicePairing
    return s.execute(select(DevicePairing.pairing_id).where(DevicePairing.claimed_device_id == device_id)).first() is not None


__all__ = ["plan_width_m", "plan_info", "room_dict", "placement_dict", "current_placement", "apply_placement",
           "device_dict", "detect_room", "polygon_area_norm"]
