"""Placement history, heights, room geometry, late readings and migration compatibility."""
import sqlite3
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from mesural.app import create_app

from mesural.geometry import point_in_polygon, polygon_area_norm, width_from_calibration
from mesural.demo_plan import DEMO_ASPECT
from mesural.ingest import ReadingIn, store_reading
from mesural.models import Device, Placement, Reading, Room
from mesural.server import run_migrations

SALA = [[0.1, 0.1], [0.5, 0.1], [0.5, 0.4], [0.1, 0.4]]
MENJADOR = [[0.1, 0.5], [0.5, 0.5], [0.5, 0.9], [0.1, 0.9]]


@pytest.fixture
def panel(settings, db):
    """Test client with a real panel session created by the local login code path."""
    from conftest import login_cookie
    with TestClient(create_app(settings, db)) as c:
        c.cookies.set(settings.session_cookie_name, login_cookie(settings, db))
        yield c


@pytest.fixture
def rooms(db):
    with db.Session() as s:
        for rid, poly in (("sala", SALA), ("menjador", MENJADOR)):
            r = s.get(Room, rid) or Room(id=rid, name=rid)
            r.polygon = poly
            s.add(r)
        s.commit()


def test_point_in_polygon_and_area():
    assert point_in_polygon(0.2, 0.2, SALA)
    assert not point_in_polygon(0.9, 0.9, SALA)
    assert polygon_area_norm(SALA) == pytest.approx(0.4 * 0.3, abs=1e-9)


def test_calibration_gives_physical_width():
    # A 2 m segment spanning the full plan width => plan width is 2 m.
    assert width_from_calibration((0, 0), (1, 0), 2.0, DEMO_ASPECT) == pytest.approx(2.0)
    # Vertical segment: 1 m spanning the full height => width = 1 / DEMO_ASPECT.
    assert width_from_calibration((0, 0), (0, 1), 1.0, DEMO_ASPECT) == pytest.approx(1 / DEMO_ASPECT)


def test_move_closes_previous_placement_and_keeps_readings(panel, device, db, rooms):
    did, _ = device
    t0 = datetime(2026, 12, 1, 10)
    r = panel.post(f"/api/devices/{did}/placement", json={"position_x": 0.2, "position_y": 0.2, "valid_from": "2026-12-01T09:00:00"})
    assert r.status_code == 201
    with db.Session() as s:
        store_reading(s, s.get(Device, did), ReadingIn(t=20.0), now=t0)
        s.commit()
    r = panel.post(f"/api/devices/{did}/placement", json={"position_x": 0.2, "position_y": 0.7, "valid_from": "2026-12-02T00:00:00"})
    assert r.status_code == 201
    hist = panel.get(f"/api/devices/{did}/placements").json()
    assert len(hist) >= 2
    closed = [p for p in hist if p["valid_to"]]
    assert closed and all(p["valid_to"] for p in closed)
    assert hist[0]["room_id"] == "menjador"  # automatic detection from the new coordinates
    with db.Session() as s:
        assert s.query(Reading).one().room_id == "sala"  # historical reading untouched


def test_late_reading_uses_placement_valid_at_measured_at(panel, device, db, rooms):
    did, _ = device
    panel.post(f"/api/devices/{did}/placement", json={"position_x": 0.2, "position_y": 0.2, "valid_from": "2026-12-01T00:00:00"})
    panel.post(f"/api/devices/{did}/placement", json={"position_x": 0.2, "position_y": 0.7, "valid_from": "2026-12-03T00:00:00"})
    with db.Session() as s:
        # Measured on 1 Dec, received on 4 Dec: must be attributed to the sala placement.
        store_reading(s, s.get(Device, did), ReadingIn(t=18.5, measured_at="2026-12-01T12:00:00Z"),
                      now=datetime(2026, 12, 4, 9))
        s.commit()
        assert s.query(Reading).one().room_id == "sala"


def test_height_is_validated_against_ceiling(panel, device, db, rooms):
    did, _ = device
    panel.post(f"/api/devices/{did}/placement", json={"position_x": 0.2, "position_y": 0.2, "position_height_m": 1.15})
    r = panel.patch("/api/rooms/sala", json={"ceiling_height_m": 2.5})
    assert r.status_code == 200
    r = panel.patch("/api/rooms/sala", json={"ceiling_height_m": 1.0})
    assert r.status_code == 422  # sensor at 1.15 m would be above the ceiling
    r = panel.post(f"/api/devices/{did}/placement", json={"position_x": 0.2, "position_y": 0.2, "position_height_m": 3.0})
    assert r.status_code == 422


def test_exterior_placement_has_no_room_and_unknown_height_stays_null(panel, device, db, rooms):
    did, _ = device
    r = panel.post(f"/api/devices/{did}/placement", json={"position_x": 0.95, "position_y": 0.05, "is_exterior": True,
                                                          "location_description": "Balcó nord"})
    body = r.json()
    assert body["room_id"] is None and body["is_exterior"] is True
    assert body["position_height_m"] is None  # never invented


def test_room_area_volume_and_manual_override(panel, db, rooms):
    rooms_list = {r["id"]: r for r in panel.get("/api/rooms").json()}
    assert rooms_list["sala"]["area_m2"] is None  # no scale yet: physical area unavailable
    assert rooms_list["sala"]["volume_m3"] is None
    panel.put("/api/plan/scale", json={"plan_width_m": 10.0})
    sala = {r["id"]: r for r in panel.get("/api/rooms").json()}["sala"]
    assert sala["area_source"] == "calculated"
    expected = round(0.4 * 0.3 * 10.0 * 10.0 * DEMO_ASPECT, 2)
    assert sala["area_m2"] == pytest.approx(expected, abs=0.01)
    panel.patch("/api/rooms/sala", json={"ceiling_height_m": 2.6})
    sala = {r["id"]: r for r in panel.get("/api/rooms").json()}["sala"]
    assert sala["volume_m3"] == pytest.approx(expected * 2.6, abs=0.02)
    panel.patch("/api/rooms/sala", json={"area_m2": 20.0})
    sala = {r["id"]: r for r in panel.get("/api/rooms").json()}["sala"]
    assert sala["area_source"] == "manual" and sala["area_m2"] == 20.0 and sala["volume_m3"] == 52.0


def test_ceiling_height_is_never_invented(panel, rooms):
    sala = {r["id"]: r for r in panel.get("/api/rooms").json()}["sala"]
    assert sala["ceiling_height_m"] is None and sala["volume_m3"] is None


def test_migration_preserves_existing_rows(tmp_path):
    path = str(tmp_path / "old.sqlite3")
    run_migrations(path, "f08459324040")
    with sqlite3.connect(path) as c:
        c.execute("insert into rooms (id, name) values ('sala', 'Sala d''estar')")
        c.execute("insert into devices (id, name, device_type, sensor_type, measurement_type, room_id, position_x, "
                  "position_y, position_height_cm, color, expected_interval_seconds, temperature_offset, humidity_offset, "
                  "has_humidity, is_exterior, enabled, created_at, updated_at) values "
                  "('dev-1', 'Dev', 'ESP32', 'DHT22', 'ambient_interior', 'sala', 500, 274.55, 120, '#0a84ff', 60, 0, 0, 1, 0, 1, '2026-12-01', '2026-12-01')")
        c.execute("insert into placements (device_id, room_id, position_x, position_y, valid_from) "
                  "values ('dev-1', 'sala', 500, 274.55, '2026-12-01')")
        c.execute("insert into readings (device_id, measured_at, received_at, temperature_raw, room_id) "
                  "values ('dev-1', '2026-12-01 10:00', '2026-12-01 10:00', 21.5, 'sala')")
        c.commit()
    run_migrations(path)  # head
    with sqlite3.connect(path) as c:
        x, y, h = c.execute("select position_x, position_y, position_height_m from devices where id='dev-1'").fetchone()
        assert x == pytest.approx(0.5) and y == pytest.approx(0.5, abs=1e-3) and h == pytest.approx(1.2)
        px, = c.execute("select position_x from placements").fetchone()
        assert px == pytest.approx(0.5)
        assert c.execute("select count(*) from readings where temperature_raw = 21.5").fetchone()[0] == 1
        assert c.execute("select count(*) from placements").fetchone()[0] == 1


def test_historical_playback_shows_position_at_that_time(panel, device, db, rooms):
    """snapshot_at reports the placement valid at the requested instant, not the current one."""
    from mesural import queries
    did, _ = device
    panel.post(f"/api/devices/{did}/placement", json={"position_x": 0.2, "position_y": 0.2, "position_height_m": 1.1,
                                                     "valid_from": "2026-12-01T00:00:00"})
    panel.post(f"/api/devices/{did}/placement", json={"position_x": 0.8, "position_y": 0.8, "position_height_m": 0.4,
                                                     "valid_from": "2026-12-03T00:00:00"})
    with db.Session() as s:
        store_reading(s, s.get(Device, did), ReadingIn(t=20.0, measured_at="2026-12-01T12:00:00Z"), now=datetime(2026, 12, 1, 12, 1))
        s.commit()
        before = queries.snapshot_at(s, datetime(2026, 12, 2, 12))
        after = queries.snapshot_at(s, datetime(2026, 12, 4, 12))
    b = next(d for d in before["devices"] if d["device_id"] == did)
    a = next(d for d in after["devices"] if d["device_id"] == did)
    assert (b["position_x"], b["height_m"], b["room_id"]) == (0.2, 1.1, "sala")
    assert (a["position_x"], a["height_m"]) == (0.8, 0.4)
