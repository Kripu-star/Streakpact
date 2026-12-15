"""Tests for the outside-world wrappers, with the network replaced by canned responses."""

from datetime import datetime, timedelta, timezone
from unittest import mock

from app.services import groq_summary, leetcode, telegram_bot

# Captured at import time, before the autouse leetcode_handles_exist fixture swaps it out
# for signup tests. Its body still calls leetcode._post, which these tests mock.
real_validate_username = leetcode.validate_username


# ---------- LeetCode ----------

def test_validate_username_empty_buckets_means_user_not_found():
    # LeetCode returns HTTP 200 with an empty list for a nonexistent user, not a 404.
    fake = {"data": {"userProfileUserQuestionProgressV2": {"numAcceptedQuestions": []}}}
    with mock.patch.object(leetcode, "_post", return_value=fake):
        assert real_validate_username("ghost") is False


def test_validate_username_real_user():
    fake = {"data": {"userProfileUserQuestionProgressV2": {
        "numAcceptedQuestions": [{"difficulty": "EASY", "count": 0}]}}}
    with mock.patch.object(leetcode, "_post", return_value=fake):
        assert real_validate_username("asha") is True


def test_todays_activity_counts_unique_problems_solved_today_only():
    now = datetime.now(timezone.utc)
    ts = lambda dt: str(int(dt.timestamp()))
    submissions = [
        {"titleSlug": "two-sum", "timestamp": ts(now)},
        {"titleSlug": "two-sum", "timestamp": ts(now)},  # re-solved: still one problem
        {"titleSlug": "lru-cache", "timestamp": ts(now)},
        {"titleSlug": "old-one", "timestamp": ts(now - timedelta(days=2))},  # not today
    ]
    difficulty = {"two-sum": "Easy", "lru-cache": "Medium"}
    with mock.patch.object(leetcode, "get_recent_accepted_submissions", return_value=submissions), \
         mock.patch.object(leetcode, "_get_question_difficulty", side_effect=difficulty.get), \
         mock.patch.object(leetcode, "get_all_time_progress", return_value={"total": 120}):
        result = leetcode.get_todays_activity("asha")

    assert result == {"solved_today": 2, "easy": 1, "medium": 1, "hard": 0, "total_all_time": 120}


def test_unknown_difficulty_still_counts_as_solved():
    now = str(int(datetime.now(timezone.utc).timestamp()))
    with mock.patch.object(leetcode, "get_recent_accepted_submissions",
                           return_value=[{"titleSlug": "x", "timestamp": now}]), \
         mock.patch.object(leetcode, "_get_question_difficulty", return_value="Unknown"), \
         mock.patch.object(leetcode, "get_all_time_progress", return_value={"total": 1}):
        result = leetcode.get_todays_activity("asha")
    assert result["solved_today"] == 1
    assert result["easy"] + result["medium"] + result["hard"] == 0


def test_difficulty_failure_is_not_cached():
    """Regression test for issue #4."""
    with mock.patch.object(leetcode.time, "sleep"), \
         mock.patch.object(leetcode, "_post", side_effect=TimeoutError):
        assert leetcode._get_question_difficulty("two-sum") == "Unknown"
    assert "two-sum" not in leetcode._difficulty_cache


def test_difficulty_null_question_returns_unknown():
    with mock.patch.object(leetcode.time, "sleep"), \
         mock.patch.object(leetcode, "_post", return_value={"data": {"question": None}}):
        assert leetcode._get_question_difficulty("deleted-problem") == "Unknown"


def test_difficulty_success_is_cached():
    ok = {"data": {"question": {"difficulty": "Hard"}}}
    with mock.patch.object(leetcode.time, "sleep"), \
         mock.patch.object(leetcode, "_post", return_value=ok) as post:
        leetcode._get_question_difficulty("n-queens")
        leetcode._get_question_difficulty("n-queens")
    assert post.call_count == 1  # second lookup served from the cache


def test_all_time_progress_sums_buckets():
    fake = {"data": {"userProfileUserQuestionProgressV2": {"numAcceptedQuestions": [
        {"difficulty": "EASY", "count": 10}, {"difficulty": "MEDIUM", "count": 5},
        {"difficulty": "HARD", "count": 1}]}}}
    with mock.patch.object(leetcode, "_post", return_value=fake):
        assert leetcode.get_all_time_progress("asha") == {"easy": 10, "medium": 5, "hard": 1, "total": 16}


# ---------- Telegram ----------

def test_daily_digest_splits_active_and_quiet_members():
    text = telegram_bot.build_daily_digest("Grinders", [
        {"username": "asha", "solved_today": 2, "current_streak": 4},
        {"username": "ravi", "solved_today": 0, "current_streak": 0},
    ], group_streak=3)
    assert "Group streak: 3" in text
    solved, quiet = text.split("Gone quiet")
    assert "asha" in solved and "ravi" in quiet


def test_start_payload_finds_the_right_chat():
    updates = [
        {"message": {"text": "/start someone_else", "chat": {"id": 111}}},
        {"message": {"text": "/start user123", "chat": {"id": 222}}},
    ]
    with mock.patch.object(telegram_bot, "get_updates", return_value=updates):
        assert telegram_bot.find_chat_id_from_start_payload("user123") == "222"
        assert telegram_bot.find_chat_id_from_start_payload("nobody") is None


def test_detect_group_chats_only_shows_groups_the_requester_posted_in():
    updates = [
        {"message": {"chat": {"id": -1, "type": "group", "title": "Mine"}, "from": {"id": 42}}},
        {"message": {"chat": {"id": -2, "type": "group", "title": "Theirs"}, "from": {"id": 99}}},
        {"message": {"chat": {"id": 42, "type": "private"}, "from": {"id": 42}}},
    ]
    with mock.patch.object(telegram_bot, "get_updates", return_value=updates):
        assert telegram_bot.detect_group_chats("42") == [{"chat_id": "-1", "title": "Mine"}]


def test_send_message_without_bot_token_does_not_call_network():
    # TELEGRAM_BOT_TOKEN is empty in tests; the no_network fixture would raise if it tried.
    telegram_bot.send_message("123", "hello")


# ---------- Groq ----------

def test_weekly_summary_falls_back_without_api_key():
    history = [{"activity_date": "2026-03-09", "problems_solved": 3,
                "easy_count": 2, "medium_count": 1, "hard_count": 0}]
    assert "solved 3 problems" in groq_summary.generate_weekly_summary("asha", history)


def test_weekly_summary_prompt_includes_the_numbers():
    history = [{"activity_date": "d", "problems_solved": 2, "easy_count": 2,
                "medium_count": 0, "hard_count": 0}] * 3
    prompt = groq_summary._build_prompt("asha", history)
    assert "Active days this week: 3/7" in prompt
    assert "Easy=6, Medium=0, Hard=0" in prompt
