"""Dependency-aware liveness and readiness endpoints."""

import os

import redis
from django.db import DatabaseError, connections
from django.http import JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET


_ESSENTIAL_TABLES = frozenset(
    {
        "django_migrations",
        "django_session",
        "accounts_user",
        "donors_donorprofile",
        "locations_location",
        "requests_bloodrequest",
        "connections_contactrequest",
        "connections_chatconversation",
        "connections_chatmessage",
        "notifications_notification",
        "governance_consentrecord",
    }
)


def _database_status() -> str:
    try:
        conn = connections["default"]
        with conn.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
            existing_tables = set(conn.introspection.table_names(cursor))
            if not _ESSENTIAL_TABLES.issubset(existing_tables):
                return "unavailable"
            cursor.execute("SELECT 1 FROM django_migrations LIMIT 1")
            if cursor.fetchone() is None:
                return "unavailable"
    except (DatabaseError, OSError):
        return "unavailable"
    return "ok"


def _redis_status() -> str:
    redis_url = os.environ.get("REDIS_URL", "")
    if not redis_url:
        return "not_configured"

    client = None
    try:
        client = redis.Redis.from_url(
            redis_url,
            socket_connect_timeout=1,
            socket_timeout=1,
        )
        client.ping()
    except (redis.RedisError, OSError, ValueError):
        return "unavailable"
    finally:
        if client is not None:
            try:
                client.close()
            except (redis.RedisError, OSError):
                pass
    return "ok"


@never_cache
@require_GET
def liveness(request):
    """Report only that the process can serve a request."""
    return JsonResponse({"status": "alive"})


@never_cache
@require_GET
def readiness(request):
    """Report each required dependency without exposing its configuration."""
    dependencies = {
        "database": _database_status(),
        "redis": _redis_status(),
    }
    ready = all(status == "ok" for status in dependencies.values())
    return JsonResponse(
        {
            "status": "ready" if ready else "not_ready",
            "dependencies": dependencies,
        },
        status=200 if ready else 503,
    )
