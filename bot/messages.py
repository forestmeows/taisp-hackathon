"""bot/messages.py — message text + button layouts. Owner: Dev 3.

All text uses Telegram HTML formatting (<b>bold</b>, <i>italic</i>).
Anything that came from a user or the AI goes through esc() first, so a "<"
inside a forwarded message can't break the formatting.
"""

from datetime import datetime
from html import escape

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from shared.contract import ChangeLogEntry, Cohort, CrunchWeek, ExtractedItem, Item, MatchResult, Source

# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
SOURCE_TAG = {
    Source.TAISP: "🎓 TAISP",
    Source.NHC: "🏠 NHC",
    Source.NTU: "🏛 NTU",
    Source.PERSONAL: "👤 PERSONAL",
}

FIELD_LABEL = {
    "title": "Title", "source": "Source", "deadline": "Deadline", "details": "Details",
    "action_needed": "Action", "link": "Link", "cohort_tags": "Cohorts", "kind": "Type",
}


def esc(text: object) -> str:
    """Make text safe to put inside an HTML message."""
    return escape(str(text), quote=False)


def fmt_date(when: datetime | None) -> str:
    """e.g. 'Sat 5 Dec, 5:00 PM' (built by hand so it also works on Windows)."""
    if when is None:
        return "no deadline found"
    hour = when.strftime("%I").lstrip("0")
    return f"{when:%a} {when.day} {when:%b}, {hour}:{when:%M} {when:%p}"


def fmt_value(value: object) -> str:
    """Turn any field value (date, enum, list...) into readable text."""
    if isinstance(value, datetime):
        return fmt_date(value)
    if isinstance(value, list):
        return ", ".join(getattr(v, "value", str(v)) for v in value) or "—"
    if value in (None, ""):
        return "—"
    return str(getattr(value, "value", value))


def _item_lines(title, kind, source, deadline, action, cohort_tags) -> list[str]:
    lines = [f"<b>{esc(title)}</b>", f"{SOURCE_TAG[source]} · {esc(kind.value.title())}"]
    lines.append(f"⏰ {fmt_date(deadline)}")
    if action:
        lines.append(f"👉 {esc(action)}")
    if cohort_tags:
        lines.append(f"🎯 For: {esc(fmt_value(cohort_tags))}")
    return lines


# ---------------------------------------------------------------------------
# Text builders
# ---------------------------------------------------------------------------
def format_item(item: Item) -> str:
    """One item as a short Telegram message (title, source tag, deadline, action)."""
    return "\n".join(_item_lines(item.title, item.kind, item.source, item.deadline,
                                 item.action_needed, item.cohort_tags))


def format_extracted(extracted: ExtractedItem) -> str:
    """Same as format_item, but for something the AI just read (not saved yet)."""
    lines = _item_lines(extracted.title, extracted.kind, extracted.source, extracted.deadline,
                        extracted.action_needed, extracted.cohort_tags)
    if extracted.details:
        lines.append(f"<i>{esc(extracted.details)}</i>")
    return "\n".join(lines)


def format_confirm(extracted: ExtractedItem) -> str:
    """Text for a low-confidence item, shown with ✅ Confirm / ✏️ Fix buttons."""
    pct = round(extracted.confidence * 100)
    return (f"🤔 I'm only <b>{pct}%</b> sure I read this right:\n\n"
            f"{format_extracted(extracted)}\n\n<b>Confirm?</b>")


def format_diff(match: MatchResult, item: Item) -> str:
    """Text showing what changed, e.g. 'Deadline: Sat 5 Dec → Sat 12 Dec'."""
    lines = [f"🔁 This looks like something already tracked: <b>{esc(item.title)}</b>",
             "", "What changed:"]
    for field, (old, new) in match.changes.items():
        label = FIELD_LABEL.get(field, field)
        lines.append(f"• {label}: <s>{esc(fmt_value(old))}</s> → <b>{esc(fmt_value(new))}</b>")
    lines += ["", "<b>Same item?</b>"]
    return "\n".join(lines)


def format_change_log(entries: list[ChangeLogEntry]) -> str:
    if not entries:
        return ""
    lines = ["📜 <b>Change log</b>"]
    for e in entries:
        label = FIELD_LABEL.get(e.field_name, e.field_name)
        lines.append(f"• {e.changed_at:%d %b %H:%M} — {label} updated")
    return "\n".join(lines)


def format_update_notice(item: Item, match: MatchResult) -> str:
    """Sent to everyone else who saved the item."""
    lines = [f"🔔 Update to <b>{esc(item.title)}</b> (on your list):"]
    for field, (old, new) in match.changes.items():
        lines.append(f"• {FIELD_LABEL.get(field, field)}: {esc(fmt_value(old))} → <b>{esc(fmt_value(new))}</b>")
    return "\n".join(lines)


def format_browse_item(item: Item, cohort_count: int, cohort: Cohort, already_saved: bool) -> str:
    text = format_item(item)
    text += f"\n👥 {cohort_count} in your cohort ({cohort.value}) saved this"
    if already_saved:
        text += "\n✅ On your list"
    return text


def format_saved_result(item: Item, clashes: list[Item], crunch: list[CrunchWeek], verb: str = "Added") -> str:
    """After saving/accepting: confirmation + clash warning + crunch-week warning."""
    lines = [f"✅ {verb} to your list:", "", format_item(item)]
    if clashes:
        lines += ["", "⚠️ <b>Clash!</b> Due within a day of:"]
        lines += [f"• {esc(c.title)} ({fmt_date(c.deadline)})" for c in clashes]
    elif item.deadline:
        lines += ["", "No clashes with your other deadlines. 👍"]
    # Only mention crunch weeks that include the item just saved.
    for week in crunch:
        if any(i.id == item.id for i in week.items):
            lines += ["", f"🔥 <b>Crunch week — {esc(week.week_label)}:</b> {esc(week.advice)}"]
    return "\n".join(lines)


def format_my_list(items: list[Item]) -> str:
    if not items:
        return "Your list is empty. Forward me anything to get started!"
    lines = ["📋 <b>Your list</b> (grouped by source)"]
    for source in Source:
        group = [i for i in items if i.source == source]
        if group:
            lines.append(f"\n<b>{SOURCE_TAG[source]}</b>")
            lines += [f"• {esc(i.title)} — {fmt_date(i.deadline)}" for i in group]
    return "\n".join(lines)


def format_senior_ping(asker_name: str, asker_cohort: Cohort, asker_id: int,
                       asker_username: str | None, item: Item, question: str) -> str:
    """The message a senior receives."""
    contact = f"@{esc(asker_username)}" if asker_username else f'<a href="tg://user?id={asker_id}">open chat</a>'
    return (f"🙋 <b>{esc(asker_name)}</b> ({asker_cohort.value}) is asking about "
            f"<b>{esc(item.title)}</b>:\n\n“{esc(question)}”\n\nReply to them: {contact}")


WELCOME = (
    "👋 Welcome to <b>TAISP Deadline Sniper</b>!\n\n"
    "Forward me anything — Telegram messages, poster photos, emails, NTULearn pages — "
    "and I'll sort it into one list with reminders.\n\n"
    "First, which cohort are you in?"
)

ASK_SENIOR_OPT_IN = (
    "Want to be a <b>senior mentor</b>? Juniors can ping you with questions about "
    "events or opportunities you've done (exchange, internships, masterclasses)."
)

FIX_INSTRUCTIONS = (
    "✏️ Send the correct title and deadline in this format:\n"
    "<code>Title ; 5 Dec 2026 18:00</code>\n"
    "(time is optional, e.g. <code>Hall dinner sign-up ; 5 Dec</code>)\n"
    "or /cancel."
)

HELP = (
    "<b>How to use me</b>\n"
    "• Forward or paste any message, or send a photo of a poster\n"
    "• /mylist — your sorted list\n"
    "• /browse — public TAISP opportunities &amp; events\n"
    "• /digest_now — get your daily + weekly digest now\n"
    "• /start — change cohort / senior setting\n"
    "• /cancel — stop what you're doing"
)


# ---------------------------------------------------------------------------
# Button layouts
# callback_data must be under 64 bytes, so we use short codes like "acc:12".
# handlers.on_button() reads these codes.
# ---------------------------------------------------------------------------
def cohort_buttons() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[InlineKeyboardButton(c.value, callback_data=f"cohort:{c.value}") for c in Cohort]])


def senior_buttons() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ Yes", callback_data="senior:yes"),
        InlineKeyboardButton("No", callback_data="senior:no"),
    ]])


def confirm_buttons() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ Confirm", callback_data="conf:ok"),
        InlineKeyboardButton("✏️ Fix", callback_data="conf:fix"),
        InlineKeyboardButton("🗑 Discard", callback_data="conf:no"),
    ]])


def same_item_buttons() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ Yes, update it", callback_data="same:yes"),
        InlineKeyboardButton("➕ No, save as new", callback_data="same:no"),
    ]])


def browse_buttons(item: Item, already_saved: bool) -> InlineKeyboardMarkup:
    row = []
    if not already_saved:
        row.append(InlineKeyboardButton("➕ Accept", callback_data=f"acc:{item.id}"))
    row.append(InlineKeyboardButton("🙋 Ask a senior", callback_data=f"ask:{item.id}"))
    return InlineKeyboardMarkup([row])
