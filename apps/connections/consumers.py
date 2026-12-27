"""Authenticated WebSocket consumer for accepted connection conversations."""

from __future__ import annotations

import hmac
import logging
from hashlib import sha256
from uuid import UUID

from asgiref.sync import async_to_sync
from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer
from channels.layers import get_channel_layer
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.exceptions import PermissionDenied, ValidationError

from apps.accounts.throttling import client_ip_from_address, _increment_counter
from apps.connections.services import (
    get_conversation_for_participant,
    send_conversation_message,
)
from apps.connections.throttling import (
    CONNECTION_CHAT_SEND_LIMIT,
    CONNECTION_CHAT_SEND_SCOPE,
    CONNECTION_CHAT_SEND_WINDOW_SECONDS,
)

try:
    from redis.exceptions import RedisError
except ImportError:  # pragma: no cover - optional if redis client is absent
    RedisError = OSError

_CACHE_ERRORS = (OSError, RedisError)
logger = logging.getLogger("bloodconnect.request")


def chat_group_name(connection_id: UUID | str) -> str:
    """Return the private Channels group name for one accepted connection."""
    return f"connection_chat_{connection_id}"


def broadcast_chat_message(*, connection_id: UUID | str, message) -> None:
    """Best-effort broadcast of a persisted Message to connected WebSocket peers."""
    channel_layer = get_channel_layer()
    if channel_layer is None:
        return
    try:
        async_to_sync(channel_layer.group_send)(
            chat_group_name(connection_id),
            {
                "type": "chat.message",
                "message": {
                    "id": str(message.pk),
                    "body": message.body,
                    "created_at": message.created_at.isoformat(),
                    "author_id": str(message.author_id),
                },
            },
        )
    except Exception:
        # HTTP fallback persistence must succeed even if transient Redis pub/sub fails.
        return


def _verify_participant(user, connection_id: str) -> None:
    UUID(str(connection_id))
    get_conversation_for_participant(user=user, connection_id=connection_id)


def _create_message(
    *,
    user_id,
    connection_id: str,
    body,
    idempotency_key: UUID | None,
):
    User = get_user_model()
    actor = User.objects.get(pk=user_id)
    return send_conversation_message(
        user=actor,
        connection_id=connection_id,
        body=body,
        idempotency_key=idempotency_key,
    )


def _consume_message_rate_limit(*, remote_address: str, forwarded_for: str) -> bool:
    client_ip = client_ip_from_address(remote_address, forwarded_for)
    digest = hmac.new(
        settings.SECRET_KEY.encode("utf-8"),
        client_ip.encode("utf-8"),
        sha256,
    ).hexdigest()
    cache_key = f"accounts:throttle:{CONNECTION_CHAT_SEND_SCOPE}:{digest}"
    limit = CONNECTION_CHAT_SEND_LIMIT
    window_seconds = CONNECTION_CHAT_SEND_WINDOW_SECONDS
    overrides = getattr(settings, "DEVELOPMENT_THROTTLE_OVERRIDES", {})
    if settings.DEBUG and CONNECTION_CHAT_SEND_SCOPE in overrides:
        limit, window_seconds = overrides[CONNECTION_CHAT_SEND_SCOPE]
    return (
        _increment_counter(cache, cache_key, window_seconds)
        <= limit
    )


def _error_detail(error: Exception) -> str:
    if isinstance(error, ValidationError):
        if hasattr(error, "message_dict") and "body" in error.message_dict:
            return str(error.message_dict["body"][0])
        if error.messages:
            return str(error.messages[0])
    return str(error) or "Message could not be sent."


class ConnectionChatConsumer(AsyncJsonWebsocketConsumer):
    """Real-time text chat consumer scoped strictly to one accepted connection."""

    async def connect(self) -> None:
        user = self.scope.get("user")
        if user is None or not user.is_authenticated:
            await self.close(code=4401)
            return

        connection_id = self.scope["url_route"]["kwargs"].get("connection_id", "")
        try:
            await database_sync_to_async(_verify_participant)(user, connection_id)
        except (PermissionDenied, ValidationError, ValueError):
            await self.close(code=4403)
            return

        self.connection_id = str(connection_id)
        self.user_id = user.pk
        self.group_name = chat_group_name(self.connection_id)
        try:
            await self.channel_layer.group_add(self.group_name, self.channel_name)
        except _CACHE_ERRORS as error:
            logger.warning(
                "WebSocket channel layer unavailable during connect",
                extra={
                    "event": "websocket_channel_layer_unavailable",
                    "error_type": type(error).__name__,
                },
            )
            await self.close(code=4503)
            return
        await self.accept()

    async def disconnect(self, close_code: int) -> None:
        group_name = getattr(self, "group_name", None)
        if group_name and self.channel_layer is not None:
            try:
                await self.channel_layer.group_discard(group_name, self.channel_name)
            except _CACHE_ERRORS:
                pass

    async def receive_json(self, content, **kwargs) -> None:
        user = self.scope.get("user")
        if user is None or not user.is_authenticated:
            await self.close(code=4401)
            return

        if not isinstance(content, dict):
            await self.send_json(
                {
                    "type": "error",
                    "code": "invalid_payload",
                    "detail": "Invalid message payload.",
                }
            )
            return

        action = content.get("type", "send_message")
        if action == "ping":
            await self.send_json({"type": "pong"})
            return
        if action != "send_message":
            await self.send_json(
                {
                    "type": "error",
                    "code": "unsupported_action",
                    "detail": "Unsupported WebSocket action.",
                }
            )
            return

        client = self.scope.get("client") or ("", 0)
        headers = dict(self.scope.get("headers", []))
        forwarded_for = headers.get(b"x-forwarded-for", b"").decode(
            "ascii",
            errors="ignore",
        )
        try:
            allowed = await database_sync_to_async(_consume_message_rate_limit)(
                remote_address=client[0],
                forwarded_for=forwarded_for,
            )
        except _CACHE_ERRORS as error:
            logger.warning(
                "WebSocket message throttle unavailable",
                extra={
                    "event": "websocket_message_throttle_unavailable",
                    "error_type": type(error).__name__,
                },
            )
            await self.close(code=1013)
            return
        if not allowed:
            await self.send_json(
                {
                    "type": "error",
                    "code": "rate_limited",
                    "detail": "Too many messages. Please wait before sending another.",
                }
            )
            return

        idempotency_key = None
        raw_key = content.get("idempotency_key")
        if raw_key not in (None, ""):
            try:
                idempotency_key = UUID(str(raw_key))
            except (TypeError, ValueError):
                await self.send_json(
                    {
                        "type": "error",
                        "code": "invalid_payload",
                        "detail": "Enter a valid idempotency key.",
                    }
                )
                return

        try:
            message = await database_sync_to_async(_create_message)(
                user_id=self.user_id,
                connection_id=self.connection_id,
                body=content.get("body"),
                idempotency_key=idempotency_key,
            )
        except (PermissionDenied, ValidationError, get_user_model().DoesNotExist) as error:
            await self.send_json(
                {
                    "type": "error",
                    "code": "message_rejected",
                    "detail": _error_detail(error),
                }
            )
            return

        await self.channel_layer.group_send(
            self.group_name,
            {
                "type": "chat.message",
                "message": {
                    "id": str(message.pk),
                    "body": message.body,
                    "created_at": message.created_at.isoformat(),
                    "author_id": str(message.author_id),
                },
            },
        )

    async def chat_message(self, event: dict) -> None:
        payload = event["message"]
        await self.send_json(
            {
                "type": "chat_message",
                "message": {
                    "id": payload["id"],
                    "body": payload["body"],
                    "created_at": payload["created_at"],
                    "is_mine": payload["author_id"] == str(self.user_id),
                },
            }
        )
