from unittest.mock import AsyncMock, patch
import pytest
from httpx import ASGITransport, AsyncClient
from bot.config import settings
from bot.web_app import app


@pytest.mark.asyncio
async def test_health_endpoint():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        response = await ac.get("/health")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "healthy"
        assert data["timezone"] == settings.TIMEZONE


@pytest.mark.asyncio
async def test_cron_tick_security_unauthorized():
    settings.CRON_SECRET = "super_secret_cron_123"
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        # Calling without secret should return 401 Unauthorized
        response = await ac.get("/cron/tick")
        assert response.status_code == 401

        # Calling with invalid secret should return 401
        response_invalid = await ac.get("/cron/tick?secret=wrong_secret")
        assert response_invalid.status_code == 401

        # Calling with correct secret should return 200 OK
        with patch("bot.web_app.check_and_send_due_reminders", new=AsyncMock(return_value=2)):
            response_valid = await ac.get("/cron/tick?secret=super_secret_cron_123")
            assert response_valid.status_code == 200
            assert response_valid.json()["status"] == "ok"
            assert response_valid.json()["reminders_sent"] == 2

    settings.CRON_SECRET = None
