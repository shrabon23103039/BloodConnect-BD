# BloodConnectBD — Approved User Workflows

## 1. Guest & Simplified Recipient Workflow (Default)

1. **Landing & Discovery:** Guest opens `/` or `/app/` (`donors:search`).
2. **Search:** Guest selects **Blood Group** and **Administrative Location** (`Division` -> `District` -> `Upazila` / `City Corporation`) without logging in.
3. **Browse Safe Donor Cards:** System displays `AVAILABLE` + `discoverable()` donors with `public_alias`, blood group, availability badge, and general area—never phone, email, exact address, or coordinates.
4. **Select Donor -> Auth Gate (if unauthenticated):** Clicking **Request Contact** preserves `?next=/app/contact-requests/new/?donor=<id>` through login, registration, OTP verification, or Google OAuth.
5. **Guided Contact Request:** Authenticated active user fills inline blood requirement details (blood group pre-filled, units, needed-by date, general area/facility, message) or selects an existing open `BloodRequest`. An atomic service creates the private `BloodRequest` (`public_listing_enabled=False`) + `ContactRequest` together.
6. **Donor Decision:** Donor views incoming request -> clicks **Accept** or **Decline** (`connections:action`).
7. **Post-Acceptance Coordination:** On acceptance, `Connection` + `Conversation` are created. Requester and donor chat in real time; donor's verified phone/email are disclosed on `connection_detail` only if consented.

### Deprecated Personal Web Workflow
- Legacy personal `BloodRequest` web routes (`/app/requests/`, `/app/requests/new/`, `/app/requests/<uuid>/...`) are disabled and redirect to `connections:outgoing` or `donors:search` so ordinary users cannot bypass the simplified contact-request workflow.
- Historical `BloodRequest` records, database models, backend services, and `/api/v1/blood-requests/` APIs remain preserved for backward compatibility. Institutional blood requirements (`OrganizationBloodNeed`) and verified inventory (`OrganizationInventory`) remain active for verified Hospitals and Blood Banks.

## 2. Blood Donor Workflow

1. Activate account -> open **Donor Profile** (`donors:profile`).
2. Complete blood group, public alias, availability status, general administrative area, and verify phone number.
3. Manage availability (Available / Paused / Hidden) and consent toggles in **Privacy & Consent**.
4. Receive notifications for incoming `ContactRequest` -> Accept/Decline -> Coordinate via Chat and consented channels.

## 3. Hospital / Blood Bank Workflow (`ORGANIZATION_USER`)

1. Register/apply as an institutional organization (`organizations:register` / onboarding).
2. Status starts as `PENDING` verification — organization cannot appear as verified or publish verified inventory.
3. **Super Admin** reviews and approves (`VERIFIED`) or suspends (`SUSPENDED`).
4. Verified organizations manage profile, blood requirements, verified blood inventory, coordination requests, and authorized staff members.

## 4. Volunteer & Moderator Workflow

- **Volunteer (`VOLUNTEER`):** Views assigned `UserReport` queue, reviews details, adds triage notes, and escalates to `MODERATOR` when action is needed. Cannot suspend users or resolve escalated reports alone.
- **Moderator (`MODERATOR`):** Reviews full report queue (including escalated reports), transitions status (`OPEN` -> `UNDER_REVIEW` -> `RESOLVED` / `DISMISSED`), manages blocks, and views aggregate operational analytics (`analytics:operational_dashboard`).

## 5. Super Admin Workflow (`SUPERADMIN`)

- Oversees platform metrics, user/donor accounts, **Organization Verification Queue**, Volunteer/Moderator role assignments, escalated moderation oversight, immutable audit logs, and system health (`/health/live/`, `/health/ready/`).
