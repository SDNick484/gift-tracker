import sqlite3

import pytest

import db
import settings


def test_migrate_creates_every_table(con):
    names = {r["name"] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"meta", "groups", "people", "users", "occasions", "occasion_people", "gifts", "gift_recipients", "gift_givers"} <= names
    assert con.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0] == str(db.SCHEMA_VERSION)


def test_migrate_is_idempotent(con):
    db.migrate(con); db.migrate(con)
    assert con.execute("SELECT COUNT(*) FROM meta WHERE key='schema_version'").fetchone()[0] == 1


def test_foreign_keys_enforced(con):
    with pytest.raises(sqlite3.IntegrityError):
        con.execute("INSERT INTO gifts(occasion_id,title,status,created_by,created_at,updated_at) VALUES (999,'x','idea','a',0,0)")


def test_healthz_is_open_and_bare(client):
    r = client.get("/healthz")
    assert r.status_code == 200 and r.get_json() == {"ok": True, "status": "ok", "commit": None}


# ---------------------------------------------------------------- version 2: staff role, recipient detail and done
def _v1_database(path):
    """A database exactly as version 1 left it, with a gift for two people."""
    c = db.connect(str(path))
    for stmt in db._statements(db.SCHEMA):
        c.execute(stmt)
    c.execute("INSERT INTO meta VALUES ('schema_version', '1')")
    c.execute("INSERT INTO people (id, name, protected) VALUES (1, 'Ms. Avery', 0), (2, 'Mr. Diaz', 1)")
    c.execute("INSERT INTO occasions (id, name, kind, date) VALUES (1, 'Christmas 2025', 'christmas', '2025-12-19')")
    c.execute("INSERT INTO gifts (id, occasion_id, title, status, santa, created_by, created_at, updated_at) "
              "VALUES (1, 1, 'Card', 'given', 1, 'a', 0, 0)")
    c.execute("INSERT INTO gift_recipients VALUES (1, 1), (1, 2)")
    return c


def test_a_v1_database_migrates_to_v2_keeping_its_rows(tmp_path):
    c = _v1_database(tmp_path / "t.db")
    db.migrate(c)
    assert c.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0] == str(db.SCHEMA_VERSION)
    assert [tuple(r) for r in c.execute("SELECT id, name, protected, role FROM people ORDER BY id")] == [(1, "Ms. Avery", 0, None), (2, "Mr. Diaz", 1, None)]
    rows = c.execute("SELECT gift_id, person_id, detail, done FROM gift_recipients ORDER BY person_id")
    assert [tuple(r) for r in rows] == [(1, 1, None, 0), (1, 2, None, 0)]
    assert tuple(c.execute("SELECT title, santa FROM gifts").fetchone()) == ("Card", 1)
    db.migrate(c)  # safe to run again
    assert c.execute("SELECT COUNT(*) FROM gift_recipients").fetchone()[0] == 2
    assert c.execute("SELECT COUNT(*) FROM meta WHERE key='schema_version'").fetchone()[0] == 1
    c.close()


def test_the_migrated_columns_match_a_fresh_database(tmp_path, con):
    c = _v1_database(tmp_path / "t.db")
    db.migrate(c)

    def shape(conn, table):
        return [(r["name"], r["type"], r["notnull"], r["dflt_value"]) for r in conn.execute(f"PRAGMA table_info({table})")]
    for table in ("people", "gift_recipients"):
        assert shape(c, table) == shape(con, table), table
    assert ("done", "INTEGER", 1, "0") in shape(con, "gift_recipients")
    assert ("detail", "TEXT", 0, None) in shape(con, "gift_recipients")
    assert ("role", "TEXT", 0, None) in shape(con, "people")
    c.close()


def test_a_database_newer_than_the_code_is_refused(con):
    con.execute("UPDATE meta SET value = ? WHERE key = 'schema_version'", (str(db.SCHEMA_VERSION + 1),))
    with pytest.raises(RuntimeError, match="newer than this code"):
        db.migrate(con)


# ---------------------------------------------------------------- version 3: locations, addresses, order fields
GIFT_V3_COLUMNS = ("seller", "order_number", "ship_to_id", "ship_elsewhere_ok", "eta", "arrived_on", "ordered_by", "location_id")


def _v2_database(path):
    """A database exactly as version 2 left it: a gift for one person, with a detail and a done flag."""
    c = db.connect(str(path))
    for stmt in db._statements(db.SCHEMA):
        c.execute(stmt)
    db.MIGRATIONS[2](c)
    c.execute("INSERT INTO meta VALUES ('schema_version', '2')")
    c.execute("INSERT INTO people (id, name, role) VALUES (1, 'Ms. Avery', 'homeroom')")
    c.execute("INSERT INTO occasions (id, name, kind, date) VALUES (1, 'Christmas 2025', 'christmas', '2025-12-19')")
    c.execute("INSERT INTO gifts (id, occasion_id, title, status, santa, store, created_by, created_at, updated_at) "
              "VALUES (1, 1, 'Card', 'given', 1, 'Shop', 'a', 0, 0)")
    c.execute("INSERT INTO gift_recipients (gift_id, person_id, detail, done) VALUES (1, 1, '$35', 1)")
    return c


def test_a_v2_database_migrates_to_v3_keeping_its_rows(tmp_path):
    c = _v2_database(tmp_path / "t.db")
    db.migrate(c)
    assert db.SCHEMA_VERSION >= 3
    assert c.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0] == str(db.SCHEMA_VERSION)
    row = c.execute(f"SELECT title, status, santa, store, {', '.join(GIFT_V3_COLUMNS)} FROM gifts").fetchone()
    assert tuple(row) == ("Card", "given", 1, "Shop", None, None, None, 0, None, None, None, None)
    assert [tuple(r) for r in c.execute("SELECT gift_id, person_id, detail, done FROM gift_recipients")] == [(1, 1, "$35", 1)]
    assert tuple(c.execute("SELECT name, role FROM people").fetchone()) == ("Ms. Avery", "homeroom")
    assert [tuple(r) for r in c.execute("SELECT label, is_home FROM addresses")] == [("Home", 1)]
    assert c.execute("SELECT COUNT(*) FROM locations").fetchone()[0] == 0
    db.migrate(c)  # safe to run again: still one home address, one version row
    assert c.execute("SELECT COUNT(*) FROM addresses").fetchone()[0] == 1
    assert c.execute("SELECT COUNT(*) FROM meta WHERE key='schema_version'").fetchone()[0] == 1
    c.close()


def _shape(conn, table):
    return [(r["name"], r["type"], r["notnull"], r["dflt_value"]) for r in conn.execute(f"PRAGMA table_info({table})")]


def test_a_fresh_database_has_the_v3_tables_and_columns(con):
    assert [r[0] for r in con.execute("SELECT name FROM pragma_table_info('locations')")] == ["id", "parent_id", "name", "sort_order"]
    assert [r[0] for r in con.execute("SELECT name FROM pragma_table_info('addresses')")] == ["id", "label", "is_home"]
    cols = {name: (type_, notnull, default) for name, type_, notnull, default in _shape(con, "gifts")}
    assert all(c in cols for c in GIFT_V3_COLUMNS)
    assert cols["ship_elsewhere_ok"] == ("INTEGER", 1, "0")
    assert cols["eta"] == ("TEXT", 0, None)
    assert [tuple(r) for r in con.execute("SELECT label, is_home FROM addresses")] == [("Home", 1)]


def test_the_migrated_tables_match_a_fresh_database(tmp_path, con):
    c = _v2_database(tmp_path / "t.db")
    db.migrate(c)
    for table in ("gifts", "locations", "addresses"):
        assert _shape(c, table) == _shape(con, table), table
    c.close()


def test_a_second_home_address_is_refused_by_the_database(con):
    with pytest.raises(sqlite3.IntegrityError):
        con.execute("INSERT INTO addresses (label, is_home) VALUES ('Other', 1)")
    con.execute("INSERT INTO addresses (label, is_home) VALUES ('Other', 0)")
    con.execute("INSERT INTO addresses (label, is_home) VALUES ('Another', 0)")


def _gift_in(con, location_id):
    con.execute("INSERT INTO occasions (id, name, kind, date) VALUES (1, 'X', 'christmas', '2026-12-25')")
    con.execute("INSERT INTO gifts (id, occasion_id, title, status, location_id, created_by, created_at, updated_at) "
                "VALUES (1, 1, 'Camera', 'arrived', ?, 'a', 0, 0)", (location_id,))


def test_deleting_a_location_unplaces_its_gifts_and_keeps_them(con):
    con.execute("INSERT INTO locations (id, name) VALUES (1, 'Garage')")
    _gift_in(con, 1)
    con.execute("DELETE FROM locations WHERE id = 1")
    assert [tuple(r) for r in con.execute("SELECT title, location_id FROM gifts")] == [("Camera", None)]


def test_deleting_a_location_deletes_its_sub_locations(con):
    con.execute("INSERT INTO locations (id, parent_id, name) VALUES (1, NULL, 'Garage'), (2, 1, 'Top shelf'), (3, 2, 'Blue bin')")
    con.execute("DELETE FROM locations WHERE id = 1")
    assert con.execute("SELECT COUNT(*) FROM locations").fetchone()[0] == 0


# ---------------------------------------------------------------- version 4: api tokens and agent notes
def _v3_database(path):
    """A database exactly as version 3 left it: an ordered gift with its order fields."""
    c = db.connect(str(path))
    for stmt in db._statements(db.SCHEMA):
        c.execute(stmt)
    db.MIGRATIONS[2](c)
    db.MIGRATIONS[3](c)
    c.execute("INSERT INTO meta VALUES ('schema_version', '3')")
    c.execute("INSERT INTO people (id, name) VALUES (1, 'Jordan')")
    c.execute("INSERT INTO occasions (id, name, kind, date) VALUES (1, 'Christmas 2026', 'christmas', '2026-12-25')")
    c.execute("INSERT INTO gifts (id, occasion_id, title, status, seller, ship_to_id, eta, ordered_by, created_by, "
              "created_at, updated_at) VALUES (1, 1, 'Card', 'ordered', 'Shop', 1, '2026-12-09', 'Alex', 'a', 0, 0)")
    c.execute("INSERT INTO gift_recipients (gift_id, person_id) VALUES (1, 1)")
    return c


def test_a_v3_database_migrates_to_v4_keeping_its_rows(tmp_path):
    c = _v3_database(tmp_path / "t.db")
    db.migrate(c)
    assert c.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0] == str(db.SCHEMA_VERSION)
    assert db.SCHEMA_VERSION >= 4
    assert tuple(c.execute("SELECT title, status, seller, ship_to_id, eta, ordered_by FROM gifts").fetchone()) == \
        ("Card", "ordered", "Shop", 1, "2026-12-09", "Alex")
    assert [tuple(r) for r in c.execute("SELECT label, is_home FROM addresses")] == [("Home", 1)]
    assert c.execute("SELECT COUNT(*) FROM api_tokens").fetchone()[0] == 0
    assert c.execute("SELECT COUNT(*) FROM gift_agent_log").fetchone()[0] == 0
    db.migrate(c)  # again: nothing changes
    assert c.execute("SELECT COUNT(*) FROM meta WHERE key='schema_version'").fetchone()[0] == 1
    assert c.execute("SELECT COUNT(*) FROM gifts").fetchone()[0] == 1
    c.close()


def test_a_fresh_database_has_the_v4_tables(con):
    assert [r[0] for r in con.execute("SELECT name FROM pragma_table_info('api_tokens')")] == \
        ["id", "name", "scope", "token_hash", "unlocked", "created_at", "last_used_at", "revoked_at"]
    assert [r[0] for r in con.execute("SELECT name FROM pragma_table_info('gift_agent_log')")] == \
        ["id", "gift_id", "token_id", "at", "action"]
    cols = {name: (type_, notnull, default) for name, type_, notnull, default in _shape(con, "api_tokens")}
    assert cols["unlocked"] == ("INTEGER", 1, "0")
    assert cols["last_used_at"] == ("INTEGER", 0, None) and cols["revoked_at"] == ("INTEGER", 0, None)


def test_the_migrated_v4_tables_match_a_fresh_database(tmp_path, con):
    c = _v3_database(tmp_path / "t.db")
    db.migrate(c)
    for table in ("api_tokens", "gift_agent_log"):
        assert _shape(c, table) == _shape(con, table), table
    c.close()


def _token(con, id_, name, scope="delivery", token_hash=None):
    con.execute("INSERT INTO api_tokens (id, name, scope, token_hash, created_at) VALUES (?, ?, ?, ?, 0)",
                (id_, name, scope, token_hash or f"hash-{id_}"))


def test_token_names_hashes_and_scopes_are_constrained(con):
    _token(con, 1, "Shipping")
    with pytest.raises(sqlite3.IntegrityError):
        _token(con, 2, "Shipping")                       # a name is taken for good
    with pytest.raises(sqlite3.IntegrityError):
        _token(con, 3, "Other", token_hash="hash-1")     # a hash is unique
    with pytest.raises(sqlite3.IntegrityError):
        _token(con, 4, "Admin", scope="admin")
    assert [tuple(r) for r in con.execute("SELECT id, name, scope, unlocked FROM api_tokens")] == [(1, "Shipping", "delivery", 0)]


def test_deleting_a_gift_deletes_its_agent_notes(con):
    _token(con, 1, "Shipping")
    _gift_in(con, None)
    con.execute("INSERT INTO gift_agent_log (gift_id, token_id, at, action) VALUES (1, 1, 0, 'status: arrived')")
    with pytest.raises(sqlite3.IntegrityError):
        con.execute("INSERT INTO gift_agent_log (gift_id, token_id, at, action) VALUES (1, 99, 0, 'x')")
    con.execute("DELETE FROM gifts WHERE id = 1")
    assert con.execute("SELECT COUNT(*) FROM gift_agent_log").fetchone()[0] == 0
    assert con.execute("SELECT COUNT(*) FROM api_tokens").fetchone()[0] == 1


# ---------------------------------------------------------------- version 5: gift exchanges
def _v4_database(path):
    """A database exactly as version 4 left it: an ordered gift."""
    c = db.connect(str(path))
    for stmt in db._statements(db.SCHEMA):
        c.execute(stmt)
    for version in (2, 3, 4):
        db.MIGRATIONS[version](c)
    c.execute("INSERT INTO meta VALUES ('schema_version', '4')")
    c.execute("INSERT INTO people (id, name) VALUES (1, 'Jordan')")
    c.execute("INSERT INTO occasions (id, name, kind, date) VALUES (1, 'Christmas 2026', 'christmas', '2026-12-25')")
    c.execute("INSERT INTO gifts (id, occasion_id, title, status, seller, created_by, created_at, updated_at) "
              "VALUES (1, 1, 'Card', 'ordered', 'Shop', 'a', 0, 0)")
    c.execute("INSERT INTO gift_recipients (gift_id, person_id) VALUES (1, 1)")
    return c


def test_a_v4_database_migrates_to_v5_keeping_its_rows(tmp_path):
    c = _v4_database(tmp_path / "t.db")
    db.migrate(c)
    assert db.SCHEMA_VERSION >= 5
    assert c.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0] == str(db.SCHEMA_VERSION)
    assert tuple(c.execute("SELECT title, status, seller, exchange_id FROM gifts").fetchone()) == ("Card", "ordered", "Shop", None)
    assert [tuple(r) for r in c.execute("SELECT gift_id, person_id FROM gift_recipients")] == [(1, 1)]
    assert c.execute("SELECT COUNT(*) FROM exchanges").fetchone()[0] == 0
    assert c.execute("SELECT COUNT(*) FROM exchange_draws").fetchone()[0] == 0
    db.migrate(c)  # again: nothing changes
    assert c.execute("SELECT COUNT(*) FROM meta WHERE key='schema_version'").fetchone()[0] == 1
    assert c.execute("SELECT COUNT(*) FROM gifts").fetchone()[0] == 1
    c.close()


def test_a_fresh_database_has_the_v5_tables(con):
    assert [r[0] for r in con.execute("SELECT name FROM pragma_table_info('exchanges')")] == \
        ["id", "occasion_id", "name", "budget_cents", "date"]
    assert [r[0] for r in con.execute("SELECT name FROM pragma_table_info('exchange_draws')")] == \
        ["exchange_id", "drawer_id", "recipient_id"]
    cols = {name: (type_, notnull, default) for name, type_, notnull, default in _shape(con, "gifts")}
    assert cols["exchange_id"] == ("INTEGER", 0, None)


def test_the_v5_migrated_tables_match_a_fresh_database(tmp_path, con):
    c = _v4_database(tmp_path / "t.db")
    db.migrate(c)
    for table in ("gifts", "exchanges", "exchange_draws"):
        assert _shape(c, table) == _shape(con, table), table
    c.close()


def _exchange_world(con):
    con.execute("INSERT INTO people (id, name) VALUES (101, 'Casey'), (102, 'Jordan')")
    con.execute("INSERT INTO occasions (id, name, kind, date) VALUES (1, 'X', 'christmas', '2026-12-25')")
    con.execute("INSERT INTO exchanges (id, occasion_id, name, budget_cents) VALUES (1, 1, 'Secret Santa', 2500)")
    con.execute("INSERT INTO exchange_draws (exchange_id, drawer_id, recipient_id) VALUES (1, 101, 102)")


def test_a_drawer_has_one_draw_per_exchange(con):
    _exchange_world(con)
    with pytest.raises(sqlite3.IntegrityError):
        con.execute("INSERT INTO exchange_draws (exchange_id, drawer_id, recipient_id) VALUES (1, 101, 102)")


def test_deleting_an_exchange_deletes_its_draws_but_not_while_a_gift_uses_it(con):
    _exchange_world(con)
    con.execute("INSERT INTO gifts (id, occasion_id, title, status, exchange_id, created_by, created_at, updated_at) "
                "VALUES (1, 1, 'Mug', 'idea', 1, 'a', 0, 0)")
    with pytest.raises(sqlite3.IntegrityError):
        con.execute("DELETE FROM exchanges WHERE id = 1")
    con.execute("DELETE FROM gifts WHERE id = 1")
    con.execute("DELETE FROM exchanges WHERE id = 1")
    assert con.execute("SELECT COUNT(*) FROM exchange_draws").fetchone()[0] == 0


def test_deleting_an_occasion_deletes_its_exchanges_draws_and_gifts(con):
    _exchange_world(con)
    con.execute("INSERT INTO gifts (id, occasion_id, title, status, exchange_id, created_by, created_at, updated_at) "
                "VALUES (1, 1, 'Mug', 'idea', 1, 'a', 0, 0)")
    con.execute("DELETE FROM occasions WHERE id = 1")
    for table in ("exchanges", "exchange_draws", "gifts"):
        assert con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0, table


# ---------------------------------------------------------------- version 6: the wishlist link
def _v5_database(path):
    """A database exactly as version 5 left it: a gift already carrying a wishlist item id (the v1 column)."""
    c = db.connect(str(path))
    for stmt in db._statements(db.SCHEMA):
        c.execute(stmt)
    for version in (2, 3, 4, 5):
        db.MIGRATIONS[version](c)
    c.execute("INSERT INTO meta VALUES ('schema_version', '5')")
    c.execute("INSERT INTO people (id, name, wishlist_person_id) VALUES (1, 'Kid 1', 3)")
    c.execute("INSERT INTO occasions (id, name, kind, date) VALUES (1, 'Christmas 2026', 'christmas', '2026-12-25')")
    c.execute("INSERT INTO gifts (id, occasion_id, title, status, wishlist_item_id, created_by, created_at, updated_at) "
              "VALUES (1, 1, 'Card', 'decided', 7, 'a', 0, 0)")
    c.execute("INSERT INTO gift_recipients (gift_id, person_id) VALUES (1, 1)")
    return c


def test_a_v5_database_migrates_to_v6_keeping_its_rows(tmp_path):
    c = _v5_database(tmp_path / "t.db")
    db.migrate(c)
    assert db.SCHEMA_VERSION >= 6
    assert c.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0] == str(db.SCHEMA_VERSION)
    assert tuple(c.execute("SELECT title, wishlist_item_id FROM gifts").fetchone()) == ("Card", 7)
    assert tuple(c.execute("SELECT name, wishlist_person_id FROM people").fetchone()) == ("Kid 1", 3)
    assert c.execute("SELECT COUNT(*) FROM wishlist_cache").fetchone()[0] == 0
    assert c.execute("SELECT COUNT(*) FROM wishlist_aliases").fetchone()[0] == 0
    db.migrate(c)  # again: nothing changes
    assert c.execute("SELECT COUNT(*) FROM meta WHERE key='schema_version'").fetchone()[0] == 1
    assert c.execute("SELECT COUNT(*) FROM gifts").fetchone()[0] == 1
    c.close()


def test_a_fresh_database_has_the_v6_tables(con):
    assert [r[0] for r in con.execute("SELECT name FROM pragma_table_info('wishlist_cache')")] == \
        ["id", "feed", "fetched_at", "failed_at"]
    assert [r[0] for r in con.execute("SELECT name FROM pragma_table_info('wishlist_aliases')")] == \
        ["id", "kind", "value", "person_id"]


def test_the_v6_migrated_tables_match_a_fresh_database(tmp_path, con):
    c = _v5_database(tmp_path / "t.db")
    db.migrate(c)
    for table in ("gifts", "wishlist_cache", "wishlist_aliases"):
        assert _shape(c, table) == _shape(con, table), table
    index = "SELECT sql FROM sqlite_master WHERE name = 'gifts_wishlist_item'"
    assert c.execute(index).fetchone()[0] == con.execute(index).fetchone()[0]
    c.close()


def test_one_gift_per_wish_and_any_number_without_one(con):
    con.execute("INSERT INTO occasions (id, name, kind, date) VALUES (1, 'X', 'christmas', '2026-12-25')")
    insert = ("INSERT INTO gifts (occasion_id, title, status, wishlist_item_id, created_by, created_at, updated_at) "
              "VALUES (1, 'G', 'idea', ?, 'a', 0, 0)")
    con.execute(insert, (7,))
    with pytest.raises(sqlite3.IntegrityError):
        con.execute(insert, (7,))
    con.execute(insert, (None,))
    con.execute(insert, (None,))
    assert con.execute("SELECT COUNT(*) FROM gifts").fetchone()[0] == 3


def test_the_cache_has_one_row_and_aliases_are_unique_and_cascade(con):
    con.execute("INSERT INTO wishlist_cache (id, feed, fetched_at) VALUES (1, '{}', 0)")
    with pytest.raises(sqlite3.IntegrityError):
        con.execute("INSERT INTO wishlist_cache (id, feed, fetched_at) VALUES (2, '{}', 0)")
    con.execute("INSERT INTO people (id, name) VALUES (101, 'Casey')")
    con.execute("INSERT INTO wishlist_aliases (kind, value, person_id) VALUES ('name', 'grandma pat', 101)")
    con.execute("INSERT INTO wishlist_aliases (kind, value, person_id) VALUES ('email', 'grandma pat', 101)")
    with pytest.raises(sqlite3.IntegrityError):
        con.execute("INSERT INTO wishlist_aliases (kind, value, person_id) VALUES ('name', 'grandma pat', 101)")
    with pytest.raises(sqlite3.IntegrityError):
        con.execute("INSERT INTO wishlist_aliases (kind, value, person_id) VALUES ('phone', 'x', 101)")
    con.execute("DELETE FROM people WHERE id = 101")
    assert con.execute("SELECT COUNT(*) FROM wishlist_aliases").fetchone()[0] == 0


# ---------------------------------------------------------------- version 8: ideas and typed givers
def _v7_database(path):
    """A database exactly as version 7 left it, with one gift."""
    c = db.connect(str(path))
    for stmt in db._statements(db.SCHEMA):
        c.execute(stmt)
    for version in (2, 3, 4, 5, 6, 7):
        db.MIGRATIONS[version](c)
    c.execute("INSERT INTO meta VALUES ('schema_version', '7')")
    c.execute("INSERT INTO people (id, name) VALUES (1, 'Kid 1')")
    c.execute("INSERT INTO occasions (id, name, kind, date) VALUES (1, 'Christmas 2026', 'christmas', '2026-12-25')")
    c.execute("INSERT INTO gifts (id, occasion_id, title, status, created_by, created_at, updated_at) "
              "VALUES (1, 1, 'Card', 'decided', 'a', 0, 0)")
    c.execute("INSERT INTO gift_recipients (gift_id, person_id) VALUES (1, 1)")
    return c


def test_v7_database_migrates_to_v8_keeping_rows(tmp_path):
    c = _v7_database(tmp_path / "t.db")
    before = tuple(c.execute("SELECT id, occasion_id, title, status, created_by FROM gifts").fetchone())
    db.migrate(c)
    assert db.SCHEMA_VERSION >= 8
    assert c.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0] == str(db.SCHEMA_VERSION)
    row = c.execute("SELECT id, occasion_id, title, status, created_by, giver_name FROM gifts").fetchone()
    assert tuple(row)[:5] == before and row["giver_name"] is None
    assert c.execute("SELECT COUNT(*) FROM ideas").fetchone()[0] == 0
    assert c.execute("SELECT COUNT(*) FROM idea_people").fetchone()[0] == 0
    db.migrate(c)  # again: nothing changes
    assert c.execute("SELECT COUNT(*) FROM gifts").fetchone()[0] == 1
    c.close()


def test_the_v8_migrated_tables_match_a_fresh_database(tmp_path, con):
    c = _v7_database(tmp_path / "t.db")
    db.migrate(c)
    for table in ("gifts", "ideas", "idea_people"):
        assert _shape(c, table) == _shape(con, table), table
    for index in ("ideas_wishlist_item", "idea_people_gift"):
        sql = f"SELECT sql FROM sqlite_master WHERE name = '{index}'"
        assert c.execute(sql).fetchone()[0] == con.execute(sql).fetchone()[0]
    c.close()


def _idea(con, wish=None, title="Mug"):
    return con.execute("INSERT INTO ideas (title, wishlist_item_id, created_by, created_at, updated_at) "
                       "VALUES (?, ?, 'a', 0, 0)", (title, wish)).lastrowid


def test_idea_people_gift_set_null_on_gift_delete(con):
    con.execute("INSERT INTO people (id, name) VALUES (101, 'Casey')")
    con.execute("INSERT INTO occasions (id, name, kind, date) VALUES (1, 'X', 'christmas', '2026-12-25')")
    con.execute("INSERT INTO gifts (id, occasion_id, title, status, created_by, created_at, updated_at) "
                "VALUES (1, 1, 'G', 'idea', 'a', 0, 0)")
    idea = _idea(con)
    con.execute("INSERT INTO idea_people (idea_id, person_id, gift_id) VALUES (?, 101, 1)", (idea,))
    con.execute("DELETE FROM gifts WHERE id = 1")
    assert con.execute("SELECT gift_id FROM idea_people").fetchone()[0] is None
    assert con.execute("SELECT COUNT(*) FROM idea_people").fetchone()[0] == 1


def test_deleting_an_idea_deletes_its_tags_and_a_tag_is_unique_per_person(con):
    con.execute("INSERT INTO people (id, name) VALUES (101, 'Casey')")
    idea = _idea(con)
    con.execute("INSERT INTO idea_people (idea_id, person_id) VALUES (?, 101)", (idea,))
    with pytest.raises(sqlite3.IntegrityError):
        con.execute("INSERT INTO idea_people (idea_id, person_id) VALUES (?, 101)", (idea,))
    con.execute("DELETE FROM ideas WHERE id = ?", (idea,))
    assert con.execute("SELECT COUNT(*) FROM idea_people").fetchone()[0] == 0


def test_ideas_one_per_wish(con):
    _idea(con, wish=7)
    with pytest.raises(sqlite3.IntegrityError):
        _idea(con, wish=7)
    _idea(con)
    _idea(con)  # any number without a wish
    assert con.execute("SELECT COUNT(*) FROM ideas").fetchone()[0] == 3
    assert con.execute("SELECT share FROM ideas").fetchone()[0] == 0


# ---------------------------------------------------------------- version 9: old ideas become ideas
def _v8_database(path):
    """A database exactly as version 8 left it: two people, a current and an archived occasion."""
    c = db.connect(str(path))
    for stmt in db._statements(db.SCHEMA):
        c.execute(stmt)
    for version in range(2, 9):
        db.MIGRATIONS[version](c)
    c.execute("INSERT INTO meta VALUES ('schema_version', '8')")
    c.execute("INSERT INTO people (id, name) VALUES (1, 'Kid 1')")
    c.execute("INSERT INTO people (id, name) VALUES (2, 'Jordan')")
    c.execute("INSERT INTO occasions (id, name, kind, date) VALUES (1, 'Christmas 2026', 'christmas', '2026-12-25')")
    c.execute("INSERT INTO occasions (id, name, kind, date, archived) VALUES (2, 'Christmas 2025', 'christmas', '2025-12-25', 1)")
    return c


def _old_gift(c, gid, title, to, *, occasion=1, status="idea", giver=None, name=None, wish=None):
    c.execute("INSERT INTO gifts (id, occasion_id, title, status, url, store, price_cents, notes, wishlist_item_id, "
              "giver_name, created_by, created_at, updated_at) VALUES (?, ?, ?, ?, 'https://example.com/x', 'Shop', "
              "1250, 'note', ?, ?, 'alex@example.com', 5, 6)", (gid, occasion, title, status, wish, name))
    c.executemany("INSERT INTO gift_recipients (gift_id, person_id) VALUES (?, ?)", [(gid, p) for p in to])
    if giver:
        c.execute("INSERT INTO gift_givers (gift_id, person_id) VALUES (?, ?)", (gid, giver))


def test_v9_turns_old_idea_gifts_into_ideas(tmp_path):
    c = _v8_database(tmp_path / "t.db")
    _old_gift(c, 1, "Books", [1, 2], wish=None)
    _old_gift(c, 2, "Wish", [1], wish=7)
    _old_gift(c, 3, "Given", [1], giver=2)
    _old_gift(c, 4, "Named", [1], name="Aunt Jo")
    _old_gift(c, 5, "Decided", [1], status="decided")
    _old_gift(c, 6, "Archived", [1], occasion=2)
    _old_gift(c, 7, "Shared wish", [1, 2], wish=8)
    _old_gift(c, 8, "Taken", [1])
    taken_from = _idea(c, title="Source")
    c.execute("INSERT INTO idea_people (idea_id, person_id, gift_id) VALUES (?, 1, 8)", (taken_from,))
    db.migrate(c)
    assert [r[0] for r in c.execute("SELECT id FROM gifts ORDER BY id")] == [3, 4, 5, 6, 7, 8]
    made = [tuple(r) for r in c.execute("SELECT title, url, store, price_cents, notes, share, wishlist_item_id, created_by, "
                                        "created_at, updated_at FROM ideas WHERE id != ? ORDER BY id", (taken_from,))]
    assert made == [("Books", "https://example.com/x", "Shop", 1250, "note", 0, None, "alex@example.com", 5, 6),
                    ("Wish", "https://example.com/x", "Shop", 1250, "note", 0, 7, "alex@example.com", 5, 6)]
    tags = [tuple(r) for r in c.execute("SELECT i.title, ip.person_id, ip.gift_id FROM idea_people ip JOIN ideas i "
                                        "ON i.id = ip.idea_id ORDER BY i.id, ip.person_id")]
    assert tags == [("Source", 1, 8), ("Books", 1, None), ("Books", 2, None), ("Wish", 1, None)]
    db.migrate(c)  # again: nothing changes
    assert c.execute("SELECT COUNT(*) FROM ideas").fetchone()[0] == 3
    c.close()


def test_v9_leaves_a_school_database_alone(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "MODE", "school")
    c = _v8_database(tmp_path / "t.db")
    _old_gift(c, 1, "Mug", [1])
    db.migrate(c)
    assert c.execute("SELECT COUNT(*) FROM gifts").fetchone()[0] == 1
    assert c.execute("SELECT COUNT(*) FROM ideas").fetchone()[0] == 0
    c.close()
