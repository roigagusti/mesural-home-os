import pytest
from fastapi.testclient import TestClient

from mesural.config import Settings
from mesural.db import Database
from mesural.app import create_app
from mesural.ingest import create_device_key
from mesural.models import Device, Placement, Room
from mesural.ratelimit import SlidingWindowLimiter


TEST_PASSWORD = "test-only-password-123"  # test fixture only, never a real credential


def login_cookie(settings, db) -> str:
    """A valid panel session cookie value, created through the real session code path."""
    from mesural import auth
    with db.Session() as s:
        return auth.create_session(s, settings)


@pytest.fixture
def settings(tmp_path):
    return Settings(database_path=str(tmp_path / "prod.sqlite3"),
                    demo_database_path=str(tmp_path / "demo.sqlite3"),
                    production=True, username="owner", password=TEST_PASSWORD,
                    session_secret="t" * 40, ingest_rate_per_minute=1000,
                    public_base_url="https://mesural.example.com")


@pytest.fixture
def db(settings):
    from mesural.models import Base
    d = Database(settings.database_path, "production")
    Base.metadata.create_all(d.engine)
    from mesural.demo_plan import seed_demo_plan
    with d.Session() as s:
        seed_demo_plan(s)
        s.commit()
    return d


@pytest.fixture
def client(settings, db):
    app = create_app(settings, db)
    with TestClient(app) as c:
        yield c


@pytest.fixture
def device(db):
    """Creates device 'example-node' in room 'sala' and returns (device_id, plain_key)."""
    from datetime import UTC, datetime
    with db.Session() as s:
        if not s.get(Room, "sala"):
            s.add(Room(id="sala", name="Sala d'estar"))
            s.flush()
        d = Device(id="example-node", name="Sala", room_id="sala", position_x=0.1, position_y=0.1,
                   has_humidity=True, expected_interval_seconds=60)
        s.add(d)
        s.flush()
        s.add(Placement(device_id=d.id, room_id="sala", position_x=0.1, position_y=0.1,
                        valid_from=datetime(2026, 1, 1)))
        key = create_device_key(s, d)
        s.commit()
    return "example-node", key


@pytest.fixture
def limiter_free():
    return SlidingWindowLimiter(1000)
