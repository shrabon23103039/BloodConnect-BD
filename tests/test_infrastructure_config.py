from pathlib import Path
from django.test import SimpleTestCase
import yaml


BASE_DIR = Path(__file__).resolve().parents[1]


class InfrastructureConfigTests(SimpleTestCase):
    def test_compose_profiles_healthchecks_and_memory_limits(self):
        compose_path = BASE_DIR / "compose.yaml"
        data = yaml.safe_load(compose_path.read_text(encoding="utf-8"))
        services = data["services"]

        # Core services work without optional profiles and stay within 8 GB RAM budget.
        for name in ("db", "redis", "web", "worker", "beat"):
            self.assertIn(name, services)
            self.assertNotIn("profiles", services[name])
            self.assertIn("mem_limit", services[name])

        # Production-like ASGI + reverse proxy services belong to 'infra' profile.
        self.assertEqual(services["web-gunicorn"]["profiles"], ["infra"])
        self.assertEqual(services["nginx"]["profiles"], ["infra"])
        self.assertIn("daphne", services["web-gunicorn"]["command"])
        self.assertIn("config.asgi:application", services["web-gunicorn"]["command"])
        self.assertIn("healthcheck", services["web-gunicorn"])
        self.assertIn("healthcheck", services["nginx"])

        # Mailpit is strictly isolated to the development-only 'mail' profile.
        self.assertEqual(services["mailpit"]["profiles"], ["mail"])
        self.assertIn("healthcheck", services["mailpit"])

        # Persistent volumes for both PostgreSQL and Redis.
        volumes = data["volumes"]
        self.assertIn("postgres_data", volumes)
        self.assertIn("redis_data", volumes)

    def test_nginx_config_sets_proxy_and_security_headers(self):
        nginx_conf = (BASE_DIR / "infra" / "nginx" / "default.conf").read_text(encoding="utf-8")
        self.assertIn("server web-gunicorn:8000;", nginx_conf)
        self.assertIn("proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;", nginx_conf)
        self.assertIn("proxy_set_header X-Forwarded-Proto $scheme;", nginx_conf)
        self.assertIn("proxy_set_header X-Real-IP $remote_addr;", nginx_conf)
        self.assertIn("server_tokens off;", nginx_conf)
        self.assertIn("client_max_body_size 10m;", nginx_conf)
        self.assertIn("location = /health/live/", nginx_conf)
        self.assertIn("location = /health/ready/", nginx_conf)
        self.assertIn("location /ws/", nginx_conf)
        self.assertIn("proxy_set_header Upgrade $http_upgrade;", nginx_conf)

    def test_render_start_uses_asgi_server_for_websocket_routes(self):
        start_script = (BASE_DIR / "scripts" / "render_start.sh").read_text(
            encoding="utf-8"
        )
        self.assertIn("exec daphne -b 0.0.0.0 -p \"${PORT}\" config.asgi:application", start_script)
        self.assertNotIn("config.wsgi:application", start_script)
        self.assertIn("dockerCommand: sh scripts/render_start.sh", (BASE_DIR / "render.yaml").read_text(encoding="utf-8"))
