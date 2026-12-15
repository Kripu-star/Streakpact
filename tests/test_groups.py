from app import models


def join(client, headers, invite_code):
    return client.post("/groups/join", json={"invite_code": invite_code}, headers=headers)


# ---------- Create ----------

def test_create_group_requires_linked_telegram(client, make_user):
    _, headers = make_user("asha")  # no telegram_chat_id
    r = client.post("/groups", json={"name": "G", "telegram_chat_id": "-1"}, headers=headers)
    assert r.status_code == 400
    assert "Link your personal Telegram" in r.json()["detail"]


def test_create_group_makes_creator_a_member_with_a_streak(client, make_user, make_group, db):
    user, headers = make_user("asha", telegram_chat_id="1")
    group = make_group(headers)

    assert group["creator_id"] == user["id"]
    assert len(group["invite_code"]) == 8
    members = db.query(models.GroupMembership).filter_by(group_id=group["id"]).all()
    assert [m.user_id for m in members] == [user["id"]]
    assert db.query(models.GroupStreak).filter_by(group_id=group["id"]).one().current_streak == 0


def test_telegram_group_chat_can_only_power_one_group(client, make_user, make_group):
    _, a = make_user("asha", telegram_chat_id="1")
    _, b = make_user("ravi", telegram_chat_id="2")
    make_group(a, telegram_chat_id="-100999")
    r = client.post("/groups", json={"name": "Copy", "telegram_chat_id": "-100999"}, headers=b)
    assert r.status_code == 400
    assert "already linked to another app group" in r.json()["detail"]


# ---------- Join ----------

def test_join_with_invalid_code_404(client, make_user):
    _, headers = make_user("asha", telegram_chat_id="1")
    assert join(client, headers, "NOPE1234").status_code == 404


def test_join_requires_linked_telegram(client, make_user, make_group):
    _, owner = make_user("asha", telegram_chat_id="1")
    _, unlinked = make_user("ravi")
    group = make_group(owner)
    assert join(client, unlinked, group["invite_code"]).status_code == 400


def test_join_adds_membership(client, make_user, make_group, db):
    _, owner = make_user("asha", telegram_chat_id="1")
    ravi, member = make_user("ravi", telegram_chat_id="2")
    group = make_group(owner)

    assert join(client, member, group["invite_code"]).status_code == 200
    ids = {m.user_id for m in db.query(models.GroupMembership).filter_by(group_id=group["id"])}
    assert ravi["id"] in ids


def test_joining_twice_does_not_duplicate_membership(client, make_user, make_group, db):
    _, owner = make_user("asha", telegram_chat_id="1")
    ravi, member = make_user("ravi", telegram_chat_id="2")
    group = make_group(owner)

    join(client, member, group["invite_code"])
    assert join(client, member, group["invite_code"]).status_code == 200
    assert db.query(models.GroupMembership).filter_by(user_id=ravi["id"]).count() == 1


def test_same_telegram_person_cannot_join_twice_as_two_accounts(client, make_user, make_group):
    """Anti-gaming: two accounts on one Telegram chat would let one person carry the group streak."""
    _, owner = make_user("asha", telegram_chat_id="1")
    _, alt = make_user("asha_alt", telegram_chat_id="1")
    group = make_group(owner)

    r = join(client, alt, group["invite_code"])
    assert r.status_code == 400
    assert "distinct person" in r.json()["detail"]


# ---------- Read (authorization: members only) ----------

def test_members_list_hides_raw_telegram_ids(client, make_user, make_group):
    _, owner = make_user("asha", telegram_chat_id="1")
    group = make_group(owner)

    r = client.get(f"/groups/{group['id']}/members", headers=owner)
    assert r.status_code == 200
    member = r.json()[0]
    assert member["telegram_linked"] is True
    assert "telegram_chat_id" not in member


def test_non_member_cannot_see_members(client, make_user, make_group):
    _, owner = make_user("asha", telegram_chat_id="1")
    _, outsider = make_user("ravi", telegram_chat_id="2")
    group = make_group(owner)
    assert client.get(f"/groups/{group['id']}/members", headers=outsider).status_code == 403


def test_non_member_cannot_see_streak(client, make_user, make_group):
    _, owner = make_user("asha", telegram_chat_id="1")
    _, outsider = make_user("ravi", telegram_chat_id="2")
    group = make_group(owner)
    assert client.get(f"/groups/{group['id']}/streak", headers=owner).status_code == 200
    assert client.get(f"/groups/{group['id']}/streak", headers=outsider).status_code == 403


def test_my_groups_lists_only_my_groups(client, make_user, make_group):
    _, a = make_user("asha", telegram_chat_id="1")
    _, b = make_user("ravi", telegram_chat_id="2")
    mine = make_group(a, name="Mine", telegram_chat_id="-1")
    make_group(b, name="Theirs", telegram_chat_id="-2")

    r = client.get("/users/me/groups", headers=a)
    assert [g["id"] for g in r.json()] == [mine["id"]]


# ---------- Change the group's Telegram chat ----------

def test_non_member_cannot_change_group_chat(client, make_user, make_group):
    _, owner = make_user("asha", telegram_chat_id="1")
    _, outsider = make_user("ravi", telegram_chat_id="2")
    group = make_group(owner)
    r = client.patch(
        f"/groups/{group['id']}/telegram-chat-id", json={"telegram_chat_id": "-5"}, headers=outsider
    )
    assert r.status_code == 403


def test_cannot_move_group_onto_a_chat_another_group_uses(client, make_user, make_group):
    _, a = make_user("asha", telegram_chat_id="1")
    group = make_group(a, telegram_chat_id="-1")
    make_group(a, name="Second", telegram_chat_id="-2")
    r = client.patch(
        f"/groups/{group['id']}/telegram-chat-id", json={"telegram_chat_id": "-2"}, headers=a
    )
    assert r.status_code == 400


# ---------- Leave and delete ----------

def test_creator_cannot_leave_own_group(client, make_user, make_group):
    _, owner = make_user("asha", telegram_chat_id="1")
    group = make_group(owner)
    r = client.post(f"/groups/{group['id']}/leave", headers=owner)
    assert r.status_code == 400


def test_member_can_leave(client, make_user, make_group, db):
    _, owner = make_user("asha", telegram_chat_id="1")
    ravi, member = make_user("ravi", telegram_chat_id="2")
    group = make_group(owner)
    join(client, member, group["invite_code"])

    assert client.post(f"/groups/{group['id']}/leave", headers=member).status_code == 200
    assert db.query(models.GroupMembership).filter_by(user_id=ravi["id"]).count() == 0
    # Leaving twice: nothing left to remove.
    assert client.post(f"/groups/{group['id']}/leave", headers=member).status_code == 404


def test_only_creator_can_delete_group(client, make_user, make_group):
    _, owner = make_user("asha", telegram_chat_id="1")
    _, member = make_user("ravi", telegram_chat_id="2")
    group = make_group(owner)
    join(client, member, group["invite_code"])
    assert client.delete(f"/groups/{group['id']}", headers=member).status_code == 403


def test_deleting_group_removes_memberships_and_streak(client, make_user, make_group, db):
    _, owner = make_user("asha", telegram_chat_id="1")
    _, member = make_user("ravi", telegram_chat_id="2")
    group = make_group(owner)
    join(client, member, group["invite_code"])

    assert client.delete(f"/groups/{group['id']}", headers=owner).status_code == 200
    assert db.get(models.Group, group["id"]) is None
    assert db.query(models.GroupMembership).filter_by(group_id=group["id"]).count() == 0
    assert db.query(models.GroupStreak).filter_by(group_id=group["id"]).count() == 0


def test_delete_missing_group_404(client, make_user):
    _, headers = make_user("asha", telegram_chat_id="1")
    assert client.delete("/groups/doesnotexist", headers=headers).status_code == 404
