"""bot/backend.py — ONE place where the bot gets its AI + data functions. Owner: Dev 3.

The rest of bot/ always calls `backend.<function>(...)`, never ai/ or data/ directly.

    USE_FAKE_DATA=0 (default) -> REAL: Dev 1's Gemini ai/ + Dev 2's SQLite data/ (bot.db)
    USE_FAKE_DATA=1           -> OFFLINE BACKUP: bot/fakes.py in-memory data +
                                 Dev 1's fake_extract / fake_find_match (no Gemini, no wifi needed
                                 for the AI). Everything resets when the bot restarts.

This file also has a few small bot-only helpers that Dev 2's data/db.py doesn't offer
(remove an item from MY list, demo setup). They use data/db.py's own connection
helper so they follow the same DB_PATH and foreign-key rules — data/ itself is untouched.
"""

import logging
import os
from dataclasses import asdict

from shared.contract import ExtractedItem, Item, MatchResult

from bot.editing import CLEAR

log = logging.getLogger(__name__)

USE_FAKE_DATA = os.getenv("USE_FAKE_DATA", "0").strip() == "1"

# ---------------------------------------------------------------------------
# Data functions (names + signatures exactly as in shared/contract.py)
# ---------------------------------------------------------------------------
if USE_FAKE_DATA:
    log.warning("USE_FAKE_DATA=1 -> using OFFLINE fake data + fake AI (bot/fakes.py).")
    from ai.extract import fake_extract as _extract
    from ai.match import fake_find_match as _find_match
    from bot import fakes
    from bot.fakes import (  # noqa: F401  (re-exported for the bot to use)
        accept_public_item, all_users, change_log_for, check_clash, crunch_weeks,
        get_item, get_user, items_for_user, original_for, originals_for,
        public_items, publish_item, record_senior_ping, save_count, save_item, save_user,
        savers_of, seniors_for, set_original, set_quota, unpublish_item, update_item, weekly_digest,
        promote_cohorts,
        open_advice_thread, advice_thread, reply_to_advice, advice_message_for_retry,
        mark_advice_delivery, mark_advice_receipt, advice_thread_for_message, close_advice_thread,
        bind_advice_message,
    )
    DEMO_USER_ID = None
else:
    log.info("Using REAL Gemini AI (ai/) + SQLite database (data/).")
    from ai.extract import extract as _extract
    from ai.match import find_match as _find_match
    from data import db as _db
    from data.db import (  # noqa: F401
        accept_public_item, all_users, change_log_for, get_item, get_user,
        items_for_user, original_for, originals_for, public_items, publish_item,
        record_senior_ping, save_count, save_item, save_user, savers_of,
        seniors_for, set_original, set_quota, unpublish_item, update_item, promote_cohorts,
        open_advice_thread, advice_thread, reply_to_advice, advice_message_for_retry,
        mark_advice_delivery, mark_advice_receipt, advice_thread_for_message, close_advice_thread,
        bind_advice_message,
    )
    from data.digests import weekly_digest  # noqa: F401
    from data.planner import check_clash, crunch_weeks  # noqa: F401
    from data.seed import DEMO_USER_ID

# Gemini errors carry a message that is safe to show to users.
from ai.gemini import GeminiError  # noqa: E402,F401
from data.db import ADVICE_TEXT_LIMIT  # noqa: E402,F401

# Seeded demo accounts use made-up Telegram ids in ONE narrow block: 900,000,000-900,000,999
# (data/seed.py uses 900000001-900000017). Real Telegram ids are usually 10 digits
# (e.g. 5341584565), so a plain ">= 900,000,000" check would wrongly skip real people. Telegram can't
# deliver to them, so the bot treats them as "simulated" and skips them for digests.
FAKE_ID_START = 900_000_000
FAKE_ID_END = 900_001_000   # exclusive


def is_demo_account(telegram_id: int) -> bool:
    return FAKE_ID_START <= telegram_id < FAKE_ID_END


# ---------------------------------------------------------------------------
# AI functions
# ---------------------------------------------------------------------------
def extract(text: str | None = None, image_bytes: bytes | None = None) -> ExtractedItem:
    return _extract(text=text, image_bytes=image_bytes)


def find_match(new: ExtractedItem, candidates: list[Item]) -> MatchResult:
    return _find_match(new, candidates)


# ---------------------------------------------------------------------------
# Bot-only helpers
# ---------------------------------------------------------------------------
def remove_from_list(telegram_id: int, item_id: int) -> bool:
    """'✅ Done / Delete': take an item off THIS user's list.
    - Public item: only this user's save is removed (others keep it).
    - Private item they own: the item itself is deleted (nobody else can see it anyway).
    Returns True if something was removed."""
    if USE_FAKE_DATA:
        return fakes.remove_from_list(telegram_id, item_id)
    with _db._connect() as connection:
        removed = connection.execute(
            "DELETE FROM user_items WHERE telegram_id = ? AND item_id = ?", (telegram_id, item_id),
        ).rowcount
        # ON DELETE CASCADE in schema.sql cleans up change_log etc. for this private item.
        connection.execute(
            "DELETE FROM items WHERE id = ? AND is_public = 0 AND owner_id = ?", (item_id, telegram_id),
        )
        return removed > 0


def demo_setup(telegram_id: int, is_senior: bool) -> tuple[int, int]:
    """DEMO ONLY (/demo_setup). Dev 2's seed puts the demo coursework on a fake account,
    so a real presenter starts with an empty list. This copies the seeded demo scholar's
    PRIVATE coursework onto your own list (as your own private items), so the clash +
    crunch-week warnings fire when you Accept the Berkeley exchange in /browse.
    If you opted in as a senior, it also links you to every public item so
    'Ask a senior' pings reach your phone for real.
    Returns (items_copied, items_linked_as_senior)."""
    if USE_FAKE_DATA:
        return 0, 0  # fake mode already gives every new user demo coursework
    have = {it.title for it in items_for_user(telegram_id)}
    copied = 0
    for item in items_for_user(DEMO_USER_ID):
        if item.is_public or item.title in have:
            continue
        fields = {k: v for k, v in asdict(item).items() if k in ExtractedItem.__dataclass_fields__}
        save_item(ExtractedItem(**fields), owner_id=telegram_id, is_public=False)
        copied += 1
    linked = 0
    if is_senior:
        with _db._connect() as connection:
            for item in public_items():
                linked += connection.execute(
                    "INSERT OR IGNORE INTO senior_links (senior_id, item_id) VALUES (?, ?)",
                    (telegram_id, item.id),
                ).rowcount
    return copied, linked


def edit_item(telegram_id: int, item: Item, fields: dict[str, object]) -> tuple[Item, dict]:
    """'✏️ Edit': apply the user's typed changes through Dev 2's update_item(),
    so they're validated and written to the change log like any other update.
    `fields` comes from bot.editing.parse_edit(). Returns (updated item, changes applied)."""
    changes = {}
    for name, new in fields.items():
        new = None if new is CLEAR else new
        old = getattr(item, name)
        if old != new:
            changes[name] = (old, new)
    if not changes:
        return item, {}
    # quota isn't an extracted field, so it has its own owner-only setter.
    quota_change = changes.pop("quota", None)
    if changes:
        item = update_item(item.id, changes, changed_by=telegram_id)
    if quota_change is not None:
        item = set_quota(item.id, telegram_id, quota_change[1])
        changes["quota"] = quota_change
    return item, changes
