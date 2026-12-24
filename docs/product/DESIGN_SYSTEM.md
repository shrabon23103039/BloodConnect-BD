# BloodConnectBD — Design System Specification

## 1. Visual Direction
- **Aesthetic:** Modern Healthcare SaaS — calm, authoritative, urgent when needed, and free of generic Bootstrap clutter.
- **Structure & Trust:** Deep Navy (`#0F2342`) for sidebar, structural headers, and primary navigation anchors.
- **Surfaces:** Crisp neutral canvas (`#F8FAFC`) with pure white (`#FFFFFF`) elevated cards and subtle `1px solid #E2E8F0` borders.
- **Blood-Red Accent (Restrained):** `#C8101E` reserved for primary blood-coordination CTAs, blood-group badges, and active urgency indicators.
- **Status Semantics:** Teal/Green (`#0D9488` / `#067647`) for verified/available/accepted states; Amber (`#B45309`) for pending; Red (`#B42318`) for errors/declined.

## 2. Design Tokens (`static/css/tokens.css`)
- **Colors:** `--bc-navy-950`, `--bc-navy-900`, `--bc-navy-800`, `--bc-bg-page`, `--bc-bg-surface`, `--bc-bg-subtle`, `--bc-border`, `--bc-text`, `--bc-text-muted`, `--bc-crimson`, `--bc-crimson-hover`, `--bc-crimson-soft`, `--bc-teal`, `--bc-teal-soft`, `--bc-amber`, `--bc-amber-soft`.
- **Typography:** `Inter`, `"Noto Sans Bengali"`, `system-ui`, `sans-serif`; tabular numerals (`font-variant-numeric: tabular-nums`) for all counters and metrics.
- **Spacing:** 4px/8px scale (`--bc-space-1` `4px` through `--bc-space-12` `48px`).
- **Radii:** `--bc-radius-sm: 8px`, `--bc-radius-md: 12px`, `--bc-radius-lg: 16px`, `--bc-radius-pill: 9999px`.
- **Shadows:** `--bc-shadow-xs`, `--bc-shadow-sm`, `--bc-shadow-md`.
- **Motion:** `--bc-ease: cubic-bezier(0.22, 1, 0.36, 1)`, `--bc-duration-fast: 150ms`, `--bc-duration-base: 220ms`.

## 3. Reusable Components
- **Shell:** Deep-navy collapsible sidebar (`256px` / `76px`), sticky topbar (`64px`), mobile offcanvas drawer (`288px` with full labels).
- **Cards & Stat Tiles:** Border-first cards with subtle hover elevation (`translateY(-2px)`).
- **Donor Result Cards:** Blood-group badge, verified indicator, availability pill, administrative area, and single-click **Request Contact** CTA.
- **Status Pills, Empty States, Skeletons, Toasts & Modals:** Accessible ARIA roles (`role="status"`, `aria-live="polite"`), keyboard focus rings (`3px solid #1D4ED8`), `44px` minimum touch targets.

## 4. Responsive & Motion Rules
- **Tested Breakpoints:** `360px`, `390px`, `430px`, `768px`, `1024px`, `1366px`, `1440px`, `1920px`.
- **Reduced Motion:** `@media (prefers-reduced-motion: reduce)` disables transitions, entrance animations, and skeleton shimmers.
