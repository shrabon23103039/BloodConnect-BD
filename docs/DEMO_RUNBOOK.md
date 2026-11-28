# BloodConnect BD — 7-Minute Local Academic Demo Runbook

**Scope:** Local Docker Compose / Django development demonstration using synthetic accounts and data only. This is not a staging or production deployment.

---

## 1. Local Startup & Safe Demo Seed

### Start services (Docker Compose)
```sh
docker compose config --quiet
docker compose up --build
```
- App URL: `http://localhost:8000`
- Health checks: `http://localhost:8000/health/live/` and `http://localhost:8000/health/ready/`
- Do **not** run `docker compose down --volumes` if you want to keep local database data.

*(Alternative direct local run, with local PostgreSQL/Redis running and `.env` exported into the shell):*
```sh
python manage.py migrate
python manage.py runserver
```

### Seed the synthetic demo dataset
```powershell
docker compose exec -T web python manage.py seed_demo_workflow --confirm-local-demo --create-demo-locations
```
- Runs only under `config.settings.development` with `DEBUG=True` and local `bcbd_dev`.
- Idempotent and safe: never deletes or overwrites non-demo data.
- Creates 8 synthetic users, 5 donor profiles, 4 blood requests, 9 contact requests, 5 connections, and 5 conversations.

---

## 2. Demo Accounts & Roles (Synthetic Only)

Unless you pass `--demo-password <password>` (or set `BLOODCONNECT_LOCAL_DEMO_PASSWORD`), `seed_demo_workflow` generates a random local-only password when creating the synthetic accounts and prints it once in the local `DEBUG=True` terminal output. Use that printed password (or the password you supplied) for the accounts below:

| Role | Sign-in identifier | Notes |
|---|---|---|
| **Primary Requester** | `demo_requester_alpha@example.com` | Owns open `O+` request; has accepted connections & active chats with `donor_01`, `donor_02`, `donor_03`. |
| **Phone-Verified Donor (`O+`)** | `+12025550101` | Phone-only account (`Demo donor 01`), phone-sharing consent active; has a pending request from `requester_gamma`. |
| **In-App Chat Donor (`A+`)** | `demo_donor_02@example.com` | Email account (`Demo donor 02`), in-app chat only (no phone/email sharing consent). |
| **Email-Consent Donor (`B+`)** | `demo_donor_03@example.com` | Email account (`Demo donor 03`), email-sharing consent active. |
| **Status Showcase Requester** | `demo_requester_gamma@example.com` | Owns requests in `PENDING`, `DECLINED`, `CANCELLED`, and `EXPIRED` states. |

*(Tip: Keep two browser windows/profiles open—one signed in as `demo_requester_alpha@example.com` and one as `+12025550101` or `demo_donor_02@example.com`—to show real-time two-way handoffs cleanly.)*

---

## 3. 7-Minute Presentation Sequence

| Time | Step & Route | Action | Expected Result |
|---|---|---|---|
| **0:00–0:45** | **Boundary & Home**<br>`/` & `/safety/` | Briefly introduce BloodConnect BD and open Safety. | Clarifies platform scope: peer-to-peer coordination only; no medical eligibility, compatibility, or blood-bank claims. |
| **0:45–1:45** | **Donor Profile & Inline Phone OTP**<br>`/app/donor-profile/` | As `demo_donor_02@example.com`, show the compact form, field order, visible optional `Last blood donation date (optional)` + `"I haven’t donated before"`, collapsed `"Choose on map"` and `"Additional details"`, and inline phone input. | Form is single-column and uncluttered; phone is marked private; `"Share my phone after I accept a request"` stays disabled until phone is verified and is never auto-checked. |
| **1:45–2:30** | **Donor Search & Filters**<br>`/app/` | As `demo_requester_alpha@example.com`, filter by blood group (e.g. `O+`). | Lists eligible donors with public alias, blood group, availability, and general area only. Phone and email are never exposed. |
| **2:30–3:15** | **Blood Request Creation**<br>`/app/requests/new/` | Show creating/editing a blood request (`blood_group`, `units_requested`, `required_at`, `urgency`). | Request saves and persists on `/app/requests/`; private facility/description details stay hidden from public listings. |
| **3:15–4:00** | **Contact Request Submission**<br>`/app/contact-requests/new/` & `/app/contact-requests/outgoing/` | Send a contact request to an eligible donor or inspect an outgoing `PENDING` request. | Outgoing request appears as `Pending`; donor phone/email remain hidden while pending. |
| **4:00–4:45** | **Donor Accept / Decline**<br>`/app/contact-requests/incoming/` | Switch to donor (`+12025550101`), open the pending incoming request, and click **Accept** (or **Decline**). | Incoming list shows blood group and area without leaking requester identity; accepting creates a `Connection` and `Conversation`. |
| **4:45–5:45** | **Accepted Connection & Two-Way Chat**<br>`/app/connections/<id>/` & `/app/connections/chat/` | As requester, view accepted connection detail, then open Chat and send a message; reply as donor in `/app/connections/<id>/chat/`. | Disclosed phone appears on connection detail only when verified + consented + accepted; both messages persist across reload. |
| **5:45–6:15** | **Notifications & Unread Badge**<br>`/app/notifications/` | Open Notifications, show unread badge, and click **Mark as read**. | Notifications are generic (no private message text or phone numbers); unread badge decrements and persists. |
| **6:15–7:00** | **Phone Consent Revocation**<br>`/app/settings/privacy/` | As donor (`+12025550101`), uncheck phone sharing and save. Refresh `/app/connections/<id>/` as requester. | Donor's phone disappears immediately from the accepted connection page, while in-app chat continues working normally. |

---

## 4. Recovery Instructions for Common Demo Issues

- **Docker services not responding:** Run `docker compose ps` and `docker compose up -d` (never `--volumes`). Check `http://localhost:8000/health/ready/`.
- **Seed command says conflicting demo records exist:** Demo data is already seeded; inspect `/app/requests/` or re-run without altering non-demo records.
- **No donors appear in `/app/` search:** With `--create-demo-locations`, synthetic demo locations have `is_active=False` so they do not pollute normal location selectors. Show pre-seeded connections/chats directly or use an active location fixture in tests.
- **Map/Places shows "unavailable":** `GOOGLE_MAPS_BROWSER_API_KEY` is not set in `.env`. Continue using the compact area search or explain that map/Places is optional and disabled without a browser key.
- **Inline OTP cooldown or rate limit hit:** Wait 60 seconds before resending, or use `demo_donor_01` (`+12025550101`) which is already phone-verified.

---

## 5. Known Limitations (Disclose During Viva / Q&A)

- **Mock verification only:** Phone OTP uses `MockVerificationProvider` locally; no live SMS provider is integrated. Email verification defaults to local mock unless SMTP is explicitly configured.
- **No live hosted deployment:** Running locally via Docker Compose / Django dev server; production Render deployment and load/restore tests are not completed.
- **No coordinate or radius matching:** PostGIS is not configured; `/app/` map and radius controls are visual previews only, and search filters by exact blood group and approved administrative area.
- **Non-clinical boundary:** Blood-group labels and `last_donation_date` are self-reported coordination fields, not medical eligibility or compatibility assessments.
