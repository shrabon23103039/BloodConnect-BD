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
- Full commit SHA (`HEAD` and `origin/deployment`): `646f77e0bb1a7b2d2a4e4516a5da411b5e94c2fa`

---

## 10. Whether Changes Were Pushed

- **Yes.** `646f77e0bb1a7b2d2a4e4516a5da411b5e94c2fa` was pushed to `origin/deployment` (non-force push).

---

## 11. Whether Staging Was Deployed & Post-Deployment Verification (2026-11-30)

- **Yes (via Render Auto-Deploy):** User-provided Render Dashboard status shows commit `646f77e` deployed with `Auto-Deploy`. Local `git rev-parse HEAD` and `git ls-remote origin deployment` confirm `646f77e` corresponds to `646f77e0bb1a7b2d2a4e4516a5da411b5e94c2fa` (note: Render API/logs are not directly accessible from this environment).
- **Neon Essential Tables Confirmed:** Read-only Neon query confirmed all 11 essential tables checked by `config/health.py` (`accounts_user`, `connections_chatconversation`, `connections_chatmessage`, `connections_contactrequest`, `django_migrations`, `django_session`, `donors_donorprofile`, `governance_consentrecord`, `locations_location`, `notifications_notification`, `requests_bloodrequest`) exist in `public`.
- **Automated Non-Destructive Live Checks (16/16 PASS, zero accounts/emails created):**
  - `GET /health/live/` -> `200 {"status": "alive"}` (`X-Request-ID=93c2f75ed5bd4b5794ff4e4b2d58c9c1`)
  - `GET /health/ready/` -> `200 {"status": "ready", "dependencies": {"database": "ok", "redis": "ok"}}` (`X-Request-ID=eea83d127a594d5280ba91785b99fda2`)
  - `GET /`, `/accounts/login/`, `/accounts/register/`, `/accounts/password-reset/`, `/app/`, `/api/v1/` -> `200`
  - `GET /app/requests/`, `/app/donor-profile/`, `/app/notifications/` -> `302` to `/accounts/login/?next=...`
  - `GET /accounts/google/login/` -> `405`; `POST /accounts/google/login/` (CSRF) -> `302` to `https://accounts.google.com/o/oauth2/v2/auth` (PKCE + state)
  - `POST /accounts/password-reset/` (nonexistent email, 0 emails sent) -> `302 /accounts/password-reset/done/` (confirms non-Dummy backend)
  - `GET /app/location-options/options/DISTRICT/?parent=00000000-0000-0000-0000-000000000001` -> `200 {"results": []}`; `.../INVALID/...` -> `400`
- **Not Yet Tested Live:** Authenticated user workflows (live email registration/verification, Brevo `201` inbox receipt, password-reset confirmation, Google OAuth callback completion, donor profile save, blood request creation) require a controlled user account/inbox.

---

1. **Brevo Diagnostic Logging & Status Classification (`apps/accounts/email_backends.py`, `config/logging.py`, `tests/test_brevo_email_backend.py`):**
   - Added `brevo_email_accepted` (`status_code`, `has_message_id`) and `brevo_email_delivery_failed` (`error_type`, `status_code`, `error_category`) logging and allowlisted them in `JsonFormatter` (`bloodconnect.email`) without exposing API keys, verification codes, recipients, or message bodies.
2. **Google Maps Browser Key Support (`config/settings/base.py`, `development.py`, `test.py`, `apps/donors/views.py`, `apps/requests/views.py`, `render-free.yaml`, `docs/FREE_TIER_STAGING.md`):**
   - **Root Cause:** `GOOGLE_MAPS_BROWSER_API_KEY` was previously read only in `config/settings/development.py`, and `donor_search`, `donor_profile_editor`, and `_request_form_context` suppressed it whenever `settings.DEBUG` was `False`.
   - **Fix:** Moved `GOOGLE_MAPS_BROWSER_API_KEY` loading into `config/settings/base.py` (defaulting to `""` in `test.py` unless overridden), removed the `if settings.DEBUG else ""` gate in `apps/donors/views.py` and `apps/requests/views.py`, and added `GOOGLE_MAPS_BROWSER_API_KEY` (`sync: false`) to `render-free.yaml` and `docs/FREE_TIER_STAGING.md`.
   - **Required Google Cloud APIs & Referrers:** Browser-restricted key must enable **Maps JavaScript API**, **Places API (New)**, and **Geocoding API** with HTTP referrers `http://localhost:8000/*`, `http://127.0.0.1:8000/*`, and `https://bloodconnect-bd-staging.onrender.com/*`.
   - **Live Local Playwright Verification (`http://127.0.0.1:8000/app/`):** Using `.env`'s `GOOGLE_MAPS_BROWSER_API_KEY` in-memory, `/app/` displayed `"Map and address search are ready."`, returned `10` Places suggestions for `"Mirpur"`, selected `"Mirpur-1, Dhaka, Bangladesh"` (`"Location selected. Review the pin, then confirm."`), toggled `10 km` radius preview (`aria-pressed="true"`), and showed zero Google authorization errors.
3. **Server-Side Geographic Donor Search (`apps/donors/models.py`, `search_forms.py`, `views.py`, `templates/donors/search.html`, `static/js/donor_search.js`, `static/js/location_picker.js`, `tests/test_donor_search.py`, `tests/e2e/test_location_selectors.py`):**
   - Implemented `DonorProfileQuerySet.discoverable_near(latitude, longitude, radius_km)` using `DonorProfile.donation_area_latitude`/`longitude` (persisted with `DONOR_AREA_STORAGE` + `DONOR_DISCOVERY` consent; no new migration or PostGIS extension required), SQL bounding-box pre-filter, exact Haversine distance filtering, and distance ordering without exposing donor coordinates.
   - Added `latitude`, `longitude`, and `radius_km` (`5`, `10`, `20`, `50` km) validation to `DonorSearchForm` and wired `location_picker.js` + `donor_search.js` to submit coordinates and radius on Find Donors while preserving administrative search and browser geolocation fallback.
4. **Full Verification Suite (latest run):**
   - `.\.venv\Scripts\python.exe -m pytest --ds=config.settings.test tests -q --tb=short -p no:cacheprovider`: **`388 passed, 1 skipped, 171 warnings, 51 subtests passed in 264.79s (0:04:24)`** (exit `0`).
   - `manage.py check --settings=config.settings.test`, `makemigrations --check --dry-run --settings=config.settings.test`, `bandit -q -r apps config`, and `git diff --check`: all passed (exit `0`).

---

## 12. Remaining Blockers and Recommended Next Steps

1. **Push & Deploy to Render (requires approval):** Push local `deployment` commit and deploy to Render so staging receives Brevo diagnostic logging and `GOOGLE_MAPS_BROWSER_API_KEY` support (`DEBUG=False`).
2. **Render Environment Variable (requires approval):** Set `GOOGLE_MAPS_BROWSER_API_KEY` in Render Dashboard (`bloodconnect-bd-staging`) with a browser-restricted key allowing `https://bloodconnect-bd-staging.onrender.com/*` and **Maps JavaScript API**, **Places API (New)**, and **Geocoding API**.
3. **Controlled Authenticated Smoke Tests (manual):** Exercise email verification, password reset inbox receipt, Google OAuth callback, donor profile, blood request creation, and live staging Maps autocomplete after deploy.
4. **Confirm Render `Pre-Deploy Command` & Logs (Render Dashboard):** Confirm `python manage.py migrate --noinput` and inspect Render runtime/deploy logs in the Render Dashboard.
5. **Bangladesh Location Data (BLOCKED):** Reconcile official BBS/HDX hierarchy for 2026 upazilas before importing/activating `locations_location`.
6. **Free-Tier Limitations:** Phone OTP (no SMS provider) and Celery worker/Beat (`CELERY_BROKER_URL=""`) remain disabled on Render Free.
