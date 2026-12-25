from datetime import datetime, timedelta

import pytest

from mesural import calc
from mesural.demo import assert_demo_allowed
from mesural.config import Settings


def test_dew_point_magnus_reference_values():
    # Reference: 20 °C / 50 % RH -> ~9.3 °C (Magnus, Alduchov & Eskridge constants)
    assert calc.dew_point(20, 50) == pytest.approx(9.26, abs=0.05)
    assert calc.dew_point(20, 100) == pytest.approx(20.0, abs=0.05)


def test_dew_point_rejects_invalid_humidity():
    assert calc.dew_point(20, 0) is None
    assert calc.dew_point(20, 120) is None


def test_cooling_rate_linear_series():
    base = datetime(2026, 12, 15, 0).timestamp()
    pts = [(base + i * 600, 20 - i * (1 / 6)) for i in range(7)]  # -1 °C per hour
    assert calc.cooling_rate_per_hour(pts) == pytest.approx(-1.0, abs=1e-6)


def test_cooling_rate_needs_enough_points():
    assert calc.cooling_rate_per_hour([(0, 20), (60, 19)]) is None


def test_time_to_drop():
    series = [(0, 20.0), (600, 19.6), (1200, 19.0), (1800, 18.9)]
    assert calc.time_to_drop(series, 1.0) == 1200


def test_condensation_levels():
    assert calc.condensation_risk(8, 20, 70).level == "possible"   # surface below dew point ~14.4
    assert calc.condensation_risk(10, 20, 50).level == "watch"     # dew point ~9.3, margin ~0.7
    assert calc.condensation_risk(25, 20, 50).level == "none"


def test_demo_guard_refuses_production():
    s = Settings(production=True, allow_demo=True, database_path="a", demo_database_path="b")
    with pytest.raises(RuntimeError):
        assert_demo_allowed(s)


def test_demo_guard_requires_explicit_flag():
    s = Settings(production=False, allow_demo=False, database_path="a", demo_database_path="b")
    with pytest.raises(RuntimeError):
        assert_demo_allowed(s)


def test_demo_guard_refuses_same_file():
    s = Settings(production=False, allow_demo=True, database_path="same", demo_database_path="same")
    with pytest.raises(RuntimeError):
        assert_demo_allowed(s)


def test_history_aggregates_min_max_and_omits_empty_buckets(db, device):
    from mesural.models import Device, Reading
    from mesural import queries
    did, _ = device
    t0 = datetime(2026, 12, 14, 22, 0)
    with db.Session() as s:
        for i in range(0, 120, 10):  # samples every 10 min for 2 hours, with a gap-free start
            v = 20 - i / 60
            s.add(Reading(device_id=did, measured_at=t0 + timedelta(minutes=i), received_at=t0,
                          temperature_raw=round(v, 2), room_id="sala"))
        s.commit()
        out = queries.history(s, did, t0, t0 + timedelta(hours=2), bucket_minutes=60)
    assert len(out["points"]) == 2
    first = out["points"][0]
    assert first["max"] >= first["avg"] >= first["min"]
    assert first["samples"] == 6


def test_location_change_keeps_history_placement(client, device, db):
    """Moving a sensor closes the old placement; old readings keep their room snapshot."""
    from mesural.models import Placement, Reading, Room, Device
    from mesural.ingest import ReadingIn, store_reading
    from datetime import datetime
    did, _ = device
    with db.Session() as s:
        if not s.get(Room, "menjador"):
            s.add(Room(id="menjador", name="Menjador"))
        dev = s.get(Device, did)
        store_reading(s, dev, ReadingIn(t=19.0), now=datetime(2026, 12, 1, 10))
        s.commit()
        old = s.get(Room, "sala")
    with db.Session() as s:
        cur = s.query(Placement).filter(Placement.device_id == did, Placement.valid_to.is_(None)).one()
        cur.valid_to = datetime(2026, 12, 2)
        s.add(Placement(device_id=did, room_id="menjador", valid_from=datetime(2026, 12, 2)))
        s.commit()
        r = s.query(Reading).one()
        assert r.room_id == "sala"
        assert s.query(Placement).filter(Placement.device_id == did).count() == 2


def test_analytics_thresholds_daily_extremes_and_loss(db, device):
    from mesural.models import Reading
    from mesural import queries
    did, _ = device
    t0 = datetime(2026, 12, 14, 22, 0)
    with db.Session() as s:
        # 2 h below 18 °C (every 10 min), then a rise; humidity above 65 for 30 min
        for i in range(0, 121, 2):  # 2-min cadence for a 60 s device: no gap above 3x interval
            s.add(Reading(device_id=did, measured_at=t0 + timedelta(minutes=i), received_at=t0,
                          temperature_raw=17.0, humidity_raw=70.0 if i < 30 else 50.0, room_id="sala"))
        s.add(Reading(device_id=did, measured_at=t0 + timedelta(minutes=122), received_at=t0,
                      temperature_raw=21.0, humidity_raw=50.0, room_id="sala"))
        s.commit()
        out = queries.analytics_summary(s, [did], t0, t0 + timedelta(hours=3), temp_low=18.0, hum_high=65.0)
    dev = out["devices"][0]
    assert dev["minutes_below_temp"] == pytest.approx(122.0, abs=0.1)  # 17 °C from 00:00 until the rise at 02:02
    assert dev["minutes_above_humidity"] == pytest.approx(30.0, abs=0.1)
    # 22:00 UTC is 23:00 in Madrid; the rise at +122 min falls on the next Madrid calendar day.
    days = {d["day"]: d for d in dev["daily"]}
    assert days["2026-12-14"]["min_c"] == 17.0 and days["2026-12-14"]["max_c"] == 17.0
    assert days["2026-12-15"]["max_c"] == 21.0
    assert days["2026-12-15"]["max_at"] == "2026-12-15T00:02:00Z"
    assert dev["largest_loss_in_window"]["loss_c"] == 0.0  # the series only rises: no loss in any window


def test_analytics_temperature_loss_detects_fall_within_window(db, device):
    from mesural.models import Reading
    from mesural import queries
    did, _ = device
    t0 = datetime(2026, 12, 14, 2, 0)
    with db.Session() as s:
        for i, v in enumerate([21.0, 20.5, 19.5, 18.0, 17.0]):
            s.add(Reading(device_id=did, measured_at=t0 + timedelta(minutes=i * 10), received_at=t0,
                          temperature_raw=v, humidity_raw=50.0, room_id="sala"))
        s.commit()
        out = queries.analytics_summary(s, [did], t0, t0 + timedelta(hours=1), loss_window_min=60)
    loss = out["devices"][0]["largest_loss_in_window"]
    assert loss["loss_c"] == pytest.approx(4.0, abs=0.01)
    assert loss["starts_at"] == "2026-12-14T02:00:00Z"


def test_analytics_long_gap_is_missing_not_time_below(db, device):
    from mesural.models import Reading
    from mesural import queries
    did, _ = device
    t0 = datetime(2026, 12, 14, 0, 0)
    with db.Session() as s:
        s.add(Reading(device_id=did, measured_at=t0, received_at=t0, temperature_raw=15.0, room_id="sala"))
        s.add(Reading(device_id=did, measured_at=t0 + timedelta(hours=5), received_at=t0, temperature_raw=15.0, room_id="sala"))
        s.commit()
        out = queries.analytics_summary(s, [did], t0, t0 + timedelta(hours=6))
    dev = out["devices"][0]
    assert dev["minutes_below_temp"] == 0.0
    assert dev["minutes_missing_data"] == pytest.approx(300.0, abs=0.1)
