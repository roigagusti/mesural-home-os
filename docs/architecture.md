# Arquitectura

## Components

- **Ingest** (`POST /ingest/{device_id}`): valida `X-Device-Key` (hash SHA-256, comparació `hmac.compare_digest`), rebutja NaN/Infinity, rangs impossibles, payloads > 4 KiB, Content-Type incorrecte; deduplica per `reading_id`; desa `measured_at` i `received_at` per separat en UTC; respon `204 No Content`.
- **Dispositius i credencials**: la clau es mostra només en crear-la o regenerar-la. Només es guarda el hash. Revocació i rotació són independents.
- **Ubicacions històriques**: `placements` guarda cada canvi d'estança/posició amb `valid_from`/`valid_to`. Cada lectura guarda la seva estança en el moment de la mesura.
- **Calibratge**: les lectures crues es conserven (`temperature_raw`, `humidity_raw`); els valors calibrats s'apliquen en consulta (`offset`).
- **Agregacions**: `/api/history` retorna min/max/mitjana per interval; les franges sense dades no s'omplen.
- **Temps real**: `GET /api/events` (Server-Sent Events) notifica noves lectures; el frontend també refresca per sondeig de 30–60 s com a reserva.
- **MCP**: Streamable HTTP a `/mcp`, només eines de lectura, Bearer amb tokens OAuth 2.1 emesos pel mateix backend (scope `read:mesural`, audiència `https://mesural.example.com/mcp`).
- **Frontend servit pel mateix backend** (`backend/mesural/static`, generat durant el build Docker).

## Migracions

Alembic. `mesural.server:application` executa `alembic upgrade head` a l'arrencada, de forma idempotent, abans de servir peticions. La migració inicial és `backend/migrations/versions/f08459324040_initial_schema.py`.

Preparació per a PostgreSQL: el codi usa SQLAlchemy 2 sense SQL específic de SQLite fora de les pragmes de connexió (`db.py`). La migració a PostgreSQL no està implementada.

## Demo

Dades de demostració deterministes (seed `20261215`) en un fitxer SQLite **separat**. Activació només en desenvolupament:

```bash
export MESURAL_PRODUCTION=false MESURAL_ALLOW_DEMO=true MESURAL_DEMO_MODE=true
export MESURAL_DEMO_DATABASE_PATH=./demo.sqlite3
export MESURAL_PUBLIC_BASE_URL=http://127.0.0.1:8080
cd backend && .venv/bin/python -c "from datetime import UTC,datetime; from mesural.config import get_settings; from mesural.db import Database; from mesural.demo import generate; s=get_settings(); from mesural.server import run_migrations; run_migrations(s.demo_database_path); generate(Database(s.demo_database_path,'demo'), end=datetime.now(UTC).replace(tzinfo=None))"
.venv/bin/uvicorn mesural.server:application --factory --port 8080
```

Guardes: `assert_demo_allowed` refusa el mode demo si `production=true`, si `allow_demo=false`, o si el fitxer coincideix amb la base de producció. La interfície mostra un avís visible quan `database == "demo"`. La base de producció comença buida.

## Seguretat

- Sessió del panell: login local (`MESURAL_USERNAME` / `MESURAL_PASSWORD`), cookie `HttpOnly`, `Secure`, `SameSite=Lax` amb identificador signat i sessió a SQLite, caducitat de 30 dies, CSRF i límit d'intents. Vegeu [auth.md](auth.md).
- CSRF: `POST /logout` exigeix la capçalera `X-Requested-With`.
- Headers de seguretat i rate limiting a Nginx (`deploy/nginx.example.conf`) i a l'app (per IP i per dispositiu).
- Contenidor: usuari no root (uid 10001), filesystem de només lectura, `cap_drop: ALL`, `no-new-privileges`.
