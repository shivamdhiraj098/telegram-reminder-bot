import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock
import pytest
import pytest_asyncio
from aiogram.exceptions import TelegramNetworkError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from bot.config import settings
from bot.database import (
    Base,
    Task,
    atomic_claim_task_for_reminder,
    create_task,
    get_pending_tasks_for_user,
    get_task_by_id,
    mark_task_done,
    normalize_to_utc,
)
from bot.parser import parse_natural_language_intent
from bot.reminder_engine import (
    check_and_send_due_reminders,
    generate_reminder_text,
)


@pytest_asyncio.fixture
async def test_session():
    """In-memory SQLite database session fixture."""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_maker = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    async with session_maker() as session:
        yield session

    await engine.dispose()


@pytest.mark.asyncio
async def test_missed_reminders_and_sleep_recovery(test_session: AsyncSession):
    """Scenario: Task scheduled for 5:00 PM.
    Scheduler did not execute between 4:50 and 5:10 due to sleep/downtime.
    Wakes up at 5:12 PM. Must immediately catch up, inform user, and not skip silently.
    """
    mock_bot = MagicMock()
    mock_bot.send_message = AsyncMock()

    tz = settings.get_tz()
    # Baseline: 5:00 PM today
    now_local = datetime.now(tz)
    sched_local = now_local.replace(hour=17, minute=0, second=0, microsecond=0)
    sched_utc = normalize_to_utc(sched_local)
    start_utc = sched_utc - timedelta(minutes=15)  # 4:45 PM

    task = await create_task(
        telegram_user_id=1111,
        title="Submit Tax Report",
        scheduled_at=sched_utc,
        reminder_start_at=start_utc,
        repeat_interval_seconds=300,
        session=test_session,
    )

    # Simulate last reminder sent was at 4:50 PM (22 minutes ago relative to 5:12)
    last_sent_utc = sched_utc - timedelta(minutes=10)  # 4:50 PM
    task.last_reminder_sent_at = last_sent_utc
    task.reminder_count = 2
    await test_session.commit()

    # Now simulate the server waking up at 5:12 PM
    wake_time_utc = sched_utc + timedelta(minutes=12)

    # Test text generation
    text = generate_reminder_text(task, wake_time_utc, was_delayed=True)
    assert "12 mins overdue" in text
    assert "delayed" in text.lower()

    # Verify atomic claim succeeds for the overdue task
    claimed = await atomic_claim_task_for_reminder(
        task.id,
        now_utc=wake_time_utc,
        repeat_interval_seconds=300,
        session=test_session,
    )
    assert claimed is not None
    assert claimed.reminder_count == 3
    assert claimed.last_reminder_sent_at == wake_time_utc


@pytest.mark.asyncio
async def test_duplicate_reminders_atomic_race_condition(test_session: AsyncSession):
    """Verify that two concurrent worker instances cannot both claim the same reminder."""
    user_id = 2222
    now_utc = datetime.now(timezone.utc)

    task = await create_task(
        telegram_user_id=user_id,
        title="Call Rahul",
        scheduled_at=now_utc + timedelta(minutes=5),
        reminder_start_at=now_utc - timedelta(minutes=10),
        repeat_interval_seconds=300,
        session=test_session,
    )

    # Worker 1 attempts to claim
    worker_1_claimed = await atomic_claim_task_for_reminder(
        task.id,
        now_utc=now_utc,
        repeat_interval_seconds=300,
        session=test_session,
    )
    assert worker_1_claimed is not None
    assert worker_1_claimed.reminder_count == 1

    # Worker 2 attempts to claim at the exact same moment
    worker_2_claimed = await atomic_claim_task_for_reminder(
        task.id,
        now_utc=now_utc + timedelta(seconds=1),  # 1 sec later
        repeat_interval_seconds=300,
        session=test_session,
    )
    # Worker 2 MUST BE REJECTED (returns None) -> Zero Duplicate Reminders!
    assert worker_2_claimed is None


@pytest.mark.asyncio
async def test_done_button_race_condition(test_session: AsyncSession):
    """Verify that if user presses DONE, any pending or in-flight reminder claim fails."""
    user_id = 3333
    now_utc = datetime.now(timezone.utc)

    task = await create_task(
        telegram_user_id=user_id,
        title="Go to Gym",
        scheduled_at=now_utc + timedelta(minutes=5),
        reminder_start_at=now_utc - timedelta(minutes=10),
        repeat_interval_seconds=300,
        session=test_session,
    )

    # User clicks [✅ DONE]
    await mark_task_done(task.id, telegram_user_id=user_id, session=test_session)

    # Scheduler tries to claim it
    claimed = await atomic_claim_task_for_reminder(
        task.id,
        now_utc=now_utc,
        repeat_interval_seconds=300,
        session=test_session,
    )
    assert claimed is None  # Cannot claim a completed task!


@pytest.mark.asyncio
async def test_telegram_api_failure_releases_claim_for_retry(test_session: AsyncSession):
    """If Telegram API fails (e.g. network timeout), claim is released and retries on next tick."""
    mock_bot = MagicMock()
    mock_bot.send_message = AsyncMock(side_effect=TelegramNetworkError(method=MagicMock(), message="Connection timed out"))

    user_id = 4444
    now_utc = datetime.now(timezone.utc)

    task = await create_task(
        telegram_user_id=user_id,
        title="Dentist",
        scheduled_at=now_utc + timedelta(minutes=5),
        reminder_start_at=now_utc - timedelta(minutes=10),
        repeat_interval_seconds=300,
        session=test_session,
    )

    # First attempt: Telegram API fails
    sent_count = await check_and_send_due_reminders(mock_bot, session=test_session)
    assert sent_count == 0

    # Verify claim was rolled back so task can retry
    task_after = await get_task_by_id(task.id, session=test_session)
    assert task_after.last_reminder_sent_at is None
    assert task_after.reminder_count == 0

    # Second attempt: Telegram API recovers
    mock_bot.send_message = AsyncMock()  # Now succeeds
    sent_count_2 = await check_and_send_due_reminders(mock_bot, session=test_session)
    assert sent_count_2 == 1

    task_recovered = await get_task_by_id(task.id, session=test_session)
    assert task_recovered.reminder_count == 1
    assert task_recovered.last_reminder_sent_at is not None


@pytest.mark.asyncio
async def test_ten_plus_simultaneous_tasks_isolation(test_session: AsyncSession):
    """Verify that 10+ simultaneous pending tasks are tracked and isolated completely."""
    user_id = 5555
    now_utc = datetime.now(timezone.utc)

    tasks = []
    for i in range(12):
        t = await create_task(
            telegram_user_id=user_id,
            title=f"Task Number {i + 1}",
            scheduled_at=now_utc + timedelta(minutes=10 + i * 5),
            reminder_start_at=now_utc - timedelta(minutes=5),
            repeat_interval_seconds=300,
            session=test_session,
        )
        tasks.append(t)

    # All 12 pending
    pending = await get_pending_tasks_for_user(user_id, session=test_session)
    assert len(pending) == 12

    # Mark Tasks 0, 3, 7 as DONE
    await mark_task_done(tasks[0].id, telegram_user_id=user_id, session=test_session)
    await mark_task_done(tasks[3].id, telegram_user_id=user_id, session=test_session)
    await mark_task_done(tasks[7].id, telegram_user_id=user_id, session=test_session)

    # Verify remaining 9 are untouched
    remaining = await get_pending_tasks_for_user(user_id, session=test_session)
    assert len(remaining) == 9
    rem_ids = {t.id for t in remaining}
    assert tasks[0].id not in rem_ids
    assert tasks[3].id not in rem_ids
    assert tasks[7].id not in rem_ids
    assert tasks[1].id in rem_ids


def test_user_natural_language_seven_examples():
    """Verify all 7 specific test cases required by user."""
    # 1. Tomorrow at 5 PM
    p1 = parse_natural_language_intent("Remind me tomorrow at 5 PM to call Rahul")
    assert p1.intent == "create"
    assert "rahul" in p1.task_title.lower()
    assert p1.target_datetime.hour == 17

    # 2. At 8 tonight
    p2 = parse_natural_language_intent("remind me at 8 tonight to go to the gym")
    assert p2.intent == "create"
    assert "gym" in p2.task_title.lower()
    assert p2.target_datetime.hour == 20

    # 3. In 2 hours
    p3 = parse_natural_language_intent("remind me in 2 hours to check the oven")
    assert p3.intent == "create"
    assert "oven" in p3.task_title.lower()

    # 4. Tomorrow at 3 PM
    p4 = parse_natural_language_intent("tomorrow at 3 PM remind me to send the invoice")
    assert p4.intent == "create"
    assert "invoice" in p4.task_title.lower()
    assert p4.target_datetime.hour == 15

    # 5. Friday at 7:30 PM
    p5 = parse_natural_language_intent("Friday at 7:30 PM remind me to call Mom")
    assert p5.intent == "create"
    assert "mom" in p5.task_title.lower()
    assert p5.target_datetime.hour == 19
    assert p5.target_datetime.minute == 30

    # 6. In 45 minutes
    p6 = parse_natural_language_intent("remind me in 45 minutes to check the washing machine")
    assert p6.intent == "create"
    assert "washing machine" in p6.task_title.lower()

    # 7. Batch multi-line
    p7 = parse_natural_language_intent(
        "Tomorrow:\n9 AM call Rahul\n11 AM submit report\n2 PM dentist\n6 PM groceries"
    )
    assert p7.intent == "batch_create"
    assert len(p7.batch_tasks) == 4
