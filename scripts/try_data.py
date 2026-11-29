"""Repeatable data checks without Telegram or Gemini. Owner: Dev 2.

Run from the repo root: python -m scripts.try_data
Uses a disposable database, regardless of DB_PATH in the shell or .env.
Database failures exit with a nonzero status. Unfinished planner/digest previews
are explicitly reported as SKIP, so a database pass is not an end-to-end pass.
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
          'cohort_events', 'senior_links', 'senior_pings')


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
                     'record_senior_ping'):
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
            connection.execute('INSERT INTO user_items VALUES (?, ?, ?)',
                               (self.peer_id, self.private.id, FIXED_NOW.isoformat()))
        for kind, source in ((Kind.ASSIGNMENT, Source.NTU), (Kind.EVENT, Source.PERSONAL)):
            with self.subTest(kind=kind, source=source), self.assertRaises(ValueError):
                db.save_item(ExtractedItem('Must stay private', kind, source), self.user_id, True)
        with self.assertRaises(ValueError):
            db.save_item(ExtractedItem('Unknown owner', Kind.EVENT, Source.NTU), -1)
        with self.assertRaises(sqlite3.IntegrityError), db._connect() as connection:
            connection.execute('INSERT INTO user_items VALUES (?, ?, ?)',
                               (-1, self.exchange.id, FIXED_NOW.isoformat()))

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
        """An update reaches every saver and records accurate before/after values."""
        later = self.exchange.deadline + timedelta(days=7)
        updated = db.update_item(self.exchange.id, {
            'deadline': (self.exchange.deadline, later),
            'details': (self.exchange.details, 'Extended deadline'),
        }, self.peer_id)
        for user_id in (self.user_id, self.peer_id):
            self.assertIn(updated, db.items_for_user(user_id))
        history = db.change_log_for(updated.id)
        self.assertEqual(len(history), 2)
        self.assertEqual(history[0].field_name, 'deadline')
        self.assertEqual(history[0].old_value, self.exchange.deadline.isoformat())
        self.assertEqual(history[0].new_value, later.isoformat())
        self.assertTrue(all(entry.changed_by == self.peer_id for entry in history))
        self.assertEqual(db.update_item(updated.id, {}, self.user_id), updated)
        db.update_item(updated.id, {'title': (updated.title, updated.title)}, self.user_id)
        self.assertEqual(len(db.change_log_for(updated.id)), 2)
        with self.assertRaises(ValueError):
            db.update_item(updated.id, {'deadline': (self.exchange.deadline, None)}, self.user_id)
        with self.assertRaises(ValueError):
            db.update_item(updated.id, {'owner_id': (updated.owner_id, self.user_id)}, self.user_id)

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
            db.update_item(self.exchange.id, {'title': (self.exchange.title, 'Must roll back')}, self.user_id)
        self.assertEqual(_snapshot(), before)
        self.addCleanup(_drop_test_trigger, 'test_fail_save')
        with db._connect() as connection:
            connection.execute("""CREATE TRIGGER test_fail_save BEFORE INSERT ON user_items
                                  BEGIN SELECT RAISE(ABORT, 'Simulated save failure'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            db.save_item(ExtractedItem('Must roll back', Kind.EVENT, Source.NTU), self.user_id)
        self.assertEqual(_snapshot(), before)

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
                self.assertTrue(any('Berkeley' in item.title for item in clustered))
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


def _show_previews() -> None:
    """Exercise real planner/digest functions when available; never invent output."""
    _seed_quietly()
    user_id = seed_module.DEMO_USER_ID
    exchange = next(item for item in db.public_items() if 'Berkeley' in item.title)
    previews = [
        ('Clash check', lambda: planner.check_clash(user_id, exchange)),
        ('Crunch weeks', lambda: planner.crunch_weeks(user_id)),
        ('Daily digest', lambda: digests.daily_digest(user_id)),
        ('Weekly digest', lambda: digests.weekly_digest(user_id)),
    ]
    skipped = 0
    print('\nPlanner and digest previews:')
    for label, call in previews:
        try:
            output = call()
        except NotImplementedError:
            print(f'SKIP: {label} is not implemented yet.')
            skipped += 1
        else:
            print(f'\n{label}:\n{output}')
    if skipped:
        print(f'Partial data coverage: {skipped} planner/digest previews skipped.')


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
    print('\nDatabase checks passed; temporary test database removed.')


if __name__ == "__main__":
    main()
