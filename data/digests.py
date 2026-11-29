"""data/digests.py — daily + weekly digest text. Owner: Dev 2."""

from datetime import datetime


def daily_digest(telegram_id: int, now: datetime | None = None) -> str:
    """Ready-to-send text: items due within DAILY_WINDOW_DAYS, most urgent first."""
    raise NotImplementedError("TODO: Dev 2")


def weekly_digest(telegram_id: int, now: datetime | None = None) -> str:
    """Ready-to-send text: opportunities, exams and graded deadlines, split into
    "Relevant now" and "Start preparing" using the user's cohort.
    Includes any crunch-week warning. Never includes other users' private items."""
    raise NotImplementedError("TODO: Dev 2")
