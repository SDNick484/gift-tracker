"""Gifts from the owners' household: a giver who shares a household with an owner puts the gift on the ours track
(a child gives it, a parent pays). Santa, the wishlist and the lock keep asking about owners only. Version 10 turns
a typed giver name that names such a person into that person."""
import pytest
from conftest import auth, mk_gift, mk_person, mut

import db
import people
import settings
import wishlist


@pytest.fixture
def kid(client, ids):
    """A protected child in the owners' household (the seeded owners' household is people.US)."""
    return mk_person(client, "Robin", protected=True, household=people.US)


def gift(client, gid):
    r = client.get(f"/api/gifts/{gid}", headers=auth())
    assert r.status_code == 200, r.get_json()
    return r.get_json()


def summary_of(client, ids, person_id):
    s = client.get(f"/api/occasions/{ids.o}/summary", headers=auth()).get_json()
    return next(p for g in s["groups"] for p in g["people"] if p["id"] == person_id)


def test_household_ids_are_the_owners_and_whoever_shares_a_household_with_one(client, ids, kid, con):
    other = mk_person(client, "Morgan", household="Elsewhere")
    assert people.household_person_ids(con) == {ids.alex, ids.sam, kid}
    assert other not in people.household_person_ids(con) and ids.jordan not in people.household_person_ids(con)


def test_an_owner_with_no_household_brings_in_nobody(client, ids, con):
    con.execute("UPDATE people SET household = NULL WHERE id = ?", (ids.alex,))
    con.execute("UPDATE people SET household = '' WHERE id = ?", (ids.sam,))
    con.execute("UPDATE people SET household = '' WHERE id = ?", (ids.jordan,))
    con.commit()
    assert people.household_person_ids(con) == {ids.alex, ids.sam}


def test_a_gift_from_a_household_member_is_ours_and_counted(client, ids, kid):
    gid = mk_gift(client, ids.o, "Sweater", to=[ids.jordan], frm=[kid], price="40")
    g = gift(client, gid)
    assert (g["track"], g["status"], g["giver_ids"], g["told_at"]) == ("ours", "idea", [kid], None)
    r = client.post(f"/api/gifts/{gid}/status", json={"status": "decided"}, headers=mut())
    assert r.status_code == 200, r.get_json()
    jordan = summary_of(client, ids, ids.jordan)
    assert (jordan["spent_cents"], jordan["planned_cents"], jordan["gift_count"]) == (0, 4000, 1)
    r = client.post(f"/api/gifts/{gid}/status", json={"status": "given"}, headers=mut())
    assert r.status_code == 200, r.get_json()
    assert summary_of(client, ids, ids.jordan)["spent_cents"] == 4000


def test_a_theirs_status_is_refused_on_it(client, ids, kid):
    gid = mk_gift(client, ids.o, "Sweater", to=[ids.jordan], frm=[kid])
    assert client.post(f"/api/gifts/{gid}/status", json={"status": "told"}, headers=mut()).status_code == 400


def test_a_giver_outside_the_household_or_a_typed_name_is_still_theirs(client, ids, kid):
    assert gift(client, mk_gift(client, ids.o, "Mug", to=[ids.jordan], frm=[ids.riley]))["track"] == "theirs"
    assert gift(client, mk_gift(client, ids.o, "Mug", to=[ids.jordan], frm=[ids.kid1]))["track"] == "theirs"
    assert gift(client, mk_gift(client, ids.o, "Mug", to=[ids.jordan], giver_name="Robin"))["track"] == "theirs"


def test_santa_still_needs_an_owner(client, ids, kid, unlock):
    unlock()
    r = client.post("/api/gifts", json={"occasion_id": ids.o, "title": "Sled", "recipient_ids": [ids.jordan],
                                        "giver_ids": [kid], "santa": True}, headers=mut())
    assert r.status_code == 400 and "Santa" in r.get_json()["error"]


def test_reassigning_to_a_household_member_moves_the_gift_to_ours(client, ids, kid):
    gid = mk_gift(client, ids.o, "Sweater", to=[ids.jordan], giver_name="Robin")
    assert gift(client, gid)["status"] == "told"
    r = client.patch(f"/api/gifts/{gid}", json={"giver_ids": [kid], "giver_name": None}, headers=mut())
    assert r.status_code == 200, r.get_json()
    g = gift(client, gid)
    assert (g["track"], g["status"], g["giver_ids"], g["giver_name"]) == ("ours", "decided", [kid], None)


def test_the_wishlist_still_sees_a_household_members_gift_as_someone_elses(client, ids, kid, con):
    gid = mk_gift(client, ids.o, "Sweater", to=[ids.jordan], frm=[kid], status="given")
    assert wishlist._expected(con, gid) == (True, people.US)


def test_the_board_groups_it_with_us_and_offers_no_santa(client, ids, kid, unlock):
    unlock()
    mk_gift(client, ids.o, "Puzzle", to=[ids.kid1], frm=[kid])
    mk_gift(client, ids.o, "Bike", to=[ids.kid1], frm=[ids.alex])
    b = client.get(f"/api/occasions/{ids.o}/board/{ids.kid1}", headers=auth()).get_json()
    assert [(g["label"], g["is_us"], g["gifts"][0]["can_santa"]) for g in b["givers"]] == \
        [("Alex", True, True), ("Robin", True, False)]
    assert b["split"] == {"santa": 0, "us": 2, "others": 0}


# ---------------------------------------------------------------- version 10
def _v9_database(path):
    """A database exactly as version 9 left it: owners Alex and Sam and a child Robin in one household, Jordan
    outside it, a current and an archived occasion."""
    c = db.connect(str(path))
    for stmt in db._statements(db.SCHEMA):
        c.execute(stmt)
    for version in range(2, 10):
        db.MIGRATIONS[version](c)
    c.execute("INSERT INTO meta VALUES ('schema_version', '9')")
    for pid, name, household in ((1, "Alex", "Home"), (2, "Sam", "Home"), (3, "Robin", "Home"), (4, "Jordan", None)):
        c.execute("INSERT INTO people (id, name, household) VALUES (?, ?, ?)", (pid, name, household))
    c.execute("INSERT INTO users (email, person_id) VALUES ('alex@example.com', 1)")
    c.execute("INSERT INTO users (email, person_id) VALUES ('sam@example.com', 2)")
    c.execute("INSERT INTO occasions (id, name, kind, date) VALUES (1, 'Christmas 2026', 'christmas', '2026-12-25')")
    c.execute("INSERT INTO occasions (id, name, kind, date, archived) VALUES (2, 'Christmas 2025', 'christmas', '2025-12-25', 1)")
    return c


def _named(c, gid, name, *, status="told", occasion=1, giver=None, wish=None):
    c.execute("INSERT INTO gifts (id, occasion_id, title, status, price_cents, wishlist_item_id, giver_name, told_at, "
              "created_by, created_at, updated_at) VALUES (?, ?, 'Sweater', ?, 4000, ?, ?, '2026-12-01', "
              "'alex@example.com', 5, 6)", (gid, occasion, status, wish, name))
    c.execute("INSERT INTO gift_recipients (gift_id, person_id) VALUES (?, 4)", (gid,))
    if giver:
        c.execute("INSERT INTO gift_givers (gift_id, person_id) VALUES (?, ?)", (gid, giver))


def _state(c):
    return {r["id"]: (r["giver_name"], r["status"], r["giver"]) for r in c.execute(
        "SELECT g.id, g.giver_name, g.status, (SELECT GROUP_CONCAT(person_id) FROM gift_givers x WHERE x.gift_id = g.id) "
        "AS giver FROM gifts g")}


def test_v10_turns_a_typed_household_name_into_the_person(tmp_path):
    c = _v9_database(tmp_path / "t.db")
    _named(c, 1, "Robin")
    _named(c, 2, "  robin ", status="confirmed")
    _named(c, 3, "Robin", status="given")
    _named(c, 4, "Uncle Casey")
    _named(c, 5, "Jordan")                    # a person, but not in the owners' household
    _named(c, 6, "Robin", occasion=2)         # archived
    _named(c, 7, "Robin", wish=9)             # on the wishlist: the migration cannot tell it
    _named(c, 8, "Robin", giver=4)            # already has a giver person
    _named(c, 9, "Alex")                      # an owner is a household member too
    db.migrate(c)
    assert _state(c) == {
        1: (None, "decided", "3"), 2: (None, "decided", "3"), 3: (None, "given", "3"),
        4: ("Uncle Casey", "told", None), 5: ("Jordan", "told", None), 6: ("Robin", "told", None),
        7: ("Robin", "told", None), 8: ("Robin", "told", "4"), 9: (None, "decided", "1")}
    assert c.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0] == str(db.SCHEMA_VERSION)
    assert db.SCHEMA_VERSION >= 10
    before = _state(c)
    db.migrate(c)  # again: nothing changes
    assert _state(c) == before
    c.close()


def test_v10_leaves_a_name_two_household_members_share(tmp_path):
    c = _v9_database(tmp_path / "t.db")
    c.execute("INSERT INTO people (id, name, household) VALUES (5, 'ROBIN', 'Home')")
    _named(c, 1, "Robin")
    db.migrate(c)
    assert _state(c) == {1: ("Robin", "told", None)}
    c.close()


def test_v10_leaves_an_exchange_gift_and_a_school_database_alone(tmp_path, monkeypatch):
    c = _v9_database(tmp_path / "t.db")
    c.execute("INSERT INTO exchanges (id, occasion_id, name) VALUES (1, 1, 'Cousins')")
    _named(c, 1, "Robin")
    c.execute("UPDATE gifts SET exchange_id = 1 WHERE id = 1")
    db.migrate(c)
    assert _state(c) == {1: ("Robin", "told", None)}
    c.close()
    monkeypatch.setattr(settings, "MODE", "school")
    c = _v9_database(tmp_path / "s.db")
    _named(c, 1, "Robin")
    db.migrate(c)
    assert _state(c) == {1: ("Robin", "told", None)}
    c.close()
