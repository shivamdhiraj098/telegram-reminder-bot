import logging
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import List, Optional, Tuple
from zoneinfo import ZoneInfo
import dateparser
from dateparser.search import search_dates
from bot.config import settings

logger = logging.getLogger(__name__)


@dataclass
class ParsedTaskIntent:
    """Represents the parsed outcome of a user's natural language input."""

    intent: str  # "create", "batch_create", "list", "cancel", "reschedule", "help", "unknown"
    task_title: Optional[str] = None
    target_datetime: Optional[datetime] = None
    target_date_filter: Optional[date] = None
    task_id: Optional[int] = None
    reschedule_new_time: Optional[datetime] = None
    raw_text: str = ""
    error_message: Optional[str] = None
    batch_tasks: List["ParsedTaskIntent"] = field(default_factory=list)
    time_filter_str: Optional[str] = None


TIME_PATTERN_IN = re.compile(
    r"\bin\s+(\d+)\s*(mins?|minutes?|hours?|hrs?|days?|secs?|seconds?)\b",
    re.IGNORECASE,
)


def _get_now(tz: Optional[ZoneInfo] = None) -> datetime:
    """Return current datetime in the configured timezone."""
    if tz is None:
        tz = settings.get_tz()
    return datetime.now(tz)


def parse_relative_time(text: str, now: datetime) -> Optional[Tuple[datetime, str]]:
    """Check for 'in X minutes/hours/seconds' expressions and return (datetime, matched_substr)."""
    match = TIME_PATTERN_IN.search(text)
    if match:
        amount = int(match.group(1))
        unit = match.group(2).lower()
        if "sec" in unit:
            target = now + timedelta(seconds=amount)
        elif "min" in unit:
            target = now + timedelta(minutes=amount)
        elif "hour" in unit or "hr" in unit:
            target = now + timedelta(hours=amount)
        elif "day" in unit:
            target = now + timedelta(days=amount)
        else:
            return None
        return target, match.group(0)
    return None


def clean_task_title(raw_text: str, matched_time_substrings: list[str]) -> str:
    """Remove reminder trigger keywords and extracted time tokens to leave only the clean task title."""
    clean = raw_text

    # Remove matched time substrings
    for sub in matched_time_substrings:
        clean = re.sub(re.escape(sub), "", clean, flags=re.IGNORECASE)

    # Remove leading common prefixes
    prefixes = [
        r"^(?:please\s+)?remind\s+me\s+(?:to\s+|that\s+|about\s+)?",
        r"^(?:please\s+)?set\s+a\s+reminder\s+(?:to\s+|for\s+)?",
        r"^(?:please\s+)?create\s+a\s+reminder\s+(?:to\s+|for\s+)?",
        r"^(?:please\s+)?add\s+(?:a\s+)?task\s+(?:to\s+)?",
        r"^reminder\s+(?:to\s+|for\s+)?",
        r"^to\s+",
    ]
    for p in prefixes:
        clean = re.sub(p, "", clean.strip(), flags=re.IGNORECASE)

    # Remove trailing/leading fluff
    clean = re.sub(r"^(?:at|on|for|to)\s+", "", clean.strip(), flags=re.IGNORECASE)
    clean = re.sub(r"\s+(?:at|on|for|to)$", "", clean.strip(), flags=re.IGNORECASE)
    clean = re.sub(r"\s+", " ", clean).strip()

    if clean:
        clean = clean[0].upper() + clean[1:]
    return clean or "Untitled Reminder"


def parse_date_time_string(time_str: str, tz: ZoneInfo, now: datetime) -> Optional[datetime]:
    """Parse natural date/time string with timezone awareness."""
    date_settings = {
        "TIMEZONE": settings.TIMEZONE,
        "TO_TIMEZONE": settings.TIMEZONE,
        "RETURN_AS_TIMEZONE_AWARE": True,
        "PREFER_DATES_FROM": "future",
        "RELATIVE_BASE": now,
    }

    normalized_str = time_str.strip()

    # Handle "at 8 tonight" or "tonight at 8" or "8 tonight"
    if "tonight" in normalized_str.lower():
        # Look for hour number
        match_hour = re.search(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b", normalized_str, re.IGNORECASE)
        if match_hour:
            h = int(match_hour.group(1))
            m = int(match_hour.group(2) or 0)
            ampm = match_hour.group(3)
            if not ampm and h < 12:
                h += 12
            elif ampm and ampm.lower() == "pm" and h < 12:
                h += 12
            # Target is today at h:m
            dt = now.replace(hour=h, minute=m, second=0, microsecond=0)
            return dt

    dt = dateparser.parse(normalized_str, settings=date_settings)
    if dt is not None:
        if dt < now and (now - dt).total_seconds() > 60:
            if "today" not in time_str.lower() and "yesterday" not in time_str.lower():
                dt = dt + timedelta(days=1)
        return dt
    return None


def parse_batch_lines(text: str) -> Optional[ParsedTaskIntent]:
    """Check if message contains multi-line batch tasks (e.g. Tomorrow:\n9 AM call Rahul\n11 AM submit report)."""
    lines = [line.strip() for line in text.strip().split("\n") if line.strip()]
    if len(lines) < 2:
        return None

    first_line = lines[0].rstrip(":")
    global_day_prefix = ""
    if re.match(r"^(?:remind\s+me\s+)?(today|tonight|tomorrow|monday|tuesday|wednesday|thursday|friday|saturday|sunday)$", first_line, re.IGNORECASE):
        global_day_prefix = first_line + " "
        task_lines = lines[1:]
    else:
        task_lines = lines

    batch_tasks: List[ParsedTaskIntent] = []
    for line in task_lines:
        clean_line = re.sub(r"^(?:\d+[\.\)]|\-|\*)\s*", "", line).strip()
        full_line = f"{global_day_prefix}{clean_line}".strip()
        parsed_item = _parse_single_task(full_line)
        if parsed_item.intent == "create" and parsed_item.target_datetime and parsed_item.task_title:
            batch_tasks.append(parsed_item)

    if len(batch_tasks) >= 2:
        return ParsedTaskIntent(
            intent="batch_create",
            batch_tasks=batch_tasks,
            raw_text=text,
        )
    return None


def _parse_single_task(trimmed: str) -> ParsedTaskIntent:
    """Internal helper to parse a single line or command into a task intent."""
    tz = settings.get_tz()
    now = _get_now(tz)

    # 1. Check for Help / Info intent
    if trimmed.lower() in ["/start", "/help", "help", "what can you do?", "how to use"]:
        return ParsedTaskIntent(intent="help", raw_text=trimmed)

    # 2. Check for List / Show tasks intent
    list_match = re.search(
        r"^(?:/tasks|/list|show|list|get|view|what do i have|my tasks|what are my tasks|what's next|upcoming)\b",
        trimmed,
        re.IGNORECASE,
    )
    if list_match and not re.search(r"\bremind\b", trimmed, re.IGNORECASE):
        target_filter = None
        if "tomorrow" in trimmed.lower():
            target_filter = (now + timedelta(days=1)).date()
        elif "today" in trimmed.lower() or "tonight" in trimmed.lower():
            target_filter = now.date()

        return ParsedTaskIntent(
            intent="list",
            target_date_filter=target_filter,
            raw_text=trimmed,
        )

    # 3. Check for Cancel / Delete intent
    cancel_match = re.search(
        r"^(?:/cancel|cancel|delete|remove|stop)\s*(?:task\s+|reminder\s+|my\s+)?(.*)",
        trimmed,
        re.IGNORECASE,
    )
    if cancel_match and not re.search(r"\bremind\b", trimmed, re.IGNORECASE):
        target_str = cancel_match.group(1).strip()
        id_match = re.match(r"#?(\d+)", target_str)
        task_id = int(id_match.group(1)) if id_match else None

        time_filter = None
        time_match = re.search(r"\b(\d{1,2}(?::\d{2})?\s*(?:am|pm)?)\b", target_str, re.IGNORECASE)
        if time_match and not task_id:
            time_filter = time_match.group(0).strip()
            target_str = re.sub(re.escape(time_filter), "", target_str).strip()

        target_str = re.sub(r"\b(task|reminder|the|my)\b", "", target_str, flags=re.IGNORECASE).strip()

        return ParsedTaskIntent(
            intent="cancel",
            task_id=task_id,
            task_title=target_str if not task_id else None,
            time_filter_str=time_filter,
            raw_text=trimmed,
        )

    # 4. Check for Reschedule / Move intent
    resched_match = re.search(
        r"^(?:/reschedule|move|reschedule|change|postpone|shift)\s+(?:task\s+|reminder\s+|my\s+)?(.*?)\s+(?:to|at|for)\s+(.*)$",
        trimmed,
        re.IGNORECASE,
    )
    if resched_match:
        task_ref = resched_match.group(1).strip()
        new_time_str = resched_match.group(2).strip()
        new_dt = parse_date_time_string(new_time_str, tz, now)
        id_match = re.search(r"#?(\d+)", task_ref)
        task_id = int(id_match.group(1)) if id_match else None
        clean_ref = re.sub(r"#?\d+", "", task_ref).strip()
        return ParsedTaskIntent(
            intent="reschedule",
            task_id=task_id,
            task_title=clean_ref if not task_id else None,
            reschedule_new_time=new_dt,
            raw_text=trimmed,
        )

    # 5. Parse Create Reminder intent
    # A. Check relative time first (e.g. "in 2 hours", "in 15 mins")
    rel_result = parse_relative_time(trimmed, now)
    if rel_result:
        target_dt, time_substr = rel_result
        clean_title = clean_task_title(trimmed, [time_substr])
        return ParsedTaskIntent(
            intent="create",
            task_title=clean_title,
            target_datetime=target_dt,
            raw_text=trimmed,
        )

    # B. Check complex time expressions
    # Specific patterns:
    # Pattern 1: "at 8 tonight" or "8 tonight" or "tonight at 8"
    tonight_match = re.search(
        r"\b(?:at\s+)?(\d{1,2}(?::\d{2})?)\s*(?:tonight|in the evening)\b|\b(?:tonight|this evening)\s+(?:at\s+)?(\d{1,2}(?::\d{2})?)\b",
        trimmed,
        re.IGNORECASE,
    )
    if tonight_match:
        matched_str = tonight_match.group(0)
        dt = parse_date_time_string(matched_str, tz, now)
        if dt:
            clean_title = clean_task_title(trimmed, [matched_str])
            return ParsedTaskIntent(
                intent="create",
                task_title=clean_title,
                target_datetime=dt,
                raw_text=trimmed,
            )

    # Pattern 2: "tomorrow at 5 PM", "today at 3 PM", "next Monday at 10 AM"
    day_time_match = re.search(
        r"\b(today|tonight|tomorrow|next\s+\w+|on\s+\w+|\d{1,2}(?:st|nd|rd|th)?\s+\w+)\s+(?:at\s+)?(\d{1,2}(?::\d{2})?\s*(?:am|pm)?)\b|\b(?:at\s+)?(\d{1,2}(?::\d{2})?\s*(?:am|pm))\s+(today|tomorrow|tonight|on\s+\w+)\b",
        trimmed,
        re.IGNORECASE,
    )
    if day_time_match:
        matched_str = day_time_match.group(0)
        dt = parse_date_time_string(matched_str, tz, now)
        if dt:
            clean_title = clean_task_title(trimmed, [matched_str])
            return ParsedTaskIntent(
                intent="create",
                task_title=clean_title,
                target_datetime=dt,
                raw_text=trimmed,
            )

    # Pattern 3: general "at 5 PM" or "5:30 PM"
    time_only_match = re.search(
        r"\b(?:at\s+)?(\d{1,2}(?::\d{2})?\s*(?:am|pm))\b",
        trimmed,
        re.IGNORECASE,
    )
    if time_only_match:
        matched_str = time_only_match.group(0)
        dt = parse_date_time_string(matched_str, tz, now)
        if dt:
            clean_title = clean_task_title(trimmed, [matched_str])
            return ParsedTaskIntent(
                intent="create",
                task_title=clean_title,
                target_datetime=dt,
                raw_text=trimmed,
            )

    # C. Fallback: try search_dates
    try:
        search_res = search_dates(
            trimmed,
            settings={
                "TIMEZONE": settings.TIMEZONE,
                "TO_TIMEZONE": settings.TIMEZONE,
                "RETURN_AS_TIMEZONE_AWARE": True,
                "PREFER_DATES_FROM": "future",
                "RELATIVE_BASE": now,
            },
        )
        if search_res:
            matched_str, parsed_dt = search_res[0]
            if parsed_dt < now and (now - parsed_dt).total_seconds() > 60:
                if "today" not in matched_str.lower() and "yesterday" not in matched_str.lower():
                    parsed_dt = parsed_dt + timedelta(days=1)
            clean_title = clean_task_title(trimmed, [matched_str])
            return ParsedTaskIntent(
                intent="create",
                task_title=clean_title,
                target_datetime=parsed_dt,
                raw_text=trimmed,
            )
    except Exception as e:
        logger.debug(f"search_dates fallback encountered error: {e}")

    # Fallback for unrecognized intent
    return ParsedTaskIntent(
        intent="unknown",
        raw_text=trimmed,
        error_message=(
            "Could not detect the date and time for this reminder.\n\n"
            "💡 *Try formats like:*\n"
            "• _Remind me tomorrow at 5 PM to call Rahul_\n"
            "• _Remind me in 2 hours to check the oven_\n"
            "• _Remind me at 8 tonight to go to the gym_\n"
            "• _Tomorrow at 3 PM remind me to send the invoice_"
        ),
    )


def parse_natural_language_intent(text: str) -> ParsedTaskIntent:
    """Main deterministic entry point: supports both batch multi-line messages and single commands."""
    trimmed = text.strip()
    if not trimmed:
        return ParsedTaskIntent(
            intent="help",
            raw_text=text,
            error_message="Please provide a message or reminder request.",
        )

    # Check for batch multi-line input first
    batch_res = parse_batch_lines(trimmed)
    if batch_res is not None:
        return batch_res

    return _parse_single_task(trimmed)


def parse_with_gemini_sync(
    text: str,
    now: datetime,
    tz_name: str,
    api_key: str,
    model_name: str = "gemini-2.5-flash",
) -> Optional[ParsedTaskIntent]:
    """Synchronous worker that calls Google Gemini Flash to extract structured reminder data."""
    if not api_key:
        return None

    try:
        import json
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=api_key)
        current_str = now.strftime("%Y-%m-%d %H:%M:%S")
        prompt = (
            f"You are a helpful, precise reminder extractor assistant.\n"
            f"Current datetime: {current_str} ({tz_name})\n"
            f"Current day of week: {now.strftime('%A')}\n\n"
            f"Analyze the following user message: \"{text}\"\n\n"
            f"Extract scheduled tasks and user intent. Return a JSON object with this EXACT structure:\n"
            f"{{\n"
            f'  "intent": "create" | "batch_create" | "list" | "cancel" | "reschedule" | "help" | "unknown",\n'
            f'  "tasks": [\n'
            f'    {{\n'
            f'      "title": "Clean task title (capitalized, remove time words)",\n'
            f'      "target_iso": "YYYY-MM-DDTHH:MM:SS" (in {tz_name})\n'
            f'    }}\n'
            f'  ],\n'
            f'  "cancel_task_id": null,\n'
            f'  "cancel_task_title": null,\n'
            f'  "reschedule_new_time_iso": null\n'
            f"}}\n\n"
            f"Rules:\n"
            f"- If the message has multiple tasks (e.g., 'remind me at 4 PM to call Rahul and at 6 PM to buy milk'), set intent to 'batch_create' and put all items into 'tasks'.\n"
            f"- For relative times ('in 2 hours', 'in 45 mins'), compute the exact future time from {current_str}.\n"
            f"- For words like 'tomorrow', 'tonight', 'Friday', calculate the correct target date relative to {current_str}.\n"
            f"- Return pure valid JSON only."
        )

        response = client.models.generate_content(
            model=model_name,
            contents=prompt,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                temperature=0.1,
            ),
        )

        raw_json = response.text.strip()
        data = json.loads(raw_json)
        intent = data.get("intent", "unknown")
        tasks_data = data.get("tasks", [])
        tz = settings.get_tz()

        if intent == "create" or (intent == "batch_create" and len(tasks_data) == 1):
            if tasks_data:
                t = tasks_data[0]
                title = t.get("title", "Untitled Reminder")
                iso_str = t.get("target_iso")
                if iso_str:
                    target_dt = datetime.fromisoformat(iso_str)
                    if target_dt.tzinfo is None:
                        target_dt = target_dt.replace(tzinfo=tz)
                    return ParsedTaskIntent(
                        intent="create",
                        task_title=title,
                        target_datetime=target_dt,
                        raw_text=text,
                    )
        elif intent == "batch_create" and len(tasks_data) >= 2:
            batch_list = []
            for t in tasks_data:
                title = t.get("title", "Untitled Reminder")
                iso_str = t.get("target_iso")
                if iso_str:
                    target_dt = datetime.fromisoformat(iso_str)
                    if target_dt.tzinfo is None:
                        target_dt = target_dt.replace(tzinfo=tz)
                    batch_list.append(
                        ParsedTaskIntent(
                            intent="create",
                            task_title=title,
                            target_datetime=target_dt,
                            raw_text=title,
                        )
                    )
            if batch_list:
                return ParsedTaskIntent(
                    intent="batch_create",
                    batch_tasks=batch_list,
                    raw_text=text,
                )
        elif intent == "list":
            return ParsedTaskIntent(intent="list", raw_text=text)
        elif intent == "cancel":
            return ParsedTaskIntent(
                intent="cancel",
                task_id=data.get("cancel_task_id"),
                task_title=data.get("cancel_task_title"),
                raw_text=text,
            )
        elif intent == "reschedule":
            resched_iso = data.get("reschedule_new_time_iso")
            resched_dt = None
            if resched_iso:
                resched_dt = datetime.fromisoformat(resched_iso)
                if resched_dt.tzinfo is None:
                    resched_dt = resched_dt.replace(tzinfo=tz)
            return ParsedTaskIntent(
                intent="reschedule",
                reschedule_new_time=resched_dt,
                raw_text=text,
            )
        elif intent == "help":
            return ParsedTaskIntent(intent="help", raw_text=text)

        return None
    except Exception as e:
        logger.warning(f"Gemini API parse failed or returned invalid response: {e}")
        return None


async def parse_with_gemini(text: str) -> Optional[ParsedTaskIntent]:
    """Asynchronously call Gemini in a background worker thread."""
    if not settings.GEMINI_API_KEY:
        return None

    import asyncio

    tz = settings.get_tz()
    now = _get_now(tz)
    try:
        return await asyncio.to_thread(
            parse_with_gemini_sync,
            text=text,
            now=now,
            tz_name=settings.TIMEZONE,
            api_key=settings.GEMINI_API_KEY,
            model_name=settings.GEMINI_MODEL,
        )
    except Exception as e:
        logger.warning(f"Error in async Gemini thread call: {e}")
        return None


async def parse_natural_language_intent_async(text: str) -> ParsedTaskIntent:
    """Multi-tier hybrid parser:

    Tier 1: Fast deterministic regex / dateparser (instant, 0 latency, 0 cost).
    Tier 2: Google Gemini Flash fallback for freeform phrasing and single-line multi-tasks.
    """
    trimmed = text.strip()
    if not trimmed:
        return ParsedTaskIntent(
            intent="help",
            raw_text=text,
            error_message="Please provide a message or reminder request.",
        )

    # Check if single line has multiple tasks (e.g. 'and' with multiple times)
    if settings.GEMINI_API_KEY and "\n" not in trimmed:
        time_matches = re.findall(r"\b(\d{1,2}(?::\d{2})?\s*(?:am|pm)?)\b", trimmed, re.IGNORECASE)
        if len(time_matches) >= 2 and re.search(r"\b(and|then|also)\b", trimmed, re.IGNORECASE):
            gemini_res = await parse_with_gemini(trimmed)
            if gemini_res and gemini_res.intent != "unknown":
                return gemini_res

    # Tier 1: Deterministic parser
    det_result = parse_natural_language_intent(trimmed)
    if det_result.intent != "unknown":
        return det_result

    # Tier 2: Gemini intelligent fallback if deterministic parsing failed
    if settings.GEMINI_API_KEY:
        gemini_res = await parse_with_gemini(trimmed)
        if gemini_res and gemini_res.intent != "unknown":
            return gemini_res

    return det_result

