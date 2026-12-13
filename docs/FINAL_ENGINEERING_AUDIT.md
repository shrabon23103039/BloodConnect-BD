# BloodConnect-BD — Final Independent Engineering Audit

> **Repository:** `https://github.com/shrabon23103039/BloodConnect-BD`  
> **Audited Branch:** `deployment`  
> **Audited HEAD:** `0595a2847bfad0927484032e30b48961c2d1c529` (14 local commits ahead of `origin/deployment`)  
> **Audit Scope:** Independent Git, documentation, security, infrastructure, and non-destructive test verification across Phases 1–8.  
> **Push / Deployment Status:** Local-only; **NOT pushed** to GitHub and **NOT deployed** to staging/production.

---

## 1. Final System Architecture

BloodConnect-BD is a **Django + Django REST Framework modular monolith** backed by **PostgreSQL 17.11**, **Redis 7.4**, and **Celery** (worker + beat), designed to operate behind an **Nginx** reverse proxy and **Gunicorn** WSGI server within an **8 GB RAM** local workstation budget.

```mermaid
flowchart TB
    Browser["Browser / API Client"] -->|"HTTP/HTTPS"| Nginx["Nginx Reverse Proxy (infra profile, :8080)"]
    Nginx -->|"Forwarded Headers"| Gunicorn["Django + DRF (Gunicorn WSGI, :8000)"]
    Gunicorn -->|"ORM + Partial Geo Index"| Postgres["PostgreSQL 17.11 (postgres_data)"]
    Gunicorn -->|"Cache & Rate Limits (DB 0)"| Redis["Redis 7.4 AOF (redis_data)"]
    Gunicorn -->|"on_commit Outbox Tasks (DB 1)"| Redis
    Redis --> Worker["Celery Worker (acks_late, backoff)"]
    Beat["Celery Beat (Scheduler)"] -->|"redrive + expiry tasks"| Redis
    Worker --> Postgres
    Gunicorn -.->|"Dev-Only SMTP (mail profile)"| Mailpit["Mailpit (:8025 / :1025)"]
```

---

## 2. Feature Inventory

### Present Before Roadmap (MVP Baseline)
- Custom `User` model (`PENDING` -> `ACTIVE` verification lifecycle), Django session authentication, Google OAuth (`django-allauth`), and OTP verification.
- Opaque hashed Bearer access/refresh tokens with rotation, replay detection, and token-family revocation (`apps/api/authentication.py`, `token_services.py`, `token_views.py`).
- Donor profile management, administrative + Haversine geographic donor search (`discoverable_near()`, `contactable()`), blood request lifecycle, contact requests, consent-controlled contact disclosure, and 4s–12s backoff HTTP polling chat with `client_message_id` idempotency.
- Privacy-preserving structured JSON logging (`config/logging.py`) and `/health/live/` + `/health/ready/`.

### Added During Phases 1–8
- **Phase 1:** Geographic API parity (`DonorSearchApiView`, `DonorDetailApiView`), `TRUSTED_PROXY_IPS` + right-to-left `client_ip_from_request()`, `accepted_connection_detail` `Http404` non-disclosure, method-scoped blood request API permissions + throttling (`30/3600s`), and standardized `require_active_account()`.
- **Phase 2:** Compose profiles (`default`, `infra`, dev-only `mail`), 8 GB RAM `mem_limit`s, persistent `redis_data` AOF volume, `infra/nginx/default.conf`, `docs/LOCAL_INFRASTRUCTURE.md`, and `tests/test_infrastructure_config.py`.
- **Phase 3:** PostGIS evaluation (deferred to preserve SQLite `:memory:` test portability and avoid GDAL/GEOS bloat); added partial composite coordinate index `donors_geo_coords_idx` (`donors.0004`) + single-query verification.
- **Phase 4:** Structured retry/timeout/failure logging without PII in `process_notification`, `expire_due_blood_requests_task` scheduled every 5 minutes in `CELERY_BEAT_SCHEDULE`, and `tests/test_background_tasks.py`.
- **Phase 5:** Evaluated `static/js/connection_chat.js` and retained HTTP polling over Django Channels/WebSockets.
- **Phase 6:** Added task event allowlists in `config/logging.py`, host backup/retention (`scripts/backup_local_db.ps1`) and isolated restore-verification (`scripts/verify_backup_restore.ps1`), `docs/OPERATIONAL_RUNBOOK.md`, and `tests/test_observability_ops.py`.
- **Phase 7:** Added `infra/loadtest/locustfile.py`, `scripts/run_local_benchmark.py`, `docs/LOAD_TESTING.md`, and `tests/test_loadtest_config.py`.
- **Phase 8:** Aligned `tests/test_donor_profile_model.py` index assertions and created `docs/PRODUCTION_READINESS_REPORT.md`.

---

## 3. Phase Completion Matrix

| Phase | Branch | Merge Commit SHA | Status |
|---|---|---|---|
| **Phase 1** | `hardening/phase1-api-security` | `2fd7181ab9cbb3133a517bd0b6c4c305c33913e8` | **IMPLEMENTED, TESTED & MERGED** |
| **Phase 2** | `engineering/phase2-local-infrastructure` | `408b5ffcaa1041649f94849df70902fc3a41060c` | **IMPLEMENTED, TESTED & RUNTIME VERIFIED** (`web-gunicorn` + `nginx` + `worker` + `beat` verified) |
| **Phase 3** | `engineering/phase3-postgis` | `9264c40635a3db518157a356c7022f1254ea98bd` | **IMPLEMENTED, TESTED & MERGED** (PostGIS **DEFERRED**) |
| **Phase 4** | `engineering/phase4-background-jobs` | `a4c802adb02687aab422cccdd7d7cfffc0059170` | **IMPLEMENTED, TESTED & RUNTIME VERIFIED** (Celery `ping` + `process_notification` verified) |
| **Phase 5** | `engineering/phase5-realtime` | `d7a85e7c5fa3fa29c74e8bfb75524f88ab97fc94` | **REVIEWED (NOT IMPLEMENTED — POLLING RETAINED)** |
| **Phase 6** | `engineering/phase6-observability` | `badcce5589fa2b8488afacf6f9ddf3fb4cc8d2da` | **IMPLEMENTED, TESTED & RUNTIME VERIFIED** (`pg_dump` + isolated `bcbd_restore_verify` restore passed) |
| **Phase 7** | `engineering/phase7-load-testing` | `442095cf253f7c69e2e86e571ccb79a18daa3489` | **IMPLEMENTED, TESTED & RUNTIME VERIFIED** (5-user Locust run against `:8080` passed; unauthenticated endpoints only) |
| **Phase 8** | `engineering/phase8-production-readiness` | `0595a2847bfad0927484032e30b48961c2d1c529` | **IMPLEMENTED, TESTED & MERGED** |

---

## 4. Security Audit Findings

- **Critical / High Defects:** **None.**
- **Verified Controls:**
  - `ALLOW_MOCK_VERIFICATION` defaults to `False` in `config/settings/base.py`.
  - `config/settings/production.py` fails closed on missing `DJANGO_SECRET_KEY`, `DJANGO_ALLOWED_HOSTS`, HTTPS `CSRF_TRUSTED_ORIGINS`, TLS `DATABASE_URL`/`REDIS_URL`, and mail credentials, and enforces `SECURE_SSL_REDIRECT`, `SESSION_COOKIE_SECURE`, `CSRF_COOKIE_SECURE`, `HttpOnly`, and HSTS.
  - `TRUSTED_PROXY_IPS` defaults to `()` so untrusted `X-Forwarded-For` headers are ignored unless explicitly configured.
  - `JsonFormatter` (`config/logging.py`) uses a strict field allowlist and omits raw log messages, tracebacks, emails, phones, and secrets.
  - Diff scan against `origin/deployment` confirmed zero hardcoded credentials or personal data.
- **Informational Observations (Non-Blocking):**
  - `compose.yaml`'s `web-gunicorn` service uses `config.settings.development` with `DJANGO_DEBUG="false"` for local HTTP (`:8080`) testing behind Nginx; actual production deployments must use `config.settings.production` behind TLS.
  - `SMS_PROVIDER` / `SMS_API_KEY`, `SENTRY_DSN`, and live `BREVO_API_KEY` remain **NOT CONFIGURED** in this local workspace.

---

## 5. Independent Verification Evidence

| Check | Exact Command | Observed Result | Exit Code |
|---|---|---|---|
| **Full Pytest Suite** | `$env:DJANGO_SETTINGS_MODULE = "config.settings.test"; .venv\Scripts\python.exe -m pytest -q` | `421 passed, 1 skipped, 184 warnings, 51 subtests passed in 216.05s` | `0` |
| **Django System Check** | `.venv\Scripts\python.exe manage.py check --settings=config.settings.test` | `System check identified no issues (0 silenced).` | `0` |
| **Migration Consistency** | `.venv\Scripts\python.exe manage.py makemigrations --check --dry-run --settings=config.settings.test` | `No changes detected` | `0` |
| **Bandit Security Scan** | `.venv\Scripts\python.exe -m bandit -r apps config -q` | Clean (no issues; expected `nosec` B105 note on `token_services.py:19`) | `0` |
| **Dependency Integrity** | `.venv\Scripts\python.exe -m pip check` | `No broken requirements found.` | `0` |
| **Diff Hygiene** | `git diff --check` | Clean (LF->CRLF working-copy notice only) | `0` |
| **Compose Validation** | `docker compose config --quiet` & `docker compose --profile infra --profile mail config --quiet` | Both valid | `0` |

---

## 6. Live Docker Runtime Verification (2026-12-13)

After Docker Desktop started (`3.677 GiB` Docker memory limit, 8 CPUs), the following runtime checks were executed against the local stack without modifying `bcbd_dev` or touching staging/production:

| Step | Command / Scope | Observed Result | Exit Code |
|---|---|---|---|
| **Backup & Isolated Restore** | `.\scripts\backup_local_db.ps1` + `.\scripts\verify_backup_restore.ps1` | Attempt 1 failed (`pg_restore` exit `1`, invalid archive) because PowerShell 5.1 binary redirection/piping corrupted the `-Fc` dump. Corrected both scripts to use binary-safe `docker compose cp` with `finally` cleanup. Attempt 2 created `bcbd_dev_20261213_130608.dump` (`896,783` bytes, `1.69s`) and restored into `bcbd_restore_verify` (`31` public tables, `59` migrations, `4.44s`); `bcbd_dev` was not modified. | `0` / `0` (Attempt 2) |
| **Celery Worker & Beat** | `docker compose start worker beat` + `celery -A config inspect ping` | `1 node online` (`pong`); `process_notification` tasks succeeded (`'sent'`); Beat started against `redis:6379/1`; `worker=551.6 MiB`, `beat=88.84 MiB` | `0` / `0` |
| **Gunicorn & Nginx (`infra`)** | `docker compose --profile infra build web-gunicorn` + `up -d --no-deps web-gunicorn nginx` | `/health/live/` `{"status":"alive"}`, `/health/ready/` `{"status":"ready",...}`, `/` `200`, `/static/vendor/bootstrap/bootstrap.min.css` `200` (`232,116` bytes); `web-gunicorn=188.5/512 MiB`, `nginx=14.78/128 MiB` | `0` / `0` |
| **Locust Concurrency Test** | `locust -f infra/loadtest/locustfile.py --host http://127.0.0.1:8080 --headless -u 5 -r 2 -t 20s` | `48` requests, `0` failures (`0.00%`), `2.63 req/s`, `Avg=58ms`, `p50=49ms`, `p95=150ms`, `Max=234ms` (unauthenticated GET/search/health endpoints only; authenticated token/chat tasks skipped without credentials) | `0` |
| **Cleanup** | `docker compose --profile infra stop web-gunicorn nginx worker beat` | Temporary services stopped; original `db-1`, `redis-1`, `web-1` remained Up (healthy) and `/health/ready/` returned `ready` | `0` |

## 7. Known Limitations, Blockers & Deployment Prerequisites

- **Script Fix Uncommitted Locally:** `scripts/backup_local_db.ps1` and `scripts/verify_backup_restore.ps1` were updated locally to use `docker compose cp` instead of PowerShell `>` / byte piping (which corrupted binary `-Fc` archives on PowerShell 5.1); these fixes and doc updates remain uncommitted locally per instructions.
- **Unattempted Runtime Checks:** Authenticated Locust flows (`LOADTEST_USER_EMAIL`/`LOADTEST_USER_PASSWORD` + `LOADTEST_CONNECTION_ID`) and Mailpit (`--profile mail`) were not executed in this run.
- **Production Prerequisites:** Set `DJANGO_SETTINGS_MODULE=config.settings.production`, `TRUSTED_PROXY_IPS`, `DJANGO_SECRET_KEY`, `DATABASE_URL` (TLS), `REDIS_URL` (TLS), `BREVO_API_KEY` / `DEFAULT_FROM_EMAIL`, `SMS_PROVIDER` / `SMS_API_KEY`, `GOOGLE_MAPS_BROWSER_API_KEY`, `GOOGLE_OAUTH_CLIENT_ID` / `SECRET`, and optional `SENTRY_DSN`; run `python manage.py migrate` (including `donors.0004`).

---

## 8. Faculty-Friendly Project Summary

BloodConnect-BD evolved from an academic blood-donor matching MVP into a security-hardened, operationally documented modular monolith. Key engineering outcomes include strict privacy and consent enforcement (hiding donor contact details and exact coordinates until authorized), opaque revocable API tokens, reverse-proxy-safe rate limiting, indexed geographic donor search without heavy GIS dependencies, resilient Celery background jobs with structured PII-free logging, reproducible Docker Compose profiles sized for an 8 GB RAM workstation, and automated test coverage (`421 passed, 1 skipped`).
