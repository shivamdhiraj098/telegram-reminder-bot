import logging
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Optional
from aiogram import Bot, Dispatcher
from aiogram.types import BotCommand, Update
from fastapi import FastAPI, Header, HTTPException, Query, Request, Response, status
from sqlalchemy import text

from bot.config import settings
from bot.database import engine, init_db, async_session_factory
from bot.reminder_engine import check_and_send_due_reminders
from bot.telegram_handlers import router

logger = logging.getLogger(__name__)

# Global bot, dispatcher, and cron tracking instances
bot: Optional[Bot] = None
dp: Optional[Dispatcher] = None
last_cron_tick_at: Optional[datetime] = None
total_cron_ticks: int = 0


def get_bot() -> Bot:
    global bot
    if bot is None:
        token = settings.TELEGRAM_BOT_TOKEN or "000000000:TEST_MOCK_FALLBACK_TOKEN_NOT_REAL"
        bot = Bot(token=token)
    return bot


def get_dispatcher() -> Dispatcher:
    global dp
    if dp is None:
        dp = Dispatcher()
        dp.include_router(router)
    return dp


def get_normalized_webhook_path() -> Optional[str]:
    """Ensure webhook URL is clean and ends with /webhook."""
    if not settings.WEBHOOK_URL:
        return None
    clean = settings.WEBHOOK_URL.strip().rstrip("/")
    return clean if clean.endswith("/webhook") else f"{clean}/webhook"


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application startup and shutdown management."""
    logger.info("Initializing application resources...")
    try:
        await init_db()
        logger.info("Database schema initialized successfully.")
    except Exception as e:
        logger.error(f"Database initialization warning (will retry on demand): {e}", exc_info=True)

    current_bot = get_bot()
    _ = get_dispatcher()

    # Automatically set Telegram webhook if WEBHOOK_URL is configured
    webhook_path = get_normalized_webhook_path()
    if webhook_path and settings.TELEGRAM_BOT_TOKEN:
        try:
            logger.info(f"Setting Telegram webhook to: {webhook_path}")
            await current_bot.set_webhook(
                url=webhook_path,
                secret_token=settings.WEBHOOK_SECRET or None,
                drop_pending_updates=False,
            )
            logger.info("Telegram webhook registered successfully.")
            await current_bot.set_my_commands(
                [
                    BotCommand(command="tasks", description="📋 View all pending reminders"),
                    BotCommand(command="test", description="🧪 Quick 1-minute test reminder"),
                    BotCommand(command="help", description="💡 Help & examples"),
                    BotCommand(command="start", description="🔄 Show welcome & configuration"),
                ]
            )
            logger.info("Telegram bot menu commands registered.")
        except Exception as e:
            logger.error(f"Failed to register Telegram webhook on startup: {e}", exc_info=True)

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
    webhook_path = get_normalized_webhook_path()
    return {
        "status": "healthy",
        "service": "Personal Telegram Reminder Assistant",
        "timezone": settings.TIMEZONE,
        "current_time": datetime.now(tz).strftime("%Y-%m-%d %I:%M:%S %p %Z"),
        "webhook_configured": bool(webhook_path),
        "bot_token_configured": bool(settings.TELEGRAM_BOT_TOKEN),
        "allowed_user_id_configured": bool(settings.ALLOWED_TELEGRAM_USER_ID),
    }


@app.get("/debug")
async def debug_endpoint():
    """Diagnostic endpoint to inspect database connection and Telegram webhook status."""
    current_bot = get_bot()

    # 1. Test Database connection
    db_status = "unknown"
    db_error = None
    try:
        async with async_session_factory() as session:
            res = await session.execute(text("SELECT 1"))
            val = res.scalar()
            db_status = "connected (healthy)" if val == 1 else "unexpected response"
    except Exception as e:
        db_status = "connection failed"
        db_error = str(e)

    # 2. Check Telegram Webhook Info directly from Telegram
    telegram_info = {}
    if settings.TELEGRAM_BOT_TOKEN:
        try:
            info = await current_bot.get_webhook_info()
            telegram_info = {
                "registered_url": info.url,
                "has_custom_certificate": info.has_custom_certificate,
                "pending_update_count": info.pending_update_count,
                "last_error_date": (
                    datetime.fromtimestamp(info.last_error_date, tz=timezone.utc).isoformat()
                    if info.last_error_date
                    else None
                ),
                "last_error_message": info.last_error_message,
                "max_connections": info.max_connections,
                "ip_address": info.ip_address,
            }
        except Exception as e:
            telegram_info = {"error": f"Failed to query Telegram getWebhookInfo: {e}"}
    else:
        telegram_info = {"error": "TELEGRAM_BOT_TOKEN is not configured"}

    return {
        "service_status": "online",
        "environment": {
            "timezone": settings.TIMEZONE,
            "webhook_url_env": settings.WEBHOOK_URL,
            "normalized_webhook_path": get_normalized_webhook_path(),
            "allowed_user_id": settings.ALLOWED_TELEGRAM_USER_ID,
            "bot_token_present": bool(settings.TELEGRAM_BOT_TOKEN),
        },
        "database": {
            "status": db_status,
            "error": db_error,
        },
        "cron": {
            "total_ticks_received": total_cron_ticks,
            "last_tick_at_utc": last_cron_tick_at.isoformat() if last_cron_tick_at else None,
            "cron_secret_enforced": bool(settings.CRON_SECRET),
        },
        "gemini": {
            "api_key_configured": bool(settings.GEMINI_API_KEY),
            "model": settings.GEMINI_MODEL,
        },
        "telegram_webhook_live_status": telegram_info,
    }


@app.get("/register-webhook")
async def register_webhook_endpoint():
    """Manual 1-click endpoint to register or refresh the webhook with Telegram."""
    webhook_path = get_normalized_webhook_path()
    if not webhook_path:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="WEBHOOK_URL is not set in environment variables.",
        )
    if not settings.TELEGRAM_BOT_TOKEN:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="TELEGRAM_BOT_TOKEN is not set in environment variables.",
        )

    current_bot = get_bot()
    try:
        await current_bot.set_webhook(
            url=webhook_path,
            secret_token=settings.WEBHOOK_SECRET or None,
            drop_pending_updates=False,
        )
        await current_bot.set_my_commands(
            [
                BotCommand(command="tasks", description="📋 View all pending reminders"),
                BotCommand(command="test", description="🧪 Quick 1-minute test reminder"),
                BotCommand(command="help", description="💡 Help & examples"),
                BotCommand(command="start", description="🔄 Show welcome & configuration"),
            ]
        )
        info = await current_bot.get_webhook_info()
        return {
            "status": "success",
            "message": "Webhook successfully registered with Telegram!",
            "registered_url": info.url,
            "pending_updates": info.pending_update_count,
        }
    except Exception as e:
        logger.error(f"Failed to set webhook: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Telegram API error while setting webhook: {e}",
        )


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
        logger.info(f"Incoming Telegram webhook update ID: {data.get('update_id')}")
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

    global last_cron_tick_at, total_cron_ticks
    last_cron_tick_at = datetime.now(timezone.utc)
    total_cron_ticks += 1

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
