"""bot/fakes.py — TEMPORARY in-memory stand-ins for Dev 2's data/ functions. Owner: Dev 3.

Why this exists:
    data/ (Dev 2) isn't finished yet, but the bot needs somewhere to keep users
    and items so we can test every flow on Telegram today.

How it works:
    Every function here has EXACTLY the same name, arguments and return type as
    the promised function in shared/contract.py. bot/backend.py decides whether
    to use these fakes or the real data/ code (USE_FAKE_DATA=1 in .env -> fakes; default is real).

Important:
    - Everything lives in Python dictionaries, so it is wiped when the bot restarts.
    - Seeded "fake" scholars/seniors have made-up Telegram ids (900000001+), so
      messages to them are "simulated" (Telegram will refuse them; the bot ignores that).
    - Kept as an OFFLINE BACKUP for the demo (if wifi/Gemini dies): set USE_FAKE_DATA=1.
"""

from __future__ import annotations

import logging
import secrets
from dataclasses import asdict
from datetime import datetime, timedelta, timezone

from shared.contract import (
    CRUNCH_THRESHOLD,
    DAILY_WINDOW_DAYS,
    ChangeLogEntry,
    Cohort,
    CrunchWeek,
    ExtractedItem,
    Item,
    Kind,
    Source,
    User,
)

log = logging.getLogger(__name__)

SGT = timezone(timedelta(hours=8), "SGT")

# ---------------------------------------------------------------------------
# The in-memory "database"
# ---------------------------------------------------------------------------
_users: dict[int, User] = {}              # telegram_id -> User
_items: dict[int, Item] = {}              # item_id -> Item
_saves: dict[int, set[int]] = {}          # item_id -> {telegram_ids who saved it}
_change_log: list[ChangeLogEntry] = []
_senior_links: dict[int, set[int]] = {}   # item_id -> {senior telegram_ids who did it}
_pings: list[dict] = []
_next_id = {"item": 1, "log": 1}

FAKE_ID_START = 900_000_001  # seeded fake people start here
FAKE_ID_END = 900_001_000    # ...and stay below here. Real Telegram ids (often 10 digits) are outside it.


def _is_fake(telegram_id: int) -> bool:
    return FAKE_ID_START <= telegram_id < FAKE_ID_END


def sgt_now() -> datetime:
    """Current time in Singapore."""
    return datetime.now(SGT)


def _as_sgt(when: datetime | None) -> datetime | None:
    """Make sure a datetime has a timezone (assume SGT if missing), so comparisons never crash."""
    if when is None:
        return None
    return when if when.tzinfo else when.replace(tzinfo=SGT)


def _new_item(extracted: ExtractedItem, owner_id: int, is_public: bool) -> Item:
    """Turn an ExtractedItem into a stored Item (adds id + timestamps)."""
    fields = asdict(extracted)
    fields.pop("confidence")                     # Item has no confidence field
    fields["kind"] = extracted.kind              # asdict keeps enums, but be explicit
    fields["source"] = extracted.source
    fields["cohort_tags"] = list(extracted.cohort_tags)
    fields["deadline"] = _as_sgt(extracted.deadline)
    item = Item(
        id=_next_id["item"],
        is_public=is_public,
        owner_id=owner_id,
        created_at=sgt_now(),
        updated_at=sgt_now(),
        **fields,
    )
    _next_id["item"] += 1
    _items[item.id] = item
    _saves[item.id] = {owner_id}
    return item


# ---------------------------------------------------------------------------
# Demo seed data (runs once when this file is imported)
# ---------------------------------------------------------------------------
def _next_monday(start: datetime) -> datetime:
    days_ahead = (7 - start.weekday()) % 7 or 7
    return (start + timedelta(days=days_ahead)).replace(hour=0, minute=0, second=0, microsecond=0)


# The "crunch week" used by the demo: the week after next.
CRUNCH_WEEK_START = _next_monday(sgt_now()) + timedelta(days=7)


def _seed() -> None:
    taisp_office = FAKE_ID_START  # pretend TAISP Office account publishes public items
    _users[taisp_office] = User(taisp_office, "TAISP Office", Cohort.Y4, False, sgt_now())

    # Two fake seniors who opted in to "Ask a senior".
    senior_a, senior_b = FAKE_ID_START + 1, FAKE_ID_START + 2
    _users[senior_a] = User(senior_a, "Senior Jia Hui (Y4, did Berkeley)", Cohort.Y4, True, sgt_now())
    _users[senior_b] = User(senior_b, "Senior Arjun (Y4, ex-Google intern)", Cohort.Y4, True, sgt_now())

    # Twelve fake scholars across cohorts, so anonymised counts look realistic.
    cohorts = [Cohort.Y1] * 4 + [Cohort.Y2] * 3 + [Cohort.Y3] * 5
    fake_scholars = []
    for i, cohort in enumerate(cohorts):
        uid = FAKE_ID_START + 10 + i
        _users[uid] = User(uid, f"Scholar {i + 1}", cohort, False, sgt_now())
        fake_scholars.append(uid)

    def publish(title, kind, deadline, details, action, org, cohorts_, savers=(), seniors=()):
        item = _new_item(
            ExtractedItem(
                title=title, kind=kind, source=Source.TAISP, deadline=deadline,
                details=details, action_needed=action, org_or_module=org,
                cohort_tags=cohorts_,
            ),
            owner_id=taisp_office,
            is_public=True,
        )
        _saves[item.id].update(savers)
        _senior_links[item.id] = set(seniors)
        return item

    # Title/org/kind/deadline match Dev 1's fake "demo: berkeley exchange original",
    # so forwarding "demo: berkeley exchange revised" shows a 5 Dec -> 12 Dec diff.
    publish(
        "Berkeley Exchange", Kind.OPPORTUNITY, datetime(2026, 12, 5, 17, tzinfo=SGT),
        "Y3 semester exchange at UC Berkeley. Needs essay + 2 references.",
        "Submit the exchange application", "TAISP Office", [Cohort.Y3],
        savers=fake_scholars[7:12] + fake_scholars[0:2], seniors=[senior_a],
    )
    publish(
        "Y2S1 Masterclass: AI Safety", Kind.EVENT, CRUNCH_WEEK_START + timedelta(days=2, hours=19),
        "TAISP masterclass with an industry speaker. RSVP required.",
        "RSVP via the TAISP form", "TAISP Office", [Cohort.Y2],
        savers=fake_scholars[4:7],
    )
    publish(
        "ACI Trip", Kind.EVENT, CRUNCH_WEEK_START + timedelta(days=4, hours=12),
        "Overseas Academic & Cultural Immersion trip. Sign-up closes at noon.",
        "Sign up + pay deposit", "TAISP Office", [Cohort.Y1, Cohort.Y2],
        savers=fake_scholars[0:5],
    )
    publish(
        "Google STEP Internship", Kind.OPPORTUNITY, CRUNCH_WEEK_START + timedelta(days=3, hours=23, minutes=59),
        "Summer internship for early-year students. Resume + transcript.",
        "Apply on Google Careers", "Google", [Cohort.Y1, Cohort.Y2],
        savers=fake_scholars[0:3] + fake_scholars[4:6], seniors=[senior_b],
    )
    publish(
        "Y2 Research Attachment (URECA)", Kind.OPPORTUNITY, sgt_now() + timedelta(days=40),
        "Year-long undergraduate research with an NTU prof.",
        "Email a supervisor + submit proposal", "NTU", [Cohort.Y2],
        savers=fake_scholars[4:7],
    )


def _seed_personal_items(telegram_id: int) -> None:
    """Give a new user a few private assignments in the crunch week, so the
    clash check and crunch-week warning have something to find in the demo."""
    w = CRUNCH_WEEK_START
    demo = [
        ("SC1003 Lab 4 report", Kind.ASSIGNMENT, w + timedelta(days=1, hours=23, minutes=59), "SC1003", "Submit on NTULearn"),
        ("MH1810 Quiz 3", Kind.EXAM, w + timedelta(days=2, hours=10), "MH1810", "Revise chapters 5–6"),
        ("SC1005 Assignment 2", Kind.ASSIGNMENT, w + timedelta(days=3, hours=23, minutes=59), "SC1005", "Submit on NTULearn"),
        ("SC1003 Tutorial 8", Kind.ASSIGNMENT, sgt_now() + timedelta(days=1, hours=2), "SC1003", "Submit on NTULearn"),
    ]
    for title, kind, deadline, module, action in demo:
        _new_item(
            ExtractedItem(title=title, kind=kind, source=Source.PERSONAL, deadline=deadline,
                          details="(demo seed)", action_needed=action, org_or_module=module),
            owner_id=telegram_id,
            is_public=False,
        )


_seed()


# ---------------------------------------------------------------------------
# Fake versions of data/db.py
# ---------------------------------------------------------------------------
def save_user(user: User) -> User:
    """Insert or update a subscribed user."""
    is_new = user.telegram_id not in _users
    if user.joined_at is None:
        user.joined_at = sgt_now()
    _users[user.telegram_id] = user
    if is_new:
        _seed_personal_items(user.telegram_id)
    return user


def get_user(telegram_id: int) -> User | None:
    return _users.get(telegram_id)


def all_users() -> list[User]:
    """Only real (non-seeded) users, since those are the only ones we can message."""
    return [u for u in _users.values() if not _is_fake(u.telegram_id)]


def save_item(item: ExtractedItem, owner_id: int, is_public: bool = False) -> Item:
    return _new_item(item, owner_id, is_public)


def get_item(item_id: int) -> Item | None:
    return _items.get(item_id)


def items_for_user(telegram_id: int) -> list[Item]:
    """The user's private items + public items they accepted, soonest deadline first."""
    mine = [_items[i] for i, savers in _saves.items() if telegram_id in savers]
    far_future = datetime.max.replace(tzinfo=SGT)
    return sorted(mine, key=lambda it: it.deadline or far_future)


def public_items(cohort: Cohort | None = None) -> list[Item]:
    items = [it for it in _items.values() if it.is_public]
    if cohort is not None:
        items = [it for it in items if not it.cohort_tags or cohort in it.cohort_tags]
    return items


def _to_text(value: object) -> str:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, list):
        return ", ".join(getattr(v, "value", str(v)) for v in value)
    return str(getattr(value, "value", value))


def update_item(item_id: int, changes: dict[str, tuple[object, object]], changed_by: int) -> Item:
    item = _items[item_id]
    if item.owner_id != changed_by:
        raise PermissionError("Only the owner/publisher can update this item")
    for field_name, (old, new) in changes.items():
        if field_name == "deadline":
            new = _as_sgt(new)
        setattr(item, field_name, new)
        _change_log.append(ChangeLogEntry(
            id=_next_id["log"], item_id=item_id, field_name=field_name,
            old_value=_to_text(old), new_value=_to_text(new),
            changed_by=changed_by, changed_at=sgt_now(),
        ))
        _next_id["log"] += 1
    item.updated_at = sgt_now()
    return item


def change_log_for(item_id: int) -> list[ChangeLogEntry]:
    return [entry for entry in _change_log if entry.item_id == item_id]


def accept_public_item(telegram_id: int, item_id: int) -> Item:
    _saves.setdefault(item_id, set()).add(telegram_id)
    return _items[item_id]


_originals: dict[tuple[int, int], tuple[int, int]] = {}  # (telegram_id, item_id) -> (chat_id, message_id)


def set_original(telegram_id: int, item_id: int, chat_id: int | None, message_id: int | None) -> None:
    if message_id is None:
        _originals.pop((telegram_id, item_id), None)
    elif telegram_id in _saves.get(item_id, set()):
        _originals[(telegram_id, item_id)] = (chat_id, message_id)


def original_for(telegram_id: int, item_id: int) -> tuple[int, int] | None:
    return _originals.get((telegram_id, item_id))


def originals_for(telegram_id: int) -> dict[int, tuple[int, int]]:
    return {item_id: src for (uid, item_id), src in _originals.items() if uid == telegram_id}


def remove_from_list(telegram_id: int, item_id: int) -> bool:
    """Bot-only helper (not in the contract): take an item off one user's list.
    Private items owned by that user are deleted completely."""
    savers = _saves.get(item_id, set())
    removed = telegram_id in savers
    savers.discard(telegram_id)
    _originals.pop((telegram_id, item_id), None)
    item = _items.get(item_id)
    if item and not item.is_public and item.owner_id == telegram_id:
        _items.pop(item_id, None)
        _saves.pop(item_id, None)
    return removed


def publish_item(item_id: int, telegram_id: int) -> Item:
    item = _items[item_id]
    if item.owner_id != telegram_id:
        raise PermissionError("Only the person who saved this item can share it")
    if item.kind not in (Kind.OPPORTUNITY, Kind.EVENT) or item.source == Source.PERSONAL:
        raise ValueError("Only opportunities and events (not personal items) can be shared")
    item.is_public = True
    item.updated_at = sgt_now()
    _saves.setdefault(item_id, set()).discard(telegram_id)   # publisher accepts it like anyone else
    _originals.pop((telegram_id, item_id), None)
    return item


def unpublish_item(item_id: int, telegram_id: int) -> tuple[Item, dict[int, int]]:
    item = _items[item_id]
    if item.owner_id != telegram_id:
        raise PermissionError("Only the member who published this item can unpublish it")
    if not item.is_public:
        return item, {}
    copies = {}
    for saver in sorted(_saves.get(item_id, set()) - {telegram_id}):
        fields = {k: v for k, v in asdict(item).items() if k in ExtractedItem.__dataclass_fields__}
        copy = _new_item(ExtractedItem(**fields), saver, is_public=False)
        copy.quota = item.quota
        if (saver, item_id) in _originals:
            _originals[(saver, copy.id)] = _originals.pop((saver, item_id))
        _saves[item_id].discard(saver)
        copies[saver] = copy.id
    item.is_public = False
    item.updated_at = sgt_now()
    return item, copies


def set_quota(item_id: int, telegram_id: int, quota: int | None) -> Item:
    if quota is not None and (type(quota) is not int or quota < 1):
        raise ValueError("The quota must be a whole number of at least 1 (or none)")
    item = _items[item_id]
    if item.owner_id != telegram_id:
        raise PermissionError("Only the member who published this item can set its quota")
    item.quota = quota
    return item


def promote_cohorts(telegram_ids: list[int] | None = None) -> list[tuple[User, Cohort]]:
    nxt = {Cohort.Y1: Cohort.Y2, Cohort.Y2: Cohort.Y3, Cohort.Y3: Cohort.Y4}
    promoted = []
    for uid, user in sorted(_users.items()):
        if (telegram_ids is None or uid in telegram_ids) and user.cohort in nxt:
            old = user.cohort
            user.cohort = nxt[old]
            promoted.append((user, old))
    return promoted


def savers_of(item_id: int) -> list[int]:
    return sorted(_saves.get(item_id, set()))


def save_count(item_id: int, cohort: Cohort | None = None) -> int:
    savers = _saves.get(item_id, set())
    if cohort is None:
        return len(savers)
    return sum(1 for uid in savers if uid in _users and _users[uid].cohort == cohort)


def seniors_for(item_id: int) -> list[User]:
    """Seeded seniors linked to this item + any REAL user who opted in as a senior
    (so you can test pings live with a second Telegram account)."""
    linked = [_users[uid] for uid in _senior_links.get(item_id, set())]
    real_seniors = [u for u in all_users() if u.is_senior]
    return linked + [u for u in real_seniors if u not in linked]


def record_senior_ping(from_id: int, senior_id: int, item_id: int, question: str) -> None:
    _pings.append({"from": from_id, "senior": senior_id, "item": item_id, "question": question, "at": sgt_now()})


# Offline backup of the anonymous mailbox. This state intentionally resets
# with the other fakes when the process restarts; real mode uses SQLite.
_advice_threads: dict[int, dict] = {}
_advice_messages: dict[int, dict] = {}
_advice_routes: dict[tuple[int, int], int] = {}
_advice_epoch = secrets.randbits(52)  # Old offline-mode buttons must not target a new session.


def _fake_advice_thread(telegram_id: int, thread_id: int, require_open: bool = True) -> dict:
    thread = _advice_threads.get(thread_id)
    if thread is None:
        raise ValueError('That conversation no longer exists.')
    if telegram_id not in (thread['junior_id'], thread['senior_id']):
        raise PermissionError('This conversation is not available to you.')
    if require_open and thread['closed_at'] is not None:
        raise ValueError('This conversation is closed.')
    return dict(thread)


def _fake_advice_entry(message_id: int) -> dict:
    if message_id not in _advice_messages:
        raise ValueError('That message no longer exists.')
    message = dict(_advice_messages[message_id])
    thread = _advice_threads[message['thread_id']]
    message.update({key: thread[key] for key in ('item_title', 'junior_id', 'senior_id', 'closed_at')})
    return message


def _fake_advice_append(thread: dict, sender_id: int, body: str) -> dict:
    from data.db import _advice_text
    body = _advice_text(body)
    recipient_id = thread['senior_id'] if sender_id == thread['junior_id'] else thread['junior_id']
    message_id = _advice_epoch + len(_advice_messages) + 1
    _advice_messages[message_id] = dict(
        id=message_id, thread_id=thread['id'], sender_id=sender_id, recipient_id=recipient_id,
        body=body, created_at=sgt_now().isoformat(), delivered_at=None,
        telegram_message_id=None, receipt_message_id=None,
    )
    return _fake_advice_entry(message_id)


def open_advice_thread(junior_id: int, senior_id: int, item_id: int, question: str) -> dict:
    from data.db import _advice_text
    question = _advice_text(question)
    item = get_item(item_id)
    if junior_id not in _users or item is None:
        raise ValueError('Please subscribe and choose an available public item.')
    if not item.is_public:
        raise PermissionError('Advice is only available for public items.')
    senior = _users.get(senior_id)
    if (junior_id == senior_id or senior is None or not senior.is_senior
            or senior_id not in {user.telegram_id for user in seniors_for(item_id)}):
        raise ValueError('That senior is not currently accepting questions for this item.')
    thread_id = _advice_epoch + len(_advice_threads) + 1
    _advice_threads[thread_id] = dict(id=thread_id, item_id=item_id, item_title=item.title,
                                   junior_id=junior_id, senior_id=senior_id,
                                   created_at=sgt_now().isoformat(), closed_at=None)
    record_senior_ping(junior_id, senior_id, item_id, question)
    return _fake_advice_append(_advice_threads[thread_id], junior_id, question)


def advice_thread(telegram_id: int, thread_id: int) -> dict:
    return _fake_advice_thread(telegram_id, thread_id)


def reply_to_advice(telegram_id: int, thread_id: int, body: str) -> dict:
    thread = _fake_advice_thread(telegram_id, thread_id)
    if not _users[thread['senior_id']].is_senior:
        raise ValueError('This senior is no longer accepting questions.')
    return _fake_advice_append(thread, telegram_id, body)


def advice_message_for_retry(telegram_id: int, message_id: int) -> dict:
    entry = _fake_advice_entry(message_id)
    if entry['sender_id'] != telegram_id:
        raise PermissionError('Only the sender can retry this message.')
    _fake_advice_thread(telegram_id, entry['thread_id'])
    if not _users[entry['senior_id']].is_senior:
        raise ValueError('This senior is no longer accepting questions.')
    return entry


def mark_advice_delivery(message_id: int, recipient_id: int, telegram_message_id: int) -> None:
    entry = _advice_messages[message_id]
    if entry['recipient_id'] != recipient_id or entry['delivered_at'] is not None:
        raise ValueError('Message unavailable or already delivered.')
    entry.update(delivered_at=sgt_now().isoformat(), telegram_message_id=telegram_message_id)
    bind_advice_message(recipient_id, entry['thread_id'], telegram_message_id)


def mark_advice_receipt(message_id: int, sender_id: int, telegram_message_id: int) -> None:
    if _advice_messages[message_id]['sender_id'] == sender_id:
        _advice_messages[message_id]['receipt_message_id'] = telegram_message_id
        bind_advice_message(sender_id, _advice_messages[message_id]['thread_id'], telegram_message_id)


def bind_advice_message(telegram_id: int, thread_id: int, telegram_message_id: int) -> None:
    _fake_advice_thread(telegram_id, thread_id, require_open=False)
    key = (telegram_id, telegram_message_id)
    if key in _advice_routes and _advice_routes[key] != thread_id:
        raise ValueError('That message already belongs to another conversation.')
    _advice_routes[key] = thread_id


def advice_thread_for_message(telegram_id: int, telegram_message_id: int) -> int | None:
    if (telegram_id, telegram_message_id) in _advice_routes:
        return _advice_routes[(telegram_id, telegram_message_id)]
    for entry in reversed(list(_advice_messages.values())):
        if ((entry['recipient_id'] == telegram_id and entry['telegram_message_id'] == telegram_message_id)
                or (entry['sender_id'] == telegram_id and entry['receipt_message_id'] == telegram_message_id)):
            return entry['thread_id']
    return None


def close_advice_thread(telegram_id: int, thread_id: int) -> dict:
    thread = _fake_advice_thread(telegram_id, thread_id, require_open=False)
    thread['was_closed'] = thread['closed_at'] is not None
    _advice_threads[thread_id]['closed_at'] = sgt_now().isoformat()
    return thread


# ---------------------------------------------------------------------------
# Fake versions of data/planner.py
# ---------------------------------------------------------------------------
def check_clash(telegram_id: int, item: Item) -> list[Item]:
    """Other items on the user's list due within 1 day of this item."""
    if item.deadline is None:
        return []
    target = _as_sgt(item.deadline)
    return [
        other for other in items_for_user(telegram_id)
        if other.id != item.id and other.deadline
        and abs(_as_sgt(other.deadline) - target) <= timedelta(days=1)
    ]


def crunch_weeks(telegram_id: int, weeks_ahead: int = 6) -> list[CrunchWeek]:
    start = _next_monday(sgt_now()) - timedelta(days=7)  # this week's Monday
    weeks = []
    for w in range(weeks_ahead + 1):
        week_start = start + timedelta(days=7 * w)
        week_end = week_start + timedelta(days=7)
        due = [it for it in items_for_user(telegram_id)
               if it.deadline and week_start <= _as_sgt(it.deadline) < week_end]
        if len(due) < CRUNCH_THRESHOLD:
            continue
        n_work = sum(1 for it in due if it.kind in (Kind.ASSIGNMENT, Kind.EXAM))
        n_opps = len(due) - n_work
        first_opp = next((it for it in due if it.kind in (Kind.OPPORTUNITY, Kind.EVENT)), None)
        advice = f"{n_work} submissions/exams"
        if first_opp:
            advice += f" + {n_opps} opportunity/event deadline(s). Start '{first_opp.title}' this weekend."
        else:
            advice += " due. Start the biggest one this weekend."
        weeks.append(CrunchWeek(
            week_label=f"Week of {week_start.day} {week_start:%b}",
            week_start=week_start, items=due, advice=advice,
        ))
    return weeks


# ---------------------------------------------------------------------------
# Fake versions of data/digests.py (plain text, ready to send)
# ---------------------------------------------------------------------------
def _short_date(when: datetime) -> str:
    return f"{when:%a} {when.day} {when:%b}"


def daily_digest(telegram_id: int, now: datetime | None = None) -> str:
    current = _as_sgt(now) or sgt_now()
    cutoff = current + timedelta(days=DAILY_WINDOW_DAYS)
    due = [it for it in items_for_user(telegram_id)
           if it.deadline and current <= _as_sgt(it.deadline) <= cutoff]
    if not due:
        return f"☀️ Daily digest\nNothing due in the next {DAILY_WINDOW_DAYS} days. Enjoy!"
    lines = [f"☀️ Daily digest — due in the next {DAILY_WINDOW_DAYS} days:"]
    for it in due:
        lines.append(f"• [{it.source.value}] {it.title} — {_short_date(it.deadline)}")
    return "\n".join(lines)


def weekly_digest(telegram_id: int, now: datetime | None = None) -> str:
    user = _users.get(telegram_id)
    current = _as_sgt(now) or sgt_now()
    mine = [it for it in items_for_user(telegram_id) if it.deadline and _as_sgt(it.deadline) >= current]
    relevant_now = [it for it in mine if _as_sgt(it.deadline) <= current + timedelta(days=14)]
    # "Start preparing": public items for OLDER cohorts' stages the user will reach later.
    later = []
    if user:
        later_cohorts = [c for c in Cohort if c.value > user.cohort.value]
        later = [it for it in public_items() if any(c in it.cohort_tags for c in later_cohorts)]

    lines = ["📅 Weekly digest", "", "🔥 Relevant now (next 2 weeks):"]
    lines += [f"• [{it.source.value}] {it.title} — {_short_date(it.deadline)}" for it in relevant_now] or ["• Nothing yet"]
    lines += ["", "🌱 Start preparing:"]
    lines += [f"• {it.title} ({', '.join(c.value for c in it.cohort_tags)})" for it in later] or ["• Nothing yet"]
    for week in crunch_weeks(telegram_id):
        lines += ["", f"⚠️ Crunch: {week.week_label}: {week.advice}"]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Fallback AI (only used if ai/extract.py or ai/match.py still raise NotImplementedError)
# ---------------------------------------------------------------------------
def fake_extract(text: str | None = None, image_bytes: bytes | None = None) -> ExtractedItem:
    lowered = (text or "").lower()
    source = Source.PERSONAL
    for word, src in (("taisp", Source.TAISP), ("nhc", Source.NHC), ("hall", Source.NHC), ("ntu", Source.NTU)):
        if word in lowered:
            source = src
            break
    title = (text or "Photo").strip().splitlines()[0][:60] if text else "Photo item"
    return ExtractedItem(title=title, kind=Kind.EVENT, source=source,
                         details=(text or "")[:200], confidence=0.5)
