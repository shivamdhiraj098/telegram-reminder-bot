import argparse
import asyncio
import logging
import sys
import uvicorn
from aiogram import Bot, Dispatcher

from bot.config import settings
from bot.database import engine, init_db
from bot.reminder_engine import run_reminder_scheduler_loop
from bot.telegram_handlers import router
from bot.web_app import app

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)
logger = logging.getLogger("telegram_reminder_bot")


async def run_polling_mode() -> None:
    """Run the bot in local/worker mode using long polling and an internal scheduler task."""
    logger.info("Initializing database...")
    await init_db()

    if not settings.TELEGRAM_BOT_TOKEN:
        logger.error(
            "TELEGRAM_BOT_TOKEN is not configured! Please set TELEGRAM_BOT_TOKEN in your .env file."
        )
        sys.exit(1)

    bot = Bot(token=settings.TELEGRAM_BOT_TOKEN)
    dp = Dispatcher()
    dp.include_router(router)

    # Clear any old webhook to allow polling
    await bot.delete_webhook(drop_pending_updates=True)
    logger.info("Deleted any existing webhook. Bot running in POLLING mode.")

    # Start background reminder scheduler loop
    scheduler_task = asyncio.create_task(run_reminder_scheduler_loop(bot, interval_seconds=5))

    try:
        logger.info(f"Bot started! Timezone: {settings.TIMEZONE}, User ID: {settings.ALLOWED_TELEGRAM_USER_ID}")
        await dp.start_polling(bot)
    finally:
        logger.info("Stopping bot and background tasks...")
        scheduler_task.cancel()
        try:
            await scheduler_task
        except asyncio.CancelledError:
            pass
        if bot.session:
            await bot.session.close()
        await engine.dispose()
        logger.info("Bot stopped successfully.")


def run_webhook_mode() -> None:
    """Run the FastAPI web server for webhook and cron-triggered execution."""
    logger.info(f"Starting Webhook / Cloud server on {settings.HOST}:{settings.PORT}...")
    uvicorn.run(app, host=settings.HOST, port=settings.PORT, log_level="info")


def main() -> None:
    parser = argparse.ArgumentParser(description="Personal Telegram Reminder Assistant")
    parser.add_argument(
        "--mode",
        choices=["polling", "webhook"],
        default="polling",
        help="Execution mode: 'polling' for local/worker, 'webhook' for cloud serverless",
    )
    args = parser.parse_args()

    # If WEBHOOK_URL is set in environment, default to webhook mode
    mode = "webhook" if settings.WEBHOOK_URL else args.mode

    if mode == "webhook":
        run_webhook_mode()
    else:
        asyncio.run(run_polling_mode())


if __name__ == "__main__":
    main()
