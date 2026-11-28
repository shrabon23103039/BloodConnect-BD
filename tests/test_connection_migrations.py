import importlib
from datetime import timedelta

import pytest
from django.db import IntegrityError, connections, transaction
from django.db.migrations.exceptions import IrreversibleError
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone


MIGRATION_DATABASE_ALIAS = "p5_07_migration_test"
MIGRATION_FROM = ("connections", "0002_connection")
MIGRATION_TO = ("connections", "0003_conversation_message")


def test_conversation_backfill_filters_is_idempotent_unique_and_irreversible(
    django_db_blocker,
):
    with django_db_blocker.unblock():
        migration_database = dict(connections.databases["default"])
        migration_database.update(
            ENGINE="django.db.backends.sqlite3",
            NAME=":memory:",
            TEST={},
        )
        connections.databases[MIGRATION_DATABASE_ALIAS] = migration_database
        connection = connections[MIGRATION_DATABASE_ALIAS]
        try:
            executor = MigrationExecutor(connection)
            executor.migrate([MIGRATION_FROM])
            old_apps = executor.loader.project_state([MIGRATION_FROM]).apps
            eligible_connection_ids = _create_legacy_connections(old_apps)

            executor = MigrationExecutor(connection)
            executor.migrate([MIGRATION_TO])
            new_apps = executor.loader.project_state([MIGRATION_TO]).apps
            Conversation = new_apps.get_model("connections", "Conversation")

            conversations = Conversation.objects.using(
                MIGRATION_DATABASE_ALIAS
            )
            conversation_connection_ids = set(
                conversations.values_list("connection_id", flat=True)
            )
            assert conversation_connection_ids == eligible_connection_ids
            assert conversations.count() == len(eligible_connection_ids)

            migration = importlib.import_module(
                "apps.connections.migrations.0003_conversation_message"
            )
            with connection.schema_editor() as schema_editor:
                migration.create_existing_accepted_conversations(
                    new_apps,
                    schema_editor,
                )

            executor = MigrationExecutor(connection)
            executor.migrate([MIGRATION_TO])
            assert conversations.count() == len(eligible_connection_ids)

            with pytest.raises(IntegrityError):
                with transaction.atomic(using=MIGRATION_DATABASE_ALIAS):
                    conversations.create(
                        connection_id=next(iter(eligible_connection_ids))
                    )

            with pytest.raises(IrreversibleError):
                MigrationExecutor(connection).migrate([MIGRATION_FROM])

            table_names = connection.introspection.table_names()
            assert "connections_chatconversation" in table_names
            assert "connections_chatmessage" in table_names
            assert conversations.count() == len(eligible_connection_ids)
        finally:
            connection.close()
            connections.databases.pop(MIGRATION_DATABASE_ALIAS, None)
            try:
                delattr(connections._connections, MIGRATION_DATABASE_ALIAS)
            except AttributeError:
                pass


def _create_legacy_connections(historical_apps):
    alias = MIGRATION_DATABASE_ALIAS
    User = historical_apps.get_model("accounts", "User")
    Location = historical_apps.get_model("locations", "Location")
    DonorProfile = historical_apps.get_model("donors", "DonorProfile")
    BloodRequest = historical_apps.get_model("requests", "BloodRequest")
    ContactRequest = historical_apps.get_model("connections", "ContactRequest")
    Connection = historical_apps.get_model("connections", "Connection")

    division = Location.objects.using(alias).create(
        name_en="Migration test division",
        level="DIVISION",
        source_name="Synthetic test",
        source_version="test-v1",
    )
    district = Location.objects.using(alias).create(
        name_en="Migration test district",
        level="DISTRICT",
        parent=division,
        source_name="Synthetic test",
        source_version="test-v1",
    )
    recipient = User.objects.using(alias).create(
        email="migration-recipient@example.test",
        password="!",
        display_name="Synthetic recipient",
        account_status="ACTIVE",
    )
    donor_user = User.objects.using(alias).create(
        email="migration-donor@example.test",
        password="!",
        display_name="Synthetic donor",
        account_status="ACTIVE",
    )
    donor = DonorProfile.objects.using(alias).create(
        user=donor_user,
        blood_group="O+",
        division=division,
        district=district,
        availability_status="AVAILABLE",
        profile_status="ACTIVE",
    )
    now = timezone.now()
    blood_request = BloodRequest.objects.using(alias).create(
        requester=recipient,
        blood_group="O+",
        units_requested=1,
        required_at=now + timedelta(days=2),
        urgency="NORMAL",
        status="OPEN",
        expires_at=now + timedelta(days=3),
        division=division,
        district=district,
    )

    eligible_connection_ids = set()
    cases = (
        ("ACCEPTED", "ACTIVE"),
        ("ACCEPTED", "CLOSED"),
        ("ACCEPTED", "REPORTED"),
        ("PENDING", "ACTIVE"),
        ("DECLINED", "ACTIVE"),
        ("CANCELLED", "ACTIVE"),
        ("EXPIRED", "ACTIVE"),
    )
    for request_status, connection_status in cases:
        contact_request = ContactRequest.objects.using(alias).create(
            recipient=recipient,
            donor_profile=donor,
            blood_request=blood_request,
            status=request_status,
            expires_at=now + timedelta(days=1),
            decided_at=now if request_status != "PENDING" else None,
        )
        chat_connection = Connection.objects.using(alias).create(
            contact_request=contact_request,
            status=connection_status,
            closed_at=now if connection_status in {"CLOSED", "REPORTED"} else None,
        )
        if request_status == "ACCEPTED":
            eligible_connection_ids.add(chat_connection.pk)

    return eligible_connection_ids
