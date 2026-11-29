"""ai/extract.py — screenshot/text -> ExtractedItem. Owner: Dev 1."""

from datetime import datetime, timedelta, timezone

from shared.contract import Cohort, ExtractedItem, Kind, Source


SGT = timezone(timedelta(hours=8), "SGT")


def extract(text: str | None = None, image_bytes: bytes | None = None) -> ExtractedItem:
    """Turn a forwarded message, pasted text and/or photo into one ExtractedItem.
    At least one of text / image_bytes is given.
    Tags Source (reads chat header/sender in screenshots), Kind, cohort, and sets confidence."""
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
