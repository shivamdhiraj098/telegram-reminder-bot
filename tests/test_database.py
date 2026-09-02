from datetime import datetime, timedelta, timezone
import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from bot.database import (
    Base,
    Task,
    create_task,
    get_task_by_id,
    get_pending_tasks_for_user,
    get_due_reminder_tasks,
    mark_task_done,
    cancel_task,
    record_reminder_sent,
    update_task_schedule,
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


@pytest.mark.asyncio
async def test_create_and_get_task(test_session: AsyncSession):
    now_utc = datetime.now(timezone.utc)
    sched_utc = now_utc + timedelta(hours=2)
    start_utc = sched_utc - timedelta(minutes=15)

    task = await create_task(
        telegram_user_id=123456,
        title="Call Rahul",
        scheduled_at=sched_utc,
        reminder_start_at=start_utc,
        repeat_interval_seconds=300,
        session=test_session,
    )

    assert task.id is not None
    assert task.title == "Call Rahul"
    assert task.status == "pending"

    fetched = await get_task_by_id(task.id, session=test_session)
    assert fetched is not None
    assert fetched.id == task.id
    assert fetched.title == "Call Rahul"


@pytest.mark.asyncio
async def test_get_pending_tasks_for_user(test_session: AsyncSession):
    user_id = 99999
    now_utc = datetime.now(timezone.utc)

    # Add 2 pending tasks and 1 completed task
    await create_task(
        telegram_user_id=user_id,
        title="Task 1",
        scheduled_at=now_utc + timedelta(hours=1),
        reminder_start_at=now_utc,
        session=test_session,
    )
    t2 = await create_task(
        telegram_user_id=user_id,
        title="Task 2",
        scheduled_at=now_utc + timedelta(hours=2),
        reminder_start_at=now_utc,
        session=test_session,
    )
    await mark_task_done(t2.id, telegram_user_id=user_id, session=test_session)

    pending = await get_pending_tasks_for_user(user_id, session=test_session)
    assert len(pending) == 1
    assert pending[0].title == "Task 1"


@pytest.mark.asyncio
async def test_mark_done_and_cancel(test_session: AsyncSession):
    user_id = 777
    now_utc = datetime.now(timezone.utc)
    task = await create_task(
        telegram_user_id=user_id,
        title="Go to Gym",
        scheduled_at=now_utc + timedelta(hours=1),
        reminder_start_at=now_utc,
        session=test_session,
    )

    done_task = await mark_task_done(task.id, telegram_user_id=user_id, session=test_session)
    assert done_task.status == "completed"
    assert done_task.completed_at is not None

    # Test cancel
    task2 = await create_task(
        telegram_user_id=user_id,
        title="Buy Milk",
        scheduled_at=now_utc + timedelta(hours=1),
        reminder_start_at=now_utc,
        session=test_session,
    )
    cancelled_task = await cancel_task(task2.id, telegram_user_id=user_id, session=test_session)
    assert cancelled_task.status == "cancelled"


@pytest.mark.asyncio
async def test_record_reminder_sent(test_session: AsyncSession):
    user_id = 888
    now_utc = datetime.now(timezone.utc)
    task = await create_task(
        telegram_user_id=user_id,
        title="Dentist Appointment",
        scheduled_at=now_utc + timedelta(hours=1),
        reminder_start_at=now_utc,
        session=test_session,
    )

    assert task.reminder_count == 0
    assert task.last_reminder_sent_at is None

    sent_time = datetime.now(timezone.utc)
    await record_reminder_sent(task.id, sent_time, session=test_session)

    updated = await get_task_by_id(task.id, session=test_session)
    assert updated.reminder_count == 1
    assert updated.last_reminder_sent_at is not None
