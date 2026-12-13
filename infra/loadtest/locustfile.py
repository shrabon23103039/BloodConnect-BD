"""Reproducible Locust load-test scenarios for BloodConnect-BD.

Run against a local production-like stack (e.g., http://127.0.0.1:8080):
    locust -f infra/loadtest/locustfile.py --host http://127.0.0.1:8080
"""

import os
from locust import HttpUser, between, task


class BloodConnectGuestUser(HttpUser):
    wait_time = between(0.5, 2.0)

    @task(2)
    def health_live(self):
        self.client.get("/health/live/", name="health_live")

    @task(4)
    def donor_search(self):
        self.client.get("/api/v1/donors/", name="api_donor_search")

    @task(5)
    def donor_geo_search(self):
        self.client.get(
            "/api/v1/donors/",
            params={"latitude": "23.8041", "longitude": "90.3667", "radius_km": "10"},
            name="api_donor_geo_search",
        )

    @task(3)
    def blood_request_list(self):
        self.client.get("/api/v1/blood-requests/", name="api_blood_request_list")


class BloodConnectAuthenticatedUser(HttpUser):
    wait_time = between(1.0, 3.0)
    access_token = None

    def on_start(self):
        email = os.environ.get("LOADTEST_USER_EMAIL", "")
        password = os.environ.get("LOADTEST_USER_PASSWORD", "")
        if not email or not password:
            return
        resp = self.client.post(
            "/api/v1/auth/token/",
            json={"identifier": email, "password": password},
            name="api_auth_token",
        )
        if resp.status_code == 200:
            self.access_token = resp.json().get("access_token")

    def _auth_headers(self):
        if not self.access_token:
            return {}
        return {"Authorization": f"Bearer {self.access_token}"}

    @task(3)
    def geo_search_authenticated(self):
        self.client.get(
            "/api/v1/donors/",
            params={"latitude": "23.7985", "longitude": "90.3537", "radius_km": "10"},
            headers=self._auth_headers(),
            name="api_donor_geo_search_auth",
        )

    @task(2)
    def blood_request_list_authenticated(self):
        self.client.get(
            "/api/v1/blood-requests/",
            headers=self._auth_headers(),
            name="api_blood_request_list_auth",
        )

    @task(1)
    def chat_poll_or_list(self):
        connection_id = os.environ.get("LOADTEST_CONNECTION_ID", "")
        if not self.access_token or not connection_id:
            return
        with self.client.get(
            f"/api/v1/connections/{connection_id}/messages/",
            headers=self._auth_headers(),
            name="api_chat_poll",
            catch_response=True,
        ) as resp:
            if resp.status_code in (200, 429):
                resp.success()
