"""Fictional demo data. Owner: Dev 2.

Run explicitly with: python -m data.seed
This replaces ALL records in DB_PATH (default: bot.db); stop the bot first.
Importing this module does not open or change a database.
Dates are relative to the current SGT date, not real opportunity deadlines.
"""

import sqlite3
from datetime import datetime, timedelta

from data import db
from shared.contract import Cohort, ExtractedItem, Kind, Source


# Synthetic Telegram IDs for local testing. Use real, opted-in demo accounts
# when the team connects the bot; these records do not create Telegram users.
DEMO_USER_ID = 900000001
PUBLISHER_ID = 900000002
EXCHANGE_SENIOR_ID = 900000003
INTERNSHIP_SENIOR_ID = 900000004
COHORT_PEER_IDS = tuple(range(900000010, 900000018))


def _add_users(connection: sqlite3.Connection, stamp: str) -> None:
    users = [
        (DEMO_USER_ID, 'Demo Scholar', Cohort.Y2.value, 0, stamp),
        (PUBLISHER_ID, 'Demo Community Publisher', Cohort.Y4.value, 0, stamp),
        (EXCHANGE_SENIOR_ID, 'Demo Exchange Senior', Cohort.Y4.value, 1, stamp),
        (INTERNSHIP_SENIOR_ID, 'Demo Internship Senior', Cohort.Y4.value, 1, stamp),
    ]
    for number, telegram_id in enumerate(COHORT_PEER_IDS, start=1):
        users.append((telegram_id, f'Demo Y2 Scholar {number}', Cohort.Y2.value, 0, stamp))
    connection.executemany(
        'INSERT INTO users (telegram_id, name, cohort, is_senior, joined_at) VALUES (?, ?, ?, ?, ?)',
        users,
    )


def _add_item(
    connection: sqlite3.Connection,
    item: ExtractedItem,
    owner_id: int,
    stamp: str,
    is_public: bool = True,
) -> int:
    """Use db.py's conversion rules while keeping the whole seed atomic.

    Calling save_item() here would open a separate connection and transaction.
    The seed uses one connection so even a late failure undoes the reset.
    """
    values = [db._field_value(name, getattr(item, name)) for name in db.ITEM_FIELDS]
    db._check_public(item.kind.value, item.source.value, is_public)
    cursor = connection.execute(
        '''INSERT INTO items
           (title, kind, source, deadline, details, action_needed, org_or_module,
            link, cohort_tags, is_public, owner_id, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
        (*values, is_public, owner_id, stamp, stamp),
    )
    item_id = cursor.lastrowid
    connection.execute(
        'INSERT INTO user_items (telegram_id, item_id, saved_at) VALUES (?, ?, ?)',
        (owner_id, item_id, stamp),
    )
    return item_id


def _add_public_items(
    connection: sqlite3.Connection, today: datetime, stamp: str,
) -> dict[str, int]:
    """Ten opportunities plus two events, keyed by stable names for linking."""
    next_monday = today + timedelta(days=7 - today.weekday())
    # key, title, source, audience, due date, organisation, next action
    opportunities = [
        ('berkeley', 'Y3 Berkeley exchange', Source.TAISP, [Cohort.Y3],
         next_monday + timedelta(days=2), 'TAISP', 'Draft the exchange essay'),
        ('internship', 'AI internship application', Source.NTU, [Cohort.Y2, Cohort.Y3],
         today + timedelta(days=10), 'Demo AI Lab', 'Prepare a CV and apply'),
        ('research', 'Undergraduate AI research', Source.NTU, [Cohort.Y1, Cohort.Y2],
         today + timedelta(days=14), 'Demo Research Lab', 'Prepare a research interest statement'),
        ('hackathon', 'Student AI hackathon', Source.NTU, [],
         today + timedelta(days=5), 'Demo Computing Club', 'Form a team'),
        ('scholarship', 'AI leadership scholarship', Source.TAISP, [Cohort.Y2, Cohort.Y3],
         today + timedelta(days=21), 'Demo Scholarship Office', 'Draft a personal statement'),
        ('mentorship', 'AI career mentorship', Source.TAISP, [],
         today + timedelta(days=2), 'Demo Alumni Network', 'Submit a mentoring interest form'),
        ('hall_grant', 'NHC community project grant', Source.NHC, [],
         today + timedelta(days=7), 'Demo NHC Committee', 'Write a project proposal'),
        ('conference', 'Student conference travel grant', Source.NTU, [Cohort.Y3, Cohort.Y4],
         today + timedelta(days=28), 'Demo Conference Office', 'Prepare a travel budget'),
        ('startup', 'Student startup challenge', Source.NTU, [],
         today + timedelta(days=18), 'Demo Enterprise Club', 'Draft a pitch'),
        ('summer_school', 'AI summer school', Source.TAISP, [Cohort.Y1, Cohort.Y2],
         today + timedelta(days=35), 'Demo Summer School', 'Prepare a statement of interest'),
    ]
    item_ids = {}
    for key, title, source, cohorts, due_date, organisation, action in opportunities:
        item_ids[key] = _add_item(connection, ExtractedItem(
            title=f'[DEMO] {title}', kind=Kind.OPPORTUNITY, source=source,
            deadline=due_date.replace(hour=23, minute=59),
            details='Fictional opportunity for the demo; dates and requirements are examples.',
            action_needed=action, org_or_module=organisation,
            link=f'https://example.com/demo/{key}', cohort_tags=cohorts,
        ), PUBLISHER_ID, stamp)

    events = [
        ('masterclass', 'Y2S1 AI masterclass', [Cohort.Y2], 2, 'Register for the masterclass'),
        ('aci_trip', 'ACI learning trip', [Cohort.Y2, Cohort.Y3], 14, 'Submit the interest form'),
    ]
    for key, title, cohorts, days, action in events:
        item_ids[key] = _add_item(connection, ExtractedItem(
            title=f'[DEMO] {title}', kind=Kind.EVENT, source=Source.TAISP,
            deadline=(today + timedelta(days=days)).replace(hour=18),
            details='Fictional event. The deadline is for registration, not the event itself.',
            action_needed=action, org_or_module='TAISP',
            link=f'https://example.com/demo/{key}', cohort_tags=cohorts,
        ), PUBLISHER_ID, stamp)
    return item_ids


def _add_private_items(connection: sqlite3.Connection, today: datetime, stamp: str) -> None:
    next_monday = today + timedelta(days=7 - today.weekday())
    # Three submissions and the saved exchange essay share next week's Monday-Wednesday.
    coursework = [
        ('SC1003 lab report', 'SC1003', 0),
        ('SC1005 problem set', 'SC1005', 1),
        ('SC2001 project submission', 'SC2001', 2),
    ]
    for title, module, days in coursework:
        _add_item(connection, ExtractedItem(
            title=f'[DEMO] {title}', kind=Kind.ASSIGNMENT, source=Source.PERSONAL,
            deadline=(next_monday + timedelta(days=days)).replace(hour=23, minute=59),
            details='Fictional private coursework for the demo scholar.',
            action_needed='Submit on NTULearn', org_or_module=module,
        ), DEMO_USER_ID, stamp, is_public=False)
    _add_item(connection, ExtractedItem(
        title='[DEMO] SC1003 quiz', kind=Kind.EXAM, source=Source.PERSONAL,
        deadline=(today + timedelta(days=1)).replace(hour=10),
        details='Fictional private quiz to demonstrate an upcoming reminder.',
        action_needed='Revise the lecture notes', org_or_module='SC1003',
    ), DEMO_USER_ID, stamp, is_public=False)


def seed() -> None:
    """Replace DB_PATH's records with fictional demo data, in one transaction."""
    now = datetime.now(db.SGT)
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    stamp = now.isoformat()
    with db._connect() as connection:
        connection.execute('BEGIN IMMEDIATE')
        # Delete children before parents, respecting foreign keys. Keep the schema.
        for table in ('senior_pings', 'senior_links', 'cohort_events', 'change_log',
                      'user_items', 'items', 'users'):
            connection.execute(f'DELETE FROM {table}')

        _add_users(connection, stamp)
        items = _add_public_items(connection, today, stamp)
        _add_private_items(connection, today, stamp)

        connection.executemany(
            'INSERT INTO cohort_events (item_id, cohort, stage) VALUES (?, ?, ?)',
            [
                # Audience tags describe who applies; Y2 can prepare for a Y3 exchange.
                (items['berkeley'], Cohort.Y2.value, 'Start preparing'),
                (items['berkeley'], Cohort.Y3.value, 'Relevant now'),
                (items['masterclass'], Cohort.Y2.value, 'Relevant now'),
                (items['aci_trip'], Cohort.Y1.value, 'Start preparing'),
                (items['aci_trip'], Cohort.Y2.value, 'Relevant now'),
                (items['aci_trip'], Cohort.Y3.value, 'Relevant now'),
            ],
        )
        connection.executemany(
            'INSERT INTO senior_links (senior_id, item_id) VALUES (?, ?)',
            [(EXCHANGE_SENIOR_ID, items['berkeley']),
             (INTERNSHIP_SENIOR_ID, items['internship'])],
        )
        # Nine Y2 savers (the demo scholar plus eight peers) for the count display.
        saves = [(user_id, items['berkeley'], stamp)
                 for user_id in (DEMO_USER_ID, *COHORT_PEER_IDS)]
        saves.extend((DEMO_USER_ID, items[key], stamp)
                     for key in ('masterclass', 'mentorship'))
        connection.executemany(
            'INSERT INTO user_items (telegram_id, item_id, saved_at) VALUES (?, ?, ?)', saves,
        )
    print('Demo seed complete: 12 users, 12 public items and 4 private items.')
    print(f'Demo scholar ID: {DEMO_USER_ID}. All accounts and opportunities are fictional.')


if __name__ == "__main__":
    seed()
