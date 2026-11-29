"""data/planner.py — clash check + crunch-week detection. Owner: Dev 2."""

from shared.contract import CrunchWeek, Item


def check_clash(telegram_id: int, item: Item) -> list[Item]:
    """Items already on the user's list whose deadline falls close to `item`'s
    deadline (same day or within 1 day). Empty list = no clash."""
    raise NotImplementedError("TODO: Dev 2")


def crunch_weeks(telegram_id: int, weeks_ahead: int = 6) -> list[CrunchWeek]:
    """Upcoming weeks with >= CRUNCH_THRESHOLD deadlines, with advice text,
    e.g. "Week 10: 3 submissions + exchange essay due. Start the essay this weekend." """
    raise NotImplementedError("TODO: Dev 2")
