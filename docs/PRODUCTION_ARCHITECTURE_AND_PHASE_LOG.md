# BloodConnect-BD — Production Architecture & Phase Progress Log

> **Document Purpose:** Permanent living technical history of the **BloodConnect-BD** platform evolution from its academic MVP baseline toward a production-oriented architecture. This document is maintained at the end of every completed phase and serves as the canonical reference for final technical reporting, architecture defense, faculty review, and competition submissions.

---

## 1. Status Legend

Every capability, component, and phase in this document is explicitly classified using one of the following statuses:

| Status | Meaning |
|---|---|
| **IMPLEMENTED** | Source code, configuration, or schema exists in the repository. |
| **TESTED** | Verified by automated tests and/or observed command execution with recorded exit codes and counts. |
| **PLANNED** | Proposed for a future phase; **not** currently implemented or active in the codebase. |
| **BLOCKED** | Cannot proceed or be verified due to an external dependency, environment constraint, or missing approval. |
| **NOT IMPLEMENTED** | Explicitly out of scope or not yet built. |

---

## 2. Project Baseline

| Field | Value |
|---|---|
| **Project** | BloodConnect-BD |
| **Repository** | `https://github.com/shrabon23103039/BloodConnect-BD` |
| **Baseline Branch** | `deployment` |
| **Baseline Commit SHA** | `85042b78e5ddfd1e69546a9fe7138dbc57996abe` |
| **Current Working Branch** | `hardening/phase1-api-security` (parent: `85042b78e5ddfd1e69546a9fe7138dbc57996abe`) |

---

## 3. Current vs. Target Architecture Decisions

The table below distinguishes between what is currently **IMPLEMENTED** (and where applicable **TESTED**) in the codebase versus what is **PLANNED** for later phases.

| Architectural Area | Current Implementation | Target Architecture | Current Status | Key Decision & Rationale |
|---|---|---|---|---|
| **Web Application & ASGI** | Django application (`config/asgi.py`) with synchronous views and DRF API views | Django + DRF + targeted async/real-time support where justified | **IMPLEMENTED** (core MVP); **PLANNED** (async scaling) | Keep synchronous Django/DRF for core transactional flows; avoid unnecessary rewrites. |
| **API Authentication** | Session auth + opaque Bearer tokens (`apps/api/authentication.py`, `token_services.py`, `token_views.py`) with hashed storage, rotation, replay detection, and family revocation | **Preserve opaque Bearer tokens** (do not replace with stateless JWTs) | **IMPLEMENTED & TESTED** | Opaque tokens stored as hashes provide immediate server-side revocation, family-wide replay detection, and instant invalidation on password reset/logout—properties stateless JWTs lack without a stateful blocklist. |
| **Google OAuth** | `django-allauth` Google OAuth integration | Maintain `django-allauth` with strict domain/redirect hardening | **IMPLEMENTED** | Reuses battle-tested OAuth state and account-linking flows. |
| **Geographic Donor Discovery** | Persisted donor coordinates + bounding-box & Haversine filtering via `DonorProfileQuerySet.discoverable_near()` and `contactable()`; parity in `DonorSearchApiView` and `DonorDetailApiView` | PostGIS / indexed spatial queries only if scale benchmark requires it | **IMPLEMENTED & TESTED** (Haversine + bounding box); **PLANNED** (PostGIS evaluation) | Compatible with standard PostgreSQL (including Neon) without requiring PostGIS extensions yet; exact coordinates and exact distances remain hidden from public responses. |
| **Reverse-Proxy IP Extraction** | `TRUSTED_PROXY_IPS` setting + `client_ip_from_request()` in `apps/accounts/throttling.py` | Explicit trusted-proxy hop configuration across Gunicorn/Render/Nginx | **IMPLEMENTED & TESTED** (app layer); **PLANNED** (deployment proxy config) | Prevents `X-Forwarded-For` spoofing from untrusted remote addresses while preserving accurate rate-limiting behind verified proxies. |
| **Authorization & IDOR Protection** | `require_active_account()` helper (`apps/accounts/permissions.py`), method-scoped DRF `get_permissions()`, `accepted_connection_detail` returning `Http404` for unauthorized access | Uniform object-level authorization and consistent non-disclosure (`404`) across all private resources | **IMPLEMENTED & TESTED** (Phase 1 endpoints); **PLANNED** (broader audit) | Returning `404` instead of `403` for non-participants on private connections/conversations avoids leaking resource existence. |
| **Database & Migrations** | PostgreSQL 17.11 (local Docker) / Neon Postgres (staging) | PostgreSQL with read/write optimization, connection pooling, and query profiling | **IMPLEMENTED** (local Docker & Neon schema); **PLANNED** (PgBouncer/read tuning) | Standard PostgreSQL avoids vendor lock-in while supporting transactional integrity and constraints. |
| **Cache, Broker & Background Jobs** | Redis 7.4 + Celery worker & Beat (`bcbd_dev` local Docker) | Isolated Redis keyspaces, dead-letter handling, idempotent tasks, and observability | **IMPLEMENTED** (local Docker); **PLANNED** (hardening & monitoring) | Existing Redis/Celery setup is sufficient for current async workloads. |
| **Real-Time Chat** | Short-interval polling of existing messages API with `client_message_id` idempotency | Evaluate Django Channels / WebSockets only if polling overhead is demonstrated by load testing | **IMPLEMENTED & TESTED** (polling + idempotency); **PLANNED** (WebSocket migration evaluation) | Polling avoids premature ASGI/WebSocket infrastructure complexity while guaranteeing duplicate-free message delivery. |
| **Observability & Load Testing** | Health endpoints (`/health/live/`, `/health/ready/` in `config/health.py`) + Django logging | Structured JSON logging, metrics (Prometheus/Grafana), and reproducible load tests | **IMPLEMENTED** (health checks); **PLANNED** (metrics & load testing) | No scalability or throughput claims are made until benchmark evidence is collected. |

---

## 4. Phase Progress Tracker

| Phase | Title | Branch / Commit | Status | Summary |
|---|---|---|---|---|
| **Phase 1** | Production Security & API Hardening | `hardening/phase1-api-security` (`9b08f124f629348883ae61162d47a0b0b25d346b`) -> merged into `deployment` (`2fd7181ab9cbb3133a517bd0b6c4c305c33913e8`) | **IMPLEMENTED, TESTED & MERGED** | Geographic API parity, trusted reverse-proxy IP extraction, connection IDOR `404` parity, blood-request API permissions/throttling, standardized `require_active_account()`. |
| **Phase 2** | Production-Like Local Infrastructure | `engineering/phase2-local-infrastructure` (pending commit/merge) | **IMPLEMENTED & TESTED** (config/static); runtime `up` **BLOCKED** (Docker daemon stopped) | Compose profiles (`infra`, `mail`), Gunicorn + Nginx reverse proxy, Mailpit dev-only SMTP, persistent Redis AOF volume, 8 GB RAM `mem_limit` budgets, and `docs/LOCAL_INFRASTRUCTURE.md`. |
| **Phase 3** | Geographic Search & PostGIS Evaluation | `engineering/phase3-postgis` (pending commit/merge) | **IMPLEMENTED & TESTED** (indexed bounding-box + Haversine; PostGIS deferred) | Evaluated PostGIS vs. current stack; added partial composite coordinate index `donors_geo_coords_idx` (`0004`) and single-query verification. |
| **Phase 4** | Background Task Reliability | `engineering/phase4-background-jobs` (pending commit/merge) | **IMPLEMENTED & TESTED** | Structured retry/timeout/failure logging without PII in `process_notification`, `expire_due_blood_requests_task` scheduled in `CELERY_BEAT_SCHEDULE`, and `tests/test_background_tasks.py`. |
| **Phase 5** | Real-Time Communication Evaluation | `engineering/phase5-realtime` (pending commit/merge) | **REVIEWED (NOT IMPLEMENTED)** | Evaluated `static/js/connection_chat.js` (4s–12s backoff polling, `visibilitychange` pause, `client_message_id` idempotency); retained HTTP polling and deferred Django Channels/WebSockets. |
| **Phase 6** | Monitoring, Logging, Backups & Recovery | `engineering/phase6-observability` (pending commit/merge) | **IMPLEMENTED & TESTED** (scripts/tests); live restore **BLOCKED** (Docker daemon stopped) | Structured JSON task events (`notification_retry`, `notification_failed`, `blood_requests_expired`), backup/retention & isolated restore-verification scripts, and `docs/OPERATIONAL_RUNBOOK.md`. |
| **Phase 7** | Load Testing & Performance Engineering | `engineering/phase7-load-testing` (pending commit/merge) | **IMPLEMENTED & TESTED** (in-process baseline); live Locust **BLOCKED** (Docker daemon stopped) | Added `infra/loadtest/locustfile.py`, `scripts/run_local_benchmark.py`, `tests/test_loadtest_config.py`, and measured in-process baseline in `docs/LOAD_TESTING.md`. |
| **Phase 8** | Production Readiness & Final Audit | `engineering/phase8-production-readiness` (pending commit/merge) | **IMPLEMENTED & TESTED** | Fixed Phase 3 index test expectation in `tests/test_donor_profile_model.py`, produced `docs/PRODUCTION_READINESS_REPORT.md`, and ran full test & security verification. |

---

## 5. Detailed Phase Records

### Phase 1 — Production Security & API Hardening

- **Branch:** `hardening/phase1-api-security` -> merged into `deployment`
- **Implementation Commit:** `9b08f124f629348883ae61162d47a0b0b25d346b`
- **Integration Merge Commit:** `2fd7181ab9cbb3133a517bd0b6c4c305c33913e8` (parent baseline `85042b78e5ddfd1e69546a9fe7138dbc57996abe`)
- **Status:** **IMPLEMENTED, TESTED & MERGED** (deployment proxy configuration remains **PLANNED**)

#### 5.1 Implemented Changes

1. **Geographic Donor API Parity (`apps/api/resource_views.py`, `apps/api/serializers.py`)**
   - Updated `DonorSearchApiView.get` to accept and validate `latitude`, `longitude`, and `radius_km`, integrating `discoverable_near()`.
   - Updated `DonorSearchSerializer` so `division` and `district` allow `null` (`allow_null=True, default=None`) when searching purely by geographic coordinates.
   - Updated `DonorDetailApiView.get` to use `contactable()` for donor lookup.
   - Preserved privacy of exact donor coordinates, phone numbers, and email addresses in API responses.

2. **Trusted Reverse-Proxy IP Handling (`config/settings/base.py`, `apps/accounts/throttling.py`)**
   - Added `TRUSTED_PROXY_IPS` configuration in `config/settings/base.py` (defaulting to an empty tuple `()`).
   - Added `client_ip_from_request()` in `apps/accounts/throttling.py` and wired `limited_by_ip` to use it.
   - Untrusted remote addresses cannot spoof `X-Forwarded-For` headers to bypass IP-based rate limiting.

3. **Connection Detail Privacy (`apps/connections/views.py`)**
   - Updated `accepted_connection_detail` so `PermissionDenied` and `ValidationError` map to `Http404`, matching the non-disclosure behavior of the conversation endpoint against IDOR probing while preserving valid participant access and consent checks.

4. **Blood Request API Permissions & Throttling (`apps/api/resource_views.py`)**
   - Added method-appropriate `get_permissions()` to `BloodRequestListCreateApiView` and `BloodRequestDetailApiView` so only active authenticated users can create or modify blood requests while preserving intended public read-only access.
   - Added `limited_by_ip` (`30` requests per `3600` seconds) to `BloodRequestDetailApiView.patch` and `BloodRequestTransitionApiView.post`.

5. **Account Status Enforcement Standardization (`apps/accounts/permissions.py`, `apps/governance/views.py`, `apps/donors/views.py`)**
   - Extracted and standardized the shared `require_active_account()` helper in `apps/accounts/permissions.py`.
   - Updated `privacy_settings` (`apps/governance/views.py`) and `donor_profile_editor` (`apps/donors/views.py`) to enforce active account status consistently.

#### 5.2 Files Modified in Phase 1

- `apps/api/resource_views.py`
- `apps/api/serializers.py`
- `apps/accounts/throttling.py`
- `apps/accounts/permissions.py`
- `apps/connections/views.py`
- `apps/governance/views.py`
- `apps/donors/views.py`
- `config/settings/base.py`
- `tests/test_api_resources.py`
- `tests/test_contact_requests.py`

#### 5.3 Observed Verification Results

All checks below were executed on `hardening/phase1-api-security` against the Phase 1 changes:

| Check | Command | Observed Result | Exit Code |
|---|---|---|---|
| **Focused Security & API Tests** | `$env:DJANGO_SETTINGS_MODULE = "config.settings.test"; .venv\Scripts\python.exe -m pytest tests/test_api_resources.py tests/test_contact_requests.py tests/test_donor_search.py tests/test_account_permissions.py -q` | `94 passed, 57 warnings, 8 subtests passed in 19.36s` | `0` |
| **Full Test Suite** | `$env:DJANGO_SETTINGS_MODULE = "config.settings.test"; .venv\Scripts\python.exe -m pytest -q` | `408 passed, 1 skipped, 183 warnings, 51 subtests passed in 208.23s (0:03:28)` | `0` |
| **Django System Check** | `.venv\Scripts\python.exe manage.py check --settings=config.settings.test` | `System check identified no issues (0 silenced).` | `0` |
| **Migration Check** | `.venv\Scripts\python.exe manage.py makemigrations --check --dry-run --settings=config.settings.test` | `No changes detected` | `0` |
| **Static Security Scan (Bandit)** | `.venv\Scripts\python.exe -m bandit -r apps config -q` | No issues reported | `0` |
| **Dependency Integrity** | `.venv\Scripts\python.exe -m pip check` | `No broken requirements found.` | `0` |
| **Whitespace / Diff Hygiene** | `git diff --check` | Clean | `0` |

#### 5.4 Known Limitations & Follow-Ups from Phase 1

- **Deployment Proxy Configuration (PLANNED):** `TRUSTED_PROXY_IPS` defaults to `()` for safety; staging/production deployments behind Render, Nginx, or a load balancer must explicitly configure trusted proxy IPs/CIDRs and verify `REMOTE_ADDR` behavior before relying on forwarded client IPs in production rate limiting.
- **Uncommitted Working Tree:** Phase 1 code and test changes are verified locally on `hardening/phase1-api-security` and have not yet been committed or merged into `deployment`.
- **No Production Load Benchmark Yet (NOT IMPLEMENTED):** Security hardening is verified by functional and security tests; throughput/latency under load has not been benchmarked.

---

### Phase 2 — Production-Like Local Infrastructure

- **Branch:** `engineering/phase2-local-infrastructure`
- **Parent Commit:** `2fd7181ab9cbb3133a517bd0b6c4c305c33913e8` (`deployment`)
- **Status:** **IMPLEMENTED & TESTED** (Compose schema, Nginx config, and quality gates verified; live container startup **BLOCKED** because Docker Desktop daemon is not running on the host)

#### 5.5 Implemented Changes

1. **Docker Compose Profiles & 8 GB RAM Resource Limits (`compose.yaml`)**
   - Preserved the default core profile (`db`, `redis`, `web`, `worker`, `beat`) with `mem_limit` totaling `1,920 MB` (`db: 512m`, `redis: 256m`, `web: 512m`, `worker: 384m`, `beat: 256m`).
   - Added persistent `redis_data` volume with `--appendonly yes` for Redis durability.
   - Added `infra` profile (`web-gunicorn` `512m` + `nginx` `128m`) running Gunicorn (`2` workers, `2` threads, `60s` timeout, `DJANGO_DEBUG=false`, `TRUSTED_PROXY_IPS` set for Docker bridge subnets) behind Nginx on `127.0.0.1:8080`.
   - Added development-only `mail` profile (`mailpit` `128m`) on `127.0.0.1:8025` / `1025`.
   - Decoupled `worker` and `beat` dependencies from `web` to `db` and `redis` healthy states so Celery runs cleanly under both default and `infra` profiles.

2. **Nginx Reverse Proxy Configuration (`infra/nginx/default.conf`)**
   - Configured upstream `web-gunicorn:8000` with `keepalive 16`, `client_max_body_size 10m`, `server_tokens off`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: same-origin`, forwarded headers (`X-Real-IP`, `X-Forwarded-For`, `X-Forwarded-Proto`), and quiet healthcheck proxying (`/health/live/`, `/health/ready/`).

3. **Documentation & Automated Config Tests (`docs/LOCAL_INFRASTRUCTURE.md`, `tests/test_infrastructure_config.py`)**
   - Added `docs/LOCAL_INFRASTRUCTURE.md` covering profiles, memory budget, Mailpit dev setup, safe shutdown (`down` without `-v`), and troubleshooting.
   - Added `tests/test_infrastructure_config.py` verifying Compose profiles, memory limits, persistent volumes, healthchecks, and Nginx directives.

#### 5.6 Observed Verification Results (Phase 2)

| Check | Command | Observed Result | Exit Code |
|---|---|---|---|
| **Compose Default Config** | `docker compose config --quiet` | Valid | `0` |
| **Compose All Profiles Config** | `docker compose --profile infra --profile mail config --quiet` | Valid | `0` |
| **Infrastructure Config Tests** | `$env:DJANGO_SETTINGS_MODULE = "config.settings.test"; .venv\Scripts\python.exe -m pytest tests/test_infrastructure_config.py -q` | `2 passed in 0.06s` | `0` |
| **Django System Check** | `.venv\Scripts\python.exe manage.py check --settings=config.settings.test` | `System check identified no issues (0 silenced).` | `0` |
| **Migration Check** | `.venv\Scripts\python.exe manage.py makemigrations --check --dry-run --settings=config.settings.test` | `No changes detected` | `0` |
| **Bandit / pip / git diff** | `bandit -r apps config -q`; `pip check`; `git diff --check` | Clean / No issues | `0` |

#### 5.7 Known Limitations (Phase 2)
- Live `docker compose --profile infra up -d --build` runtime verification was not executed because Docker Desktop (`//./pipe/dockerDesktopLinuxEngine`) was not running during execution.

---

### Phase 3 — Geographic Search & PostGIS Evaluation

- **Branch:** `engineering/phase3-postgis`
- **Parent Commit:** `408b5ffcaa1041649f94849df70902fc3a41060c` (`deployment`)
- **Status:** **IMPLEMENTED & TESTED** (PostGIS extension **NOT IMPLEMENTED / DEFERRED**; measured alternative implemented and verified)

#### 5.8 PostGIS Evaluation & Architectural Decision

- **Evaluation:** Switching `DonorProfile` to `django.contrib.gis.db.models.PointField` (`SRID 4326`, `GiST` index, `ST_DWithin` / `ST_Distance`) requires `GDAL`/`GEOS` native libraries in the Python runtime (missing on Windows `.venv` and absent from `Dockerfile`), `SpatiaLite` for the SQLite `:memory:` test suite (`config/settings/test.py`), and `postgis/postgis` images rather than `postgres:17.11-alpine`. For a single-country (Bangladesh) donor dataset with 5–50 km radius searches, adding ~300+ MB of native GIS dependencies and breaking SQLite unit-test portability is not justified.
- **Measured Alternative Implemented:** Kept standard `DecimalField` coordinates + SQL bounding-box pre-filtering + Python Haversine distance sorting, and added a **partial composite B-tree index** (`donors_geo_coords_idx`) on `(donation_area_latitude, donation_area_longitude)` scoped to rows where both coordinates and `location_confirmed_at` are non-null (`apps/donors/models.py`, migration `0004_donorprofile_donors_geo_coords_idx.py`).
- **Rollback Strategy:** Reversible via `python manage.py migrate donors 0003` (drops only the index without touching donor coordinate data).

#### 5.9 Files Modified in Phase 3

- `apps/donors/models.py`
- `apps/donors/migrations/0004_donorprofile_donors_geo_coords_idx.py`
- `tests/test_donor_search.py`

#### 5.10 Observed Verification Results (Phase 3)

| Check | Command | Observed Result | Exit Code |
|---|---|---|---|
| **Geo & API Tests** | `$env:DJANGO_SETTINGS_MODULE = "config.settings.test"; .venv\Scripts\python.exe -m pytest tests/test_donor_search.py tests/test_api_resources.py -q` | `40 passed, 37 warnings, 8 subtests passed in 14.47s` (including `assertNumQueries(1)` for `discoverable_near()`) | `0` |
| **Django / Migration / Bandit / pip / diff** | `check`, `makemigrations --check --dry-run`, `bandit -r apps config -q`, `pip check`, `git diff --check` | All clean / `No changes detected` | `0` |

#### 5.11 Known Limitations (Phase 3)
- `discoverable_near()` still evaluates exact Haversine distance and sorts in Python over the SQL bounding-box candidate set, returning a Python `list` rather than a lazy database `QuerySet`. Revisit PostGIS if nationwide donor counts grow large enough that bounding-box candidate sets exceed acceptable memory/latency bounds in Phase 7 benchmarks.

---

### Phase 4 — Background Task Reliability

- **Branch:** `engineering/phase4-background-jobs`
- **Parent Commit:** `9264c40635a3db518157a356c7022f1254ea98bd` (`deployment`)
- **Status:** **IMPLEMENTED & TESTED**

#### 5.12 Implemented Changes

1. **Notification Failure & Timeout Observability (`apps/notifications/tasks.py`)**
   - Added structured `logger.warning` on transient delivery retries and `SoftTimeLimitExceeded`, and `logger.error` when `max_retries` is exhausted or `PermanentNotificationDeliveryError` is raised.
   - Logs record only `notification_id`, `channel`, `retry`/`max_retries`, and `error_type`—never recipient email, phone number, or message body.
   - `SoftTimeLimitExceeded` now retries up to `max_retries` and transitions the outbox row to `DeliveryStatus.FAILED` if exhausted, preventing silent stuck `PENDING` rows.

2. **Scheduled Expired Blood Request Cleanup (`apps/requests/tasks.py`, `config/settings/base.py`)**
   - Added `expire_due_blood_requests_task` (`acks_late=True`, `autoretry_for=(OperationalError,)`, bounded `batch_size` `1..500`) delegating to `expire_due_blood_requests()`.
   - Registered `"expire-due-blood-requests-every-5-minutes"` (`300.0s`) in `CELERY_BEAT_SCHEDULE`.

3. **Regression Tests (`tests/test_background_tasks.py`)**
   - Verified transient retry logging (without recipient PII), permanent failure `FAILED` transition, `SoftTimeLimitExceeded` retry + exhaustion, `redrive_pending_notifications` bounds & stable `task_id`, and `expire_due_blood_requests_task` + Beat schedule registration.

#### 5.13 Observed Verification Results (Phase 4)

| Check | Command | Observed Result | Exit Code |
|---|---|---|---|
| **Background Task & Blood Request Tests** | `$env:DJANGO_SETTINGS_MODULE = "config.settings.test"; .venv\Scripts\python.exe -m pytest tests/test_background_tasks.py tests/test_blood_requests.py -q` | `12 passed in 2.72s` | `0` |
| **Django / Migration / Bandit / pip / diff** | `check`, `makemigrations --check --dry-run`, `bandit -r apps config -q`, `pip check`, `git diff --check` | All clean / `No changes detected` | `0` |

#### 5.14 Known Limitations (Phase 4)
- Broker/Redis round-trip execution under a live Celery worker was not run because Docker Desktop daemon is stopped on this host; task logic and retry/idempotency contracts were verified in eager test mode with mocked adapters.

---

### Phase 5 — Real-Time Communication Evaluation

- **Branch:** `engineering/phase5-realtime`
- **Parent Commit:** `a4c802adb02687aab422cccdd7d7cfffc0059170` (`deployment`)
- **Status:** **REVIEWED (NOT IMPLEMENTED — HTTP POLLING RETAINED)**

#### 5.15 Evaluation & Architectural Decision

- **Inspected Implementation (`static/js/connection_chat.js`, `apps/connections/views.py`, `apps/api/resource_views.py`):**
  - The existing chat client polls the messages endpoint every `4,000 ms` (`basePollIntervalMs = 4000`), backs off exponentially up to `12,000 ms` (`maxPollIntervalMs = 12000`) on consecutive errors, pauses polling on `visibilitychange` (hidden), `pagehide`, and `beforeunload`, and deduplicates sends via `client_message_id` idempotency.
- **Decision:** **Do not introduce Django Channels / WebSockets** in this phase. For blood-donation coordination (1-to-1 accepted requester/donor messaging), 4-second incremental polling is sufficient, avoids adding `channels` / `channels-redis` / separate ASGI WebSocket worker memory overhead on the 8 GB RAM host, and preserves existing session/opaque-token auth and HTTP rate-limiting without duplicating authorization logic across WebSocket consumers.
- **Revisit Trigger:** Only if Phase 7 load testing or production telemetry demonstrates unacceptable polling DB/HTTP overhead at scale.

---

### Phase 6 — Monitoring, Logging, Backups & Recovery

- **Branch:** `engineering/phase6-observability`
- **Parent Commit:** `d7a85e7c5fa3fa29c74e8bfb75524f88ab97fc94` (`deployment`)
- **Status:** **IMPLEMENTED & TESTED** (logging, health checks, PowerShell AST & unit tests verified; live `pg_dump`/`pg_restore` execution **BLOCKED** while Docker Desktop daemon is stopped)

#### 5.16 Implemented Changes

1. **Structured Task Event Logging (`config/logging.py`, `apps/notifications/tasks.py`, `apps/requests/tasks.py`)**
   - Added `notification_retry`, `notification_failed`, and `blood_requests_expired` to `JsonFormatter`'s `_EVENTS` allowlist (and `notification_retry`/`notification_failed` to `_ERROR_TYPE_EVENTS`).
   - Wired `event` fields in `process_notification` and `expire_due_blood_requests_task` without logging recipient PII or secrets.
   - `SENTRY_DSN` remains **NOT CONFIGURED** (optional production setting).

2. **Database Backup, Retention & Restore Verification (`scripts/backup_local_db.ps1`, `scripts/verify_backup_restore.ps1`, `docs/OPERATIONAL_RUNBOOK.md`)**
   - `scripts/backup_local_db.ps1`: Dumps local PostgreSQL in custom format (`-Fc`) to host `backups/` with non-empty verification and retention pruning (`RetainCount = 7`).
   - `scripts/verify_backup_restore.ps1`: Restores into isolated `bcbd_restore_verify`, checks public tables & `django_migrations`, and drops the temporary DB in `finally` (refusing to target `bcbd_dev` or `postgres`).
   - `docs/OPERATIONAL_RUNBOOK.md`: Documents `/health/live/`, `/health/ready/`, structured logging, Redis/Celery checks, and backup/restore verification.

3. **Tests (`tests/test_observability_ops.py`)**
   - Verified `JsonFormatter` PII-free serialization of `notification_failed`, `/health/ready/` `503` on Redis outage, and backup/restore script safety guards.

#### 5.17 Observed Verification Results (Phase 6)

| Check | Command | Observed Result | Exit Code |
|---|---|---|---|
| **PowerShell AST Check** | `Parser::ParseFile` on `backup_local_db.ps1` & `verify_backup_restore.ps1` | `PS_PARSE_OK` | `0` |
| **Observability & Task Tests** | `$env:DJANGO_SETTINGS_MODULE = "config.settings.test"; .venv\Scripts\python.exe -m pytest tests/test_observability_ops.py tests/test_health_logging.py tests/test_background_tasks.py -q` | `22 passed, 10 warnings in 2.89s` | `0` |
| **Django / Migration / Bandit / pip / diff** | `check`, `makemigrations --check --dry-run`, `bandit -r apps config -q`, `pip check`, `git diff --check` | All clean / `No changes detected` | `0` |

#### 5.18 Known Limitations (Phase 6)
- A backup is not operationally verified until `scripts/verify_backup_restore.ps1` executes against a running PostgreSQL container; live restore testing remains **BLOCKED** until Docker Desktop is started on the host.

---

### Phase 7 — Load Testing & Performance Engineering

- **Branch:** `engineering/phase7-load-testing`
- **Parent Commit:** `badcce5589fa2b8488afacf6f9ddf3fb4cc8d2da` (`deployment`)
- **Status:** **IMPLEMENTED & TESTED** (Locust suite + in-process micro-benchmark executed; live `nginx`+`web-gunicorn` concurrency test **BLOCKED** while Docker Desktop daemon is stopped)

#### 5.19 Implemented Changes

1. **Locust Suite (`infra/loadtest/locustfile.py`)**
   - Defined `BloodConnectGuestUser` and `BloodConnectAuthenticatedUser` covering `/health/live/`, `/api/v1/auth/token/`, `/api/v1/donors/` (admin + geographic), `/api/v1/blood-requests/`, and `/api/v1/connections/<id>/messages/` (recognizing `429` throttling).

2. **In-Process Micro-Benchmark & Documentation (`scripts/run_local_benchmark.py`, `docs/LOAD_TESTING.md`, `tests/test_loadtest_config.py`)**
   - Measured `50` sequential requests per scenario against SQLite `:memory:` with `25` synthetic geographic donors:
     - `health_live`: `121.81` RPS, `p50=0.468 ms`, `p95=0.867 ms`, `error_rate=0.0`
     - `api_donor_geo_search`: `146.05` RPS, `p50=8.766 ms`, `p95=11.683 ms`, `non-200=0.4` (`30` x `200`, `20` x `429` from `30/3600s` IP throttle)
     - `api_blood_request_list`: `291.93` RPS, `p50=3.021 ms`, `p95=5.507 ms`, `error_rate=0.0`

#### 5.20 Observed Verification Results (Phase 7)

| Check | Command | Observed Result | Exit Code |
|---|---|---|---|
| **Local Benchmark** | `.venv\Scripts\python.exe scripts/run_local_benchmark.py` | Completed 3 scenarios x 50 iterations | `0` |
| **Load-Test Config Tests** | `$env:DJANGO_SETTINGS_MODULE = "config.settings.test"; .venv\Scripts\python.exe -m pytest tests/test_loadtest_config.py -q` | `2 passed in 0.05s` | `0` |
| **Django / Migration / Bandit / pip / diff** | `check`, `makemigrations --check --dry-run`, `bandit -r apps config -q`, `pip check`, `git diff --check` | All clean / `No changes detected` | `0` |

---

### Phase 8 — Production Readiness & Final Audit

- **Branch:** `engineering/phase8-production-readiness`
- **Parent Commit:** `442095cf253f7c69e2e86e571ccb79a18daa3489` (`deployment`)
- **Status:** **IMPLEMENTED & TESTED** (local verification complete; external provider integrations and live Docker runtime checks documented as **NOT CONFIGURED** / **BLOCKED**)

#### 5.21 Implemented Changes

1. **Test Alignment (`tests/test_donor_profile_model.py`)**
   - Updated `DonorProfileModelTests.test_schema_indexes_match_donor_search_paths` to include the Phase 3 `("donation_area_latitude", "donation_area_longitude")` partial index.

2. **Production Readiness Report (`docs/PRODUCTION_READINESS_REPORT.md`)**
   - Consolidated readiness checklist, environment variables, security/privacy posture, rollback/recovery procedures, and explicit **NOT CONFIGURED** / **BLOCKED** boundaries.

#### 5.22 Observed Verification Results (Phase 8 / Final)

| Check | Command | Observed Result | Exit Code |
|---|---|---|---|
| **Full Test Suite** | `$env:DJANGO_SETTINGS_MODULE = "config.settings.test"; .venv\Scripts\python.exe -m pytest -q` | `421 passed, 1 skipped, 184 warnings, 51 subtests passed in 211.40s (0:03:31)` | `0` |
| **Django System Check** | `.venv\Scripts\python.exe manage.py check --settings=config.settings.test` | `System check identified no issues (0 silenced).` | `0` |
| **Migration Consistency** | `.venv\Scripts\python.exe manage.py makemigrations --check --dry-run --settings=config.settings.test` | `No changes detected` | `0` |
| **Bandit / pip / diff** | `bandit -r apps config -q`; `pip check`; `git diff --check` | Clean / No issues | `0` |

- **Final Independent Audit & Docker Runtime Verification:** Completed in [FINAL_ENGINEERING_AUDIT.md](FINAL_ENGINEERING_AUDIT.md) (`421 passed, 1 skipped, 51 subtests passed`, exit `0`; live backup/restore into `bcbd_restore_verify`, Celery `worker`/`beat`, `web-gunicorn`+`nginx` on `:8080`, and 5-user Locust run `48 reqs, 0% fails, p95=150ms` all passed). External providers (`BREVO_API_KEY`, `SMS_API_KEY`, `SENTRY_DSN`) remain **NOT CONFIGURED** locally.

When completing a future phase, append a new subsection following this structure:

- **Branch & Commit:** `<branch-name>` (`<commit-sha>`)
- **Status:** `IMPLEMENTED` / `TESTED` / `BLOCKED`
- **Implemented Changes:** Exact modules, settings, and architectural rationale.
- **Files Changed:** Complete list of added/modified files.
- **Observed Verification Results:** Exact commands, exit codes, and pass/skip/fail counts.
- **Limitations & Follow-Ups:** Any remaining gaps, environment dependencies, or deferred items.

---

## 6. Final Faculty Report & Defense Reference Map

This section maps the contents of this log to the deliverables required for the practicum final report and defense:

1. **System Architecture Evolution:** Section 3 (*Current vs. Target Architecture Decisions*) documents why each technology choice was made (including preserving opaque Bearer tokens over JWTs and Haversine/bounding-box queries over premature PostGIS).
2. **Implemented Features & Security Improvements:** Section 5 (*Detailed Phase Records*) provides an auditable trail of every security control, privacy boundary, and API contract improvement.
3. **Verification & Evidence Discipline:** Every phase record separates **IMPLEMENTED & TESTED** capabilities from **PLANNED** work, with exact test counts and command exit codes—preventing unverified claims during faculty evaluation.
4. **Reproducibility & Safe Operations:** All work is tracked against `https://github.com/shrabon23103039/BloodConnect-BD` with explicit branch/commit baselines and zero exposure of secrets, tokens, or personal data.
