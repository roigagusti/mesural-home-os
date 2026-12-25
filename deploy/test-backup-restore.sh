#!/usr/bin/env bash
# Integration test: backup and restore of the SQLite database through REAL Docker named volumes.
# Creates temporary volumes, writes a row, backs it up, wipes the data volume, restores, verifies, cleans up.
set -euo pipefail

IMAGE="${IMAGE:-mesural-home:local}"
RUN_ID="$(date +%s)-$RANDOM"
DATA_VOL="mesural-test-data-$RUN_ID"
BACKUP_VOL="mesural-test-backups-$RUN_ID"
PY=(docker run --rm -e MESURAL_PRODUCTION=false -v "$DATA_VOL:/data" -v "$BACKUP_VOL:/backups" --entrypoint python "$IMAGE")

cleanup() {
  docker volume rm -f "$DATA_VOL" "$BACKUP_VOL" >/dev/null 2>&1 || true
}
trap cleanup EXIT

echo "1. create temporary volumes"
docker volume create "$DATA_VOL" >/dev/null
docker volume create "$BACKUP_VOL" >/dev/null

echo "2. migrate and write a marker row"
"${PY[@]}" -c "
import sqlite3
from mesural.server import run_migrations
run_migrations('/data/mesural.sqlite3')
c = sqlite3.connect('/data/mesural.sqlite3')
c.execute(\"insert into rooms (id, name) values ('test-room', 'Estança de prova')\")
c.commit()
print('rows:', c.execute('select count(*) from rooms').fetchone()[0])
"

echo "3. backup to the backup volume (online backup API, integrity checked)"
"${PY[@]}" -m mesural.backup backup /data/mesural.sqlite3 /backups/test.sqlite3

echo "4. simulate disaster: wipe the data volume"
"${PY[@]}" -c "import os; os.remove('/data/mesural.sqlite3') if os.path.exists('/data/mesural.sqlite3') else None; print('data removed')"

echo "5. restore from the backup"
"${PY[@]}" -m mesural.backup restore /backups/test.sqlite3 /data/mesural.sqlite3

echo "6. verify the marker row survived and the database is intact"
"${PY[@]}" -c "
import sqlite3
c = sqlite3.connect('file:/data/mesural.sqlite3?mode=ro', uri=True)
assert c.execute(\"select name from rooms where id='test-room'\").fetchone() == ('Estança de prova',), 'marker missing'
assert c.execute('pragma integrity_check').fetchone()[0] == 'ok'
print('restore verified')
"
echo "BACKUP/RESTORE TEST PASSED"
