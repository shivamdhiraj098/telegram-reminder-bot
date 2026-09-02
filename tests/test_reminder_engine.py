from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock
import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from bot.config import settings
from bot.database import (
    Base,
    Task,
    create_task,
    get_task_by_id,
    mark_task_done,
)
from bot.reminder_engine import (
    check_and_send_due_reminders,
    generate_reminder_text,
)


@pytest_asyncio.fixture
async def test_session():
    """In-memory SQLite database session fixture for testing."""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_maker = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    async with session_maker() as session:
        yield session

    await engine.dispose()


def test_generate_reminder_text_stages():
    now_utc = datetime.now(timezone.utc)

    # 1. 15 minutes before
    task_upcoming = Task(
        id=1,
        title="Call Rahul",
        scheduled_at=now_utc + timedelta(minutes=15),
        reminder_count=0,
    )
    text_15m = generate_reminder_text(task_upcoming, now_utc)
    assert "Upcoming task" in text_15m
    assert "Call Rahul" in text_15m

    # 2. 5 minutes before
    task_5m = Task(
        id=2,
        title="Send Invoice",
        scheduled_at=now_utc + timedelta(minutes=5),
        reminder_count=1,
    )
    text_5m = generate_reminder_text(task_5m, now_utc)
    assert "Reminder" in text_5m
    assert "5 minutes remaining" in text_5m

    # 3. Exact task time
    task_now = Task(
        id=3,
        title="Gym Session",
        scheduled_at=now_utc,
        reminder_count=3,
    )
    text_now = generate_reminder_text(task_now, now_utc)
    assert "Task time" in text_now
    assert "It is time to do this task" in text_now

    # 4. Overdue (5 minutes past)
    task_overdue = Task(
        id=4,
        title="Check Oven",
        scheduled_at=now_utc - timedelta(minutes=5),
        reminder_count=4,
    )
    text_overdue = generate_reminder_text(task_overdue, now_utc)
    assert "Task still pending" in text_overdue
    assert "5 mins overdue" in text_overdue


@pytest.mark.asyncio
async def test_check_and_send_due_reminders_lifecycle(test_session: AsyncSession):
    mock_bot = MagicMock()
    mock_bot.send_message = AsyncMock()

    now_utc = datetime.now(timezone.utc)

    # 1. Create a task whose reminder start is in the PAST (so it's due now)
    task = await create_task(
        telegram_user_id=123456,
        title="Important Meeting",
        scheduled_at=now_utc + timedelta(minutes=15),
        reminder_start_at=now_utc - timedelta(minutes=1),
        repeat_interval_seconds=300,
        session=test_session,
    )

    # First cycle: should send reminder #1
    sent_count = await check_and_send_due_reminders(mock_bot, session=test_session)
    assert sent_count == 1
    assert mock_bot.send_message.call_count == 1

    # Check that task in DB was updated
    updated = await get_task_by_id(task.id, session=test_session)
    assert updated.reminder_count == 1
    assert updated.last_reminder_sent_at is not None

    # Immediate second cycle (no time has elapsed): should NOT send duplicate!
    sent_count_2 = await check_and_send_due_reminders(mock_bot, session=test_session)
    assert sent_count_2 == 0
    assert mock_bot.send_message.call_count == 1  # Still 1

    # Mark task as DONE
    await mark_task_done(task.id, telegram_user_id=123456, session=test_session)

    # Third cycle: task is completed, should NOT send anything even if time passes
    sent_count_3 = await check_and_send_due_reminders(mock_bot, session=test_session)
    assert sent_count_3 == 0
    assert mock_bot.send_message.call_count == 1
