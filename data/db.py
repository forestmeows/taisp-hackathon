"""SQLite storage. Owner: Dev 2.

Functions are internal bot APIs, not public endpoints. In particular, get_item()
and change_log_for() have no caller ID: handlers must check visibility before
displaying their results. Public/cohort views should use public_items().

Unknown records required by a write raise ValueError; forbidden actions raise
PermissionError. Read lookups return None or an empty list/count when missing.
"""

import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterator

from dotenv import load_dotenv

from shared.contract import ChangeLogEntry, Cohort, ExtractedItem, Item, Kind, Source, User


ROOT = Path(__file__).resolve().parent.parent
SGT = timezone(timedelta(hours=8))
ITEM_FIELDS = (
    'title', 'kind', 'source', 'deadline', 'details', 'action_needed',
    'org_or_module', 'link', 'cohort_tags',
)


@contextmanager
def _connect() -> Iterator[sqlite3.Connection]:
    """Commit successful writes, roll back failures, and always close the file."""
    load_dotenv(ROOT / '.env')  # Existing environment variables take priority.
    path = Path(os.environ.get('DB_PATH') or 'bot.db').expanduser()
    if not path.is_absolute():
        path = ROOT / path
    connection = sqlite3.connect(path, timeout=10)
    try:
        connection.row_factory = sqlite3.Row
        connection.execute('PRAGMA foreign_keys = ON')
        connection.executescript((ROOT / 'data/schema.sql').read_text(encoding='utf-8'))
        _migrate(connection)
        with connection:
            yield connection
    finally:
        connection.close()


def _migrate(connection: sqlite3.Connection) -> None:
    """Upgrade a bot.db created before a column existed (CREATE TABLE IF NOT EXISTS
    never changes an existing table), so nobody has to re-seed and lose data."""
    columns = {row[1] for row in connection.execute('PRAGMA table_info(user_items)')}
    for name in ('source_chat_id', 'source_message_id'):
        if name not in columns:
            connection.execute(f'ALTER TABLE user_items ADD COLUMN {name} INTEGER')
    if 'quota' not in {row[1] for row in connection.execute('PRAGMA table_info(items)')}:
        connection.execute('ALTER TABLE items ADD COLUMN quota INTEGER CHECK (quota IS NULL OR quota >= 1)')


def _now() -> str:
    return datetime.now(SGT).isoformat()


def _date_text(value: datetime) -> str:
    """Treat a naive datetime as SGT; convert aware datetimes to SGT."""
    if not isinstance(value, datetime):
        raise ValueError('Dates must be datetime objects or None')
    if value.tzinfo is None:
        value = value.replace(tzinfo=SGT)
    return value.astimezone(SGT).isoformat()


def _field_value(name: str, value: object) -> str | None:
    """Validate an editable field and convert it into a SQLite value."""
    if name == 'deadline':
        return None if value is None else _date_text(value)
    if name == 'kind':
        return Kind(value).value
    if name == 'source':
        return Source(value).value
    if name == 'cohort_tags':
        if not isinstance(value, list):
            raise ValueError('cohort_tags must be a list of cohorts')
        tags = [Cohort(tag).value for tag in value]
        return json.dumps(list(dict.fromkeys(tags)))
    if name not in ITEM_FIELDS:
        raise ValueError(f'Cannot edit field: {name}')
    if not isinstance(value, str):
        raise ValueError(f'{name} must be text')
    if name == 'title' and not value.strip():
        raise ValueError('The title cannot be empty')
    return value


def _user(row: sqlite3.Row) -> User:
    return User(
        telegram_id=row['telegram_id'], name=row['name'], cohort=Cohort(row['cohort']),
        is_senior=bool(row['is_senior']), joined_at=datetime.fromisoformat(row['joined_at']),
    )


def _item(row: sqlite3.Row) -> Item:
    return Item(
        id=row['id'], title=row['title'], kind=Kind(row['kind']), source=Source(row['source']),
        deadline=datetime.fromisoformat(row['deadline']) if row['deadline'] else None,
        details=row['details'], action_needed=row['action_needed'],
        org_or_module=row['org_or_module'], link=row['link'],
        cohort_tags=[Cohort(tag) for tag in json.loads(row['cohort_tags'])],
        is_public=bool(row['is_public']), owner_id=row['owner_id'],
        created_at=datetime.fromisoformat(row['created_at']),
        updated_at=datetime.fromisoformat(row['updated_at']),
        quota=row['quota'],
    )


def _require_user(connection: sqlite3.Connection, telegram_id: int) -> None:
    if connection.execute('SELECT 1 FROM users WHERE telegram_id = ?', (telegram_id,)).fetchone() is None:
        raise ValueError('User must subscribe first')


def _require_item(connection: sqlite3.Connection, item_id: int) -> Item:
    row = connection.execute('SELECT * FROM items WHERE id = ?', (item_id,)).fetchone()
    if row is None:
        raise ValueError('Item does not exist')
    return _item(row)


def _check_public(kind: str, source: str, is_public: bool) -> None:
    if is_public and (kind == Kind.ASSIGNMENT.value or source == Source.PERSONAL.value):
        raise ValueError('Assignments and personal items must stay private')


def save_user(user: User) -> User:
    """Insert or update a subscribed user, preserving their original join date."""
    joined_at = _date_text(user.joined_at) if user.joined_at is not None else _now()
    with _connect() as connection:
        connection.execute(
            '''INSERT INTO users (telegram_id, name, cohort, is_senior, joined_at)
               VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(telegram_id) DO UPDATE SET
                   name = excluded.name, cohort = excluded.cohort,
                   is_senior = excluded.is_senior''',
            (user.telegram_id, user.name, Cohort(user.cohort).value, user.is_senior, joined_at),
        )
        return _user(connection.execute(
            'SELECT * FROM users WHERE telegram_id = ?', (user.telegram_id,),
        ).fetchone())


def get_user(telegram_id: int) -> User | None:
    """Get one user, or None if not subscribed."""
    with _connect() as connection:
        row = connection.execute('SELECT * FROM users WHERE telegram_id = ?', (telegram_id,)).fetchone()
        return _user(row) if row is not None else None


def all_users() -> list[User]:
    """Everyone subscribed (used to send digests)."""
    with _connect() as connection:
        return [_user(row) for row in connection.execute('SELECT * FROM users ORDER BY telegram_id')]


def save_item(item: ExtractedItem, owner_id: int, is_public: bool = False) -> Item:
    """Store a new item. The owner automatically 'saves' it too."""
    values = [_field_value(name, getattr(item, name)) for name in ITEM_FIELDS]
    _check_public(Kind(item.kind).value, Source(item.source).value, is_public)
    stamp = _now()
    with _connect() as connection:
        _require_user(connection, owner_id)
        cursor = connection.execute(
            '''INSERT INTO items
               (title, kind, source, deadline, details, action_needed, org_or_module,
                link, cohort_tags, is_public, owner_id, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
            (*values, is_public, owner_id, stamp, stamp),
        )
        item_id = cursor.lastrowid
        connection.execute('INSERT INTO user_items (telegram_id, item_id, saved_at) VALUES (?, ?, ?)',
                           (owner_id, item_id, stamp))
        return _require_item(connection, item_id)


def get_item(item_id: int) -> Item | None:
    """Get one item by id."""
    with _connect() as connection:
        row = connection.execute('SELECT * FROM items WHERE id = ?', (item_id,)).fetchone()
        return _item(row) if row is not None else None


def items_for_user(telegram_id: int) -> list[Item]:
    """Every item on this user's list (their private items + public items they accepted)."""
    with _connect() as connection:
        rows = connection.execute(
            '''SELECT i.* FROM items AS i
               JOIN user_items AS s ON s.item_id = i.id
               WHERE s.telegram_id = ? AND (i.is_public = 1 OR i.owner_id = ?)
               ORDER BY i.deadline IS NULL, i.deadline, i.id''',
            (telegram_id, telegram_id),
        )
        return [_item(row) for row in rows]


def public_items(cohort: Cohort | None = None) -> list[Item]:
    """The public repository, optionally filtered to one cohort's tags."""
    with _connect() as connection:
        items = [_item(row) for row in connection.execute(
            'SELECT * FROM items WHERE is_public = 1 ORDER BY deadline IS NULL, deadline, id',
        )]
    if cohort is not None:
        # Untagged public items are relevant to every cohort.
        cohort = Cohort(cohort)
        items = [item for item in items if not item.cohort_tags or cohort in item.cohort_tags]
    return items


def cohort_stages(cohort: Cohort) -> dict[int, str]:
    """Internal planning metadata for public items, keyed by item ID.

    This helper supplements the contract without changing its promised APIs.
    Private items are excluded even if an incorrect cohort link was inserted.
    """
    with _connect() as connection:
        rows = connection.execute(
            '''SELECT c.item_id, c.stage FROM cohort_events AS c
               JOIN items AS i ON i.id = c.item_id
               WHERE c.cohort = ? AND i.is_public = 1''',
            (Cohort(cohort).value,),
        )
        return {row['item_id']: row['stage'] for row in rows}


def update_item(item_id: int, changes: dict[str, tuple[object, object]], changed_by: int) -> Item:
    """Apply changes from a MatchResult, write one ChangeLogEntry per field,
    and return the updated item."""
    # A whitelist is essential here: SQL placeholders cannot substitute column names.
    if any(name not in ITEM_FIELDS for name in changes):
        raise ValueError('Only extracted item fields can be updated')
    with _connect() as connection:
        # Lock before reading, so concurrent updates cannot overwrite this check.
        connection.execute('BEGIN IMMEDIATE')
        _require_user(connection, changed_by)
        current = _require_item(connection, item_id)
        # Private items: only the owner. Public items: only the publisher (owner_id),
        # so nobody else can change important details everyone relies on.
        if current.owner_id != changed_by:
            raise PermissionError('Only the owner/publisher can update this item')

        updates = {}
        for name, (old_value, new_value) in changes.items():
            actual = _field_value(name, getattr(current, name))
            if _field_value(name, old_value) != actual:
                raise ValueError(f'{name} has changed since matching; match the item again')
            new_value = _field_value(name, new_value)
            if new_value != actual:
                updates[name] = (actual, new_value)

        if not updates:
            return current
        _check_public(
            updates.get('kind', (None, current.kind.value))[1],
            updates.get('source', (None, current.source.value))[1],
            current.is_public,
        )
        stamp = _now()
        for name, (old_value, new_value) in updates.items():
            connection.execute(f'UPDATE items SET {name} = ? WHERE id = ?', (new_value, item_id))
            connection.execute(
                '''INSERT INTO change_log
                   (item_id, field_name, old_value, new_value, changed_by, changed_at)
                   VALUES (?, ?, ?, ?, ?, ?)''',
                (item_id, name, 'null' if old_value is None else old_value,
                 'null' if new_value is None else new_value, changed_by, stamp),
            )
        connection.execute('UPDATE items SET updated_at = ? WHERE id = ?', (stamp, item_id))
        return _require_item(connection, item_id)


def change_log_for(item_id: int) -> list[ChangeLogEntry]:
    """History of changes for one item, oldest first."""
    with _connect() as connection:
        rows = connection.execute(
            'SELECT * FROM change_log WHERE item_id = ? ORDER BY changed_at, id', (item_id,),
        )
        return [ChangeLogEntry(
            id=row['id'], item_id=row['item_id'], field_name=row['field_name'],
            old_value=row['old_value'], new_value=row['new_value'],
            changed_by=row['changed_by'], changed_at=datetime.fromisoformat(row['changed_at']),
        ) for row in rows]


def accept_public_item(telegram_id: int, item_id: int) -> Item:
    """Add a public item to this user's own list."""
    with _connect() as connection:
        connection.execute('BEGIN IMMEDIATE')
        _require_user(connection, telegram_id)
        item = _require_item(connection, item_id)
        if not item.is_public:
            raise PermissionError('Only public items can be accepted')
        connection.execute(
            '''INSERT INTO user_items (telegram_id, item_id, saved_at) VALUES (?, ?, ?)
               ON CONFLICT(telegram_id, item_id) DO NOTHING''',
            (telegram_id, item_id, _now()),
        )
        return item


def set_original(telegram_id: int, item_id: int, chat_id: int | None, message_id: int | None) -> None:
    """Remember (or with None, forget) which Telegram message this user saved the item from.
    Only touches the user's own save, so it never affects anyone else's list."""
    with _connect() as connection:
        connection.execute(
            '''UPDATE user_items SET source_chat_id = ?, source_message_id = ?
               WHERE telegram_id = ? AND item_id = ?''',
            (chat_id, message_id, telegram_id, item_id),
        )


def original_for(telegram_id: int, item_id: int) -> tuple[int, int] | None:
    """(chat_id, message_id) of the user's original message for this item, or None."""
    with _connect() as connection:
        row = connection.execute(
            '''SELECT source_chat_id, source_message_id FROM user_items
               WHERE telegram_id = ? AND item_id = ? AND source_message_id IS NOT NULL''',
            (telegram_id, item_id),
        ).fetchone()
        return (row[0], row[1]) if row else None


def originals_for(telegram_id: int) -> dict[int, tuple[int, int]]:
    """{item_id: (chat_id, message_id)} for every item on the user's list that has one."""
    with _connect() as connection:
        return {row[0]: (row[1], row[2]) for row in connection.execute(
            '''SELECT item_id, source_chat_id, source_message_id FROM user_items
               WHERE telegram_id = ? AND source_message_id IS NOT NULL''',
            (telegram_id,),
        )}


SHAREABLE_KINDS = (Kind.OPPORTUNITY.value, Kind.EVENT.value)


def publish_item(item_id: int, telegram_id: int) -> Item:
    """Share a user's own private OPPORTUNITY/EVENT to the public repository (/browse).

    owner_id records the publisher. Publishing takes it OFF the publisher's own
    list (save count starts at 0): like everyone else, they ✅ Accept it in /browse
    if they want it on their /mylist. Assignments, exams and PERSONAL-source items
    can never be published.
    """
    with _connect() as connection:
        connection.execute('BEGIN IMMEDIATE')
        _require_user(connection, telegram_id)
        item = _require_item(connection, item_id)
        if item.owner_id != telegram_id:
            raise PermissionError('Only the person who saved this item can share it')
        if item.is_public:
            return item
        if item.kind.value not in SHAREABLE_KINDS or item.source == Source.PERSONAL:
            raise ValueError('Only opportunities and events (not personal items) can be shared')
        connection.execute('UPDATE items SET is_public = 1, updated_at = ? WHERE id = ?', (_now(), item_id))
        connection.execute('DELETE FROM user_items WHERE telegram_id = ? AND item_id = ?', (telegram_id, item_id))
        return _require_item(connection, item_id)


def unpublish_item(item_id: int, telegram_id: int) -> tuple[Item, dict[int, int]]:
    """Take the publisher's item out of /browse (is_public = 0). It stays on the
    publisher's own /mylist only if they had accepted it. Anyone else who had saved it gets their OWN private copy
    (same details, deadline, 📎 Original), because schema.sql never allows a private
    item on someone else's list. Returns (item, {other_saver_id: their_copy_id})."""
    with _connect() as connection:
        connection.execute('BEGIN IMMEDIATE')
        _require_user(connection, telegram_id)
        item = _require_item(connection, item_id)
        if item.owner_id != telegram_id:
            raise PermissionError('Only the member who published this item can unpublish it')
        if not item.is_public:
            return item, {}
        stamp = _now()
        copies = {}
        others = connection.execute(
            '''SELECT telegram_id, saved_at, source_chat_id, source_message_id FROM user_items
               WHERE item_id = ? AND telegram_id <> ?''', (item_id, telegram_id),
        ).fetchall()
        for row in others:
            cursor = connection.execute(
                '''INSERT INTO items
                   (title, kind, source, deadline, details, action_needed, org_or_module,
                    link, cohort_tags, quota, is_public, owner_id, created_at, updated_at)
                   SELECT title, kind, source, deadline, details, action_needed, org_or_module,
                          link, cohort_tags, quota, 0, ?, ?, ?
                   FROM items WHERE id = ?''',
                (row['telegram_id'], stamp, stamp, item_id),
            )
            connection.execute('DELETE FROM user_items WHERE telegram_id = ? AND item_id = ?',
                               (row['telegram_id'], item_id))
            connection.execute(
                '''INSERT INTO user_items (telegram_id, item_id, saved_at, source_chat_id, source_message_id)
                   VALUES (?, ?, ?, ?, ?)''',
                (row['telegram_id'], cursor.lastrowid, row['saved_at'],
                 row['source_chat_id'], row['source_message_id']),
            )
            copies[row['telegram_id']] = cursor.lastrowid
        connection.execute('UPDATE items SET is_public = 0, updated_at = ? WHERE id = ?', (stamp, item_id))
        return _require_item(connection, item_id), copies


def set_quota(item_id: int, telegram_id: int, quota: int | None) -> Item:
    """Publisher sets (or with None, clears) how many slots an opportunity has.
    Purely informational: saving is never blocked, /browse just shows a warning."""
    if quota is not None and (type(quota) is not int or quota < 1):
        raise ValueError('The quota must be a whole number of at least 1 (or none)')
    with _connect() as connection:
        connection.execute('BEGIN IMMEDIATE')
        _require_user(connection, telegram_id)
        item = _require_item(connection, item_id)
        if item.owner_id != telegram_id:
            raise PermissionError('Only the member who published this item can set its quota')
        if item.quota != quota:
            connection.execute(
                '''INSERT INTO change_log (item_id, field_name, old_value, new_value, changed_by, changed_at)
                   VALUES (?, 'quota', ?, ?, ?, ?)''',
                (item_id, 'null' if item.quota is None else str(item.quota),
                 'null' if quota is None else str(quota), telegram_id, _now()),
            )
            connection.execute('UPDATE items SET quota = ?, updated_at = ? WHERE id = ?', (quota, _now(), item_id))
        return _require_item(connection, item_id)


NEXT_COHORT = {'Y1': 'Y2', 'Y2': 'Y3', 'Y3': 'Y4'}   # Y4 is the final year and stays Y4


def promote_cohorts(telegram_ids: list[int] | None = None) -> list[tuple[User, Cohort]]:
    """New academic year: move users up one year (Y1→Y2→Y3→Y4; Y4 stays).
    None = everyone; or pass specific ids (used by /demo_new_year).
    Returns [(updated_user, old_cohort)] for each user who moved up."""
    with _connect() as connection:
        connection.execute('BEGIN IMMEDIATE')
        rows = connection.execute('SELECT * FROM users ORDER BY telegram_id').fetchall()
        if telegram_ids is not None:
            wanted = set(telegram_ids)
            rows = [row for row in rows if row['telegram_id'] in wanted]
        promoted = []
        for row in rows:
            new = NEXT_COHORT.get(row['cohort'])
            if new is None:
                continue
            connection.execute('UPDATE users SET cohort = ? WHERE telegram_id = ?', (new, row['telegram_id']))
            updated = connection.execute('SELECT * FROM users WHERE telegram_id = ?', (row['telegram_id'],)).fetchone()
            promoted.append((_user(updated), Cohort(row['cohort'])))
        return promoted


def savers_of(item_id: int) -> list[int]:
    """telegram_ids of everyone who saved/accepted this item (for update notifications)."""
    with _connect() as connection:
        return [row['telegram_id'] for row in connection.execute(
            'SELECT telegram_id FROM user_items WHERE item_id = ? ORDER BY telegram_id',
            (item_id,),
        )]


def save_count(item_id: int, cohort: Cohort | None = None) -> int:
    """Anonymised count of savers, optionally only within one cohort. Never names."""
    with _connect() as connection:
        sql = '''SELECT COUNT(*) FROM user_items AS s
                 JOIN users AS u ON u.telegram_id = s.telegram_id WHERE s.item_id = ?'''
        parameters = [item_id]
        if cohort is not None:
            sql += ' AND u.cohort = ?'
            parameters.append(Cohort(cohort).value)
        return connection.execute(sql, parameters).fetchone()[0]


def seniors_for(item_id: int) -> list[User]:
    """Seniors who opted in and have done/are linked to this event or opportunity."""
    with _connect() as connection:
        return [_user(row) for row in connection.execute(
            '''SELECT u.* FROM users AS u
               JOIN senior_links AS s ON s.senior_id = u.telegram_id
               JOIN items AS i ON i.id = s.item_id
               WHERE s.item_id = ? AND u.is_senior = 1 AND i.is_public = 1
               ORDER BY u.telegram_id''',
            (item_id,),
        )]


def record_senior_ping(from_id: int, senior_id: int, item_id: int, question: str) -> None:
    """Log an 'Ask a senior' ping."""
    if not isinstance(question, str) or not question.strip():
        raise ValueError('A senior ping needs a question')
    with _connect() as connection:
        connection.execute('BEGIN IMMEDIATE')
        _require_user(connection, from_id)
        item = _require_item(connection, item_id)
        if not item.is_public:
            raise PermissionError('Senior pings are only available for public items')
        senior = connection.execute(
            '''SELECT 1 FROM users AS u
               JOIN senior_links AS s ON s.senior_id = u.telegram_id
               WHERE u.telegram_id = ? AND u.is_senior = 1 AND s.item_id = ?''',
            (senior_id, item_id),
        ).fetchone()
        if senior is None:
            raise ValueError('Senior must be linked to this item and opted in')
        connection.execute(
            '''INSERT INTO senior_pings (from_id, senior_id, item_id, question, sent_at)
               VALUES (?, ?, ?, ?, ?)''',
            (from_id, senior_id, item_id, question.strip(), _now()),
        )


# Anonymous advice is an internal extension; existing shared APIs stay intact.
ADVICE_TEXT_LIMIT = 2500  # UTF-16 units, leaving space for the Telegram heading.


def _advice_text(body: str) -> str:
    if not isinstance(body, str) or not body.strip():
        raise ValueError('Please type a question or reply.')
    body = body.strip()
    if len(body.encode('utf-16-le')) // 2 > ADVICE_TEXT_LIMIT:
        raise ValueError(f'Please shorten your message to {ADVICE_TEXT_LIMIT} characters or fewer.')
    return body


def _advice_thread(connection, telegram_id, thread_id, require_open=True) -> dict:
    row = connection.execute('SELECT * FROM advice_threads WHERE id = ?', (thread_id,)).fetchone()
    if row is None:
        raise ValueError('That conversation no longer exists.')
    if telegram_id not in (row['junior_id'], row['senior_id']):
        raise PermissionError('This conversation is not available to you.')
    if require_open and row['closed_at'] is not None:
        raise ValueError('This conversation is closed.')
    return dict(row)


def _advice_message(connection, message_id) -> dict:
    row = connection.execute(
        '''SELECT m.*, t.item_title, t.junior_id, t.senior_id, t.closed_at
           FROM advice_messages AS m JOIN advice_threads AS t ON t.id = m.thread_id
           WHERE m.id = ?''', (message_id,),
    ).fetchone()
    if row is None:
        raise ValueError('That message no longer exists.')
    return dict(row)


def open_advice_thread(junior_id: int, senior_id: int, item_id: int, question: str) -> dict:
    """Create one private pair and queue the question before attempting delivery."""
    question = _advice_text(question)
    if junior_id == senior_id:
        raise ValueError('Please choose another senior.')
    with _connect() as connection:
        connection.execute('BEGIN IMMEDIATE')
        _require_user(connection, junior_id)
        item = _require_item(connection, item_id)
        if not item.is_public:
            raise PermissionError('Advice is only available for public items.')
        linked = connection.execute(
            '''SELECT 1 FROM senior_links AS s JOIN users AS u ON u.telegram_id = s.senior_id
               WHERE s.item_id = ? AND s.senior_id = ? AND u.is_senior = 1''',
            (item_id, senior_id),
        ).fetchone()
        if linked is None:
            raise ValueError('That senior is not currently accepting questions for this item.')
        stamp = _now()
        thread_id = connection.execute(
            '''INSERT INTO advice_threads (item_id, item_title, junior_id, senior_id, created_at)
               VALUES (?, ?, ?, ?, ?)''', (item_id, item.title, junior_id, senior_id, stamp),
        ).lastrowid
        message_id = connection.execute(
            '''INSERT INTO advice_messages (thread_id, sender_id, recipient_id, body, created_at)
               VALUES (?, ?, ?, ?, ?)''', (thread_id, junior_id, senior_id, question, stamp),
        ).lastrowid
        connection.execute(
            '''INSERT INTO senior_pings (from_id, senior_id, item_id, question, sent_at)
               VALUES (?, ?, ?, ?, ?)''', (junior_id, senior_id, item_id, question, stamp),
        )
        return _advice_message(connection, message_id)


def advice_thread(telegram_id: int, thread_id: int) -> dict:
    """Authorize a Reply button without exposing either participant to the other."""
    with _connect() as connection:
        return _advice_thread(connection, telegram_id, thread_id)


def reply_to_advice(telegram_id: int, thread_id: int, body: str) -> dict:
    body = _advice_text(body)
    with _connect() as connection:
        connection.execute('BEGIN IMMEDIATE')
        thread = _advice_thread(connection, telegram_id, thread_id)
        if not connection.execute(
            'SELECT is_senior FROM users WHERE telegram_id = ?', (thread['senior_id'],),
        ).fetchone()['is_senior']:
            raise ValueError('This senior is no longer accepting questions.')
        recipient = thread['senior_id'] if telegram_id == thread['junior_id'] else thread['junior_id']
        message_id = connection.execute(
            '''INSERT INTO advice_messages (thread_id, sender_id, recipient_id, body, created_at)
               VALUES (?, ?, ?, ?, ?)''', (thread_id, telegram_id, recipient, body, _now()),
        ).lastrowid
        return _advice_message(connection, message_id)


def advice_message_for_retry(telegram_id: int, message_id: int) -> dict:
    with _connect() as connection:
        entry = _advice_message(connection, message_id)
        if entry['sender_id'] != telegram_id:
            raise PermissionError('Only the sender can retry this message.')
        _advice_thread(connection, telegram_id, entry['thread_id'])
        senior = connection.execute('SELECT is_senior FROM users WHERE telegram_id = ?',
                                    (entry['senior_id'],)).fetchone()
        if not senior['is_senior']:
            raise ValueError('This senior is no longer accepting questions.')
        return entry


def mark_advice_delivery(message_id: int, recipient_id: int, telegram_message_id: int) -> None:
    with _connect() as connection:
        count = connection.execute(
            '''UPDATE advice_messages SET delivered_at = ?, telegram_message_id = ?
               WHERE id = ? AND recipient_id = ? AND delivered_at IS NULL''',
            (_now(), telegram_message_id, message_id, recipient_id),
        ).rowcount
        if not count:
            raise ValueError('Message unavailable or already delivered.')
        entry = _advice_message(connection, message_id)
        _bind_advice_message(connection, recipient_id, entry['thread_id'], telegram_message_id)


def mark_advice_receipt(message_id: int, sender_id: int, telegram_message_id: int) -> None:
    with _connect() as connection:
        count = connection.execute(
            'UPDATE advice_messages SET receipt_message_id = ? WHERE id = ? AND sender_id = ?',
            (telegram_message_id, message_id, sender_id),
        ).rowcount
        if count:
            entry = _advice_message(connection, message_id)
            _bind_advice_message(connection, sender_id, entry['thread_id'], telegram_message_id)


def _bind_advice_message(connection, telegram_id, thread_id, telegram_message_id) -> None:
    _advice_thread(connection, telegram_id, thread_id, require_open=False)
    connection.execute(
        '''INSERT INTO advice_routes (telegram_id, telegram_message_id, thread_id)
           VALUES (?, ?, ?) ON CONFLICT(telegram_id, telegram_message_id) DO NOTHING''',
        (telegram_id, telegram_message_id, thread_id),
    )
    row = connection.execute(
        'SELECT thread_id FROM advice_routes WHERE telegram_id = ? AND telegram_message_id = ?',
        (telegram_id, telegram_message_id),
    ).fetchone()
    if row['thread_id'] != thread_id:
        raise ValueError('That message already belongs to another conversation.')


def bind_advice_message(telegram_id: int, thread_id: int, telegram_message_id: int) -> None:
    with _connect() as connection:
        _bind_advice_message(connection, telegram_id, thread_id, telegram_message_id)


def advice_thread_for_message(telegram_id: int, telegram_message_id: int) -> int | None:
    """Route Telegram's native Reply using that user's own private-chat message ID."""
    with _connect() as connection:
        route = connection.execute(
            'SELECT thread_id FROM advice_routes WHERE telegram_id = ? AND telegram_message_id = ?',
            (telegram_id, telegram_message_id),
        ).fetchone()
        if route is not None:
            return route['thread_id']
        row = connection.execute(
            '''SELECT thread_id FROM advice_messages
               WHERE (recipient_id = ? AND telegram_message_id = ?)
                  OR (sender_id = ? AND receipt_message_id = ?)
               ORDER BY id DESC LIMIT 1''',
            (telegram_id, telegram_message_id, telegram_id, telegram_message_id),
        ).fetchone()
        return row['thread_id'] if row is not None else None


def close_advice_thread(telegram_id: int, thread_id: int) -> dict:
    with _connect() as connection:
        connection.execute('BEGIN IMMEDIATE')
        thread = _advice_thread(connection, telegram_id, thread_id, require_open=False)
        thread['was_closed'] = thread['closed_at'] is not None
        if not thread['was_closed']:
            connection.execute('UPDATE advice_threads SET closed_at = ? WHERE id = ?', (_now(), thread_id))
        return thread
