"""The SQLite schema, connections and migrate().

Connections run in autocommit mode (isolation_level=None): a single statement commits on its own, and anything
that must be atomic runs inside `with transaction(con):`. Every schema change adds a step to MIGRATIONS and bumps
SCHEMA_VERSION; migrate() is idempotent and runs at every start, so the host never needs a manual DB step."""
import sqlite3
from contextlib import contextmanager

SCHEMA_VERSION = 10

# Version 1. Statements are separated by ";" and contain none themselves (no triggers): see _statements().
SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS groups (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, sort_order INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS people (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, group_id INTEGER REFERENCES groups(id) ON DELETE SET NULL,
  household TEXT, color TEXT, protected INTEGER NOT NULL DEFAULT 0, active INTEGER NOT NULL DEFAULT 1,
  wishlist_person_id INTEGER, notes TEXT, sort_order INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS users (
  email TEXT PRIMARY KEY, person_id INTEGER NOT NULL REFERENCES people(id),
  pin_hash BLOB, pin_salt BLOB, pin_fails INTEGER NOT NULL DEFAULT 0, pin_locked_until INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS occasions (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL CHECK (kind IN ('christmas','birthday','graduation','other')),
  date TEXT NOT NULL, archived INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS occasion_people (
  occasion_id INTEGER NOT NULL REFERENCES occasions(id) ON DELETE CASCADE,
  person_id INTEGER NOT NULL REFERENCES people(id) ON DELETE CASCADE,
  plan TEXT NOT NULL DEFAULT 'individual' CHECK (plan IN ('individual','joint','exchange','skip')),
  budget_cents INTEGER, PRIMARY KEY (occasion_id, person_id));
CREATE TABLE IF NOT EXISTS gifts (
  id INTEGER PRIMARY KEY, occasion_id INTEGER NOT NULL REFERENCES occasions(id) ON DELETE CASCADE,
  title TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('idea','decided','ordered','arrived','wrapped','given','told','confirmed')),
  santa INTEGER NOT NULL DEFAULT 0, url TEXT, store TEXT, price_cents INTEGER, notes TEXT,
  wishlist_item_id INTEGER, told_at TEXT, created_by TEXT NOT NULL, created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS gift_recipients (gift_id INTEGER NOT NULL REFERENCES gifts(id) ON DELETE CASCADE,
  person_id INTEGER NOT NULL REFERENCES people(id), PRIMARY KEY (gift_id, person_id));
CREATE TABLE IF NOT EXISTS gift_givers (gift_id INTEGER NOT NULL REFERENCES gifts(id) ON DELETE CASCADE,
  person_id INTEGER NOT NULL REFERENCES people(id), PRIMARY KEY (gift_id, person_id));
CREATE INDEX IF NOT EXISTS gifts_occasion ON gifts(occasion_id);
CREATE INDEX IF NOT EXISTS gift_recipients_person ON gift_recipients(person_id);
"""


def _statements(script):
    # Not executescript(): it commits any open transaction first, which would split a migration in two.
    return [s.strip() for s in script.split(";") if s.strip()]


def connect(path):
    con = sqlite3.connect(path, timeout=10, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.execute("PRAGMA busy_timeout = 10000")
    con.execute("PRAGMA journal_mode = WAL")
    return con


@contextmanager
def transaction(con, mode="IMMEDIATE"):
    """BEGIN IMMEDIATE ... COMMIT, or ROLLBACK if the block raises."""
    con.execute(f"BEGIN {mode}")
    try:
        yield con
    except BaseException:
        con.execute("ROLLBACK")
        raise
    con.execute("COMMIT")


def _version(con):
    if not con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='meta'").fetchone():
        return 0
    row = con.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
    return int(row[0]) if row else 0


def _to_v1(con):
    for stmt in _statements(SCHEMA):
        con.execute(stmt)


MIGRATIONS = {1: _to_v1}  # version -> step that brings version-1 up to it


# Version 2 (school mode): a staff role, and a detail and a done flag on each recipient of a group gift. Columns
# only, so existing rows keep their data and take the defaults; family instances simply never fill them.
def _to_v2(con):
    con.execute("ALTER TABLE people ADD COLUMN role TEXT")
    con.execute("ALTER TABLE gift_recipients ADD COLUMN detail TEXT")
    con.execute("ALTER TABLE gift_recipients ADD COLUMN done INTEGER NOT NULL DEFAULT 0")


MIGRATIONS[2] = _to_v2


# Version 3 (after purchase): the location tree for hiding places, the ship-to addresses (exactly one is home: a
# partial unique index allows at most one, and the migration seeds it), and the order fields and hiding place on a
# gift. Columns only on gifts, so existing rows keep their data and take the defaults. A column with a REFERENCES
# clause must default to NULL, which these do.
def _to_v3(con):
    con.execute("CREATE TABLE locations (id INTEGER PRIMARY KEY, parent_id INTEGER REFERENCES locations(id) "
                "ON DELETE CASCADE, name TEXT NOT NULL, sort_order INTEGER NOT NULL DEFAULT 0)")
    con.execute("CREATE INDEX locations_parent ON locations(parent_id)")
    con.execute("CREATE TABLE addresses (id INTEGER PRIMARY KEY, label TEXT NOT NULL, is_home INTEGER NOT NULL DEFAULT 0)")
    con.execute("CREATE UNIQUE INDEX addresses_one_home ON addresses(is_home) WHERE is_home = 1")
    con.execute("INSERT INTO addresses (label, is_home) VALUES ('Home', 1)")
    for column in ("seller TEXT", "order_number TEXT", "ship_to_id INTEGER REFERENCES addresses(id)",
                   "ship_elsewhere_ok INTEGER NOT NULL DEFAULT 0", "eta TEXT", "arrived_on TEXT", "ordered_by TEXT",
                   "location_id INTEGER REFERENCES locations(id) ON DELETE SET NULL"):
        con.execute(f"ALTER TABLE gifts ADD COLUMN {column}")


MIGRATIONS[3] = _to_v3


# Version 4 (agent API): scoped API tokens, of which only a SHA-256 hash is stored, and the note every write by a token
# leaves on the gift. A token's name stays taken after it is revoked, so the notes never name two tokens alike.
# `unlocked` marks a `full` token made to see protected gifts (agent.sees_protected).
def _to_v4(con):
    con.execute("CREATE TABLE api_tokens (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, "
                "scope TEXT NOT NULL CHECK (scope IN ('delivery','shop','full')), token_hash TEXT NOT NULL UNIQUE, "
                "unlocked INTEGER NOT NULL DEFAULT 0, created_at INTEGER NOT NULL, last_used_at INTEGER, revoked_at INTEGER)")
    con.execute("CREATE TABLE gift_agent_log (id INTEGER PRIMARY KEY, "
                "gift_id INTEGER NOT NULL REFERENCES gifts(id) ON DELETE CASCADE, "
                "token_id INTEGER NOT NULL REFERENCES api_tokens(id), at INTEGER NOT NULL, action TEXT NOT NULL)")
    con.execute("CREATE INDEX gift_agent_log_gift ON gift_agent_log(gift_id)")


MIGRATIONS[4] = _to_v4


# Version 5 (gift exchanges): an exchange belongs to an occasion (name, budget, date; budget and date may be unset);
# a draw is one member of the owners' household and the person drawn, one draw per drawer; `gifts.exchange_id` links
# the gift for a draw. The link has no cascade: an exchange that gifts use cannot be deleted, so a gift is never
# silently unlinked (which, for a gift from a protected drawer, would un-hide it).
def _to_v5(con):
    con.execute("CREATE TABLE exchanges (id INTEGER PRIMARY KEY, "
                "occasion_id INTEGER NOT NULL REFERENCES occasions(id) ON DELETE CASCADE, "
                "name TEXT NOT NULL, budget_cents INTEGER, date TEXT)")
    con.execute("CREATE INDEX exchanges_occasion ON exchanges(occasion_id)")
    con.execute("CREATE TABLE exchange_draws (exchange_id INTEGER NOT NULL REFERENCES exchanges(id) ON DELETE CASCADE, "
                "drawer_id INTEGER NOT NULL REFERENCES people(id), recipient_id INTEGER NOT NULL REFERENCES people(id), "
                "PRIMARY KEY (exchange_id, drawer_id))")
    con.execute("CREATE INDEX exchange_draws_recipient ON exchange_draws(recipient_id)")
    con.execute("ALTER TABLE gifts ADD COLUMN exchange_id INTEGER REFERENCES exchanges(id)")
    con.execute("CREATE INDEX gifts_exchange ON gifts(exchange_id)")


MIGRATIONS[5] = _to_v5


# Version 6 (the wishlist link): the last good feed from the Family Wishlist with its fetch time and the time of the
# last failed fetch (one row); a wishlist email or free-text name mapped once to a person; and one gift per wish (the
# wishlist_item_id column exists since version 1, but nothing set it before this version).
def _to_v6(con):
    con.execute("CREATE TABLE wishlist_cache (id INTEGER PRIMARY KEY CHECK (id = 1), feed TEXT, "
                "fetched_at INTEGER, failed_at INTEGER)")
    con.execute("CREATE TABLE wishlist_aliases (id INTEGER PRIMARY KEY, "
                "kind TEXT NOT NULL CHECK (kind IN ('email','name')), value TEXT NOT NULL, "
                "person_id INTEGER NOT NULL REFERENCES people(id) ON DELETE CASCADE, UNIQUE (kind, value))")
    con.execute("CREATE UNIQUE INDEX gifts_wishlist_item ON gifts(wishlist_item_id) WHERE wishlist_item_id IS NOT NULL")


MIGRATIONS[6] = _to_v6


# Version 7 (owners as co-givers): data only. A gift for an exchange draw whose givers are all protected people (a child
# drew the name) becomes a gift from the drawer and every owner, on the ours track: told -> decided, confirmed ->
# arrived, given stays. Once it has an owner among its givers it no longer matches, so running it again does nothing.
def _to_v7(con):
    owners = [r[0] for r in con.execute("SELECT person_id FROM users")]
    if not owners:
        return  # no owner to add: leave the gifts as they are
    ids = [r[0] for r in con.execute(
        "SELECT g.id FROM gifts g WHERE g.exchange_id IS NOT NULL "
        "AND EXISTS (SELECT 1 FROM gift_givers x WHERE x.gift_id = g.id) "
        "AND NOT EXISTS (SELECT 1 FROM gift_givers x JOIN people p ON p.id = x.person_id "
        "WHERE x.gift_id = g.id AND p.protected = 0)")]
    for gid in ids:
        con.executemany("INSERT OR IGNORE INTO gift_givers (gift_id, person_id) VALUES (?, ?)", [(gid, o) for o in owners])
        con.execute("UPDATE gifts SET status = CASE status WHEN 'told' THEN 'decided' WHEN 'confirmed' THEN 'arrived' "
                    "ELSE status END WHERE id = ?", (gid,))


MIGRATIONS[7] = _to_v7


# Version 8 (ideas and typed givers): an idea is a gift-to-be tagged with one or more people, with no occasion, giver or
# status; `idea_people` holds one copy per tagged person, and its gift_id is set once someone takes that copy (SET NULL
# on a deleted gift reopens it). One idea per wishlist item. `gifts.giver_name` is a typed giver for someone with no
# person row; the column defaults to NULL, so existing gifts keep their data.
def _to_v8(con):
    con.execute("CREATE TABLE ideas (id INTEGER PRIMARY KEY, title TEXT NOT NULL, url TEXT, store TEXT, price_cents INTEGER, "
                "notes TEXT, share INTEGER NOT NULL DEFAULT 0, wishlist_item_id INTEGER, created_by TEXT NOT NULL, "
                "created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL)")
    con.execute("CREATE UNIQUE INDEX ideas_wishlist_item ON ideas(wishlist_item_id) WHERE wishlist_item_id IS NOT NULL")
    con.execute("CREATE TABLE idea_people (idea_id INTEGER NOT NULL REFERENCES ideas(id) ON DELETE CASCADE, "
                "person_id INTEGER NOT NULL REFERENCES people(id), "
                "gift_id INTEGER REFERENCES gifts(id) ON DELETE SET NULL, PRIMARY KEY (idea_id, person_id))")
    con.execute("CREATE INDEX idea_people_gift ON idea_people(gift_id)")
    con.execute("ALTER TABLE gifts ADD COLUMN giver_name TEXT")


MIGRATIONS[8] = _to_v8


# Version 9 (old ideas become ideas): before version 8 an idea was a gift at the `idea` status that nobody gives. Each
# such gift in an occasion that is not archived becomes an idea for its recipients (same title, link, store, price,
# notes, wish and creator; share off) and the gift is deleted, as ideas.to_idea does for one gift and under the same
# conditions: no giver and no typed name, not taken from an idea, not an exchange gift, and a wish-linked gift only
# when it is for one person. Family mode only: school mode has no ideas, and its gifts are left alone.
def _to_v9(con):
    import common  # late: common needs flask, which db.py must not need at import
    if common.is_school():
        return
    rows = con.execute(
        "SELECT g.* FROM gifts g JOIN occasions o ON o.id = g.occasion_id WHERE o.archived = 0 AND g.status = 'idea' "
        "AND g.giver_name IS NULL AND g.exchange_id IS NULL "
        "AND NOT EXISTS (SELECT 1 FROM gift_givers x WHERE x.gift_id = g.id) "
        "AND NOT EXISTS (SELECT 1 FROM idea_people ip WHERE ip.gift_id = g.id) "
        "AND (g.wishlist_item_id IS NULL OR ((SELECT COUNT(*) FROM gift_recipients r WHERE r.gift_id = g.id) = 1 "
        "AND NOT EXISTS (SELECT 1 FROM ideas i WHERE i.wishlist_item_id = g.wishlist_item_id))) ORDER BY g.id").fetchall()
    for g in rows:
        recipients = [r[0] for r in con.execute("SELECT person_id FROM gift_recipients WHERE gift_id = ?", (g["id"],))]
        if not recipients:
            continue
        con.execute("DELETE FROM gifts WHERE id = ?", (g["id"],))  # first: the idea takes over the wish link
        iid = con.execute(
            "INSERT INTO ideas (title, url, store, price_cents, notes, share, wishlist_item_id, created_by, created_at, "
            "updated_at) VALUES (?, ?, ?, ?, ?, 0, ?, ?, ?, ?)",
            (g["title"], g["url"], g["store"], g["price_cents"], g["notes"], g["wishlist_item_id"], g["created_by"],
             g["created_at"], g["updated_at"])).lastrowid
        con.executemany("INSERT INTO idea_people (idea_id, person_id) VALUES (?, ?)", [(iid, p) for p in recipients])


MIGRATIONS[9] = _to_v9


# Version 10 (gifts from the owners' household are ours): a child's gift had to be typed as a giver name, which put
# it on the theirs track. A gift with a typed name and no giver person, no exchange and no wish link (the wishlist
# cannot be told from here), in an occasion that is not archived, whose name is (trimmed, whatever the case) the
# name of exactly one person in an owner's household, gets that person as its giver and loses the name; told and
# confirmed become decided, as gifts._set_givers does for a move to the ours track. Family mode only.
def _to_v10(con):
    import common  # late: common needs flask, which db.py must not need at import
    if common.is_school():
        return
    by_name: dict[str, list[int]] = {}
    for p in con.execute("SELECT id, name FROM people WHERE household != '' AND household IN "
                         "(SELECT household FROM people WHERE id IN (SELECT person_id FROM users))"):
        by_name.setdefault(p["name"].strip().casefold(), []).append(p["id"])
    rows = con.execute(
        "SELECT g.id, g.giver_name, g.status FROM gifts g JOIN occasions o ON o.id = g.occasion_id "
        "WHERE o.archived = 0 AND g.giver_name IS NOT NULL AND g.exchange_id IS NULL AND g.wishlist_item_id IS NULL "
        "AND NOT EXISTS (SELECT 1 FROM gift_givers x WHERE x.gift_id = g.id) ORDER BY g.id").fetchall()
    for g in rows:
        match = by_name.get(g["giver_name"].strip().casefold(), [])
        if len(match) != 1:
            continue
        con.execute("INSERT INTO gift_givers (gift_id, person_id) VALUES (?, ?)", (g["id"], match[0]))
        con.execute("UPDATE gifts SET giver_name = NULL, status = ? WHERE id = ?",
                    ("decided" if g["status"] in ("told", "confirmed") else g["status"], g["id"]))


MIGRATIONS[10] = _to_v10


def migrate(con):
    """Bring the database up to SCHEMA_VERSION in one transaction. Safe to run any number of times, and from
    several processes at once (BEGIN IMMEDIATE serializes them)."""
    with transaction(con):
        current = _version(con)
        if current > SCHEMA_VERSION:
            raise RuntimeError(f"database schema {current} is newer than this code ({SCHEMA_VERSION})")
        for version in range(current + 1, SCHEMA_VERSION + 1):
            MIGRATIONS[version](con)
        con.execute("INSERT INTO meta (key, value) VALUES ('schema_version', ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (str(SCHEMA_VERSION),))
