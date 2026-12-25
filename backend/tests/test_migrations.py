import sqlite3

from mesural.server import run_migrations


def test_migrations_create_schema_on_empty_db(tmp_path):
    path = str(tmp_path / "fresh.sqlite3")
    run_migrations(path)
    with sqlite3.connect(path) as c:
        tables = {r[0] for r in c.execute("select name from sqlite_master where type='table'")}
        assert {"devices", "readings", "device_credentials", "placements", "rooms", "plan_images"} <= tables
        assert c.execute("select version_num from alembic_version").fetchone()[0]


def test_migrations_are_idempotent(tmp_path):
    path = str(tmp_path / "again.sqlite3")
    run_migrations(path)
    run_migrations(path)  # must not fail on second start
