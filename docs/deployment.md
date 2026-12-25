# Self-hosted deployment

## Runtime data and secrets

Run the generic container from a reviewed commit or a published immutable image tag. A local
build is supported by `docker-compose.yml`. If using a registry image, replace `build: .`
with your own immutable image reference. Set your own base URL, username, password and
session secret in a private environment file. Do not copy deployment secrets into CI for
the public source repository.

The container listens on loopback through port 8787; adapt the example Nginx configuration
to your actual hostname and certificates. The plan upload route allows 5 MiB; ingest and
other API endpoints retain their smaller limits.

The data volume contains SQLite (including the current floor plan, room polygons, sensor
positions, readings and credentials) and verified firmware releases. Keep the backup volume
private. The generic image is stateless and contains neither a real plan nor server-specific
firmware.

## Firmware for your installation

The shared firmware contains a base URL fixed at compile time. Public CI compiles against
a non-resolving example host solely as a test; it does not redistribute those binaries.
Build a release with your own HTTPS origin, using the same profile and an unused version:

```bash
python3 firmware/tools/build_release.py --profile esp32-dht22-gpio4 \
  --version 2.2.0 --base-url https://mesural.example.com \
  --out build/firmware-releases --changelog "Release for my installation"
```

Replace the example version and host before running. Copy the complete manifest and
binaries to `/data/firmware-import` with permissions readable by UID 10001, outside Git. Set
`MESURAL_FIRMWARE_DIR=/data/firmware-import` and restart the app. It verifies checksums
and retains immutable releases in its persistent firmware store. Never replace an existing
version with different bytes. Existing releases already stored in the database and volume
remain available without recompiling. Apple Home ingest does not require firmware.

## Upgrade from a bundled plan

**Rehearse on a copy of the data volume first.** Do not pull a new image or delete the old
container until the current plan has been staged and backed up. From the host with the
old container still running (adapt the container name and verify its mounts):

```bash
docker exec mesural-home sh -c 'umask 077; test -s /opt/app/mesural/static/floorplan/apartment.webp && test ! -e /data/floorplan-import.webp && cp /opt/app/mesural/static/floorplan/apartment.webp /data/floorplan-import.webp'
docker exec mesural-home python -m mesural.backup backup /data/mesural.sqlite3 /backups/mesural-before-private-plan.sqlite3
docker exec mesural-home python -m mesural.backup verify /backups/mesural-before-private-plan.sqlite3
```

Keep a separate private copy of the staged image with that backup (older database backups
do not contain it). Deploy the candidate **only** after checking the new image and leaving
the old image, volume and settings intact. The additive Alembic revision creates a plan
image table; startup imports the staged image if no plan already exists, leaving room IDs,
polygons, scale, sensor IDs, placements, keys, firmware and reads untouched. If an image
has already been stored, the staging file is ignored.

Verify the health endpoint, authenticated plan/image, original geometry, existing sensor
readings and MCP; verify the image URL and API return 401 without a session. Check an existing
ESP32 and Apple Home sensor send new measurements using their unchanged domain and keys.
Then create and verify a NEW SQLite/firmware backup and check it contains the plan table.
Only then remove the staging file. If the schema changed and the deployment fails, restore
the verified backup before using the old release; do not downgrade the database in place.

## Repository separation

Keep source + CI in the public MIT repository and run deployment only from a private
repository or local automation. A private deployment can pull a pinned public image
without any source checkout or SSH secrets in public CI. Keep logs, registry credentials,
private firmware, plans and all installation configuration separate. Review old container
packages and logs independently before changing repository visibility. Start the public
repository from a reviewed, clean snapshot, not an existing history containing private data.
