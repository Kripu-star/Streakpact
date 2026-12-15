"""Unit tests for the streak rules in crud.py, run against the database directly (no HTTP)."""

from datetime import date, timedelta

import pytest

from app import crud, models

DAY1 = date(2026, 3, 9)


@pytest.fixture
def today(monkeypatch):
    """Controls what date.today() returns inside crud.py. Call today.set(d) to move the clock."""

    class Clock:
        current = DAY1

        def set(self, d):
            Clock.current = d

    class FakeDate(date):
        @classmethod
        def today(cls):
            return Clock.current

    monkeypatch.setattr(crud, "date", FakeDate)
    return Clock()


def new_user(db, name="asha", streak=None):
    user = models.User(username=name, hashed_password="x", leetcode_username=f"lc_{name}")
    db.add(user)
    db.flush()
    if streak is not None:
        db.add(models.Streak(user_id=user.id, **streak))
    db.commit()
    return user


def new_group(db, members, gstreak=None):
    group = models.Group(name="G", creator_id=members[0].id)
    db.add(group)
    db.flush()
    for m in members:
        db.add(models.GroupMembership(user_id=m.id, group_id=group.id))
    db.add(models.GroupStreak(group_id=group.id, **(gstreak or {"current_streak": 0, "longest_streak": 0})))
    db.commit()
    return group


# ---------- Personal streak ----------

def test_first_active_day_starts_streak_at_1(db, today):
    u = new_user(db, streak={"current_streak": 0, "longest_streak": 0})
    s = crud.update_user_streak(db, u.id, was_active_today=True)
    assert (s.current_streak, s.longest_streak, s.last_active_date) == (1, 1, DAY1)


def test_consecutive_days_extend_streak(db, today):
    u = new_user(db, streak={"current_streak": 0, "longest_streak": 0})
    for i in range(3):
        today.set(DAY1 + timedelta(days=i))
        s = crud.update_user_streak(db, u.id, was_active_today=True)
    assert (s.current_streak, s.longest_streak) == (3, 3)


def test_gap_restarts_streak_but_keeps_longest(db, today):
    u = new_user(db, streak={"current_streak": 7, "longest_streak": 7, "last_active_date": DAY1})
    today.set(DAY1 + timedelta(days=3))  # skipped two days
    s = crud.update_user_streak(db, u.id, was_active_today=True)
    assert (s.current_streak, s.longest_streak) == (1, 7)


def test_inactive_day_resets_to_zero_keeps_longest(db, today):
    u = new_user(db, streak={"current_streak": 4, "longest_streak": 9, "last_active_date": DAY1})
    today.set(DAY1 + timedelta(days=1))
    s = crud.update_user_streak(db, u.id, was_active_today=False)
    assert (s.current_streak, s.longest_streak) == (0, 9)


def test_midnight_boundary_counts_as_consecutive_days(db, today):
    """Active at 23:59 one day and 00:01 the next: two minutes apart, but two calendar days,
    so the streak must go up, not count as the same day."""
    u = new_user(db, streak={"current_streak": 0, "longest_streak": 0})
    today.set(DAY1)
    crud.update_user_streak(db, u.id, was_active_today=True)
    today.set(DAY1 + timedelta(days=1))
    s = crud.update_user_streak(db, u.id, was_active_today=True)
    assert s.current_streak == 2


def test_same_day_double_check_in_counts_once(db, today):
    """Regression test for issue #2."""
    u = new_user(db, streak={"current_streak": 5, "longest_streak": 5,
                             "last_active_date": DAY1 - timedelta(days=1)})
    crud.update_user_streak(db, u.id, was_active_today=True)
    s = crud.update_user_streak(db, u.id, was_active_today=True)
    assert s.current_streak == 6


def test_inactive_reading_after_credited_day_does_not_reset(db, today):
    """Regression test for issue #2: a later run the same day can't undo today's credit."""
    u = new_user(db, streak={"current_streak": 5, "longest_streak": 5,
                             "last_active_date": DAY1 - timedelta(days=1)})
    crud.update_user_streak(db, u.id, was_active_today=True)
    s = crud.update_user_streak(db, u.id, was_active_today=False)
    assert s.current_streak == 6


def test_missing_streak_row_is_created_without_crashing(db, today):
    """Regression test for issue #2: Column(default=0) isn't applied until INSERT."""
    u = new_user(db)  # no Streak row at all
    s = crud.update_user_streak(db, u.id, was_active_today=True)
    assert (s.current_streak, s.longest_streak) == (1, 1)


# ---------- Group streak ----------

def activate(db, *users):
    for u in users:
        crud.update_user_streak(db, u.id, was_active_today=True)


def test_group_streak_grows_when_everyone_is_active(db, today):
    a, b = new_user(db, "a", {}), new_user(db, "b", {})
    g = new_group(db, [a, b], {"current_streak": 2, "longest_streak": 2,
                               "last_all_active_date": DAY1 - timedelta(days=1)})
    activate(db, a, b)
    gs = crud.recompute_group_streak(db, g.id)
    assert (gs.current_streak, gs.longest_streak) == (3, 3)


def test_one_missed_member_breaks_the_group_streak(db, today):
    a, b = new_user(db, "a", {}), new_user(db, "b", {})
    g = new_group(db, [a, b], {"current_streak": 10, "longest_streak": 10,
                               "last_all_active_date": DAY1 - timedelta(days=1)})
    activate(db, a)  # b did nothing today
    gs = crud.recompute_group_streak(db, g.id)
    assert (gs.current_streak, gs.longest_streak) == (0, 10)


def test_group_streak_survives_a_second_run_same_day(db, today):
    """Regression test for issue #2: this used to reset the streak to 1."""
    a = new_user(db, "a", {})
    g = new_group(db, [a], {"current_streak": 5, "longest_streak": 5,
                            "last_all_active_date": DAY1 - timedelta(days=1)})
    activate(db, a)
    crud.recompute_group_streak(db, g.id)
    gs = crud.recompute_group_streak(db, g.id)
    assert gs.current_streak == 6


def test_group_with_no_members_has_no_streak(db, today):
    a = new_user(db, "a", {})
    g = new_group(db, [a])
    db.query(models.GroupMembership).delete()
    db.commit()
    assert crud.recompute_group_streak(db, g.id).current_streak == 0
