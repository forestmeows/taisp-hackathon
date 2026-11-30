"""bot/messages.py — message text + button layouts. Owner: Dev 3.

All text uses Telegram HTML formatting (<b>bold</b>, <i>italic</i>).
Anything that came from a user or the AI goes through esc() first, so a "<"
inside a forwarded message can't break the formatting.
"""

from datetime import datetime
from html import escape

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from bot.priority import BADGE, SGT
from shared.contract import ChangeLogEntry, Cohort, CrunchWeek, ExtractedItem, Item, Kind, MatchResult, Source, User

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
    "action_needed": "Action", "link": "Link", "cohort_tags": "Cohorts", "kind": "Type", "quota": "Quota",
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


def _short(value: object, limit: int = 160) -> str:
    """fmt_value, cut down so a long 'details' field doesn't flood the chat."""
    text = fmt_value(value)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _item_lines(title, kind, source, deadline, action, cohort_tags) -> list[str]:
    kind_label = getattr(kind, 'value', str(kind or 'Unclassified')).title()
    lines = [f"<b>{esc(title)}</b>", f"{SOURCE_TAG[source]} · {esc(kind_label)}"]
    lines.append(f"⏰ {fmt_date(deadline)}")
    if action:
        lines.append(f"👉 {esc(_short(action, 200))}")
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
        lines.append(f"• {label}: <s>{esc(_short(old))}</s> → <b>{esc(_short(new))}</b>")
    lines += ["", "<b>Same item?</b>"]
    return "\n".join(lines)


def format_locked_diff(match: MatchResult, item: Item) -> str:
    """A non-publisher forwarded a newer version of a public listing."""
    lines = [f"🔁 This looks like an update to a public listing: <b>{esc(item.title)}</b>", "", "What changed:"]
    for field, (old, new) in match.changes.items():
        lines.append(f"• {FIELD_LABEL.get(field, field)}: <s>{esc(_short(old))}</s> → <b>{esc(_short(new))}</b>")
    lines += ["", "🔒 Only its publisher can change the public listing (to protect important details).",
              "Send them your version, or keep your own private copy:"]
    return "\n".join(lines)


def format_suggestion(from_name: str, item: Item, changes: dict) -> str:
    lines = [f"📨 <b>{esc(from_name)}</b> forwarded a newer version of your listing <b>{esc(item.title)}</b>:"]
    for field, (old, new) in changes.items():
        lines.append(f"• {FIELD_LABEL.get(field, field)}: <s>{esc(_short(old))}</s> → <b>{esc(_short(new))}</b>")
    lines.append("\nIf it's right: /browse → ✏️ Edit on your listing (savers get a 🔔 update).")
    return "\n".join(lines)


def split_long(text: str, limit: int = 3900) -> list[str]:
    """Telegram rejects messages over 4096 characters: split on line breaks."""
    if len(text) <= limit:
        return [text]
    parts, current = [], ""
    for line in text.split("\n"):
        while len(line) > limit:                       # one giant line: hard cut
            parts.append(line[:limit]); line = line[limit:]
        if len(current) + len(line) + 1 > limit:
            parts.append(current); current = ""
        current = f"{current}\n{line}" if current else line
    if current:
        parts.append(current)
    return parts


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
    lines = [f"🔔 <b>Update</b> to something on your list: <b>{esc(item.title)}</b>"]
    for field, (old, new) in match.changes.items():
        lines.append(f"• {FIELD_LABEL.get(field, field)}: <s>{esc(_short(old))}</s> → <b>{esc(_short(new))}</b>")
    lines.append("\n/mylist to see your updated list.")
    return "\n".join(lines)


HIGH_DEMAND_SAVES = 10   # no quota set: show 🔥 High demand from this many saves


def slots(n: int) -> str:
    return f"{n} slot" if n == 1 else f"{n} slots"


def demand_badge(item: Item, total_saves: int) -> str:
    """Non-blocking demand signal. Saving is never limited — scholars decide for themselves."""
    if item.quota is not None and total_saves > item.quota:
        return f"⚠️ <b>Oversubscribed</b> ({total_saves} saved · {slots(item.quota)})"
    if item.quota is not None:
        return f"🎯 {total_saves} saved · {slots(item.quota)}"
    if total_saves >= HIGH_DEMAND_SAVES:
        return f"🔥 <b>High demand</b> ({total_saves} saved)"
    return ""


def format_browse_item(item: Item, cohort_count: int, cohort: Cohort, already_saved: bool,
                       total_saves: int = 0, is_publisher: bool = False, is_new: bool = False) -> str:
    text = ("🆕 <i>Newly shared by a TAISP member</i>\n" if is_new else "") + format_item(item)
    if item.cohort_tags and cohort not in item.cohort_tags:
        if all(tag.value > cohort.value for tag in item.cohort_tags):   # only LATER years
            text += f"\n🌱 Start preparing — this is for {esc(fmt_value(item.cohort_tags))}"
        else:
            text += f"\nℹ️ Mainly for {esc(fmt_value(item.cohort_tags))}"
    text += f"\n👥 {cohort_count} in your cohort ({cohort.value}) saved this"
    badge = demand_badge(item, total_saves)
    if badge:
        text += f"\n{badge}"
    if already_saved:
        text += "\n✅ On your list"
    if is_publisher:
        text += "\n📢 <i>You published this — only you can edit it</i>"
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


PUBLISH_PROMPT = (
    "📢 <b>Publish to /browse</b>\n"
    "Forward, paste or screenshot the opportunity or event you want to share with every TAISP scholar.\n\n"
    "It goes on /browse only — not your /mylist (✅ Accept it there if you want it too). "
    "Only you can edit it later.\n"
    "<i>Shortcut: <code>/publish</code> followed by the text, or a photo captioned <code>/publish</code>.</i>\n"
    "/cancel to stop."
)


def format_choice(extracted: ExtractedItem) -> str:
    """Preview card for a new opportunity/event: nothing is saved until the user chooses."""
    return (f"🔎 <b>Found an opportunity/event</b>\n\n{format_extracted(extracted)}\n\n"
            "<b>Where should it go?</b>\n"
            "• 📢 <b>Publish to /browse only</b> — share with all TAISP scholars, not on your list\n"
            "• 💾 <b>Save to /mylist</b> — just for you (you can still 📢 share later)\n"
            "• 📢 <b>Publish & Save</b> — both")


def format_publish_result(item: Item, saved_too: bool, cohort_count: int, cohort: Cohort,
                          clashes: list[Item], crunch: list[CrunchWeek]) -> str:
    lines = [f"📢 <b>Published to /browse for all TAISP scholars!</b>", "", format_item(item),
             f"👥 {cohort_count} in your cohort ({cohort.value}) saved this", ""]
    if saved_too:
        lines.append("💾 Also saved to your /mylist.")
        if clashes:
            lines += ["⚠️ <b>Clash!</b> Due within a day of:"]
            lines += [f"• {esc(c.title)} ({fmt_date(c.deadline)})" for c in clashes]
        for week in crunch:
            if any(i.id == item.id for i in week.items):
                lines.append(f"🔥 <b>Crunch week — {esc(week.week_label)}:</b> {esc(week.advice)}")
    else:
        lines.append("Not on your personal /mylist — tap <b>✅ Accept</b> below if you want it there.")
    lines += ["🔒 Only you can change it: ✏️ Edit (or forward a newer version) and everyone who saved it gets a 🔔 update.",
              "Limited slots? 🎯 Set Quota. Changed your mind? 🗑️ Unpublish."]
    return "\n".join(lines)


def format_published(item: Item, cohort_count: int, cohort: Cohort) -> str:
    return (f"📢 <b>Published to /browse for all TAISP scholars!</b>\n\n{format_item(item)}\n"
            f"👥 {cohort_count} in your cohort ({cohort.value}) saved this\n\n"
            "It's no longer on your personal /mylist — tap <b>✅ Accept</b> below if you want it there too.\n"
            "🔒 Only you can change it: ✏️ Edit (or forward a newer version) and everyone who saved it gets a 🔔 update.\n"
            "Limited slots? 🎯 Set Quota. Changed your mind? 🗑️ Unpublish.")


QUOTA_PROMPT = (
    "🎯 How many slots does <b>{title}</b> have?{current}\n\n"
    "Reply with a number like <code>3</code>, or <code>none</code> to remove the quota.\n"
    "<i>Saving is never blocked — /browse just shows ⚠️ Oversubscribed when saves exceed the slots.</i>\n"
    "/cancel to stop."
)


def format_quota_prompt(item: Item) -> str:
    current = f"\nCurrently: {slots(item.quota)}." if item.quota else ""
    return QUOTA_PROMPT.format(title=esc(item.title), current=current)


def format_unpublished(item: Item, copies: int, kept: bool) -> str:
    text = f"🗑️ <b>Unpublished</b> <s>{esc(item.title)}</s> — removed from /browse for everyone."
    if kept:
        text += "\nIt's still on your own /mylist."
    if copies:
        text += f"\n{copies} other scholar(s) who saved it keep their own private copy."
    return text


def is_overdue(item: Item, now: datetime | None = None) -> bool:
    """Assignments and uncertain types stay tracked after a confirmed deadline."""
    if item.deadline is None or item.kind in (Kind.EXAM, Kind.OPPORTUNITY):
        return False
    deadline = item.deadline if item.deadline.tzinfo else item.deadline.replace(tzinfo=SGT)
    return deadline < (now or datetime.now(SGT))


def format_my_list_header(
    items: list[Item], levels: dict[int, tuple[str, bool]], now: datetime | None = None,
) -> str:
    if not items:
        return "📋 Your list is empty (or everything is done 🎉). Forward me anything to add to it!"
    counts = {level: sum(1 for lv, _ in levels.values() if lv == level) for level in BADGE}
    by_source = {src: sum(1 for i in items if i.source == src) for src in Source}
    sources = " · ".join(f"{SOURCE_TAG[src]} {n}" for src, n in by_source.items() if n)
    overdue = sum(is_overdue(item, now) for item in items)
    overdue_line = f'\n⚠️ {overdue} overdue item(s)' if overdue else ''
    return (f"📋 <b>Your list</b> — {len(items)} saved item(s), most important first\n"
            f"{BADGE['HIGH']} {counts['HIGH']} · {BADGE['MEDIUM']} {counts['MEDIUM']} · {BADGE['LOW']} {counts['LOW']}\n"
            f"{sources}{overdue_line}\n\n"
            "Select an item below for <b>🔼 Priority</b>, <b>✏️ Edit</b>, "
            "<b>📎 Original Message</b> or <b>✅ Done / Delete</b>.")


def format_my_list_item(
    item: Item, level: str, overridden: bool, now: datetime | None = None,
) -> str:
    who = " (set by you)" if overridden else ""
    status = '\n⚠️ <b>Overdue</b>' if is_overdue(item, now) else ''
    return f"{BADGE[level]}{who}{status}\n{format_item(item)}"


def _my_list_entry(item: Item, number: int, level: str, now: datetime) -> str:
    """Compact entries leave room for several items in one Telegram message."""
    status = ' · ⚠️ <b>Overdue</b>' if is_overdue(item, now) else ''
    text = (f'{number}. {BADGE[level]}{status}\n'
            f'<b>{esc(_short(item.title, 120))}</b> · {SOURCE_TAG[item.source]}\n'
            f'⏰ {fmt_date(item.deadline)}')
    if item.action_needed:
        text += f'\n👉 {esc(_short(item.action_needed, 100))}'
    return text


def my_list_pages(
    items: list[Item], levels: dict[int, tuple[str, bool]], now: datetime,
) -> list[list[Item]]:
    """Bound both keyboard size and text length; no items are discarded."""
    pages, page, size = [], [], 0
    for number, item in enumerate(items, start=1):
        entry = _my_list_entry(item, number, levels[item.id][0], now)
        # Count UTF-16 units conservatively, including HTML markup. Leave room
        # for the heading/footer below Telegram's 4096-character message limit.
        length = len(entry.encode('utf-16-le')) // 2 + 2
        if page and (size + length > 3200 or len(page) >= 8):
            pages.append(page)
            page, size = [], 0
        page.append(item)
        size += length
    if page:
        pages.append(page)
    return pages or [[]]


def format_my_list_page(
    items: list[Item], levels: dict[int, tuple[str, bool]], page: int,
    total_pages: int, start_number: int, now: datetime,
) -> str:
    heading = f'📋 <b>Your items</b> · Page {page + 1}/{total_pages}'
    if not items:
        return heading + '\n\nNo items to show. Expired exams and opportunities are hidden.'
    entries = [_my_list_entry(item, number, levels[item.id][0], now)
               for number, item in enumerate(items, start=start_number)]
    return heading + '\n\n' + '\n\n'.join(entries) + '\n\nSelect an item to manage it.'


def my_list_page_buttons(
    items: list[Item], page: int, total_pages: int, start_number: int,
) -> InlineKeyboardMarkup | None:
    rows = [[InlineKeyboardButton(
        f'{number}. {_short(" ".join(item.title.split()), 40)}', callback_data=f'li:{item.id}',
    )] for number, item in enumerate(items, start=start_number)]
    navigation = []
    if page > 0:
        navigation.append(InlineKeyboardButton('⬅️ Previous', callback_data=f'lp:{page - 1}'))
    if page + 1 < total_pages:
        navigation.append(InlineKeyboardButton('Next ➡️', callback_data=f'lp:{page + 1}'))
    if navigation:
        rows.append(navigation)
    return InlineKeyboardMarkup(rows) if rows else None


def _edit_template(title: str, deadline: datetime | None) -> str:
    date = f"{deadline:%Y-%m-%d %H:%M}" if deadline else "-"
    return f"<code>{esc(title)} | {date}</code>"


def format_edit_prompt(item: Item) -> str:
    """Shown after tapping ✏️ Edit: current values + how to reply."""
    details = esc(_short(item.details, 400)) if item.details else "—"
    return (
        f"✏️ <b>Editing</b>\n\n"
        f"<b>Title:</b> {esc(item.title)}\n"
        f"<b>Deadline:</b> {fmt_date(item.deadline)}\n"
        f"<b>Details:</b> {details}\n"
        f"<b>Action:</b> {esc(_short(item.action_needed, 200)) if item.action_needed else '—'}\n"
        + (f"<b>Quota:</b> {slots(item.quota)}\n" if item.quota else "")
        + "\n"
        f"Tap to copy, then change it:\n{_edit_template(item.title, item.deadline)}\n\n"
        f"{EDIT_FORMATS}"
    )


def format_edit_done(item: Item, changes: dict, level: str | None) -> str:
    lines = ["✅ <b>Saved your edit</b>"]
    for field, (old, new) in changes.items():
        lines.append(f"• {FIELD_LABEL.get(field, field)}: <s>{esc(_short(old))}</s> → <b>{esc(_short(new))}</b>")
    lines += ["", format_my_list_item(item, level, overridden=False) if level else format_item(item)]
    return "\n".join(lines)


def format_daily_reminder(items: list[Item], levels: dict[int, tuple[str, bool]], window_days: int) -> str:
    """Daily reminder, sorted by priority then deadline (built by the bot so it can use
    each user's own priority overrides)."""
    if not items:
        return f"☀️ <b>Daily reminder</b>\nNothing due in the next {window_days} days. 🎉"
    lines = [f"☀️ <b>Daily reminder</b> — due in the next {window_days} days (+ your 🔴 High items this week):"]
    for item in items:
        level = levels[item.id][0]
        lines.append(f"{BADGE[level][0]} {SOURCE_TAG[item.source].split()[0]} <b>{esc(item.title)}</b> — {fmt_date(item.deadline)}")
        if item.action_needed:
            lines.append(f"     👉 {esc(item.action_needed.splitlines()[0])}")
    lines.append("\n/mylist to tick things off.")
    return "\n".join(lines)


def format_senior_ping(asker_name: str, asker_cohort: Cohort, asker_id: int,
                       asker_username: str | None, item: Item, question: str) -> str:
    """Legacy formatter: never include identity or direct-contact links."""
    return f'🙋 Anonymous question about <b>{esc(item.title)}</b>:\n\n{esc(question)}'


ADVICE_PRIVACY = (
    'Your name and username are hidden from the other person. '
    'The bot operator can access routing IDs and messages. '
    'Avoid identifying details in your text.'
)


def format_advice_message(entry: dict) -> str:
    """Plain text only: no forwarded sender metadata, names, IDs or profile links."""
    role = 'Anonymous junior' if entry['sender_id'] == entry['junior_id'] else 'Anonymous senior'
    title = ' '.join(entry['item_title'].split())[:120]
    return (f'🙋 {role} · Conversation #{entry["thread_id"]}\n{title}\n\n'
            f'{entry["body"]}\n\nReply using the button or Telegram Reply. '
            'Either person can close this conversation.')


def format_advice_receipt(entry: dict, delivered: bool) -> str:
    status = ('✅ Your message was sent anonymously.' if delivered else
              '⚠️ Your message is saved but could not be delivered. Tap Retry to try again.')
    return f'{status}\nConversation #{entry["thread_id"]}\nNames and usernames are hidden from each other.'


def advice_buttons(thread_id: int, retry_message_id: int | None = None) -> InlineKeyboardMarkup:
    first = (InlineKeyboardButton('🔄 Retry delivery', callback_data=f'advretry:{retry_message_id}')
             if retry_message_id is not None else
             InlineKeyboardButton('↩️ Reply anonymously', callback_data=f'advreply:{thread_id}'))
    return InlineKeyboardMarkup([[first, InlineKeyboardButton(
        '🔒 Close', callback_data=f'advclose:{thread_id}',
    )]])


WELCOME = (
    "👋 Welcome to <b>TAISP Deadline Sniper</b>!\n\n"
    "Forward me anything — Telegram messages, poster photos, emails, NTULearn pages — "
    "and I'll sort it into one list with reminders.\n\n"
    "First, which cohort are you in? (After this, /help shows the guide anytime.)"
)

ASK_SENIOR_OPT_IN = (
    "Want to be a <b>senior mentor</b>? Juniors can ping you with questions about "
    "events or opportunities you've done (exchange, internships, masterclasses)."
)

EDIT_FORMATS = (
    "Reply in either format:\n"
    "• <code>Title | 2026-12-05 14:00 | Details</code>\n"
    "   (leave a part as <code>-</code> to keep it; details are optional)\n"
    "• or only what changes, one per line:\n"
    "   <code>title: SC1303 Quiz 2 (15%)</code>\n"
    "   <code>date: 5 Dec 14:00</code>   ·   <code>time: 2pm</code>   ·   <code>date: none</code>\n"
    "   <code>details: Online, open book</code>   ·   <code>action: Revise ch 1–3</code>\n"
    "   <code>quota: 3</code> (slots, for items you publish)\n"
    "No time = 11:59 PM that day. /cancel to stop."
)

FIX_INSTRUCTIONS = "✏️ <b>Fix it</b>\n\n" + EDIT_FORMATS

# The ONE "How to use me" guide: shown at the end of /start onboarding AND by /help.
HELP = (
    "<b>How to use me</b>\n"
    "• Forward or paste any message, email, or screenshot/poster\n"
    "• /mylist — your list, most important first "
    "(🔼 Priority · ✏️ Edit · 📎 Original Message · ✅ Done)\n"
    "• /browse — public TAISP opportunities &amp; events (➕ Accept · 🙋 Ask a senior)\n"
    "• /publish — share an opportunity or event with every TAISP scholar on /browse "
    "(only you, the publisher, can edit it)\n"
    "• /reminders_now — ☀️ <b>daily</b> urgent reminder: what's due in the next 3 days, by priority\n"
    "• /digest_now — 📅 <b>weekly</b> digest: Relevant now vs Start preparing for your cohort\n"
    "• /start — change cohort / senior setting\n"
    "• /help — show this guide again\n"
    "• /cancel — stop what you're doing\n\n"
    "<i>Automatic: ☀️ daily reminder at 8:00 AM, 📅 weekly digest on Sundays.</i>"
)


# ---------------------------------------------------------------------------
# Button layouts
# callback_data must be under 64 bytes, so we use short codes like "acc:12".
# handlers.on_button() reads these codes.
# ---------------------------------------------------------------------------
def mentor_buttons() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("🙋 Yes, I'll mentor", callback_data="mentor:yes"),
        InlineKeyboardButton("Not now", callback_data="mentor:no"),
    ]])


def format_new_year(user: User, old: Cohort) -> str:
    text = (f"🎓 <b>Happy new academic year, {esc(user.name)}!</b>\n"
            f"You've moved up from {old.value} to <b>{user.cohort.value}</b>, so /browse, the digests and "
            f"\"Start preparing\" now follow your new year.")
    if user.is_senior:
        return text + "\n\n🙋 You're still a senior mentor — thank you!"
    return (text + "\n\nNow that you've got a year of TAISP behind you, want to be a <b>senior mentor</b>? "
            "Juniors can ping you about exchanges, internships and masterclasses you've done.")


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


def locked_update_buttons() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("📨 Send to publisher", callback_data="same:suggest"),
        InlineKeyboardButton("➕ Save my own copy", callback_data="same:no"),
    ]])


def same_item_buttons() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ Yes, update it", callback_data="same:yes"),
        InlineKeyboardButton("➕ No, save as new", callback_data="same:no"),
    ]])


def browse_buttons(item: Item, already_saved: bool, is_publisher: bool = False) -> InlineKeyboardMarkup:
    # ✅ Accept is ALWAYS offered when it isn't on your list yet — quota/demand never block it.
    row = []
    if not already_saved:
        row.append(InlineKeyboardButton("✅ Accept", callback_data=f"acc:{item.id}"))
    row.append(InlineKeyboardButton("🙋 Ask anonymously", callback_data=f"ask:{item.id}"))
    rows = [row]
    if is_publisher:
        rows.append([
            InlineKeyboardButton("🎯 Set Quota", callback_data=f"quota:{item.id}"),
            InlineKeyboardButton("✏️ Edit", callback_data=f"edit:{item.id}"),
        ])
        rows.append([InlineKeyboardButton("🗑️ Unpublish", callback_data=f"unpub:{item.id}")])
    return InlineKeyboardMarkup(rows)


def choice_buttons(token: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📢 Publish to /browse only", callback_data=f"ch:pub:{token}")],
        [InlineKeyboardButton("💾 Save to /mylist", callback_data=f"ch:save:{token}")],
        [InlineKeyboardButton("📢 Publish & Save", callback_data=f"ch:both:{token}")],
    ])


def share_button(item: Item) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[InlineKeyboardButton("📢 Share to Public /browse", callback_data=f"pub:{item.id}")]])


def my_list_buttons(item: Item, level: str, has_original: bool = False) -> InlineKeyboardMarkup:
    second_row = [InlineKeyboardButton("✅ Done / Delete", callback_data=f"del:{item.id}")]
    if has_original:
        second_row.insert(0, InlineKeyboardButton("📎 Original Message", callback_data=f"orig:{item.id}"))
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(f"🔼 Priority: {BADGE[level].split()[1]}", callback_data=f"pri:{item.id}"),
            InlineKeyboardButton("✏️ Edit", callback_data=f"edit:{item.id}"),
        ],
        second_row,
    ])


def more_button(next_page: int, total_pages: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        InlineKeyboardButton(f"➡️ More ({next_page + 1}/{total_pages})", callback_data=f"page:{next_page}"),
    ]])
