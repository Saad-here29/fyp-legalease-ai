"""Part D load test. Run against scripts/dev/load_test_app.py (fake AI/OCR/TTS/STT — see that
file), never against a server holding a real Groq key.

    cd backend
    set LOCUST_TOKENS=tests\load\tokens.json   (optional; default is that same path)
    ..\venv\Scripts\python -m locust -f tests\load\locustfile.py --host http://127.0.0.1:8201

Each simulated user is handed one pre-made account + token (seeded by scripts/dev/seed_load_users.py)
so sign-in is not on the hot path for the main scenarios — LoginCheckUser below is the one user
class that actually calls /auth/login, and only a handful of them, to check the 10/minute-per-IP
limit without it tripping on the other scenarios.
"""

from __future__ import annotations

import itertools
import json
import os
import random
from pathlib import Path

from locust import HttpUser, between, tag, task

TOKENS_PATH = Path(os.environ.get("LOCUST_TOKENS", Path(__file__).parent / "tokens.json"))
_ACCOUNTS = json.loads(TOKENS_PATH.read_text()) if TOKENS_PATH.exists() else []
_POOL = itertools.cycle(_ACCOUNTS) if _ACCOUNTS else None


class SignedInUser(HttpUser):
    """Dashboard, case list/detail, document list, knowledge-base search, one fake AI chat
    message, notification poll — one pre-made account per simulated user, cycled if there are
    more users than seeded accounts."""

    wait_time = between(1, 3)
    weight = 20

    def on_start(self):
        if not _POOL:
            raise RuntimeError(f"No accounts in {TOKENS_PATH} — run scripts/dev/seed_load_users.py first.")
        account = next(_POOL)
        self.headers = {"Authorization": f"Bearer {account['token']}"}
        self.case_id = account["case_id"]

    @task(3)
    def dashboard(self):
        self.client.get("/api/v1/cases/stats", headers=self.headers, name="GET /cases/stats (dashboard)")
        self.client.get("/api/v1/notifications/unread-count", headers=self.headers, name="GET /notifications/unread-count")

    @task(3)
    def case_list(self):
        self.client.get("/api/v1/cases", headers=self.headers, name="GET /cases (list)")

    @task(2)
    def case_detail(self):
        if self.case_id:
            self.client.get(f"/api/v1/cases/{self.case_id}", headers=self.headers, name="GET /cases/{id} (detail)")

    @task(2)
    def document_list(self):
        if self.case_id:
            self.client.get(f"/api/v1/cases/{self.case_id}/documents", headers=self.headers, name="GET /cases/{id}/documents")

    @task(2)
    def kb_search(self):
        q = random.choice(["custody of a minor", "khula procedure", "maintenance under Section 17",
                           "inheritance shares", "dower unpaid"])
        self.client.post("/api/v1/research/search", headers=self.headers, json={"query": q, "top_k": 10},
                         name="POST /research/search (kb search)")

    @task(1)
    def chat_message(self):
        self.client.post("/api/v1/chat/message", headers=self.headers,
                         json={"message": "What does Pakistani law say about khula?"},
                         name="POST /chat/message (fake AI)")

    @task(2)
    def notification_poll(self):
        self.client.get("/api/v1/notifications", headers=self.headers, name="GET /notifications (poll)")


class LoginLimitUser(HttpUser):
    """A separate, tiny population that only exercises the login rate limit (10/minute/IP),
    so it never shares a request budget with SignedInUser's scenarios above."""

    wait_time = between(5, 10)
    weight = 1           # tagged "login_limit"; a plain -u N run excludes it with
                         # --exclude-tags login_limit. Run it alone with:
                         # locust -f locustfile.py --tags login_limit --host ...

    @tag("login_limit")
    @task
    def login_attempt(self):
        self.client.post("/api/v1/auth/login", name="POST /auth/login (rate-limit check)",
                         json={"email": "nobody@example.com", "password": "WrongPassword123"})
