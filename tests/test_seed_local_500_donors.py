from io import StringIO
from unittest.mock import patch

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.accounts.models import AccountStatus, User
from apps.donors.management.commands.seed_local_500_donors import (
    EXPECTED_SYNTHETIC_DONOR_COUNT,
    _validate_local_500_target,
)
from apps.donors.models import AvailabilityStatus, DonorProfile
from apps.governance.models import ConsentRecord


@pytest.mark.parametrize(
    ("host", "port"),
    [("db", "5432"), ("127.0.0.1", "55432"), ("localhost", "55432")],
)
def test_validate_local_500_target_accepts_approved_local_configs(host, port):
    _validate_local_500_target(
        confirmed=True,
        settings_module="config.settings.development",
        debug=True,
        environment={},
        database={
            "ENGINE": "django.db.backends.postgresql",
            "NAME": "bcbd_dev",
            "HOST": host,
            "PORT": port,
        },
    )


@pytest.mark.parametrize(
    ("kwargs", "match"),
    [
        ({"confirmed": False}, "confirm-local-demo"),
        ({"settings_module": "config.settings.free_staging"}, "config.settings.development"),
        ({"debug": False}, "DEBUG"),
        ({"environment": {"RENDER": "true"}}, "hosted environment"),
        (
            {
                "database": {
                    "ENGINE": "django.db.backends.postgresql",
                    "NAME": "bloodconnect-bd",
                    "HOST": "ep-synthetic-staging-pooler.ap-southeast-1.aws.neon.tech",
                    "PORT": "5432",
                }
            },
            "bcbd_dev",
        ),
        (
            {
                "database": {
                    "ENGINE": "django.db.backends.postgresql",
                    "NAME": "bcbd_dev",
                    "HOST": "ep-something.ap-southeast-1.aws.neon.tech",
                    "PORT": "5432",
                }
            },
            "Neon",
        ),
        (
            {
                "database": {
                    "ENGINE": "django.db.backends.postgresql",
                    "NAME": "bcbd_dev",
                    "HOST": "db",
                    "PORT": "55432",
                }
            },
            "5432",
        ),
        (
            {
                "database": {
                    "ENGINE": "django.db.backends.postgresql",
                    "NAME": "bcbd_dev",
                    "HOST": "127.0.0.1",
                    "PORT": "5432",
                }
            },
            "55432",
        ),
    ],
)
def test_validate_local_500_target_rejects_unsafe_targets(kwargs, match):
    base = {
        "confirmed": True,
        "settings_module": "config.settings.development",
        "debug": True,
        "environment": {},
        "database": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": "bcbd_dev",
            "HOST": "db",
            "PORT": "5432",
        },
    }
    base.update(kwargs)
    with pytest.raises(CommandError, match=match):
        _validate_local_500_target(**base)


@pytest.mark.django_db
def test_seed_local_500_donors_dry_run_rolls_back():
    out = StringIO()
    with patch("apps.donors.management.commands.seed_local_500_donors._assert_local_environment"):
        call_command(
            "seed_local_500_donors",
            "--confirm-local-demo",
            "--demo-password",
            "Local-Demo-Only-Pass!2026",
            "--dry-run",
            stdout=out,
        )

    assert "[DRY-RUN (rolled back)]" in out.getvalue()
    assert User.objects.count() == 0
    assert DonorProfile.objects.count() == 0
    assert ConsentRecord.objects.count() == 0


@pytest.mark.django_db
def test_seed_local_500_donors_creates_500_and_is_idempotent():
    manual_user = User.objects.create_user(
        email="manual.local@example.test",
        display_name="Manual Local User",
        password="Manual-Local-Password!123",
    )

    out1 = StringIO()
    with patch("apps.donors.management.commands.seed_local_500_donors._assert_local_environment"):
        call_command(
            "seed_local_500_donors",
            "--confirm-local-demo",
            "--demo-password",
            "Local-Demo-Only-Pass!2026",
            stdout=out1,
        )

    assert "[INITIALIZED] users_created=500 profiles_created=500 consents_created=2000" in out1.getvalue()
    assert User.objects.count() == EXPECTED_SYNTHETIC_DONOR_COUNT + 1
    assert DonorProfile.objects.count() == EXPECTED_SYNTHETIC_DONOR_COUNT
    assert ConsentRecord.objects.filter(granted=True).count() == 2000
    assert DonorProfile.objects.filter(availability_status=AvailabilityStatus.AVAILABLE).count() == 445
    assert DonorProfile.objects.discoverable().count() == 445

    sample_user = User.objects.get(email="staging_donor_006@example.test")
    assert sample_user.account_status == AccountStatus.ACTIVE
    assert sample_user.is_staff is False
    assert sample_user.is_superuser is False
    assert sample_user.check_password("Local-Demo-Only-Pass!2026") is True

    # Second run is strictly idempotent and preserves existing passwords & manual accounts
    out2 = StringIO()
    with patch("apps.donors.management.commands.seed_local_500_donors._assert_local_environment"):
        call_command(
            "seed_local_500_donors",
            "--confirm-local-demo",
            "--demo-password",
            "Different-Password!999",
            stdout=out2,
        )

    assert "already initialized (500/500)" in out2.getvalue()
    assert User.objects.count() == EXPECTED_SYNTHETIC_DONOR_COUNT + 1
    assert DonorProfile.objects.count() == EXPECTED_SYNTHETIC_DONOR_COUNT
    assert ConsentRecord.objects.filter(granted=True).count() == 2000
    sample_user.refresh_from_db()
    assert sample_user.check_password("Local-Demo-Only-Pass!2026") is True
    manual_user.refresh_from_db()
    assert manual_user.check_password("Manual-Local-Password!123") is True


@pytest.mark.django_db
def test_seed_local_500_donors_reconciles_partial_state_and_protects_staff():
    partial_user = User.objects.create_user(
        email="staging_donor_006@example.test",
        display_name="Partial User",
        password="Keep-Existing-Password!123",
    )
    partial_user.account_status = AccountStatus.ACTIVE
    partial_user.save(update_fields=["account_status", "updated_at"])

    out = StringIO()
    with patch("apps.donors.management.commands.seed_local_500_donors._assert_local_environment"):
        call_command(
            "seed_local_500_donors",
            "--confirm-local-demo",
            "--demo-password",
            "Local-Demo-Only-Pass!2026",
            stdout=out,
        )

    assert "[INITIALIZED] users_created=499 profiles_created=500 consents_created=2000" in out.getvalue()
    partial_user.refresh_from_db()
    assert partial_user.check_password("Keep-Existing-Password!123") is True
    assert DonorProfile.objects.filter(user=partial_user).exists() is True
    assert ConsentRecord.objects.filter(user=partial_user, granted=True).count() == 4
