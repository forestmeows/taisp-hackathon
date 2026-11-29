"""Clash checks and Monday-Sunday crunch weeks. Owner: Dev 2."""

from collections import Counter
from datetime import datetime, timedelta

from data import db
from shared.contract import CrunchWeek, Item, Kind


# Revised requirement: four saved deadlines. Sync shared.contract's older
# value through the team's chore/... process; do not edit shared files here.
CRUNCH_THRESHOLD = 4


def _as_sgt(value: datetime) -> datetime:
    """Naive dates from the contract are interpreted as Singapore time."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=db.SGT)
    return value.astimezone(db.SGT)


def _week_start(value: datetime) -> datetime:
    value = _as_sgt(value)
    return (value - timedelta(days=value.weekday())).replace(
        hour=0, minute=0, second=0, microsecond=0,
    )


def _advice(items: list[Item]) -> str:
    counts = Counter(item.kind for item in items)
    labels = {
        Kind.ASSIGNMENT: ('submission', 'submissions'),
        Kind.EXAM: ('exam', 'exams'),
        Kind.OPPORTUNITY: ('opportunity deadline', 'opportunity deadlines'),
        Kind.EVENT: ('event deadline', 'event deadlines'),
    }
    parts = []
    for kind, (singular, plural) in labels.items():
        count = counts[kind]
        if count:
            parts.append(f'{count} {singular if count == 1 else plural}')
    opportunity = next((item for item in items if item.kind == Kind.OPPORTUNITY), None)
    action = (f'Start preparing for {opportunity.title} early.' if opportunity
              else 'Spread the preparation across the week and start early.')
    return ' + '.join(parts) + ' due. ' + action


def check_clash(telegram_id: int, item: Item) -> list[Item]:
    """Items already on the user's list whose deadline falls close to `item`'s
    deadline (same day or within 1 day). Empty list = no clash."""
    if item.deadline is None:
        return []
    target_date = _as_sgt(item.deadline).date()
    return [saved for saved in db.items_for_user(telegram_id)
            if saved.id != item.id and saved.deadline is not None
            and abs((_as_sgt(saved.deadline).date() - target_date).days) <= 1]


def _crunch_weeks_at(
    telegram_id: int, weeks_ahead: int, now: datetime, deadline_end: datetime | None = None,
) -> list[CrunchWeek]:
    """Shared implementation so a digest's supplied clock is honoured too.

    The horizon includes the current calendar week and the following weeks.
    Past deadlines, even earlier today, do not contribute to upcoming workload.
    A digest can supply an inclusive cutoff so deadlines outside its window
    cannot contribute to a warning, even in the same calendar week.
    """
    if weeks_ahead < 0:
        raise ValueError('weeks_ahead cannot be negative')
    if weeks_ahead == 0:
        return []
    now = _as_sgt(now)
    end = _week_start(now) + timedelta(weeks=weeks_ahead)
    cutoff = _as_sgt(deadline_end) if deadline_end is not None else None
    grouped: dict[datetime, list[Item]] = {}
    for item in db.items_for_user(telegram_id):
        if item.deadline is None:
            continue
        deadline = _as_sgt(item.deadline)
        if now <= deadline < end and (cutoff is None or deadline <= cutoff):
            grouped.setdefault(_week_start(deadline), []).append(item)

    weeks = []
    for start, items in sorted(grouped.items()):
        if len(items) < CRUNCH_THRESHOLD:
            continue
        items.sort(key=lambda item: (_as_sgt(item.deadline), item.id))
        last_day = start + timedelta(days=6)
        weeks.append(CrunchWeek(
            week_label=f'{start:%d %b %Y} - {last_day:%d %b %Y}',
            week_start=start, items=items, advice=_advice(items),
        ))
    return weeks


def crunch_weeks(telegram_id: int, weeks_ahead: int = 6) -> list[CrunchWeek]:
    """Upcoming weeks with at least four saved deadlines, with advice text,
    e.g. "Week 10: 3 submissions + exchange essay due. Start the essay this weekend." """
    return _crunch_weeks_at(telegram_id, weeks_ahead, datetime.now(db.SGT))
