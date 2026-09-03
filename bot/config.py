import os
from typing import Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict
from dotenv import load_dotenv

# Load .env file if present
load_dotenv()


class Settings(BaseSettings):
    """Application configuration loaded from environment variables."""

    # Telegram Credentials & Security
    TELEGRAM_BOT_TOKEN: str = Field(default="", description="Telegram Bot Token from @BotFather")
    ALLOWED_TELEGRAM_USER_ID: int = Field(default=0, description="Your Telegram User ID from @userinfobot")

    # Timezone Configuration
    TIMEZONE: str = Field(default="Asia/Kolkata", description="Timezone for reminder calculations")

    # Database Configuration
    DATABASE_URL: str = Field(
        default="sqlite+aiosqlite:///reminders.db",
        description="Async database connection string (SQLite or PostgreSQL)",
    )

    # Core Reminder Behavior Settings
    REMINDER_LEAD_TIME_MINUTES: int = Field(
        default=15, description="Minutes before scheduled time to start sending reminders"
    )
    REMINDER_REPEAT_INTERVAL_SECONDS: int = Field(
        default=300, description="Seconds between repeating reminders (default 300 = 5 min)"
    )

    # Optional Webhook & Cloud Settings
    WEBHOOK_URL: Optional[str] = Field(default=None, description="Public URL for Telegram Webhook")
    WEBHOOK_SECRET: Optional[str] = Field(default=None, description="Secret token for Telegram webhook validation")
    CRON_SECRET: Optional[str] = Field(default=None, description="Secret key to authorize /cron/tick requests")
    PORT: int = Field(default=8080, description="Web server port")
    HOST: str = Field(default="0.0.0.0", description="Web server host")

    # Optional AI Parsing Key (Google Gemini Flash free tier)
    GEMINI_API_KEY: Optional[str] = Field(default=None, description="Optional Google Gemini API key for advanced NLP")
    GEMINI_MODEL: str = Field(default="gemini-2.5-flash", description="Gemini model name for structured NLP")

    # Test / Debug Mode
    TEST_MODE: bool = Field(default=False, description="Fast test mode (1 min lead, 10s repeat)")

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    def get_tz(self) -> ZoneInfo:
        """Returns the configured ZoneInfo timezone object."""
        try:
            return ZoneInfo(self.TIMEZONE)
        except (ZoneInfoNotFoundError, Exception):
            return ZoneInfo("Asia/Kolkata")

    @property
    def effective_lead_time_minutes(self) -> int:
        """In TEST_MODE, returns 1 minute, otherwise configured lead time."""
        return 1 if self.TEST_MODE else self.REMINDER_LEAD_TIME_MINUTES

    @property
    def effective_repeat_interval_seconds(self) -> int:
        """In TEST_MODE, returns 10 seconds, otherwise configured repeat interval."""
        return 10 if self.TEST_MODE else self.REMINDER_REPEAT_INTERVAL_SECONDS


# Global settings instance
settings = Settings()
