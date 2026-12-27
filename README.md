# Mesural Home

Self-hosted environmental monitoring for homes. Receive temperature and humidity over HTTPS
from ESP32/ESPHome and Apple Home sensors, visualise readings on your own floor plan, analyse
trends and condensation risk, and query your installation through a read-only MCP server.

## Install

1. Copy `.env.example` to `.env` and configure your own HTTPS origin, owner credentials and
   session secret. Keep this file private.
2. Run `docker compose up -d --build`.
3. Configure an HTTPS reverse proxy using [the example Nginx file](deploy/nginx.example.conf).
4. Sign in, open **Configuració**, upload a floor plan and draw rooms. Installations start
   without any preconfigured house or readings.

See [deployment](docs/deployment.md) for private runtime data, upgrades and installation-specific
firmware. The generic software image contains no home geometry, real data, credentials or
prebuilt firmware pointing at a particular server.

## Development

```bash
cd backend
python3.12 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/python -m pytest -q
cd ../frontend
npm ci
npm test
npm run build
```

For a fictional layout and simulated readings, use [demo mode](docs/architecture.md#demo).
Demo and authentication bypass are refused in production.

## Documentation

- [Architecture](docs/architecture.md)
- [Deployment](docs/deployment.md)
- [Floor plans and room geometry](docs/floorplan.md)
- [Authentication](docs/auth.md)
- [MCP](docs/mcp.md)
- [Firmware and provisioning](docs/provisioning.md)
- [Apple Home](docs/apple-home.md)
- [Backups](docs/backup.md)
- [Thermal calculations](docs/thermal-calculations.md)

## License

MIT — see [LICENSE](LICENSE). Third-party software retains its own licenses;
see [third-party notices](THIRD_PARTY_NOTICES.md).
