# BloodConnect-BD — Local Infrastructure Guide

This guide documents the Docker Compose profiles, resource limits, startup/shutdown procedures, and troubleshooting for local development and production-like testing on an **8 GB RAM** workstation.

---

## 1. Service Profiles & Resource Budget

| Profile | Services | Host Ports | Memory Limit Sum | Purpose |
|---|---|---|---|---|
| *(default)* | `db`, `redis`, `web`, `worker`, `beat` | `55432` (Postgres), `8000` (Django `runserver`) | `1,920 MB` (~1.9 GB) | Standard local development with hot reload |
| `infra` | `web-gunicorn`, `nginx` (+ core) | `8080` (Nginx -> Gunicorn) | `2,560 MB` (~2.5 GB) | Production-like WSGI + reverse proxy (`DEBUG=false`, WhiteNoise staticfiles, `TRUSTED_PROXY_IPS`) |
| `mail` | `mailpit` (**dev-only**) | `8025` (Web UI), `1025` (SMTP) | `+128 MB` | Local SMTP capture for testing verification/reset emails |

All ports bind exclusively to `127.0.0.1` so local services are not exposed on the LAN.

---

## 2. Common Commands

### Validate Configuration
```powershell
docker compose config --quiet
docker compose --profile infra --profile mail config --quiet
```

### Start Minimal Development Stack (Default)
```powershell
docker compose up -d
```
Access at `http://localhost:8000`.

### Start Production-Like Stack (Nginx + Gunicorn)
```powershell
docker compose --profile infra up -d --build
```
Access via Nginx at `http://localhost:8080`.
- `web-gunicorn` runs `gunicorn config.wsgi:application --workers 2 --threads 2 --timeout 60`.
- `TRUSTED_PROXY_IPS` defaults to Docker bridge subnets (`172.16.0.0/12,192.168.0.0/16,10.0.0.0/8,127.0.0.1`) so `client_ip_from_request()` honors Nginx's `X-Forwarded-For`.

### Enable Development-Only Mailpit
```powershell
docker compose --profile mail up -d
```
Set in `.env` (for local dev only):
```dotenv
EMAIL_PROVIDER=smtp
EMAIL_HOST=mailpit
EMAIL_PORT=1025
EMAIL_USE_TLS=false
EMAIL_USE_SSL=false
DEFAULT_FROM_EMAIL=noreply@bloodconnect.local
```
View captured emails at `http://localhost:8025`.

### Safe Shutdown (Preserves `postgres_data` and `redis_data`)
```powershell
docker compose --profile infra --profile mail down
```
> **Warning:** Never run `docker compose down -v` unless you intend to destroy local database and Redis volumes.

---

## 3. Troubleshooting

- **Docker daemon not running:** Start Docker Desktop on Windows and wait until `docker info` succeeds before running `docker compose up`.
- **Port already in use:** Override `WEB_PORT`, `NGINX_PORT`, `POSTGRES_PORT`, `MAILPIT_WEB_PORT`, or `MAILPIT_SMTP_PORT` in `.env`.
- **Health check inspection:**
  ```powershell
  docker compose ps
  docker compose logs --tail=50 web-gunicorn nginx
  ```
