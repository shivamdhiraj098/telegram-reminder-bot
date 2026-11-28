from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch
from zoneinfo import ZoneInfo
import pytest
import pytest_asyncio
from aiogram.types import Message, User
from sqlalchemy import inspect, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from bot.config import settings
from bot.database import Base, Task, _ensure_language_column, create_task
from bot.parser import (
    detect_language,
    parse_deterministic_datetime,
    parse_natural_language_intent,
    parse_natural_language_intent_async,
)
from bot.reminder_engine import generate_reminder_text
from bot.telegram_handlers import handle_text_message


@pytest.fixture
def base_time():
    """Fixed reference time: Friday, November 28, 2026 at 10:00:00 IST."""
    tz = ZoneInfo("Asia/Kolkata")
    return datetime(2026, 11, 28, 10, 0, 0, tzinfo=tz)


@pytest.fixture(autouse=True)
def mock_clock(base_time, monkeypatch):
    monkeypatch.setattr("bot.parser._get_now", lambda tz=None: base_time)


def test_detect_language_distinguishes_english_and_hinglish():
    # Pure English phrases (including tricky words like "me", "PE class", "do") must remain "en"
    assert detect_language("Remind me today at 4 PM to call Rahul") == "en"
    assert detect_language("Remind me tomorrow at 5 PM to attend PE class") == "en"
    assert detect_language("What do I have today?") == "en"
    assert detect_language("Cancel the 4 PM Rahul task") == "en"

    # Hinglish phrases
    assert detect_language("Kal subah 9 baje gym jaana yaad dila dena") == "hinglish"
    assert detect_language("2 ghante baad timer set kar do") == "hinglish"
    assert detect_language("15 min me paani peena remind kar dena") == "hinglish"
    assert detect_language("Aaj shaam 5 baje Rahul ko call karna") == "hinglish"

    # Devanagari Hindi phrases
    assert detect_language("कल सुबह 9 बजे जिम जाना याद दिला देना") == "hinglish"
    assert detect_language("2 घंटे बाद पानी पीने का रिमाइंडर लगा दो") == "hinglish"


def test_hinglish_relative_times(base_time):
    cases = [
        ("2 ghante baad paani peene ka timer set kar do", timedelta(hours=2), "Paani peene"),
        ("15 min me chai peena yaad dila dena", timedelta(minutes=15), "Chai peena"),
        ("aadhe ghante mein meeting join karna yaad dilana", timedelta(minutes=30), "Meeting join karna"),
        ("ek ghante baad call Rahul remind kar dena", timedelta(hours=1), "Call Rahul"),
        ("dedh ghante baad lunch karna yaad dila dena", timedelta(minutes=90), "Lunch karna"),
        ("do ghante baad dawai lena yaad dila do", timedelta(hours=2), "Dawai lena"),
    ]
    for msg, delta, expected_title_part in cases:
        parsed = parse_natural_language_intent(msg)
        assert parsed.intent == "create", f"Failed intent for: {msg}"
        assert parsed.language == "hinglish", f"Wrong language for: {msg}"
        assert parsed.target_datetime == base_time + delta, f"Wrong time for: {msg}"
        assert expected_title_part.lower() in parsed.task_title.lower(), f"Got title '{parsed.task_title}' for: {msg}"


def test_hindi_devanagari_parsing(base_time):
    # Relative time in Devanagari
    p1 = parse_natural_language_intent("2 घंटे बाद पानी पीने का रिमाइंडर लगा दो")
    assert p1.intent == "create"
    assert p1.language == "hinglish"
    assert p1.target_datetime == base_time + timedelta(hours=2)
    assert "पानी" in p1.task_title

    p2 = parse_natural_language_intent("आधे घंटे में दवाई लेना याद दिला देना")
    assert p2.intent == "create"
    assert p2.language == "hinglish"
    assert p2.target_datetime == base_time + timedelta(minutes=30)
    assert "दवाई" in p2.task_title

    # Tomorrow morning in Devanagari
    p3 = parse_natural_language_intent("कल सुबह 9 बजे जिम जाना याद दिला देना")
    assert p3.intent == "create"
    assert p3.language == "hinglish"
    assert p3.target_datetime.date() == base_time.date() + timedelta(days=1)
    assert p3.target_datetime.hour == 9
    assert p3.target_datetime.minute == 0
    assert "जिम जाना" in p3.task_title

    # Devanagari digits
    p4 = parse_natural_language_intent("आज शाम ५ बजे चाय पीना याद दिला दो")
    assert p4.intent == "create"
    assert p4.target_datetime.date() == base_time.date()
    assert p4.target_datetime.hour == 17


def test_hinglish_days_and_time_of_day(base_time):
    # Morning should stay AM even for 1-6 (e.g. "kal subah 5 baje" -> 05:00)
    p_morn = parse_natural_language_intent("Kal subah 5 baje jogging jaana yaad dila dena")
    assert p_morn.intent == "create"
    assert p_morn.target_datetime.date() == base_time.date() + timedelta(days=1)
    assert p_morn.target_datetime.hour == 5

    # Evening should resolve to PM
    p_eve = parse_natural_language_intent("Aaj shaam 6 baje sabzi laana yaad dilana")
    assert p_eve.intent == "create"
    assert p_eve.target_datetime.date() == base_time.date()
    assert p_eve.target_datetime.hour == 18

    # Parso (+2 days)
    p_parso = parse_natural_language_intent("Parso dopahar 2 baje dentist ke paas jaana hai yaad dila dena")
    assert p_parso.intent == "create"
    assert p_parso.target_datetime.date() == base_time.date() + timedelta(days=2)
    assert p_parso.target_datetime.hour == 14

    # Hindi clock fractions: sadhe, sava, paune, dhai
    p_sadhe = parse_natural_language_intent("Aaj shaam sadhe 5 baje chai peena yaad dila dena")
    assert p_sadhe.intent == "create"
    assert p_sadhe.target_datetime.hour == 17
    assert p_sadhe.target_datetime.minute == 30

    p_paune = parse_natural_language_intent("Kal subah paune 8 baje office nikalna yaad dila dena")
    assert p_paune.intent == "create"
    assert p_paune.target_datetime.hour == 7
    assert p_paune.target_datetime.minute == 45

    # Hinglish weekday (base_time is Saturday Nov 28, 2026 -> Somvar is Monday Nov 30)
    p_wd = parse_natural_language_intent("Somvar subah 10 baje meeting attend karna yaad dila dena")
    assert p_wd.intent == "create"
    assert p_wd.target_datetime.weekday() == 0
    assert p_wd.target_datetime.hour == 10


def test_hinglish_list_cancel_reschedule_and_batch():
    p_list = parse_natural_language_intent("Aaj ke tasks dikhao")
    assert p_list.intent == "list"
    assert p_list.language == "hinglish"
    assert p_list.target_date_filter is not None

    p_cancel = parse_natural_language_intent("Task #5 cancel kar do")
    assert p_cancel.intent == "cancel"
    assert p_cancel.task_id == 5
    assert p_cancel.language == "hinglish"

    p_resched = parse_natural_language_intent("Move task #5 ko kal 6 baje")
    assert p_resched.intent == "reschedule"
    assert p_resched.task_id == 5
    assert p_resched.reschedule_new_time.hour == 18
    assert p_resched.language == "hinglish"

    p_batch = parse_natural_language_intent("Kal:\n9 baje call Rahul\n11 baje invoice bhejna")
    assert p_batch.intent == "batch_create"
    assert p_batch.language == "hinglish"
    assert len(p_batch.batch_tasks) == 2


@pytest.mark.asyncio
async def test_gemini_fallback_for_hinglish_and_hindi():
    mock_gemini_json = """{
        "intent": "create",
        "language": "hinglish",
        "tasks": [
            {"task_title": "Doodh laana", "target_datetime": "2026-11-28T18:30:00+05:30"}
        ]
    }"""
    mock_response = MagicMock()
    mock_response.text = mock_gemini_json
    mock_client = MagicMock()
    mock_client.models.generate_content.return_value = mock_response

    settings.GEMINI_API_KEY = "test_key"
    try:
        with patch("google.genai.Client", return_value=mock_client):
            res = await parse_natural_language_intent_async(
                "Yaar jab main shaam ko ghar niklu tab doodh laane ki yaad dila dena"
            )
            assert res.intent == "create"
            assert res.language == "hinglish"
            assert res.task_title == "Doodh laana"
            assert res.target_datetime.hour == 18
            assert res.target_datetime.minute == 30
    finally:
        settings.GEMINI_API_KEY = None


@pytest_asyncio.fixture
async def db_session():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_maker = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    async with session_maker() as session:
        yield session
    await engine.dispose()


@pytest.mark.asyncio
async def test_hinglish_handler_responds_timer_set_in_hinglish_only(db_session: AsyncSession):
    """When user speaks in Hinglish/Hindi, bot must reply with Timer Set in Hinglish."""
    mock_user = User(id=8420898058, is_bot=False, first_name="Shivam")

    async def fake_create_task(**kwargs):
        kwargs["session"] = db_session
        return await create_task(**kwargs)

    with patch("bot.telegram_handlers.create_task", side_effect=fake_create_task):
        # 1. Hinglish message -> Hinglish response
        msg_hi = MagicMock(spec=Message)
        msg_hi.from_user = mock_user
        msg_hi.text = "2 ghante baad paani peene ka timer set kar do"
        msg_hi.answer = AsyncMock()

        await handle_text_message(msg_hi)
        assert msg_hi.answer.call_count == 1
        reply_hi = msg_hi.answer.call_args[0][0]
        assert "Timer Set Ho Gaya" in reply_hi
        assert "Pehla Alert" in reply_hi
        assert "Reminder Set!" not in reply_hi

        # 2. Hindi Devanagari message -> Hinglish response
        msg_dev = MagicMock(spec=Message)
        msg_dev.from_user = mock_user
        msg_dev.text = "कल सुबह 9 बजे जिम जाना याद दिला देना"
        msg_dev.answer = AsyncMock()

        await handle_text_message(msg_dev)
        reply_dev = msg_dev.answer.call_args[0][0]
        assert "Timer Set Ho Gaya" in reply_dev

        # 3. English message -> English response
        msg_en = MagicMock(spec=Message)
        msg_en.from_user = mock_user
        msg_en.text = "Remind me in 2 hours to check the oven"
        msg_en.answer = AsyncMock()

        await handle_text_message(msg_en)
        reply_en = msg_en.answer.call_args[0][0]
        assert "Reminder Set!" in reply_en
        assert "Timer Set Ho Gaya" not in reply_en


def test_reminder_engine_hinglish_notifications():
    now_utc = datetime.now(timezone.utc)
    task_hi = Task(
        id=10,
        title="Paani peena",
        scheduled_at=now_utc + timedelta(minutes=15),
        reminder_count=0,
        language="hinglish",
    )
    txt_upcoming = generate_reminder_text(task_hi, now_utc)
    assert "Aane Wala Task" in txt_upcoming
    assert "Paani peena" in txt_upcoming

    task_hi_now = Task(
        id=11,
        title="Paani peena",
        scheduled_at=now_utc,
        reminder_count=2,
        language="hinglish",
    )
    txt_now = generate_reminder_text(task_hi_now, now_utc)
    assert "Task Ka Time Ho Gaya" in txt_now


@pytest.mark.asyncio
async def test_language_column_migration_on_legacy_table():
    """Verify _ensure_language_column safely adds language to an existing tasks table."""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "CREATE TABLE tasks ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, "
                "telegram_user_id BIGINT NOT NULL, "
                "title TEXT NOT NULL, "
                "scheduled_at DATETIME NOT NULL, "
                "reminder_start_at DATETIME NOT NULL, "
                "repeat_interval_seconds INTEGER NOT NULL DEFAULT 300, "
                "status VARCHAR(32) NOT NULL DEFAULT 'pending', "
                "created_at DATETIME NOT NULL)"
            )
        )
        await conn.run_sync(_ensure_language_column)
        cols = await conn.run_sync(lambda c: {col["name"] for col in inspect(c).get_columns("tasks")})
        assert "language" in cols
    await engine.dispose()
