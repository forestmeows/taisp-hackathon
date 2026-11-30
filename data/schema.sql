-- Database tables. Owner: Dev 2.
-- Safe to run again: existing tables and data are preserved.
-- db.py must enable foreign_keys on EVERY connection, before a transaction.
PRAGMA foreign_keys = ON;

-- SQLite stores booleans as 0/1. All timestamps are ISO 8601 text in SGT
-- (for example 2026-12-05T23:59:00+08:00), supplied by Python.
CREATE TABLE IF NOT EXISTS users (
    telegram_id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    cohort TEXT NOT NULL CHECK (cohort IN ('Y1', 'Y2', 'Y3', 'Y4')),
    is_senior INTEGER NOT NULL DEFAULT 0 CHECK (is_senior IN (0, 1)),
    joined_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS items (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('ASSIGNMENT', 'EXAM', 'OPPORTUNITY', 'EVENT')),
    source TEXT NOT NULL CHECK (source IN ('TAISP', 'NHC', 'NTU', 'PERSONAL')),
    deadline TEXT,  -- NULL means the deadline is unknown.
    details TEXT NOT NULL DEFAULT '',
    action_needed TEXT NOT NULL DEFAULT '',
    org_or_module TEXT NOT NULL DEFAULT '',
    link TEXT NOT NULL DEFAULT '',
    -- JSON array of cohort labels; db.py validates and converts the list.
    cohort_tags TEXT NOT NULL DEFAULT '[]',
    -- Optional number of slots set by the publisher. Informational only: /browse shows
    -- an "Oversubscribed" warning, but saving is never blocked. Older bot.db files get
    -- this column added automatically by db._connect().
    quota INTEGER CHECK (quota IS NULL OR quota >= 1),
    is_public INTEGER NOT NULL DEFAULT 0 CHECK (is_public IN (0, 1)),
    owner_id INTEGER NOT NULL REFERENCES users(telegram_id),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    -- Assignments and personal-source items stay out of the public repository.
    CHECK (is_public = 0 OR (kind <> 'ASSIGNMENT' AND source <> 'PERSONAL'))
);

-- One item can have many savers. The paired key prevents duplicate saves.
-- db.py inserts the owner's save when it creates an item.
-- source_chat_id / source_message_id: the user's own Telegram message (forward,
-- pasted text or screenshot) this save came from, for the "📎 Original" button.
-- NULL when there is none (accepted from /browse, demo seed). Older bot.db files
-- get these two columns added automatically by db._connect().
CREATE TABLE IF NOT EXISTS user_items (
    telegram_id INTEGER NOT NULL REFERENCES users(telegram_id),
    item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    saved_at TEXT NOT NULL,
    source_chat_id INTEGER,
    source_message_id INTEGER,
    PRIMARY KEY (telegram_id, item_id)
);

CREATE TABLE IF NOT EXISTS change_log (
    id INTEGER PRIMARY KEY,
    item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    field_name TEXT NOT NULL,
    -- db.py serializes values, including missing dates, into strings.
    old_value TEXT NOT NULL,
    new_value TEXT NOT NULL,
    changed_by INTEGER NOT NULL REFERENCES users(telegram_id),
    changed_at TEXT NOT NULL
);

-- Extra planning metadata. cohort_tags remains the Item's audience list;
-- stage describes preparation for that cohort and is supplied by seed.py.
CREATE TABLE IF NOT EXISTS cohort_events (
    item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    cohort TEXT NOT NULL CHECK (cohort IN ('Y1', 'Y2', 'Y3', 'Y4')),
    stage TEXT NOT NULL,
    PRIMARY KEY (item_id, cohort)
);

-- Being linked and opting in as a senior are separate requirements.
-- seniors_for() must also check users.is_senior before returning a senior.
CREATE TABLE IF NOT EXISTS senior_links (
    senior_id INTEGER NOT NULL REFERENCES users(telegram_id),
    item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    PRIMARY KEY (senior_id, item_id)
);

CREATE TABLE IF NOT EXISTS senior_pings (
    id INTEGER PRIMARY KEY,
    from_id INTEGER NOT NULL REFERENCES users(telegram_id),
    senior_id INTEGER NOT NULL REFERENCES users(telegram_id),
    item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    question TEXT NOT NULL,
    sent_at TEXT NOT NULL
);

-- Anonymous to participants, not to the operator: routing IDs stay in SQLite.
-- AUTOINCREMENT prevents old Telegram buttons from pointing at a new thread
-- after a demo reset. Deleting an opportunity does not erase an existing chat.
CREATE TABLE IF NOT EXISTS advice_threads (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id INTEGER REFERENCES items(id) ON DELETE SET NULL,
    item_title TEXT NOT NULL,
    junior_id INTEGER NOT NULL REFERENCES users(telegram_id) ON DELETE CASCADE,
    senior_id INTEGER NOT NULL REFERENCES users(telegram_id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    closed_at TEXT,
    CHECK (junior_id <> senior_id)
);

CREATE TABLE IF NOT EXISTS advice_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    thread_id INTEGER NOT NULL REFERENCES advice_threads(id) ON DELETE CASCADE,
    sender_id INTEGER NOT NULL REFERENCES users(telegram_id) ON DELETE CASCADE,
    recipient_id INTEGER NOT NULL REFERENCES users(telegram_id) ON DELETE CASCADE,
    body TEXT NOT NULL,
    created_at TEXT NOT NULL,
    delivered_at TEXT,
    telegram_message_id INTEGER,
    receipt_message_id INTEGER
);

CREATE INDEX IF NOT EXISTS idx_advice_recipient_message
    ON advice_messages(recipient_id, telegram_message_id);
CREATE INDEX IF NOT EXISTS idx_advice_sender_receipt
    ON advice_messages(sender_id, receipt_message_id);

-- Every bot prompt/receipt in the private conversation is a valid native Reply
-- target, including after restart and after the conversation has closed.
CREATE TABLE IF NOT EXISTS advice_routes (
    telegram_id INTEGER NOT NULL REFERENCES users(telegram_id) ON DELETE CASCADE,
    telegram_message_id INTEGER NOT NULL,
    thread_id INTEGER NOT NULL REFERENCES advice_threads(id) ON DELETE CASCADE,
    PRIMARY KEY (telegram_id, telegram_message_id)
);

-- A private item can only appear on its owner's list.
CREATE TRIGGER IF NOT EXISTS private_save_insert
BEFORE INSERT ON user_items
WHEN EXISTS (
    SELECT 1 FROM items
    WHERE id = NEW.item_id AND is_public = 0 AND owner_id <> NEW.telegram_id
)
BEGIN
    SELECT RAISE(ABORT, 'Private items can only be saved by their owner');
END;

CREATE TRIGGER IF NOT EXISTS private_save_update
BEFORE UPDATE OF telegram_id, item_id ON user_items
WHEN EXISTS (
    SELECT 1 FROM items
    WHERE id = NEW.item_id AND is_public = 0 AND owner_id <> NEW.telegram_id
)
BEGIN
    SELECT RAISE(ABORT, 'Private items can only be saved by their owner');
END;

-- Prevent a visibility/owner change from leaving private items on other lists.
CREATE TRIGGER IF NOT EXISTS private_item_update
BEFORE UPDATE OF is_public, owner_id ON items
WHEN NEW.is_public = 0 AND EXISTS (
    SELECT 1 FROM user_items
    WHERE item_id = NEW.id AND telegram_id <> NEW.owner_id
)
BEGIN
    SELECT RAISE(ABORT, 'Remove other savers before making an item private');
END;

-- Indexes speed up the lookups used by lists, reminders and update notices.
CREATE INDEX IF NOT EXISTS idx_items_public_deadline ON items(is_public, deadline);
CREATE INDEX IF NOT EXISTS idx_items_owner ON items(owner_id);
CREATE INDEX IF NOT EXISTS idx_user_items_item ON user_items(item_id);
CREATE INDEX IF NOT EXISTS idx_change_log_item ON change_log(item_id, changed_at, id);
CREATE INDEX IF NOT EXISTS idx_cohort_events_cohort ON cohort_events(cohort);
CREATE INDEX IF NOT EXISTS idx_senior_links_item ON senior_links(item_id);
