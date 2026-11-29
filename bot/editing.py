"""bot/editing.py — understands the user's "edit this item" replies. Owner: Dev 3.

Used by ✏️ Edit in /mylist and by ✏️ Fix on a low-confidence item. Accepted formats:

    1. Pipe format     SC1303 Quiz 2 (15%) | 2026-11-05 14:00 | Online, open book
                       (title | date | details; leave a part empty or "-" to keep it;
                        details can be left off completely)
    2. One field per line (any order, any subset):
                       title: SC1303 Quiz 2 (15%)
                       date: 5 Nov 2026 14:00        (or deadline: / due:)
                       time: 14:00                   (keeps the date, changes the time)
                       details: Online, open book
                       action: Revise chapters 1-3
                       quota: 3                      (slots; "quota: none" removes it)
                       date: none                    (removes the deadline)
    3. Old Fix format  Hall dinner sign-up ; 5 Dec 18:00
    4. Just a title    SC1303 Quiz 2       (or just a date: "5 Dec 14:00" changes only the date)

Dates: 2026-11-05, 2026-11-05 14:00, 5 Nov, 5 November 2026, 5 Nov 2pm ...
A date without a time means 23:59 that day.
"""

import re
from datetime import datetime, time, timedelta, timezone

SGT = timezone(timedelta(hours=8), "SGT")
CLEAR = object()   # "date: none" -> remove the deadline

KEYS = {
    "title": "title", "name": "title",
    "date": "deadline", "deadline": "deadline", "due": "deadline",
    "time": "time",
    "details": "details", "detail": "details", "notes": "details", "note": "details",
    "action": "action_needed", "todo": "action_needed",
    "quota": "quota", "slots": "quota",
}
KEY_LINE = re.compile(r"^\s*(" + "|".join(KEYS) + r")\s*[:=]\s*(.*)$", re.IGNORECASE)
KEEP = {"", "-", "same", "keep"}
NO_DATE = {"none", "no deadline", "clear", "remove", "no date"}


class EditError(ValueError):
    """The reply couldn't be understood. The message is safe to show the user."""


def parse_time(text: str) -> time | None:
    """'14:00', '2pm', '2:30 pm', '1400', '1400h' -> time."""
    text = text.strip().lower().replace(".", ":")
    match = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)", text)
    if match:
        hour, minute, period = int(match[1]), int(match[2] or 0), match[3]
        if 1 <= hour <= 12 and minute < 60:
            return time(hour % 12 + (12 if period == "pm" else 0), minute)
        return None
    match = re.fullmatch(r"(\d{1,2}):(\d{2})|(\d{2})(\d{2})\s*h?(?:rs)?", text)
    if match:
        hour, minute = (int(match[1]), int(match[2])) if match[1] else (int(match[3]), int(match[4]))
        if hour < 24 and minute < 60:
            return time(hour, minute)
    return None


def parse_date(text: str, now: datetime | None = None) -> datetime:
    """Turn the user's date text into an SGT datetime. Raises EditError if it can't."""
    now = now or datetime.now(SGT)
    text = re.sub(r"\s+", " ", text.strip().replace(",", " "))
    text = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", text, flags=re.IGNORECASE)
    text = re.sub(r"^(mon|tue|wed|thu|fri|sat|sun)[a-z]*\.? ", "", text, flags=re.IGNORECASE)

    # Split off a trailing time like "14:00", "2pm", "2:30 pm", "1400h".
    clock = None
    match = re.search(r"(?:\s|T|^)(\d{1,2}(?::\d{2})?\s*(?:am|pm)|\d{1,2}:\d{2}|\d{4}\s*h(?:rs)?)$", text, re.IGNORECASE)
    if match and not re.fullmatch(r"\d{4}", text):
        clock = parse_time(match.group(1))
        if clock is not None:
            text = text[:match.start()].strip()

    day = None
    for fmt in ("%Y-%m-%d", "%d %b %Y", "%d %B %Y", "%d/%m/%Y", "%b %d %Y", "%B %d %Y"):
        try:
            day = datetime.strptime(text.title() if "%b" in fmt or "%B" in fmt else text, fmt).date()
            break
        except ValueError:
            continue
    if day is None:  # no year: this year, or next year if that's already >30 days ago
        for fmt in ("%d %b", "%d %B", "%b %d", "%B %d", "%d/%m"):
            try:
                parsed = datetime.strptime(f"{text.title()} 2000", f"{fmt} %Y").date()
            except ValueError:
                continue
            for year in (now.year, now.year + 1):
                try:
                    candidate = parsed.replace(year=year)
                except ValueError:
                    continue
                if candidate >= (now - timedelta(days=30)).date():
                    day = candidate
                    break
            break
    if day is None:
        # Same understanding as the AI side: 'tomorrow', 'next Fri', '5-Dec-2026', '2026/12/05', '5/12'...
        from ai.extract import _cutoff_day
        day = _cutoff_day(text, today=now.date())
    if day is None:
        raise EditError(f"I couldn't read the date “{text}”. Try 2026-12-05, 5 Dec 14:00 or tomorrow 2pm.")
    return datetime.combine(day, clock or time(23, 59), tzinfo=SGT)


def parse_quota(text: str) -> object:
    """'3' -> 3, 'none' -> CLEAR. Raises EditError otherwise."""
    text = text.strip().lower()
    if text in NO_DATE or text in {"0", "no quota", "unlimited"}:
        return CLEAR
    if text.isdigit() and int(text) >= 1:
        return int(text)
    raise EditError(f"The quota must be a whole number like 3 (or none), not “{text}”.")


def parse_edit(reply: str, current_deadline: datetime | None = None,
               now: datetime | None = None) -> dict[str, object]:
    """Return only the fields the user wants to change, e.g.
    {"title": "...", "deadline": datetime | CLEAR, "details": "...", "action_needed": "..."}."""
    reply = reply.strip()
    if not reply:
        raise EditError("That reply was empty.")
    lines = reply.splitlines()

    raw: dict[str, str] = {}
    if any(KEY_LINE.match(line) for line in lines):
        key = None
        for line in lines:
            found = KEY_LINE.match(line)
            if found:
                key = KEYS[found[1].lower()]
                raw[key] = found[2].strip()
            elif key:                                   # a continuation line (multi-line details)
                raw[key] += "\n" + line.strip()
    elif "|" in reply:
        parts = [part.strip() for part in reply.split("|")]
        if len(parts) > 3:
            raise EditError("Use at most 3 parts: Title | Date | Details")
        for key, part in zip(("title", "deadline", "details"), parts):
            raw[key] = part
    elif ";" in reply:
        title, _, date = (part.strip() for part in reply.partition(";"))
        raw = {"title": title, "deadline": date}
    else:
        try:                       # a bare "5 Dec" or "2026-12-05 14:00" means the date
            parse_date(reply, now)
            raw = {"deadline": reply}
        except EditError:
            raw = {"title": reply}

    fields: dict[str, object] = {}
    for key, value in raw.items():
        if value.lower() in KEEP:
            continue
        if key == "deadline":
            fields["deadline"] = CLEAR if value.lower() in NO_DATE else parse_date(value, now)
        elif key == "time":
            continue  # handled below
        elif key == "quota":
            fields["quota"] = parse_quota(value)
        else:
            fields[key] = value

    if "time" in raw and raw["time"].lower() not in KEEP:
        clock = parse_time(raw["time"])
        if clock is None:
            raise EditError(f"I couldn't read the time “{raw['time']}”. Try 14:00 or 2pm.")
        base = fields.get("deadline")
        base = current_deadline if base is None or base is CLEAR else base
        if base is None:
            raise EditError("Add a date too, e.g. date: 5 Dec 14:00")
        fields["deadline"] = base.astimezone(SGT).replace(hour=clock.hour, minute=clock.minute, second=0)

    if "title" in fields and not str(fields["title"]).strip():
        raise EditError("The title can't be empty.")
    if not fields:
        raise EditError("I didn't find anything to change.")
    return fields
