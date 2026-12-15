from unittest import mock

import pytest

from app import models, scheduler
from app.services import leetcode, telegram_bot, groq_summary

ACTIVE = {"solved_today": 2, "easy": 1, "medium": 1, "hard": 0, "total_all_time": 50}


@pytest.fixture
def users(db):
    rows = [
        models.User(username=n, hashed_password="x", leetcode_username=n, telegram_chat_id=str(i))
        for i, n in enumerate(["broken", "blocked", "fine"])
    ]
    db.add_all(rows)
    db.flush()
    db.add_all([models.Streak(user_id=u.id, current_streak=0, longest_streak=0) for u in rows])
    db.commit()
    return rows


def run_daily(SessionTest, activity, send=None):
    with mock.patch.object(scheduler, "SessionLocal", SessionTest), \
         mock.patch.object(leetcode, "get_todays_activity", side_effect=activity), \
         mock.patch.object(telegram_bot, "send_message", side_effect=send) as sent:
        scheduler.run_daily_pull()
    return sent


def test_daily_pull_saves_activity_and_streak(SessionTest, db, users):
    run_daily(SessionTest, lambda name: ACTIVE)
    db.expire_all()
    fine = db.query(models.User).filter_by(username="fine").one()
    assert fine.submissions[0].problems_solved == 2
    assert fine.streak.current_streak == 1


def test_one_failing_user_does_not_stop_the_rest(SessionTest, db, users):
    """Regression test for issue #3."""

    def activity(name):
        if name == "broken":
            raise RuntimeError("LeetCode 500")
        return ACTIVE

    def send(chat_id, text):
        if chat_id == "1":  # 'blocked' has blocked the bot
            raise RuntimeError("Telegram 403")

    run_daily(SessionTest, activity, send)
    db.expire_all()
    saved = {s.user.username for s in db.query(models.DailySubmission).all()}
    assert saved == {"blocked", "fine"}  # 'broken' skipped, but everyone after it processed


def test_group_digest_is_posted_to_linked_group_chat(SessionTest, db, users):
    group = models.Group(name="Grinders", creator_id=users[2].id, telegram_chat_id="-100")
    db.add(group)
    db.flush()
    db.add(models.GroupMembership(user_id=users[2].id, group_id=group.id))
    db.add(models.GroupStreak(group_id=group.id, current_streak=0, longest_streak=0))
    db.commit()

    sent = run_daily(SessionTest, lambda name: ACTIVE)
    group_msgs = [c.args[1] for c in sent.call_args_list if c.args[0] == "-100"]
    assert len(group_msgs) == 1
    assert "Grinders" in group_msgs[0]
    assert "fine" in group_msgs[0]


def test_weekly_summary_failure_for_one_user_does_not_stop_others(SessionTest, db, users):
    # Give everyone some history so nobody is skipped as "no activity".
    with mock.patch.object(scheduler, "SessionLocal", SessionTest), \
         mock.patch.object(leetcode, "get_todays_activity", return_value=ACTIVE), \
         mock.patch.object(telegram_bot, "send_message"):
        scheduler.run_daily_pull()

    def summary(username, history):
        if username == "broken":
            raise RuntimeError("Groq timeout")
        return f"{username} did fine"

    with mock.patch.object(scheduler, "SessionLocal", SessionTest), \
         mock.patch.object(groq_summary, "generate_weekly_summary", side_effect=summary), \
         mock.patch.object(telegram_bot, "send_message") as sent:
        scheduler.run_weekly_summary()

    texts = " ".join(c.args[1] for c in sent.call_args_list)
    assert "blocked did fine" in texts and "fine did fine" in texts
