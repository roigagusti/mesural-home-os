"""The plan is private, not a static asset, and can be backed up with the DB."""
from io import BytesIO

from fastapi.testclient import TestClient
from PIL import Image

from conftest import login_cookie
from mesural.app import create_app
from mesural.db import Database
from mesural.models import PlanImage, Room, Setting
from mesural.plan import import_staged_plan

CSRF = {"X-Requested-With": "mesural"}


def image(width=320, height=240):
    buf = BytesIO()
    Image.new("RGB", (width, height), "white").save(buf, "PNG")
    return buf.getvalue()


def test_floorplan_requires_session_and_disables_cache(settings, db):
    with TestClient(create_app(settings, db)) as client:
        for path in ("/api/plan/image", "/floorplan/apartment.webp"):
            assert client.get(path).status_code == 401
        assert client.put("/api/plan/image", content=image(), headers=CSRF).status_code == 401
        client.cookies.set(settings.session_cookie_name, login_cookie(settings, db))
        for path in ("/api/plan/image", "/floorplan/apartment.webp"):
            response = client.get(path)
            assert response.status_code == 200
            assert response.content.startswith(b"RIFF")
            assert response.headers["cache-control"] == "private, no-store"
        assert client.put("/api/plan/image", content=image()).status_code == 403
        assert client.put("/api/plan/image", content=b"not an image", headers=CSRF).status_code == 422
        assert client.put("/api/plan/image?preserve_layout=true", content=image(), headers=CSRF).status_code == 422


def test_new_installation_is_empty_upload_draw_and_calibrate(settings, tmp_path):
    d = Database(str(tmp_path / "empty.sqlite3"), "production")
    with TestClient(create_app(settings, d)) as c:
        c.cookies.set(settings.session_cookie_name, login_cookie(settings, d))
        assert c.get("/api/rooms").json() == []
        assert c.get("/api/plan").json()["image"] is None
        assert c.get("/api/plan/image").status_code == 404
        assert c.put("/api/plan/scale", json={"plan_width_m": 10}).status_code == 422
        r = c.put("/api/plan/image", content=image(), headers=CSRF)
        assert r.status_code == 200
        assert (r.json()["image_width"], r.json()["image_height"]) == (320, 240)
        room = c.post("/api/rooms", json={"name": "Room", "polygon": [[0, 0], [1, 0], [1, 1], [0, 1]]}, headers=CSRF)
        assert room.status_code == 201
        assert c.put("/api/plan/scale", json={"plan_width_m": 10}).status_code == 200
        assert c.get("/api/rooms").json()[0]["area_m2"] == 75
        assert c.put("/api/plan/image", content=image(640, 480), headers=CSRF).status_code == 422
        assert c.put("/api/plan/image?preserve_layout=true", content=image(640, 480), headers=CSRF).status_code == 200


def test_legacy_import_preserves_scale_and_geometry(tmp_path):
    d = Database(str(tmp_path / "existing.sqlite3"), "production")
    from mesural.server import run_migrations
    from mesural.backup import backup, verify
    run_migrations(d.path, "c3d4e5f6a7b8")
    with d.Session() as s:
        s.add(Room(id="legacy", name="Legacy", polygon=[[0, 0], [1, 0], [1, 1]]))
        s.add(Setting(key="plan_scale", value={"plan_width_m": 8}))
        s.commit()
    (tmp_path / "floorplan-import.webp").write_bytes(image())
    run_migrations(d.path)
    assert import_staged_plan(d)
    assert not import_staged_plan(d)
    with d.Session() as s:
        assert s.get(PlanImage, 1).width == 320
        assert s.get(Room, "legacy").polygon == [[0, 0], [1, 0], [1, 1]]
        assert s.get(Setting, "plan_scale").value["plan_width_m"] == 8
    dest = str(tmp_path / "backup.sqlite3")
    backup(d.path, dest)
    verify(dest)
    restored = Database(dest, "production")
    with restored.Session() as s:
        assert s.get(PlanImage, 1).width == 320
        assert s.get(Room, "legacy").polygon == [[0, 0], [1, 0], [1, 1]]
