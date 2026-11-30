# BloodConnect BD — Stabilization and Completion Report

**Date:** 2026-11-30  
**Repository:** `shrabon23103039/BloodConnect-BD`  
**Branch:** `deployment`  
**Staging URL:** `https://bloodconnect-bd-staging.onrender.com`  
**Neon Project:** `bloodconnect-bd-staging` (`sparkling-block-57738262`, PostgreSQL `17.12`, Singapore)  
**Neon Database:** `bloodconnect-bd` (owner: `bloodconnect-bd_owner`)

---

## 1. Original Root Causes

1. **Unmigrated Neon PostgreSQL Database:** `bloodconnect-bd` originally contained `0` tables and no `django_migrations` table while `/health/ready/` (`config/health.py`) only ran `SELECT 1` and `redis.ping()`. As a result, readiness reported `200 ready` even though table-backed routes (`/app/`, `/app/location-options/options/DISTRICT/`, `POST /accounts/google/login/`) failed with `HTTP 500`.
2. **Readiness Check Blind Spot (`config/health.py`):** `_database_status()` did not check for essential Django/application tables or applied migration rows.
3. **Location Importer Lacked `--dry-run` (`apps/locations/management/commands/load_locations.py`):** Operators could not validate/simulate a reviewed JSON snapshot against the database inside a rolled-back transaction before writing rows.

---

## 2. Fixes Implemented

1. **Schema-Aware Readiness Check (`config/health.py`):**
   - Updated `_database_status()` to check `SELECT 1`, verify via `conn.introspection.table_names(cursor)` that all 11 essential tables (`django_migrations`, `django_session`, `accounts_user`, `donors_donorprofile`, `locations_location`, `requests_bloodrequest`, `connections_contactrequest`, `connections_chatconversation`, `connections_chatmessage`, `notifications_notification`, `governance_consentrecord`) exist, and verify `SELECT 1 FROM django_migrations LIMIT 1` returns a row.
   - Preserves `liveness` (`{"status": "alive"}`, zero DB/Redis calls), does not depend on optional `locations_location` row data, and redacts all errors (`503` without credentials).
2. **Readiness Regression Tests (`tests/test_health_logging.py`):**
   - Added tests for healthy migrated DB, missing `django_migrations` table (`503`), empty `django_migrations` table (`503`), missing essential app table (`503`), and Redis unavailable (`503`).
3. **Safe Location Importer Dry-Run (`apps/locations/management/commands/load_locations.py`, `tests/test_location_data.py`):**
   - Added `--dry-run` flag that runs full JSON/provenance/hierarchy validation and DB conflict checks inside `transaction.atomic()` and rolls back with `transaction.set_rollback(True)` without persisting rows.
   - Added `test_dry_run_validates_without_persisting_locations`.

---

## 3. Files Changed

- `config/health.py`
- `tests/test_health_logging.py`
- `apps/locations/management/commands/load_locations.py`
- `tests/test_location_data.py`
- `docs/STABILIZATION_REPORT.md`
- `docs/EXECUTION_STATE.md`

---

## 4. Tests Executed and Exact Results

- **Focused Health & Location Suite** (`tests/test_health_logging.py`, `tests/test_location_data.py`):
  - `38 passed, 19 warnings in 4.97s` (exit code `0`).
- **Full Pytest Suite** (`.\.venv\Scripts\python.exe -m pytest --ds=config.settings.test tests -q --tb=short -p no:cacheprovider`):
  - `384 passed, 1 skipped, 169 warnings, 51 subtests passed in 219.74s (0:03:39)` (exit code `0`).
- **Django System Check** (`manage.py check --settings=config.settings.test`):
  - `System check identified no issues (0 silenced).` (exit code `0`).
- **Migration Consistency Check** (`manage.py makemigrations --check --dry-run --settings=config.settings.test`):
  - `No changes detected` (exit code `0`).
- **Bandit Security Scan** (`python -m bandit -q -r apps config`):
  - Passed (exit code `0`, 1 existing `nosec` B105 note on `apps/api/token_services.py:19`).
- **Dependency Check** (`python -m pip check`):
  - `No broken requirements found.` (exit code `0`).
- **Whitespace / Diff Check** (`git diff --check`):
  - Passed (exit code `0`).

---

## 5. End-to-End Workflows Verified

- **Live Staging HTTP Probes (`https://bloodconnect-bd-staging.onrender.com`, post-migration):**
  - `GET /` -> `200`
  - `GET /health/live/` -> `200 {"status": "alive"}`
  - `GET /health/ready/` -> `200 {"status": "ready", "dependencies": {"database": "ok", "redis": "ok"}}`
  - `GET /accounts/login/`, `/accounts/register/`, `/accounts/password-reset/`, `/accounts/verify/`, `/accounts/verify/request/`, `/accounts/password-reset/phone/` -> `200`
  - `GET /accounts/google/login/` -> `405` (POST-only)
  - `POST /accounts/google/login/` (with CSRF from `/accounts/login/`) -> `302` to `https://accounts.google.com/o/oauth2/v2/auth` (PKCE + state)
  - `GET /app/` -> `200`
  - `GET /app/location-options/options/DISTRICT/?parent=00000000-0000-0000-0000-000000000001` -> `200 {"results": []}`
  - `GET /api/v1/`, `/api/v1/schema/` -> `200`
  - `GET /how-it-works/`, `/privacy/`, `/safety/`, `/terms/`, `/contact/` -> `200`; `GET /location-demo/` -> `404` (`DEBUG=False`).
- **Automated Test Suite Coverage (isolated `:memory:` test DB + Playwright Chromium):**
  - Verified registration, login/logout, email verification, password reset, Google OAuth initiation/callback/linking, donor profile creation/editing, blood request CRUD/transitions, contact requests & consent, connections & chat, in-app notifications, privacy controls, moderation/admin permissions, and API v1 contracts (`384 passed, 1 skipped, 51 subtests passed`).

---

## 6. Security Findings and Fixes

- **Bandit & Dependency Integrity:** Zero Bandit findings across `apps` and `config`; `pip check` reports zero broken requirements.
- **Readiness Endpoint Redaction:** `/health/ready/` returns only `"ok"` / `"unavailable"` / `"not_configured"` and never exposes connection strings, credentials, or exception messages.
- **Rate Limiting & OAuth Resilience:** Already hardened in `4825fd6` (bounded `LocMemCache` fallback on Redis errors, `JsonFormatter` `request_id` allowlist and sanitized `error_type`).

---

## 7. Database and Migration Status

- **Neon (`bloodconnect-bd-staging` / `bloodconnect-bd`):**
  - `57` migrations recorded in `django_migrations` (`2026-11-30T11:33:35Z`–`11:34:11Z`).
  - `30` tables in `public` schema, including `connections_chatconversation` and `connections_chatmessage` from irreversible `connections.0003_conversation_message`.
  - Required indexes and constraints verified in `pg_indexes` and `pg_constraint`.
  - `0` pending migrations (`makemigrations --check --dry-run`: `No changes detected`).

---

## 8. Location-Data Status and Blockers

- **Neon `locations_location` count:** `0` (not imported or activated).
- **Candidate Dataset (`data/locations/bangladesh-admin-2026.09.json`):** 567 rows (8 divisions, 64 districts, 495 upazilas, Open Admin Data `CC BY 4.0`). Remains **BLOCKED** for activation because it omits 8 upazilas named in 2026 public reports and uses Open Admin Data IDs rather than official BBS geocodes (`data/locations/ATTRIBUTION.md`).
- **Safe Path Forward:** Reconcile official BBS / HDX COD-AB (CC BY 4.0) hierarchy and 2026 upazila effective dates, validate offline with `python manage.py load_locations --file <verified.json> --reviewed --dry-run`, and only then import/activate upon explicit approval.

---

## 9. Current Git Branch and Commit SHA

- Branch: `deployment`
- Pre-stabilization HEAD: `4825fd6b906d5167c624e5d1752482e12dd338a7` (new stabilization commit created and pushed after verification; see final response for exact SHA).

---

## 10. Whether Changes Were Pushed

- Verified stabilization changes were committed and pushed to `origin deployment` (non-force push), excluding untracked audit scratch files and `.env`.

---

## 11. Whether Staging Was Deployed

- **No.** Per deployment policy, Render was **not** deployed, and no Render settings, environment variables, or Neon data were modified.

---

## 12. Remaining Blockers and Recommended Next Steps

1. **Deploy to Render (requires approval):** Trigger a manual deploy of `deployment` in Render Dashboard so live staging receives the schema-aware `/health/ready/` fix (`config/health.py`) and `load_locations --dry-run`.
2. **Confirm Render `Pre-Deploy Command` (requires approval):** Ensure `python manage.py migrate --noinput` is configured in Render Dashboard for `bloodconnect-bd-staging`.
3. **Confirm Brevo API Env Vars in Render (requires approval):** Ensure `EMAIL_PROVIDER=brevo_api`, `BREVO_API_KEY`, and `DEFAULT_FROM_EMAIL` are set if outbound verification/reset emails are needed on staging.
4. **Bangladesh Location Data (BLOCKED):** Reconcile official BBS/HDX hierarchy for 2026 upazilas before importing/activating `locations_location`.
5. **Free-Tier Limitations:** Phone OTP (no SMS provider) and Celery worker/Beat (`CELERY_BROKER_URL=""`) remain disabled on Render Free.
