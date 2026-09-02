from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock
import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from bot.config import settings
from bot.database import (
    Base,
    create_task,
    get_pending_tasks_for_user,
    get_task_by_id,
    mark_task_done,
)
from bot.reminder_engine import check_and_send_due_reminders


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
async def test_multiple_independent_tasks_isolation(test_session: AsyncSession):
    """Verify that multiple simultaneous tasks are tracked and completed completely independently."""
    user_id = 55555
    now_utc = datetime.now(timezone.utc)

    # Create 4 independent tasks
    t1 = await create_task(user_id, "Call Rahul at 4 PM", now_utc + timedelta(hours=1), now_utc, session=test_session)
    t2 = await create_task(user_id, "Submit invoice at 5 PM", now_utc + timedelta(hours=2), now_utc, session=test_session)
    t3 = await create_task(user_id, "Go to the gym at 7 PM", now_utc + timedelta(hours=4), now_utc, session=test_session)
    t4 = await create_task(user_id, "Take medicine at 9 PM", now_utc + timedelta(hours=6), now_utc, session=test_session)

    all_pending = await get_pending_tasks_for_user(user_id, session=test_session)
    assert len(all_pending) == 4

    # Complete Task #1 ONLY
    await mark_task_done(t1.id, telegram_user_id=user_id, session=test_session)

    # Verify Task #1 is completed, while Tasks 2, 3, 4 are still pending
    t1_check = await get_task_by_id(t1.id, session=test_session)
    assert t1_check.status == "completed"

    remaining_pending = await get_pending_tasks_for_user(user_id, session=test_session)
    assert len(remaining_pending) == 3
    remaining_ids = [t.id for t in remaining_pending]
    assert t1.id not in remaining_ids
    assert t2.id in remaining_ids
    assert t3.id in remaining_ids
    assert t4.id in remaining_ids


@pytest.mark.asyncio
async def test_concurrent_scheduler_dispatch(test_session: AsyncSession):
    """Verify that the reminder scheduler iterates over all due tasks independently in the same tick."""
    mock_bot = MagicMock()
    mock_bot.send_message = AsyncMock()

    user_id = 77777
    now_utc = datetime.now(timezone.utc)

    # Create 2 tasks that are both due right now
    t_a = await create_task(
        telegram_user_id=user_id,
        title="Task A (4:00 PM)",
        scheduled_at=now_utc + timedelta(minutes=10),
        reminder_start_at=now_utc - timedelta(minutes=5),
        repeat_interval_seconds=300,
        session=test_session,
    )
    t_b = await create_task(
        telegram_user_id=user_id,
        title="Task B (4:10 PM)",
        scheduled_at=now_utc + timedelta(minutes=20),
        reminder_start_at=now_utc - timedelta(minutes=5),
        repeat_interval_seconds=300,
        session=test_session,
    )

    # Trigger scheduler: both tasks should receive a reminder in the same pass
    sent_count = await check_and_send_due_reminders(mock_bot, session=test_session)
    assert sent_count == 2
    assert mock_bot.send_message.call_count == 2

    # Verify both tasks had their individual reminder state updated
    t_a_updated = await get_task_by_id(t_a.id, session=test_session)
    t_b_updated = await get_task_by_id(t_b.id, session=test_session)
    assert t_a_updated.reminder_count == 1
    assert t_b_updated.reminder_count == 1
    assert t_a_updated.last_reminder_sent_at is not None
    assert t_b_updated.last_reminder_sent_at is not None


@pytest.mark.asyncio
async def test_fast_simulation_test_mode(test_session: AsyncSession):
    """Verify simulation mode with fast lead times and repeats."""
    settings.TEST_MODE = True
    mock_bot = MagicMock()
    mock_bot.send_message = AsyncMock()

    now_utc = datetime.now(timezone.utc)
    task = await create_task(
        telegram_user_id=123,
        title="Fast Sim Task",
        scheduled_at=now_utc + timedelta(minutes=1),
        reminder_start_at=now_utc - timedelta(seconds=10),
        repeat_interval_seconds=10,
        session=test_session,
    )

    # First cycle
    sent_1 = await check_and_send_due_reminders(mock_bot, session=test_session)
    assert sent_1 == 1

    # Mark done
    await mark_task_done(task.id, telegram_user_id=123, session=test_session)

    # Next cycle should NOT send
    sent_2 = await check_and_send_due_reminders(mock_bot, session=test_session)
    assert sent_2 == 0

    settings.TEST_MODE = False
