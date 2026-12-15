"""Shared test setup.

Three rules every test gets for free:
1. A fresh in-memory SQLite database per test, so no test can see another's data.
2. The app's get_db dependency is swapped for one that uses that database.
3. Real network calls are blocked, so a test can never hit LeetCode/Telegram/Groq by accident.
"""

import os

# Must be set BEFORE the app is imported: app.config reads the environment at import time, and
# load_dotenv() never overrides variables that already exist, so these win over a local .env.
os.environ["DATABASE_URL"] = "sqlite://"
os.environ["JWT_SECRET_KEY"] = "test-secret-key"
os.environ["TELEGRAM_BOT_TOKEN"] = ""  # empty -> send_message just prints, never calls Telegram
os.environ["TELEGRAM_BOT_USERNAME"] = "streakpact_test_bot"
os.environ["GROQ_API_KEY"] = ""
os.environ["ADMIN_TOKEN"] = "test-admin-token"

import pytest
import requests
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main
from app.database import Base, get_db
from app.services import leetcode


@pytest.fixture
def SessionTest():
    # StaticPool + check_same_thread=False: every connection is the SAME in-memory database.
    # Without it, each new connection to "sqlite://" would get its own empty database.
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    yield sessionmaker(bind=engine, autoflush=False)
    engine.dispose()


@pytest.fixture
def db(SessionTest):
    session = SessionTest()
    yield session
    session.close()


@pytest.fixture
def client(SessionTest):
    def override_get_db():
        session = SessionTest()
        try:
            yield session
        finally:
            session.close()

    main.app.dependency_overrides[get_db] = override_get_db
    # Not used as a context manager on purpose: that would fire the startup event and start
    # the real APScheduler in the background during tests.
    yield TestClient(main.app)
    main.app.dependency_overrides.clear()


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def blocked(*args, **kwargs):
        raise RuntimeError("Real network call attempted in a test - mock it instead")

    monkeypatch.setattr(requests.sessions.Session, "request", blocked)


@pytest.fixture(autouse=True)
def leetcode_handles_exist(monkeypatch):
    """Signup checks the LeetCode handle exists; pretend every handle does unless a test says otherwise."""
    monkeypatch.setattr(main.leetcode, "validate_username", lambda username: True)


@pytest.fixture(autouse=True)
def clear_difficulty_cache():
    leetcode._difficulty_cache.clear()
    yield
    leetcode._difficulty_cache.clear()


@pytest.fixture
def make_user(client):
    """Signs a user up and logs them in. Returns (user_json, auth_headers)."""

    def _make(username, telegram_chat_id=None, password="pw-123456", leetcode_username=None):
        body = {
            "username": username,
            "password": password,
            "leetcode_username": leetcode_username or f"lc_{username}",
        }
        if telegram_chat_id:
            body["telegram_chat_id"] = telegram_chat_id
        r = client.post("/users", json=body)
        assert r.status_code == 200, r.text
        token = client.post(
            "/auth/login", data={"username": username, "password": password}
        ).json()["access_token"]
        return r.json(), {"Authorization": f"Bearer {token}"}

    return _make


@pytest.fixture
def make_group(client):
    """Creates a group as the given (already Telegram-linked) user. Returns the group JSON."""

    def _make(headers, name="Grinders", telegram_chat_id="-100111"):
        r = client.post(
            "/groups", json={"name": name, "telegram_chat_id": telegram_chat_id}, headers=headers
        )
        assert r.status_code == 200, r.text
        return r.json()

    return _make
