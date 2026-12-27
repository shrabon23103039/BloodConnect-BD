# BloodConnectBD — Role & Permission Matrix

> **Enforcement Rule:** All permissions are enforced server-side via `apps/accounts/permissions.py`, view decorators/mixins, and service-layer checks. Hiding UI elements is never sufficient.

## 1. Role Definitions

| Role | Identifier | Assignment Mechanism | Scope |
|---|---|---|---|
| **Guest** | Anonymous | Unauthenticated session | Public pages & safe donor search (`/app/`, `/api/v1/donors/`). |
| **Recipient / Donor** | `AUTHENTICATED_USER` / `DONOR` | Verified `AccountStatus.ACTIVE` (`DONOR` requires `DonorProfile`) | Personal requests, contact requests, chat, donor profile (one account can do both). |
| **Hospital / Blood Bank** | `ORGANIZATION_USER` | `Group("ORGANIZATION_USER")` + active `OrganizationMember` | Institutional profile, needs, verified inventory, org coordination. |
| **Volunteer** | `VOLUNTEER` | `Group("VOLUNTEER")` + `AccountStatus.ACTIVE` | Assigned moderation triage & escalation only. |
| **Moderator** | `MODERATOR` | `Group("MODERATOR")` + `AccountStatus.ACTIVE` | Full moderation queue, report resolution, aggregate analytics. |
| **Super Admin** | `SUPERADMIN` | `user.is_superuser == True` + `AccountStatus.ACTIVE` | Platform administration, org verification, role assignment, audit logs. |

## 2. Permission Matrix

| Capability | Guest | Recipient / Donor | Volunteer | Moderator | Organization User | Super Admin |
|---|:---:|:---:|:---:|:---:|:---:|:---:|
| Search discoverable donors (safe fields) | Yes | Yes | Yes | Yes | Yes | Yes |
| View pre-consent donor phone/email/coords | **No** | **No** | **No** | **No** | **No** | **No** |
| Submit contact request | No | Yes | Yes (own) | Yes (own) | Org coordination | Yes |
| Accept/decline incoming contact request | No | Donor owner only | No | No | Verified org staff | No bypass |
| Access connection chat & disclosed phone | No | Participants only | No | No | Org coordination | No bypass |
| Submit `UserReport` | No | Yes | Yes | Yes | Yes | Yes |
| View assigned moderation queue & escalate | No | No | **Yes** | Yes | No | Yes |
| Resolve/dismiss any `UserReport` | No | No | **No** | **Yes** | No | Yes |
| View aggregate operational analytics | No | No | **No** | **Yes** | Own org only | Yes |
| Manage org profile, needs & inventory | No | No | No | No | **Verified org member** | Yes |
| Verify / suspend organizations | No | No | No | No | No | **Yes** |
| Assign Volunteer / Moderator roles & view audit logs | No | No | No | No | No | **Yes** |
| Make medical eligibility/compatibility decisions | **Prohibited** | **Prohibited** | **Prohibited** | **Prohibited** | **Prohibited** | **Prohibited** |
