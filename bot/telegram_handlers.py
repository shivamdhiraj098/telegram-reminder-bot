import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable, Dict, List, Optional
from aiogram import BaseMiddleware, F, Router
from aiogram.filters import Command, CommandStart
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message, TelegramObject

from bot.config import settings
from bot.database import (
    Task,
    cancel_task,
    create_task,
    get_pending_tasks_for_user,
    get_task_by_id,
    mark_task_done,
    update_task_schedule,
)
from bot.parser import parse_natural_language_intent, parse_natural_language_intent_async
from bot.reminder_engine import format_time_display

logger = logging.getLogger(__name__)
router = Router()


class AllowedUserMiddleware(BaseMiddleware):
    """Ensure that ONLY the authorized Telegram User ID can interact with this bot."""

    async def __call__(
        self,
        handler: Callable[[TelegramObject, Dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: Dict[str, Any],
    ) -> Any:
        user = data.get("event_from_user")
        if not user:
            return await handler(event, data)

        # Check against allowed user ID
        if settings.ALLOWED_TELEGRAM_USER_ID != 0 and user.id != settings.ALLOWED_TELEGRAM_USER_ID:
            logger.warning(
                f"Unauthorized access attempt blocked from User ID: {user.id} (@{user.username})"
            )
            if isinstance(event, Message):
                await event.answer(
                    f"⛔ *Access Denied*\n\n"
                    f"This is a private personal reminder assistant.\n"
                    f"Your Telegram User ID is: `{user.id}`\n\n"
                    f"If this is your bot, please set:\n"
                    f"`ALLOWED_TELEGRAM_USER_ID={user.id}` in your environment variables.",
                    parse_mode="Markdown",
                )
            elif isinstance(event, CallbackQuery):
                await event.answer("⛔ Access Denied.", show_alert=True)
            return

        return await handler(event, data)


# Register security middleware on the router
router.message.middleware(AllowedUserMiddleware())
router.callback_query.middleware(AllowedUserMiddleware())


def build_tasks_keyboard(tasks: List[Task]) -> InlineKeyboardMarkup:
    """Build interactive action buttons for task listings."""
    buttons = []
    for task in tasks:
        buttons.append(
            [
                InlineKeyboardButton(
                    text=f"✅ Done #{task.id}",
                    callback_data=f"done:{task.id}",
                ),
                InlineKeyboardButton(
                    text=f"❌ Cancel #{task.id}",
                    callback_data=f"cancel:{task.id}",
                ),
            ]
        )
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def format_task_list_display(
    tasks: List[Task], header_title: str = "📋 Your Tasks", language: str = "en"
) -> str:
    """Format multiple tasks into a clean, highly readable layout."""
    tz = settings.get_tz()
    lines = [f"*{header_title}*\n"]
    is_hinglish = language == "hinglish"

    for idx, t in enumerate(tasks, 1):
        sched_local = (
            t.scheduled_at.astimezone(tz)
            if t.scheduled_at.tzinfo
            else t.scheduled_at.replace(tzinfo=timezone.utc).astimezone(tz)
        )
        time_str = sched_local.strftime("%I:%M %p").lstrip("0")
        date_str = sched_local.strftime("%a, %d %b")

        if is_hinglish:
            status_emoji = "🔴 Baki Hai" if t.status == "pending" else "✅ Ho Gaya"
        else:
            status_emoji = "🔴 Pending" if t.status == "pending" else "✅ Completed"

        lines.append(
            f"{idx}. 📌 *{t.title}*\n"
            f"   ⏰ `{time_str}` ({date_str})\n"
            f"   📊 {status_emoji} • _(ID: #{t.id})_\n"
        )

    return "\n".join(lines)


# ==================== Command Handlers ====================


@router.message(CommandStart())
async def handle_start(message: Message) -> None:
    """Handle /start command with an introduction and setup status."""
    tz = settings.get_tz()
    now_local = datetime.now(tz)
    lead_mins = settings.effective_lead_time_minutes
    repeat_secs = settings.effective_repeat_interval_seconds
    repeat_desc = f"{repeat_secs // 60} mins" if repeat_secs >= 60 else f"{repeat_secs} secs"

    welcome_text = (
        f"👋 *Welcome to your Personal Reminder Assistant!*\n\n"
        f"I can track multiple simultaneous reminders independently and keep alerting you until you press *[✅ DONE]*.\n\n"
        f"⚙️ *Configuration:*\n"
        f"• 🌍 Timezone: `{settings.TIMEZONE}` ({now_local.strftime('%I:%M %p')})\n"
        f"• 🔔 First Alert: `{lead_mins} minutes` prior\n"
        f"• 🔁 Repeat: Every `{repeat_desc}` until confirmed\n\n"
        f"💡 *How to use (English / Hinglish / Hindi):*\n"
        f"Just send your reminders naturally:\n"
        f"• _Remind me tomorrow at 5 PM to call Rahul_\n"
        f"• _Remind me at 8 tonight to go to the gym_\n"
        f"• _Remind me in 2 hours to check the oven_\n"
        f"• _Kal subah 9 baje gym jaana yaad dila dena_\n"
        f"• _2 ghante baad paani peene ka timer set kar do_\n\n"
        f"📝 *Batch Task Creation (Multi-line):*\n"
        f"_Tomorrow:_\n"
        f"_9 AM call Rahul_\n"
        f"_11 AM submit report_\n"
        f"_2 PM dentist_\n\n"
        f"📋 *Commands:*\n"
        f"• `/tasks` — View all pending reminders\n"
        f"• `/test` — Create an instant 1-minute test reminder\n"
        f"• `/help` — Full help and examples"
    )
    await message.answer(welcome_text, parse_mode="Markdown")


@router.message(Command("help"))
async def handle_help(message: Message, language: str = "en") -> None:
    """Handle /help command."""
    if language == "hinglish":
        help_text = (
            f"📖 *Personal Reminder Assistant — Hinglish Guide*\n\n"
            f"✨ *Timer / Reminder Set Karna (Hinglish & Hindi):*\n"
            f"• `Kal subah 9 baje gym jaana yaad dila dena`\n"
            f"• `2 ghante baad paani peene ka timer set kar do`\n"
            f"• `Aaj shaam 5 baje Rahul ko call karne ka reminder laga do`\n"
            f"• `आज रात 10 बजे दवाई लेना याद दिला देना`\n\n"
            f"📋 *Tasks Dekhna:*\n"
            f"• `/tasks` ya `Aaj ke tasks dikhao`\n"
            f"• `Kal ke tasks batao`\n\n"
            f"❌ *Cancel & Badalna:*\n"
            f"• `Task #5 cancel kar do`\n"
            f"• `Rahul wala reminder hata do`\n"
            f"• `Task #5 ko kal 6 baje shift kar do`\n\n"
            f"🔔 *Reminders Kaise Kaam Karte Hain:*\n"
            f"1. 15 min pehle: Pehla alert aayega.\n"
            f"2. Har 5 min: Alert aata rahega.\n"
            f"3. **Tabhi rukega jab aap [✅ DONE] dabayenge.**"
        )
    else:
        help_text = (
            f"📖 *Personal Reminder Assistant — Cheat Sheet*\n\n"
            f"✨ *Creating Reminders (English / Hinglish / Hindi):*\n"
            f"• `Remind me tomorrow at 5 PM to call Rahul`\n"
            f"• `Remind me at 8 tonight to take medicines`\n"
            f"• `Remind me in 30 mins to drink water`\n"
            f"• `Kal subah 9 baje gym jaana yaad dila dena`\n\n"
            f"📋 *Viewing Tasks:*\n"
            f"• `/tasks` or `Show my tasks`\n"
            f"• `What do I have today?`\n"
            f"• `Aaj ke tasks dikhao`\n\n"
            f"❌ *Cancelling & Modifying:*\n"
            f"• `Cancel task #5`\n"
            f"• `Cancel the 5 PM Rahul task`\n"
            f"• `Move task #5 to tomorrow at 6 PM`\n\n"
            f"🔔 *How Reminders Work:*\n"
            f"1. 15 mins before: Initial alert.\n"
            f"2. Every 5 mins: Continuous alerts (10m left, 5m left, task time, overdue).\n"
            f"3. **Stops ONLY when you tap [✅ DONE]** on that specific task."
        )
    await message.answer(help_text, parse_mode="Markdown")


@router.message(Command("tasks"))
@router.message(Command("list"))
async def handle_tasks_command(message: Message) -> None:
    """Handle /tasks command to display active reminders."""
    user_id = message.from_user.id
    tasks = await get_pending_tasks_for_user(user_id)

    if not tasks:
        await message.answer(
            "🎉 *No pending reminders!*\n\nYou have no active tasks scheduled. Send a reminder message to create one.",
            parse_mode="Markdown",
        )
        return

    text = format_task_list_display(tasks, header_title=f"📋 All Pending Tasks ({len(tasks)} active)")
    keyboard = build_tasks_keyboard(tasks)
    await message.answer(text, parse_mode="Markdown", reply_markup=keyboard)


@router.message(Command("test"))
async def handle_test_command(message: Message) -> None:
    """Quick test helper: creates a fast simulation reminder."""
    tz = settings.get_tz()
    now_local = datetime.now(tz)
    sched_local = now_local + timedelta(minutes=1, seconds=10)
    sched_utc = sched_local.astimezone(timezone.utc)
    reminder_start_utc = datetime.now(timezone.utc)
    repeat_secs = 10 if settings.TEST_MODE else settings.REMINDER_REPEAT_INTERVAL_SECONDS

    task = await create_task(
        telegram_user_id=message.from_user.id,
        title="Test Reminder (Simulation)",
        scheduled_at=sched_utc,
        reminder_start_at=reminder_start_utc,
        repeat_interval_seconds=repeat_secs,
    )

    await message.answer(
        f"🧪 *Test Reminder Created! (ID: #{task.id})*\n\n"
        f"📌 *Test Reminder (Simulation)*\n"
        f"⏰ *Scheduled for:* {format_time_display(sched_utc)}\n"
        f"🔔 *Reminders starting now!* You will receive reminders every few moments until you press *[✅ DONE]*.",
        parse_mode="Markdown",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [InlineKeyboardButton(text="✅ DONE", callback_data=f"done:{task.id}")]
            ]
        ),
    )


# ==================== Callback Query Handlers ====================


@router.callback_query(F.data.startswith("done:"))
async def handle_done_callback(query: CallbackQuery) -> None:
    """Handle [✅ DONE] button click."""
    task_id_str = query.data.split(":", 1)[1]
    try:
        task_id = int(task_id_str)
    except ValueError:
        await query.answer("Invalid task ID", show_alert=True)
        return

    task = await mark_task_done(task_id=task_id, telegram_user_id=query.from_user.id)
    if not task:
        await query.answer("Task not found or already completed.", show_alert=True)
        return

    await query.answer("✅ Task marked as DONE!")
    try:
        original_text = query.message.text or ""
        new_text = f"✅ *COMPLETED (Task #{task.id})*\n~{original_text}~\n\n🎉 _All future reminders stopped for this task._"
        await query.message.edit_text(new_text, parse_mode="Markdown")
    except Exception as e:
        logger.debug(f"Could not edit completed message text: {e}")


@router.callback_query(F.data.startswith("cancel:"))
async def handle_cancel_callback(query: CallbackQuery) -> None:
    """Handle [❌ Cancel] button click."""
    task_id_str = query.data.split(":", 1)[1]
    try:
        task_id = int(task_id_str)
    except ValueError:
        await query.answer("Invalid task ID", show_alert=True)
        return

    task = await cancel_task(task_id=task_id, telegram_user_id=query.from_user.id)
    if not task:
        await query.answer("Task not found or already cancelled.", show_alert=True)
        return

    await query.answer("❌ Task cancelled.")
    try:
        original_text = query.message.text or ""
        new_text = f"❌ *CANCELLED (Task #{task.id})*\n~{original_text}~\n\n_This reminder has been removed._"
        await query.message.edit_text(new_text, parse_mode="Markdown")
    except Exception as e:
        logger.debug(f"Could not edit cancelled message text: {e}")


# ==================== Natural Language Message Handler ====================


@router.message(F.text)
async def handle_text_message(message: Message) -> None:
    """Process natural language reminder requests, batch creations, and queries."""
    user_id = message.from_user.id
    raw_text = message.text.strip()

    parsed = await parse_natural_language_intent_async(raw_text)
    is_hinglish = parsed.language == "hinglish"

    # 1. Help Intent
    if parsed.intent == "help":
        await handle_help(message, language=parsed.language)
        return

    # 2. Batch Task Creation (Multi-line)
    if parsed.intent == "batch_create" and parsed.batch_tasks:
        created_tasks: List[Task] = []
        lead_mins = settings.effective_lead_time_minutes
        repeat_secs = settings.effective_repeat_interval_seconds

        for sub_parsed in parsed.batch_tasks:
            if sub_parsed.target_datetime and sub_parsed.task_title:
                sched_utc = (
                    sub_parsed.target_datetime.astimezone(timezone.utc)
                    if sub_parsed.target_datetime.tzinfo
                    else sub_parsed.target_datetime.replace(tzinfo=settings.get_tz()).astimezone(timezone.utc)
                )
                start_utc = sched_utc - timedelta(minutes=lead_mins)
                task_lang = sub_parsed.language if sub_parsed.language != "en" else parsed.language
                task = await create_task(
                    telegram_user_id=user_id,
                    title=sub_parsed.task_title,
                    scheduled_at=sched_utc,
                    reminder_start_at=start_utc,
                    repeat_interval_seconds=repeat_secs,
                    language=task_lang,
                )
                created_tasks.append(task)

        if created_tasks:
            header = (
                f"✅ {len(created_tasks)} Alag-Alag Timers Set Ho Gaye!"
                if is_hinglish
                else f"✅ Created {len(created_tasks)} Independent Tasks!"
            )
            text = format_task_list_display(
                created_tasks, header_title=header, language=parsed.language
            )
            keyboard = build_tasks_keyboard(created_tasks)
            await message.answer(text, parse_mode="Markdown", reply_markup=keyboard)
            return

    # 3. List Tasks Intent
    if parsed.intent == "list":
        tasks = await get_pending_tasks_for_user(user_id)
        tz = settings.get_tz()
        today_local = datetime.now(tz).date()

        if is_hinglish:
            if parsed.target_date_filter == today_local:
                header_label = "📋 Aaj Ke Tasks"
            elif parsed.target_date_filter == today_local + timedelta(days=1):
                header_label = "📋 Kal Ke Tasks"
            elif parsed.target_date_filter == today_local + timedelta(days=2):
                header_label = "📋 Parso Ke Tasks"
            else:
                header_label = "📋 Aapke Pending Tasks"
        else:
            header_label = (
                "📋 Today's Tasks"
                if parsed.target_date_filter == today_local
                else "📋 Tasks for Tomorrow"
                if parsed.target_date_filter == today_local + timedelta(days=1)
                else "📋 Your Pending Tasks"
            )

        # Apply date filter if specified (e.g., today/tomorrow)
        if parsed.target_date_filter:
            filtered = []
            for t in tasks:
                loc_date = (
                    t.scheduled_at.astimezone(tz)
                    if t.scheduled_at.tzinfo
                    else t.scheduled_at.replace(tzinfo=timezone.utc).astimezone(tz)
                ).date()
                if loc_date == parsed.target_date_filter:
                    filtered.append(t)
            tasks = filtered

        if not tasks:
            filter_label = (
                f" for {parsed.target_date_filter.strftime('%A, %d %b')}"
                if parsed.target_date_filter
                else ""
            )
            if is_hinglish:
                await message.answer(
                    f"🎉 *Koi pending reminder nahi mila{filter_label}!*",
                    parse_mode="Markdown",
                )
            else:
                await message.answer(
                    f"🎉 *No reminders found{filter_label}!*",
                    parse_mode="Markdown",
                )
            return

        active_word = "active" if not is_hinglish else "baki"
        text = format_task_list_display(
            tasks,
            header_title=f"{header_label} ({len(tasks)} {active_word})",
            language=parsed.language,
        )
        keyboard = build_tasks_keyboard(tasks)
        await message.answer(text, parse_mode="Markdown", reply_markup=keyboard)
        return

    # 4. Cancel Task Intent (With Disambiguation Support)
    if parsed.intent == "cancel":
        if parsed.task_id:
            task = await cancel_task(parsed.task_id, telegram_user_id=user_id)
            if task:
                msg = (
                    f"❌ *Task #{task.id} Cancel Ho Gaya:* _{task.title}_"
                    if is_hinglish
                    else f"❌ *Cancelled Task #{task.id}:* _{task.title}_"
                )
                await message.answer(msg, parse_mode="Markdown")
            else:
                msg = (
                    f"⚠️ Active Task #{parsed.task_id} nahi mila."
                    if is_hinglish
                    else f"⚠️ Could not find active Task #{parsed.task_id}."
                )
                await message.answer(msg, parse_mode="Markdown")
            return
        elif parsed.task_title or parsed.time_filter_str:
            tasks = await get_pending_tasks_for_user(user_id)
            tz = settings.get_tz()

            # Filter candidates by title keyword if provided
            candidates = tasks
            if parsed.task_title:
                candidates = [t for t in candidates if parsed.task_title.lower() in t.title.lower()]

            # Filter candidates by time string if provided (e.g. "4 PM")
            if parsed.time_filter_str and candidates:
                time_filtered = []
                for t in candidates:
                    sched_local = (
                        t.scheduled_at.astimezone(tz)
                        if t.scheduled_at.tzinfo
                        else t.scheduled_at.replace(tzinfo=timezone.utc).astimezone(tz)
                    )
                    t_str = sched_local.strftime("%I:%M %p").lower()
                    if parsed.time_filter_str.lower() in t_str or parsed.time_filter_str.lower().replace(":00", "") in t_str.replace(":00", ""):
                        time_filtered.append(t)
                if time_filtered:
                    candidates = time_filtered

            if len(candidates) == 1:
                target = candidates[0]
                await cancel_task(target.id, telegram_user_id=user_id)
                msg = (
                    f"❌ *Task #{target.id} Cancel Ho Gaya:* _{target.title}_"
                    if is_hinglish
                    else f"❌ *Cancelled Task #{target.id}:* _{target.title}_"
                )
                await message.answer(msg, parse_mode="Markdown")
                return
            elif len(candidates) > 1:
                # Ambiguity detected: prompt user with choices instead of guessing!
                prompt_hdr = (
                    "⚠️ *Ek se zyada matching tasks mile:* Kripya chunein kaunsa cancel karna hai:\n"
                    if is_hinglish
                    else "⚠️ *Multiple matching tasks found:* Please select which one to cancel:\n"
                )
                lines = [prompt_hdr]
                buttons = []
                for t in candidates:
                    sched_local = (
                        t.scheduled_at.astimezone(tz)
                        if t.scheduled_at.tzinfo
                        else t.scheduled_at.replace(tzinfo=timezone.utc).astimezone(tz)
                    )
                    t_str = sched_local.strftime("%a %I:%M %p")
                    lines.append(f"• 📌 *{t.title}* at `{t_str}` (ID: #{t.id})")
                    buttons.append(
                        [
                            InlineKeyboardButton(
                                text=f"❌ Cancel #{t.id} ({t_str})",
                                callback_data=f"cancel:{t.id}",
                            )
                        ]
                    )
                await message.answer(
                    "\n".join(lines),
                    parse_mode="Markdown",
                    reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
                )
                return
            else:
                query_desc = parsed.task_title or parsed.time_filter_str or "that"
                msg = (
                    f"⚠️ _{query_desc}_ se milta-julta koi active task nahi mila. Sab tasks dekhne ke liye `/tasks` bhejein."
                    if is_hinglish
                    else f"⚠️ No active task found matching: _{query_desc}_. Type `/tasks` to see all active tasks."
                )
                await message.answer(msg, parse_mode="Markdown")
                return

    # 5. Reschedule Task Intent
    if parsed.intent == "reschedule" and parsed.reschedule_new_time:
        new_sched_utc = parsed.reschedule_new_time.astimezone(timezone.utc)
        lead_mins = settings.effective_lead_time_minutes
        new_start_utc = new_sched_utc - timedelta(minutes=lead_mins)

        target_task_id = parsed.task_id
        if not target_task_id and parsed.task_title:
            tasks = await get_pending_tasks_for_user(user_id)
            candidates = [t for t in tasks if parsed.task_title.lower() in t.title.lower()]
            if len(candidates) == 1:
                target_task_id = candidates[0].id
            elif len(candidates) > 1:
                # Ambiguous
                tz = settings.get_tz()
                prompt_hdr = (
                    "⚠️ *Ek se zyada tasks match hue:* Kripya chunein kaunsa reschedule karna hai:\n"
                    if is_hinglish
                    else "⚠️ *Multiple tasks match:* Please select which task to reschedule:\n"
                )
                lines = [prompt_hdr]
                buttons = []
                for t in candidates:
                    sched_local = (
                        t.scheduled_at.astimezone(tz)
                        if t.scheduled_at.tzinfo
                        else t.scheduled_at.replace(tzinfo=timezone.utc).astimezone(tz)
                    )
                    t_str = sched_local.strftime("%a %I:%M %p")
                    buttons.append(
                        [
                            InlineKeyboardButton(
                                text=f"Reschedule #{t.id} ({t.title[:15]} - {t_str})",
                                callback_data=f"cancel:{t.id}",
                            )
                        ]
                    )
                await message.answer(
                    "\n".join(lines),
                    parse_mode="Markdown",
                    reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
                )
                return

        if target_task_id:
            updated = await update_task_schedule(
                task_id=target_task_id,
                new_scheduled_at=new_sched_utc,
                new_reminder_start_at=new_start_utc,
                telegram_user_id=user_id,
            )
            if updated:
                tz = settings.get_tz()
                new_time_str = parsed.reschedule_new_time.astimezone(tz).strftime(
                    "%a, %d %b at %I:%M %p"
                )
                if is_hinglish:
                    await message.answer(
                        f"🔄 *Timer Reschedule Ho Gaya!*\n\n"
                        f"📌 *{updated.title}* (ID: #{updated.id})\n"
                        f"⏰ *Naya Time:* `{new_time_str}`",
                        parse_mode="Markdown",
                    )
                else:
                    await message.answer(
                        f"🔄 *Task Rescheduled!*\n\n"
                        f"📌 *{updated.title}* (ID: #{updated.id})\n"
                        f"⏰ *New Scheduled Time:* `{new_time_str}`",
                        parse_mode="Markdown",
                    )
                return

        not_found_msg = (
            "⚠️ Reschedule karne ke liye task nahi mila. Apne tasks dekhne ke liye `/tasks` bhejein."
            if is_hinglish
            else "⚠️ Could not find the task to reschedule. Try `/tasks` to see your task list."
        )
        await message.answer(not_found_msg, parse_mode="Markdown")
        return

    # 6. Create Task Intent
    if parsed.intent == "create" and parsed.target_datetime and parsed.task_title:
        sched_dt = parsed.target_datetime
        sched_utc = (
            sched_dt.astimezone(timezone.utc)
            if sched_dt.tzinfo
            else sched_dt.replace(tzinfo=settings.get_tz()).astimezone(timezone.utc)
        )

        lead_mins = settings.effective_lead_time_minutes
        repeat_secs = settings.effective_repeat_interval_seconds
        reminder_start_utc = sched_utc - timedelta(minutes=lead_mins)

        # Create task in database
        task = await create_task(
            telegram_user_id=user_id,
            title=parsed.task_title,
            scheduled_at=sched_utc,
            reminder_start_at=reminder_start_utc,
            repeat_interval_seconds=repeat_secs,
            language=parsed.language,
        )

        tz = settings.get_tz()
        sched_local = sched_utc.astimezone(tz)
        lead_local = reminder_start_utc.astimezone(tz)

        date_str = sched_local.strftime("%A, %d %B %Y")
        time_str = sched_local.strftime("%I:%M %p").lstrip("0")
        lead_time_str = lead_local.strftime("%I:%M %p").lstrip("0")
        repeat_desc = f"{repeat_secs // 60} mins" if repeat_secs >= 60 else f"{repeat_secs}s"

        if is_hinglish:
            response_msg = (
                f"✅ *Timer Set Ho Gaya!*\n\n"
                f"📌 *{task.title}*\n"
                f"📅 *Date:* `{date_str}`\n"
                f"⏰ *Time:* `{time_str}`\n"
                f"🔔 *Pehla Alert:* `{lead_time_str}` ({lead_mins} min pehle)\n"
                f"🔁 *Repeat:* Har `{repeat_desc}` mein jab tak aap *[✅ DONE]* na dabayein\n\n"
                f"_(Task ID: #{task.id})_"
            )
        else:
            response_msg = (
                f"✅ *Reminder Set!*\n\n"
                f"📌 *{task.title}*\n"
                f"📅 *Date:* `{date_str}`\n"
                f"⏰ *Scheduled Time:* `{time_str}`\n"
                f"🔔 *First Reminder:* `{lead_time_str}` ({lead_mins} mins prior)\n"
                f"🔁 *Repeat:* Every `{repeat_desc}` until you press *[✅ DONE]*\n\n"
                f"_(Task ID: #{task.id})_"
            )

        await message.answer(
            response_msg,
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        InlineKeyboardButton(
                            text="✅ DONE",
                            callback_data=f"done:{task.id}",
                        ),
                        InlineKeyboardButton(
                            text="❌ Cancel",
                            callback_data=f"cancel:{task.id}",
                        ),
                    ]
                ]
            ),
        )
        return

    # Unknown / Error Fallback
    if is_hinglish:
        default_err = (
            "🤔 Mujhe yeh samajh nahi aaya.\n\n"
            "💡 *Aise bol kar dekhein:*\n"
            "• _Kal subah 9 baje gym jaana yaad dila dena_\n"
            "• _2 ghante baad paani peene ka timer set kar do_\n"
            "• _Aaj shaam 5 baje Rahul ko call karne ka reminder laga do_\n"
            "• `/tasks` se apne saare reminders dekhein"
        )
    else:
        default_err = (
            "🤔 I didn't quite understand that.\n\n"
            "💡 *Try saying:*\n"
            "• _Remind me tomorrow at 5 PM to call Rahul_\n"
            "• _Remind me at 8 tonight to go to the gym_\n"
            "• _Remind me in 2 hours to check the oven_\n"
            "• `/tasks` to see current reminders"
        )
    error_msg = parsed.error_message or default_err
    await message.answer(error_msg, parse_mode="Markdown")
