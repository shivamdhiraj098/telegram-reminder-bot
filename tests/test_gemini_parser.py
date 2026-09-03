from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch
import pytest

from bot.config import settings
from bot.parser import (
    ParsedTaskIntent,
    parse_natural_language_intent,
    parse_natural_language_intent_async,
    parse_with_gemini_sync,
)


@pytest.mark.asyncio
async def test_parser_without_gemini_key():
    """Ensure parser works 100% deterministically when GEMINI_API_KEY is not set."""
    settings.GEMINI_API_KEY = None
    res = await parse_natural_language_intent_async("Remind me tomorrow at 5 PM to call Rahul")
    assert res.intent == "create"
    assert "rahul" in res.task_title.lower()
    assert res.target_datetime is not None


@pytest.mark.asyncio
async def test_parser_with_gemini_multi_task_sentence():
    """Ensure multiple tasks in a single line are parsed by Gemini into batch_create."""
    mock_gemini_json = """{
        "intent": "batch_create",
        "tasks": [
            {"title": "Call Rahul", "target_iso": "2026-09-03T16:00:00"},
            {"title": "Send Invoice", "target_iso": "2026-09-03T18:00:00"}
        ]
    }"""

    mock_response = MagicMock()
    mock_response.text = mock_gemini_json

    mock_client = MagicMock()
    mock_client.models.generate_content.return_value = mock_response

    settings.GEMINI_API_KEY = "test_gemini_key_123"

    with patch("google.genai.Client", return_value=mock_client):
        res = await parse_natural_language_intent_async(
            "Remind me to call Rahul at 4 PM and send the invoice at 6 PM"
        )
        assert res.intent == "batch_create"
        assert len(res.batch_tasks) == 2
        assert res.batch_tasks[0].task_title == "Call Rahul"
        assert res.batch_tasks[1].task_title == "Send Invoice"

    settings.GEMINI_API_KEY = None


@pytest.mark.asyncio
async def test_parser_gemini_fallback_on_unrecognized_text():
    """When deterministic regex returns unknown, Gemini acts as intelligent fallback."""
    mock_gemini_json = """{
        "intent": "create",
        "tasks": [
            {"title": "Pack Bags For Flight", "target_iso": "2026-09-04T18:45:00"}
        ]
    }"""

    mock_response = MagicMock()
    mock_response.text = mock_gemini_json

    mock_client = MagicMock()
    mock_client.models.generate_content.return_value = mock_response

    settings.GEMINI_API_KEY = "test_gemini_key_123"

    with patch("google.genai.Client", return_value=mock_client):
        # A conversational phrasing that regex might miss
        res = await parse_natural_language_intent_async(
            "Hey assistant, I have a flight tomorrow evening at 6:45 PM, please remind me to pack bags"
        )
        assert res.intent == "create"
        assert "pack bags" in res.task_title.lower()
        assert res.target_datetime is not None

    settings.GEMINI_API_KEY = None


@pytest.mark.asyncio
async def test_parser_graceful_fallback_on_gemini_error():
    """If Gemini API throws an exception or network error, fallback gracefully without crashing."""
    settings.GEMINI_API_KEY = "test_gemini_key_123"

    mock_client = MagicMock()
    mock_client.models.generate_content.side_effect = RuntimeError("Quota exceeded or network timeout")

    with patch("google.genai.Client", return_value=mock_client):
        res = await parse_natural_language_intent_async(
            "Remind me tomorrow at 5 PM to call Rahul"
        )
        # Even with Gemini throwing an error, the deterministic parser handles it seamlessly!
        assert res.intent == "create"
        assert "rahul" in res.task_title.lower()

    settings.GEMINI_API_KEY = None


@pytest.mark.asyncio
async def test_parser_graceful_fallback_on_invalid_json():
    """If Gemini returns malformed non-JSON text, fallback safely."""
    settings.GEMINI_API_KEY = "test_gemini_key_123"

    mock_response = MagicMock()
    mock_response.text = "Sorry, I am unable to process that."

    mock_client = MagicMock()
    mock_client.models.generate_content.return_value = mock_response

    with patch("google.genai.Client", return_value=mock_client):
        res = await parse_natural_language_intent_async("Hello there")
        # Should gracefully return unknown or help without crashing
        assert res.intent in ["help", "unknown"]

    settings.GEMINI_API_KEY = None
