"""data/db.py — all database reads/writes (SQLite). Owner: Dev 2."""

from shared.contract import ChangeLogEntry, Cohort, ExtractedItem, Item, User

# TODO (Dev 2): open sqlite3 connection using DB_PATH from .env, run schema.sql if needed.


def save_user(user: User) -> User:
    """Insert or update a subscribed user."""
    raise NotImplementedError("TODO: Dev 2")


def get_user(telegram_id: int) -> User | None:
    """Get one user, or None if not subscribed."""
    raise NotImplementedError("TODO: Dev 2")


def all_users() -> list[User]:
    """Everyone subscribed (used to send digests)."""
    raise NotImplementedError("TODO: Dev 2")


def save_item(item: ExtractedItem, owner_id: int, is_public: bool = False) -> Item:
    """Store a new item. The owner automatically 'saves' it too."""
    raise NotImplementedError("TODO: Dev 2")


def get_item(item_id: int) -> Item | None:
    """Get one item by id."""
    raise NotImplementedError("TODO: Dev 2")


def items_for_user(telegram_id: int) -> list[Item]:
    """Every item on this user's list (their private items + public items they accepted)."""
    raise NotImplementedError("TODO: Dev 2")


def public_items(cohort: Cohort | None = None) -> list[Item]:
    """The public repository, optionally filtered to one cohort's tags."""
    raise NotImplementedError("TODO: Dev 2")


def update_item(item_id: int, changes: dict[str, tuple[object, object]], changed_by: int) -> Item:
    """Apply changes from a MatchResult, write one ChangeLogEntry per field,
    and return the updated item."""
    raise NotImplementedError("TODO: Dev 2")


def change_log_for(item_id: int) -> list[ChangeLogEntry]:
    """History of changes for one item, oldest first."""
    raise NotImplementedError("TODO: Dev 2")


def accept_public_item(telegram_id: int, item_id: int) -> Item:
    """Add a public item to this user's own list."""
    raise NotImplementedError("TODO: Dev 2")


def savers_of(item_id: int) -> list[int]:
    """telegram_ids of everyone who saved/accepted this item (for update notifications)."""
    raise NotImplementedError("TODO: Dev 2")


def save_count(item_id: int, cohort: Cohort | None = None) -> int:
    """Anonymised count of savers, optionally only within one cohort. Never names."""
    raise NotImplementedError("TODO: Dev 2")


def seniors_for(item_id: int) -> list[User]:
    """Seniors who opted in and have done/are linked to this event or opportunity."""
    raise NotImplementedError("TODO: Dev 2")


def record_senior_ping(from_id: int, senior_id: int, item_id: int, question: str) -> None:
    """Log an 'Ask a senior' ping."""
    raise NotImplementedError("TODO: Dev 2")
