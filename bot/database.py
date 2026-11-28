import logging
from datetime import datetime, timedelta, timezone
from typing import AsyncGenerator, List, Optional
from sqlalchemy import (
    BigInteger,
    Column,
    DateTime,
    Integer,
    String,
    Text,
    inspect,
    or_,
    select,
    text,
    update,
    func,
)
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import declarative_base
from bot.config import settings

logger = logging.getLogger(__name__)

Base = declarative_base()


def normalize_to_utc(dt: Optional[datetime]) -> Optional[datetime]:
    """Ensure datetime has an explicit UTC timezone, avoiding naive datetime errors.
    Database columns in SQLite/PostgreSQL store UTC, so naive datetimes from DB are assigned UTC.
    """
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


class Task(Base):
    """Represents a scheduled reminder task."""

    __tablename__ = "tasks"

    id = Column(Integer, primary_key=True, autoincrement=True)
    telegram_user_id = Column(BigInteger, nullable=False, index=True)
    title = Column(Text, nullable=False)
    scheduled_at = Column(DateTime(timezone=True), nullable=False, index=True)
    reminder_start_at = Column(DateTime(timezone=True), nullable=False, index=True)
    repeat_interval_seconds = Column(Integer, nullable=False, default=300)
    status = Column(String(32), nullable=False, default="pending", index=True)  # pending, completed, cancelled
    created_at = Column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )
    completed_at = Column(DateTime(timezone=True), nullable=True)
    last_reminder_sent_at = Column(DateTime(timezone=True), nullable=True)
    reminder_count = Column(Integer, nullable=False, default=0)
    language = Column(String(16), nullable=False, default="en")

    def __repr__(self) -> str:
        return f"<Task id={self.id} title='{self.title[:20]}' scheduled_at={self.scheduled_at} status={self.status}>"


def get_normalized_database_url(url: str) -> str:
    """Ensure database URL is compatible with async drivers."""
    if url.startswith("postgres://"):
        return url.replace("postgres://", "postgresql+asyncpg://", 1)
    if url.startswith("postgresql://") and not url.startswith("postgresql+asyncpg://"):
        return url.replace("postgresql://", "postgresql+asyncpg://", 1)
    if url.startswith("sqlite://") and not url.startswith("sqlite+aiosqlite://"):
        return url.replace("sqlite://", "sqlite+aiosqlite://", 1)
    return url


# Engine and sessionmaker setup
db_url = get_normalized_database_url(settings.DATABASE_URL)
engine = create_async_engine(
    db_url,
    echo=False,
    future=True,
    pool_pre_ping=True if "postgresql" in db_url else False,
)

async_session_factory = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


def _ensure_language_column(sync_conn) -> None:
    """Idempotently add the language column to existing tasks tables."""
    inspector = inspect(sync_conn)
    if "tasks" in inspector.get_table_names():
        columns = {col["name"] for col in inspector.get_columns("tasks")}
        if "language" not in columns:
            sync_conn.execute(
                text("ALTER TABLE tasks ADD COLUMN language VARCHAR(16) NOT NULL DEFAULT 'en'")
            )


async def init_db() -> None:
    """Create all database tables if they do not exist and run lightweight column migrations."""
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.run_sync(_ensure_language_column)
    logger.info("Database initialized successfully.")


async def get_db_session() -> AsyncGenerator[AsyncSession, None]:
    """Context generator yielding an async database session."""
    async with async_session_factory() as session:
        try:
            yield session
        finally:
            await session.close()


# ==================== Database Operations ====================


async def create_task(
    telegram_user_id: int,
    title: str,
    scheduled_at: datetime,
    reminder_start_at: datetime,
    repeat_interval_seconds: int = 300,
    language: str = "en",
    session: Optional[AsyncSession] = None,
) -> Task:
    """Create and persist a new reminder task with normalized UTC datetimes."""
    sched_utc = normalize_to_utc(scheduled_at)
    start_utc = normalize_to_utc(reminder_start_at)

    async def _execute(s: AsyncSession) -> Task:
        task = Task(
            telegram_user_id=telegram_user_id,
            title=title,
            scheduled_at=sched_utc,
            reminder_start_at=start_utc,
            repeat_interval_seconds=repeat_interval_seconds,
            status="pending",
            language=language or "en",
        )
        s.add(task)
        await s.commit()
        await s.refresh(task)
        return task

    if session is not None:
        return await _execute(session)
    async with async_session_factory() as s:
        return await _execute(s)


async def get_task_by_id(task_id: int, session: Optional[AsyncSession] = None) -> Optional[Task]:
    """Retrieve a task by primary key ID."""

    async def _execute(s: AsyncSession) -> Optional[Task]:
        stmt = select(Task).where(Task.id == task_id)
        res = await s.execute(stmt)
        return res.scalar_one_or_none()

    if session is not None:
        return await _execute(session)
    async with async_session_factory() as s:
        return await _execute(s)


async def get_pending_tasks_for_user(
    telegram_user_id: int, session: Optional[AsyncSession] = None
) -> List[Task]:
    """List all pending tasks for a given Telegram user ordered by scheduled time."""

    async def _execute(s: AsyncSession) -> List[Task]:
        stmt = (
            select(Task)
            .where(
                Task.telegram_user_id == telegram_user_id,
                Task.status == "pending",
            )
            .order_by(Task.scheduled_at.asc())
        )
        res = await s.execute(stmt)
        return list(res.scalars().all())

    if session is not None:
        return await _execute(session)
    async with async_session_factory() as s:
        return await _execute(s)


async def get_due_reminder_tasks(session: Optional[AsyncSession] = None) -> List[Task]:
    """Retrieve all pending tasks across the system where current time >= reminder_start_at."""
    now_utc = datetime.now(timezone.utc)

    async def _execute(s: AsyncSession) -> List[Task]:
        stmt = (
            select(Task)
            .where(
                Task.status == "pending",
                Task.reminder_start_at <= now_utc,
            )
            .order_by(Task.scheduled_at.asc())
        )
        res = await s.execute(stmt)
        return list(res.scalars().all())

    if session is not None:
        return await _execute(session)
    async with async_session_factory() as s:
        return await _execute(s)


async def atomic_claim_task_for_reminder(
    task_id: int,
    now_utc: datetime,
    repeat_interval_seconds: int,
    session: Optional[AsyncSession] = None,
) -> Optional[Task]:
    """Atomically claim a task for reminder dispatch.

    Guarantees idempotency: Only one worker can claim the task if it is pending
    and its repeat interval has elapsed.
    Returns the updated Task if claimed, or None if already claimed or completed.
    """
    threshold_utc = now_utc - timedelta(seconds=repeat_interval_seconds)

    async def _execute(s: AsyncSession) -> Optional[Task]:
        stmt = (
            update(Task)
            .where(
                Task.id == task_id,
                Task.status == "pending",
                or_(
                    Task.last_reminder_sent_at.is_(None),
                    Task.last_reminder_sent_at <= threshold_utc,
                ),
            )
            .values(
                last_reminder_sent_at=now_utc,
                reminder_count=Task.reminder_count + 1,
            )
        )
        res = await s.execute(stmt)
        if res.rowcount == 0:
            return None
        await s.commit()

        # Return refreshed task
        stmt_fetch = select(Task).where(Task.id == task_id)
        res_fetch = await s.execute(stmt_fetch)
        return res_fetch.scalar_one_or_none()

    if session is not None:
        return await _execute(session)
    async with async_session_factory() as s:
        return await _execute(s)


async def release_task_claim(
    task_id: int,
    previous_sent_at: Optional[datetime],
    session: Optional[AsyncSession] = None,
) -> None:
    """Roll back reminder claim if Telegram delivery fails, allowing a safe retry on next tick."""

    async def _execute(s: AsyncSession) -> None:
        stmt = (
            update(Task)
            .where(Task.id == task_id)
            .values(
                last_reminder_sent_at=previous_sent_at,
                reminder_count=func.max(0, Task.reminder_count - 1),
            )
        )
        await s.execute(stmt)
        await s.commit()

    if session is not None:
        await _execute(session)
    else:
        async with async_session_factory() as s:
            await _execute(s)


async def mark_task_done(
    task_id: int, telegram_user_id: Optional[int] = None, session: Optional[AsyncSession] = None
) -> Optional[Task]:
    """Mark a task as completed and record completion timestamp."""
    now_utc = datetime.now(timezone.utc)

    async def _execute(s: AsyncSession) -> Optional[Task]:
        stmt = select(Task).where(Task.id == task_id)
        if telegram_user_id is not None:
            stmt = stmt.where(Task.telegram_user_id == telegram_user_id)
        res = await s.execute(stmt)
        task = res.scalar_one_or_none()
        if not task:
            return None
        task.status = "completed"
        task.completed_at = now_utc
        await s.commit()
        await s.refresh(task)
        return task

    if session is not None:
        return await _execute(session)
    async with async_session_factory() as s:
        return await _execute(s)


async def cancel_task(
    task_id: int, telegram_user_id: Optional[int] = None, session: Optional[AsyncSession] = None
) -> Optional[Task]:
    """Mark a task as cancelled."""

    async def _execute(s: AsyncSession) -> Optional[Task]:
        stmt = select(Task).where(Task.id == task_id)
        if telegram_user_id is not None:
            stmt = stmt.where(Task.telegram_user_id == telegram_user_id)
        res = await s.execute(stmt)
        task = res.scalar_one_or_none()
        if not task:
            return None
        task.status = "cancelled"
        await s.commit()
        await s.refresh(task)
        return task

    if session is not None:
        return await _execute(session)
    async with async_session_factory() as s:
        return await _execute(s)


async def update_task_schedule(
    task_id: int,
    new_scheduled_at: datetime,
    new_reminder_start_at: datetime,
    telegram_user_id: Optional[int] = None,
    session: Optional[AsyncSession] = None,
) -> Optional[Task]:
    """Reschedule a task to a new date/time and reset its reminder cycle."""
    sched_utc = normalize_to_utc(new_scheduled_at)
    start_utc = normalize_to_utc(new_reminder_start_at)

    async def _execute(s: AsyncSession) -> Optional[Task]:
        stmt = select(Task).where(Task.id == task_id)
        if telegram_user_id is not None:
            stmt = stmt.where(Task.telegram_user_id == telegram_user_id)
        res = await s.execute(stmt)
        task = res.scalar_one_or_none()
        if not task:
            return None
        task.scheduled_at = sched_utc
        task.reminder_start_at = start_utc
        task.last_reminder_sent_at = None
        task.reminder_count = 0
        task.status = "pending"
        await s.commit()
        await s.refresh(task)
        return task

    if session is not None:
        return await _execute(session)
    async with async_session_factory() as s:
        return await _execute(s)


async def record_reminder_sent(
    task_id: int, sent_at: datetime, session: Optional[AsyncSession] = None
) -> None:
    """Update last_reminder_sent_at and increment reminder count for a task."""
    sent_utc = normalize_to_utc(sent_at)

    async def _execute(s: AsyncSession) -> None:
        stmt = (
            update(Task)
            .where(Task.id == task_id)
            .values(
                last_reminder_sent_at=sent_utc,
                reminder_count=Task.reminder_count + 1,
            )
        )
        await s.execute(stmt)
        await s.commit()

    if session is not None:
        await _execute(session)
    else:
        async with async_session_factory() as s:
            await _execute(s)
