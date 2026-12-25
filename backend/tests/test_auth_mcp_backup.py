import sqlite3

from mesural import backup


def test_backup_and_restore_roundtrip(tmp_path, client, device, db):
    src = db.path
    dst = str(tmp_path / "copy.sqlite3")
    backup.backup(src, dst)
    backup.verify(dst)
    with sqlite3.connect(dst) as c:
        assert c.execute("select count(*) from devices").fetchone()[0] == 1
    target = str(tmp_path / "restored.sqlite3")
    backup.restore(dst, target)
    with sqlite3.connect(target) as c:
        assert c.execute("select id from devices").fetchone()[0] == "example-node"
