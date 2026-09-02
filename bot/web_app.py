import logging
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Optional
from aiogram import Bot, Dispatcher
from aiogram.types import Update
from fastapi import FastAPI, Header, HTTPException, Query, Request, Response, status

from bot.config import settings
from bot.database import engine, init_db
from bot.reminder_engine import check_and_send_due_reminders
from bot.telegram_handlers import router

logger = logging.getLogger(__name__)

# Global bot and dispatcher instances
bot: Optional[Bot] = None
dp: Optional[Dispatcher] = None


def get_bot() -> Bot:
    global bot
    if bot is None:
        token = settings.TELEGRAM_BOT_TOKEN or "123456789:AABBCcDdEeFfGgHhIiJjKkLlMmNnOoPpQq"
        bot = Bot(token=token)
    return bot


def get_dispatcher() -> Dispatcher:
    global dp
    if dp is None:
        dp = Dispatcher()
        dp.include_router(router)
    return dp


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application startup and shutdown management."""
    logger.info("Initializing application resources...")
    await init_db()

    current_bot = get_bot()
    _ = get_dispatcher()

    # Set webhook if configured
    if settings.WEBHOOK_URL:
        webhook_path = f"{settings.WEBHOOK_URL.rstrip('/')}/webhook"
        logger.info(f"Setting Telegram webhook to: {webhook_path}")
        await current_bot.set_webhook(
            url=webhook_path,
            secret_token=settings.WEBHOOK_SECRET or None,
            drop_pending_updates=True,
        )

    yield

    logger.info("Shutting down application resources...")
    if current_bot.session:
        await current_bot.session.close()
    await engine.dispose()


app = FastAPI(
    title="Telegram Reminder Assistant",
    description="Zero-cost personal reminder bot with repeated alert loops",
    version="1.0.0",
    lifespan=lifespan,
)


@app.get("/health")
@app.get("/")
async def health_check():
    """Health check endpoint to verify uptime and configuration."""
    tz = settings.get_tz()
    return {
        "status": "healthy",
        "service": "Personal Telegram Reminder Assistant",
        "timezone": settings.TIMEZONE,
        "current_time": datetime.now(tz).strftime("%Y-%m-%d %I:%M:%S %p %Z"),
        "test_mode": settings.TEST_MODE,
        "lead_time_mins": settings.effective_lead_time_minutes,
        "repeat_interval_secs": settings.effective_repeat_interval_seconds,
    }


@app.post("/webhook")
async def telegram_webhook(
    request: Request,
    x_telegram_bot_api_secret_token: Optional[str] = Header(None),
):
    """Receive and process incoming updates pushed from Telegram."""
    if settings.WEBHOOK_SECRET and x_telegram_bot_api_secret_token != settings.WEBHOOK_SECRET:
        logger.warning("Rejected webhook call with invalid secret token")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid secret token",
        )

    try:
        data = await request.json()
        current_bot = get_bot()
        current_dp = get_dispatcher()
        update = Update.model_validate(data, context={"bot": current_bot})
        await current_dp.feed_update(current_bot, update)
        return Response(status_code=status.HTTP_200_OK)
    except Exception as e:
        logger.error(f"Error handling webhook update: {e}", exc_info=True)
        return Response(status_code=status.HTTP_200_OK)


@app.get("/cron/tick")
@app.post("/cron/tick")
async def cron_tick(secret: Optional[str] = Query(None)):
    """Scheduled cron endpoint for serverless environments (cron-job.org / GitHub Actions).

    Wakes up the reminder engine, evaluates due tasks, and dispatches reminders.
    """
    if settings.CRON_SECRET and secret != settings.CRON_SECRET:
        logger.warning("Rejected unauthorized /cron/tick invocation")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid cron secret",
        )

    current_bot = get_bot()
    try:
        sent_count = await check_and_send_due_reminders(current_bot)
        return {
            "status": "ok",
            "reminders_sent": sent_count,
            "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        }
    except Exception as e:
        logger.error(f"Error during cron reminder check: {e}", exc_info=True)
        return {
            "status": "error",
            "error": str(e),
            "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        }
