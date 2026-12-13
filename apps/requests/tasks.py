"""Scheduled background tasks for blood request lifecycle hygiene."""

import logging

from celery import shared_task
from django.db import OperationalError

from apps.requests.services import expire_due_blood_requests

logger = logging.getLogger(__name__)


@shared_task(
    bind=True,
    name="apps.requests.tasks.expire_due_blood_requests_task",
    autoretry_for=(OperationalError,),
    retry_backoff=5,
    retry_backoff_max=60,
    retry_jitter=True,
    max_retries=3,
    acks_late=True,
)
def expire_due_blood_requests_task(self, batch_size=500):
    """Transition due open blood requests to EXPIRED in bounded batches."""
    if batch_size < 1 or batch_size > 500:
        raise ValueError("batch_size must be between 1 and 500")
    expired = expire_due_blood_requests(batch_size=batch_size)
    if expired:
        logger.info(
            "Expired due blood requests.",
            extra={"event": "blood_requests_expired", "expired_count": expired},
        )
    return expired
