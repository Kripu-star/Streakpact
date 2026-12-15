from datetime import datetime, timedelta, timezone

from jose import jwt

from app.config import settings


def test_signup_returns_user_without_password(client):
    r = client.post(
        "/users", json={"username": "asha", "password": "pw-123456", "leetcode_username": "asha_lc"}
    )
    assert r.status_code == 200
    body = r.json()
    assert body["username"] == "asha"
    # response_model=UserOut must filter these out, even though the ORM object has them.
    assert "password" not in body
    assert "hashed_password" not in body


def test_signup_rejects_taken_username(client, make_user):
    make_user("asha")
    r = client.post(
        "/users", json={"username": "asha", "password": "x", "leetcode_username": "other"}
    )
    assert r.status_code == 400
    assert "Username already taken" in r.json()["detail"]


def test_signup_rejects_leetcode_handle_already_linked(client, make_user):
    make_user("asha", leetcode_username="shared_handle")
    r = client.post(
        "/users", json={"username": "ravi", "password": "x", "leetcode_username": "shared_handle"}
    )
    assert r.status_code == 400
    assert "already linked" in r.json()["detail"]


def test_signup_rejects_nonexistent_leetcode_handle(client, monkeypatch):
    from app import main

    monkeypatch.setattr(main.leetcode, "validate_username", lambda u: False)
    r = client.post("/users", json={"username": "asha", "password": "x", "leetcode_username": "ghost"})
    assert r.status_code == 400
    assert "does not exist" in r.json()["detail"]


def test_signup_returns_502_when_leetcode_is_down(client, monkeypatch):
    from app import main

    def down(u):
        raise ConnectionError("LeetCode unreachable")

    monkeypatch.setattr(main.leetcode, "validate_username", down)
    r = client.post("/users", json={"username": "asha", "password": "x", "leetcode_username": "a"})
    assert r.status_code == 502


def test_signup_creates_streak_row(client, db):
    from app import models

    client.post("/users", json={"username": "asha", "password": "x", "leetcode_username": "a"})
    user = db.query(models.User).filter_by(username="asha").one()
    assert user.streak is not None
    assert user.streak.current_streak == 0


def test_password_is_stored_hashed(client, db):
    from app import models

    client.post("/users", json={"username": "asha", "password": "pw-123456", "leetcode_username": "a"})
    user = db.query(models.User).filter_by(username="asha").one()
    assert user.hashed_password != "pw-123456"
    assert user.hashed_password.startswith("$2")  # bcrypt hash prefix


def test_login_returns_bearer_token(client, make_user):
    make_user("asha")
    r = client.post("/auth/login", data={"username": "asha", "password": "pw-123456"})
    assert r.status_code == 200
    assert r.json()["token_type"] == "bearer"
    assert r.json()["access_token"]


def test_login_wrong_password_401(client, make_user):
    make_user("asha")
    r = client.post("/auth/login", data={"username": "asha", "password": "wrong"})
    assert r.status_code == 401


def test_login_unknown_user_gets_same_error_as_wrong_password(client, make_user):
    make_user("asha")
    wrong_pw = client.post("/auth/login", data={"username": "asha", "password": "wrong"})
    no_user = client.post("/auth/login", data={"username": "nobody", "password": "wrong"})
    # Identical responses: an attacker can't use this endpoint to find out which usernames exist.
    assert no_user.status_code == wrong_pw.status_code == 401
    assert no_user.json() == wrong_pw.json()


def test_me_requires_token(client):
    assert client.get("/users/me").status_code == 401


def test_me_rejects_garbage_token(client):
    r = client.get("/users/me", headers={"Authorization": "Bearer not-a-jwt"})
    assert r.status_code == 401


def test_me_rejects_token_signed_with_another_key(client, make_user):
    user, _ = make_user("asha")
    forged = jwt.encode(
        {"sub": user["id"], "exp": datetime.now(timezone.utc) + timedelta(hours=1)},
        "attacker-key",
        algorithm="HS256",
    )
    r = client.get("/users/me", headers={"Authorization": f"Bearer {forged}"})
    assert r.status_code == 401


def test_me_rejects_expired_token(client, make_user):
    user, _ = make_user("asha")
    expired = jwt.encode(
        {"sub": user["id"], "exp": datetime.now(timezone.utc) - timedelta(minutes=1)},
        settings.JWT_SECRET_KEY,
        algorithm=settings.JWT_ALGORITHM,
    )
    r = client.get("/users/me", headers={"Authorization": f"Bearer {expired}"})
    assert r.status_code == 401


def test_me_returns_the_user_from_the_token(client, make_user):
    asha, asha_headers = make_user("asha")
    make_user("ravi")
    r = client.get("/users/me", headers=asha_headers)
    assert r.status_code == 200
    assert r.json()["id"] == asha["id"]
