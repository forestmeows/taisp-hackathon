"""Repeatable data checks without Telegram or Gemini. Owner: Dev 2.

Run from the repo root: python -m scripts.try_data
Uses a disposable database, regardless of DB_PATH in the shell or .env.
Storage, planner and digest failures exit with a nonzero status. No messages
are sent: the final previews are plain text printed to your terminal.
"""

import inspect
import io
import os
import sqlite3
import sys
import unittest
from contextlib import redirect_stdout
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from data import db, digests, planner
from data import seed as seed_module
from shared import contract
from shared.contract import Cohort, ExtractedItem, Kind, Source, User


FIXED_NOW = datetime(2026, 11, 29, 12, tzinfo=db.SGT)
TABLES = ('users', 'items', 'user_items', 'change_log',
          'cohort_events', 'senior_links', 'senior_pings', 'advice_threads', 'advice_messages', 'advice_routes')


def _seed_quietly() -> None:
    with redirect_stdout(io.StringIO()):
        seed_module.seed()


def _snapshot() -> dict[str, list[tuple]]:
    """Capture all records to check whether a failed write changed anything."""
    with db._connect() as connection:
        return {table: [tuple(row) for row in connection.execute(
            f'SELECT * FROM {table} ORDER BY rowid',
        )] for table in TABLES}


def _drop_test_trigger(name: str) -> None:
    # Names come only from the fixed strings in our tests.
    with db._connect() as connection:
        connection.execute(f'DROP TRIGGER IF EXISTS {name}')


class DatabaseChecks(unittest.TestCase):
    """Each test owns a temporary database, including when run via unittest."""

    def setUp(self) -> None:
        folder = self.enterContext(TemporaryDirectory(prefix='taisp-db-test-'))
        self.enterContext(patch.dict(os.environ, {'DB_PATH': str(Path(folder) / 'test.db')}))
        # Freeze the seed clock so snapshots and weekday checks are repeatable.
        self.clock = self.enterContext(patch.object(seed_module, 'datetime'))
        self.clock.now.return_value = FIXED_NOW
        _seed_quietly()
        self.user_id = seed_module.DEMO_USER_ID
        self.peer_id = seed_module.COHORT_PEER_IDS[0]
        self.exchange = next(item for item in db.public_items() if 'Berkeley' in item.title)
        self.private = next(item for item in db.items_for_user(self.user_id) if not item.is_public)

    def test_contract_and_missing_records(self) -> None:
        """Public signatures stay compatible; missing lookups return empty results."""
        for name in ('save_user', 'get_user', 'all_users', 'save_item', 'get_item',
                     'items_for_user', 'public_items', 'update_item', 'change_log_for',
                     'accept_public_item', 'savers_of', 'save_count', 'seniors_for',
                     'record_senior_ping', 'set_original', 'original_for', 'originals_for',
                     'publish_item', 'unpublish_item', 'set_quota', 'promote_cohorts'):
            with self.subTest(function=name):
                self.assertEqual(inspect.signature(getattr(db, name), eval_str=True),
                                 inspect.signature(getattr(contract, name), eval_str=True))
        self.assertIsNone(db.get_user(-1))
        self.assertIsNone(db.get_item(-1))
        self.assertEqual(db.items_for_user(-1), [])
        self.assertEqual(db.change_log_for(-1), [])
        self.assertEqual(db.savers_of(-1), [])
        self.assertEqual(db.seniors_for(-1), [])
        self.assertEqual(db.save_count(-1), 0)

    def test_user_profile_preserves_join_date(self) -> None:
        """Updating a subscriber keeps their ID and original join date."""
        original = db.get_user(self.user_id)
        saved = db.save_user(User(self.user_id, "Demo O'Neil", Cohort.Y3, True))
        self.assertEqual(saved.joined_at, original.joined_at)
        self.assertEqual(db.get_user(self.user_id), saved)
        self.assertEqual(saved.cohort, Cohort.Y3)
        self.assertTrue(saved.is_senior)
        self.assertEqual(len(db.all_users()), 12)

    def test_item_round_trip_dates_and_owner_save(self) -> None:
        """Items retain their fields, use SGT and put undated entries last."""
        db.save_user(User(42, 'Round-trip tester', Cohort.Y1))
        extracted = ExtractedItem(
            "Research '26", Kind.OPPORTUNITY, Source.NTU,
            deadline=datetime(2026, 12, 5, 15, 59, tzinfo=timezone.utc),
            details='A research project', action_needed='Apply', org_or_module='Demo Lab',
            link='https://example.com/research', cohort_tags=[Cohort.Y1, Cohort.Y2],
        )
        saved = db.save_item(extracted, 42)
        self.assertEqual(db.get_item(saved.id), saved)
        self.assertEqual(saved.deadline, datetime(2026, 12, 5, 23, 59, tzinfo=db.SGT))
        for field in ('title', 'kind', 'source', 'details', 'action_needed',
                      'org_or_module', 'link', 'cohort_tags'):
            self.assertEqual(getattr(saved, field), getattr(extracted, field))
        self.assertEqual(db.savers_of(saved.id), [42])
        self.assertEqual(saved.created_at.utcoffset(), timedelta(hours=8))
        undated = db.save_item(replace(extracted, title='Undated', deadline=None), 42)
        earlier = db.save_item(replace(extracted, title='Earlier', deadline=datetime(2026, 12, 4)), 42)
        self.assertEqual([item.id for item in db.items_for_user(42)], [earlier.id, saved.id, undated.id])

    def test_privacy_and_invalid_writes(self) -> None:
        """Private coursework cannot appear on another list or become public."""
        private_ids = {item.id for item in db.items_for_user(self.user_id) if not item.is_public}
        self.assertEqual(len(private_ids), 4)
        for user in db.all_users():
            if user.telegram_id != self.user_id:
                self.assertTrue(private_ids.isdisjoint(item.id for item in db.items_for_user(user.telegram_id)))
        for cohort in (None, *Cohort):
            self.assertTrue(private_ids.isdisjoint(item.id for item in db.public_items(cohort)))
        with self.assertRaises(PermissionError):
            db.accept_public_item(self.peer_id, self.private.id)
        with self.assertRaises(PermissionError):
            db.update_item(self.private.id, {'title': (self.private.title, 'Leaked')}, self.peer_id)
        with self.assertRaises(sqlite3.IntegrityError), db._connect() as connection:
            connection.execute('INSERT INTO user_items (telegram_id, item_id, saved_at) VALUES (?, ?, ?)',
                               (self.peer_id, self.private.id, FIXED_NOW.isoformat()))
        for kind, source in ((Kind.ASSIGNMENT, Source.NTU), (Kind.EVENT, Source.PERSONAL)):
            with self.subTest(kind=kind, source=source), self.assertRaises(ValueError):
                db.save_item(ExtractedItem('Must stay private', kind, source), self.user_id, True)
        with self.assertRaises(ValueError):
            db.save_item(ExtractedItem('Unknown owner', Kind.EVENT, Source.NTU), -1)
        with self.assertRaises(sqlite3.IntegrityError), db._connect() as connection:
            connection.execute('INSERT INTO user_items (telegram_id, item_id, saved_at) VALUES (?, ?, ?)',
                               (-1, self.exchange.id, FIXED_NOW.isoformat()))

    def test_original_message_reference(self) -> None:
        """📎 Original: per-user source message, private to that save, removed with it."""
        self.assertIsNone(db.original_for(self.user_id, self.exchange.id))
        db.set_original(self.user_id, self.exchange.id, self.user_id, 4242)
        self.assertEqual(db.original_for(self.user_id, self.exchange.id), (self.user_id, 4242))
        self.assertEqual(db.originals_for(self.user_id), {self.exchange.id: (self.user_id, 4242)})
        # Another saver of the same public item has their own (empty) reference.
        self.assertIsNone(db.original_for(self.peer_id, self.exchange.id))
        db.set_original(self.user_id, self.exchange.id, None, None)
        self.assertIsNone(db.original_for(self.user_id, self.exchange.id))
        self.assertEqual(db.originals_for(self.user_id), {})

    def test_old_database_gets_new_columns(self) -> None:
        """A bot.db made before the source_* columns existed is upgraded in place."""
        with db._connect() as connection:
            connection.execute('PRAGMA foreign_keys = OFF')
            connection.execute('ALTER TABLE user_items RENAME TO user_items_new')
            connection.execute('''CREATE TABLE user_items (telegram_id INTEGER NOT NULL,
                                  item_id INTEGER NOT NULL, saved_at TEXT NOT NULL,
                                  PRIMARY KEY (telegram_id, item_id))''')
            connection.execute('''INSERT INTO user_items SELECT telegram_id, item_id, saved_at
                                  FROM user_items_new''')
            connection.execute('DROP TABLE user_items_new')
        before = db.savers_of(self.exchange.id)  # opening a connection runs the upgrade
        with db._connect() as connection:
            columns = {row[1] for row in connection.execute('PRAGMA table_info(user_items)')}
        self.assertTrue({'source_chat_id', 'source_message_id'} <= columns)
        self.assertEqual(db.savers_of(self.exchange.id), before)
        db.set_original(self.user_id, self.exchange.id, self.user_id, 7)
        self.assertEqual(db.original_for(self.user_id, self.exchange.id), (self.user_id, 7))

    def test_publish_item_to_browse(self) -> None:
        """📢 Share: own opportunities/events go public and leave the publisher's list (count 0)."""
        mine = db.save_item(ExtractedItem('Hall hackathon', Kind.OPPORTUNITY, Source.NHC), self.peer_id)
        self.assertNotIn(mine.id, {item.id for item in db.public_items()})
        with self.assertRaises(PermissionError):
            db.publish_item(mine.id, self.user_id)          # not the owner
        published = db.publish_item(mine.id, self.peer_id)
        self.assertTrue(published.is_public)
        self.assertEqual(published.owner_id, self.peer_id)
        self.assertIn(mine.id, {item.id for item in db.public_items()})
        self.assertEqual(db.save_count(mine.id), 0)
        self.assertNotIn(mine.id, {item.id for item in db.items_for_user(self.peer_id)})
        self.assertEqual(db.publish_item(mine.id, self.peer_id).id, mine.id)   # repeat is harmless
        db.accept_public_item(self.peer_id, mine.id)        # the publisher accepts it like anyone
        db.accept_public_item(self.user_id, mine.id)
        self.assertEqual(db.save_count(mine.id), 2)
        with self.assertRaises(PermissionError):
            db.update_item(mine.id, {'title': (mine.title, 'Changed by a non-publisher')}, self.user_id)
        for kind, source in ((Kind.ASSIGNMENT, Source.NTU), (Kind.EXAM, Source.NTU), (Kind.EVENT, Source.PERSONAL)):
            with self.subTest(kind=kind, source=source):
                private = db.save_item(ExtractedItem('Stay private', kind, source), self.peer_id)
                with self.assertRaises(ValueError):
                    db.publish_item(private.id, self.peer_id)
                self.assertFalse(db.get_item(private.id).is_public)

    def test_unpublish_and_quota(self) -> None:
        """🗑️ Unpublish keeps every saver's list intact; 🎯 quota is owner-only and optional."""
        mine = db.save_item(ExtractedItem('Lab RA role', Kind.OPPORTUNITY, Source.NTU,
                                          deadline=FIXED_NOW + timedelta(days=9)), self.peer_id)
        db.publish_item(mine.id, self.peer_id)
        db.accept_public_item(self.peer_id, mine.id)       # publisher chose to keep it on their list
        self.assertIsNone(db.get_item(mine.id).quota)
        with self.assertRaises(PermissionError):
            db.set_quota(mine.id, self.user_id, 3)
        for bad in (0, -2, 1.5, '3'):
            with self.subTest(quota=bad), self.assertRaises(ValueError):
                db.set_quota(mine.id, self.peer_id, bad)
        self.assertEqual(db.set_quota(mine.id, self.peer_id, 3).quota, 3)
        self.assertEqual(db.change_log_for(mine.id)[-1].field_name, 'quota')
        db.accept_public_item(self.user_id, mine.id)
        db.set_original(self.user_id, mine.id, self.user_id, 99)
        self.assertEqual(db.save_count(mine.id), 2)          # saving is never blocked
        with self.assertRaises(PermissionError):
            db.unpublish_item(mine.id, self.user_id)          # not the publisher
        item, copies = db.unpublish_item(mine.id, self.peer_id)
        self.assertFalse(item.is_public)
        self.assertNotIn(mine.id, {i.id for i in db.public_items()})
        self.assertIn(mine.id, {i.id for i in db.items_for_user(self.peer_id)})
        self.assertNotIn(mine.id, {i.id for i in db.items_for_user(self.user_id)})
        copy = db.get_item(copies[self.user_id])
        self.assertEqual((copy.title, copy.deadline, copy.quota, copy.is_public, copy.owner_id),
                         (item.title, item.deadline, 3, False, self.user_id))
        self.assertIn(copy.id, {i.id for i in db.items_for_user(self.user_id)})
        self.assertEqual(db.original_for(self.user_id, copy.id), (self.user_id, 99))
        self.assertEqual(db.unpublish_item(mine.id, self.peer_id), (item, {}))  # repeat is harmless
        self.assertIsNone(db.set_quota(mine.id, self.peer_id, None).quota)
        # A publisher who never accepted their own item doesn't get it back on unpublish.
        other = db.save_item(ExtractedItem('Pop-up talk', Kind.EVENT, Source.NTU), self.peer_id)
        db.publish_item(other.id, self.peer_id)
        db.unpublish_item(other.id, self.peer_id)
        self.assertNotIn(other.id, {i.id for i in db.items_for_user(self.peer_id)})
        self.assertNotIn(other.id, {i.id for i in db.public_items()})

    def test_old_database_gets_quota_column(self) -> None:
        """A bot.db made before items.quota existed is upgraded in place."""
        if sqlite3.sqlite_version_info < (3, 35):
            self.skipTest('SQLite too old for DROP COLUMN in this test')
        with db._connect() as connection:
            connection.execute('ALTER TABLE items DROP COLUMN quota')
        self.assertIsNone(db.get_item(self.exchange.id).quota)    # reconnecting re-adds it

    def test_promote_cohorts(self) -> None:
        """New academic year: everyone moves up one year; Y4 stays; can target one user."""
        db.save_user(User(111, 'Fresh Y1', Cohort.Y1, False))
        db.save_user(User(444, 'Final Y4', Cohort.Y4, True))
        only = db.promote_cohorts([111])
        self.assertEqual([(user.telegram_id, user.cohort, old) for user, old in only], [(111, Cohort.Y2, Cohort.Y1)])
        self.assertEqual(db.get_user(self.user_id).cohort, Cohort.Y2)        # untouched
        everyone = {user.telegram_id: (old, user.cohort) for user, old in db.promote_cohorts()}
        self.assertEqual(everyone[111], (Cohort.Y2, Cohort.Y3))
        self.assertEqual(everyone[self.user_id], (Cohort.Y2, Cohort.Y3))
        self.assertNotIn(444, everyone)                                       # Y4 stays Y4
        self.assertEqual(db.get_user(444).cohort, Cohort.Y4)
        self.assertTrue(db.get_user(444).is_senior)                           # other fields kept

    def test_accepts_cohort_filters_and_counts(self) -> None:
        """Repeated accepts are harmless; count displays return cohort totals."""
        self.assertEqual(db.save_count(self.exchange.id, Cohort.Y2), 9)
        before = db.save_count(self.exchange.id)
        db.accept_public_item(self.peer_id, self.exchange.id)
        db.accept_public_item(self.peer_id, self.exchange.id)
        self.assertEqual(db.save_count(self.exchange.id), before)
        senior_id = seed_module.INTERNSHIP_SENIOR_ID
        db.accept_public_item(senior_id, self.exchange.id)
        self.assertEqual(db.save_count(self.exchange.id), before + 1)
        self.assertIn(senior_id, db.savers_of(self.exchange.id))
        self.assertNotIn(self.exchange.id, [item.id for item in db.public_items(Cohort.Y2)])
        generic = db.save_item(ExtractedItem('All cohorts', Kind.EVENT, Source.NTU), self.user_id, True)
        for cohort in Cohort:
            self.assertIn(generic.id, [item.id for item in db.public_items(cohort)])

    def test_shared_updates_and_history(self) -> None:
        """Only the publisher can update a public item; the update reaches every saver."""
        publisher = seed_module.PUBLISHER_ID
        later = self.exchange.deadline + timedelta(days=7)
        with self.assertRaises(PermissionError):
            db.update_item(self.exchange.id, {'deadline': (self.exchange.deadline, later)}, self.peer_id)
        updated = db.update_item(self.exchange.id, {
            'deadline': (self.exchange.deadline, later),
            'details': (self.exchange.details, 'Extended deadline'),
        }, publisher)
        for user_id in (self.user_id, self.peer_id):
            self.assertIn(updated, db.items_for_user(user_id))
        history = db.change_log_for(updated.id)
        self.assertEqual(len(history), 2)
        self.assertEqual(history[0].field_name, 'deadline')
        self.assertEqual(history[0].old_value, self.exchange.deadline.isoformat())
        self.assertEqual(history[0].new_value, later.isoformat())
        self.assertTrue(all(entry.changed_by == publisher for entry in history))
        self.assertEqual(db.update_item(updated.id, {}, publisher), updated)
        db.update_item(updated.id, {'title': (updated.title, updated.title)}, publisher)
        self.assertEqual(len(db.change_log_for(updated.id)), 2)
        with self.assertRaises(ValueError):
            db.update_item(updated.id, {'deadline': (self.exchange.deadline, None)}, publisher)
        with self.assertRaises(ValueError):
            db.update_item(updated.id, {'owner_id': (updated.owner_id, self.user_id)}, publisher)

    def test_nullable_dates_and_cohort_updates(self) -> None:
        """Unknown deadlines and changed cohort tags survive storage and history."""
        item = db.save_item(ExtractedItem('No date yet', Kind.EVENT, Source.NTU), self.user_id)
        dated = db.update_item(item.id, {'deadline': (None, FIXED_NOW)}, self.user_id)
        updated = db.update_item(item.id, {
            'deadline': (dated.deadline, None), 'cohort_tags': ([], [Cohort.Y2]),
        }, self.user_id)
        self.assertIsNone(updated.deadline)
        self.assertEqual(updated.cohort_tags, [Cohort.Y2])
        history = db.change_log_for(item.id)
        self.assertEqual(history[0].old_value, 'null')
        self.assertEqual(history[1].new_value, 'null')

    def test_senior_links_and_opt_in(self) -> None:
        """Only linked, opted-in seniors can receive recorded advice requests."""
        senior_id = seed_module.EXCHANGE_SENIOR_ID
        self.assertEqual([user.telegram_id for user in db.seniors_for(self.exchange.id)], [senior_id])
        db.record_senior_ping(self.user_id, senior_id, self.exchange.id, '  How do I prepare?  ')
        with db._connect() as connection:
            row = connection.execute('SELECT * FROM senior_pings').fetchone()
            self.assertEqual((row['from_id'], row['senior_id'], row['item_id'], row['question']),
                             (self.user_id, senior_id, self.exchange.id, 'How do I prepare?'))
        with self.assertRaises(ValueError):
            db.record_senior_ping(self.user_id, seed_module.INTERNSHIP_SENIOR_ID, self.exchange.id, 'Question')
        with self.assertRaises(ValueError):
            db.record_senior_ping(self.user_id, senior_id, self.exchange.id, ' ')
        with self.assertRaises(PermissionError):
            db.record_senior_ping(self.user_id, senior_id, self.private.id, 'Question')
        senior = db.get_user(senior_id)
        db.save_user(replace(senior, is_senior=False))
        self.assertEqual(db.seniors_for(self.exchange.id), [])
        with self.assertRaises(ValueError):
            db.record_senior_ping(self.user_id, senior_id, self.exchange.id, 'Question')

    def test_failed_writes_roll_back(self) -> None:
        """A failed history insert or owner-save insert leaves no partial records."""
        self.addCleanup(_drop_test_trigger, 'test_fail_log')
        with db._connect() as connection:
            connection.execute("""CREATE TRIGGER test_fail_log BEFORE INSERT ON change_log
                                  BEGIN SELECT RAISE(ABORT, 'Simulated history failure'); END""")
        before = _snapshot()
        with self.assertRaises(sqlite3.IntegrityError):
            db.update_item(self.exchange.id, {'title': (self.exchange.title, 'Must roll back')},
                           seed_module.PUBLISHER_ID)
        self.assertEqual(_snapshot(), before)
        self.addCleanup(_drop_test_trigger, 'test_fail_save')
        with db._connect() as connection:
            connection.execute("""CREATE TRIGGER test_fail_save BEFORE INSERT ON user_items
                                  BEGIN SELECT RAISE(ABORT, 'Simulated save failure'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            db.save_item(ExtractedItem('Must roll back', Kind.EVENT, Source.NTU), self.user_id)
        self.assertEqual(_snapshot(), before)

    def test_anonymous_advice_roundtrip_and_access(self) -> None:
        """Only the two participants can reply/close; routes use private message IDs."""
        senior_id = seed_module.EXCHANGE_SENIOR_ID
        entry = db.open_advice_thread(self.user_id, senior_id, self.exchange.id, 'What should I prepare?')
        thread_id = entry['thread_id']
        self.assertEqual((entry['sender_id'], entry['recipient_id']), (self.user_id, senior_id))
        self.assertIsNone(entry['delivered_at'])
        self.assertNotIn('name', entry)
        self.assertNotIn('username', entry)
        db.mark_advice_delivery(entry['id'], senior_id, 12345)
        db.mark_advice_receipt(entry['id'], self.user_id, 23456)
        self.assertEqual(db.advice_thread_for_message(senior_id, 12345), thread_id)
        self.assertEqual(db.advice_thread_for_message(self.user_id, 23456), thread_id)
        self.assertIsNone(db.advice_thread_for_message(self.peer_id, 12345))
        self.assertIsNone(db.advice_thread_for_message(self.user_id, 12345))
        answer = db.reply_to_advice(senior_id, thread_id, 'Start with your essay.')
        self.assertEqual(answer['recipient_id'], self.user_id)
        followup = db.reply_to_advice(self.user_id, thread_id, 'Which documents do I need?')
        self.assertEqual(followup['recipient_id'], senior_id)
        for function, args in (
            (db.advice_thread, (self.peer_id, thread_id)),
            (db.reply_to_advice, (self.peer_id, thread_id, 'Intruder')),
            (db.close_advice_thread, (self.peer_id, thread_id)),
            (db.advice_message_for_retry, (senior_id, entry['id'])),
        ):
            with self.subTest(function=function.__name__), self.assertRaises(PermissionError):
                function(*args)
        self.assertFalse(db.close_advice_thread(senior_id, thread_id)['was_closed'])
        self.assertTrue(db.close_advice_thread(self.user_id, thread_id)['was_closed'])
        with self.assertRaises(ValueError):
            db.reply_to_advice(self.user_id, thread_id, 'A closed thread must not send')
        # Native replies still resolve to the closed conversation, so the bot
        # rejects them instead of accidentally sending their text to Gemini.
        self.assertEqual(db.advice_thread_for_message(senior_id, 12345), thread_id)

    def test_anonymous_advice_validation_and_opt_out(self) -> None:
        """Private items, unlinked seniors, invalid text and withdrawn consent are rejected."""
        senior_id = seed_module.EXCHANGE_SENIOR_ID
        before = _snapshot()
        for body in ('', ' ', '😀' * 1251):
            with self.assertRaises(ValueError):
                db.open_advice_thread(self.user_id, senior_id, self.exchange.id, body)
        with self.assertRaises(PermissionError):
            db.open_advice_thread(self.user_id, senior_id, self.private.id, 'Private work')
        with self.assertRaises(ValueError):
            db.open_advice_thread(self.user_id, self.peer_id, self.exchange.id, 'Unlinked')
        with self.assertRaises(ValueError):
            db.open_advice_thread(self.user_id, self.user_id, self.exchange.id, 'Self')
        self.assertEqual(_snapshot(), before)
        entry = db.open_advice_thread(self.user_id, senior_id, self.exchange.id, '😀' * 1250)
        db.save_user(replace(db.get_user(senior_id), is_senior=False))
        for function, args in (
            (db.open_advice_thread, (self.user_id, senior_id, self.exchange.id, 'New question')),
            (db.reply_to_advice, (self.user_id, entry['thread_id'], 'Follow-up')),
            (db.advice_message_for_retry, (self.user_id, entry['id'])),
        ):
            with self.subTest(function=function.__name__), self.assertRaises(ValueError):
                function(*args)
        self.assertFalse(db.close_advice_thread(self.user_id, entry['thread_id'])['was_closed'])

    def test_anonymous_advice_delivery_and_retry(self) -> None:
        """Failed delivery stays queued; only the sender may retry it."""
        senior_id = seed_module.EXCHANGE_SENIOR_ID
        entry = db.open_advice_thread(self.user_id, senior_id, self.exchange.id, 'Advice?')
        self.assertIsNone(db.advice_message_for_retry(self.user_id, entry['id'])['delivered_at'])
        with self.assertRaises(ValueError):
            db.mark_advice_delivery(entry['id'], self.peer_id, 10)
        db.mark_advice_delivery(entry['id'], senior_id, 10)
        self.assertIsNotNone(db.advice_message_for_retry(self.user_id, entry['id'])['delivered_at'])
        with self.assertRaises(ValueError):
            db.mark_advice_delivery(entry['id'], senior_id, 11)
        db.close_advice_thread(self.user_id, entry['thread_id'])
        with self.assertRaises(ValueError):
            db.advice_message_for_retry(self.user_id, entry['id'])

    def test_anonymous_advice_survives_removed_opportunity(self) -> None:
        """An existing private conversation survives removal of the public listing."""
        senior_id = seed_module.EXCHANGE_SENIOR_ID
        entry = db.open_advice_thread(self.user_id, senior_id, self.exchange.id, 'Advice?')
        with db._connect() as connection:
            connection.execute('DELETE FROM items WHERE id = ?', (self.exchange.id,))
        thread = db.advice_thread(self.user_id, entry['thread_id'])
        self.assertIsNone(thread['item_id'])
        self.assertEqual(thread['item_title'], self.exchange.title)
        self.assertEqual(db.reply_to_advice(senior_id, thread['id'], 'Still here')['recipient_id'], self.user_id)

    def test_seed_clears_advice_without_reusing_conversation_ids(self) -> None:
        """Reseeding clears private mailboxes; old buttons cannot address a new conversation."""
        senior_id = seed_module.EXCHANGE_SENIOR_ID
        first = db.open_advice_thread(self.user_id, senior_id, self.exchange.id, 'Old question')
        db.mark_advice_delivery(first['id'], senior_id, 100)
        _seed_quietly()
        with self.assertRaises(ValueError):
            db.advice_thread(self.user_id, first['thread_id'])
        self.assertIsNone(db.advice_thread_for_message(senior_id, 100))
        second = db.open_advice_thread(self.user_id, senior_id, self.exchange.id, 'New question')
        self.assertGreater(second['thread_id'], first['thread_id'])

    def test_seed_repeats_and_weekday_deadlines(self) -> None:
        """Reseeding avoids duplicates; each weekday has future reminders and crunch data."""
        before = _snapshot()
        _seed_quietly()
        self.assertEqual(_snapshot(), before)
        self.assertEqual(len(db.all_users()), 12)
        self.assertEqual(len(db.public_items()), 12)
        for day in range(23, 30):
            with self.subTest(day=day):
                now = FIXED_NOW.replace(day=day)
                self.clock.now.return_value = now
                _seed_quietly()
                items = db.items_for_user(self.user_id)
                monday = now.replace(hour=0) + timedelta(days=7 - now.weekday())
                clustered = [item for item in items if monday <= item.deadline < monday + timedelta(days=7)]
                self.assertEqual(sum(item.kind == Kind.ASSIGNMENT for item in clustered), 3)
                self.assertTrue(any('MPA Global Internship Award' in item.title for item in clustered))
                self.assertTrue(all(item.deadline > now for item in items))
                self.assertTrue(any(item.kind == Kind.EXAM and item.deadline < now + timedelta(days=3)
                                    for item in items))

    def test_failed_seed_preserves_existing_records(self) -> None:
        """Even a failure near the end of a reset restores all previous records."""
        db.save_user(User(43, 'Existing subscriber', Cohort.Y1))
        before = _snapshot()
        self.addCleanup(_drop_test_trigger, 'test_fail_seed')
        with db._connect() as connection:
            connection.execute("""CREATE TRIGGER test_fail_seed BEFORE INSERT ON senior_links
                                  BEGIN SELECT RAISE(ABORT, 'Simulated late seed failure'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            _seed_quietly()
        self.assertEqual(_snapshot(), before)
        with db._connect() as connection:
            self.assertEqual(connection.execute('PRAGMA foreign_key_check').fetchall(), [])

    def test_planner_and_digest_contracts(self) -> None:
        """Planning and digest signatures match the shared contract too."""
        for function in (planner.check_clash, planner.crunch_weeks,
                         digests.daily_digest, digests.weekly_digest):
            self.assertEqual(inspect.signature(function, eval_str=True),
                             inspect.signature(getattr(contract, function.__name__), eval_str=True))

    def test_clashes_use_sgt_calendar_days_and_exclude_self(self) -> None:
        """Yesterday/tomorrow count even beyond 24 hours; private lists stay isolated."""
        db.save_user(User(42, 'Clash tester', Cohort.Y2))
        target_date = datetime(2026, 12, 1, 0, 15, tzinfo=db.SGT)
        def save(title, deadline, owner=42):
            return db.save_item(ExtractedItem(title, Kind.ASSIGNMENT, Source.PERSONAL,
                                             deadline=deadline), owner)
        target = save('Target', target_date)
        previous = save('Previous day', datetime(2026, 11, 30, 0, 1))
        same = save('Same day', datetime(2026, 12, 1, 20))
        following = save('Following day', datetime(2026, 12, 2, 23, 59))
        save('Two days away', datetime(2026, 12, 3))
        save('Unknown deadline', None)
        save('Someone else private', target_date, self.peer_id)
        # Expressing the target in UTC must not change its Singapore clash date.
        target = replace(target, deadline=target_date.astimezone(timezone.utc))
        self.assertEqual([item.id for item in planner.check_clash(42, target)],
                         [previous.id, same.id, following.id])
        self.assertEqual(planner.check_clash(42, replace(target, deadline=None)), [])
        self.assertEqual(planner.check_clash(-1, target), [])

    def test_crunch_threshold_horizon_and_accepted_items(self) -> None:
        """Three deadlines are not crunch; accepting a fourth triggers the warning."""
        db.save_user(User(42, 'Planner tester', Cohort.Y2))
        clock = self.enterContext(patch.object(planner, 'datetime'))
        clock.now.return_value = FIXED_NOW
        monday = datetime(2026, 11, 30, tzinfo=db.SGT)
        saved = []
        for day in (0, 1, 2):
            saved.append(db.save_item(ExtractedItem(
                f'Work {day}', Kind.ASSIGNMENT, Source.PERSONAL,
                deadline=monday + timedelta(days=day, hours=18),
            ), 42))
        self.assertEqual(planner.crunch_weeks(42), [])
        extra = db.save_item(ExtractedItem(
            'Accepted application', Kind.OPPORTUNITY, Source.NTU,
            deadline=monday + timedelta(days=3, hours=18),
        ), self.user_id, True)
        self.assertEqual(planner.crunch_weeks(42), [])  # Not accepted yet.
        db.accept_public_item(42, extra.id)
        # Neither overdue, undated nor far-future entries may add to the count.
        for title, deadline in (('Overdue', FIXED_NOW - timedelta(seconds=1)),
                                ('Undated', None), ('Outside horizon', datetime(2027, 1, 4))):
            db.save_item(ExtractedItem(title, Kind.ASSIGNMENT, Source.PERSONAL,
                                      deadline=deadline), 42)
        weeks = planner.crunch_weeks(42)
        self.assertEqual(len(weeks), 1)
        self.assertEqual(weeks[0].week_start, monday)
        self.assertEqual([item.id for item in weeks[0].items], [item.id for item in saved] + [extra.id])
        self.assertIn('3 submissions', weeks[0].advice)
        self.assertIn('1 opportunity deadline', weeks[0].advice)
        self.assertEqual(planner.crunch_weeks(42, weeks_ahead=1), [])
        self.assertEqual(planner.crunch_weeks(42, weeks_ahead=0), [])
        self.assertEqual(planner.crunch_weeks(-1), [])
        with self.assertRaises(ValueError):
            planner.crunch_weeks(42, weeks_ahead=-1)

    def test_crunch_week_crosses_year_boundary(self) -> None:
        """Monday-Sunday grouping works across December and January."""
        db.save_user(User(42, 'Year-end tester', Cohort.Y2))
        clock = self.enterContext(patch.object(planner, 'datetime'))
        clock.now.return_value = datetime(2026, 12, 27, 12, tzinfo=db.SGT)
        for day in (datetime(2026, 12, 28), datetime(2026, 12, 30),
                    datetime(2026, 12, 31), datetime(2027, 1, 3)):
            db.save_item(ExtractedItem('Year-end work', Kind.EXAM, Source.PERSONAL,
                                      deadline=day), 42)
        weeks = planner.crunch_weeks(42)
        self.assertEqual(len(weeks), 1)
        self.assertEqual(weeks[0].week_start, datetime(2026, 12, 28, tzinfo=db.SGT))
        self.assertIn('03 Jan 2027', weeks[0].week_label)

    def test_daily_window_boundaries_and_privacy(self) -> None:
        """The exact 72-hour window is inclusive, sorted and private."""
        db.save_user(User(42, 'Reminder tester', Cohort.Y2))
        end = FIXED_NOW + timedelta(days=contract.DAILY_WINDOW_DAYS)
        for title, deadline in (
            ('Window start', FIXED_NOW), ('Window end', end.astimezone(timezone.utc)),
            ('Already overdue', FIXED_NOW - timedelta(microseconds=1)),
            ('Outside reminder window', end + timedelta(microseconds=1)),
            ('Unconfirmed date', None),
        ):
            db.save_item(ExtractedItem(title, Kind.ASSIGNMENT, Source.PERSONAL,
                                      deadline=deadline, action_needed='Submit the work'), 42)
        secret = db.save_item(ExtractedItem('Other scholar secret', Kind.ASSIGNMENT,
                                           Source.PERSONAL, deadline=FIXED_NOW), self.peer_id)
        text = digests.daily_digest(42, now=FIXED_NOW)
        self.assertLess(text.index('Window start'), text.index('Window end'))
        self.assertIn('SGT', text)
        self.assertIn('Submit the work', text)
        for title in ('Already overdue', 'Outside reminder window', 'Unconfirmed date', secret.title):
            self.assertNotIn(title, text)
        self.assertEqual(digests.daily_digest(42, now=FIXED_NOW.replace(tzinfo=None)), text)
        clock = self.enterContext(patch.object(digests, 'datetime'))
        clock.now.return_value = FIXED_NOW
        self.assertEqual(digests.daily_digest(42), text)

    def test_weekly_cohorts_preparation_privacy_and_clock(self) -> None:
        """Y2's digest excludes next-year Berkeley; warnings and private work use the right clock."""
        secret = db.save_item(ExtractedItem('Other scholar secret', Kind.ASSIGNMENT,
                                           Source.PERSONAL, deadline=FIXED_NOW + timedelta(days=1)),
                              self.peer_id)
        # Even an incorrect cohort metadata link cannot publish a private item.
        with db._connect() as connection:
            connection.execute('INSERT INTO cohort_events VALUES (?, ?, ?)',
                               (secret.id, 'Y2', 'Relevant now'))
        self.assertNotIn(secret.id, db.cohort_stages(Cohort.Y2))
        clock = self.enterContext(patch.object(planner, 'datetime'))
        clock.now.return_value = FIXED_NOW + timedelta(days=365)
        before = _snapshot()
        text = digests.weekly_digest(self.user_id, now=FIXED_NOW)
        self.assertEqual(_snapshot(), before)  # Generating a digest only reads records.
        upcoming, rest = text.split('Your upcoming deadlines\n', maxsplit=1)[1].split(
            '\n\nOpportunities for you\n', maxsplit=1)
        opportunities, preparing = rest.split('\n\nStart preparing\n', maxsplit=1)
        self.assertIn('Y2S1 AI masterclass', upcoming)
        self.assertIn(self.private.title, upcoming)
        self.assertNotIn(self.private.title, opportunities)
        self.assertNotIn('Berkeley', upcoming + opportunities)
        self.assertNotIn(self.exchange.title, preparing)
        listings = text.split('Crunch-week warning', maxsplit=1)[0]
        self.assertEqual(listings.count(self.exchange.title), 0)
        self.assertIn('Crunch-week warning', text)
        self.assertIn('3 submissions', text)
        self.assertNotIn(secret.title, text)
        senior_digest = digests.weekly_digest(seed_module.EXCHANGE_SENIOR_ID, now=FIXED_NOW)
        for item in db.items_for_user(self.user_id):
            if not item.is_public:
                self.assertNotIn(item.title, senior_digest)
        self.assertEqual(digests.weekly_digest(self.user_id, now=FIXED_NOW.replace(tzinfo=None)), text)

    def test_uploaded_examples_keep_provenance_and_time_update(self) -> None:
        """Adapted examples use future demo dates, preserve uncertainty and share one update history."""
        public = db.public_items()
        workshop = next(item for item in public if 'NHC PDP Workshop A' in item.title)
        self.assertIn('NHC Workshop Briefing.png', workshop.details)
        self.assertIn('NHC Workshop Reminder.png', workshop.details)
        self.assertEqual(workshop.kind, Kind.EVENT)
        self.assertEqual(workshop.source, Source.NHC)
        self.assertEqual(sum('NHC PDP Workshop A' in item.title for item in public), 1)
        internship = next(item for item in public if 'MPA Global Internship Award' in item.title)
        self.assertIn('bonded scholarship holders are not eligible', internship.details)
        self.assertIn('Check eligibility', internship.action_needed)
        networking = next(item for item in public if 'Networking Evening' in item.title)
        self.assertIn('8 vs 9 Oct', networking.details)
        history = db.change_log_for(networking.id)
        self.assertEqual(len(history), 1)
        old_time = datetime.fromisoformat(history[0].old_value)
        new_time = datetime.fromisoformat(history[0].new_value)
        self.assertEqual((old_time.hour, old_time.minute), (17, 30))
        self.assertEqual((new_time.hour, new_time.minute), (18, 30))
        self.assertEqual(old_time.date(), new_time.date())
        self.assertEqual(new_time, networking.deadline)
        personal = db.items_for_user(self.user_id)
        blog = next(item for item in personal if 'Blog draft' in item.title)
        quiz = next(item for item in personal if 'Quiz 3' in item.title)
        for item in (blog, quiz):
            self.assertFalse(item.is_public)
            self.assertEqual(item.source, Source.PERSONAL)
            self.assertEqual(item.org_or_module, '')  # Original module is unknown.
            self.assertIn('unconfirmed', item.details)
        self.assertIn('NOT GRADED', blog.details)
        self.assertEqual((quiz.deadline.hour, quiz.deadline.minute), (17, 30))
        self.assertTrue(all(item.deadline > FIXED_NOW for item in public + personal))
        self.assertTrue(all(item.title.startswith('[DEMO]') for item in public + personal))
        self.assertGreater(self.exchange.deadline, FIXED_NOW + timedelta(days=300))

    def test_weekly_filters_dates_and_saved_cross_cohort_items(self) -> None:
        """Weekly listings omit distant/undated items and require explicit preparation."""
        for title, deadline, cohorts in (
            ('Expired announcement', FIXED_NOW - timedelta(seconds=1), []),
            ('Distant announcement', datetime(2027, 1, 4, tzinfo=db.SGT), []),
            ('Undated opportunity', None, []),
            ('Y4 tag alone', FIXED_NOW + timedelta(days=7), [Cohort.Y4]),
            ('Lower cohort item', FIXED_NOW + timedelta(days=7), [Cohort.Y1]),
        ):
            db.save_item(ExtractedItem(title, Kind.OPPORTUNITY, Source.NTU,
                                      deadline=deadline, cohort_tags=cohorts), seed_module.PUBLISHER_ID, True)
        text = digests.weekly_digest(self.user_id, now=FIXED_NOW)
        for title in ('Expired announcement', 'Distant announcement', 'Lower cohort item',
                      'Undated opportunity', 'Y4 tag alone'):
            self.assertNotIn(title, text)
        self.assertNotIn('Deadline not confirmed', text)
        lower = next(item for item in db.public_items() if item.title == 'Lower cohort item')
        db.accept_public_item(self.user_id, lower.id)
        text = digests.weekly_digest(self.user_id, now=FIXED_NOW)
        self.assertIn(lower.title, text.split('Opportunities for you', maxsplit=1)[0])

    def test_weekly_separates_saved_items_from_public_discovery(self) -> None:
        """Accepting public items moves them into saved deadlines without duplicate listings."""
        db.save_user(User(42, 'Digest grouping tester', Cohort.Y2))
        deadline = FIXED_NOW + timedelta(days=2)
        personal = db.save_item(ExtractedItem('My private assignment', Kind.ASSIGNMENT,
                                             Source.PERSONAL, deadline=deadline), 42)
        discovered = db.save_item(ExtractedItem('New public opportunity', Kind.OPPORTUNITY,
                                               Source.TAISP, deadline=deadline,
                                               cohort_tags=[Cohort.Y2]), seed_module.PUBLISHER_ID, True)
        preparation = db.save_item(ExtractedItem('Near-term cohort preparation', Kind.OPPORTUNITY,
                                                Source.NTU, deadline=deadline,
                                                cohort_tags=[Cohort.Y3]), seed_module.PUBLISHER_ID, True)
        with db._connect() as connection:
            connection.execute('INSERT INTO cohort_events VALUES (?, ?, ?)',
                               (preparation.id, 'Y2', 'Start preparing'))

        def sections():
            text = digests.weekly_digest(42, now=FIXED_NOW)
            listings = text.split('\n\nCrunch-week warning', maxsplit=1)[0]
            upcoming, rest = listings.split('Your upcoming deadlines\n', maxsplit=1)[1].split(
                '\n\nOpportunities for you\n', maxsplit=1)
            opportunities, preparing = rest.split('\n\nStart preparing\n', maxsplit=1)
            for item in (personal, discovered, preparation):
                self.assertEqual(listings.count(item.title), 1)
            return upcoming, opportunities, preparing

        upcoming, opportunities, preparing = sections()
        self.assertIn(personal.title, upcoming)
        self.assertNotIn(personal.title, opportunities + preparing)
        self.assertIn(discovered.title, opportunities)
        self.assertNotIn(discovered.title, upcoming + preparing)
        self.assertIn(preparation.title, preparing)
        self.assertNotIn(preparation.title, upcoming + opportunities)

        db.accept_public_item(42, discovered.id)
        upcoming, opportunities, preparing = sections()
        self.assertIn(discovered.title, upcoming)
        self.assertNotIn(discovered.title, opportunities + preparing)

        # Accepted preparation is now tracked, even for a different target cohort.
        db.accept_public_item(42, preparation.id)
        upcoming, opportunities, preparing = sections()
        self.assertIn(preparation.title, upcoming)
        self.assertNotIn(preparation.title, opportunities + preparing)

    def test_weekly_month_boundary_and_far_future_preparation(self) -> None:
        """The one-month limit handles short/leap months and excludes a next-year exchange."""
        cases = (
            (datetime(2027, 1, 31, 12, tzinfo=db.SGT), datetime(2027, 2, 28, 12, tzinfo=db.SGT)),
            (datetime(2028, 1, 31, 12, tzinfo=db.SGT), datetime(2028, 2, 29, 12, tzinfo=db.SGT)),
            (datetime(2026, 12, 31, 12, tzinfo=db.SGT), datetime(2027, 1, 31, 12, tzinfo=db.SGT)),
        )
        for user_id, (now, end) in enumerate(cases, start=42):
            with self.subTest(now=now):
                db.save_user(User(user_id, 'Month-boundary tester', Cohort.Y2))
                for title, deadline in (
                    ('Exact month cutoff', end),
                    ('Outside month cutoff', end + timedelta(microseconds=1)),
                    ('Next-year exchange', now.replace(year=now.year + 1)),
                    ('Unconfirmed preparation', None),
                ):
                    item = db.save_item(ExtractedItem(
                        f'{title} {user_id}', Kind.OPPORTUNITY, Source.TAISP,
                        deadline=deadline, cohort_tags=[Cohort.Y3],
                    ), seed_module.PUBLISHER_ID, True)
                    # Both an explicit prep stage and saving the item must still
                    # respect the month cutoff; neither can bypass it.
                    db.accept_public_item(user_id, item.id)
                    with db._connect() as connection:
                        connection.execute('INSERT INTO cohort_events VALUES (?, ?, ?)',
                                           (item.id, 'Y2', 'Start preparing'))
                text = digests.weekly_digest(user_id, now=now)
                self.assertIn('one month ahead', text)
                upcoming = text.split('Opportunities for you', maxsplit=1)[0]
                self.assertIn(f'Exact month cutoff {user_id}', upcoming)
                self.assertNotIn(f'Exact month cutoff {user_id}', text.split('Start preparing', maxsplit=1)[1])
                for title in ('Outside month cutoff', 'Next-year exchange', 'Unconfirmed preparation'):
                    self.assertNotIn(f'{title} {user_id}', text)

    def test_weekly_crunch_counts_only_deadlines_inside_month(self) -> None:
        """A fourth deadline outside the month cannot create a digest crunch warning."""
        db.save_user(User(42, 'Partial-week tester', Cohort.Y2))
        deadlines = (datetime(2026, 12, 28, 12), datetime(2026, 12, 28, 18),
                     datetime(2026, 12, 29, 10), datetime(2026, 12, 29, 13))
        for index, deadline in enumerate(deadlines):
            db.save_item(ExtractedItem(f'Boundary work {index}', Kind.ASSIGNMENT,
                                      Source.PERSONAL, deadline=deadline), 42)
        text = digests.weekly_digest(42, now=FIXED_NOW)  # Ends 29 Dec at 12:00 SGT.
        self.assertNotIn('Boundary work 3', text)
        self.assertNotIn('Crunch-week warning', text)
        db.save_item(ExtractedItem('Fourth deadline inside month', Kind.ASSIGNMENT,
                                  Source.PERSONAL, deadline=datetime(2026, 12, 29, 12)), 42)
        text = digests.weekly_digest(42, now=FIXED_NOW)
        self.assertIn('Crunch-week warning', text)
        self.assertIn('4 submissions', text)

    def test_empty_and_unsubscribed_digests(self) -> None:
        """Empty users get readable output, and unknown users are invited to subscribe."""
        db.save_user(User(42, 'New subscriber', Cohort.Y1))
        self.assertIn('No deadlines', digests.daily_digest(42, now=FIXED_NOW))
        self.assertIn('/start', digests.daily_digest(-1, now=FIXED_NOW))
        self.assertIn('/start', digests.weekly_digest(-1, now=FIXED_NOW))
        # Far beyond every seeded deadline, both weekly sections are empty.
        text = digests.weekly_digest(42, now=datetime(2028, 1, 1, tzinfo=db.SGT))
        self.assertIn('Your upcoming deadlines', text)
        self.assertIn('Opportunities for you', text)
        self.assertIn('Start preparing', text)
        self.assertEqual(text.count('Nothing to flag here.'), 3)


def _show_previews() -> None:
    """Print readable examples using the current SGT date, without sending messages."""
    _seed_quietly()
    user_id = seed_module.DEMO_USER_ID
    opportunity = next(item for item in db.public_items() if 'MPA Global Internship Award' in item.title)
    print('\nPlanner and digest previews:')
    clashes = planner.check_clash(user_id, opportunity)
    print('\nClash check:')
    for item in clashes:
        print(f'- {item.title}: {item.deadline:%d %b %Y, %H:%M} SGT')
    if not clashes:
        print('No nearby deadlines.')
    print('\nCrunch weeks:')
    weeks = planner.crunch_weeks(user_id)
    for week in weeks:
        print(f'- {week.week_label}: {week.advice}')
    if not weeks:
        print('No crunch weeks.')
    print('\n' + digests.daily_digest(user_id))
    print('\n' + digests.weekly_digest(user_id))


def main() -> None:
    """Run isolated database checks, then preview available planning/digest output."""
    print('Using a disposable test database. Your configured database will not be reset.')
    # Set DB_PATH before any database call. patch.dict restores the environment
    # even on failures; TemporaryDirectory removes test data after connections close.
    with TemporaryDirectory(prefix='taisp-data-check-') as folder:
        with patch.dict(os.environ, {'DB_PATH': str(Path(folder) / 'test.db')}):
            suite = unittest.defaultTestLoader.loadTestsFromTestCase(DatabaseChecks)
            result = unittest.TextTestRunner(stream=sys.stdout, verbosity=2).run(suite)
            if not result.wasSuccessful():
                raise SystemExit(1)
            _show_previews()
    print('\nStorage, planner and digest checks passed; temporary test database removed.')


if __name__ == "__main__":
    main()
