"""bot/academic_year.py — the yearly "everyone moves up one year" upgrade. Owner: Dev 3.

NTU's academic year starts in August. On NEW_YEAR_MONTH/NEW_YEAR_DAY every scholar
moves up a year (Y1→Y2→Y3→Y4; Y4 stays) and is asked if they'd like to be a
senior mentor. Change the two constants below if the TAISP Office prefers another date.

We remember the last academic year we promoted in bot/academic_year.json, so:
  - restarting the bot never promotes anyone twice;
  - if the bot was off on 1 August, it catches up the next time it runs;
  - the very FIRST run only records the current year (it doesn't promote everyone
    just because today happens to be after 1 August).
"""

import json
import logging
import os
from datetime import date
from pathlib import Path

log = logging.getLogger(__name__)

NEW_YEAR_MONTH, NEW_YEAR_DAY = 8, 1        # 1 August
STATE_PATH = Path(__file__).resolve().parent / "academic_year.json"


def academic_year_of(today: date) -> int:
    """The calendar year in which the current academic year started (AY2026/27 -> 2026)."""
    started = (today.month, today.day) >= (NEW_YEAR_MONTH, NEW_YEAR_DAY)
    return today.year if started else today.year - 1


def _load() -> dict:
    try:
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        log.warning("Could not read %s — treating as first run", STATE_PATH)
        return {}


def _save(state: dict) -> None:
    tmp = STATE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
    os.replace(tmp, STATE_PATH)


def promotion_due(today: date) -> bool:
    """True once per academic year. Records the year so it won't fire again."""
    current = academic_year_of(today)
    state = _load()
    last = state.get("last_promoted_year")
    if last is None:                       # first ever run: just remember where we are
        _save({"last_promoted_year": current})
        return False
    if last >= current:
        return False
    _save({"last_promoted_year": current})
    return True
