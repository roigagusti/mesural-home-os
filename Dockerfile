# syntax=docker/dockerfile:1.7
# Multi-stage: 1) build the React frontend, 2) install the Python backend, 3) minimal runtime as non-root.

FROM node:20.20-alpine AS frontend
WORKDIR /src/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim AS backend-build
WORKDIR /src/backend
RUN pip install --no-cache-dir --upgrade pip==24.2
COPY backend/pyproject.toml backend/LICENSE ./
COPY backend/mesural ./mesural
RUN pip install --no-cache-dir --prefix=/install .

FROM python:3.12-slim AS runtime
ARG APP_VERSION=dev
ENV MESURAL_APP_VERSION=${APP_VERSION}
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/opt/app \
    MESURAL_DATABASE_PATH=/data/mesural.sqlite3 \
    MESURAL_DEMO_DATABASE_PATH=/data/mesural-demo.sqlite3
RUN groupadd --system --gid 10001 mesural \
 && useradd --system --uid 10001 --gid mesural --home /nonexistent --shell /usr/sbin/nologin mesural \
 && mkdir -p /data /backups && chown mesural:mesural /data /backups
COPY --from=backend-build /install /usr/local
WORKDIR /opt/app
COPY LICENSE THIRD_PARTY_NOTICES.md ./
COPY backend/mesural ./mesural
COPY backend/alembic.ini ./alembic.ini
COPY backend/migrations ./migrations
COPY --from=frontend /src/frontend/dist ./mesural/static
USER 10001:10001
VOLUME ["/data", "/backups"]
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8080/api/health', timeout=4).status==200 else 1)"
CMD ["uvicorn", "mesural.server:application", "--factory", "--host", "0.0.0.0", "--port", "8080", "--proxy-headers", "--forwarded-allow-ips", "127.0.0.1", "--workers", "1"]
