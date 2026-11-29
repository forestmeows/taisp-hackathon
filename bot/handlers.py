"""bot/handlers.py — Telegram command and message handlers. Owner: Dev 3.

Flow overview
-------------
/start      -> pick cohort -> senior yes/no -> save_user()
any input   -> extract() -> (low confidence? "Confirm?") -> find_match()
                -> match with changes? "Same item?" -> update_item() + notify savers
                -> no match           -> save_item() + clash/crunch check
/browse     -> public_items() with save counts + [Accept] [Ask a senior]
/mylist     -> items_for_user(), grouped by source tag
/digest_now -> daily_digest() + weekly_digest()

Every AI/data call goes through bot/backend.py (never ai/ or data/ directly).

"Memory" between messages: context.user_data is a dict PTB keeps per user.
We use these keys:
    "cohort"        cohort picked during /start (before the senior question)
    "pending"       an ExtractedItem waiting for Confirm / Fix
    "pending_match" (MatchResult, ExtractedItem) waiting for "Same item?"
    "awaiting"      "fix" or "ask" -> the user's NEXT text message is an answer, not a new item
    "ask_item"      item id the user is asking seniors about
"""

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from telegram import Message, Update
from telegram.constants import ParseMode
from telegram.error import TelegramError
from telegram.ext import ContextTypes

from bot import backend
from bot import messages as msg
from shared.contract import CONFIDENCE_THRESHOLD, Cohort, ExtractedItem, User

log = logging.getLogger(__name__)

HTML = ParseMode.HTML
SGT = timezone(timedelta(hours=8), "SGT")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
async def _require_user(update: Update) -> User | None:
    """Return the subscribed user, or tell them to /start first."""
    user = backend.get_user(update.effective_user.id)
    if user is None:
        await update.effective_message.reply_text("👋 Please tap /start first to join the TAISP community.")
    return user


def _origin_name(message: Message) -> str | None:
    """Name of the chat/person a forwarded message came from (e.g. 'Hall 6 NHC'), if any.
    This is gold for the AI's TAISP / NHC / NTU tagging."""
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


async def _safe_send(context: ContextTypes.DEFAULT_TYPE, chat_id: int, text: str) -> bool:
    """Send a message to someone else. Returns False instead of crashing if Telegram
    refuses (e.g. seeded fake users, or someone who blocked the bot)."""
    try:
        await context.bot.send_message(chat_id=chat_id, text=text, parse_mode=HTML)
        return True
    except TelegramError as error:
        log.info("Could not message %s (%s) — treated as simulated", chat_id, error)
        return False


# ---------------------------------------------------------------------------
# /start onboarding
# ---------------------------------------------------------------------------
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/start — subscribe: pick cohort, opt in as senior, join the community."""
    context.user_data.clear()
    await update.effective_message.reply_text(msg.WELCOME, parse_mode=HTML, reply_markup=msg.cohort_buttons())


async def _on_cohort(update: Update, context: ContextTypes.DEFAULT_TYPE, value: str) -> None:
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
    tg_user = update.effective_user
    existing = backend.get_user(tg_user.id)
    user = backend.save_user(User(
        telegram_id=tg_user.id,
        name=tg_user.first_name,
        cohort=Cohort(cohort),
        is_senior=(value == "yes"),
        joined_at=existing.joined_at if existing else None,
    ))
    senior_line = "You're a senior mentor 🙋 — juniors can ping you." if user.is_senior else ""
    await update.callback_query.edit_message_text(
        f"🎉 <b>Welcome to the TAISP community, {msg.esc(user.name)}!</b> ({user.cohort.value})\n"
        f"{senior_line}\n\n{msg.HELP}",
        parse_mode=HTML,
    )


# ---------------------------------------------------------------------------
# Forwarded / pasted input
# ---------------------------------------------------------------------------
async def handle_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Any forwarded/pasted text or photo -> extract() -> confirm / find_match() -> save or update."""
    user = await _require_user(update)
    if user is None:
        return
    message = update.effective_message

    # 1. Is this an answer to a question we asked (Fix / Ask a senior)?
    awaiting = context.user_data.pop("awaiting", None)
    if awaiting == "ask" and message.text:
        await _send_senior_ping(message, context, user, message.text)
        return
    if awaiting == "fix" and message.text:
        await _apply_fix(message, context, user, message.text)
        return

    # 2. Collect text + photo.
    text = message.text or message.caption
    image_bytes = None
    if message.photo:
        photo_file = await message.photo[-1].get_file()          # [-1] = biggest size
        image_bytes = bytes(await photo_file.download_as_bytearray())
    if not text and not image_bytes:
        await message.reply_text("Send me text or a photo (stickers/files aren't supported yet).")
        return
    origin = _origin_name(message)
    if origin:
        text = f"[Forwarded from: {origin}]\n{text or ''}"

    # 3. Ask the AI. asyncio.to_thread() runs the (slow, blocking) AI call in the
    #    background so the bot stays responsive for other users meanwhile.
    status = await message.reply_text("🔍 Reading that…")
    try:
        extracted = await asyncio.to_thread(backend.extract, text=text, image_bytes=image_bytes)
    except Exception:  # noqa: BLE001 — any AI failure should give a friendly message
        log.exception("extract() failed")
        await status.edit_text("😵 Sorry, I couldn't read that. Try again in a moment, or paste the text.")
        return
    await status.delete()

    # 4. Not sure? Ask before saving.
    if extracted.confidence < CONFIDENCE_THRESHOLD:
        context.user_data["pending"] = extracted
        await message.reply_text(msg.format_confirm(extracted), parse_mode=HTML, reply_markup=msg.confirm_buttons())
        return

    await _match_or_save(message, context, user, extracted)


async def _match_or_save(message: Message, context: ContextTypes.DEFAULT_TYPE,
                         user: User, extracted: ExtractedItem) -> None:
    """Check "same item?" against the user's list + the public repository, then save or show the diff."""
    mine = backend.items_for_user(user.telegram_id)
    mine_ids = {item.id for item in mine}
    candidates = mine + [p for p in backend.public_items() if p.id not in mine_ids]

    match = await asyncio.to_thread(backend.find_match, extracted, candidates)
    # A field the AI couldn't see in the NEW screenshot (empty) shouldn't wipe what we
    # already have — only keep changes that bring a real new value.
    match.changes = {field: (old, new) for field, (old, new) in match.changes.items()
                     if new not in (None, "", [])}
    existing = backend.get_item(match.existing_item_id) if match.is_same and match.existing_item_id else None

    if existing is None:
        await _save_new(message, user, extracted)
        return

    if not match.changes:
        if existing.id in mine_ids:
            await message.reply_text(f"✅ <b>{msg.esc(existing.title)}</b> is already on your list — nothing changed.",
                                     parse_mode=HTML)
        else:
            await message.reply_text("📢 This is already in the public repository:\n\n" + msg.format_item(existing),
                                     parse_mode=HTML, reply_markup=msg.browse_buttons(existing, already_saved=False))
        return

    context.user_data["pending_match"] = (match, extracted)
    await message.reply_text(msg.format_diff(match, existing), parse_mode=HTML, reply_markup=msg.same_item_buttons())


async def _save_new(message: Message, user: User, extracted: ExtractedItem) -> None:
    item = backend.save_item(extracted, owner_id=user.telegram_id, is_public=False)
    clashes = backend.check_clash(user.telegram_id, item)
    crunch = backend.crunch_weeks(user.telegram_id)
    await message.reply_text(msg.format_saved_result(item, clashes, crunch, verb="Saved"), parse_mode=HTML)


async def _apply_fix(message: Message, context: ContextTypes.DEFAULT_TYPE, user: User, reply: str) -> None:
    """User typed 'Title ; 5 Dec 2026 18:00' after tapping ✏️ Fix."""
    pending: ExtractedItem | None = context.user_data.get("pending")
    if pending is None:
        await message.reply_text("Nothing to fix right now — just forward me something.")
        return
    title, _, date_text = (part.strip() for part in reply.partition(";"))
    deadline = _parse_date(date_text) if date_text else None
    if not title or (date_text and deadline is None):
        context.user_data["awaiting"] = "fix"          # keep waiting for a valid answer
        await message.reply_text("I couldn't read that.\n\n" + msg.FIX_INSTRUCTIONS, parse_mode=HTML)
        return
    pending.title = title
    pending.deadline = deadline or pending.deadline
    pending.confidence = 1.0                           # a human checked it
    context.user_data.pop("pending", None)
    await _match_or_save(message, context, user, pending)


def _parse_date(text: str) -> datetime | None:
    """Accepts '5 Dec 2026 18:00', '5 Dec 2026', '5 Dec 18:00' or '5 Dec'. Returns SGT datetime."""
    now = datetime.now(SGT)
    for fmt, has_year in (("%d %b %Y %H:%M", True), ("%d %b %Y", True), ("%d %b %H:%M", False), ("%d %b", False)):
        try:
            parsed = datetime.strptime(text.title(), fmt)
        except ValueError:
            continue
        if not has_year:
            parsed = parsed.replace(year=now.year)
            if parsed.replace(tzinfo=SGT) < now - timedelta(days=1):
                parsed = parsed.replace(year=now.year + 1)  # "5 Jan" in December means next year
        if "%H" not in fmt:
            parsed = parsed.replace(hour=23, minute=59)
        return parsed.replace(tzinfo=SGT)
    return None


# ---------------------------------------------------------------------------
# /browse public repository
# ---------------------------------------------------------------------------
async def browse(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/browse — public repository with Accept buttons and anonymised save counts."""
    user = await _require_user(update)
    if user is None:
        return
    items = backend.public_items()
    if not items:
        await update.effective_message.reply_text("The public repository is empty right now.")
        return
    # Items tagged for the user's cohort first.
    items.sort(key=lambda it: (user.cohort not in it.cohort_tags, it.deadline is None, it.deadline or datetime.max.replace(tzinfo=SGT)))
    my_ids = {it.id for it in backend.items_for_user(user.telegram_id)}
    await update.effective_message.reply_text(
        f"📢 <b>Public repository</b> — {len(items)} items (yours, {user.cohort.value}, first)", parse_mode=HTML)
    for item in items:
        saved = item.id in my_ids
        count = backend.save_count(item.id, user.cohort)
        await update.effective_message.reply_text(
            msg.format_browse_item(item, count, user.cohort, saved),
            parse_mode=HTML, reply_markup=msg.browse_buttons(item, saved),
        )


async def _on_accept(update: Update, context: ContextTypes.DEFAULT_TYPE, user: User, item_id: int) -> None:
    item = backend.accept_public_item(user.telegram_id, item_id)
    clashes = backend.check_clash(user.telegram_id, item)
    crunch = backend.crunch_weeks(user.telegram_id)
    query = update.callback_query
    await query.edit_message_reply_markup(msg.browse_buttons(item, already_saved=True))  # hide Accept
    await query.message.reply_text(msg.format_saved_result(item, clashes, crunch), parse_mode=HTML)


# ---------------------------------------------------------------------------
# Ask a senior
# ---------------------------------------------------------------------------
async def _on_ask(update: Update, context: ContextTypes.DEFAULT_TYPE, item_id: int) -> None:
    item = backend.get_item(item_id)
    if item is None:
        await update.callback_query.message.reply_text("That item no longer exists.")
        return
    context.user_data["awaiting"] = "ask"
    context.user_data["ask_item"] = item_id
    await update.callback_query.message.reply_text(
        f"🙋 What would you like to ask seniors about <b>{msg.esc(item.title)}</b>?\n"
        "Type your question (or /cancel).", parse_mode=HTML)


async def _send_senior_ping(message: Message, context: ContextTypes.DEFAULT_TYPE, user: User, question: str) -> None:
    item_id = context.user_data.pop("ask_item", None)
    item = backend.get_item(item_id) if item_id else None
    if item is None:
        await message.reply_text("Something went wrong — tap 🙋 Ask a senior again.")
        return
    seniors = [s for s in backend.seniors_for(item.id) if s.telegram_id != user.telegram_id]
    if not seniors:
        await message.reply_text("No seniors have signed up for this one yet. 😕 I've noted your interest!")
        return

    ping = msg.format_senior_ping(user.name, user.cohort, user.telegram_id,
                                  message.from_user.username, item, question)
    live = 0
    for senior in seniors:
        backend.record_senior_ping(user.telegram_id, senior.telegram_id, item.id, question)
        if await _safe_send(context, senior.telegram_id, ping):
            live += 1
    names = ", ".join(msg.esc(s.name) for s in seniors)
    simulated = len(seniors) - live
    note = f"\n<i>({simulated} demo senior(s) simulated)</i>" if simulated else ""
    await message.reply_text(f"📨 Sent your question to {len(seniors)} senior(s): {names}.{note}", parse_mode=HTML)


# ---------------------------------------------------------------------------
# Button taps
# ---------------------------------------------------------------------------
async def on_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Button taps: cohort, senior, confirm/fix, same item?, accept (-> check_clash), ask a senior."""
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
        await _on_accept(update, context, user, int(value))
    elif action == "ask":
        await _on_ask(update, context, int(value))
    else:
        log.warning("Unknown button: %s", query.data)


async def _on_confirm(update: Update, context: ContextTypes.DEFAULT_TYPE, user: User, value: str) -> None:
    query = update.callback_query
    if value == "fix":
        if "pending" not in context.user_data:
            await query.edit_message_text("That item expired — please forward it again.")
            return
        context.user_data["awaiting"] = "fix"
        await query.message.reply_text(msg.FIX_INSTRUCTIONS, parse_mode=HTML)
        return

    pending = context.user_data.pop("pending", None)
    if pending is None:
        await query.edit_message_text("That item expired — please forward it again.")
        return
    if value == "no":
        await query.edit_message_text("🗑 Discarded.")
        return
    await query.edit_message_reply_markup(None)            # remove the buttons
    pending.confidence = 1.0                                # a human confirmed it
    await _match_or_save(query.message, context, user, pending)


async def _on_same_item(update: Update, context: ContextTypes.DEFAULT_TYPE, user: User, value: str) -> None:
    query = update.callback_query
    pending = context.user_data.pop("pending_match", None)
    if pending is None:
        await query.edit_message_text("That question expired — please forward the item again.")
        return
    match, extracted = pending
    await query.edit_message_reply_markup(None)

    if value == "no":                                       # different thing after all
        await _save_new(query.message, user, extracted)
        return

    # Yes: update the existing item, log the change, and tell everyone who saved it.
    item = backend.update_item(match.existing_item_id, match.changes, changed_by=user.telegram_id)
    savers = backend.savers_of(item.id)
    if user.telegram_id not in savers:
        backend.accept_public_item(user.telegram_id, item.id)  # put it on their list too
    notice = msg.format_update_notice(item, match)
    others = [sid for sid in savers if sid != user.telegram_id]
    for saver_id in others:
        await _safe_send(context, saver_id, notice)

    text = (f"✅ Updated <b>{msg.esc(item.title)}</b>.\n"
            f"🔔 Notified {len(others)} other scholar(s) who saved this.\n\n"
            f"{msg.format_change_log(backend.change_log_for(item.id))}")
    await query.message.reply_text(text, parse_mode=HTML)


# ---------------------------------------------------------------------------
# Other commands
# ---------------------------------------------------------------------------
async def my_list(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/mylist — everything on the user's list, grouped by TAISP / NHC / NTU / PERSONAL."""
    user = await _require_user(update)
    if user:
        await update.effective_message.reply_text(
            msg.format_my_list(backend.items_for_user(user.telegram_id)), parse_mode=HTML)


async def digest_now(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/digest_now — send daily + weekly digest immediately (for the live demo)."""
    user = await _require_user(update)
    if user is None:
        return
    # Digests are plain text from data/digests.py, so no parse_mode here.
    await update.effective_message.reply_text(backend.daily_digest(user.telegram_id))
    await update.effective_message.reply_text(backend.weekly_digest(user.telegram_id))


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(msg.HELP, parse_mode=HTML)


async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    for key in ("awaiting", "pending", "pending_match", "ask_item"):
        context.user_data.pop(key, None)
    await update.effective_message.reply_text("👌 Cancelled.")


# ---------------------------------------------------------------------------
# Scheduled digests (registered in bot/main.py)
# ---------------------------------------------------------------------------
async def send_daily_digests(context: ContextTypes.DEFAULT_TYPE) -> None:
    for user in backend.all_users():
        await _safe_send_plain(context, user.telegram_id, backend.daily_digest(user.telegram_id))


async def send_weekly_digests(context: ContextTypes.DEFAULT_TYPE) -> None:
    for user in backend.all_users():
        await _safe_send_plain(context, user.telegram_id, backend.weekly_digest(user.telegram_id))


async def _safe_send_plain(context: ContextTypes.DEFAULT_TYPE, chat_id: int, text: str) -> None:
    try:
        await context.bot.send_message(chat_id=chat_id, text=text)
    except TelegramError as error:
        log.info("Digest to %s failed: %s", chat_id, error)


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
