"""ai/extract.py — screenshot/text -> ExtractedItem. Owner: Dev 1."""

from datetime import date as CalendarDate, datetime, timedelta, timezone
import json
import re
from google.genai import types

from ai.gemini import GeminiError, generate_json
from ai.prompts import EXTRACT_PROMPT
from shared.contract import CONFIDENCE_THRESHOLD, Cohort, ExtractedItem, Kind, Source


SGT = timezone(timedelta(hours=8), "SGT")
TEXT_FIELDS = ("title", "details", "action_needed", "org_or_module", "link")
PROPERTIES = {
    **{field: {"type": "STRING"} for field in TEXT_FIELDS},
    "kind": {"type": "STRING", "enum": [kind.value for kind in Kind]},
    "source": {"type": "STRING", "enum": [source.value for source in Source]},
    "deadline": {"type": "STRING", "nullable": True},
    **{field: {"type": "STRING"} for field in (
        "cutoff_date", "cutoff_time", "cutoff_excerpt", "source_evidence",
    )},
    "cohort_tags": {
        "type": "ARRAY",
        "items": {"type": "STRING", "enum": [cohort.value for cohort in Cohort]},
    },
    "confidence": {"type": "NUMBER", "minimum": 0, "maximum": 1},
}


def _image_mime_type(data: bytes) -> str:
    """Identify supported image formats by their file headers."""
    if not data:
        raise ValueError("The image is empty. Attach a valid image.")
    if data.startswith(b"\x89PNG\r\n\x1a\n") and len(data) >= 33 and data[12:16] == b"IHDR":
        return "image/png"
    if data.startswith(b"\xff\xd8\xff") and len(data) >= 10:
        return "image/jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")) and len(data) >= 14:
        return "image/gif"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP" and len(data) >= 20:
        return "image/webp"
    if data[4:8] == b"ftyp" and len(data) >= 16:
        box_size = min(int.from_bytes(data[:4], "big"), len(data))
        brands = {data[8:12], *(data[i:i + 4] for i in range(16, box_size - 3, 4))}
        if brands & {b"heic", b"heix", b"hevc", b"hevx"}:
            return "image/heic"
        if brands & {b"mif1", b"msf1"} and not brands & {b"avif", b"avis"}:
            return "image/heif"
    raise ValueError("Unrecognised image. Supply a valid JPEG, PNG, GIF, WebP, HEIC or HEIF.")


def extract(text: str | None = None, image_bytes: bytes | None = None) -> ExtractedItem:
    """Extract one item from announcement text, an image, or both."""
    has_text = bool(text and text.strip())
    if not has_text and image_bytes is None:
        raise ValueError("Supply announcement text or an image to extract an item.")
    # "today" lets Gemini (and _cutoff_day) work out a missing year, e.g. "5 November".
    payload = {"today": f"{datetime.now(SGT):%A %d %B %Y} (Singapore time)"}
    if has_text:
        # With a photo, the text is the user's own caption about their screenshot.
        payload["user_caption" if image_bytes is not None else "announcement"] = text
    contents = [types.Part.from_text(text=json.dumps(payload, ensure_ascii=False))]
    if image_bytes is not None:
        mime_type = _image_mime_type(image_bytes)
        contents.append(types.Part.from_bytes(data=image_bytes, mime_type=mime_type))

    return generate_json(
        contents,
        EXTRACT_PROMPT,
        {"type": "OBJECT", "properties": PROPERTIES, "required": list(PROPERTIES)},
        validate=lambda data: _parse_item(data, text, image_bytes is not None),
    )


def _normalise_evidence(value: str) -> str:
    return " ".join(value.casefold().split())


def _cutoff_clock(value: str) -> str | None:
    # A range like "2pm-4pm" or "10:00 am to 1:00 pm": the START time matters for reminders.
    value = re.split(r"\s*(?:-|–|—|\bto\b|\buntil\b)\s*", value.strip(), maxsplit=1)[0] or value
    match = re.fullmatch(
        r"(\d{1,2})(?:[:.](\d{2})(?::(\d{2}))?)?\s*(am|pm|a\.m\.|p\.m\.)",
        value.casefold().strip(),
    )
    if match:
        hour, minute, second, period = match.groups()
        if not 1 <= int(hour) <= 12:
            return None
        return f"{int(hour) % 12 + (12 if period.startswith('p') else 0):02}:{minute or '00'}:{second or '00'}"
    match = re.fullmatch(r"(\d{2}):(\d{2})(?::(\d{2}))?\s*(?:h|hrs)?", value.casefold().strip())
    if match:
        hour, minute, second = match.groups()
        return f"{hour}:{minute}:{second or '00'}"
    match = re.fullmatch(r"(\d{2})(\d{2})\s*(?:h|hrs)", value.casefold().strip())
    if match:
        return f"{match[1]}:{match[2]}:00"
    return {"midnight": "00:00:00", "noon": "12:00:00"}.get(value.casefold().strip())


def _cutoff_day(value: str, today: CalendarDate | None = None,
                hint: CalendarDate | None = None) -> CalendarDate | None:
    """Verbatim date text -> date. `hint` is Gemini's own reading of the date, used only
    to settle an ambiguous numeric date like 05/11/2026."""
    value = re.sub(r"\s+", " ", value.strip())
    value = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", value, flags=re.IGNORECASE)        # 5th -> 5
    value = re.sub(r"^(mon|tue|wed|thu|fri|sat|sun)[a-z]*\.?,? ", "", value, flags=re.IGNORECASE)  # "Thu, "
    value = re.sub(r"\s*\([^)]*\)\s*$", "", value)                     # "5 Dec 2026 (Sat)"
    value = re.sub(r"(\d)-([A-Za-z]{3,})-(\d)", r"\1 \2 \3", value)       # "5-Dec-2026"
    value = re.sub(r"^(\d{1,2})\s*[-–]\s*\d{1,2}(?=\s+[A-Za-z])", r"\1", value)  # "5-7 Dec" -> first day
    value = value.replace(",", ", ").replace(" ,", ",")
    value = re.sub(r"\s+", " ", value)
    today = today or datetime.now(SGT).date()
    relative = _relative_day(value, today, hint)
    if relative is not None:
        return relative
    for pattern in ("%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d", "%d %B %Y", "%d %b %Y", "%B %d, %Y", "%b %d, %Y",
                    "%d %b, %Y", "%d %B, %Y", "%B %d %Y", "%b %d %Y"):
        try:
            return datetime.strptime(value, pattern).date()
        except ValueError:
            continue
    # No year stated ("5 November"): use this year, unless that is more than 30 days
    # ago, in which case it must mean next year (e.g. "5 Jan" read in December).
    for pattern in ("%d %B", "%d %b", "%B %d", "%b %d"):
        try:
            parsed = datetime.strptime(f"{value} 2000", f"{pattern} %Y")  # 2000 allows 29 Feb
        except ValueError:
            continue
        for year in (today.year, today.year + 1):
            try:
                candidate = parsed.date().replace(year=year)
            except ValueError:          # 29 Feb in a non-leap year
                continue
            if candidate >= today - timedelta(days=30):
                return candidate
        return None
    # Numeric dates: 30/11/2026, 30-11-26, 30.11.2026 (Singapore day-first) or a
    # US-style portal date such as 11/13/26. If both readings are valid (05/11/2026),
    # trust Gemini's reading of the context (hint), otherwise day-first.
    match = re.fullmatch(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{2}|\d{4})", value)
    if match:
        first, second, year = int(match[1]), int(match[2]), int(match[3])
        year += 2000 if year < 100 else 0
        options = []
        for day, month in ((first, second), (second, first)):    # day-first, then US
            try:
                options.append(CalendarDate(year, month, day))
            except ValueError:
                continue
        if not options:
            return None
        if hint in options:
            return hint
        return options[0]
    # Numeric without a year: "5/12" (day-first; Gemini's hint settles 5/12 vs 12/5).
    match = re.fullmatch(r"(\d{1,2})[/.](\d{1,2})", value)
    if match:
        first, second = int(match[1]), int(match[2])
        options = []
        for day, month in ((first, second), (second, first)):
            for year in (today.year, today.year + 1):
                try:
                    candidate = CalendarDate(year, month, day)
                except ValueError:
                    continue
                if candidate >= today - timedelta(days=30):
                    options.append(candidate)
                    break
        if hint in options:
            return hint
        return options[0] if options else None
    return None


WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


def _relative_day(value: str, today: CalendarDate, hint: CalendarDate | None) -> CalendarDate | None:
    """'today', 'tonight', 'tomorrow', 'Friday', 'this Friday', 'next Friday' (Singapore time)."""
    text = value.strip().lower().rstrip(".")
    if text in ("today", "tonight", "later today", "this evening"):
        return today
    if text in ("tomorrow", "tmr", "tmrw"):
        return today + timedelta(days=1)
    match = re.fullmatch(r"(this |next |coming |this coming )?(mon|tue|tues|wed|thu|thur|thurs|fri|sat|sun)[a-z]*", text)
    if not match:
        return None
    weekday = next(i for i, name in enumerate(WEEKDAYS) if name.startswith(match[2][:3]))
    upcoming = today + timedelta(days=(weekday - today.weekday()) % 7)       # today counts
    # "next Friday" is ambiguous (this coming one, or the one after): Gemini's hint decides,
    # otherwise the one in NEXT week.
    if (match[1] or "").strip() == "next":
        options = [upcoming + timedelta(days=7), upcoming] if upcoming != today else [upcoming + timedelta(days=7)]
        return hint if hint in options else options[0]
    return upcoming


def _parse_item(data: dict, text: str | None, has_image: bool) -> ExtractedItem:
    """Validate decoded values and convert them to the shared Python types."""
    try:
        if data.keys() != PROPERTIES.keys():
            raise ValueError
        if any(not isinstance(data[field], str) for field in TEXT_FIELDS) or not data["title"].strip():
            raise ValueError
        data = data.copy()
        date, time, excerpt, source_evidence = (
            data.pop(field) for field in ("cutoff_date", "cutoff_time", "cutoff_excerpt", "source_evidence")
        )
        if any(not isinstance(value, str) for value in (date, time, excerpt, source_evidence)):
            raise ValueError
        confidence = data["confidence"]
        if type(confidence) not in (int, float) or not 0 <= confidence <= 1:
            raise ValueError
        if not isinstance(data["cohort_tags"], list):
            raise ValueError
        data["cohort_tags"] = list(dict.fromkeys(Cohort(tag) for tag in data["cohort_tags"]))
        data["kind"] = Kind(data["kind"])
        data["source"] = Source(data["source"])
        if data["kind"] in (Kind.ASSIGNMENT, Kind.EXAM):
            data["source"] = Source.NTU
        elif data["source"] is Source.TAISP:
            source_text = _normalise_evidence(source_evidence)
            grounded = has_image or source_text in _normalise_evidence(text or "")
            organiser = re.search(r"\b(taisp|turing ai scholars programme)\b", source_text)
            audience = re.search(r"\b(only|eligible|scholars only|dear|open to)\b", source_text)
            if not grounded or not organiser or audience:
                data["source"] = Source.NTU if re.search(
                    r"\bntu\b", f"{data['org_or_module']} {data['title']}", re.IGNORECASE,
                ) else Source.PERSONAL
                confidence = min(confidence, CONFIDENCE_THRESHOLD - 0.01)
        deadline = data["deadline"]
        evidence = _normalise_evidence(excerpt)
        grounded = bool(evidence) and (has_image or evidence in _normalise_evidence(text or ""))
        cutoff = re.search(
            r"\b(deadline|due|closes?|closing|cutoff|cut-off)\b|"
            r"\bextend\w*\b[^.!?]{0,80}\b(?:nomination|registration|application|submission) period\b|"
            r"\b(?:register|apply|reply|submit|sign[ -]up|nominate)\b[^.!?]{0,140}\bby\b",
            evidence,
        )
        if data["kind"] is Kind.EXAM:
            cutoff = grounded
        data["deadline"] = None
        if deadline is not None:
            if not isinstance(deadline, str) or not re.fullmatch(
                r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?(?:Z|[+-]\d{2}:\d{2})", deadline,
            ):
                raise ValueError
            parsed = datetime.fromisoformat(deadline)
            clock_evidence = re.search(
                r"(?<![\w:])" + re.escape(_normalise_evidence(time)) + r"(?![\w:])", evidence,
            ) if time.strip() else None
            date_start = evidence.find(_normalise_evidence(date))
            # A cutoff date in one clause cannot borrow a clock from the event schedule.
            between = evidence[date_start + len(_normalise_evidence(date)):clock_evidence.start()] if clock_evidence else ""
            if (
                grounded and cutoff and date.strip() and time.strip()
                and date_start >= 0
                and clock_evidence
                and (data["kind"] is Kind.EXAM or not re.search(
                    r"\b(event|workshop|session|talk)\s*(?::|starts|begins|takes place|time|date)|[;!?]",
                    between,
                ))
                and _cutoff_day(date, hint=parsed.date()) == parsed.date()
                and _cutoff_clock(time) == parsed.strftime("%H:%M:%S")
            ):
                data["deadline"] = parsed.astimezone(SGT)
        if data["deadline"] is None:
            data["deadline"], assumed_time = _date_only_deadline(
                data["kind"], date, time, evidence, grounded, bool(cutoff), _gemini_day(deadline),
            )
            if data["deadline"] is not None and assumed_time:
                note = "Time not stated - reminder set for the end of that day."
                data["details"] = f"{data['details']} {note}".strip()
        if data["deadline"] is None and (date or time or excerpt or deadline is not None):
            confidence = min(confidence, CONFIDENCE_THRESHOLD - 0.01)
            if grounded and cutoff and evidence not in _normalise_evidence(data["details"]):
                data["details"] = f"{data['details']} Stated cutoff: {excerpt.strip()}".strip()
        data["confidence"] = float(confidence)
        _polish_title(data, text)
        return ExtractedItem(**data)
    except (ValueError, TypeError, OverflowError):
        raise GeminiError("Gemini returned an invalid extraction. Please try again.",
                          category="invalid_response", stage="extraction_fields") from None


# Switching from a cutoff clause to an event schedule: a clock after this belongs to the event.
SCHEDULE_SWITCH = r"\b(event|workshop|session|talk)\s*(?::|starts|begins|takes place|time|date)|[;!?]"
MODULE_CODE = re.compile(r"\b([A-Z]{2,3}\d{4}[A-Z]?)\b")
WEIGHTAGE = re.compile(r"(?<![\d.])(\d{1,3}(?:\.\d+)?)\s?%")


def _gemini_day(deadline: object) -> CalendarDate | None:
    """The calendar date in Gemini's ISO deadline, if it sent a valid one (used as a hint)."""
    try:
        return datetime.fromisoformat(deadline).date() if isinstance(deadline, str) else None
    except ValueError:
        return None


def _date_only_deadline(
    kind: Kind, date: str, time: str, evidence: str, grounded: bool, has_cutoff_label: bool,
    hint: CalendarDate | None = None,
) -> tuple[datetime | None, bool]:
    """Fallback when the strict check above found no full date + time.

    Accepts a verbatim date even without a time or year, so "Exam on 5 November"
    still becomes a deadline. EXAM and EVENT dates count on their own; other kinds
    still need a cutoff label ("due", "deadline", "register by"...).
    Returns (deadline, time_was_assumed). A missing time becomes 23:59 that day.
    """
    if not (grounded and date.strip()):
        return None, False
    if kind not in (Kind.EXAM, Kind.EVENT) and not has_cutoff_label:
        return None, False
    date_text = _normalise_evidence(date)
    date_start = evidence.find(date_text)
    day = _cutoff_day(date, hint=hint)
    if date_start < 0 or day is None:
        return None, False

    clock = None
    if time.strip():
        found = re.search(r"(?<![\w:])" + re.escape(_normalise_evidence(time)) + r"(?![\w:])", evidence)
        if found:
            if found.start() >= date_start:
                between = evidence[date_start + len(date_text):found.start()]
            else:
                between = evidence[found.end():date_start]
            # Don't borrow an event's start time for a registration cutoff.
            if kind is Kind.EXAM or not re.search(SCHEDULE_SWITCH, between):
                clock = _cutoff_clock(time)
    if clock is None:
        return datetime(day.year, day.month, day.day, 23, 59, tzinfo=SGT), True
    hour, minute, second = (int(part) for part in clock.split(":"))
    return datetime(day.year, day.month, day.day, hour, minute, second, tzinfo=SGT), False


def _polish_title(data: dict, text: str | None) -> None:
    """Coursework/exams: make sure the title has the module code and weightage,
    e.g. "Quiz for Part III" + caption "SC1303 ... worth 15%" -> "SC1303 Quiz for Part III (15%)"."""
    if data["kind"] not in (Kind.ASSIGNMENT, Kind.EXAM):
        return
    places = [data["title"], data["org_or_module"], text or "", data["details"]]
    code = next((m.group(1) for place in places if (m := MODULE_CODE.search(place.upper()))), None)
    if code and code not in data["title"].upper():
        data["title"] = f"{code} {data['title']}"
    if code and not data["org_or_module"]:
        data["org_or_module"] = code
    weight = next((m.group(1) for place in (text or "", data["details"], data["title"])
                   if (m := WEIGHTAGE.search(place))), None)
    if weight and "%" not in data["title"]:
        data["title"] = f"{data['title']} ({weight}%)"
    if weight and f"{weight}%" not in data["details"]:
        data["details"] = f"{data['details']} Weightage: {weight}%.".strip()


def fake_extract(text: str | None = None, image_bytes: bytes | None = None) -> ExtractedItem:
    """Return deterministic fixtures without loading configuration or calling Gemini."""
    # Match whole sample messages so each fixture gives the same result every time.
    sample = " ".join((text or "").casefold().split())
    if sample == "demo: taisp year 2 masterclass":
        return ExtractedItem(
            title="TAISP Masterclass",
            kind=Kind.EVENT,
            source=Source.TAISP,
            org_or_module="TAISP Office",
            cohort_tags=[Cohort.Y2],
            confidence=0.95,
        )

    opportunity_days = {
        "demo: berkeley exchange original": 5,
        "demo: berkeley exchange revised": 12,
    }
    if sample in opportunity_days:
        return ExtractedItem(
            title="Berkeley Exchange",
            kind=Kind.OPPORTUNITY,
            source=Source.TAISP,
            deadline=datetime(2026, 12, opportunity_days[sample], 17, tzinfo=SGT),
            action_needed="Submit the exchange application",
            org_or_module="TAISP Office",
            cohort_tags=[Cohort.Y3],
            confidence=0.95,
        )

    if sample == "demo: cropped nhc announcement":
        return ExtractedItem(
            title="NHC Announcement",
            kind=Kind.EVENT,
            source=Source.NHC,
            details="The deadline is unreadable in the cropped announcement.",
            confidence=0.45,
        )

    # Unknown messages and photo-only inputs go through the bot's confirmation flow.
    return ExtractedItem(
        title="Unrecognised item",
        kind=Kind.EVENT,
        source=Source.PERSONAL,
        details="Please confirm the item details.",
        confidence=0.45,
    )
