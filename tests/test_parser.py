from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import pytest

from bot.config import settings
from bot.parser import parse_natural_language_intent, clean_task_title


def test_clean_task_title():
    assert clean_task_title("Remind me tomorrow at 5 PM to call Rahul", ["tomorrow at 5 PM"]) == "Call Rahul"
    assert clean_task_title("Remind me in 2 hours to check the oven", ["in 2 hours"]) == "Check the oven"
    assert clean_task_title("Tomorrow at 3 PM remind me to send the invoice", ["Tomorrow at 3 PM"]) == "Send the invoice"
    assert clean_task_title("Remind me at 8 tonight to go to the gym", ["at 8 tonight"]) == "Go to the gym"


def test_parse_relative_time_in_hours():
    tz = settings.get_tz()
    before = datetime.now(tz)
    res = parse_natural_language_intent("Remind me in 2 hours to check the oven")

    assert res.intent == "create"
    assert "oven" in res.task_title.lower()
    assert res.target_datetime is not None
    diff_secs = (res.target_datetime - before).total_seconds()
    assert 7100 <= diff_secs <= 7300


def test_parse_relative_time_in_minutes():
    tz = settings.get_tz()
    before = datetime.now(tz)
    res = parse_natural_language_intent("Remind me in 30 mins to drink water")

    assert res.intent == "create"
    assert "water" in res.task_title.lower()
    assert res.target_datetime is not None
    diff_secs = (res.target_datetime - before).total_seconds()
    assert 1700 <= diff_secs <= 1900


def test_parse_tomorrow_at_time():
    tz = settings.get_tz()
    now = datetime.now(tz)
    res = parse_natural_language_intent("Remind me tomorrow at 5 PM to call Rahul")

    assert res.intent == "create"
    assert "rahul" in res.task_title.lower()
    assert res.target_datetime is not None
    target_local = res.target_datetime.astimezone(tz)
    expected_date = (now + timedelta(days=1)).date()
    assert target_local.date() == expected_date
    assert target_local.hour == 17
    assert target_local.minute == 0


def test_parse_tonight_at_time():
    tz = settings.get_tz()
    now = datetime.now(tz)
    res = parse_natural_language_intent("Remind me at 8 tonight to go to the gym")

    assert res.intent == "create"
    assert "gym" in res.task_title.lower()
    assert res.target_datetime is not None
    target_local = res.target_datetime.astimezone(tz)
    assert target_local.date() == now.date()
    assert target_local.hour == 20
    assert target_local.minute == 0


def test_parse_list_tasks_intent():
    res = parse_natural_language_intent("Show my tasks for tomorrow")
    assert res.intent == "list"
    assert res.target_date_filter is not None

    res2 = parse_natural_language_intent("What do I have today?")
    assert res2.intent == "list"
    assert res2.target_date_filter is not None

    res3 = parse_natural_language_intent("/tasks")
    assert res3.intent == "list"

    res4 = parse_natural_language_intent("Show pending tasks")
    assert res4.intent == "list"


def test_parse_cancel_intent_with_time_and_title():
    res = parse_natural_language_intent("Cancel task #42")
    assert res.intent == "cancel"
    assert res.task_id == 42

    res2 = parse_natural_language_intent("Delete the grocery reminder")
    assert res2.intent == "cancel"
    assert "grocery" in res2.task_title.lower()

    # Disambiguation with time filter: "Cancel the 4 PM Rahul task"
    res3 = parse_natural_language_intent("Cancel the 4 PM Rahul task")
    assert res3.intent == "cancel"
    assert "rahul" in res3.task_title.lower()
    assert res3.time_filter_str is not None
    assert "4 PM" in res3.time_filter_str


def test_parse_reschedule_intent():
    res = parse_natural_language_intent("Move task #5 to tomorrow at 6 PM")
    assert res.intent == "reschedule"
    assert res.task_id == 5
    assert res.reschedule_new_time is not None
    tz = settings.get_tz()
    target_local = res.reschedule_new_time.astimezone(tz)
    assert target_local.hour == 18


def test_parse_batch_multiline_tasks():
    batch_text = """Tomorrow:
9 AM call Rahul
11 AM submit report
2 PM dentist
6 PM buy groceries"""

    res = parse_natural_language_intent(batch_text)
    assert res.intent == "batch_create"
    assert len(res.batch_tasks) == 4
    assert "rahul" in res.batch_tasks[0].task_title.lower()
    assert "report" in res.batch_tasks[1].task_title.lower()
    assert "dentist" in res.batch_tasks[2].task_title.lower()
    assert "groceries" in res.batch_tasks[3].task_title.lower()


def test_parse_unknown_intent():
    res = parse_natural_language_intent("Random non-temporal phrase abc xyz")
    assert res.intent == "unknown"
    assert res.error_message is not None
