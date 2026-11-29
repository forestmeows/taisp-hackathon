"""
shared/contract.py — THE SHARED CONTRACT (owned by all 3 devs)

This file holds only:
  1. Labels (enums)
  2. Data shapes (dataclasses)
  3. The functions each dev PROMISES to provide (signatures + docstrings)

There is no logic here. Never import from ai/, data/ or bot/ in this file.
Changing anything here needs all 3 devs to agree (see CLAUDE.md, section 3).

All dates/times are Python `datetime` objects in Singapore time (SGT, UTC+8).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------

# Below this confidence, the bot shows a "confirm?" tap instead of saving.
CONFIDENCE_THRESHOLD = 0.7

# Daily reminder window: items due within this many days.
DAILY_WINDOW_DAYS = 3

# A week with at least this many deadlines counts as a "crunch week".
CRUNCH_THRESHOLD = 3


# ---------------------------------------------------------------------------
# 1. Labels (enums)
#    Each enum stores a plain string value, so it saves easily into SQLite
#    and Gemini can return it in JSON. Example: Source("NHC") -> Source.NHC
# ---------------------------------------------------------------------------

class Source(str, Enum):
    """Where the information came from."""
    TAISP = "TAISP"        # TAISP Office / programme channels
    NHC = "NHC"            # NTU hall (NHC) messages
    NTU = "NTU"            # NTU-wide: schools, career office, NTULearn, clubs
    PERSONAL = "PERSONAL"  # the user's own modules/assignments


class Kind(str, Enum):
    """What sort of thing it is."""
    ASSIGNMENT = "ASSIGNMENT"    # graded coursework / submission
    EXAM = "EXAM"                # quiz, test, exam
    OPPORTUNITY = "OPPORTUNITY"  # internship, exchange, research, competition, scholarship
    EVENT = "EVENT"              # masterclass, talk, trip, hall event


class Cohort(str, Enum):
    """Year of study in TAISP."""
    Y1 = "Y1"
    Y2 = "Y2"
    Y3 = "Y3"
    Y4 = "Y4"


# ---------------------------------------------------------------------------
# 2. Data shapes (dataclasses)
# ---------------------------------------------------------------------------

@dataclass
class ExtractedItem:
    """What Dev 1's AI pulls out of one screenshot / poster / text.
    Not saved yet — Dev 3 decides whether to confirm, match or save it."""
    title: str                                   # short, e.g. "SC1003 Lab 4 report"
    kind: Kind
    source: Source
    deadline: datetime | None = None             # None if no date found
    details: str = ""                            # 1–3 line summary
    action_needed: str = ""                      # e.g. "Submit on NTULearn", "Register via form"
    org_or_module: str = ""                      # e.g. "SC1003", "Google", "TAISP Office" (helps matching)
    link: str = ""                               # URL if one was found
    cohort_tags: list[Cohort] = field(default_factory=list)  # e.g. [Cohort.Y3] for Berkeley exchange
    confidence: float = 1.0                      # 0.0–1.0; below CONFIDENCE_THRESHOLD -> ask to confirm


@dataclass
class Item:
    """An item stored in the database (private or public)."""
    id: int
    title: str
    kind: Kind
    source: Source
    deadline: datetime | None
    details: str
    action_needed: str
    org_or_module: str
    link: str
    cohort_tags: list[Cohort]
    is_public: bool              # True = in the public repository; False = private to owner
    owner_id: int                # telegram_id of whoever added/published it
    created_at: datetime
    updated_at: datetime
    quota: int | None = None     # optional number of slots (informational; saving is never blocked)


@dataclass
class MatchResult:
    """Dev 1's answer to "is this new item the same as one we already have?"."""
    is_same: bool
    existing_item_id: int | None = None
    # Changed fields: {"deadline": (old_value, new_value), ...}. Empty if nothing changed.
    changes: dict[str, tuple[object, object]] = field(default_factory=dict)
    reason: str = ""             # one line, e.g. "Same poster, deadline moved"


@dataclass
class ChangeLogEntry:
    """One recorded change to an item."""
    id: int
    item_id: int
    field_name: str              # e.g. "deadline"
    old_value: str
    new_value: str
    changed_by: int              # telegram_id
    changed_at: datetime


@dataclass
class User:
    """A subscribed TAISP scholar."""
    telegram_id: int
    name: str
    cohort: Cohort
    is_senior: bool = False      # opted in to answer "Ask a senior" pings
    joined_at: datetime | None = None


@dataclass
class CrunchWeek:
    """A week where deadlines pile up."""
    week_label: str              # e.g. "Week 10" or "7–13 Dec"
    week_start: datetime         # Monday of that week
    items: list[Item]
    advice: str                  # e.g. "3 submissions + exchange essay due. Start the essay this weekend."


# ---------------------------------------------------------------------------
# 3. PROMISED FUNCTIONS — reference only.
#    The real versions live in the files named below. Import them from there,
#    e.g. `from ai.extract import extract`, NOT from this file.
# ---------------------------------------------------------------------------

# ----- Dev 1 (ai/) -----------------------------------------------------------

def extract(text: str | None = None, image_bytes: bytes | None = None) -> ExtractedItem:
    """[ai/extract.py] Turn a forwarded message, pasted text and/or photo into
    one ExtractedItem. At least one of text / image_bytes is given.
    Tags Source (reads chat header/sender in screenshots), Kind, cohort, and sets confidence."""
    ...


def find_match(new: ExtractedItem, candidates: list[Item]) -> MatchResult:
    """[ai/match.py] Decide whether `new` is the same thing as one of `candidates`
    (same assignment/poster/event, possibly with updated details).
    If yes, return its id and the changed fields."""
    ...


# ----- Dev 2 (data/db.py) ------------------------------------------------------

def save_user(user: User) -> User:
    """[data/db.py] Insert or update a subscribed user."""
    ...


def get_user(telegram_id: int) -> User | None:
    """[data/db.py] Get one user, or None if not subscribed."""
    ...


def all_users() -> list[User]:
    """[data/db.py] Everyone subscribed (used to send digests)."""
    ...


def save_item(item: ExtractedItem, owner_id: int, is_public: bool = False) -> Item:
    """[data/db.py] Store a new item. The owner automatically 'saves' it too."""
    ...


def get_item(item_id: int) -> Item | None:
    """[data/db.py] Get one item by id."""
    ...


def items_for_user(telegram_id: int) -> list[Item]:
    """[data/db.py] Every item on this user's list (their private items + public items they accepted)."""
    ...


def public_items(cohort: Cohort | None = None) -> list[Item]:
    """[data/db.py] The public repository, optionally filtered to one cohort's tags."""
    ...


def update_item(item_id: int, changes: dict[str, tuple[object, object]], changed_by: int) -> Item:
    """[data/db.py] Apply changes from a MatchResult, write one ChangeLogEntry per field,
    and return the updated item. Only the item's owner (= publisher, for public items)
    may update it; anyone else gets PermissionError."""
    ...


def change_log_for(item_id: int) -> list[ChangeLogEntry]:
    """[data/db.py] History of changes for one item, oldest first."""
    ...


def accept_public_item(telegram_id: int, item_id: int) -> Item:
    """[data/db.py] Add a public item to this user's own list."""
    ...


def set_original(telegram_id: int, item_id: int, chat_id: int | None, message_id: int | None) -> None:
    """[data/db.py] Remember (None = forget) the user's own Telegram message this save came from."""
    ...


def original_for(telegram_id: int, item_id: int) -> tuple[int, int] | None:
    """[data/db.py] (chat_id, message_id) of the user's original message for this item, or None."""
    ...


def originals_for(telegram_id: int) -> dict[int, tuple[int, int]]:
    """[data/db.py] {item_id: (chat_id, message_id)} for the user's items that have an original."""
    ...


def publish_item(item_id: int, telegram_id: int) -> Item:
    """[data/db.py] Share the user's own private OPPORTUNITY/EVENT (not PERSONAL) to /browse.
    Sets is_public; owner_id stays the publisher, and it leaves the publisher's own list
    (they ✅ Accept it like anyone else). Raises PermissionError/ValueError otherwise."""
    ...


def unpublish_item(item_id: int, telegram_id: int) -> tuple[Item, dict[int, int]]:
    """[data/db.py] Publisher takes their item out of /browse (is_public = 0); it stays on
    their /mylist. Other savers each get a private copy: returns (item, {saver_id: copy_id})."""
    ...


def set_quota(item_id: int, telegram_id: int, quota: int | None) -> Item:
    """[data/db.py] Publisher sets/clears the number of slots. Informational only:
    saving is never blocked."""
    ...


def promote_cohorts(telegram_ids: list[int] | None = None) -> list[tuple[User, Cohort]]:
    """[data/db.py] New academic year: Y1→Y2→Y3→Y4 (Y4 stays). None = everyone.
    Returns [(updated_user, old_cohort)] for those promoted."""
    ...


def savers_of(item_id: int) -> list[int]:
    """[data/db.py] telegram_ids of everyone who saved/accepted this item (for update notifications)."""
    ...


def save_count(item_id: int, cohort: Cohort | None = None) -> int:
    """[data/db.py] Anonymised count of savers, optionally only within one cohort. Never names."""
    ...


def seniors_for(item_id: int) -> list[User]:
    """[data/db.py] Seniors who opted in and have done/are linked to this event or opportunity."""
    ...


def record_senior_ping(from_id: int, senior_id: int, item_id: int, question: str) -> None:
    """[data/db.py] Log an 'Ask a senior' ping."""
    ...


# ----- Dev 2 (data/planner.py) ------------------------------------------------

def check_clash(telegram_id: int, item: Item) -> list[Item]:
    """[data/planner.py] Items already on the user's list whose deadline falls
    close to `item`'s deadline (same day or within 1 day). Empty list = no clash."""
    ...


def crunch_weeks(telegram_id: int, weeks_ahead: int = 6) -> list[CrunchWeek]:
    """[data/planner.py] Upcoming weeks with >= CRUNCH_THRESHOLD deadlines, with advice text."""
    ...


# ----- Dev 2 (data/digests.py) ------------------------------------------------

def daily_digest(telegram_id: int, now: datetime | None = None) -> str:
    """[data/digests.py] Ready-to-send text: items due within DAILY_WINDOW_DAYS, most urgent first."""
    ...


def weekly_digest(telegram_id: int, now: datetime | None = None) -> str:
    """[data/digests.py] Ready-to-send text: opportunities, exams and graded deadlines,
    split into "Relevant now" and "Start preparing" using the user's cohort.
    Includes any crunch-week warning. Never includes other users' private items."""
    ...
