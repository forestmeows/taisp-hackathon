"""bot/priority.py — priority index for reminders and /mylist. Owner: Dev 3.

Every item gets an automatic priority:
    🔴 HIGH    due within 3 days, OR an EXAM, OR from TAISP
    🟡 MEDIUM  due within 7 days, OR an ASSIGNMENT / OPPORTUNITY
    🟢 LOW     everything else (due later than 7 days, EVENTs)

Users can override it with the "🔼 Priority" button (Low -> Medium -> High -> Low).
Overrides are stored per user in bot/priority_prefs.json (NOT in Dev 2's database),
e.g. {"123456": {"42": {"level": "HIGH", "created_at": "2026-11-29T20:00:00+08:00"}}}

We also store the item's created_at, so if someone re-seeds bot.db and item ids get
reused for different items, old overrides are ignored instead of applied to the wrong item.
"""

import json
import logging
import os
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

from shared.contract import DAILY_WINDOW_DAYS, Item, Kind, Source

log = logging.getLogger(__name__)

SGT = timezone(timedelta(hours=8), "SGT")
PREFS_PATH = Path(__file__).resolve().parent / "priority_prefs.json"
_lock = threading.Lock()  # stops two button taps writing the file at the same time

HIGH, MEDIUM, LOW = "HIGH", "MEDIUM", "LOW"
ORDER = {HIGH: 0, MEDIUM: 1, LOW: 2}                 # used for sorting (High first)
NEXT = {LOW: MEDIUM, MEDIUM: HIGH, HIGH: LOW}        # what the button cycles to
BADGE = {HIGH: "🔴 High", MEDIUM: "🟡 Medium", LOW: "🟢 Low"}


def _as_sgt(when: datetime) -> datetime:
    return when if when.tzinfo else when.replace(tzinfo=SGT)


def default_priority(item: Item, now: datetime | None = None) -> str:
    """The automatic priority, before any user override."""
    now = now or datetime.now(SGT)
    days_left = (_as_sgt(item.deadline) - now).total_seconds() / 86400 if item.deadline else None

    if (days_left is not None and days_left <= DAILY_WINDOW_DAYS) or item.kind == Kind.EXAM \
            or item.source == Source.TAISP:
        return HIGH
    if (days_left is not None and days_left <= 7) or item.kind in (Kind.ASSIGNMENT, Kind.OPPORTUNITY):
        return MEDIUM
    return LOW


# ---------------------------------------------------------------------------
# The JSON file
# ---------------------------------------------------------------------------
def _load() -> dict:
    try:
        return json.loads(PREFS_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        log.warning("Could not read %s — starting with no priority overrides", PREFS_PATH)
        return {}


def _save(prefs: dict) -> None:
    # Write to a temporary file first, then swap it in, so a crash can't leave half a file.
    tmp = PREFS_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(prefs, indent=2), encoding="utf-8")
    os.replace(tmp, PREFS_PATH)


def _stamp(item: Item) -> str:
    return item.created_at.isoformat() if item.created_at else ""


def _override(prefs: dict, telegram_id: int, item: Item) -> str | None:
    entry = prefs.get(str(telegram_id), {}).get(str(item.id))
    if entry and entry.get("created_at") == _stamp(item) and entry.get("level") in ORDER:
        return entry["level"]
    return None


# ---------------------------------------------------------------------------
# Public helpers used by handlers.py
# ---------------------------------------------------------------------------
def priority_for(telegram_id: int, item: Item, now: datetime | None = None) -> tuple[str, bool]:
    """(level, is_user_override) for one item."""
    level = _override(_load(), telegram_id, item)
    return (level, True) if level else (default_priority(item, now), False)


def priorities_for(telegram_id: int, items: list[Item], now: datetime | None = None) -> dict[int, tuple[str, bool]]:
    """Same as priority_for, for many items with one file read."""
    prefs = _load()
    result = {}
    for item in items:
        level = _override(prefs, telegram_id, item)
        result[item.id] = (level, True) if level else (default_priority(item, now), False)
    return result


def sort_by_priority(telegram_id: int, items: list[Item], now: datetime | None = None) -> list[Item]:
    """High -> Medium -> Low, then earliest deadline (no deadline last)."""
    levels = priorities_for(telegram_id, items, now)
    far_future = datetime.max.replace(tzinfo=SGT)
    return sorted(items, key=lambda it: (
        ORDER[levels[it.id][0]],
        _as_sgt(it.deadline) if it.deadline else far_future,
        it.id,
    ))


def cycle_priority(telegram_id: int, item: Item) -> str:
    """Move the item to the next level (Low -> Medium -> High -> Low) and save it."""
    with _lock:
        prefs = _load()
        current = _override(prefs, telegram_id, item) or default_priority(item)
        new_level = NEXT[current]
        prefs.setdefault(str(telegram_id), {})[str(item.id)] = {"level": new_level, "created_at": _stamp(item)}
        _save(prefs)
    return new_level


def move(telegram_id: int, old_item_id: int, new_item: Item) -> None:
    """Carry an override over to a copied item (used when a publisher unpublishes)."""
    with _lock:
        prefs = _load()
        entry = prefs.get(str(telegram_id), {}).pop(str(old_item_id), None)
        if entry is not None:
            prefs[str(telegram_id)][str(new_item.id)] = {"level": entry["level"], "created_at": _stamp(new_item)}
            _save(prefs)


def forget(telegram_id: int, item_id: int) -> None:
    """Drop an override (called when an item is marked Done / deleted)."""
    with _lock:
        prefs = _load()
        if prefs.get(str(telegram_id), {}).pop(str(item_id), None) is not None:
            _save(prefs)
