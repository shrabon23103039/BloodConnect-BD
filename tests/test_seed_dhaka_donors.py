from unittest.mock import patch

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.donors.management.commands.seed_dhaka_donors import (
    _assert_local_environment,
    _validate_local_database_target,
)


LOCAL_DATABASE = {
    "ENGINE": "django.db.backends.postgresql",
    "NAME": "bcbd_dev",
    "HOST": "localhost",
}


def _validate_target(database=None, **overrides):
    values = {
        "settings_module": "config.settings.development",
        "debug": True,
        "environment": {},
        "database": database or LOCAL_DATABASE,
    }
    values.update(overrides)
    _validate_local_database_target(**values)


def test_seed_dhaka_accepts_only_the_explicit_local_development_database():
    _validate_target()


@pytest.mark.parametrize(
    "host",
    (
        "db",
        "192.168.1.20",
        "10.0.0.15",
        "172.20.0.3",
        "staging-db.example.test",
        "production-db.example.test",
    ),
)
def test_seed_dhaka_rejects_remote_or_private_network_database_hosts(host):
    with pytest.raises(CommandError, match="loopback or local-socket"):
        _validate_target({**LOCAL_DATABASE, "HOST": host})


def test_seed_dhaka_rejects_remote_postgres_server_behind_local_host(monkeypatch):
    class RemoteAddressCursor:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc_value, traceback):
            return False

        def execute(self, query):
            self.query = query

        def fetchone(self):
            return ("10.0.0.15",)

    class RemoteAddressConnection:
        vendor = "postgresql"

        def cursor(self):
            return RemoteAddressCursor()

    monkeypatch.setattr(
        "apps.donors.management.commands.seed_dhaka_donors._validate_local_database_target",
        lambda **kwargs: None,
    )
    monkeypatch.setattr(
        "apps.donors.management.commands.seed_dhaka_donors.connection",
        RemoteAddressConnection(),
    )

    with pytest.raises(CommandError, match="non-loopback PostgreSQL server"):
        _assert_local_environment()


@pytest.mark.parametrize(
    "database",
    (
        {**LOCAL_DATABASE, "NAME": "bloodconnect_staging"},
        {**LOCAL_DATABASE, "NAME": "bloodconnect_production"},
        {**LOCAL_DATABASE, "ENGINE": "django.db.backends.sqlite3"},
    ),
)
def test_seed_dhaka_rejects_unapproved_database_identities(database):
    with pytest.raises(CommandError, match="approved local"):
        _validate_target(database)


def test_seed_dhaka_rejects_hosted_and_non_development_settings():
    with pytest.raises(CommandError, match="config.settings.development"):
        _validate_target(settings_module="config.settings.production")
    with pytest.raises(CommandError, match="DEBUG is False"):
        _validate_target(debug=False)
    with pytest.raises(CommandError, match="hosted environment"):
        _validate_target(environment={"RENDER": "true"})


@pytest.mark.django_db
def test_seed_dhaka_requires_confirmation_before_reading_or_writing(monkeypatch):
    monkeypatch.setattr(
        "apps.donors.management.commands.seed_dhaka_donors._assert_local_environment",
        lambda: None,
    )
    with patch(
        "apps.donors.management.commands.seed_dhaka_donors.Command._find_synthetic_users"
    ) as find_users:
        with pytest.raises(CommandError, match="--confirm-local-demo"):
            call_command("seed_dhaka_donors", "--count=100")
        with pytest.raises(CommandError, match="--confirm-reset-existing-demo"):
            call_command(
                "seed_dhaka_donors",
                "--count=100",
                "--confirm-local-demo",
                "--reset-existing-demo",
            )
        find_users.assert_not_called()


@pytest.mark.django_db
def test_seed_dhaka_reset_confirmation_requires_reset_flag(monkeypatch):
    monkeypatch.setattr(
        "apps.donors.management.commands.seed_dhaka_donors._assert_local_environment",
        lambda: None,
    )
    with pytest.raises(CommandError, match="requires --reset-existing-demo"):
        call_command(
            "seed_dhaka_donors",
            "--count=100",
            "--confirm-reset-existing-demo",
        )
