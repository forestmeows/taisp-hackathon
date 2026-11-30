"""bot/handlers.py — Telegram command and message handlers. Owner: Dev 3.

Flow overview
-------------
/start      -> pick cohort -> senior yes/no -> save_user()
any input   -> extract() -> (low confidence? "Confirm?") -> find_match()
                -> match with changes? "Same item?" -> update_item() + notify every saver
                -> no match           -> save_item() to /mylist + clash/crunch check
/publish    -> the next forward / paste / screenshot (or '/publish <text>', or a photo captioned
               '/publish') goes straight to /browse — NOT onto the publisher's /mylist
/mylist     -> summary + combined paged list; select an item for Priority / Edit / Done
/browse     -> upcoming public items, 5 per page, with save counts + [Accept] [Ask a senior]
/reminders_now -> the daily urgent reminder: due within 3 days, by priority (same as the 08:00 push)
/digest_now    -> the weekly digest: Relevant now vs Start preparing, by cohort (same as Sunday's)
📢 Share       -> a saved OPPORTUNITY/EVENT (never PERSONAL / assignments / exams) can be
                  published to /browse with one tap
📎 Original Message -> every save remembers the user's own message (forward / text / screenshot),
                  so /mylist can reply to it later
/demo_setup -> DEMO ONLY: copy the seeded demo coursework onto your list
/demo_push  -> DEMO ONLY: run the real 08:00 / Sunday push jobs in ~20 s, for everyone
1 August     -> everyone moves up a year (Y1→Y2→Y3→Y4) and is invited to be a senior mentor
               (/demo_new_year shows this for just you). Y1s are never asked at /start.

Every AI/data call goes through bot/backend.py (never ai/ or data/ directly).
Expired exams/opportunities are hidden from /mylist. Assignments and uncertain
types stay visible as overdue. /browse and reminders still exclude expired items.

"Memory" between messages: context.user_data is a dict PTB keeps per user.
    "cohort"        cohort picked during /start (before the senior question)
    "pending"       an ExtractedItem waiting for Confirm / Fix
    "pending_source" (chat_id, message_id) of the message that pending item came from
    "pending_match" (MatchResult, ExtractedItem, source) waiting for "Same item?"
    "awaiting"      "fix", "ask", "edit", "quota" or "publish" -> what the user's NEXT message is for
    "pending_publish" True if the pending (low-confidence) item came from /publish
    "ask_item"      item id the user is asking seniors about
    "advice_thread" conversation selected by Reply (routing itself persists in SQLite)
    "edit_item"     item id the user is editing
    "quota_item"    item id the publisher is setting a 🎯 quota for
"""

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from telegram import Message, ReplyParameters, Update
from telegram.constants import ParseMode
from telegram.error import BadRequest, TelegramError
from telegram.ext import ContextTypes

from bot import academic_year, backend, priority
from bot import messages as msg
from bot.editing import CLEAR, EditError, parse_edit, parse_quota
from shared.contract import (
    CONFIDENCE_THRESHOLD, DAILY_WINDOW_DAYS, Cohort, ExtractedItem, Item, Kind, MatchResult, Source, User,
)

log = logging.getLogger(__name__)

HTML = ParseMode.HTML
SGT = timezone(timedelta(hours=8), "SGT")
BROWSE_PAGE_SIZE = 5
HIGH_PRIORITY_LOOKAHEAD_DAYS = 7  # 🔴 High items show in the daily reminder a week ahead
PUBLISH_WINDOW = timedelta(minutes=10)  # after /publish, how long the next message counts as "publish this"

# (chat_id, message_id) of the user's own Telegram message an item came from, or None.
MessageRef = tuple[int, int] | None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _now() -> datetime:
    return datetime.now(SGT)


def _as_sgt(when: datetime) -> datetime:
    return when if when.tzinfo else when.replace(tzinfo=SGT)


def is_upcoming(item: Item, now: datetime | None = None) -> bool:
    """Bug #1: False once the deadline has passed. Items with no deadline stay visible."""
    return item.deadline is None or _as_sgt(item.deadline) >= (now or _now())


def _my_list_items_for(telegram_id: int, now: datetime | None = None) -> list[Item]:
    """Hide expired exams/opportunities; retain other types until Done/Delete."""
    now = now or _now()
    return [item for item in backend.items_for_user(telegram_id)
            if is_upcoming(item, now) or item.kind not in (Kind.EXAM, Kind.OPPORTUNITY)]


def _expiry_note(item: Item) -> str:
    if is_upcoming(item):
        return ''
    if item.kind in (Kind.EXAM, Kind.OPPORTUNITY):
        return '\n\n⌛ This deadline has passed, so this item is hidden from /mylist.'
    return '\n\n⚠️ Overdue: this item stays in /mylist until you mark it Done / Delete.'


async def _require_user(update: Update) -> User | None:
    """Return the subscribed user, or tell them to /start first."""
    user = backend.get_user(update.effective_user.id)
    if user is None:
        await update.effective_message.reply_text("👋 Please tap /start first to join the TAISP community.")
    return user


def _origin_name(message: Message) -> str | None:
    """Name of the chat/person a forwarded message came from (e.g. 'Hall 6 NHC'), if any.
    Gives the AI strong evidence for TAISP / NHC / NTU tagging."""
    origin = message.forward_origin
    if origin is None:
        return None
    for attr in ("chat", "sender_chat"):          # forwarded from a channel / group
        chat = getattr(origin, attr, None)
        if chat is not None and getattr(chat, "title", None):
            return chat.title
    person = getattr(origin, "sender_user", None)  # forwarded from a person
    if person is not None:
        return person.full_name
    return getattr(origin, "sender_user_name", None)  # person with hidden account


async def _safe_send(context: ContextTypes.DEFAULT_TYPE, chat_id: int, text: str, html: bool = True) -> bool:
    """Send a message to someone else. Returns False instead of crashing if Telegram
    refuses (seeded demo accounts, or someone who blocked the bot)."""
    if backend.is_demo_account(chat_id):
        return False  # made-up seed id: Telegram can't deliver, so don't even try
    try:
        for part in msg.split_long(text):      # Telegram's limit is 4096 characters per message
            await context.bot.send_message(chat_id=chat_id, text=part, parse_mode=HTML if html else None)
        return True
    except TelegramError as error:
        log.info("Could not message %s (%s)", chat_id, error)
        return False


async def _quietly(coro) -> None:
    """Run a small edit (e.g. remove buttons) and ignore 'message is not modified' errors."""
    try:
        await coro
    except BadRequest as error:
        log.debug("Ignored edit error: %s", error)


def _ai_error_text(error: Exception) -> str:
    if isinstance(error, backend.GeminiError):
        return f"😵 {error}"           # Dev 1's messages are safe to show
    if isinstance(error, ValueError):
        return f"😵 {error}"           # e.g. "Unrecognised image..."
    return "😵 Sorry, I couldn't read that. Try again in a moment, or paste the text."


# ---------------------------------------------------------------------------
# /start onboarding
# ---------------------------------------------------------------------------
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/start — subscribe: pick cohort, opt in as senior, join the community."""
    context.user_data.clear()
    await update.effective_message.reply_text(msg.WELCOME, parse_mode=HTML, reply_markup=msg.cohort_buttons())


async def _on_cohort(update: Update, context: ContextTypes.DEFAULT_TYPE, value: str) -> None:
    if value == Cohort.Y1.value:
        # Y1s haven't done exchanges/internships yet, so they can't be senior mentors:
        # skip the question. They're asked automatically when they move up to Y2.
        await _finish_onboarding(update, Cohort.Y1, is_senior=False)
        return
    context.user_data["cohort"] = value
    await update.callback_query.edit_message_text(
        f"Cohort: <b>{value}</b> ✅\n\n{msg.ASK_SENIOR_OPT_IN}",
        parse_mode=HTML, reply_markup=msg.senior_buttons(),
    )


async def _on_senior(update: Update, context: ContextTypes.DEFAULT_TYPE, value: str) -> None:
    cohort = context.user_data.pop("cohort", None)
    if cohort is None:
        await update.callback_query.edit_message_text("That menu expired — please tap /start again.")
        return
    await _finish_onboarding(update, Cohort(cohort), is_senior=(value == "yes"))


async def _finish_onboarding(update: Update, cohort: Cohort, is_senior: bool) -> None:
    tg_user = update.effective_user
    existing = backend.get_user(tg_user.id)
    user = backend.save_user(User(
        telegram_id=tg_user.id,
        name=tg_user.first_name,
        cohort=cohort,
        is_senior=is_senior,
        joined_at=existing.joined_at if existing else None,
    ))
    if user.is_senior:
        senior_line = "You're a senior mentor 🙋 — juniors can ping you.\n"
    elif user.cohort == Cohort.Y1:
        senior_line = "🌱 When you move up to Y2 next academic year, I'll ask if you'd like to be a senior mentor.\n"
    else:
        senior_line = ""
    await update.callback_query.edit_message_text(
        f"🎉 <b>Welcome to the TAISP community, {msg.esc(user.name)}!</b> ({user.cohort.value})\n"
        f"{senior_line}\n{msg.HELP}",
        parse_mode=HTML,
    )


# ---------------------------------------------------------------------------
# Forwarded / pasted input
# ---------------------------------------------------------------------------
async def handle_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Any forwarded/pasted text, photo or image file -> extract() -> confirm / find_match() -> save or update."""
    user = await _require_user(update)
    if user is None:
        return
    message = update.effective_message

    # Advice is a private, text-only mailbox. Intercept BEFORE announcement
    # heuristics: questions/replies must never be passed to Gemini by mistake.
    replied = getattr(message, 'reply_to_message', None)
    thread_id = (backend.advice_thread_for_message(user.telegram_id, replied.message_id)
                 if replied is not None and _private_advice_chat(message) else None)
    if thread_id is not None:
        _clear_advice_draft(context)
        context.user_data.update(awaiting='advice_reply', advice_thread=thread_id)
        await _send_advice_reply(message, context, user, thread_id)
        return
    advice_mode = context.user_data.get('awaiting')
    if _is_advice_reply_target(replied):
        current_question = (advice_mode == 'ask' and
                            context.user_data.get('ask_prompt_id') == replied.message_id)
        if not current_question:
            await message.reply_text(
                'That anonymous conversation or draft is no longer available. '
                'Your text was not sent to anyone. Tap Ask anonymously to start again.')
            return
    if advice_mode in ('ask', 'advice_reply'):
        if not _private_advice_chat(message):
            await message.reply_text('Please ask and reply in your private chat with the bot.')
            return
        if not message.text:
            await message.reply_text('Anonymous advice supports text only. Type your message, or /cancel.')
            return
        if advice_mode == 'ask':
            await _send_senior_ping(message, context, user, message.text)
        else:
            await _send_advice_reply(message, context, user, context.user_data.get('advice_thread'))
        return

    # 1. Is this an answer to a question we asked (Fix / Edit / Quota / Ask a senior)?
    #    A forwarded post, an image, or a long announcement is NEVER treated as an answer:
    #    on stage it's easy to forget you tapped ✏️ Edit and then paste the next poster.
    awaiting = context.user_data.pop("awaiting", None)
    publish_at = context.user_data.pop("publish_at", None)
    # The user sent /publish (within the last 10 minutes, so a forward much later isn't published by surprise).
    publish_mode = awaiting == "publish" and publish_at is not None and _now() - publish_at <= PUBLISH_WINDOW
    if awaiting == "publish":
        awaiting = None
    caption = message.caption or ""
    if caption.strip().lower().startswith("/publish"):     # photo with caption "/publish ..."
        publish_mode = True
        caption = caption.strip()[len("/publish"):].strip()
    if awaiting and not _looks_like_answer(message, awaiting):
        for key in ("pending", "pending_source", "pending_publish", "edit_item", "quota_item", "ask_item"):
            if awaiting != "fix" or key not in ("pending", "pending_source", "pending_publish"):
                context.user_data.pop(key, None)
        await message.reply_text("ℹ️ That looks like a new item, so I stopped waiting for your previous answer.")
        awaiting = None
    if awaiting == "fix" and message.text:
        await _apply_fix(message, context, user, message.text)
        return
    if awaiting == "quota" and message.text:
        await _apply_quota(message, context, user, message.text)
        return
    if awaiting == "edit" and message.text:
        await _apply_edit(message, context, user, message.text)
        return

    # 2. Collect text + image. Photos are compressed JPEGs; an image "sent as file"
    #    (e.g. a PNG screenshot) arrives as a document instead.
    #    A photo's CAPTION (e.g. "SC1303 Exam on 5 November worth 15%") is sent to
    #    extract() as text together with the image, so Gemini uses both.
    text = message.text or caption
    image_bytes = None
    if message.photo:
        tg_file = await message.photo[-1].get_file()          # [-1] = biggest size
        image_bytes = bytes(await tg_file.download_as_bytearray())
    elif message.document and (message.document.mime_type or "").startswith("image/"):
        tg_file = await message.document.get_file()
        image_bytes = bytes(await tg_file.download_as_bytearray())
    if not text and not image_bytes:
        await message.reply_text("Send me text or an image (stickers/PDFs aren't supported yet).")
        return
    origin = _origin_name(message)
    if origin:
        text = f"[Forwarded from: {origin}]\n{text or ''}"
    await _extract_and_route(message, context, user, text, image_bytes, publish_mode)


async def _extract_and_route(message: Message, context: ContextTypes.DEFAULT_TYPE, user: User,
                             text: str | None, image_bytes: bytes | None, publish_mode: bool) -> None:
    """Read it with Gemini, then save to /mylist (normal) or publish to /browse (/publish)."""
    # 3. Ask the AI. asyncio.to_thread() runs the slow Gemini call in the background
    #    so the bot keeps answering other people meanwhile.
    status = await message.reply_text("🔍 Reading that…")
    try:
        extracted = await asyncio.to_thread(backend.extract, text=text, image_bytes=image_bytes)
    except Exception as error:  # noqa: BLE001 — any AI failure should give a friendly message
        log.exception("extract() failed")
        await status.edit_text(_ai_error_text(error))
        return
    await _quietly(status.delete())

    # The user's own message (forward / pasted text / screenshot) -> "📎 Original Message" later.
    source: MessageRef = (message.chat_id, message.message_id)

    # 4. Not sure? Ask before saving.
    if extracted.confidence < CONFIDENCE_THRESHOLD:
        context.user_data["pending"] = extracted
        context.user_data["pending_source"] = source
        context.user_data["pending_publish"] = publish_mode
        await message.reply_text(msg.format_confirm(extracted), parse_mode=HTML, reply_markup=msg.confirm_buttons())
        return

    await _route(message, context, user, extracted, source, publish_mode)


async def _route(message: Message, context: ContextTypes.DEFAULT_TYPE, user: User,
                 extracted: ExtractedItem, source: MessageRef, publish_mode: bool) -> None:
    if publish_mode:
        await _publish_new(message, context, user, extracted, source)
    else:
        await _match_or_save(message, context, user, extracted, source)


def _looks_like_answer(message: Message, awaiting: str) -> bool:
    if message.forward_origin is not None or message.photo or message.document or not message.text:
        return False
    return len(message.text) <= (1500 if awaiting == "ask" else 600)


def _without_blank_changes(changes: dict[str, tuple[object, object]]) -> dict[str, tuple[object, object]]:
    """Bug #4: a field the AI couldn't see in the NEW post (empty) must not wipe what
    we already have. Keep only changes that bring a real new value."""
    return {field: (old, new) for field, (old, new) in changes.items()
            if new not in (None, "", [])}


def _remember_original(user: User, item_id: int, source: MessageRef) -> None:
    if source is not None:
        backend.set_original(user.telegram_id, item_id, *source)


async def _match_or_save(message: Message, context: ContextTypes.DEFAULT_TYPE,
                         user: User, extracted: ExtractedItem, source: MessageRef = None) -> None:
    """Check "same item?" against the user's list + the public repository, then save or show the diff.
    (Expired items ARE included here on purpose: an "extended deadline" post must match them.)"""
    mine = backend.items_for_user(user.telegram_id)
    mine_ids = {item.id for item in mine}
    candidates = mine + [p for p in backend.public_items() if p.id not in mine_ids]

    try:
        match = await asyncio.to_thread(backend.find_match, extracted, candidates)
    except Exception:  # noqa: BLE001
        log.exception("find_match() failed — saving as a new item instead")
        await message.reply_text("⚠️ I couldn't check for duplicates right now, so I saved this as a new item.")
        await _save_new(message, user, extracted, source)
        return

    existing = None
    if match.is_same and match.existing_item_id is not None:
        found = backend.get_item(match.existing_item_id)
        # Only accept a match the user is allowed to see (their own list or public).
        if found is not None and (found.id in mine_ids or found.is_public):
            existing = found

    if existing is None:
        await _save_new(message, user, extracted, source)
        return

    match.changes = _without_blank_changes(match.changes)
    if not match.changes:
        if existing.id in mine_ids:
            if backend.original_for(user.telegram_id, existing.id) is None:
                _remember_original(user, existing.id, source)
            await message.reply_text(f"✅ <b>{msg.esc(existing.title)}</b> is already on your list — nothing changed.",
                                     parse_mode=HTML)
        else:
            await message.reply_text("📢 This is already in the public repository:\n\n" + msg.format_item(existing),
                                     parse_mode=HTML, reply_markup=msg.browse_buttons(
                                         existing, already_saved=False,
                                         is_publisher=existing.owner_id == user.telegram_id))
        return

    context.user_data["pending_match"] = (match, extracted, source)
    if existing.owner_id != user.telegram_id:
        # 🔒 Only the publisher can change a public listing (protects important info).
        await message.reply_text(msg.format_locked_diff(match, existing), parse_mode=HTML,
                                 reply_markup=msg.locked_update_buttons())
        return
    await message.reply_text(msg.format_diff(match, existing), parse_mode=HTML, reply_markup=msg.same_item_buttons())


async def _save_new(message: Message, user: User, extracted: ExtractedItem, source: MessageRef = None) -> None:
    item = backend.save_item(extracted, owner_id=user.telegram_id, is_public=False)
    _remember_original(user, item.id, source)
    clashes = [c for c in backend.check_clash(user.telegram_id, item) if is_upcoming(c)]
    crunch = backend.crunch_weeks(user.telegram_id)
    level, _ = priority.priority_for(user.telegram_id, item)
    text = msg.format_saved_result(item, clashes, crunch, verb="Saved")
    text += f"\n\nPriority: {priority.BADGE[level]} (change it in /mylist)"
    text += _expiry_note(item)
    share = msg.share_button(item) if is_shareable(item) else None
    await message.reply_text(text, parse_mode=HTML, reply_markup=share)




def _publishable(extracted: ExtractedItem) -> bool:
    """An upcoming OPPORTUNITY/EVENT that isn't PERSONAL can go to /browse."""
    return (extracted.kind in (Kind.OPPORTUNITY, Kind.EVENT) and extracted.source != Source.PERSONAL
            and (extracted.deadline is None or _as_sgt(extracted.deadline) >= _now()))


def _why_not_publishable(extracted: ExtractedItem) -> str:
    if extracted.kind not in (Kind.OPPORTUNITY, Kind.EVENT):
        return "it looks like coursework or an exam, which always stays private"
    if extracted.source == Source.PERSONAL:
        return ("I couldn't tell who organised it (tagged 👤 PERSONAL). Forward the original post so the "
                "sender/organiser name is visible, then try /publish again")
    return "its deadline has already passed"


async def publish(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/publish — share an opportunity/event straight to /browse.
    '/publish' alone: the NEXT forward / paste / screenshot is published.
    '/publish <pasted text>': published right away."""
    user = await _require_user(update)
    if user is None:
        return
    message = update.effective_message
    parts = (message.text or "").split(maxsplit=1)
    body = parts[1].strip() if len(parts) > 1 else ""
    if body:
        await _extract_and_route(message, context, user, body, None, publish_mode=True)
        return
    context.user_data["awaiting"] = "publish"
    context.user_data["publish_at"] = _now()
    await message.reply_text(msg.PUBLISH_PROMPT, parse_mode=HTML)


async def _publish_new(message: Message, context: ContextTypes.DEFAULT_TYPE, user: User,
                       extracted: ExtractedItem, source: MessageRef) -> None:
    """/publish: put it on /browse for everyone. It does NOT go on the publisher's /mylist
    (save count starts at 0) — they can ✅ Accept it like anyone else."""
    if not _publishable(extracted):
        await message.reply_text(f"📢 I can't publish this: {msg.esc(_why_not_publishable(extracted))}.\n"
                                 "I've saved it to your /mylist instead.", parse_mode=HTML)
        await _save_new(message, user, extracted, source)
        return

    # Already in /browse, or already saved privately by you? Then don't create a second copy.
    my_private = [i for i in backend.items_for_user(user.telegram_id)
                  if not i.is_public and i.owner_id == user.telegram_id]
    candidates = backend.public_items() + my_private
    try:
        match = await asyncio.to_thread(backend.find_match, extracted, candidates)
    except Exception:  # noqa: BLE001
        log.exception("find_match() failed during /publish — publishing as new")
        match = MatchResult(is_same=False)
    existing = backend.get_item(match.existing_item_id) if match.is_same and match.existing_item_id else None
    if existing is not None and not existing.is_public and existing.owner_id == user.telegram_id:
        # It's already on your /mylist: publish THAT item, and keep it on your list.
        try:
            item = backend.publish_item(existing.id, user.telegram_id)
            item = backend.accept_public_item(user.telegram_id, item.id)
        except (PermissionError, ValueError) as error:
            await message.reply_text(f"😕 Couldn't publish it: {msg.esc(error)}", parse_mode=HTML)
            return
        _remember_original(user, item.id, source)
        await message.reply_text(
            msg.format_publish_result(item, True, backend.save_count(item.id, user.cohort), user.cohort, [], [])
            .replace("💾 Also saved to your /mylist.", "💾 It was already on your /mylist, so it stays there."),
            parse_mode=HTML, reply_markup=msg.browse_buttons(item, already_saved=True, is_publisher=True))
        return
    if existing is not None and existing.is_public:
        match.changes = _without_blank_changes(match.changes)
        mine = existing.owner_id == user.telegram_id
        if not match.changes:
            saved = user.telegram_id in backend.savers_of(existing.id)
            await message.reply_text("📢 This is already in /browse:\n\n" + msg.format_item(existing),
                                     parse_mode=HTML, reply_markup=msg.browse_buttons(existing, saved, is_publisher=mine))
            return
        context.user_data["pending_match"] = (match, extracted, source)
        if mine:
            await message.reply_text(msg.format_diff(match, existing), parse_mode=HTML,
                                     reply_markup=msg.same_item_buttons())
        else:
            await message.reply_text(msg.format_locked_diff(match, existing), parse_mode=HTML,
                                     reply_markup=msg.locked_update_buttons())
        return

    item = backend.save_item(extracted, owner_id=user.telegram_id, is_public=False)
    try:
        item = backend.publish_item(item.id, user.telegram_id)       # also takes it off the publisher's list
    except (PermissionError, ValueError) as error:
        _remember_original(user, item.id, source)
        await message.reply_text(f"😕 Couldn't publish it ({msg.esc(error)}), so I saved it to your /mylist instead.",
                                 parse_mode=HTML)
        return
    await message.reply_text(
        msg.format_publish_result(item, False, backend.save_count(item.id, user.cohort), user.cohort, [], []),
        parse_mode=HTML, reply_markup=msg.browse_buttons(item, already_saved=False, is_publisher=True))


async def _on_choice(update: Update, context: ContextTypes.DEFAULT_TYPE, user: User, value: str) -> None:
    """Buttons from the older 3-choice card (still visible in chats from before /publish existed)."""
    query = update.callback_query
    mode, _, token = value.partition(":")
    entry = context.user_data.get("choices", {}).pop(token, None)
    if entry is None:
        await _quietly(query.edit_message_reply_markup(None))
        await query.message.reply_text("That choice expired (or was already made) — forward the item again.")
        return
    extracted, source = entry
    await _quietly(query.edit_message_reply_markup(None))          # one choice per card

    if mode == "save":
        await _save_new(query.message, user, extracted, source)      # private; 📢 Share stays available
        return

    item = backend.save_item(extracted, owner_id=user.telegram_id, is_public=False)
    try:
        item = backend.publish_item(item.id, user.telegram_id)       # also takes it off the publisher's list
    except (PermissionError, ValueError) as error:
        _remember_original(user, item.id, source)
        await query.message.reply_text(f"😕 Couldn't publish it ({msg.esc(error)}), so I saved it to your /mylist instead.",
                                       parse_mode=HTML)
        return
    saved_too = mode == "both"
    clashes, crunch = [], []
    if saved_too:
        item = backend.accept_public_item(user.telegram_id, item.id)
        _remember_original(user, item.id, source)
        clashes = [c for c in backend.check_clash(user.telegram_id, item) if is_upcoming(c)]
        crunch = backend.crunch_weeks(user.telegram_id)
    await query.message.reply_text(
        msg.format_publish_result(item, saved_too, backend.save_count(item.id, user.cohort), user.cohort,
                                  clashes, crunch),
        parse_mode=HTML, reply_markup=msg.browse_buttons(item, already_saved=saved_too, is_publisher=True))


def is_shareable(item: Item) -> bool:
    """Only opportunities/events that aren't personal, still private, and not expired."""
    return (item.kind in (Kind.OPPORTUNITY, Kind.EVENT) and item.source != Source.PERSONAL
            and not item.is_public and is_upcoming(item))


async def _on_share(update: Update, user: User, item_id: int) -> None:
    """📢 Share to Public /browse: make the user's own item public for every TAISP scholar."""
    query = update.callback_query
    item = _own_visible_item(user, item_id)
    if item is None:
        await _quietly(query.edit_message_reply_markup(None))
        await query.message.reply_text("That item is no longer on your list.")
        return
    try:
        item = backend.publish_item(item_id, user.telegram_id)
    except (PermissionError, ValueError) as error:
        await query.message.reply_text(f"😕 Couldn't share it: {msg.esc(error)}", parse_mode=HTML)
        return
    priority.forget(user.telegram_id, item.id)                     # it left the publisher's list
    await _quietly(query.edit_message_reply_markup(None))          # hide the Share button
    await query.message.reply_text(
        msg.format_published(item, backend.save_count(item.id, user.cohort), user.cohort),
        parse_mode=HTML, reply_markup=msg.browse_buttons(item, already_saved=False, is_publisher=True))


async def _apply_fix(message: Message, context: ContextTypes.DEFAULT_TYPE, user: User, reply: str) -> None:
    """User replied after tapping ✏️ Fix on a low-confidence item (same formats as ✏️ Edit)."""
    pending: ExtractedItem | None = context.user_data.get("pending")
    if pending is None:
        await message.reply_text("Nothing to fix right now — just forward me something.")
        return
    try:
        fields = parse_edit(reply, current_deadline=pending.deadline)
    except EditError as error:
        context.user_data["awaiting"] = "fix"          # keep waiting for a valid answer
        await message.reply_text(f"🤔 {msg.esc(error)}\n\n{msg.FIX_INSTRUCTIONS}", parse_mode=HTML)
        return
    for name, value in fields.items():
        setattr(pending, name, None if value is CLEAR else value)
    pending.confidence = 1.0                           # a human checked it
    context.user_data.pop("pending", None)
    # The original is the forwarded post/screenshot, not this correction reply.
    await _route(message, context, user, pending, context.user_data.pop("pending_source", None),
                 context.user_data.pop("pending_publish", False))


# ---------------------------------------------------------------------------
# /mylist: two initial messages, then item controls only when requested
# ---------------------------------------------------------------------------
async def my_list(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/mylist — summary plus one combined list message, paged if necessary."""
    user = await _require_user(update)
    if user is None:
        return
    now = _now()
    items = priority.sort_by_priority(user.telegram_id, _my_list_items_for(user.telegram_id, now), now)
    levels = priority.priorities_for(user.telegram_id, items, now)
    chat = update.effective_message
    await chat.reply_text(msg.format_my_list_header(items, levels, now), parse_mode=HTML)
    text, buttons = _my_list_page(user, 0, items, levels, now)
    await chat.reply_text(text, parse_mode=HTML, reply_markup=buttons)


def _my_list_page(user: User, page: int, items=None, levels=None, now=None):
    """Rebuild from current saved records when paging; stale buttons stay safe."""
    now = now or _now()
    if items is None:
        items = priority.sort_by_priority(user.telegram_id, _my_list_items_for(user.telegram_id, now), now)
    if levels is None:
        levels = priority.priorities_for(user.telegram_id, items, now)
    pages = msg.my_list_pages(items, levels, now)
    page = max(0, min(page, len(pages) - 1))
    start_number = 1 + sum(len(part) for part in pages[:page])
    return (
        msg.format_my_list_page(pages[page], levels, page, len(pages), start_number, now),
        msg.my_list_page_buttons(pages[page], page, len(pages), start_number),
    )


async def _on_list_page(update: Update, user: User, page: int) -> None:
    text, buttons = _my_list_page(user, page)
    await _quietly(update.callback_query.edit_message_text(text, parse_mode=HTML, reply_markup=buttons))


async def _on_list_item(update: Update, user: User, item_id: int) -> None:
    item = next((item for item in _my_list_items_for(user.telegram_id) if item.id == item_id), None)
    if item is None:
        await update.callback_query.message.reply_text('This item is no longer in your active list.')
        return
    level, overridden = priority.priority_for(user.telegram_id, item)
    await update.callback_query.message.reply_text(
        msg.format_my_list_item(item, level, overridden), parse_mode=HTML,
        reply_markup=msg.my_list_buttons(item, level, _has_original(user, item.id)),
    )


def _own_visible_item(user: User, item_id: int) -> Item | None:
    """The item, but only if it's on this user's list (get_item has no permission check)."""
    for item in backend.items_for_user(user.telegram_id):
        if item.id == item_id:
            return item
    return None


async def _on_priority(update: Update, user: User, item_id: int) -> None:
    query = update.callback_query
    item = _own_visible_item(user, item_id)
    if item is None:
        await _quietly(query.edit_message_text("This item is no longer on your list."))
        return
    level = priority.cycle_priority(user.telegram_id, item)
    await _quietly(query.edit_message_text(
        msg.format_my_list_item(item, level, overridden=True), parse_mode=HTML,
        reply_markup=msg.my_list_buttons(item, level, _has_original(user, item.id)),
    ))


def _has_original(user: User, item_id: int) -> bool:
    return backend.original_for(user.telegram_id, item_id) is not None


async def _on_original(update: Update, context: ContextTypes.DEFAULT_TYPE, user: User, item_id: int) -> None:
    """📎 Original: reply to the user's own forwarded message / screenshot for this item."""
    query = update.callback_query
    source = backend.original_for(user.telegram_id, item_id)   # only this user's own save
    if source is None:
        await query.message.reply_text("There's no original message saved for this item.")
        return
    chat_id, message_id = source
    try:
        await context.bot.send_message(
            chat_id=chat_id,
            text="👆 Here is the original message/screenshot you forwarded:",
            reply_parameters=ReplyParameters(message_id=message_id, allow_sending_without_reply=False),
        )
    except BadRequest as error:
        # Usually "message to be replied not found": the user deleted it from the chat.
        log.info("Original %s/%s unavailable: %s", chat_id, message_id, error)
        backend.set_original(user.telegram_id, item_id, None, None)   # stop showing the button
        await query.message.reply_text(
            "😕 I couldn't find the original message — it may have been deleted from this chat.\n"
            "The item itself is still saved.")
        item = _own_visible_item(user, item_id)
        if item is not None:
            level, _ = priority.priority_for(user.telegram_id, item)
            await _quietly(query.edit_message_reply_markup(msg.my_list_buttons(item, level, False)))


async def _on_done(update: Update, user: User, item_id: int) -> None:
    query = update.callback_query
    item = _own_visible_item(user, item_id)
    title = item.title if item else "item"
    backend.remove_from_list(user.telegram_id, item_id)
    priority.forget(user.telegram_id, item_id)
    await _quietly(query.edit_message_text(f"✅ <s>{msg.esc(title)}</s> — done, removed from your list.",
                                           parse_mode=HTML))


async def _on_edit(update: Update, context: ContextTypes.DEFAULT_TYPE, user: User, item_id: int) -> None:
    """✏️ Edit tapped: show current values and wait for the user's reply."""
    query = update.callback_query
    item = backend.get_item(item_id)
    on_list = _own_visible_item(user, item_id) is not None
    if item is None or not (on_list or (item.is_public and item.owner_id == user.telegram_id)):
        await query.message.reply_text("This item is no longer available to edit.")
        return
    if item.owner_id != user.telegram_id:
        # 🔒 Editing a shared item would change it for everyone who saved it.
        await query.message.reply_text(
            "🔒 This is a shared item from /browse, so only its publisher can edit it "
            "(that protects important details everyone relies on).\n"
            "If it changed, forward me the updated announcement and I'll offer to send it to the publisher.")
        return
    context.user_data["awaiting"] = "edit"
    context.user_data["edit_item"] = item_id
    await query.message.reply_text(msg.format_edit_prompt(item), parse_mode=HTML)


async def _apply_edit(message: Message, context: ContextTypes.DEFAULT_TYPE, user: User, reply: str) -> None:
    """The user's reply after ✏️ Edit -> parse -> update_item() in SQLite."""
    item = backend.get_item(context.user_data.get("edit_item") or -1)
    on_list = item is not None and _own_visible_item(user, item.id) is not None
    if item is None or item.owner_id != user.telegram_id or not (on_list or item.is_public):
        context.user_data.pop("edit_item", None)
        await message.reply_text("That item is no longer available to edit.")
        return
    try:
        fields = parse_edit(reply, current_deadline=item.deadline)
        updated, changes = backend.edit_item(user.telegram_id, item, fields)
    except (EditError, ValueError, PermissionError) as error:
        context.user_data["awaiting"] = "edit"         # let them try again
        await message.reply_text(f"🤔 {msg.esc(error)}\n\n{msg.EDIT_FORMATS}", parse_mode=HTML)
        return
    context.user_data.pop("edit_item", None)
    if not changes:
        await message.reply_text("👌 That's the same as before — nothing changed.")
        return

    level, overridden = priority.priority_for(user.telegram_id, updated)
    text = msg.format_edit_done(updated, changes, level if on_list else None)
    if on_list:
        text += _expiry_note(updated)
    buttons = (msg.my_list_buttons(updated, level, _has_original(user, updated.id)) if on_list
               else msg.browse_buttons(updated, already_saved=False, is_publisher=True))
    await message.reply_text(text, parse_mode=HTML, reply_markup=buttons)

    # A publisher editing their own public item: tell everyone else who saved it.
    if updated.is_public:
        notice = msg.format_update_notice(updated, MatchResult(True, updated.id, changes))
        for saver_id in backend.savers_of(updated.id):
            if saver_id != user.telegram_id:
                await _safe_send(context, saver_id, notice)


# ---------------------------------------------------------------------------
# /browse public repository (paged)
# ---------------------------------------------------------------------------
async def browse(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/browse — upcoming public items with Accept buttons and anonymised save counts."""
    user = await _require_user(update)
    if user is None:
        return
    await _send_browse_page(update.effective_message, user, page=0)


async def _send_browse_page(chat: Message, user: User, page: int) -> None:
    # Expired public items are hidden here only: they stay in the database (and in
    # find_match's candidates) so a late "deadline extended" post can still update them.
    items = [it for it in backend.public_items() if is_upcoming(it)]
    if not items:
        await chat.reply_text("The public repository has nothing upcoming right now.")
        return
    counts = {it.id: backend.save_count(it.id, user.cohort) for it in items}   # anonymised, your cohort
    totals = {it.id: backend.save_count(it.id) for it in items}                # everyone (for quota)
    far_future = datetime.max.replace(tzinfo=SGT)
    new_ids = {it.id for it in items if _is_new_member_post(it)}
    # 🆕 fresh posts shared by members first (so a just-shared item is easy to find), then
    # most popular in YOUR cohort, then items tagged for you, then soonest deadline.
    items.sort(key=lambda it: (
        it.id not in new_ids,
        -counts[it.id],
        0 if (not it.cohort_tags or user.cohort in it.cohort_tags) else 1,
        _as_sgt(it.deadline) if it.deadline else far_future,
    ))
    pages = (len(items) + BROWSE_PAGE_SIZE - 1) // BROWSE_PAGE_SIZE
    page = max(0, min(page, pages - 1))
    my_ids = {it.id for it in backend.items_for_user(user.telegram_id)}

    if page == 0:
        await chat.reply_text(
            f"📢 <b>Public repository</b> — {len(items)} upcoming items, most popular in "
            f"{user.cohort.value} first", parse_mode=HTML)
    for item in items[page * BROWSE_PAGE_SIZE:(page + 1) * BROWSE_PAGE_SIZE]:
        saved = item.id in my_ids
        mine = item.owner_id == user.telegram_id
        await chat.reply_text(
            msg.format_browse_item(item, counts[item.id], user.cohort, saved, totals[item.id], mine,
                                   is_new=item.id in new_ids),
            parse_mode=HTML, reply_markup=msg.browse_buttons(item, saved, is_publisher=mine),
        )
    if page + 1 < pages:
        await chat.reply_text(f"Page {page + 1}/{pages}", reply_markup=msg.more_button(page + 1, pages))


def _is_new_member_post(item: Item) -> bool:
    """Shared by a real member (not seed data) in the last 3 days."""
    return (not backend.is_demo_account(item.owner_id)
            and _now() - _as_sgt(item.updated_at) <= timedelta(days=3))


def _published_by(user: User, item_id: int) -> Item | None:
    """The item, only if it's public and THIS user published it."""
    item = backend.get_item(item_id)
    return item if item is not None and item.is_public and item.owner_id == user.telegram_id else None


async def _on_unpublish(update: Update, context: ContextTypes.DEFAULT_TYPE, user: User, item_id: int) -> None:
    """🗑️ Unpublish: publisher takes the item out of /browse; then /browse is refreshed."""
    query = update.callback_query
    if _published_by(user, item_id) is None:
        await query.message.reply_text("Only the member who published an item can unpublish it.")
        return
    kept = user.telegram_id in backend.savers_of(item_id)     # had the publisher accepted it?
    try:
        item, copies = backend.unpublish_item(item_id, user.telegram_id)
    except (PermissionError, ValueError) as error:
        await query.message.reply_text(f"😕 Couldn't unpublish: {msg.esc(error)}", parse_mode=HTML)
        return
    notice = (f"📢 <b>{msg.esc(item.title)}</b> was unpublished from /browse by its publisher.\n"
              "You still have your own private copy in /mylist.")
    for saver_id, copy_id in copies.items():
        copy = backend.get_item(copy_id)
        if copy is not None:
            priority.move(saver_id, item_id, copy)          # keep their 🔼 priority choice
        await _safe_send(context, saver_id, notice)
    await _quietly(query.edit_message_text(msg.format_unpublished(item, len(copies), kept), parse_mode=HTML))
    await _send_browse_page(query.message, user, page=0)     # refreshed list, without it


async def _on_quota(update: Update, context: ContextTypes.DEFAULT_TYPE, user: User, item_id: int) -> None:
    """🎯 Set Quota tapped: ask the publisher for a number."""
    item = _published_by(user, item_id)
    if item is None:
        await update.callback_query.message.reply_text("Only the member who published an item can set its quota.")
        return
    context.user_data["awaiting"] = "quota"
    context.user_data["quota_item"] = item_id
    await update.callback_query.message.reply_text(msg.format_quota_prompt(item), parse_mode=HTML)


async def _apply_quota(message: Message, context: ContextTypes.DEFAULT_TYPE, user: User, reply: str) -> None:
    item = _published_by(user, context.user_data.get("quota_item") or -1)
    if item is None:
        context.user_data.pop("quota_item", None)
        await message.reply_text("That item isn't published by you any more.")
        return
    try:
        value = parse_quota(reply)
        item = backend.set_quota(item.id, user.telegram_id, None if value is CLEAR else value)
    except (EditError, ValueError, PermissionError) as error:
        context.user_data["awaiting"] = "quota"             # let them try again
        await message.reply_text(f"🤔 {msg.esc(error)}", parse_mode=HTML)
        return
    context.user_data.pop("quota_item", None)
    total = backend.save_count(item.id)
    saved = user.telegram_id in backend.savers_of(item.id)
    head = f"🎯 Quota set: <b>{msg.slots(item.quota)}</b>." if item.quota else "🎯 Quota removed."
    await message.reply_text(
        f"{head}\n\n" + msg.format_browse_item(item, backend.save_count(item.id, user.cohort), user.cohort,
                                                 saved, total, True),
        parse_mode=HTML, reply_markup=msg.browse_buttons(item, saved, is_publisher=True))


async def _on_accept(update: Update, user: User, item_id: int) -> None:
    query = update.callback_query
    item = backend.get_item(item_id)
    if item is None or not item.is_public:
        await query.message.reply_text("That item isn't available any more.")
        return
    item = backend.accept_public_item(user.telegram_id, item_id)
    clashes = [c for c in backend.check_clash(user.telegram_id, item) if is_upcoming(c)]
    crunch = backend.crunch_weeks(user.telegram_id)
    await _quietly(query.edit_message_reply_markup(msg.browse_buttons(   # hide Accept
        item, already_saved=True, is_publisher=item.owner_id == user.telegram_id)))
    await query.message.reply_text(msg.format_saved_result(item, clashes, crunch), parse_mode=HTML)


# ---------------------------------------------------------------------------
# Ask a senior
# ---------------------------------------------------------------------------
def _private_advice_chat(message: Message) -> bool:
    return getattr(getattr(message, 'chat', None), 'type', None) == 'private'


def _is_advice_reply_target(message: Message | None) -> bool:
    """Fail closed on old advice messages after a reset or expired question draft.

    Never feed a private reply to the AI just because its routing record has
    disappeared. Only inspect the heading of a message originally sent by a bot.
    """
    if not getattr(getattr(message, 'from_user', None), 'is_bot', False):
        return False
    return (getattr(message, 'text', None) or '').startswith((
        '🙋 What would you like to ask anonymously', '🙋 Anonymous junior', '🙋 Anonymous senior',
        '↩️ Anonymous reply to Conversation #', '🔒 Anonymous conversation #',
        '✅ Your message was sent anonymously.', '⚠️ Your message is saved but could not be delivered.',
    ))


def _available_advice_seniors(item_id: int, asker_id: int) -> list[User]:
    return [senior for senior in backend.seniors_for(item_id)
            if senior.telegram_id != asker_id and not backend.is_demo_account(senior.telegram_id)]


def _clear_advice_draft(context: ContextTypes.DEFAULT_TYPE) -> None:
    if context.user_data.get('awaiting') in ('ask', 'advice_reply'):
        for key in ('awaiting', 'ask_item', 'ask_prompt_id', 'advice_thread'):
            context.user_data.pop(key, None)


async def _valid_advice_text(message: Message) -> bool:
    if not message.text or not message.text.strip():
        await message.reply_text('Anonymous advice supports text only. Type your message, or /cancel.')
        return False
    if len(message.text.strip().encode('utf-16-le')) // 2 > backend.ADVICE_TEXT_LIMIT:
        await message.reply_text(f'Please shorten your message to {backend.ADVICE_TEXT_LIMIT} characters or fewer.')
        return False
    return True


async def _on_ask(update: Update, context: ContextTypes.DEFAULT_TYPE, item_id: int) -> None:
    if not _private_advice_chat(update.callback_query.message):
        await update.callback_query.message.reply_text('Please open a private chat with the bot to ask anonymously.')
        return
    _clear_advice_draft(context)
    item = backend.get_item(item_id)
    if item is None or not item.is_public:
        await update.callback_query.message.reply_text("Ask a senior only works for public items.")
        return
    if not _available_advice_seniors(item_id, update.effective_user.id):
        await update.callback_query.message.reply_text(
            'No real senior is available for this item yet. Demo senior accounts cannot reply.')
        return
    context.user_data.pop('advice_thread', None)
    context.user_data["awaiting"] = "ask"
    context.user_data["ask_item"] = item_id
    prompt = await update.callback_query.message.reply_text(
        f"🙋 What would you like to ask anonymously about <b>{msg.esc(item.title)}</b>?\n\n"
        f"{msg.ADVICE_PRIVACY}\n\nType your question (or /cancel).", parse_mode=HTML)
    context.user_data['ask_prompt_id'] = prompt.message_id


async def _deliver_advice(context: ContextTypes.DEFAULT_TYPE, entry: dict) -> bool:
    if entry['delivered_at'] is not None:
        return True  # Repeated Retry taps must not resend a successfully delivered message.
    if backend.is_demo_account(entry['recipient_id']):
        return False
    try:
        sent = await context.bot.send_message(
            chat_id=entry['recipient_id'], text=msg.format_advice_message(entry),
            reply_markup=msg.advice_buttons(entry['thread_id']), protect_content=True,
        )
    except TelegramError:
        # Don't log bodies or identify a participant in user-facing errors.
        log.info('Anonymous advice delivery failed for conversation %s', entry['thread_id'])
        return False
    backend.mark_advice_delivery(entry['id'], entry['recipient_id'], sent.message_id)
    return True


async def _advice_receipt(message: Message, user: User, entry: dict, delivered: bool) -> None:
    receipt = await message.reply_text(
        msg.format_advice_receipt(entry, delivered),
        reply_markup=msg.advice_buttons(entry['thread_id'], None if delivered else entry['id']),
        protect_content=True,
    )
    backend.mark_advice_receipt(entry['id'], user.telegram_id, receipt.message_id)


async def _send_senior_ping(message: Message, context: ContextTypes.DEFAULT_TYPE, user: User, question: str) -> None:
    if not await _valid_advice_text(message):
        return
    item_id = context.user_data.pop("ask_item", None)
    context.user_data.pop('ask_prompt_id', None)
    context.user_data.pop('awaiting', None)
    item = backend.get_item(item_id) if item_id else None
    if item is None or not item.is_public:
        await message.reply_text("Something went wrong — tap 🙋 Ask a senior again.")
        return
    seniors = _available_advice_seniors(item.id, user.telegram_id)
    if not seniors:
        await message.reply_text('No real senior is available for this item yet. Demo senior accounts cannot reply.')
        return
    for senior in seniors:
        try:
            entry = backend.open_advice_thread(user.telegram_id, senior.telegram_id, item.id, question)
        except (ValueError, PermissionError) as error:
            await message.reply_text(f'Could not open an anonymous conversation: {error}')
            continue
        delivered = await _deliver_advice(context, entry)
        await _advice_receipt(message, user, entry, delivered)


async def _on_advice_reply(update: Update, context: ContextTypes.DEFAULT_TYPE, user: User, thread_id: int) -> None:
    if not _private_advice_chat(update.callback_query.message):
        await update.callback_query.message.reply_text('Please reply in your private chat with the bot.')
        return
    _clear_advice_draft(context)
    try:
        backend.advice_thread(user.telegram_id, thread_id)
    except (ValueError, PermissionError) as error:
        await update.callback_query.message.reply_text(str(error))
        return
    context.user_data['awaiting'] = 'advice_reply'
    context.user_data['advice_thread'] = thread_id
    prompt = await update.callback_query.message.reply_text(
        f'↩️ Anonymous reply to Conversation #{thread_id}.\n{msg.ADVICE_PRIVACY}\n\n'
        'Type your text reply, or /cancel.')
    backend.bind_advice_message(user.telegram_id, thread_id, prompt.message_id)


async def _send_advice_reply(message: Message, context: ContextTypes.DEFAULT_TYPE, user: User,
                             thread_id: int | None) -> None:
    if not await _valid_advice_text(message):
        return
    try:
        entry = backend.reply_to_advice(user.telegram_id, thread_id, message.text)
    except (ValueError, PermissionError) as error:
        if context.user_data.get('advice_thread') == thread_id:
            context.user_data.pop('awaiting', None)
            context.user_data.pop('advice_thread', None)
        await message.reply_text(str(error))
        return
    if context.user_data.get('advice_thread') == thread_id:
        context.user_data.pop('awaiting', None)
        context.user_data.pop('advice_thread', None)
    delivered = await _deliver_advice(context, entry)
    await _advice_receipt(message, user, entry, delivered)


async def _on_advice_retry(update: Update, context: ContextTypes.DEFAULT_TYPE, user: User, message_id: int) -> None:
    if not _private_advice_chat(update.callback_query.message):
        await update.callback_query.message.reply_text('Please retry in your private chat with the bot.')
        return
    try:
        entry = backend.advice_message_for_retry(user.telegram_id, message_id)
    except (ValueError, PermissionError) as error:
        await update.callback_query.message.reply_text(str(error))
        return
    delivered = await _deliver_advice(context, entry)
    await _quietly(update.callback_query.edit_message_text(
        msg.format_advice_receipt(entry, delivered),
        reply_markup=msg.advice_buttons(entry['thread_id'], None if delivered else entry['id']),
    ))


async def _on_advice_close(update: Update, context: ContextTypes.DEFAULT_TYPE, user: User, thread_id: int) -> None:
    if not _private_advice_chat(update.callback_query.message):
        await update.callback_query.message.reply_text('Please close conversations from your private chat with the bot.')
        return
    try:
        thread = backend.close_advice_thread(user.telegram_id, thread_id)
    except (ValueError, PermissionError) as error:
        await update.callback_query.message.reply_text(str(error))
        return
    if context.user_data.get('advice_thread') == thread_id:
        context.user_data.pop('awaiting', None)
        context.user_data.pop('advice_thread', None)
    await _quietly(update.callback_query.edit_message_reply_markup(None))
    text = f'🔒 Anonymous conversation #{thread_id} is closed. No further replies will be relayed.'
    receipt = await update.callback_query.message.reply_text(text)
    backend.bind_advice_message(user.telegram_id, thread_id, receipt.message_id)
    if not thread['was_closed']:
        other = thread['senior_id'] if user.telegram_id == thread['junior_id'] else thread['junior_id']
        try:
            notice = await context.bot.send_message(chat_id=other, text=text, protect_content=True)
        except TelegramError:
            log.info('Anonymous close notification could not be delivered.')
        else:
            backend.bind_advice_message(other, thread_id, notice.message_id)


# ---------------------------------------------------------------------------
# Button taps
# ---------------------------------------------------------------------------
async def on_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Every inline button lands here. callback_data looks like 'acc:12' -> action 'acc', value '12'."""
    query = update.callback_query
    await query.answer()                                 # stops the loading spinner on the button
    action, _, value = (query.data or "").partition(":")

    # Onboarding buttons work before the user is saved.
    if action == "cohort":
        await _on_cohort(update, context, value)
        return
    if action == "senior":
        await _on_senior(update, context, value)
        return

    user = backend.get_user(update.effective_user.id)
    if user is None:
        await query.message.reply_text("👋 Please tap /start first.")
        return

    if action == "conf":
        await _on_confirm(update, context, user, value)
    elif action == "same":
        await _on_same_item(update, context, user, value)
    elif action == "acc":
        await _on_accept(update, user, int(value))
    elif action == "ask":
        await _on_ask(update, context, int(value))
    elif action == 'advreply':
        await _on_advice_reply(update, context, user, int(value))
    elif action == 'advretry':
        await _on_advice_retry(update, context, user, int(value))
    elif action == 'advclose':
        await _on_advice_close(update, context, user, int(value))
    elif action == "lp":
        await _on_list_page(update, user, int(value))
    elif action == "li":
        await _on_list_item(update, user, int(value))
    elif action == "pri":
        await _on_priority(update, user, int(value))
    elif action == "del":
        await _on_done(update, user, int(value))
    elif action == "edit":
        await _on_edit(update, context, user, int(value))
    elif action == "orig":
        await _on_original(update, context, user, int(value))
    elif action == "pub":
        await _on_share(update, user, int(value))
    elif action == "ch":
        await _on_choice(update, context, user, value)
    elif action == "mentor":
        await _on_mentor(update, user, value)
    elif action == "unpub":
        await _on_unpublish(update, context, user, int(value))
    elif action == "quota":
        await _on_quota(update, context, user, int(value))
    elif action == "page":
        await _quietly(query.edit_message_reply_markup(None))
        await _send_browse_page(query.message, user, int(value))
    else:
        log.warning("Unknown button: %s", query.data)


async def _on_confirm(update: Update, context: ContextTypes.DEFAULT_TYPE, user: User, value: str) -> None:
    query = update.callback_query
    if value == "fix":
        if "pending" not in context.user_data:
            await _quietly(query.edit_message_text("That item expired — please forward it again."))
            return
        context.user_data["awaiting"] = "fix"
        await query.message.reply_text(msg.FIX_INSTRUCTIONS, parse_mode=HTML)
        return

    pending = context.user_data.pop("pending", None)
    if pending is None:
        await _quietly(query.edit_message_text("That item expired — please forward it again."))
        return
    source = context.user_data.pop("pending_source", None)
    publish_mode = context.user_data.pop("pending_publish", False)
    if value == "no":
        await _quietly(query.edit_message_text("🗑 Discarded."))
        return
    await _quietly(query.edit_message_reply_markup(None))   # remove the buttons
    pending.confidence = 1.0                                # a human confirmed it
    await _route(query.message, context, user, pending, source, publish_mode)


async def _suggest_to_publisher(message: Message, context: ContextTypes.DEFAULT_TYPE,
                                user: User, match: MatchResult) -> None:
    """Non-publisher found a newer version of a public listing: tell the publisher."""
    item = backend.get_item(match.existing_item_id)
    if item is None:
        await message.reply_text("That listing no longer exists.")
        return
    changes = _without_blank_changes(match.changes)
    sent = await _safe_send(context, item.owner_id, msg.format_suggestion(user.name, item, changes))
    if sent:
        await message.reply_text("📨 Sent your suggested update to the publisher. Thanks for keeping /browse accurate!")
    else:
        await message.reply_text("📨 Suggestion noted (this listing's publisher is a demo account, so it's simulated).")


async def _on_same_item(update: Update, context: ContextTypes.DEFAULT_TYPE, user: User, value: str) -> None:
    """Bug #4: confirm the update -> save it -> message EVERY saver with the diff."""
    query = update.callback_query
    pending = context.user_data.pop("pending_match", None)
    if pending is None:
        await _quietly(query.edit_message_text("That question expired — please forward the item again."))
        return
    match, extracted, source = pending
    await _quietly(query.edit_message_reply_markup(None))

    if value == "no":                                       # different thing / my own copy
        await _save_new(query.message, user, extracted, source)
        return
    if value == "suggest":
        await _suggest_to_publisher(query.message, context, user, match)
        return

    changes = _without_blank_changes(match.changes)
    try:
        item = backend.update_item(match.existing_item_id, changes, changed_by=user.telegram_id)
    except (ValueError, PermissionError) as error:
        # e.g. Dev 2's "has changed since matching" safety check
        log.warning("update_item refused: %s", error)
        await query.message.reply_text(f"⚠️ Couldn't update: {msg.esc(error)}. Please forward it again.",
                                       parse_mode=HTML)
        return

    _remember_original(user, item.id, source)                  # 📎 now points at the newest post (if on list)

    match.changes = changes
    notice = msg.format_update_notice(item, match)
    others = [sid for sid in backend.savers_of(item.id) if sid != user.telegram_id]
    delivered = 0
    for saver_id in others:
        if await _safe_send(context, saver_id, notice):
            delivered += 1
    simulated = len(others) - delivered

    text = f"✅ Updated <b>{msg.esc(item.title)}</b>.\n"
    text += f"🔔 Sent the update to {delivered} other scholar(s) who saved this"
    text += f" (+{simulated} demo account(s) simulated).\n\n" if simulated else ".\n\n"
    text += msg.format_change_log(backend.change_log_for(item.id))
    await query.message.reply_text(text, parse_mode=HTML)


# ---------------------------------------------------------------------------
# Digests (Bug #4) + other commands
# ---------------------------------------------------------------------------
def build_daily_reminder(telegram_id: int) -> str:
    """Priority-sorted daily reminder: everything due within DAILY_WINDOW_DAYS, plus
    🔴 High items due within a week. Uses only this user's own list (never other people's)."""
    now = _now()
    items = []
    for item in backend.items_for_user(telegram_id):
        if item.deadline is None or not is_upcoming(item, now):
            continue
        days_left = (_as_sgt(item.deadline) - now).total_seconds() / 86400
        level, _ = priority.priority_for(telegram_id, item, now)
        if days_left <= DAILY_WINDOW_DAYS or (level == priority.HIGH and days_left <= HIGH_PRIORITY_LOOKAHEAD_DAYS):
            items.append(item)
    items = priority.sort_by_priority(telegram_id, items, now)
    return msg.format_daily_reminder(items, priority.priorities_for(telegram_id, items, now), DAILY_WINDOW_DAYS)


async def digest_now(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/digest_now — ONLY the weekly digest (Relevant now vs Start preparing, by cohort),
    exactly as Sunday's push. Dev 2's digest is plain text: public items + the user's own only."""
    user = await _require_user(update)
    if user is None:
        return
    for part in msg.split_long(backend.weekly_digest(user.telegram_id)):
        await update.effective_message.reply_text(part)


async def reminders_now(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/reminders_now — ONLY the daily urgent reminder, exactly as the 08:00 push
    (due within 3 days, sorted by priority). Also answers the old /remind_now."""
    user = await _require_user(update)
    if user is None:
        return
    for part in msg.split_long(build_daily_reminder(user.telegram_id)):
        await update.effective_message.reply_text(part, parse_mode=HTML)


async def send_daily_digests(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Scheduled every day at 08:00 SGT (see main.py)."""
    for user in backend.all_users():
        if not backend.is_demo_account(user.telegram_id):
            await _safe_send(context, user.telegram_id, build_daily_reminder(user.telegram_id))


async def send_weekly_digests(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Scheduled every Sunday (see main.py)."""
    for user in backend.all_users():
        if not backend.is_demo_account(user.telegram_id):
            await _safe_send(context, user.telegram_id, backend.weekly_digest(user.telegram_id), html=False)


async def demo_push(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/demo_push [seconds] — DEMO ONLY: fire the REAL scheduled jobs (the same ones that run at
    08:00 daily and on Sundays) in a few seconds, for every subscribed scholar. Nobody types
    anything when they arrive: that's the automatic push, just brought forward."""
    user = await _require_user(update)
    if user is None:
        return
    if context.job_queue is None:
        await update.effective_message.reply_text("Scheduling isn't available: install python-telegram-bot[job-queue].")
        return
    try:
        delay = max(5, min(300, int(context.args[0]))) if context.args else 20
    except ValueError:
        delay = 20
    context.job_queue.run_once(send_daily_digests, when=delay, name="demo_daily")
    context.job_queue.run_once(send_weekly_digests, when=delay + 8, name="demo_weekly")
    await update.effective_message.reply_text(
        f"⏰ Scheduled the automatic pushes: ☀️ daily reminder in {delay}s and 📅 weekly digest in {delay + 8}s, "
        "to every subscribed scholar. (Normally 8:00 AM daily and Sundays.) Put the phone down and wait.")


async def demo_setup(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/demo_setup — DEMO ONLY: copy the seeded demo coursework onto your list."""
    user = await _require_user(update)
    if user is None:
        return
    copied, linked = backend.demo_setup(user.telegram_id, user.is_senior)
    text = f"🧪 Demo setup: copied {copied} demo coursework item(s) onto your list."
    if user.is_senior:
        text += f"\n🙋 Linked you as a senior on {linked} public item(s) — you'll receive 'Ask a senior' pings."
    if backend.USE_FAKE_DATA:
        text += "\n(Offline fake mode already gives you demo coursework.)"
    await update.effective_message.reply_text(text + "\n\nTry /mylist or /browse.")


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(msg.HELP, parse_mode=HTML)


async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    for key in ("awaiting", "publish_at", "pending", "pending_source", "pending_publish", "pending_match",
                "ask_item", "ask_prompt_id", "advice_thread", "edit_item", "quota_item", "choices"):
        context.user_data.pop(key, None)
    await update.effective_message.reply_text("👌 Cancelled.")


# ---------------------------------------------------------------------------
# New academic year: everyone moves up one year + mentor invitation
# ---------------------------------------------------------------------------
async def check_new_academic_year(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Runs daily (main.py). Once per academic year (1 Aug), promotes everyone and tells them."""
    if not academic_year.promotion_due(_now().date()):
        return
    promoted = backend.promote_cohorts()
    log.info("New academic year: promoted %d users", len(promoted))
    for user, old in promoted:
        if not backend.is_demo_account(user.telegram_id):
            await _send_new_year(context, user, old)


async def _send_new_year(context: ContextTypes.DEFAULT_TYPE, user: User, old: Cohort) -> None:
    try:
        await context.bot.send_message(
            chat_id=user.telegram_id, text=msg.format_new_year(user, old), parse_mode=HTML,
            reply_markup=None if user.is_senior else msg.mentor_buttons())
    except TelegramError as error:
        log.info("New-year message to %s failed: %s", user.telegram_id, error)


async def demo_new_year(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/demo_new_year — DEMO ONLY: move just YOU up one year, as 1 August would."""
    user = await _require_user(update)
    if user is None:
        return
    promoted = backend.promote_cohorts([user.telegram_id])
    if not promoted:
        await update.effective_message.reply_text("🎓 You're already in your final year (Y4) — nothing to move up.")
        return
    new_user, old = promoted[0]
    await update.effective_message.reply_text(
        msg.format_new_year(new_user, old), parse_mode=HTML,
        reply_markup=None if new_user.is_senior else msg.mentor_buttons())


async def _on_mentor(update: Update, user: User, value: str) -> None:
    """Answer to the new-year 'Want to be a senior mentor?' question."""
    query = update.callback_query
    if user.cohort == Cohort.Y1:
        await _quietly(query.edit_message_reply_markup(None))
        return
    backend.save_user(User(user.telegram_id, user.name, user.cohort, value == "yes", user.joined_at))
    if value == "yes":
        text = (f"🙋 <b>You're now a senior mentor</b> ({user.cohort.value})! Juniors can ping you about "
                "things you've done. Change this anytime with /start.")
    else:
        text = f"👍 No problem — you're {user.cohort.value}. You can become a mentor anytime with /start."
    await _quietly(query.edit_message_text(text, parse_mode=HTML))


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------
async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Log every crash with details, and tell the user something friendly."""
    log.error("Error while handling an update", exc_info=context.error)
    if isinstance(update, Update) and update.effective_message:
        try:
            await update.effective_message.reply_text("😵 Oops, something broke. Please try again.")
        except TelegramError:
            pass
