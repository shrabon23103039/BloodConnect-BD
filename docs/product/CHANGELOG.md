# BloodConnectBD — Changelog

## Unreleased (`feature/bloodconnectbd-product-transformation`)

### Phase 1–2: Planning & Documentation Baseline
- Branched `feature/bloodconnectbd-product-transformation` from `master` (`0a677840ed8978fee5194a05c670fe5f6dd1fdcf`); preserved `deployment` and `tests/ui/baseline-results.json`.
- Created `docs/product/` source-of-truth documentation suite (10 files).

### Phase 3: Shared Design System
- Added `static/css/tokens.css`, `static/css/components.css`, and `static/css/theme_healthcare.css` (Deep Navy `#0F2342` sidebar, neutral `#F8FAFC` canvas, restrained crimson `#C8101E` CTAs, teal/green status pills, `prefers-reduced-motion` support).
- Added non-blocking `window.BloodConnectToast` and real-data `data-count-up` animation in `static/js/app_shell.js`.

### Phase 4: Public Experience
- Added quick blood-group search form on `templates/pages/home.html` and `?next=` auth redirect preservation on guest donor cards in `templates/donors/search.html`.

### Phase 5: Personal Experiences & Simplified Contact Flow
- Added `create_direct_contact_request()` in `apps/connections/services.py` and updated `ContactRequestForm` + `templates/connections/create.html` so recipients can contact a donor directly without creating a separate `BloodRequest` first (while preserving `BloodRequest` tracking, expiry, notifications, and optional multi-donor posting).
- Upgraded `config/views.py` and `templates/pages/dashboard.html` with a dual Donor/Recipient workspace.

### Phase 6: Institutional, Volunteer & Super Admin Experiences
- Created `apps/organizations/` (`Organization`, `OrganizationMember`, `OrganizationBloodNeed`, `OrganizationInventory`) with `0001_initial` migration and strict `PENDING` -> `VERIFIED` Super Admin approval gating.
- Added `AccountRole.VOLUNTEER`, `UserReport` escalation fields (`0002_...` migration), volunteer queue/escalation views (`apps/moderation/`), Super Admin console (`apps/organizations/admin_views.py`), and role-aware navigation (`templates/_app_navigation.html` + `role_flags` context processor).

### Phase 7–8: Regression, Browser QA & Documentation Sync
- Verified `444 passed` unit/integration tests, `1 passed` Playwright multi-viewport QA across `360px`–`1920px` with screenshots in `docs/product/screenshots/`, `manage.py check`, `makemigrations --check --dry-run`, and `git diff --check`.

### UI Simplification & Visual Polish Pass
- Fixed Deep Navy (`#0F2342`) sidebar specificity in `static/css/theme_healthcare.css` and added role-specific topbar titles in `templates/base.html`.
- Simplified Donor Dashboard (`templates/pages/dashboard.html`) by removing duplicate hero CTA and oversized empty-state SVG, prioritizing incoming contact requests, renaming optional multi-donor action to "Post a blood need", and hiding "Register hospital" from personal navigation (`templates/_app_navigation.html`).
- Simplified Guest Donor Search (`templates/donors/search.html`) by removing the unavailable map preview, Map View toggle, and non-functional radius preview controls, consolidating to one honest unavailable-nearby-matching notice, simplifying summary cards, and making Quick Tips collapsible.
- Polished Hospital Dashboard (`templates/organizations/dashboard.html`) with explicit field labels, verified-only inventory/needs gating, separate staff section, and hidden personal `Donor profile` link for organization accounts.
- Preserved all original screenshots in `docs/product/screenshots/` and captured updated visual evidence in `docs/product/screenshots/review_2026-12-25/`.

### Final Pre-Merge Product Polish
- Removed ordinary donor/recipient `BloodRequest` workflow from primary UX (`templates/pages/dashboard.html`, `templates/_app_navigation.html`, `templates/connections/create.html`, `templates/requests/_workspace_tabs.html`) while keeping backend models/APIs and Hospital/Blood Bank `OrganizationBloodNeed` + `OrganizationInventory` intact.
- Replaced "Donor workspace" for non-donors on `templates/pages/dashboard.html` with neutral "Account & donation options" ("Voluntary donor profile (optional)").
- Updated `role_flags` (`apps/accounts/context_processors.py`) and `templates/_app_navigation.html` to hide `Donor profile` for `ORGANIZATION_USER`, `VOLUNTEER`, `MODERATOR`, and `SUPERADMIN` accounts unless they already have a `DonorProfile`.
- Enhanced `templates/moderation/volunteer_queue.html` empty state with clear triage and permission-boundary guidance.
- Passed `has_reviewed_area_filters` to `pages/home.html` (`config/views.py`) so the location-data notice reflects actual active database divisions.
- Preserved `docs/product/screenshots/` and `docs/product/screenshots/review_2026-12-25/`, saving new polish screenshots in `docs/product/screenshots/review_2026-12-25_v2/`.

### Final Workflow Consistency Check
- Disabled/redirected all legacy personal `BloodRequest` web routes (`/app/requests/`, `/app/requests/new/`, `/app/requests/<uuid>/...`) in `apps/requests/views.py` to `connections:outgoing` and `donors:search`, preventing direct URL or POST bypass.
- Updated `templates/_app_navigation.html` (`Contact requests` -> `connections:outgoing`), `templates/requests/_workspace_tabs.html` (`Outgoing` and `Incoming` tabs only), and `templates/connections/create.html` (guided inline contact form only).
- Preserved historical `BloodRequest` models/records, `/api/v1/blood-requests/` APIs, and Hospital/Blood Bank `OrganizationBloodNeed` + `OrganizationInventory` workflows.
- Updated `docs/product/USER_WORKFLOWS.md` and `tests/test_blood_request_flows.py` + E2E workflow tests to verify redirects, permissions, and institutional separation.
