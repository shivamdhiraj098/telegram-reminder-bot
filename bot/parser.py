import logging
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, List, Optional, Tuple
from zoneinfo import ZoneInfo
import dateparser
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


MONTH_MAP = {
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}

WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


def _get_now(tz: Optional[ZoneInfo] = None) -> datetime:
    """Return current datetime in the configured timezone."""
    if tz is None:
        tz = settings.get_tz()
    return datetime.now(tz)


def parse_deterministic_datetime(
    text: str,
    now: datetime,
    tz: ZoneInfo,
) -> Optional[Tuple[datetime, List[str]]]:
    """Deterministically extracts target datetime from text with strict timezone awareness.

    Never produces random dates, dummy fallbacks, or midnight shifts.
    Returns (target_datetime, matched_substrings) or None if no valid time expression is found.
    """
    raw = text.strip()
    matched_subs: List[str] = []

    # 1. Relative time expressions:
    # "in 2 hours", "in 45 mins", "in 1.5 hours", "in an hour", "in half an hour"
    half_hour_match = re.search(r"\bin\s+half\s+an?\s+hour\b", raw, re.IGNORECASE)
    if half_hour_match:
        target = now + timedelta(minutes=30)
        return target, [half_hour_match.group(0)]

    single_unit_match = re.search(r"\bin\s+(?:an?|one)\s+(hour|hr|minute|min)\b", raw, re.IGNORECASE)
    if single_unit_match:
        unit = single_unit_match.group(1).lower()
        target = now + timedelta(hours=1) if "hour" in unit or "hr" in unit else now + timedelta(minutes=1)
        return target, [single_unit_match.group(0)]

    rel_match = re.search(
        r"\bin\s+(\d+(?:\.\d+)?)\s*(mins?|minutes?|hours?|hrs?|days?|secs?|seconds?)\b",
        raw,
        re.IGNORECASE,
    )
    if rel_match:
        val = float(rel_match.group(1))
        unit = rel_match.group(2).lower()
        if "sec" in unit:
            target = now + timedelta(seconds=val)
        elif "min" in unit:
            target = now + timedelta(minutes=val)
        elif "hour" in unit or "hr" in unit:
            target = now + timedelta(hours=val)
        elif "day" in unit:
            target = now + timedelta(days=val)
        else:
            return None
        return target, [rel_match.group(0)]

    # 2. Date Component Extraction
    target_date: Optional[date] = None
    date_span: Optional[Tuple[int, int]] = None
    is_tonight = False
    is_morning = False
    is_afternoon = False
    is_evening = False

    # A) Absolute Date: Month Day or Day Month (e.g. "September 10", "10th September", "on Sep 10")
    month_names_pattern = "|".join(sorted(MONTH_MAP.keys(), key=len, reverse=True))
    date_abs_match = re.search(
        rf"\b(?:on\s+)?({month_names_pattern})\s+(\d{{1,2}})(?:st|nd|rd|th)?\b|\b(?:on\s+)?(\d{{1,2}})(?:st|nd|rd|th)?\s+({month_names_pattern})\b",
        raw,
        re.IGNORECASE,
    )
    if date_abs_match:
        m_str = date_abs_match.group(1) or date_abs_match.group(4)
        d_str = date_abs_match.group(2) or date_abs_match.group(3)
        month = MONTH_MAP[m_str.lower()]
        day = int(d_str)
        year = now.year
        try:
            target_date = date(year, month, day)
            if target_date < now.date():
                target_date = date(year + 1, month, day)
        except ValueError:
            target_date = None
        if target_date:
            date_span = (date_abs_match.start(), date_abs_match.end())
            matched_subs.append(date_abs_match.group(0))

    # B) Relative Day: "today", "tomorrow", "tonight", "this evening"
    if not target_date:
        tonight_match = re.search(r"\b(tonight|this evening)\b", raw, re.IGNORECASE)
        tomorrow_match = re.search(r"\btomorrow\b", raw, re.IGNORECASE)
        today_match = re.search(r"\btoday\b", raw, re.IGNORECASE)
        if tonight_match:
            date_span = (tonight_match.start(), tonight_match.end())
            matched_subs.append(tonight_match.group(0))
            target_date = now.date()
            is_tonight = True
        elif tomorrow_match:
            date_span = (tomorrow_match.start(), tomorrow_match.end())
            matched_subs.append(tomorrow_match.group(0))
            target_date = now.date() + timedelta(days=1)
        elif today_match:
            date_span = (today_match.start(), today_match.end())
            matched_subs.append(today_match.group(0))
            target_date = now.date()
        else:
            # C) Weekdays: "on Friday", "next Monday", "Friday"
            weekdays_pattern = "|".join(WEEKDAYS)
            wd_match = re.search(rf"\b(?:on\s+|next\s+)?({weekdays_pattern})\b", raw, re.IGNORECASE)
            if wd_match:
                wd_str = wd_match.group(1).lower()
                date_span = (wd_match.start(), wd_match.end())
                matched_subs.append(wd_match.group(0))
                target_wd = WEEKDAYS.index(wd_str)
                current_wd = now.weekday()
                days_ahead = (target_wd - current_wd) % 7
                if days_ahead == 0:
                    days_ahead = 7
                target_date = now.date() + timedelta(days=days_ahead)

    # Context modifiers
    morn_match = re.search(r"\b(morning|in the morning)\b", raw, re.IGNORECASE)
    if morn_match:
        is_morning = True
        matched_subs.append(morn_match.group(0))
    eve_match = re.search(r"\b(evening|in the evening)\b", raw, re.IGNORECASE)
    if eve_match:
        is_evening = True
        matched_subs.append(eve_match.group(0))
    aft_match = re.search(r"\b(afternoon|in the afternoon)\b", raw, re.IGNORECASE)
    if aft_match:
        is_afternoon = True
        matched_subs.append(aft_match.group(0))

    # 3. Time Component Extraction
    # Matches: "4 PM", "4:30 PM", "4:30pm", "4pm", "at 4 PM", "at 4:30", "16:00"
    time_regex = re.compile(
        r"\b(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b",
        re.IGNORECASE,
    )
    time_candidates = list(time_regex.finditer(raw))
    valid_time_match = None

    def _time_priority(m: re.Match) -> int:
        if m.group(3):  # has am/pm
            return 3
        if m.group(2):  # has colon
            return 2
        if m.group(0).lower().startswith("at "):
            return 1
        return 0

    sorted_candidates = sorted(time_candidates, key=_time_priority, reverse=True)

    for tm in sorted_candidates:
        # Check if candidate overlaps with date span (e.g. day of month "10")
        if date_span:
            if not (tm.end() <= date_span[0] or tm.start() >= date_span[1]):
                continue
        has_ampm = bool(tm.group(3))
        has_colon = bool(tm.group(2))
        has_at = tm.group(0).lower().startswith("at ")
        h = int(tm.group(1))
        # Valid if it has am/pm, colon, "at ", or is accompanied by an explicit date and 1 <= h <= 12
        if has_ampm or has_colon or has_at or (target_date and 1 <= h <= 12):
            valid_time_match = tm
            break

    if not valid_time_match:
        return None

    matched_subs.append(valid_time_match.group(0))
    h = int(valid_time_match.group(1))
    m = int(valid_time_match.group(2) or 0)
    ampm = valid_time_match.group(3).lower() if valid_time_match.group(3) else None

    if ampm == "pm" and h < 12:
        h += 12
    elif ampm == "am" and h == 12:
        h = 0
    elif not ampm:
        if is_tonight or is_evening:
            if h < 12:
                h += 12
        elif is_afternoon:
            if h < 12:
                h += 12
        elif is_morning:
            if h == 12:
                h = 0
        else:
            # Hours 1 to 6 without am/pm are usually PM (afternoon/evening)
            if 1 <= h <= 6:
                h += 12
            elif (target_date == now.date() or target_date is None) and h < 12:
                if (h + 12) > now.hour and h <= now.hour:
                    h += 12

    target_hour = h
    target_min = m

    if not target_date:
        # Defaults to today if time is in future, or tomorrow if time has already passed today
        candidate_dt = datetime(now.year, now.month, now.day, target_hour, target_min, 0, tzinfo=tz)
        if candidate_dt <= now:
            target_date = now.date() + timedelta(days=1)
        else:
            target_date = now.date()

    final_dt = datetime(
        target_date.year,
        target_date.month,
        target_date.day,
        target_hour,
        target_min,
        0,
        tzinfo=tz,
    )
    return final_dt, matched_subs


def parse_relative_time(text: str, now: datetime) -> Optional[Tuple[datetime, str]]:
    """Legacy helper maintained for backward compatibility."""
    tz = now.tzinfo if isinstance(now.tzinfo, ZoneInfo) else settings.get_tz()
    res = parse_deterministic_datetime(text, now, tz)
    if res and re.search(r"\bin\s+", text, re.IGNORECASE):
        return res[0], res[1][0]
    return None


def clean_task_title(raw_text: str, matched_time_substrings: list[str]) -> str:
    """Remove reminder trigger keywords and extracted time tokens to leave only the clean task title."""
    clean = raw_text

    # Remove matched time substrings
    for sub in matched_time_substrings:
        clean = re.sub(re.escape(sub), "", clean, flags=re.IGNORECASE)

    # Remove leading common reminder prefixes
    prefixes = [
        r"^(?:please\s+)?remind\s+me\s+(?:on\s+|at\s+|to\s+|that\s+|about\s+)*",
        r"^(?:please\s+)?set\s+a\s+reminder\s+(?:on\s+|at\s+|to\s+|for\s+)*",
        r"^(?:please\s+)?create\s+a\s+reminder\s+(?:on\s+|at\s+|to\s+|for\s+)*",
        r"^(?:please\s+)?add\s+(?:a\s+)?task\s+(?:to\s+)?",
        r"^reminder\s+(?:on\s+|at\s+|to\s+|for\s+)*",
        r"^to\s+",
    ]
    for p in prefixes:
        clean = re.sub(p, "", clean.strip(), flags=re.IGNORECASE)

    # Remove trailing/leading grammatical fluff
    clean = re.sub(r"^(?:at|on|for|to)\s+", "", clean.strip(), flags=re.IGNORECASE)
    clean = re.sub(r"\s+(?:at|on|for|to)$", "", clean.strip(), flags=re.IGNORECASE)
    clean = re.sub(r"\s+", " ", clean).strip()

    if clean:
        clean = clean[0].upper() + clean[1:]
    return clean or "Untitled Reminder"


def parse_date_time_string(time_str: str, tz: ZoneInfo, now: datetime) -> Optional[datetime]:
    """Parse natural date/time string with timezone awareness."""
    res = parse_deterministic_datetime(time_str, now, tz)
    if res:
        return res[0]

    # Secondary fallback to dateparser for complex/obscure formats
    date_settings = {
        "TIMEZONE": settings.TIMEZONE,
        "TO_TIMEZONE": settings.TIMEZONE,
        "RETURN_AS_TIMEZONE_AWARE": True,
        "PREFER_DATES_FROM": "future",
        "RELATIVE_BASE": now,
    }
    try:
        dt = dateparser.parse(time_str.strip(), settings=date_settings)
        if dt is not None:
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=tz)
            else:
                dt = dt.astimezone(tz)
            if dt < now and (now - dt).total_seconds() > 60:
                if "today" not in time_str.lower() and "yesterday" not in time_str.lower():
                    dt = dt + timedelta(days=1)
            return dt
    except Exception:
        pass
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
        line_to_parse = f"{global_day_prefix}{line}".strip()
        parsed = _parse_single_task(line_to_parse)
        if parsed.intent == "create" and parsed.target_datetime and parsed.task_title:
            batch_tasks.append(parsed)

    if len(batch_tasks) >= 2:
        return ParsedTaskIntent(
            intent="batch_create",
            batch_tasks=batch_tasks,
            raw_text=text,
        )

    return None


def _parse_single_task(text: str, now: Optional[datetime] = None) -> ParsedTaskIntent:
    """Core deterministic parser for a single line message."""
    trimmed = text.strip()
    tz = settings.get_tz()
    if now is None:
        now = _get_now(tz)

    # 1. Check for Help intent
    if re.match(r"^(/help|help|what can you do|how to use|commands)$", trimmed, re.IGNORECASE):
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

    # 5. Parse Create Reminder intent via deterministic parser
    det_res = parse_deterministic_datetime(trimmed, now, tz)
    if det_res:
        target_dt, matched_subs = det_res
        clean_title = clean_task_title(trimmed, matched_subs)
        return ParsedTaskIntent(
            intent="create",
            task_title=clean_title,
            target_datetime=target_dt,
            raw_text=trimmed,
        )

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


def parse_natural_language_intent(text: str, now: Optional[datetime] = None) -> ParsedTaskIntent:
    """Main deterministic entry point: supports batch multi-line messages and single commands."""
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

    return _parse_single_task(trimmed, now=now)


def _parse_iso_to_target_tz(dt_val: Any, tz: ZoneInfo) -> Optional[datetime]:
    """Safely converts an ISO datetime string into a timezone-aware datetime in the target timezone."""
    if not dt_val or not isinstance(dt_val, str):
        return None
    try:
        clean_val = dt_val.strip()
        if clean_val.endswith("Z"):
            clean_val = clean_val[:-1] + "+00:00"
        dt = datetime.fromisoformat(clean_val)
        if dt.tzinfo is None:
            return dt.replace(tzinfo=tz)
        return dt.astimezone(tz)
    except Exception:
        return None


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
        tz = settings.get_tz()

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
            f'      "task_title": "Clean task title (capitalized, remove time words)",\n'
            f'      "target_datetime": "YYYY-MM-DDTHH:MM:SS+05:30" (explicit ISO-8601 with offset in {tz_name})\n'
            f'    }}\n'
            f'  ],\n'
            f'  "cancel_task_id": null,\n'
            f'  "cancel_task_title": null,\n'
            f'  "reschedule_new_time": null\n'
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

        if intent == "create" or (intent == "batch_create" and len(tasks_data) == 1):
            if tasks_data:
                t = tasks_data[0]
                title = t.get("task_title") or t.get("title") or "Untitled Reminder"
                iso_str = t.get("target_datetime") or t.get("target_iso")
                target_dt = _parse_iso_to_target_tz(iso_str, tz)
                if target_dt:
                    return ParsedTaskIntent(
                        intent="create",
                        task_title=title,
                        target_datetime=target_dt,
                        raw_text=text,
                    )
        elif intent == "batch_create" and len(tasks_data) >= 2:
            batch_list = []
            for t in tasks_data:
                title = t.get("task_title") or t.get("title") or "Untitled Reminder"
                iso_str = t.get("target_datetime") or t.get("target_iso")
                target_dt = _parse_iso_to_target_tz(iso_str, tz)
                if target_dt:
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
            resched_val = data.get("reschedule_new_time") or data.get("reschedule_new_time_iso")
            resched_dt = _parse_iso_to_target_tz(resched_val, tz)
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

    Tier 1: Fast deterministic parser (instant, 0 latency, 0 cost, 100% predictable).
    Tier 2: Google Gemini Flash fallback for genuinely ambiguous phrasing or single-line multi-tasks.
    """
    trimmed = text.strip()
    if not trimmed:
        return ParsedTaskIntent(
            intent="help",
            raw_text=text,
            error_message="Please provide a message or reminder request.",
        )

    # 1. Tier 1: Deterministic parser runs FIRST
    det_result = parse_natural_language_intent(trimmed)

    # If deterministic parser found a clear, single-task reminder:
    if det_result.intent != "unknown":
        # Check if the extracted task_title still contains a secondary reminder time (multi-task in a single line)
        # e.g., "Remind me at 4 PM to call Rahul and at 6 PM to buy milk"
        if (
            settings.GEMINI_API_KEY
            and det_result.intent == "create"
            and det_result.task_title
            and "\n" not in trimmed
        ):
            has_secondary_and = bool(
                re.search(r"\b(and|then|also)\b", det_result.task_title, re.IGNORECASE)
            )
            has_secondary_time = bool(
                re.search(r"\b(?:at\s+)?\d{1,2}(?::\d{2})?\s*(?:am|pm)\b", det_result.task_title, re.IGNORECASE)
            )
            if has_secondary_and and has_secondary_time:
                gemini_res = await parse_with_gemini(trimmed)
                if gemini_res and gemini_res.intent == "batch_create":
                    return gemini_res

        # Return deterministic result (never overridden by Gemini for standard requests!)
        return det_result

    # 2. Tier 2: Gemini intelligent fallback ONLY when deterministic parser couldn't detect intent
    if settings.GEMINI_API_KEY:
        gemini_res = await parse_with_gemini(trimmed)
        if gemini_res and gemini_res.intent != "unknown":
            return gemini_res

    return det_result
