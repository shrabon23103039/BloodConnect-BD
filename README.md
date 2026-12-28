<div align="center">
  <img src="docs/architecture/social-preview.png" alt="BloodConnect BD — people-first donor discovery and consent-first contact" width="100%">

  <h1>BloodConnect BD</h1>
  <p><strong>A privacy-first platform for discovering potential blood donors and coordinating contact.</strong></p>

  <p>
    <a href="https://github.com/shrabon23103039/BloodConnect-BD/actions/workflows/ci.yml"><img src="https://github.com/shrabon23103039/BloodConnect-BD/actions/workflows/ci.yml/badge.svg?branch=master" alt="CI workflow status"></a>
    <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-yellow.svg" alt="MIT License"></a>
    <img src="https://img.shields.io/badge/Python-3.14-3776AB?logo=python&logoColor=white" alt="Python 3.14">
    <img src="https://img.shields.io/badge/Django-5.2-092E20?logo=django&logoColor=white" alt="Django 5.2">
    <img src="https://img.shields.io/badge/PostgreSQL-17-4169E1?logo=postgresql&logoColor=white" alt="PostgreSQL 17">
    <img src="https://img.shields.io/badge/Docker-Compose-2496ED?logo=docker&logoColor=white" alt="Docker Compose">
  </p>
</div>

BloodConnect BD is a Bangladesh-focused, peer-to-peer donor discovery and coordination project. Recipients can find potential contacts and send a contact request; donors choose whether to accept before any donor-selected contact channel is disclosed.

> **Safety:** BloodConnect BD is not a blood bank, healthcare provider, or clinical decision-support system. Search results do not establish medical eligibility or compatibility and do not guarantee a response or donation. Clinical decisions belong to qualified healthcare professionals and authorized facilities.

## Why this project

People seeking blood often depend on scattered contacts and informal networks. BloodConnect BD provides structured search and request workflows while keeping donor contact details private until the donor accepts and has opted to share the relevant channel.

## Features

- Account registration, email or phone-only login, optional Google sign-in, logout, identifier verification, and password recovery. Active email accounts may add a verified secondary phone for consent-gated donor contact; it does not change sign-in or password-reset behavior.
- Donor profiles with self-reported availability, visibility, and discovery consent.
- Potential donor discovery by exact blood-group label and currently supported administrative area.
- Donors can select a general donation area in their private profile using Google Maps Places/geocoding or a map pin, then confirm and separately consent to private storage. This selector does not request browser GPS or enable donor matching; profiles without supported administrative locations remain outside current search.
- Request creation with a requester-confirmed Places/map area, editing, cancellation, closure, and expiry. Public listings show only the general-area label; exact request coordinates and Place IDs stay private.
- Donor-controlled contact request acceptance or decline, with consent-gated disclosure.
- Accepted-request text chat with participant authorization and rate-limited WebSocket sends; chat is not production-ready while retention and account-deletion policy remains unresolved.
- In-app notifications, user reports and blocks, moderator workflows, and minimized audit events.
- Aggregate operational metrics with small-count suppression.
- Versioned Django REST Framework API under `/api/v1/` for current documented endpoints.
- Development-only standalone location demo at `/location-demo/`, sharing the client-side picker used on `/app/`; requester coordinates are not submitted to BloodConnect or persisted by either page.
- Responsive Django templates, locally vendored Bootstrap assets, PostgreSQL, Redis, and Celery.

## Technology

| Layer | Technology |
|---|---|
| Web application | Python 3.14, Django 5.2, Django REST Framework |
| Data | PostgreSQL 17, Django ORM |
| Background work/cache | Celery, Redis |
| UI | Django templates, Bootstrap 5.3.8, custom CSS |
| Local services | Docker Compose |
| Production serving configuration | Daphne ASGI, WhiteNoise, proposed Render Blueprint |
| Tests and security checks | pytest, pytest-django, Playwright, Bandit, pip-audit |

The versions shown are the repository's pinned development/runtime baseline, not a promise that a hosted deployment is running.

## Architecture

BloodConnect BD is a modular Django monolith. The browser and API use server-side application routes; Django owns database access and authorization. PostgreSQL stores application data, while Redis supports cache/broker functions and Celery runs background tasks. Email verification uses the configured Django email backend when SMTP is explicitly configured; SMS and other external delivery remain mock-only or disabled until authorized.

![System architecture](docs/architecture/system-architecture.svg)

See the [architecture diagrams and editable Mermaid sources](docs/architecture/README.md) for the system, data model, user flow, and technology stack.

## Get started

### Prerequisites

- Git.
- Python 3.14.10 for direct local development and tests.
- Docker Desktop or Docker Engine with the Compose plugin for the complete local service stack.

### Install and configure

Clone the repository, create a virtual environment, and install the hash-pinned development dependencies:

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --require-hashes -r requirements/dev.lock
Copy-Item .env.example .env
```

On macOS or Linux:

```sh
python3.14 -m venv .venv
source .venv/bin/activate
python -m pip install --require-hashes -r requirements/dev.lock
cp .env.example .env
```

Set local values in the ignored `.env` before starting Compose. At minimum, supply a unique `DJANGO_SECRET_KEY` and a strong `POSTGRES_PASSWORD`. Keep the `.env.example` assignments blank. Compose uses development-only defaults for the database/user names and loopback ports; do not reuse any development value on a shared or production host.

For direct Django commands, export the needed `.env` values into the process environment first. Django does not load `.env` itself. See [deployment configuration](docs/09_Deployment.md) for the full variable reference and production requirements.

The optional `/app/` map and donor-profile area picker use `GOOGLE_MAPS_BROWSER_API_KEY`. Compose reads this variable from `.env` and passes it to the web service. For direct local Django runs, export it in the same shell before starting the development server. Use only a browser-restricted key, limited to Maps JavaScript, Places API (New) and Geocoding API and local HTTP referrers. The key is visible in page source by design; do not use a server-side key. Without it, `/app/` retains browser location and administrative search, while the profile area picker clearly reports that place lookup and map selection are unavailable.

Optional Google account sign-in uses backend-only `GOOGLE_OAUTH_CLIENT_ID` and `GOOGLE_OAUTH_CLIENT_SECRET` values in `.env`; keep the client secret private. For the local browser URL `http://127.0.0.1:8000/`, the callback is `http://127.0.0.1:8000/accounts/google/login/callback/`. If accessing the app as `localhost`, authorize its corresponding callback URI too. Production uses the deployed HTTPS origin followed by `/accounts/google/login/callback/`; the exact production hostname is not known until a deployment exists. See [Google OAuth setup](docs/09_Deployment.md#google-oauth-provider-setup) for Google Cloud configuration and account-linking and verification rules. Without both variables, the button remains disabled and email/phone sign-in remains available.

### Start with Docker Compose

```sh
docker compose config --quiet
docker compose up --build
```

The app is served at <http://localhost:8000>. PostgreSQL data is stored in the project-scoped `postgres_data` named volume. `docker compose down` stops the services and retains that volume. Do not use `docker compose down --volumes` unless you intentionally want to delete local database data.

### Fresh-PC one-command local setup (500 synthetic Dhaka donors)

To initialize a fresh local Docker PostgreSQL database (`bcbd_dev`) with migrations, the `Dhaka` reference location hierarchy, and all **500** synthetic donor accounts (`synthetic-donors/donor_dataset.csv` + `synthetic-donors/location_manifest.csv`):

**Windows PowerShell:**
```powershell
Copy-Item .env.example .env
# Edit .env and set DJANGO_SECRET_KEY and POSTGRES_PASSWORD
.\scripts\local_setup.ps1 -DemoPassword "<local-demo-password>"
```

**macOS / Linux:**
```sh
cp .env.example .env
# Edit .env and set DJANGO_SECRET_KEY and POSTGRES_PASSWORD
BLOODCONNECT_LOCAL_DEMO_PASSWORD="<local-demo-password>" sh scripts/local_setup.sh
```

**Manual step-by-step equivalent (PowerShell / CMD / sh):**
1. **Database & service startup:** `docker compose up -d --build db redis web`
2. **Schema migration:** `docker compose exec -T web python manage.py migrate --noinput`
3. **Reference data + 500 synthetic donor initialization:** `docker compose exec -T web python manage.py seed_local_500_donors --confirm-local-demo`
4. **Application health check:** open `http://127.0.0.1:8000/health/ready/` (expected HTTP `200`) and `http://127.0.0.1:8000/app/`.

**Local dataset, login, verification, & reset notes:**
- **Strict local isolation:** `seed_local_500_donors` runs **only** under `config.settings.development` (`DEBUG=True`), local PostgreSQL `bcbd_dev` (`db:5432` inside Compose or `127.0.0.1:55432` on host), and refuses Neon or hosted environments. The 500 local accounts are created independently in `bcbd_dev` and never connect to or share credentials with Neon staging.
- **Demo login:** Sign in at `/accounts/login/` using any seeded email (`staging_batch1_001@example.test` .. `005` or `staging_donor_006@example.test` .. `500`) and your `--demo-password` (or the one-time `LOCAL_DEMO_PASSWORD` printed to terminal if omitted).
- **Verify donor counts:** `docker compose exec -T web python manage.py shell -c "from apps.donors.models import DonorProfile; print(DonorProfile.objects.count(), DonorProfile.objects.discoverable().count())"` (expected `500 445`).
- **Rerun safely (idempotent):** Re-running `seed_local_500_donors --confirm-local-demo` skips existing records, preserves manual accounts and existing passwords, and reports `already initialized (500/500)`.
- **Reset local database safely:** `docker compose down --volumes` deletes local `bcbd_dev` data only; re-run `.\scripts\local_setup.ps1` to rebuild cleanly.
- **Troubleshooting:** If `migrate` or seeding fails immediately after `up`, wait a few seconds for `db` to report `healthy` (`docker compose ps`) and re-run step 2 and step 3. If `.env` is missing `DJANGO_SECRET_KEY` or `POSTGRES_PASSWORD`, Compose will exit with a variable error.

### Run directly

After loading the local environment and starting the required PostgreSQL/Redis services, run:

```sh
python manage.py migrate
python manage.py runserver
```

Local development keeps the in-memory verification mock unless complete SMTP configuration is supplied; complete SMTP settings select Django SMTP delivery for email verification. Set `EMAIL_BACKEND=django.core.mail.backends.locmem.EmailBackend` to force the mock. `DEFAULT_FROM_EMAIL` must be a sender authorized by the SMTP provider. There is no SMS provider: initial and secondary phone verification remain mock-only locally and unavailable in production until an authorized provider is configured.

### Seed a local donor/chat demo

The repeatable demo command is available only under `config.settings.development`
with `DEBUG=True`, the local PostgreSQL database `bcbd_dev`, and the explicit
`--confirm-local-demo` flag. If the database has no active approved
division/district pairs, `--create-demo-locations` creates one clearly labeled
synthetic division/district pair with `is_active=False`, and uses only those
rows for demo profiles and requests. The inactive rows do not appear in normal
location selectors or donor discovery. Existing imported candidates are never
activated, modified, deleted, or used by this option. This local-only exception
is documented in ADR-038; synthetic locations are not official administrative
data and must not be copied to staging/production.

```powershell
docker compose exec -T web python manage.py seed_demo_workflow --confirm-local-demo --create-demo-locations
```

The command uses only synthetic names, `example.com` email addresses, and
reserved fictional `+1 202-555-010x` phone numbers. Verification uses the existing
one-time account-verification service with an in-memory mock provider; message
and contact notifications are in-app only. No email or SMS is sent. Unless you
supply `--demo-password` (or `BLOODCONNECT_LOCAL_DEMO_PASSWORD`), the command
generates a fresh random password when creating the demo accounts and prints it
only to the local development terminal output. Login identifiers printed by the
command use the `demo_` email prefix or the listed fictional phone number. Do
not reuse any generated demo password outside a local demo. The seed does not
delete or overwrite non-demo data, and it refuses conflicting existing demo
records. A running seed creates 36 core workflow records (8 users, 5 donor
profiles, 4 blood requests, 9 contact requests, 5 connections and 5
conversations), plus messages and generic in-app notifications. Blood-group
labels are discovery labels, not medical eligibility or compatibility decisions.

### Seed a 1,000-user local academic demonstration dataset

For a larger local faculty demonstration (1,000 synthetic users with donor
profiles, synthetic Bangladesh regional area coordinates, blood requests,
contact requests, connections, conversations, messages, in-app notifications,
and consent records), use `seed_local_demo`:

```powershell
# 1. Dry-run (validates and rolls back all writes)
docker compose exec -T web python manage.py seed_local_demo --count=1000 --seed=20261207 --dry-run

# 2. Seed local bcbd_dev (idempotent & reproducible)
docker compose exec -T web python manage.py seed_local_demo --count=1000 --seed=20261207 --confirm-local-demo
```

Safety & demonstration notes:
- Runs only under `config.settings.development` (`DEBUG=True`), local PostgreSQL `bcbd_dev`, and local Redis.
- Docker Compose defaults `EMAIL_BACKEND` to `django.core.mail.backends.locmem.EmailBackend`; seeding suppresses Celery/email/SMS dispatch and creates only in-app `SENT` notification rows.
- Uses email-only synthetic accounts (`local_demo_user_0001@example.com` through `local_demo_user_1000@example.com`, no real phone numbers, no staff/superuser accounts). Pass `--demo-password "<password>"` when creating accounts if you want a known local login password for the demonstration.
- Synthetic area-level coordinates are labeled `(Synthetic Demo Area)` and do not activate unapproved `Location` records.
- Re-running the same command skips existing demo records without deleting user data.

#### Dhaka Metropolitan approval-to-chat scenario (`--include-dhaka-chat-demo`)

To add the dedicated Dhaka Metropolitan requester-to-donor approval and chat demonstration (`dhaka_requester@example.com`, `dhaka_donor@example.com`, 10 Dhaka area donors across Mirpur, Dhanmondi, Uttara, Mohammadpur, Gulshan, Banani, Badda, Rampura, Motijheel, and Jatrabari, an open `B+` request, and one pending contact request):

```powershell
docker compose exec -T web python manage.py seed_local_demo --count=1000 --seed=20261207 --include-dhaka-chat-demo --demo-password "<local-demo-password>" --confirm-local-demo
```

Demonstration sequence (`http://localhost:8000`):
1. Log in at `/accounts/login/` as `dhaka_requester@example.com` with your `--demo-password`.
2. Open donor discovery at `/app/`.
3. Search `B+` near `Mirpur, Dhaka`.
4. Click **Request contact** on a donor card (`/app/contact-requests/new/?donor=<uuid>`).
5. Select the published `B+` blood request.
6. Submit the pending contact request.
7. Log out (`/accounts/logout/`).
8. Log in at `/accounts/login/` as `dhaka_donor@example.com`.
9. Open incoming contact requests at `/app/contact-requests/incoming/`.
10. Approve (**Accept**) the pending request.
11. Open the created connection/chat at `/app/connections/chat/`.
12. Log out and log back in as `dhaka_requester@example.com`.
13. Open `/app/connections/chat/` and verify the conversation and exchanged messages.

## Testing and checks

The automated test profile uses an isolated SQLite database, synthetic fixtures, and a local browser for the end-to-end flow; it does not require or migrate the Compose database.

```sh
python -m pytest --ds=config.settings.test tests -q --tb=short -p no:cacheprovider
python manage.py check --settings=config.settings.test
python -m pip check
python -m bandit -q -r apps config
docker compose config --quiet
```

The repository also includes a CI workflow that runs the test suite. The badge above reports that workflow's GitHub status; it does not represent deployment, coverage, or a release. There is no version badge because this project has no versioned release yet.

## Screenshots

Showcase captures are generated from the actual templates and routes using synthetic records in an isolated test database. They illustrate implemented screens, not a hosted production service.

| Screen | Preview |
|---|---|
| Home | ![BloodConnect BD home page](docs/screenshots/homepage.png) |
| Registration | ![Account registration form](docs/screenshots/registration.png) |
| Login | ![Account login form](docs/screenshots/login.png) |
| Donor discovery | ![Potential donor discovery](docs/screenshots/donor-discovery.png) |
| Donor profile | ![Self-reported donor profile editor](docs/screenshots/donor-profile.png) |
| Blood request | ![Blood request creation form](docs/screenshots/blood-request.png) |
| Moderator operations dashboard | ![Moderator aggregate operations dashboard](docs/screenshots/moderator-dashboard.png) |
| Django admin | ![Django admin dashboard](docs/screenshots/django-admin.png) |

## Security and privacy

- Donor phone numbers, email addresses, exact addresses, and precise coordinates are not public discovery fields.
- A donor must explicitly accept a contact request before their currently consented contact channel can be shown to the authorized recipient.
- Discovery consent and availability are revocable; profiles are self-reported and are not medical clearances.
- Authentication, object ownership, moderation roles, and request transitions are enforced server-side.
- Local `.env`, generated credentials, databases, uploads, and backups are excluded from source control and Docker build context.
- No official government, hospital, identity, or blood-bank integration is assumed.

See [SECURITY.md](SECURITY.md) for security requirements and private vulnerability reporting guidance. Chat retention and account-deletion policy remain unresolved and block production use.

## Roadmap and current limitations

- **Implemented locally:** core account, donor discovery/profile, blood request, contact consent, moderation, audit, aggregate operations, and documented API workflows.
- **Data readiness:** an official reviewed Bangladesh location snapshot is not bundled. Donors can save a private, confirmed general area through the profile picker, but map-only profiles are not currently discoverable.
- **Find Donor location-first UI:** the real `/app/` page includes blood-group chips, one editable address/place/hospital input, current-location action, map pin, visual-only radius preview and collapsed administrative filters. Nearby donor matching is not implemented; confirming a location or radius does not submit requester coordinates, and coordinate/radius query requests are rejected. Administrative GET search remains active.
- **Location demo:** `/location-demo/` remains available as a standalone demonstration and shares the location picker. Google Maps/Places/Geocoding load only when the development browser key is configured; this does not select a production matching provider. PostGIS is not configured and no Bangladesh boundary dataset has been approved or activated for coordinate matching.
- **Provider readiness:** email verification can use the configured Django SMTP backend; local defaults to mock without a complete SMTP environment. No SMS verification adapter is configured.
- **Release readiness:** Render configuration is prepared but has not been applied. Hosted health checks, deployment, restore, load testing, and release sign-off remain incomplete.
- **Future work:** Flutter clients, organization workflows, authorized institutional integrations, and measured staging/recovery work remain deferred.

This project is an academic MVP and local demonstration; it is not production-ready or a substitute for emergency or clinical services.

## Contributing

Contributions are welcome. Read [CONTRIBUTING.md](CONTRIBUTING.md) and the applicable project documents before opening a change. Use synthetic data only, preserve privacy boundaries, run the relevant checks, and document material architecture decisions. Please do not publish personal donor information in issues, pull requests, screenshots, or logs.

Use the issue templates for bugs and feature proposals. Report security issues through the private process in [SECURITY.md](SECURITY.md), not a public issue.

## License and acknowledgements

Project-owned code is licensed under the [MIT License](LICENSE), with authorization confirmed by the maintainer. Bundled Bootstrap 5.3.8 assets are separately licensed under MIT; see [`static/vendor/bootstrap/LICENSE`](static/vendor/bootstrap/LICENSE) and [`static/vendor/bootstrap/NOTICE.md`](static/vendor/bootstrap/NOTICE.md). Python dependencies retain their respective upstream licenses.

The project uses and acknowledges Python, Django, Django REST Framework, PostgreSQL, Redis, Celery, Bootstrap, pytest, Playwright, Docker, and the maintainers of the pinned dependencies. This acknowledgment does not transfer or combine their licenses.

A software license does not grant permission to use donor personal data or override privacy, consent, or data-governance requirements.
