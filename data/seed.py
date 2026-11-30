"""User-supplied examples with shifted demo dates. Owner: Dev 2.

Run explicitly with: python -m data.seed
This replaces ALL records in DB_PATH (default: bot.db); stop the bot first.
Importing this module does not open or change a database.
Dates are relative to the current SGT date, not real opportunity deadlines.
Original screenshots/PDFs are not changed or needed to run this seed.
Accounts and the Berkeley/masterclass/ACI examples remain fictional.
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
    """Adapt uploaded examples while retaining three fictional cohort scenarios."""
    next_monday = today + timedelta(days=7 - today.weekday())
    # key, title, audience, demo deadline, organisation, action, provenance.
    # Missing original deadlines are deliberately assigned DEMO dates, not inferred.
    opportunities = [
        ('berkeley', 'Y3 Berkeley exchange', [Cohort.Y3],
         (today + timedelta(days=365)).replace(hour=23, minute=59),
         'TAISP', 'Draft the exchange essay',
         'Fictional cohort example one year ahead; excluded from the one-month digest.'),
        ('internship', 'MPA Global Internship Award', [],
         (next_monday + timedelta(days=2)).replace(hour=23, minute=59),
         'Maritime and Port Authority of Singapore',
         'Check eligibility (bonded scholarship holders excluded) before applying',
         'NTU Internship Opportunity.pdf: programme May-Oct 2027, 12 weeks. '
         'Source eligibility: Singapore citizen/PR and a full-time student at the listed '
         'local universities; bonded scholarship holders are not eligible. '
         'An application deadline was not confirmed; the displayed deadline is demo-only.'),
        ('marine_hackathon', 'Marine Spatial Hackathon', [],
         (today + timedelta(days=12)).replace(hour=23, minute=59),
         'Maritime and Port Authority of Singapore', 'Prepare the hackathon submission',
         'NTU Internship Opportunity.pdf: original submission date 28 Feb 2027; '
         'no exact cutoff time confirmed. Demo date/time assigned.'),
        ('geospatial', 'ASEAN Geospatial Challenge', [],
         (today + timedelta(days=20)).replace(hour=23, minute=59),
         'Singapore Land Authority', 'Form a team and register',
         'NTU Internship Opportunity.pdf: original registration deadline 8 Jan 2027, '
         '23:59 SGT. Registration date shifted for the demo.'),
        ('flying_machine', 'Singapore Amazing Flying Machine Competition', [],
         (today + timedelta(days=45)).replace(hour=17),
         'Singapore Amazing Flying Machine Competition', 'Register for early-bird pricing',
         'NTU Internship Opportunity.pdf: original early-bird cutoff 15 Jan 2027, '
         '17:00. This is a pricing cutoff, not a confirmed final registration deadline.'),
    ]
    item_ids = {}
    for key, title, cohorts, deadline, organisation, action, details in opportunities:
        item_ids[key] = _add_item(connection, ExtractedItem(
            title=f'[DEMO] {title}', kind=Kind.OPPORTUNITY,
            source=Source.TAISP if key == 'berkeley' else Source.NTU,
            deadline=deadline, details='SHIFTED DEMO DATE. ' + details,
            action_needed=action, org_or_module=organisation,
            cohort_tags=cohorts,
        ), PUBLISHER_ID, stamp)

    events = [
        ('masterclass', 'Y2S1 AI masterclass', Source.TAISP, [Cohort.Y2],
         (today + timedelta(days=2)).replace(hour=18), 'Register for the masterclass',
         'Fictional cohort example. The demo deadline is for registration.'),
        ('aci_trip', 'ACI learning trip', Source.TAISP, [Cohort.Y2, Cohort.Y3],
         (today + timedelta(days=14)).replace(hour=18), 'Submit the interest form',
         'Fictional cohort example. The demo deadline is for registration.'),
        ('nhc_workshop', 'NHC PDP Workshop A - Systems Thinking', Source.NHC, [],
         (next_monday + timedelta(days=1)).replace(hour=18, minute=30),
         'Attend the workshop; complete the self-assessment beforehand',
         'NHC Workshop Briefing.png + NHC Workshop Reminder.png describe the same '
         'Workshop A session on 10 Sep 2026, 18:30-21:30, Career Sandbox Room ABS-04-019. '
         'Only the date is shifted; the event reminder is not a registration cutoff.'),
        ('networking', 'NHC PDP Networking Evening', Source.NHC, [],
         (next_monday + timedelta(days=3)).replace(hour=18, minute=30),
         'Attend networking; registration opens at 18:00',
         'Event Time Update.png: time changed from 17:30-19:30 to 18:30-20:30. '
         'Original subject/body disagree on 8 vs 9 Oct 2026; the demo uses a synthetic date. '
         'The stored date/time is an event reminder, not an application deadline.'),
        ('resume_class', 'CCDS Year 1 Resume Fitness Class', Source.NTU, [Cohort.Y1],
         (today + timedelta(days=5)).replace(hour=15), 'Attend the Zoom resume class',
         'NTU Opportunity (Career).png: original session 11 Sep 2026, 15:00-16:00, '
         'for CCDS Year 1 students. No signup cutoff confirmed; demo event date shifted.'),
        ('career_festival', 'AI Futures Singapore Career and Workforce Festival', Source.NTU, [],
         (today + timedelta(days=9)).replace(hour=10), 'Review the programme and register',
         'NTU Opportunity.png: original event 26-27 Sep 2026 at Singapore Science Park. '
         'Event date and 10:00 reminder time are demo-only; signup cutoff is unconfirmed.'),
        ('bytedance', 'ByteDance Open House', Source.TAISP, [],
         (today + timedelta(days=7)).replace(hour=13), 'Check the invitation and register',
         'TAISP Tiktok Open House Opportunity.png: original event 23 Aug 2026, '
         '13:00-15:00. Screenshot cuts off later signup instructions; no cutoff inferred. '
         'The demo date is an event reminder.'),
    ]
    for key, title, source, cohorts, deadline, action, details in events:
        item_ids[key] = _add_item(connection, ExtractedItem(
            title=f'[DEMO] {title}', kind=Kind.EVENT, source=source,
            deadline=deadline, details='SHIFTED DEMO DATE. ' + details,
            action_needed=action, org_or_module=source.value, cohort_tags=cohorts,
        ), PUBLISHER_ID, stamp)
    # The update screenshot supplies both times. Keep one item and one history
    # entry, rather than inventing a second networking event or altering uploads.
    networking_time = next(event[4] for event in events if event[0] == 'networking')
    connection.execute(
        '''INSERT INTO change_log
           (item_id, field_name, old_value, new_value, changed_by, changed_at)
           VALUES (?, ?, ?, ?, ?, ?)''',
        (item_ids['networking'], 'deadline', networking_time.replace(hour=17).isoformat(),
         networking_time.isoformat(), PUBLISHER_ID, stamp),
    )
    return item_ids


def _add_private_items(connection: sqlite3.Connection, today: datetime, stamp: str) -> None:
    next_monday = today + timedelta(days=7 - today.weekday())
    # One uploaded assignment plus two fictional tasks and the saved internship
    # application create a four-deadline crunch week, on every seed weekday.
    coursework = [
        ('Blog draft and peer review', '', 0,
         'Personal Assignment Deadline.png: finish a blog draft, obtain peer feedback, '
         'address it and upload the complete document. This draft is NOT GRADED. '
         'Original says 4 September Sunday, 23:59; year and module are unconfirmed.'),
        ('SC1005 practice problem set', 'SC1005', 1, 'Fictional coursework for the crunch-week demo.'),
        ('SC2001 practice project submission', 'SC2001', 2, 'Fictional coursework for the crunch-week demo.'),
    ]
    for title, module, days, details in coursework:
        _add_item(connection, ExtractedItem(
            title=f'[DEMO] {title}', kind=Kind.ASSIGNMENT, source=Source.PERSONAL,
            deadline=(next_monday + timedelta(days=days)).replace(hour=23, minute=59),
            details='SHIFTED DEMO DATE. ' + details,
            action_needed=('Submit on NTULearn' if module
                           else 'Upload the full draft including peer feedback'), org_or_module=module,
        ), DEMO_USER_ID, stamp, is_public=False)
    _add_item(connection, ExtractedItem(
        title='[DEMO] Quiz 3', kind=Kind.EXAM, source=Source.PERSONAL,
        deadline=(today + timedelta(days=1)).replace(hour=17, minute=30),
        details='SHIFTED DEMO DATE. Personal Exam Reminder.png says this afternoon, '
                '17:30-19:20 SGT, lasting 110 minutes. Calendar date and module '
                'are unconfirmed in the source; only the demo date is assigned.',
        action_needed='Revise the notes and arrive before 17:30',
    ), DEMO_USER_ID, stamp, is_public=False)


def seed() -> None:
    """Replace DB_PATH with adapted demo examples, in one transaction."""
    now = datetime.now(db.SGT)
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    stamp = now.isoformat()
    with db._connect() as connection:
        connection.execute('BEGIN IMMEDIATE')
        # Delete children before parents, respecting foreign keys. Keep the schema.
        for table in ('advice_routes', 'advice_messages', 'advice_threads', 'senior_pings', 'senior_links', 'cohort_events', 'change_log',
                      'user_items', 'items', 'users'):
            connection.execute(f'DELETE FROM {table}')

        _add_users(connection, stamp)
        items = _add_public_items(connection, today, stamp)
        _add_private_items(connection, today, stamp)

        connection.executemany(
            'INSERT INTO cohort_events (item_id, cohort, stage) VALUES (?, ?, ?)',
            [
                # The one-year-away exchange remains saved, but is outside the digest window.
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
                     for key in ('masterclass', 'internship', 'nhc_workshop', 'networking'))
        connection.executemany(
            'INSERT INTO user_items (telegram_id, item_id, saved_at) VALUES (?, ?, ?)', saves,
        )
    print('Demo seed complete: 12 users, 12 public items and 4 private items.')
    print(f'Demo scholar ID: {DEMO_USER_ID}. Accounts are fictional; example dates are demo-only.')


if __name__ == "__main__":
    seed()
