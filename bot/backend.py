"""bot/backend.py — ONE place where the bot gets its AI + data functions. Owner: Dev 3.

The rest of bot/ always calls `backend.<function>(...)`, never ai/ or data/ directly.
That way, swapping fakes for the real code is a one-line change here (or an env var).

    AI (Dev 1):   always tries the real ai/ functions first. If they still raise
                  NotImplementedError, falls back to bot/fakes.py.
    Data (Dev 2): USE_FAKE_DATA=1 (default) -> bot/fakes.py (in-memory)
                  USE_FAKE_DATA=0           -> real data/db.py, data/planner.py, data/digests.py
                  Put USE_FAKE_DATA=0 in your .env once Dev 2's code is merged.
"""

import logging
import os

from shared.contract import ExtractedItem, Item, MatchResult

from bot import fakes

log = logging.getLogger(__name__)

USE_FAKE_DATA = os.getenv("USE_FAKE_DATA", "1") != "0"

# ---------------------------------------------------------------------------
# Data functions (names + signatures exactly as in shared/contract.py)
# ---------------------------------------------------------------------------
if USE_FAKE_DATA:
    log.warning("Using FAKE in-memory data (bot/fakes.py). Set USE_FAKE_DATA=0 for real data/.")
    from bot.fakes import (  # noqa: F401  (re-exported for the bot to use)
        accept_public_item, all_users, change_log_for, check_clash, crunch_weeks,
        daily_digest, get_item, get_user, items_for_user, public_items,
        record_senior_ping, save_count, save_item, save_user, savers_of,
        seniors_for, update_item, weekly_digest,
    )
else:
    from data.db import (  # noqa: F401
        accept_public_item, all_users, change_log_for, get_item, get_user,
        items_for_user, public_items, record_senior_ping, save_count, save_item,
        save_user, savers_of, seniors_for, update_item,
    )
    from data.digests import daily_digest, weekly_digest  # noqa: F401
    from data.planner import check_clash, crunch_weeks  # noqa: F401


# ---------------------------------------------------------------------------
# AI functions (real first, fake fallback)
# ---------------------------------------------------------------------------
def extract(text: str | None = None, image_bytes: bytes | None = None) -> ExtractedItem:
    from ai.extract import extract as real_extract
    try:
        return real_extract(text=text, image_bytes=image_bytes)
    except NotImplementedError:
        log.warning("ai.extract not ready yet, using fake_extract")
        return fakes.fake_extract(text=text, image_bytes=image_bytes)


def find_match(new: ExtractedItem, candidates: list[Item]) -> MatchResult:
    from ai.match import find_match as real_find_match
    try:
        return real_find_match(new, candidates)
    except NotImplementedError:
        log.warning("ai.find_match not ready yet, assuming no match")
        return MatchResult(is_same=False, reason="find_match not implemented yet")
