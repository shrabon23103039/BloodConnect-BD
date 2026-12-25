# BloodConnectBD — Testing and QA Strategy

## 1. Automated Verification Commands
- **Django System Check:** `DJANGO_SETTINGS_MODULE=config.settings.test .\.venv\Scripts\python.exe manage.py check`
- **Migration Consistency:** `DJANGO_SETTINGS_MODULE=config.settings.test .\.venv\Scripts\python.exe manage.py makemigrations --check --dry-run`
- **Pytest Suite:** `DJANGO_SETTINGS_MODULE=config.settings.test .\.venv\Scripts\python.exe -m pytest -q`
- **Diff Hygiene:** `git diff --check`

## 2. Security & Privacy Verification Checklist
- Unauthenticated `donors:search` and `/api/v1/donors/` never leak `email`, `phone_e164`, exact address, or coordinates.
- `ContactRequest` acceptance & `get_disclosed_contact_channels()` enforce participant ownership, active account status, and consent.
- `VOLUNTEER` cannot resolve reports or access `/app/operations/`.
- Unverified `Organization` cannot appear as verified or publish verified inventory.
- `User` cannot access another organization's dashboard or another user's private chat/WebSocket.

## 3. Responsive & Browser QA Matrix
- Viewports: `360px`, `390px`, `430px`, `768px`, `1024px`, `1366px`, `1440px`, `1920px`.
- Pages: Landing (`/`), Guest Search (`/app/`), Login/Register, Donor/Recipient Dashboard (`/`), Guided Contact Request, Donor Profile, Chat, Hospital Dashboard, Volunteer/Moderator Queue, Super Admin Console.
- Checks: Zero horizontal overflow, readable contrast, keyboard focus rings, `prefers-reduced-motion` support, real empty states.
