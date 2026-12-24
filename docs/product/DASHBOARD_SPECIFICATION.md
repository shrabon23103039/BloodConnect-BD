# BloodConnectBD — Dashboard Specification

All five role experiences share the unified deep-navy sidebar + crisp topbar shell (`templates/base.html` and `templates/_app_navigation.html`), switching role-specific sections and KPIs strictly based on server-verified role/membership.

## 1. Blood Recipient / Requester Dashboard (`/`)
- **Primary Actions:** Find Donors (`/app/`), Post a Blood Need (`/app/requests/new/`).
- **KPI Summary:** Open Blood Needs, Sent Contact Requests (Pending/Accepted), Active Connections / Unread Notifications.
- **Activity Feed:** Recent blood needs & outgoing contact requests with live status badges and direct links to Chat / Accepted Connection Details.
- **Empty State:** Clear prompt to search donors or post a need—never dummy numbers.

## 2. Blood Donor Dashboard (`/` Donor Section & `/app/donor-profile/`)
- **Profile & Availability Card:** Listed/Paused/Hidden state, blood group, verified phone status, quick toggle or edit link.
- **Incoming Requests Queue:** Pending contact requests with blood group, general area, urgency, expiry countdown, and Accept/Decline links.
- **Active Connections & Activity:** Quick access to active donor conversations and past accepted connections.

## 3. Hospital / Blood Bank Dashboard (`/app/organization/`)
- **Verification Banner:** Clear `PENDING` / `VERIFIED` / `SUSPENDED` institutional status. Unverified organizations cannot publish verified inventory.
- **Modules:** Organization Profile, Institutional Blood Requirements (`OrganizationBloodNeed`), Verified Blood Inventory (`OrganizationInventory` by blood group), Staff Management (`OrganizationMember`), and Institutional Coordination Analytics.

## 4. Volunteer / Moderator Dashboard (`/app/moderation/` & `/app/operations/`)
- **Volunteer View:** Assigned `UserReport` queue, report detail view, triage note & **Escalate to Moderator** action. No access to aggregate analytics or user suspension.
- **Moderator View:** Full `UserReport` queue (including escalated reports), status transitions (`UNDER_REVIEW`, `RESOLVED`, `DISMISSED`), and Aggregate Operational Analytics (`/app/operations/`).

## 5. Super Admin Dashboard (`/app/admin-console/` + `/admin/`)
- **Platform Overview:** Real-time aggregate counts (active users, discoverable donors, open requests, pending org verifications, open/escalated reports).
- **Management Modules:** Organization Verification Queue (Approve/Suspend), Volunteer & Moderator Role Assignment, Escalated Moderation Oversight, Recent Audit Logs, and System Health links (`/health/live/`, `/health/ready/`).
