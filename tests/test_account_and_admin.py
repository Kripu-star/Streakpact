from unittest import mock

from app import main, models
from app.config import settings


def delete_account(client, headers, password="pw-123456"):
    # httpx's .delete() has no json= argument, so send DELETE with a body via .request().
    return client.request("DELETE", "/users/me", json={"password": password}, headers=headers)


# ---------- Account deletion ----------

def test_delete_account_wrong_password(client, make_user):
    _, headers = make_user("asha")
    assert delete_account(client, headers, password="wrong").status_code == 401


def test_delete_account_removes_user_and_their_data(client, make_user, db):
    user, headers = make_user("asha")
    assert delete_account(client, headers).status_code == 200
    assert db.get(models.User, user["id"]) is None
    assert db.query(models.Streak).filter_by(user_id=user["id"]).count() == 0
    # The token now points at a user who doesn't exist.
    assert client.get("/users/me", headers=headers).status_code == 401


def test_delete_account_blocked_while_owning_group_with_members(client, make_user, make_group):
    _, owner = make_user("asha", telegram_chat_id="1")
    _, member = make_user("ravi", telegram_chat_id="2")
    group = make_group(owner)
    client.post("/groups/join", json={"invite_code": group["invite_code"]}, headers=member)

    r = delete_account(client, owner)
    assert r.status_code == 400
    assert "other members" in r.json()["detail"]


def test_delete_account_removes_solo_owned_group(client, make_user, make_group, db):
    """Regression test: a duplicate delete_user_account in crud.py used to override the
    version that cleans up owned groups, leaving an orphaned group behind."""
    _, owner = make_user("asha", telegram_chat_id="1")
    group = make_group(owner)

    assert delete_account(client, owner).status_code == 200
    assert db.get(models.Group, group["id"]) is None
    assert db.query(models.GroupStreak).filter_by(group_id=group["id"]).count() == 0
    assert db.query(models.GroupMembership).filter_by(group_id=group["id"]).count() == 0


def test_delete_account_leaves_other_peoples_groups_intact(client, make_user, make_group, db):
    _, owner = make_user("asha", telegram_chat_id="1")
    member_user, member = make_user("ravi", telegram_chat_id="2")
    group = make_group(owner)
    client.post("/groups/join", json={"invite_code": group["invite_code"]}, headers=member)

    assert delete_account(client, member).status_code == 200
    assert db.get(models.Group, group["id"]) is not None
    remaining = db.query(models.GroupMembership).filter_by(group_id=group["id"]).all()
    assert member_user["id"] not in [m.user_id for m in remaining]
    assert len(remaining) == 1  # just the owner


# ---------- Admin trigger endpoints (issue #1) ----------

def test_admin_requires_token(client):
    with mock.patch.object(main, "run_daily_pull") as job:
        assert client.post("/admin/run-daily-pull").status_code == 403
    job.assert_not_called()


def test_admin_rejects_wrong_token(client):
    with mock.patch.object(main, "run_daily_pull") as job:
        r = client.post("/admin/run-daily-pull", headers={"X-Admin-Token": "nope"})
    assert r.status_code == 403
    job.assert_not_called()


def test_admin_accepts_correct_token(client):
    with mock.patch.object(main, "run_weekly_summary") as job:
        r = client.post(
            "/admin/run-weekly-summary", headers={"X-Admin-Token": settings.ADMIN_TOKEN}
        )
    assert r.status_code == 200
    job.assert_called_once()


def test_admin_disabled_when_no_token_configured(client, monkeypatch):
    monkeypatch.setattr(settings, "ADMIN_TOKEN", "")
    with mock.patch.object(main, "run_daily_pull") as job:
        # Even an empty header must not match an empty configured token.
        r = client.post("/admin/run-daily-pull", headers={"X-Admin-Token": ""})
    assert r.status_code == 403
    job.assert_not_called()


def test_health(client):
    assert client.get("/health").json() == {"status": "ok"}
