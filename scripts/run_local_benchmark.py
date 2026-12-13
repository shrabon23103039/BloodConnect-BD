"""In-process latency micro-benchmark for core BloodConnect-BD API endpoints.

Uses Django's test runner / SQLite :memory: so it can run deterministically without
Docker. Results measure Python/Django serialization and query overhead only and do
not represent production PostgreSQL/Gunicorn/Nginx capacity.
"""

import json
import math
import os
import statistics
import sys
import time
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.test")

import django  # noqa: E402

django.setup()

from django.conf import settings  # noqa: E402
from django.core.management import call_command  # noqa: E402
from django.test import Client  # noqa: E402
from django.utils import timezone  # noqa: E402
from django.contrib.auth import get_user_model  # noqa: E402

from apps.accounts.models import AccountStatus  # noqa: E402
from apps.donors.models import (  # noqa: E402
    AvailabilityStatus,
    BloodGroup,
    DonorAreaLocationSource,
    DonorProfile,
    DonorProfileStatus,
)
from apps.governance.models import ConsentType, record_consent  # noqa: E402


def _percentile(sorted_values: list[float], pct: float) -> float:
    if not sorted_values:
        return 0.0
    idx = max(0, min(len(sorted_values) - 1, math.ceil(pct * len(sorted_values)) - 1))
    return round(sorted_values[idx], 3)


def run_benchmark(iterations: int = 50) -> dict:
    call_command("migrate", verbosity=0)
    User = get_user_model()
    for i in range(25):
        user = User.objects.create_user(
            email=f"bench-donor-{i}@example.test",
            password="BenchPass!234",
            display_name=f"Bench Donor {i}",
        )
        user.account_status = AccountStatus.ACTIVE
        user.email_verified_at = timezone.now()
        user.save(update_fields=["account_status", "email_verified_at"])
        DonorProfile.objects.create(
            user=user,
            blood_group=BloodGroup.B_POSITIVE,
            donation_area_label=f"Mirpur Sector {i}",
            donation_area_latitude=f"{23.8000 + (i * 0.001):.8f}",
            donation_area_longitude=f"{90.3600 + (i * 0.001):.8f}",
            location_source=DonorAreaLocationSource.MAP_PIN,
            location_confirmed_at=timezone.now(),
            availability_status=AvailabilityStatus.AVAILABLE,
            public_alias=f"Bench Donor {i}",
            visibility_enabled=True,
            profile_status=DonorProfileStatus.ACTIVE,
        )
        record_consent(user=user, consent_type=ConsentType.DONOR_DISCOVERY, policy_version="draft-1", granted=True)
        record_consent(user=user, consent_type=ConsentType.DONOR_AREA_STORAGE, policy_version="draft-1", granted=True)

    settings.ALLOWED_HOSTS = ["testserver", "localhost", "127.0.0.1"]
    client = Client()
    scenarios = {
        "health_live": ("/health/live/", {}),
        "api_donor_geo_search": (
            "/api/v1/donors/",
            {"latitude": "23.8041", "longitude": "90.3667", "radius_km": "10"},
        ),
        "api_blood_request_list": ("/api/v1/blood-requests/", {}),
    }

    report = {"environment": "in_process_sqlite_memory", "iterations": iterations, "scenarios": {}}
    for name, (path, params) in scenarios.items():
        latencies_ms = []
        errors = 0
        t_start = time.perf_counter()
        for _ in range(iterations):
            t0 = time.perf_counter()
            resp = client.get(path, params)
            latencies_ms.append((time.perf_counter() - t0) * 1000.0)
            if resp.status_code != 200:
                errors += 1
        total_s = time.perf_counter() - t_start
        latencies_ms.sort()
        report["scenarios"][name] = {
            "rps": round(iterations / total_s, 2) if total_s > 0 else 0.0,
            "p50_ms": _percentile(latencies_ms, 0.50),
            "p95_ms": _percentile(latencies_ms, 0.95),
            "mean_ms": round(statistics.mean(latencies_ms), 3),
            "error_rate": round(errors / iterations, 4),
        }
    return report


if __name__ == "__main__":
    print(json.dumps(run_benchmark(), indent=2))
