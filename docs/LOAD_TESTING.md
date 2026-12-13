# BloodConnect-BD — Load Testing & Performance Engineering

---

## 1. Reproducible Locust Suite (`infra/loadtest/locustfile.py`)

Covers:
- Guest workflows: `/health/live/`, `/api/v1/donors/` (admin + geographic `latitude`/`longitude`/`radius_km`), `/api/v1/blood-requests/`.
- Authenticated workflows: `/api/v1/auth/token/`, authenticated geographic donor search, blood request listing, and chat polling (`/api/v1/connections/<id>/messages/`, treating `429` rate-limit responses as expected throttling).

### Running Against Local Production-Like Stack (`nginx` -> `web-gunicorn`)
```powershell
docker compose --profile infra up -d --build
locust -f infra/loadtest/locustfile.py --host http://127.0.0.1:8080 --users 20 --spawn-rate 5 --run-time 2m --headless
```

> **Note:** Full multi-worker HTTP load testing against `nginx` + `web-gunicorn` + PostgreSQL + Redis is **BLOCKED** on this workstation while Docker Desktop is stopped.

---

## 2. Measured In-Process Baseline (`scripts/run_local_benchmark.py`)

Executed locally on Windows 11 using Django's `Client` against SQLite `:memory:` (`config.settings.test`, `25` synthetic active/consented geographic donors, `50` sequential requests per scenario):

| Scenario | Throughput (RPS) | p50 (ms) | p95 (ms) | Mean (ms) | Non-200 Rate | Notes |
|---|---|---|---|---|---|---|
| `health_live` (`/health/live/`) | `121.81` | `0.468` | `0.867` | `8.209` | `0.0` | First request cold-init skewed mean |
| `api_donor_geo_search` (`/api/v1/donors/?latitude=23.8041&longitude=90.3667&radius_km=10`) | `146.05` | `8.766` | `11.683` | `6.845` | `0.4` | First 30 returned `200`; remaining 20 returned `429` (confirming `api-donor-search` `30/3600s` IP rate limit) |
| `api_blood_request_list` (`/api/v1/blood-requests/`) | `291.93` | `3.021` | `5.507` | `3.424` | `0.0` | Clean `200` across all 50 iterations |

### Interpretation & Limits
- These numbers measure **single-process Python/Django serialization and SQLite `:memory:` query latency only**.
- They do **not** represent production PostgreSQL, Redis, Gunicorn worker concurrency, or network latency, and no claims are made for 10,000+ concurrent users without live distributed benchmarks.
