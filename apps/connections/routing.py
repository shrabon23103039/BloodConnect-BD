"""WebSocket URL routing for accepted connection conversations."""

from django.urls import re_path

from apps.connections.consumers import ConnectionChatConsumer

websocket_urlpatterns = [
    re_path(
        r"^ws/connections/(?P<connection_id>[0-9a-f-]+)/chat/$",
        ConnectionChatConsumer.as_asgi(),
    ),
]
