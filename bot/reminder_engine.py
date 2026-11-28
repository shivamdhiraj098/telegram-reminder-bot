import asyncio
import logging
from datetime import datetime, timezone
from typing import Optional
from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramForbiddenError, TelegramRetryAfter
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from sqlalchemy.ext.asyncio import AsyncSession

from bot.config import settings
from bot.database import (
    Task,
    atomic_claim_task_for_reminder,
    get_due_reminder_tasks,
    normalize_to_utc,
    release_task_claim,
    async_session_factory,
)

logger = logging.getLogger(__name__)


def create_reminder_keyboard(task_id: int) -> InlineKeyboardMarkup:
    """Create the interactive [✅ DONE] button keyboard for a reminder."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ DONE",
                    callback_data=f"done:{task_id}",
                )
            ]
        ]
    )


def format_time_display(dt: datetime) -> str:
    """Format datetime into a readable 12-hour string in the user's timezone."""
    tz = settings.get_tz()
    utc_dt = normalize_to_utc(dt)
    local_dt = utc_dt.astimezone(tz)
    return local_dt.strftime("%I:%M %p").lstrip("0")


def generate_reminder_text(task: Task, now_utc: datetime, was_delayed: bool = False) -> str:
    """Generate friendly reminder message text based on the reminder stage, language, and recovery status."""
    tz = settings.get_tz()
    sched_utc = normalize_to_utc(task.scheduled_at)
    sched_local = sched_utc.astimezone(tz)
    now_local = now_utc.astimezone(tz)

    diff_seconds = (sched_local - now_local).total_seconds()
    time_str = format_time_display(task.scheduled_at)
    is_hinglish = getattr(task, "language", "en") == "hinglish"

    if is_hinglish:
        delayed_note = "\n⚠️ _Note: Server resume hone ke karan reminder thoda late aaya._" if was_delayed else ""

        if diff_seconds > 120:
            minutes_left = max(1, round(diff_seconds / 60))
            if task.reminder_count == 0 or minutes_left >= settings.effective_lead_time_minutes - 2:
                return (
                    f"🔔 *Aane Wala Task*\n"
                    f"📌 *{task.title}*\n"
                    f"⏰ *{time_str}* par scheduled hai{delayed_note}"
                )
            else:
                return (
                    f"🔔 *Reminder*\n"
                    f"📌 *{task.title}*\n"
                    f"⏰ *{minutes_left} minute baki hain*{delayed_note}"
                )
        elif -120 <= diff_seconds <= 120:
            return (
                f"🔔 *Task Ka Time Ho Gaya!*\n"
                f"📌 *{task.title}*\n"
                f"⏰ Ab yeh kaam karne ka samay ho gaya hai.{delayed_note}"
            )
        else:
            minutes_overdue = max(1, round(abs(diff_seconds) / 60))
            header = "🚨 *Task Abhi Bhi Baki Hai (Catch-up)*" if was_delayed else "🚨 *Task Abhi Bhi Baki Hai*"
            return (
                f"{header}\n"
                f"📌 *{task.title}*\n"
                f"⏰ *{minutes_overdue} min late* ({time_str} ka tha){delayed_note}"
            )

    delayed_note = "\n⚠️ _Note: Reminder was delayed while server was resuming._" if was_delayed else ""

    # 1. Lead / Upcoming Reminder (More than 2 minutes before scheduled time)
    if diff_seconds > 120:
        minutes_left = max(1, round(diff_seconds / 60))
        if task.reminder_count == 0 or minutes_left >= settings.effective_lead_time_minutes - 2:
            return (
                f"🔔 *Upcoming task*\n"
                f"📌 *{task.title}*\n"
                f"⏰ Scheduled for *{time_str}*{delayed_note}"
            )
        else:
            return (
                f"🔔 *Reminder*\n"
                f"📌 *{task.title}*\n"
                f"⏰ *{minutes_left} minutes remaining*{delayed_note}"
            )

    # 2. Exact Task Time (within ±2 minutes of scheduled time)
    elif -120 <= diff_seconds <= 120:
        return (
            f"🔔 *Task time*\n"
            f"📌 *{task.title}*\n"
            f"⏰ It is time to do this task.{delayed_note}"
        )

    # 3. Overdue Reminder (more than 2 minutes past scheduled time)
    else:
        minutes_overdue = max(1, round(abs(diff_seconds) / 60))
        header = "🚨 *Task still pending (Immediate catch-up)*" if was_delayed else "🚨 *Task still pending*"
        return (
            f"{header}\n"
            f"📌 *{task.title}*\n"
            f"⏰ *{minutes_overdue} mins overdue* (Scheduled for {time_str}){delayed_note}"
        )


async def check_and_send_due_reminders(bot: Bot, session: Optional[AsyncSession] = None) -> int:
    """Check all due tasks and dispatch reminders with atomic locking and missed-reminder recovery.

    Returns the count of reminders successfully dispatched.
    """
    now_utc = datetime.now(timezone.utc)
    due_tasks = await get_due_reminder_tasks(session)
    sent_count = 0

    for task in due_tasks:
        repeat_interval = (
            task.repeat_interval_seconds
            if not settings.TEST_MODE
            else settings.effective_repeat_interval_seconds
        )

        old_last_sent = task.last_reminder_sent_at

        # Atomic check-and-claim: Prevents duplicate messages across multiple workers/cron hits
        claimed_task = await atomic_claim_task_for_reminder(
            task_id=task.id,
            now_utc=now_utc,
            repeat_interval_seconds=repeat_interval,
            session=session,
        )

        # If claim failed, another worker already claimed it or repeat interval hasn't elapsed
        if not claimed_task:
            continue

        # Detect if this reminder was delayed (missed cycles due to server sleep/downtime)
        was_delayed = False
        if old_last_sent is not None:
            old_last_sent_utc = normalize_to_utc(old_last_sent)
            elapsed = (now_utc - old_last_sent_utc).total_seconds()
            if elapsed >= 2.0 * repeat_interval:
                was_delayed = True
        else:
            # First reminder missed: task became due more than 2 intervals ago
            start_utc = normalize_to_utc(task.reminder_start_at)
            diff_from_start = (now_utc - start_utc).total_seconds()
            if diff_from_start >= 2.0 * repeat_interval:
                was_delayed = True

        message_text = generate_reminder_text(claimed_task, now_utc, was_delayed=was_delayed)
        keyboard = create_reminder_keyboard(claimed_task.id)

        try:
            await bot.send_message(
                chat_id=claimed_task.telegram_user_id,
                text=message_text,
                parse_mode="Markdown",
                reply_markup=keyboard,
            )
            sent_count += 1
            logger.info(
                f"[Reminder Sent] Task #{claimed_task.id}: '{claimed_task.title}' "
                f"(Alert #{claimed_task.reminder_count}, delayed={was_delayed}) to User {claimed_task.telegram_user_id}"
            )
        except TelegramRetryAfter as e:
            logger.warning(
                f"Telegram rate limited for Task #{claimed_task.id}. Retry after {e.retry_after}s. Releasing claim."
            )
            await release_task_claim(claimed_task.id, old_last_sent, session=session)
        except TelegramForbiddenError:
            logger.error(
                f"User {claimed_task.telegram_user_id} has blocked the bot. Releasing claim for Task #{claimed_task.id}."
            )
            await release_task_claim(claimed_task.id, old_last_sent, session=session)
        except TelegramAPIError as e:
            logger.error(
                f"Telegram API error delivering reminder for Task #{claimed_task.id}: {e}. Releasing claim for retry."
            )
            await release_task_claim(claimed_task.id, old_last_sent, session=session)
        except Exception as e:
            logger.error(
                f"Unexpected error delivering reminder for Task #{claimed_task.id}: {e}. Releasing claim for retry."
            )
            await release_task_claim(claimed_task.id, old_last_sent, session=session)

    return sent_count


async def run_reminder_scheduler_loop(bot: Bot, interval_seconds: int = 10) -> None:
    """Continuous background loop for local/worker execution."""
    logger.info(f"Starting background reminder scheduler loop (tick every {interval_seconds}s)...")
    while True:
        try:
            async with async_session_factory() as session:
                await check_and_send_due_reminders(bot, session)
        except asyncio.CancelledError:
            logger.info("Reminder scheduler loop cancelled.")
            break
        except Exception as e:
            logger.error(f"Error in reminder scheduler loop: {e}", exc_info=True)

        await asyncio.sleep(interval_seconds)
