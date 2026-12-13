# BloodConnect-BD — Operational Runbook (Monitoring, Logging, Backups & Recovery)

---

## 1. Health & Readiness Endpoints

| Endpoint | Purpose | Success | Failure |
|---|---|---|---|
| `/health/live/` | Process liveness (no dependency checks) | `200 {"status": "alive"}` | Non-200 / unreachable |
| `/health/ready/` | Verifies PostgreSQL (`SELECT 1`, 11 essential tables, `django_migrations`) + Redis (`PING`) | `200 {"status": "ready", ...}` | `503 {"status": "not_ready", ...}` |

---

## 2. Privacy-Preserving Structured Logging

- Formatter: `config.logging.JsonFormatter` (`config/logging.py`) emits JSON with `timestamp`, `level`, `logger`, `event`, `request_id`, `method`, `status_code`, `duration_ms`, and allowlisted `error_type` only.
- Message bodies, tracebacks, emails, phone numbers, and secrets are **never** serialized.
- Background task events: `notification_retry`, `notification_failed`, `blood_requests_expired`.
- Error monitoring (`SENTRY_DSN`): **NOT CONFIGURED** in this environment; `SENTRY_DSN` is reserved in `.env.example` for optional production wiring.

---

## 3. Redis & Celery Diagnostics

When Docker services are running:
```powershell
docker compose exec redis redis-cli ping
docker compose exec redis redis-cli -n 1 llen celery
docker compose logs --tail=100 worker beat
```

---

## 4. Database Backup, Retention & Restore Verification

> **Rule:** A backup is **not** considered verified until a restore test into an isolated temporary database succeeds.

### Create Backup (Host `backups/` directory, retains latest 7)
```powershell
.\scripts\backup_local_db.ps1
```

### Verify Restore into Isolated Temporary Database (`bcbd_restore_verify`)
```powershell
.\scripts\verify_backup_restore.ps1 -BackupFile backups\bcbd_dev_YYYYMMDD_HHMMSS.dump
```
- Creates `bcbd_restore_verify`, restores with `pg_restore`, checks `information_schema.tables` and `django_migrations`, and drops `bcbd_restore_verify` in a `finally` block.
- Never modifies or drops `bcbd_dev`.
- For off-host archival or sensitive environments, encrypt `.dump` files before transferring off the workstation.
