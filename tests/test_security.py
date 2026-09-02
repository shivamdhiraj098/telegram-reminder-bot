from unittest.mock import AsyncMock, MagicMock
import pytest
from aiogram.types import Message, User

from bot.config import settings
from bot.telegram_handlers import AllowedUserMiddleware


@pytest.mark.asyncio
async def test_allowed_user_middleware():
    middleware = AllowedUserMiddleware()

    # Set allowed user ID
    settings.ALLOWED_TELEGRAM_USER_ID = 111222333

    # Authorized user
    authorized_user = User(id=111222333, is_bot=False, first_name="Owner")
    mock_message_auth = MagicMock(spec=Message)
    mock_handler_auth = AsyncMock(return_value="success")

    res_auth = await middleware(
        mock_handler_auth,
        mock_message_auth,
        {"event_from_user": authorized_user},
    )
    assert res_auth == "success"
    assert mock_handler_auth.call_count == 1

    # Unauthorized user
    unauthorized_user = User(id=999888777, is_bot=False, first_name="Stranger")
    mock_message_unauth = MagicMock(spec=Message)
    mock_message_unauth.answer = AsyncMock()
    mock_handler_unauth = AsyncMock(return_value="success")

    res_unauth = await middleware(
        mock_handler_unauth,
        mock_message_unauth,
        {"event_from_user": unauthorized_user},
    )
    # Handler should NOT be called
    assert res_unauth is None
    assert mock_handler_unauth.call_count == 0
    # User should receive Access Denied message
    assert mock_message_unauth.answer.call_count == 1
    call_args = mock_message_unauth.answer.call_args[0][0]
    assert "Access Denied" in call_args
