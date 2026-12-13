import json
import logging
from pathlib import Path
from unittest.mock import patch

from django.test import SimpleTestCase
from django.urls import reverse

from config.logging import JsonFormatter


BASE_DIR = Path(__file__).resolve().parents[1]


class ObservabilityAndOpsTests(SimpleTestCase):
    def test_json_formatter_emits_task_events_without_pii(self):
        formatter = JsonFormatter()
        record = logging.LogRecord(
            name="apps.notifications.tasks",
            level=logging.ERROR,
            pathname=__file__,
            lineno=1,
            msg="secret-should-not-appear donor@example.test +8801711111111",
            args=(),
            exc_info=None,
        )
        record.event = "notification_failed"
        record.error_type = "PermanentNotificationDeliveryError"

        payload = json.loads(formatter.format(record))
        self.assertEqual(payload["event"], "notification_failed")
        self.assertEqual(payload["error_type"], "PermanentNotificationDeliveryError")
        self.assertNotIn("donor@example.test", json.dumps(payload))
        self.assertNotIn("+8801711111111", json.dumps(payload))

    def test_health_ready_reports_503_when_redis_unavailable(self):
        with (
            patch("config.health._database_status", return_value="ok"),
            patch("config.health._redis_status", return_value="unavailable"),
        ):
            resp = self.client.get(reverse("health_ready"))
        self.assertEqual(resp.status_code, 503)
        self.assertEqual(resp.json()["status"], "not_ready")
        self.assertEqual(resp.json()["dependencies"]["redis"], "unavailable")

    def test_backup_and_restore_scripts_exist_with_safety_guards(self):
        backup_script = (BASE_DIR / "scripts" / "backup_local_db.ps1").read_text(encoding="utf-8")
        restore_script = (BASE_DIR / "scripts" / "verify_backup_restore.ps1").read_text(encoding="utf-8")
        self.assertIn("pg_dump", backup_script)
        self.assertIn("RetainCount", backup_script)
        self.assertIn("bcbd_restore_verify", restore_script)
        self.assertIn("Refusing to use protected database name", restore_script)
