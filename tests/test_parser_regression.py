from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import pytest

from bot.config import settings
from bot.database import normalize_to_utc
from bot.parser import parse_deterministic_datetime, parse_natural_language_intent


@pytest.fixture
def base_time():
    """Fixed reference time: Friday, September 4, 2026 at 09:15:00 IST."""
    tz = ZoneInfo("Asia/Kolkata")
    return datetime(2026, 9, 4, 9, 15, 0, tzinfo=tz)


@pytest.fixture(autouse=True)
def mock_clock(base_time, monkeypatch):
    monkeypatch.setattr("bot.parser._get_now", lambda tz=None: base_time)


def test_today_at_variations(base_time):
    tz = base_time.tzinfo
    phrases = [
        ("Remind me today at 4 PM to call Rahul", 16, 0, "Call Rahul"),
        ("Remind me today at 7:30 PM to send the invoice", 19, 30, "Send the invoice"),
        ("Remind me today 4 PM to call Rahul", 16, 0, "Call Rahul"),
        ("Remind me today at 4:00 PM to call Rahul", 16, 0, "Call Rahul"),
        ("Remind me today at 4pm to call Rahul", 16, 0, "Call Rahul"),
        ("Remind me at 4 PM today to call Rahul", 16, 0, "Call Rahul"),
        ("Remind me today at 6 PM to buy groceries", 18, 0, "Buy groceries"),
    ]
    for text, exp_hour, exp_min, exp_title in phrases:
        res = parse_deterministic_datetime(text, base_time, tz)
        assert res is not None, f"Failed to parse: {text}"
        dt, _ = res
        assert dt.date() == base_time.date(), f"Expected today's date for: {text}"
        assert dt.hour == exp_hour, f"Wrong hour for: {text}"
        assert dt.minute == exp_min, f"Wrong minute for: {text}"
        assert dt.tzinfo == tz

        full_parsed = parse_natural_language_intent(text)
        assert full_parsed.intent == "create"
        assert full_parsed.task_title == exp_title
        assert full_parsed.target_datetime == dt


def test_tomorrow_at_variations(base_time):
    tz = base_time.tzinfo
    tomorrow_date = base_time.date() + timedelta(days=1)
    phrases = [
        ("Remind me tomorrow at 9 AM to go to the gym", 9, 0, "Go to the gym"),
        ("Remind me tomorrow 9 AM to go to the gym", 9, 0, "Go to the gym"),
        ("Remind me tomorrow at 9am to go to the gym", 9, 0, "Go to the gym"),
        ("Remind me tomorrow at 9:00 AM to go to the gym", 9, 0, "Go to the gym"),
        ("Remind me at 9 AM tomorrow to go to the gym", 9, 0, "Go to the gym"),
        ("tomorrow at 3 PM remind me to send the invoice", 15, 0, "Send the invoice"),
    ]
    for text, exp_hour, exp_min, exp_title in phrases:
        res = parse_deterministic_datetime(text, base_time, tz)
        assert res is not None, f"Failed to parse: {text}"
        dt, _ = res
        assert dt.date() == tomorrow_date, f"Expected tomorrow's date for: {text}"
        assert dt.hour == exp_hour, f"Wrong hour for: {text}"
        assert dt.minute == exp_min, f"Wrong minute for: {text}"
        assert dt.tzinfo == tz

        full_parsed = parse_natural_language_intent(text)
        assert full_parsed.intent == "create"
        assert full_parsed.task_title == exp_title
        assert full_parsed.target_datetime == dt


def test_absolute_date_variations(base_time):
    tz = base_time.tzinfo
    phrases = [
        ("Remind me on September 10 at 3 PM to submit the report", 9, 10, 15, 0, "Submit the report"),
        ("Remind me September 10 at 3 PM to submit the report", 9, 10, 15, 0, "Submit the report"),
        ("Remind me 10 September at 3 PM to submit the report", 9, 10, 15, 0, "Submit the report"),
        ("Remind me on 10th September at 3:30 PM to submit report", 9, 10, 15, 30, "Submit report"),
        ("15 October at 4 PM doctor appointment", 10, 15, 16, 0, "Doctor appointment"),
    ]
    for text, exp_month, exp_day, exp_hour, exp_min, exp_title in phrases:
        res = parse_deterministic_datetime(text, base_time, tz)
        assert res is not None, f"Failed to parse: {text}"
        dt, _ = res
        assert dt.month == exp_month, f"Wrong month for: {text}"
        assert dt.day == exp_day, f"Wrong day for: {text}"
        assert dt.hour == exp_hour, f"Wrong hour for: {text}"
        assert dt.minute == exp_min, f"Wrong minute for: {text}"
        assert dt.tzinfo == tz

        full_parsed = parse_natural_language_intent(text)
        assert full_parsed.intent == "create"
        assert full_parsed.task_title == exp_title
        assert full_parsed.target_datetime == dt


def test_relative_time_variations(base_time):
    tz = base_time.tzinfo
    phrases = [
        ("Remind me in 2 hours to drink water", timedelta(hours=2), "Drink water"),
        ("remind me in 45 minutes to check washing machine", timedelta(minutes=45), "Check washing machine"),
        ("remind me in 1 hour to stretch", timedelta(hours=1), "Stretch"),
        ("remind me in half an hour to take a break", timedelta(minutes=30), "Take a break"),
    ]
    for text, delta, exp_title in phrases:
        res = parse_deterministic_datetime(text, base_time, tz)
        assert res is not None, f"Failed to parse: {text}"
        dt, _ = res
        assert dt == base_time + delta, f"Expected {base_time + delta} for: {text}"
        assert dt.tzinfo == tz

        full_parsed = parse_natural_language_intent(text)
        assert full_parsed.intent == "create"
        assert full_parsed.task_title == exp_title
        assert full_parsed.target_datetime == dt


def test_test_mode_isolation_cannot_leak_into_production(base_time):
    """Ensure that TEST_MODE=True only affects simulation / test commands and never production parsing."""
    settings.TEST_MODE = True
    try:
        parsed = parse_natural_language_intent("Remind me today at 4 PM to call Rahul")
        assert parsed.intent == "create"
        assert parsed.target_datetime.hour == 16
        assert parsed.target_datetime.minute == 0
        # Target datetime is NEVER 1 minute from now or corrupted by TEST_MODE
        assert parsed.target_datetime.date() == base_time.date()
    finally:
        settings.TEST_MODE = False


def test_asia_kolkata_timezone_consistency():
    tz = ZoneInfo("Asia/Kolkata")
    now_ist = datetime.now(tz)
    parsed = parse_natural_language_intent("Remind me today at 4 PM to call Rahul")
    assert parsed.intent == "create"
    assert str(parsed.target_datetime.tzinfo) == "Asia/Kolkata"

    # Verify UTC conversion matches IST +05:30 offset
    utc_dt = normalize_to_utc(parsed.target_datetime)
    assert utc_dt.tzinfo == timezone.utc
    time_diff = parsed.target_datetime.replace(tzinfo=None) - utc_dt.replace(tzinfo=None)
    assert time_diff.total_seconds() == 5.5 * 3600  # Exactly 5 hours 30 mins
