# BloodConnectBD — Architecture Decisions

## ADR-001: Zero-Breaking-Schema Simplified Contact Request
- **Decision:** Keep `ContactRequest.blood_request` as a required `ForeignKey` (`on_delete=models.PROTECT`) so all existing constraints, expiry rules, notifications, and chat-active checks remain intact.
- **Implementation:** Add `create_direct_contact_request()` in `apps/connections/services.py` inside `@transaction.atomic`. When a requester initiates contact from a donor card without an existing `BloodRequest`, the service validates inline blood requirement fields, creates a private `BloodRequest` (`public_listing_enabled=False`, `status=OPEN`), and creates the `ContactRequest` in the same transaction.
- **Backward Compatibility:** Existing `requests:create` ("Post a Blood Need") and `/api/v1/contact-requests/` remain 100% compatible.

## ADR-002: Guest-First Search & `?next=` Auth Continuity
- **Decision:** Preserve `AllowAny` guest access on `donors:search` (`/app/`) and `DonorSearchApiView` (`/api/v1/donors/`), exposing only `public_alias`, `blood_group`, `availability_status`, and administrative area names.
- **Auth Transition:** Unauthenticated users clicking **Request Contact** are routed through `accounts:login` / `accounts:register` with validated safe `?next=` redirect preservation through login, OTP verification, and Google OAuth.

## ADR-003: Additive Institutional Organization App (`apps/organizations/`)
- **Decision:** Create `apps/organizations/` with `Organization`, `OrganizationMember`, `OrganizationBloodNeed`, and `OrganizationInventory`.
- **Verification Gate:** `Organization.verification_status` defaults to `PENDING`. Only `SUPERADMIN` can transition to `VERIFIED` or `SUSPENDED`. Unverified organizations cannot appear as verified or publish verified inventory.
- **Migration & Rollback:** Purely additive tables (`organizations_*`), zero modifications to existing `accounts_user` or `donors_donorprofile` tables; reversible via `migrate organizations zero`.

## ADR-004: Volunteer Role & Report Escalation
- **Decision:** Add `AccountRole.VOLUNTEER = "VOLUNTEER"` (`Group`-based) to `apps/accounts/permissions.py` and add nullable additive fields (`assigned_to`, `escalated_at`, `escalated_by`, `escalation_note`) to `UserReport` in `apps/moderation/models.py`.
- **Boundaries:** Volunteers can view assigned reports and escalate; only `MODERATOR` or `SUPERADMIN` can resolve/dismiss reports or view `analytics:operational_dashboard`.

## ADR-005: Future AI Assistant Boundary
- **Decision:** Not implemented in this release. Future implementation must be a read-only/navigational service with zero access to non-consented PII and strict prohibition on medical eligibility or compatibility advice.
