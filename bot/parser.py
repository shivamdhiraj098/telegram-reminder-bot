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
    language: str = "en"  # "en" or "hinglish"


MONTH_MAP = {
    "jan": 1, "january": 1, "जनवरी": 1,
    "feb": 2, "february": 2, "फरवरी": 2, "फ़रवरी": 2,
    "mar": 3, "march": 3, "मार्च": 3,
    "apr": 4, "april": 4, "अप्रैल": 4,
    "may": 5, "मई": 5,
    "jun": 6, "june": 6, "जून": 6,
    "jul": 7, "july": 7, "जुलाई": 7,
    "aug": 8, "august": 8, "अगस्त": 8,
    "sep": 9, "sept": 9, "september": 9, "सितंबर": 9, "सितम्बर": 9,
    "oct": 10, "october": 10, "अक्टूबर": 10, "अक्तूबर": 10,
    "nov": 11, "november": 11, "नवंबर": 11, "नवम्बर": 11,
    "dec": 12, "december": 12, "दिसंबर": 12, "दिसम्बर": 12,
}

WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]

WEEKDAY_MAP = {
    "monday": 0, "somvar": 0, "somwar": 0, "सोमवार": 0,
    "tuesday": 1, "mangalvar": 1, "mangalwar": 1, "मंगलवार": 1,
    "wednesday": 2, "budhvar": 2, "budhwar": 2, "बुधवार": 2,
    "thursday": 3, "guruvar": 3, "guruwar": 3, "brihaspativar": 3, "गुरुवार": 3, "बृहस्पतिवार": 3, "वीरवार": 3,
    "friday": 4, "shukravar": 4, "shukrawar": 4, "शुक्रवार": 4,
    "saturday": 5, "shanivar": 5, "shaniwar": 5, "शनिवार": 5,
    "sunday": 6, "ravivar": 6, "raviwar": 6, "itwar": 6, "itvaar": 6, "रविवार": 6, "इतवार": 6,
}

HINDI_NUM_WORDS = {
    "ek": 1, "एक": 1,
    "do": 2, "दो": 2,
    "teen": 3, "तीन": 3,
    "char": 4, "chaar": 4, "चार": 4,
    "paanch": 5, "panch": 5, "पांच": 5, "पाँच": 5,
    "chhe": 6, "che": 6, "छह": 6, "छे": 6,
    "saat": 7, "सात": 7,
    "aath": 8, "आठ": 8,
    "nau": 9, "नौ": 9,
    "das": 10, "दस": 10,
    "gyarah": 11, "ग्यारह": 11,
    "barah": 12, "बारह": 12,
    "pandrah": 15, "पंद्रह": 15, "पन्द्रह": 15,
    "bees": 20, "बीस": 20,
    "pachis": 25, "pachees": 25, "पच्चीस": 25,
    "tees": 30, "तीस": 30,
    "paintalis": 45, "पैंतालीस": 45,
}

DEVANAGARI_DIGITS_TRANS = str.maketrans("०१२३४५६७८९", "0123456789")

# Unicode-aware word boundaries that work for both Latin and Devanagari scripts (including combining matras)
WB_L = r"(?<![A-Za-z0-9_\u0900-\u097F])"
WB_R = r"(?![A-Za-z0-9_\u0900-\u097F])"

_HINGLISH_MARKERS_REGEX = re.compile(
    rf"{WB_L}(?:"
    r"aaj|kal|parso|parson|subah|subha|savere|dopahar|dopehar|shaam|sham|raat|baje|"
    r"ghante|ghanta|ghanto|baad|mein|aadhe|aadha|sadhe|saadhe|sava|paune|dedh|dhai|abhi|"
    r"yaad|dila|dilana|dilao|karna|karni|karne|karo|dena|dikhao|dikha|batao|bata|"
    r"hatao|hata|lagao|lagana|mujhe|mujhko|mere|meri|mera|wala|wali|wale|madad|kaise|"
    r"somvar|somwar|mangalvar|mangalwar|budhvar|budhwar|guruvar|guruwar|brihaspativar|"
    r"shukravar|shukrawar|shanivar|shaniwar|ravivar|raviwar|itwar|itvaar|"
    r"paani|dawai|khana|peena|jaana|bhejna|hai|hain|ko|ke|ki|ka"
    rf"){WB_R}"
    rf"|{WB_L}(?:(?:kar|kr|laga|dila|bata|hata|dikha|bhej)\s+(?:do|de|dena)|(?:set|remind)\s+(?:kar|kr)|(?:timer|alarm)\s+(?:laga|set)){WB_R}"
    rf"|{WB_L}\d+(?:\.\d+)?\s*(?:secs?|seconds?|mins?|minutes?|hours?|hrs?|ghante|ghanta|ghanto|din)\s+me{WB_R}",
    re.IGNORECASE,
)


def detect_language(text: str) -> str:
    """Detect whether the user's message is in Hinglish/Hindi ('hinglish') or English ('en')."""
    if not text:
        return "en"
    if re.search(r"[\u0900-\u097F]", text):
        return "hinglish"
    if _HINGLISH_MARKERS_REGEX.search(text):
        return "hinglish"
    return "en"


def _get_now(tz: Optional[ZoneInfo] = None) -> datetime:
    """Return current datetime in the configured timezone."""
    if tz is None:
        tz = settings.get_tz()
    return datetime.now(tz)


def _apply_relative_unit(now: datetime, val: float, unit: str) -> Optional[datetime]:
    """Compute future datetime from relative quantity and English/Hinglish/Hindi unit."""
    u = unit.lower()
    if "sec" in u or "सेकंड" in u:
        return now + timedelta(seconds=val)
    if "min" in u or "मिनट" in u:
        return now + timedelta(minutes=val)
    if "hour" in u or "hr" in u or "ghant" in u or "घंट" in u:
        return now + timedelta(hours=val)
    if "day" in u or "din" in u or "दिन" in u:
        return now + timedelta(days=val)
    return None


def _resolve_num_token(token: str) -> Optional[int]:
    """Resolve either an ASCII/Devanagari digit string or a Hindi number word to int."""
    t = token.strip().translate(DEVANAGARI_DIGITS_TRANS).lower()
    if t.isdigit():
        return int(t)
    return HINDI_NUM_WORDS.get(t)


def parse_deterministic_datetime(
    text: str,
    now: datetime,
    tz: ZoneInfo,
) -> Optional[Tuple[datetime, List[str]]]:
    """Deterministically extracts target datetime from English, Hinglish, or Hindi text.

    Never produces random dates, dummy fallbacks, or midnight shifts.
    Returns (target_datetime, matched_substrings) or None if no valid time expression is found.
    """
    raw = text.strip()
    digit_norm = raw.translate(DEVANAGARI_DIGITS_TRANS)
    matched_subs: List[str] = []

    # 1. Relative time expressions (English + Hinglish + Hindi):
    # English: "in half an hour", "in an hour", "in 2 hours"
    # Hinglish/Hindi: "aadhe ghante baad", "ek ghante mein", "2 ghante baad", "15 min me", "2 घंटे बाद"
    half_hour_match = re.search(
        rf"{WB_L}(?:in\s+half\s+an?\s+hour|(?:(?:aadhe|aadha)\s+(?:ghante|ghanta)|आधे\s+घंटे|आधा\s+घंटा)\s*(?:ke\s+|के\s+)?(?:baad|mein|me|बाद|में)){WB_R}",
        digit_norm,
        re.IGNORECASE,
    )
    if half_hour_match:
        target = now + timedelta(minutes=30)
        return target, [raw[half_hour_match.start():half_hour_match.end()]]

    dedh_dhai_rel = re.search(
        rf"{WB_L}(dedh|डेढ़|dhai|ढाई)\s*(?:ghante|ghanta|ghanto|घंटे|घंटा)\s*(?:ke\s+|के\s+)?(?:baad|mein|me|बाद|में){WB_R}",
        digit_norm,
        re.IGNORECASE,
    )
    if dedh_dhai_rel:
        word = dedh_dhai_rel.group(1).lower()
        mins = 90 if word in ("dedh", "डेढ़") else 150
        return now + timedelta(minutes=mins), [raw[dedh_dhai_rel.start():dedh_dhai_rel.end()]]

    single_unit_match = re.search(r"\bin\s+(?:an?|one)\s+(hour|hr|minute|min)\b", digit_norm, re.IGNORECASE)
    if single_unit_match:
        unit = single_unit_match.group(1).lower()
        target = now + timedelta(hours=1) if "hour" in unit or "hr" in unit else now + timedelta(minutes=1)
        return target, [raw[single_unit_match.start():single_unit_match.end()]]

    rel_en_match = re.search(
        rf"{WB_L}in\s+(\d+(?:\.\d+)?)\s*(secs?|seconds?|mins?|minutes?|hours?|hrs?|days?|ghante|ghanta|ghanto|din){WB_R}",
        digit_norm,
        re.IGNORECASE,
    )
    if rel_en_match:
        val = float(rel_en_match.group(1))
        target = _apply_relative_unit(now, val, rel_en_match.group(2))
        if target:
            return target, [raw[rel_en_match.start():rel_en_match.end()]]

    rel_hi_match = re.search(
        rf"{WB_L}(\d+(?:\.\d+)?)\s*(secs?|seconds?|सेकंड|mins?|minutes?|मिनट|ghante|ghanta|ghanto|hours?|hrs?|घंटे|घंटा|din|days?|दिन)\s*(?:ke\s+|के\s+)?(?:baad|mein|me|बाद|में){WB_R}",
        digit_norm,
        re.IGNORECASE,
    )
    if rel_hi_match:
        val = float(rel_hi_match.group(1))
        target = _apply_relative_unit(now, val, rel_hi_match.group(2))
        if target:
            return target, [raw[rel_hi_match.start():rel_hi_match.end()]]

    hindi_num_pattern = "|".join(sorted(HINDI_NUM_WORDS.keys(), key=len, reverse=True))
    rel_word_hi_match = re.search(
        rf"{WB_L}({hindi_num_pattern})\s*(secs?|seconds?|सेकंड|mins?|minutes?|मिनट|ghante|ghanta|ghanto|hours?|hrs?|घंटे|घंटा|din|days?|दिन)\s*(?:ke\s+|के\s+)?(?:baad|mein|me|बाद|में){WB_R}",
        digit_norm,
        re.IGNORECASE,
    )
    if rel_word_hi_match:
        num_val = HINDI_NUM_WORDS.get(rel_word_hi_match.group(1).lower())
        if num_val is not None:
            target = _apply_relative_unit(now, float(num_val), rel_word_hi_match.group(2))
            if target:
                return target, [raw[rel_word_hi_match.start():rel_word_hi_match.end()]]

    # 2. Date Component Extraction
    target_date: Optional[date] = None
    date_span: Optional[Tuple[int, int]] = None
    is_tonight = False
    is_morning = False
    is_afternoon = False
    is_evening = False

    # A) Absolute Date: Month Day or Day Month (e.g. "September 10", "10th September", "10 सितंबर को")
    month_names_pattern = "|".join(sorted(MONTH_MAP.keys(), key=len, reverse=True))
    date_abs_match = re.search(
        rf"{WB_L}(?:on\s+)?({month_names_pattern})\s+(\d{{1,2}})(?:st|nd|rd|th)?(?:\s*(?:ko|par|pe|को))?{WB_R}"
        rf"|{WB_L}(?:on\s+)?(\d{{1,2}})(?:st|nd|rd|th)?\s+({month_names_pattern})(?:\s*(?:ko|par|pe|को))?{WB_R}",
        digit_norm,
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
            matched_subs.append(raw[date_abs_match.start():date_abs_match.end()])

    # B) Relative Day: English + Hinglish + Hindi
    if not target_date:
        tonight_match = re.search(
            rf"{WB_L}(tonight|this evening|aaj\s+raat|आज\s+रात){WB_R}",
            digit_norm,
            re.IGNORECASE,
        )
        parso_match = re.search(
            rf"{WB_L}(parso|parson|परसों|परसो){WB_R}",
            digit_norm,
            re.IGNORECASE,
        )
        tomorrow_match = re.search(
            rf"{WB_L}(tomorrow|kal|कल){WB_R}",
            digit_norm,
            re.IGNORECASE,
        )
        today_match = re.search(
            rf"{WB_L}(today|aaj|आज){WB_R}",
            digit_norm,
            re.IGNORECASE,
        )
        if tonight_match:
            date_span = (tonight_match.start(), tonight_match.end())
            matched_subs.append(raw[tonight_match.start():tonight_match.end()])
            target_date = now.date()
            is_tonight = True
        elif parso_match:
            date_span = (parso_match.start(), parso_match.end())
            matched_subs.append(raw[parso_match.start():parso_match.end()])
            target_date = now.date() + timedelta(days=2)
        elif tomorrow_match:
            date_span = (tomorrow_match.start(), tomorrow_match.end())
            matched_subs.append(raw[tomorrow_match.start():tomorrow_match.end()])
            target_date = now.date() + timedelta(days=1)
        elif today_match:
            date_span = (today_match.start(), today_match.end())
            matched_subs.append(raw[today_match.start():today_match.end()])
            target_date = now.date()
        else:
            # C) Weekdays: English, Hinglish, and Hindi
            weekdays_pattern = "|".join(sorted(WEEKDAY_MAP.keys(), key=len, reverse=True))
            wd_match = re.search(
                rf"{WB_L}(?:(?:on|next|agale|agle|अगले)\s+)?({weekdays_pattern})(?:\s*(?:ko|को))?{WB_R}",
                digit_norm,
                re.IGNORECASE,
            )
            if wd_match:
                wd_str = wd_match.group(1).lower()
                date_span = (wd_match.start(), wd_match.end())
                matched_subs.append(raw[wd_match.start():wd_match.end()])
                target_wd = WEEKDAY_MAP[wd_str]
                current_wd = now.weekday()
                days_ahead = (target_wd - current_wd) % 7
                if days_ahead == 0:
                    days_ahead = 7
                target_date = now.date() + timedelta(days=days_ahead)

    # Context modifiers (English + Hinglish + Hindi)
    morn_match = re.search(
        rf"{WB_L}(in the morning|morning|subah|subha|savere|सुबह|सवेरे){WB_R}",
        digit_norm,
        re.IGNORECASE,
    )
    if morn_match:
        is_morning = True
        matched_subs.append(raw[morn_match.start():morn_match.end()])
    eve_match = re.search(
        rf"{WB_L}(in the evening|evening|shaam|sham|शाम){WB_R}",
        digit_norm,
        re.IGNORECASE,
    )
    if eve_match:
        is_evening = True
        matched_subs.append(raw[eve_match.start():eve_match.end()])
    aft_match = re.search(
        rf"{WB_L}(in the afternoon|afternoon|dopahar|dopehar|दोपहर){WB_R}",
        digit_norm,
        re.IGNORECASE,
    )
    if aft_match:
        is_afternoon = True
        matched_subs.append(raw[aft_match.start():aft_match.end()])
    night_match = re.search(
        rf"{WB_L}(raat|रात){WB_R}",
        digit_norm,
        re.IGNORECASE,
    )
    if night_match:
        is_tonight = True
        matched_subs.append(raw[night_match.start():night_match.end()])

    # 3. Time Component Extraction
    target_hour: Optional[int] = None
    target_min: int = 0
    ampm: Optional[str] = None

    # 3a. Special Hindi clock fractions: dedh (1:30), dhai (2:30), sadhe (h:30), sava (h:15), paune (h-1:45)
    dedh_dhai_clock = re.search(
        rf"{WB_L}(dedh|डेढ़|dhai|ढाई)\s*(baje|बजे|am|pm)?{WB_R}",
        digit_norm,
        re.IGNORECASE,
    )
    hindi_frac_clock = re.search(
        rf"{WB_L}(sadhe|saadhe|साढ़े|साढे|sava|सवा|paune|पौने)\s*(\d{{1,2}}|{hindi_num_pattern})(?:\s*(baje|बजे|am|pm))?{WB_R}",
        digit_norm,
        re.IGNORECASE,
    )

    if hindi_frac_clock:
        frac = hindi_frac_clock.group(1).lower()
        base_h = _resolve_num_token(hindi_frac_clock.group(2))
        suffix = (hindi_frac_clock.group(3) or "").lower()
        if base_h is not None and 1 <= base_h <= 12:
            if frac in ("sadhe", "saadhe", "साढ़े", "साढे"):
                target_hour, target_min = base_h, 30
            elif frac in ("sava", "सवा"):
                target_hour, target_min = base_h, 15
            else:  # paune / पौने
                target_hour = base_h - 1 if base_h > 1 else 12
                target_min = 45
            if suffix in ("am", "pm"):
                ampm = suffix
            matched_subs.append(raw[hindi_frac_clock.start():hindi_frac_clock.end()])
    elif dedh_dhai_clock and dedh_dhai_clock.group(2):
        word = dedh_dhai_clock.group(1).lower()
        suffix = dedh_dhai_clock.group(2).lower()
        target_hour = 1 if word in ("dedh", "डेढ़") else 2
        target_min = 30
        if suffix in ("am", "pm"):
            ampm = suffix
        matched_subs.append(raw[dedh_dhai_clock.start():dedh_dhai_clock.end()])

    # 3b. Standard numeric time: "4 PM", "4:30 PM", "4 baje", "4:30 बजे", "at 4 PM", "16:00"
    if target_hour is None:
        time_regex = re.compile(
            rf"{WB_L}(?:at\s+)?(\d{{1,2}})(?::(\d{{2}}))?\s*(am|pm|baje|बजे)?{WB_R}",
            re.IGNORECASE,
        )
        time_candidates = list(time_regex.finditer(digit_norm))
        valid_time_match = None

        def _time_priority(m: re.Match) -> int:
            g3 = (m.group(3) or "").lower()
            if g3 in ("am", "pm"):
                return 4
            if g3 in ("baje", "बजे"):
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
            h_cand = int(tm.group(1))
            m_cand = int(tm.group(2) or 0)
            if h_cand > 23 or m_cand > 59:
                continue
            g3 = (tm.group(3) or "").lower()
            has_ampm = g3 in ("am", "pm")
            has_baje = g3 in ("baje", "बजे")
            has_colon = bool(tm.group(2))
            has_at = tm.group(0).lower().startswith("at ")
            if has_ampm or has_baje or has_colon or has_at or (target_date and 1 <= h_cand <= 12):
                valid_time_match = tm
                break

        if valid_time_match:
            matched_subs.append(raw[valid_time_match.start():valid_time_match.end()])
            target_hour = int(valid_time_match.group(1))
            target_min = int(valid_time_match.group(2) or 0)
            g3 = (valid_time_match.group(3) or "").lower()
            ampm = g3 if g3 in ("am", "pm") else None
        else:
            # 3c. Hindi word hour + baje/am/pm (e.g., "paanch baje", "नौ बजे")
            word_time_match = re.search(
                rf"{WB_L}({hindi_num_pattern})\s*(baje|बजे|am|pm){WB_R}",
                digit_norm,
                re.IGNORECASE,
            )
            if word_time_match:
                h_word = HINDI_NUM_WORDS.get(word_time_match.group(1).lower())
                if h_word is not None and 1 <= h_word <= 12:
                    target_hour = h_word
                    target_min = 0
                    g2 = word_time_match.group(2).lower()
                    ampm = g2 if g2 in ("am", "pm") else None
                    matched_subs.append(raw[word_time_match.start():word_time_match.end()])

    if target_hour is None:
        return None

    h = target_hour
    m = target_min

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

    # Remove matched time substrings safely using Unicode-aware boundaries
    for sub in sorted(matched_time_substrings, key=len, reverse=True):
        clean = re.sub(rf"{WB_L}{re.escape(sub)}{WB_R}", "", clean, flags=re.IGNORECASE)

    # Remove leading common reminder prefixes (English + Hinglish + Hindi)
    prefixes = [
        r"^(?:please\s+)?remind\s+me\s+(?:on\s+|at\s+|to\s+|that\s+|about\s+)*",
        r"^(?:please\s+)?set\s+(?:a\s+)?(?:reminder|timer|alarm)\s+(?:on\s+|at\s+|to\s+|for\s+)*",
        r"^(?:please\s+)?create\s+a\s+reminder\s+(?:on\s+|at\s+|to\s+|for\s+)*",
        r"^(?:please\s+)?add\s+(?:a\s+)?task\s+(?:to\s+)?",
        r"^reminder\s+(?:on\s+|at\s+|to\s+|for\s+)*",
        rf"^(?:please|kripya|bhai|yaar|कृपया){WB_R}\s*",
        rf"^(?:mujhe|mujhko|मुझे|मुझको){WB_R}\s*",
        rf"^(?:abhi\s+se|अभी\s+से){WB_R}\s*",
        r"^to\s+",
    ]
    for p in prefixes:
        clean = re.sub(p, "", clean.strip(), flags=re.IGNORECASE)

    # Remove Hinglish / Hindi trailing reminder trigger phrases
    trailing_triggers = [
        rf"{WB_L}(?:karne\s+)?(?:ka|ki|ke)?\s*(?:reminder|timer|alarm)\s*(?:laga|set\s*kar|set\s*kr|kar|kr)?\s*(?:do|dena|de|karo)?$",
        rf"{WB_L}(?:ka|ki|ke)?\s*yaad\s+(?:dila\s+dena|dila\s+do|dilana|dilao|kara\s+dena|rakhna)$",
        rf"{WB_L}remind\s+(?:kar\s+dena|kr\s+dena|kar\s+do|kr\s+do|karna|karo|krna|kr)$",
        rf"{WB_L}(?:timer|alarm)\s+(?:laga\s+do|laga\s+dena|set\s+kar\s+do|set\s+kar\s+dena|set\s+karo|set\s+kar|laga)$",
        rf"{WB_L}bata\s+(?:dena|do)$",
        rf"{WB_L}(?:करने\s+)?(?:का|की|के)?\s*(?:रिमाइंडर|टाइमर|अलार्म)\s*(?:लगा\s*दो|लगा\s*देना|सेट\s*कर\s*दो|सेट\s*कर\s*देना|कर\s*दो|लगाओ)?$",
        rf"{WB_L}याद\s+(?:दिला\s+देना|दिला\s+दो|दिलाना|दिलाओ|करा\s+देना|रखना)$",
        rf"{WB_L}रिमाइंड\s+(?:कर\s+देना|कर\s+दो|करना|करो)$",
        rf"{WB_L}बता\s+(?:देना|दो)$",
    ]
    for _ in range(2):
        for p in trailing_triggers:
            clean = re.sub(p, "", clean.strip(), flags=re.IGNORECASE)
        for p in prefixes:
            clean = re.sub(p, "", clean.strip(), flags=re.IGNORECASE)

    # Remove trailing/leading grammatical fluff & leftover Hindi/English postpositions
    for _ in range(2):
        clean = re.sub(rf"^(?:at|on|for|to|par|pe|ko|ka|ki|ke|mein|me|se|पर|पे|को|का|की|के|में|से){WB_R}\s*", "", clean.strip(), flags=re.IGNORECASE)
        clean = re.sub(rf"\s*{WB_L}(?:at|on|for|to|par|pe|ko|ka|ki|ke|mein|me|se|पर|पे|को|का|की|के|में|से)$", "", clean.strip(), flags=re.IGNORECASE)
    clean = re.sub(r"\s+", " ", clean).strip(" ,.-:")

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

    overall_lang = detect_language(text)
    first_line = lines[0].rstrip(":")
    global_day_prefix = ""
    if re.match(
        rf"^(?:remind\s+me\s+)?(today|tonight|tomorrow|aaj|kal|parso|parson|आज|कल|परसों|परसो|monday|tuesday|wednesday|thursday|friday|saturday|sunday|somvar|somwar|mangalvar|mangalwar|budhvar|budhwar|guruvar|guruwar|shukravar|shukrawar|shanivar|shaniwar|ravivar|raviwar|itwar|सोमवार|मंगलवार|बुधवार|गुरुवार|शुक्रवार|शनिवार|रविवार)$",
        first_line,
        re.IGNORECASE,
    ):
        global_day_prefix = first_line + " "
        task_lines = lines[1:]
    else:
        task_lines = lines

    batch_tasks: List[ParsedTaskIntent] = []
    for line in task_lines:
        line_to_parse = f"{global_day_prefix}{line}".strip()
        parsed = _parse_single_task(line_to_parse)
        if parsed.intent == "create" and parsed.target_datetime and parsed.task_title:
            if overall_lang == "hinglish":
                parsed.language = "hinglish"
            batch_tasks.append(parsed)

    if len(batch_tasks) >= 2:
        return ParsedTaskIntent(
            intent="batch_create",
            batch_tasks=batch_tasks,
            raw_text=text,
            language=overall_lang,
        )

    return None


def _parse_single_task(text: str) -> ParsedTaskIntent:
    """Core deterministic parser for a single line message (English, Hinglish, Hindi)."""
    trimmed = text.strip()
    tz = settings.get_tz()
    now = _get_now(tz)
    lang = detect_language(trimmed)
    digit_norm = trimmed.translate(DEVANAGARI_DIGITS_TRANS)

    # 1. Check for Help intent
    if re.match(
        rf"^(/help|help|what can you do|how to use|commands|madad|kya kar sakte ho|kaise use kare|kaise kaam karta hai|मदद|कैसे इस्तेमाल करें|क्या कर सकते हो)$",
        trimmed,
        re.IGNORECASE,
    ):
        return ParsedTaskIntent(intent="help", raw_text=trimmed, language=lang)

    # 2. Check for List / Show tasks intent
    has_create_trigger = bool(
        re.search(
            rf"{WB_L}(?:remind|yaad\s+dila|yaad\s+kara|timer|alarm|laga\s+do|laga\s+dena|set\s+kar|याद\s+दिला|रिमाइंड|टाइमर|अलार्म){WB_R}",
            digit_norm,
            re.IGNORECASE,
        )
    )
    list_match_en = re.search(
        r"^(?:/tasks|/list|show|list|get|view|what do i have|my tasks|what are my tasks|what's next|upcoming)\b",
        digit_norm,
        re.IGNORECASE,
    )
    list_match_hi = re.search(
        rf"{WB_L}(?:(?:aaj|kal|parso|mere|meri|sab|all|आज|कल|परसों|मेरे|मेरी|सभी)\s+(?:ke|ki|ka|के|की)?\s*(?:tasks?|reminders?|timers?|list|टास्क|रिमाइंडर|लिस्ट)|(?:tasks?|reminders?|timers?|list|टास्क|रिमाइंडर)\s+(?:dikhao|dikha\s+do|batao|bata\s+do|दिखाओ|दिखा\s+दो|बताओ)|(?:aaj|kal|आज|कल)\s+kya\s+(?:karna|kaam|tasks?|reminders?)){WB_R}",
        digit_norm,
        re.IGNORECASE,
    )
    if (list_match_en or list_match_hi) and not has_create_trigger:
        target_filter = None
        low = digit_norm.lower()
        if re.search(rf"{WB_L}(?:parso|parson|परसों|परसो){WB_R}", low):
            target_filter = (now + timedelta(days=2)).date()
        elif re.search(rf"{WB_L}(?:tomorrow|kal|कल){WB_R}", low):
            target_filter = (now + timedelta(days=1)).date()
        elif re.search(rf"{WB_L}(?:today|tonight|aaj|आज){WB_R}", low):
            target_filter = now.date()

        return ParsedTaskIntent(
            intent="list",
            target_date_filter=target_filter,
            raw_text=trimmed,
            language=lang,
        )

    # 3. Check for Cancel / Delete intent
    cancel_match_en = re.search(
        r"^(?:/cancel|cancel|delete|remove|stop)\s*(?:task\s+|reminder\s+|my\s+)?(.*)",
        digit_norm,
        re.IGNORECASE,
    )
    cancel_match_hi = re.search(
        rf"^(.*?)\s*{WB_L}(?:cancel|delete|remove|stop|hata|hatao|band|bandh|कैंसिल|डिलीट|हटा|बंद)\s*(?:kar\s*do|kar\s*dena|kr\s*do|karo|कर\s*दो|करो)?$",
        digit_norm,
        re.IGNORECASE,
    )
    if (cancel_match_en or cancel_match_hi) and not re.search(rf"{WB_L}(?:remind|yaad|याद){WB_R}", digit_norm, re.IGNORECASE):
        target_str = (cancel_match_en.group(1) if cancel_match_en else cancel_match_hi.group(1)).strip()
        id_match = re.search(r"#(\d+)|(?:task|reminder|टास्क|रिमाइंडर)\s*#?(\d+)|^(\d+)$", target_str, re.IGNORECASE)
        task_id = int(id_match.group(1) or id_match.group(2) or id_match.group(3)) if id_match else None

        time_filter = None
        time_match = re.search(rf"{WB_L}(\d{{1,2}}(?::\d{{2}})?\s*(?:am|pm|baje|बजे)?){WB_R}", target_str, re.IGNORECASE)
        if time_match and not task_id:
            time_filter = time_match.group(0).strip()
            target_str = re.sub(re.escape(time_filter), "", target_str).strip()

        target_str = re.sub(
            rf"{WB_L}(?:task|reminder|timer|the|my|wala|wali|wale|ka|ki|ke|ko|कर\s+दो|टास्क|रिमाइंडर|वाला|का|को){WB_R}",
            "",
            target_str,
            flags=re.IGNORECASE,
        ).strip()

        return ParsedTaskIntent(
            intent="cancel",
            task_id=task_id,
            task_title=target_str if not task_id and target_str else None,
            time_filter_str=time_filter,
            raw_text=trimmed,
            language=lang,
        )

    # 4. Check for Reschedule / Move intent
    resched_match = re.search(
        r"^(?:/reschedule|move|reschedule|change|postpone|shift)\s+(?:task\s+|reminder\s+|my\s+)?(.*?)\s+(?:to|at|for|ko|par|pe)\s+(.*)$",
        digit_norm,
        re.IGNORECASE,
    )
    if not resched_match:
        resched_match = re.search(
            rf"^(?:task|reminder|timer|टास्क|रिमाइंडर)\s*(#?\d+|.*?)\s+(?:ko|को)\s+(.*?)\s+(?:par|pe|ko|shift|change|reschedule|kar|कर|शिफ्ट).*$",
            digit_norm,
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
            language=lang,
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
            language=lang,
        )

    # Fallback for unrecognized intent
    if lang == "hinglish":
        unknown_err = (
            "Mujhe is reminder ki date aur time samajh nahi aayi.\n\n"
            "💡 *Aise likh kar dekhein:*\n"
            "• _Kal subah 9 baje gym jaana yaad dila dena_\n"
            "• _2 ghante baad paani peene ka timer set kar do_\n"
            "• _Aaj shaam 5 baje Rahul ko call karne ka reminder laga do_\n"
            "• _आज शाम 6 बजे दूध लाना याद दिला देना_"
        )
    else:
        unknown_err = (
            "Could not detect the date and time for this reminder.\n\n"
            "💡 *Try formats like:*\n"
            "• _Remind me tomorrow at 5 PM to call Rahul_\n"
            "• _Remind me in 2 hours to check the oven_\n"
            "• _Remind me at 8 tonight to go to the gym_\n"
            "• _Tomorrow at 3 PM remind me to send the invoice_"
        )
    return ParsedTaskIntent(
        intent="unknown",
        raw_text=trimmed,
        error_message=unknown_err,
        language=lang,
    )


def parse_natural_language_intent(text: str) -> ParsedTaskIntent:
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

    return _parse_single_task(trimmed)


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
            f"You understand English, Hinglish (Romanized Hindi + English), and Hindi (Devanagari script).\n"
            f"Current datetime: {current_str} ({tz_name})\n"
            f"Current day of week: {now.strftime('%A')}\n\n"
            f"Analyze the following user message: \"{text}\"\n\n"
            f"Extract scheduled tasks and user intent. Return a JSON object with this EXACT structure:\n"
            f"{{\n"
            f'  "intent": "create" | "batch_create" | "list" | "cancel" | "reschedule" | "help" | "unknown",\n'
            f'  "language": "en" | "hinglish",\n'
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
            f"- Set 'language' to 'hinglish' if the user wrote in Hinglish or Hindi (Devanagari or Romanized Hindi), otherwise 'en'.\n"
            f"- If the message has multiple tasks (e.g., 'remind me at 4 PM to call Rahul and at 6 PM to buy milk' or 'shaam 4 baje call aur 6 baje doodh'), set intent to 'batch_create' and put all items into 'tasks'.\n"
            f"- For relative times ('in 2 hours', '2 ghante baad', 'aadhe ghante mein', 'दो घंटे बाद'), compute the exact future time from {current_str}.\n"
            f"- For words like 'tomorrow', 'kal', 'parso', 'aaj raat', 'tonight', 'Friday', 'somvar', calculate the correct target date relative to {current_str}.\n"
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
        detected_lang = data.get("language")
        lang = "hinglish" if (detected_lang in ("hinglish", "hi", "hindi") or detect_language(text) == "hinglish") else "en"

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
                        language=lang,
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
                            language=lang,
                        )
                    )
            if batch_list:
                return ParsedTaskIntent(
                    intent="batch_create",
                    batch_tasks=batch_list,
                    raw_text=text,
                    language=lang,
                )
        elif intent == "list":
            return ParsedTaskIntent(intent="list", raw_text=text, language=lang)
        elif intent == "cancel":
            return ParsedTaskIntent(
                intent="cancel",
                task_id=data.get("cancel_task_id"),
                task_title=data.get("cancel_task_title"),
                raw_text=text,
                language=lang,
            )
        elif intent == "reschedule":
            resched_val = data.get("reschedule_new_time") or data.get("reschedule_new_time_iso")
            resched_dt = _parse_iso_to_target_tz(resched_val, tz)
            return ParsedTaskIntent(
                intent="reschedule",
                reschedule_new_time=resched_dt,
                raw_text=text,
                language=lang,
            )
        elif intent == "help":
            return ParsedTaskIntent(intent="help", raw_text=text, language=lang)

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
                re.search(rf"{WB_L}(and|then|also|aur|phir|fir|और|फिर){WB_R}", det_result.task_title, re.IGNORECASE)
            )
            has_secondary_time = bool(
                re.search(rf"{WB_L}(?:at\s+)?\d{{1,2}}(?::\d{{2}})?\s*(?:am|pm|baje|बजे){WB_R}", det_result.task_title, re.IGNORECASE)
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
