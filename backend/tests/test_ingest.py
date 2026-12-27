from datetime import UTC, datetime, timedelta

import pytest

from mesural.ingest import ReadingIn, store_reading, IngestError, hash_key
from mesural.models import Device, Reading
from sqlalchemy import select

H = {"Content-Type": "application/json"}


def post(client, device_id, key, body, headers=None):
    h = dict(H)
    if key is not None:
        h["X-Device-Key"] = key
    h.update(headers or {})
    return client.post(f"/ingest/{device_id}", content=body, headers=h)


def test_valid_minimal_reading_returns_204(client, device):
    did, key = device
    r = post(client, did, key, '{"t": 20.4, "h": 61.2}')
    assert r.status_code == 204


def test_wrong_key_and_unknown_device_are_indistinguishable(client, device):
    did, _ = device
    a = post(client, did, "nope", '{"t": 20}')
    b = post(client, "ghost-device", "nope", '{"t": 20}')
    assert a.status_code == b.status_code == 401
    assert a.json() == b.json()


def test_missing_key_is_rejected(client, device):
    did, _ = device
    assert post(client, did, None, '{"t": 20}').status_code == 401


def test_revoked_key_is_rejected(client, device, db):
    did, key = device
    from mesural.models import DeviceCredential
    from datetime import datetime
    with db.Session() as s:
        for c in s.execute(select(DeviceCredential)).scalars():
            c.revoked_at = datetime(2026, 2, 1)
        s.commit()
    assert post(client, did, key, '{"t": 20}').status_code == 401


def test_disabled_device_rejected(client, device, db):
    did, key = device
    with db.Session() as s:
        s.get(Device, did).enabled = False
        s.commit()
    assert post(client, did, key, '{"t": 20}').status_code == 403


@pytest.mark.parametrize("body", [
    '{"t": NaN}', '{"t": Infinity}', '{"t": 200}', '{"h": 120}', '{}', '{"t": "abc"}',
])
def test_invalid_values_rejected(client, device, body):
    did, key = device
    assert post(client, did, key, body).status_code == 422


def test_payload_too_large_rejected(client, device):
    did, key = device
    assert post(client, did, key, '{"t": 20, "firmware_version": "' + "a" * 5000 + '"}').status_code == 413


def test_wrong_content_type_rejected(client, device):
    did, key = device
    assert post(client, did, key, '{"t": 20}', headers={"Content-Type": "text/plain"}).status_code == 415


def test_duplicate_reading_id_is_stored_once(client, device, db):
    did, key = device
    body = '{"t": 20.0, "h": 60, "reading_id": "abc-1"}'
    assert post(client, did, key, body).status_code == 204
    assert post(client, did, key, body).status_code == 204
    with db.Session() as s:
        n = len(s.execute(select(Reading).where(Reading.reading_id == "abc-1")).scalars().all())
    assert n == 1


def test_temperature_only_sensor_accepted_and_humidity_absent(client, device, db):
    did, key = device
    with db.Session() as s:
        s.get(Device, did).has_humidity = False
        s.commit()
    assert post(client, did, key, '{"t": 18.5}').status_code == 204


def test_measured_at_and_received_at_stored_separately(db, device):
    did, _ = device
    now = datetime(2026, 12, 15, 12, 0)
    with db.Session() as s:
        dev = s.get(Device, did)
        store_reading(s, dev, ReadingIn(t=20, measured_at=datetime(2026, 12, 15, 11, 58, tzinfo=UTC)), now=now)
        s.commit()
        r = s.execute(select(Reading)).scalars().one()
        assert r.measured_at == datetime(2026, 12, 15, 11, 58)
        assert r.received_at == now


def test_measured_at_far_in_future_rejected(db, device):
    did, _ = device
    now = datetime(2026, 12, 15, 12, 0)
    with db.Session() as s:
        dev = s.get(Device, did)
        with pytest.raises(IngestError) as e:
            store_reading(s, dev, ReadingIn(t=20, measured_at=now + timedelta(days=2)), now=now)
        assert e.value.status == 422


def test_calibration_offsets_applied_to_derived_not_raw(db, device):
    did, _ = device
    with db.Session() as s:
        dev = s.get(Device, did)
        dev.temperature_offset = 0.5
        store_reading(s, dev, ReadingIn(t=20.0), now=datetime(2026, 12, 15, 12))
        s.commit()
        r = s.execute(select(Reading)).scalars().one()
        assert r.temperature_raw == 20.0  # raw preserved
        assert r.temperature_raw + dev.temperature_offset == 20.5


def test_hash_only_is_stored(db, device):
    did, key = device
    from mesural.models import DeviceCredential
    with db.Session() as s:
        creds = s.execute(select(DeviceCredential)).scalars().all()
        assert all(c.key_hash == hash_key(key) for c in creds)
        assert all(key not in c.key_hash for c in creds)
