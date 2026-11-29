"""bot/messages.py — message text + button layouts. Owner: Dev 3."""

from shared.contract import ExtractedItem, Item, MatchResult


def format_item(item: Item) -> str:
    """One item as a short Telegram message (title, source tag, deadline, action)."""
    raise NotImplementedError("TODO: Dev 3")


def format_confirm(extracted: ExtractedItem) -> str:
    """Text for a low-confidence item, shown with ✅ Confirm / ✏️ Fix buttons."""
    raise NotImplementedError("TODO: Dev 3")


def format_diff(match: MatchResult, item: Item) -> str:
    """Text showing what changed, e.g. "Deadline moved 5 Dec → 12 Dec"."""
    raise NotImplementedError("TODO: Dev 3")


# TODO (Dev 3): InlineKeyboardMarkup builders — confirm/fix, accept, ask a senior.
