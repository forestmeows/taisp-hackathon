"""Plain-text, private daily and cohort-aware weekly digests. Owner: Dev 2."""

from calendar import monthrange
from datetime import datetime, timedelta

from data import db, planner
from shared.contract import DAILY_WINDOW_DAYS, Cohort, Item


def _one_month_later(value: datetime) -> datetime:
    """Same local time next month, clamped for shorter months (Jan 31 -> Feb 28)."""
    month = value.month % 12 + 1
    year = value.year + (value.month == 12)
    day = min(value.day, monthrange(year, month)[1])
    return value.replace(year=year, month=month, day=day)


def _sort_items(items: list[Item]) -> list[Item]:
    return sorted(items, key=lambda item: (
        item.deadline is None,
        planner._as_sgt(item.deadline) if item.deadline else datetime.max.replace(tzinfo=db.SGT),
        item.id,
    ))


def _format_item(item: Item) -> str:
    deadline = (f'due {planner._as_sgt(item.deadline):%d %b %Y, %H:%M} SGT'
                if item.deadline else 'Deadline not confirmed')
    lines = [f'- {item.title} [{item.source.value}] - {deadline}']
    if item.action_needed:
        lines.append(f'  Action: {item.action_needed}')
    if item.link:
        lines.append(f'  {item.link}')
    return '\n'.join(lines)


def _section(title: str, items: list[Item]) -> str:
    body = '\n'.join(_format_item(item) for item in _sort_items(items))
    return title + '\n' + (body or 'Nothing to flag here.')


def _public_stage(item: Item, cohort: Cohort, stages: dict[int, str], saved: bool) -> str | None:
    """Explicit preparation metadata takes priority over audience tags."""
    stage = stages.get(item.id)
    if stage in ('Relevant now', 'Start preparing'):
        return stage
    if not item.cohort_tags or cohort in item.cohort_tags:
        return 'Relevant now'
    # A higher-year tag alone is not a reason to prompt early preparation.
    # Keep anything explicitly saved, even if its audience is another cohort.
    return 'Relevant now' if saved else None


def daily_digest(telegram_id: int, now: datetime | None = None) -> str:
    """Ready-to-send text: items due within DAILY_WINDOW_DAYS, most urgent first."""
    if db.get_user(telegram_id) is None:
        return 'Use /start to subscribe before requesting reminders.'
    now = planner._as_sgt(now if now is not None else datetime.now(db.SGT))
    end = now + timedelta(days=DAILY_WINDOW_DAYS)
    items = [item for item in db.items_for_user(telegram_id)
             if item.deadline is not None and now <= planner._as_sgt(item.deadline) <= end]
    if not items:
        return f'Daily reminders\nNo deadlines in the next {DAILY_WINDOW_DAYS} days.'
    return _section(f'Daily reminders - next {DAILY_WINDOW_DAYS} days', items)


def weekly_digest(telegram_id: int, now: datetime | None = None) -> str:
    """Ready-to-send text: opportunities, exams and graded deadlines, split into
    "Relevant now" and "Start preparing" using the user's cohort.
    Includes any crunch-week warning. Never includes other users' private items."""
    user = db.get_user(telegram_id)
    if user is None:
        return 'Use /start to subscribe before requesting a digest.'
    now = planner._as_sgt(now if now is not None else datetime.now(db.SGT))
    end = _one_month_later(now)
    saved = {item.id: item for item in db.items_for_user(telegram_id)}
    # The user's own list is the only source of private items.
    candidates = {item.id: item for item in db.public_items()}
    candidates.update(saved)
    stages = db.cohort_stages(user.cohort)
    relevant, preparing = [], []
    for item in candidates.values():
        # Unknown dates stay in the saved list, but cannot be placed inside a
        # one-month reminder window with confidence.
        if item.deadline is None or not (now <= planner._as_sgt(item.deadline) <= end):
            continue
        stage = (_public_stage(item, user.cohort, stages, item.id in saved)
                 if item.is_public else 'Relevant now')
        if stage == 'Relevant now':
            relevant.append(item)
        elif stage == 'Start preparing':
            preparing.append(item)
    sections = [
        f'Weekly digest - {user.cohort.value}\nUpcoming deadlines through {end:%d %b %Y, %H:%M} SGT (one month ahead).',
        _section('Relevant now', relevant),
        _section('Start preparing', preparing),
    ]
    # Six calendar weeks cover any one-month span; the exact cutoff is applied
    # before counting deadlines, so partial weeks do not create false alerts.
    weeks = planner._crunch_weeks_at(telegram_id, 6, now, deadline_end=end)
    if weeks:
        sections.append('Crunch-week warning\n' + '\n'.join(
            f'- {week.week_label}: {week.advice}' for week in weeks
        ))
    return '\n\n'.join(sections)
