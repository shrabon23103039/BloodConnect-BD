# BloodConnectBD — Current State Baseline

> **Baseline Commit:** `0a677840ed8978fee5194a05c670fe5f6dd1fdcf` (`feature/bloodconnectbd-product-transformation` branched from `master`)  
> **Status Legend:** `IMPLEMENTED` | `PARTIALLY IMPLEMENTED` | `PLANNED` | `NOT IMPLEMENTED`

## 1. Verified Baseline Capabilities

| Domain | Status | Implementation Notes |
|---|---|---|
| Account Auth, OTP & Google OAuth | `IMPLEMENTED` | Email or Bangladesh E.164 phone registration, OTP verification (`accounts:verify`), `ThrottledLoginView`, Google OAuth (`google_login`), secondary phone verification. |
| Guest & API Donor Search | `IMPLEMENTED` | `donors:search` (`/app/`) and `DonorSearchApiView` (`/api/v1/donors/`) allow `AllowAny` search by blood group and administrative area; `DONOR_LOCATION_SEARCH_PARAMS` (nearby/radius) intentionally disabled. |
| Donor Profile & Privacy Consents | `IMPLEMENTED` | `DonorProfile`, `discoverable()` / `contactable()` querysets, pause/deactivate, `PrivacySettingsForm` + `ConsentRecord` audit trail. |
| Blood Requests & Contact Requests | `IMPLEMENTED` | `BloodRequest` (`DRAFT/OPEN/FULFILLED/CANCELLED/EXPIRED`), `ContactRequest` (`PENDING/ACCEPTED/DECLINED/CANCELLED/EXPIRED`), atomic `Connection` + `Conversation` creation on accept. |
| Real-Time Chat & Notifications | `IMPLEMENTED` | REST `/api/v1/connections/<id>/messages/` + Channels WebSocket `ConnectionChatConsumer` + in-app notifications. |
| Moderation & Analytics | `PARTIALLY IMPLEMENTED` | Backend `UserReport`, `UserBlock`, `moderation:*` views, and `analytics:operational_dashboard` exist for `MODERATOR`, but lack UI navigation links and user-facing report submission UI. |
| Simplified Direct Contact Flow | `PLANNED` | Currently requires creating a separate `BloodRequest` before submitting `ContactRequest`. Target: inline guided contact request (Phase 5). |
| Volunteer Role & Escalation | `PLANNED` | `VOLUNTEER` role, assigned queue, and escalation fields on `UserReport` (Phase 6). |
| Hospital / Blood Bank (`ORGANIZATION_USER`) | `PARTIALLY IMPLEMENTED` | `AccountRole.ORGANIZATION_USER` enum stub exists; models, verification workflow, inventory, and dashboard are planned for Phase 6. |
| Super Admin Dashboard | `PARTIALLY IMPLEMENTED` | `/admin/` Django Admin exists; dedicated platform management UI is planned for Phase 6. |
| AI Assistant | `NOT IMPLEMENTED` | Architecture recommendation only; not implemented in this release. |
