import ast
from pathlib import Path
from django.test import SimpleTestCase


BASE_DIR = Path(__file__).resolve().parents[1]


class LoadTestConfigTests(SimpleTestCase):
    def test_locustfile_parses_and_defines_expected_scenarios(self):
        locust_path = BASE_DIR / "infra" / "loadtest" / "locustfile.py"
        source = locust_path.read_text(encoding="utf-8")
        ast.parse(source)
        self.assertIn("/health/live/", source)
        self.assertIn("/api/v1/donors/", source)
        self.assertIn("/api/v1/blood-requests/", source)
        self.assertIn("/api/v1/auth/token/", source)
        self.assertNotIn("latitude", source)
        self.assertNotIn("longitude", source)
        self.assertNotIn("radius_km", source)

    def test_local_benchmark_script_parses(self):
        bench_path = BASE_DIR / "scripts" / "run_local_benchmark.py"
        ast.parse(bench_path.read_text(encoding="utf-8"))
