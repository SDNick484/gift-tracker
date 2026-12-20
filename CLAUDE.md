# Gift Tracker: notes for Claude

A private gift planner for two owners: who each gift is for, who it is from, where it stands. Flask + SQLite,
plain ES-module frontend with no build step, gunicorn under OpenRC on an Alpine LXC, behind a Cloudflare Tunnel and
its own Cloudflare Access application. The design is `docs/superpowers/specs/2026-11-12-gift-tracker-design.md`;
the build order is `docs/superpowers/plans/2026-11-12-gift-tracker-core.md`. Do not edit either to make code fit.

## Rules that must keep holding

- Runtime dependencies must exist as Alpine `py3-*` packages: `py3-flask py3-gunicorn py3-jwt py3-cryptography`. Prefer the standard library.
- No frontend framework, bundler or npm step. Native ES modules in `static/js/`.
- No personal data in the repo: generic names (Alex, Sam, Jordan, Riley, Casey), `example.com` emails, RFC 5737 addresses. Household values live in git-ignored `deploy/deploy.env`. `tests/test_hygiene.py` enforces the emails, plus any strings in the git-ignored `tests/hygiene_denylist.txt`.
- Identity only from a verified `Cf-Access-Jwt-Assertion` whose email is in `ALLOWED_EMAILS`. No LAN role, ever. The one exception is development: `DEV_EMAIL` set, a loopback remote address, and none of `identity.CF_HEADERS` present. The installer never writes `DEV_EMAIL`.
- Every mutation needs header `X-Tracker: 1`, a JSON body, and a same-origin `Origin`.
- Privacy under the idle lock: a gift with any protected recipient is protected. While a request is locked
  (`app.unlocked()` is false) a protected gift does not exist as far as any response is concerned: `GET`, `PATCH`,
  `DELETE` and `/status` on it answer the same 404 as a missing gift; it is absent from every list, history, total,
  count and headline, including those of an unprotected co-recipient; a write that would give a gift a protected
  recipient, set Santa, unprotect a person or delete a person is 423 `{"error": "Locked", "locked": true}`. No locked
  response contains `santa`. Every query that can return gifts takes a required `unlocked` (or `include_protected`)
  and filters on `gifts.PROTECTED_SQL`; every route that takes one gift checks `gifts.visible()` first. A user
  with no PIN is always locked. `tests/test_privacy.py` walks `app.url_map` and enforces this for every `/api/` route.
- Read bodies with `json_body()` and strings with `text(data, key)`; bad shapes return 400. Never store non-finite numbers. Money is integer cents.
- Everything user-typed goes through `esc()` before `innerHTML`. CSP allows no inline scripts, no inline styles and images only from this origin. Per-person colors are set through the CSSOM (`data-color` plus `applyColors()`), never `style=""`. `tests/test_frontend.py` scans `static/js` for both.
- No gift title or person name in any `<title>`, the manifest, or a log line. Manifest name and page title are the `APP_NAME` setting, default `Ledger`.
- Schema changes go through idempotent `migrate()` and bump `SCHEMA_VERSION`. No manual DB step on the host.
- Family colors are data (`people.color`), not code.
- Commits: Conventional Commits, one logical change each, author `SDNick484 <SDNick484@users.noreply.github.com>`.
- Docs use OpenRC commands and say `vim`.
- Default port `8767`. Gunicorn binds `127.0.0.1` only.

## Changes together

- A new top-level Python module needs no installer edit: `installer/build.sh` ships every top-level `*.py` by glob, and `tests/test_installer_static.py` checks the built payload.
- A new setting goes in `settings.py`, `.env.example` and the installer's settings list.
- A schema change bumps `db.SCHEMA_VERSION` and adds a step to `db.MIGRATIONS` (which `migrate()` runs).
- A new `/api/` route must pass `tests/test_privacy.py`, which walks `app.url_map`: give a new path argument name
  a value in its `args()`. A route that shows or changes gifts filters on `gifts.PROTECTED_SQL` or checks
  `gifts.visible()`, and a board-like route takes `@unlock_required`.
- A new route of any kind stays behind the identity guard: `tests/test_identity.py` walks `app.url_map` and expects 403 from the LAN everywhere but `/healthz`.
- A new `/api/v1` route goes in the `/api/v1` block of `app.py` with its logic in `agent.py`, and must pass
  `tests/test_agent_privacy.py`, which walks every `/api/v1` rule with locked tokens of each scope: give a new path
  argument name a value in its `args()` (and in `tests/test_privacy.py`'s, which walks it too and gets 401).

## School mode (`MODE=school`)

A second instance of the same code (its own database, subdomain and Access policy): staff gifts, a `role` on each person, a `detail` and a `done` flag on each recipient of a gift, and the staff-by-gift matrix (`school.py`, `static/js/school.js`). The decisions are in `docs/superpowers/plans/2026-11-13-school-instance.md`.

- Ask `common.is_school()`, never a copy of `settings.MODE` taken at import: tests switch the mode with `monkeypatch.setattr(settings, "MODE", "school")`.
- Family mode must not change: a family response gains no key (`mode` on `/api/me` and `role` on a person exist in school mode only), and `role` in a request body is ignored there.
- A route that exists in one mode only is wrapped in `family_only` or `school_only` (under the route decorator): the other mode answers the generic 404 `{"error": "Not Found"}`. Lock, board, assign, the four location routes, `/lists/where` and the six wishlist routes are family-only; the four matrix and cell routes are school-only. `tests/test_school.py` pins both lists (`FAMILY_ONLY`, `SCHOOL_ONLY`), so a new mode-specific route is added there.
- School mode has no lock: `app.unlocked()` is true, so the lock's filtering hides nothing. What must not appear is removed at the edges: `gift_json` drops `santa` and `refuse_locked_write` answers 400 when a body names it; `people._person` reports `protected: false` and setting it true is 400. A response built any other way must go through those.
- `gifts.update` changes the recipient set; it must never delete and re-insert `gift_recipients` rows, or every edit of a group gift erases its details.
- The installer's names and paths come from the block between `# instance-begin` and `# instance-end`, and the service script is `deploy/tracker.initd` (the default install's, tracked), which the line between `# initd-begin` and `# initd-end` writes with `$NAME` in place of every lowercase `tracker` and the instance's default port. Nothing else may hard-code `/opt/tracker` or the service name; `tests/test_installer_static.py` pins the default install's names, paths, port and rendered service script.

## After purchase (order fields, hiding places, lists)

Decisions in `docs/superpowers/plans/2026-11-13-after-purchase.md`.

- Order fields (`seller, order_number, ship_to_id, ship_elsewhere_ok, eta, arrived_on`) are written by `orders.update` (or, with a status, `gifts.set_status` / `gifts.update`); a route must not write them inline. The agent API calls the same functions.
- Marking a gift ordered needs seller, ship-to and eta (`orders.require_ordered`), through `POST /status` and `PATCH` alike. `POST /api/gifts` does not enforce it. `ship_warning` is computed on read, never stored.
- Exactly one address is home (a partial unique index plus the seeded `Home` row). A location is never its own ancestor (`locations.update` refuses it).
- Every list and count in `lists.py` filters on `gifts.PROTECTED_SQL`. The location tree and the address list name no gift. Deleting an address or a location answers 409 when a gift uses it, so both deletes require the unlock (a locked caller could otherwise learn that a hidden gift uses it).
- School mode has no hiding places: gift JSON drops `location_id` and `location_path`, a body naming `location_id` is 400, the lists drop the location keys. Order fields, addresses, `/lists/pending`, `/lists/to-wrap` and `/lists/counts` work in both modes.

## Agent API and MCP server (`/api/v1`)

Decisions in `docs/superpowers/plans/2026-11-13-agent-api.md`; setup in `docs/mcp-setup.md`.

- `/api/v1` admits `Authorization: Bearer <token>` and nothing else (`agent_guard` in `app.py`): no Cloudflare
  identity, no unlock cookie, no CSRF header. Presenting nothing is the usual 403; presenting anything that is not a
  live token is 401. A token gets nothing outside `/api/v1`.
- Tokens are made, listed and revoked by an unlocked owner (`/api/tokens`, `@unlock_required`), shown once, stored
  as a SHA-256 hash (`tokens.py`). A name stays taken after revoke.
- A token is locked unless `agent.sees_protected(token)` (`full`, made with `unlocked`, family mode). A locked token
  never gets a protected gift, a protected person, a `santa` key or a hiding place: lists filter on
  `gifts.PROTECTED_SQL`, `agent.visible_row` answers the missing-gift 404, and a protected person named in a body is
  "No such person.". No scope but `full` gets `santa`, location keys, givers or `created_by`. No `/api/v1` route is
  mode-specific; school mode drops `santa` and location keys from every v1 gift.
- What each scope may read and set is the `agent.SCOPES` table. Writes go through `orders.update`,
  `gifts.set_status` and `gifts.create`, never inline SQL, and each leaves a `gift_agent_log` note with the token
  (`tokens.log_write`); the web gift JSON shows them as `agent_log`.
- The MCP server (`mcp_server.py`, `mcp_http.py`) only calls the REST API with one token and registers the tools of
  that token's scope (`SCOPE_TOOLS`). `mcp_remote.py` is a verbatim copy of mcp-server-shared's `remote.py`: do not
  edit it (`tests/test_mcp_http.py` checks its hash). The `mcp` package lives only in the MCP service's venv
  (`requirements-mcp.txt`, locally `.venv-mcp/`), never in the app's dependencies; tests that need it
  `importorskip`, and CI installs it and fails if any MCP test is skipped.
- The installer's MCP service is `$NAME-mcp`: names in the instance block, service script between `# mcp-initd-begin`
  and `# mcp-initd-end`, settings in its own `$MCP_CONF` (never in the app's `$CONF` or `settings.py`).
- Release mode (`deploy/`): ha-deploy (SDNick484/ha-deploy, docs/contract.md) deploys every green merge to `main` from
  `deploy/app.toml`. The code is then `/opt/tracker/releases/<sha>` with `/opt/tracker/current` pointing at the running
  one; both service scripts pick `current` when it exists. The manifest lists only `tracker`: the MCP service stays the
  installer's and restarts with each deploy because it `need`s `tracker`. Seeing `current`, the installer (`RELEASE=1`,
  `APP=$APP_DIR/current`) never stops, unpacks or restarts the app; it adds settings and the backup job, rewrites the MCP
  script and venv, and restarts only the MCP service. `/healthz` answers `{"ok", "status", "commit"}`: `commit` is the
  first line of `COMMIT` beside `app.py`, read per request. Keep in step (`tests/test_release.py`): `apk_packages` with
  the installer's `apk add`, and what `deploy/build.sh` ships with the installer's payload. A file a release runs must
  not be in `ignore_paths`. An installer, service script or manifest change is rehearsed by `deploy/rehearse.sh` (needs
  Docker; it tests HEAD).

## Gift exchanges

Decisions in `docs/superpowers/plans/2026-11-13-gift-exchanges.md`. Logic is in `exchanges.py`; routes are `/api/occasions/<id>/exchanges` and `/api/exchanges/...` (no agent API or MCP tool: `agent.create_gift` refuses `exchange_id`).

- This extends the privacy rule above. A draw is protected when its drawer or its recipient is protected; a gift with `exchange_id` is protected when any recipient **or any giver** is. `gifts.PROTECTED_SQL` and `gifts.is_protected` carry both halves, so every list, total, history, matrix and `/api/v1` list that already filters on them hides such a gift. Protection is read from `people.protected` at query time, never stored on a draw.
- `exchanges.list_for_occasion(..., unlocked=)` is the only reader of draws (the exchange routes and `budgets.summary()["exchanges"]` both use it). `set_draw` and `remove_draw` answer 423 when the drawer or the new recipient is protected, 404 for a hidden draw of an unprotected drawer. Deleting an exchange needs the unlock and is 409 while any gift is linked. `refuse_locked_exchange_write` in `app.py` makes a locked write of an exchange gift with a protected giver 423.
- A gift for a draw has exactly one recipient (the person drawn), in the exchange's occasion, one gift per draw (`exchanges.check_gift`, run inside the writer's transaction). An owner's draw has the owner as its only giver. A protected drawer's gift has the drawer **plus every owner** as givers (`exchanges.expand_givers`, applied by `gifts.create` and `gifts.update` whenever the givers or the link change, so a body naming only the drawer is fine): a child draws the name, a parent buys the gift, so it is on the ours track, counted in spent and planned money and in the order lists. A gift from a giver outside the owners' household is on the theirs track and not counted. The drawer of a gift is its protected giver (`exchanges.DRAWER_GIVER`); match a draw to its gift by that, never by "an owner is a giver", or an owner's own draw would match the child's gift.
- Santa is 400 on any gift with `exchange_id` (`gifts._check_santa`; PATCH that links a Santa gift too). Adding the owners as givers does not un-hide the gift: `PROTECTED_SQL` hides it while any giver is protected, and the drawer stays one. `tests/test_cogiver.py` pins this for the lists, totals, history and both walks.
- The wishlist link sees a protected drawer's gift by its drawer alone (`exchanges.drawer_only`, used by `wishlist._expected` and `refuse_agent_flip`): the owners are never written as `by` and the gift never counts as bought by us.
- Over budget is computed on read (`exchanges.over_budget`), never stored, and never refuses a write.
- Copying an occasion copies exchange names and budgets only. School mode has exchanges but no lock and only owners may draw; no exchange route is mode-specific.

## Wishlist link

Decisions in `docs/superpowers/plans/2026-11-13-wishlist-link.md`; the contract with the other app is `docs/wishlist-feed.md`.
Logic is in `wishlist.py`; routes are the wishlist block of `app.py` plus the board, assign, status, PATCH and DELETE of a gift.

- Off unless `WISHLIST_URL` is set, and always off in school mode (`wishlist.enabled()`): then no request is ever made
  (`_request` refuses), every wishlist route is the generic 404, and the board answer has no `wishlist` key. Every
  wishlist route is `family_only`, `@unlock_required`, then `wishlist_on`; `tests/test_school.py` pins them.
- `wishlist._open` is the only code that touches the network; tests replace it (`tests/test_wishlist.py`'s `wl`
  fixture, which also checks every request). Paths are fixed text plus an integer item id, never request input; no query
  string; no redirect followed; `TIMEOUT` and `MAX_BYTES` bound every request; any surprise is `Unreachable`, never a 500.
- An outbound body has the keys `by` and `purchased` only. `by` comes from `wishlist.label(giver_ids)` and nothing else:
  never pass it Santa, a status or a price. A log line names an item id, a status code or an exception class, never the
  token, a wish or a person.
- Writes to a gift linked to a listed wish go through `wishlist.assign`, `set_status`, `update` and `delete_gift`,
  which run the plain writer with an `after_write` hook: the outbound call happens inside the writer's transaction after
  the local write, and a failure after an accepted call is taken back (`_Undo`). Do not call `boards.assign`,
  `gifts.set_status`, `gifts.update` or `gifts.delete` directly from a web route. `/api/v1` never writes to the
  wishlist (`refuse_agent_flip`) and never shows it.
- Wishlist text (names, holders, URLs) is untrusted: `esc()` in the UI, and the parser drops a non-http(s) URL.

## Gifts from the owners' household

Decisions in `docs/superpowers/specs/2026-12-20-household-givers-design.md`.

- The ours track is "the owners pay": `people.household_person_ids(con)` is the owners plus everyone (active or not) whose non-empty `household` equals an owner's. `gifts.py`, `budgets.py` and `boards.py` pass it to `gifts.track`. A new caller that asks "is this gift ours" passes it too.
- Three things still ask about owners only (`people.user_person_ids`), on purpose: Santa (`_check_santa`, `_set_givers`; the board gift's `can_santa` drives the Santa box), the wishlist (`wishlist._expected`, `refuse_agent_flip`, `label`: what the wishlist shows for a child's gift does not change), and exchanges (`expand_givers`, `check_gift`).
- `gifts.PROTECTED_SQL` is untouched: a household member as giver hides nothing new.
- The board's Assign menu (`board.js` `assignChoices`) ends with each other active member of an owner's household alone.
- Schema v10 (`db._to_v10`, family only): a typed giver name that names exactly one member of the owners' household becomes that person (no giver people, no exchange, no wish link, occasion not archived); `told`/`confirmed` become `decided`.
- The track is worked out on read, so a household edit moves a person's gifts at once without rewriting a stored status.

## Ideas and typed givers

Decisions in `docs/superpowers/plans/2026-11-24-ideas-and-typed-givers.md` and the spec of the same date. Logic is in `ideas.py`; routes are the ideas block of `app.py` plus `/api/giver-names`, `back-to-ideas` and `to-idea` on a gift.

- An idea is a thing to buy for one or more tagged people, not yet a gift. `idea_people` holds one copy per tagged person; a copy is `taken` when its `gift_id` is set, `held` when the idea has a wish, the wishlist is on and the cached wish is reserved or purchased (computed on read from `wishlist.held`, never stored), else `open`.
- Privacy extends the rule above. `ideas.PROTECTED_SQL` hides an idea when any tagged person is protected **or** any taken copy's gift matches `gifts.PROTECTED_SQL`, so an unprotected idea vanishes from a locked caller if a taken copy's gift later gains a protected recipient or giver. Every idea read (list, get, `?person=`, board, share text, counts) filters on it; a hidden idea is the same 404 `No such idea.` as a missing one, for GET, PATCH, DELETE and take. A body naming a protected person is 423. Giver-name suggestions filter on `gifts.PROTECTED_SQL`.
- A hidden idea never has a visible gift (`ideas.EXPOSED_SQL`; `from_idea`, back to ideas and move to ideas would
  show it): taking a protected idea's copy for an unprotected person and tagging a protected person beside a copy
  taken for someone else are 400, changing `protected` into that state is 409, and a gift write that would cause it
  is 400 (`gifts.refuse_exposing_an_idea`, inside the writer's transaction). Any new writer of tags, recipients,
  givers or `protected` checks `ideas.exposed()` inside its transaction.
- Taking goes through `gifts.create(idea_copy=(idea_id, person_id))`, which claims the copy inside its own transaction (a lost race is 409 and rolls the gift back), or through `wishlist.take_idea` for a wish-linked idea: the gift is committed, then the reservation is written through `_write_through`; any failure deletes the gift and reopens the copy (503 when the wishlist is unreachable). A route must not take a copy any other way.
- Reopening: deleting a gift reopens its copy (`ON DELETE SET NULL`); `gifts.update` removing a recipient reopens that person's copy only; back to ideas deletes through `wishlist.delete_gift`. On a gift that is some copy's gift, clearing every giver and the typed name is 400 "Send it back to ideas instead." (`gifts.refuse_no_giver`). Never write `gift_id` inline elsewhere.
- Move to ideas (`ideas.to_idea`) is 400 for an idea gift or a gift with a giver or name, for a gift past the `idea` status (the UI offers it only at `idea`), and for a wish-linked gift with several recipients; the wish link moves from gift to idea, so no wishlist call is made. Pulling a wish over (`wishlist.add_wish`) creates an idea and sends nothing to the wishlist.
- Typed giver: `gifts.giver_name` (trimmed, 1 to 80 characters, `""` or `null` clears; `gifts.parse_giver_name`). It is a giver for the track: `gifts.track(giver_ids, ours_ids, giver_name)` is `ours` with no giver at all or a member of the owners' household among the ids, else `theirs` (see "Gifts from the owners' household"). Every caller with a gift row passes its `giver_name`. Board groups key on `(giver_ids, giver_name)`; `wishlist.label(con, ids, giver_name)` appends the name as one more part. Santa still needs an owner among the ids.
- Ideas, the share list, giver names, take, back to ideas and move to ideas are all `family_only`; a `giver_name` in a body in school mode is 400 and school gift JSON has no `giver_name` or `from_idea` key. `tests/test_school.py::FAMILY_ONLY` pins them.
- `/api/v1` shows `giver_name` to `full` scope only (where `giver_ids` is shown) and never writes it: `agent.create_gift` with `giver_name` is 400. No v1 route is added and no MCP tool.
- Deleting a person tagged on an idea is 409. The share flag defaults to off; the shared text carries title, store, price and link only, for people with an open copy. The person screen lists open ideas as rows like gifts that open the idea on `#/ideas` (Take and Edit live there). Migration 9 turned every old gift at the `idea` status that nobody gives (in an unarchived occasion, family mode) into an idea, under the conditions of `ideas.to_idea`.

## File structure

```
app.py            Flask object, before/after hooks, every route
settings.py       environment config, read once at import
db.py             SCHEMA, SCHEMA_VERSION, MIGRATIONS, connect(), transaction(), migrate()
common.py         json_body, text, flag, whole, parse_cents, today, now, ApiError, locked
identity.py       Cloudflare JWT verification, resolve_user()
lock.py           PIN hashing, unlock cookie, is_unlocked()
people.py         groups, people, households, seeded users (ensure_users runs at start-up)
occasions.py      occasions, per-person plan, carry-forward (copy_from), current()
gifts.py          gift CRUD, tracks (ours/theirs), status, Santa rule, history, visibility (PROTECTED_SQL)
budgets.py        spent/planned totals, occasion summary
boards.py         a protected person's board, assign, list text
school.py         school mode: the staff-by-gift matrix, per-recipient detail and done
orders.py         order fields, the ship-to check, the one writer (update), ship_warning
addresses.py      ship-to addresses, exactly one home
locations.py      the hiding-place tree, the ancestor rule, set_gift_location
lists.py          Not here yet, To wrap, Where is it?, and the home counts
exchanges.py      gift exchanges: draws, the gift for a draw, the over-budget flag, the lock on protected draws
ideas.py          ideas: tagged copies, copy state, take, share text, move to ideas, the protection of an idea
wishlist.py       the wishlist link: guarded transport, cached feed, labels, matching, board wishes, write-back
tokens.py         agent API tokens (hash only), the notes a token leaves on a gift
agent.py          /api/v1: what each token scope may read and write, a gift as a scope sees it
mcp_server.py     MCP tools over /api/v1 (TrackerClient; stdio when run directly)
mcp_http.py       the MCP service: Streamable HTTP behind Cloudflare Access
mcp_remote.py     verbatim copy of mcp-server-shared remote.py (Access JWT, Host check, /healthz)
requirements-mcp.txt  the MCP service's venv (not the app's)
static/           index.html (GET / fills in APP_NAME), style.css, manifest.json (GET /manifest.json adds the name), icon.svg
static/js/        ES modules: main (router), core, api, lock and one module per screen (ideas.js is the ideas screen, idea.js the quick-idea form)
tests/            conftest.py + one test file per module
installer/        setup-head.sh, build.sh
deploy/           deploy.env.example; ha-deploy release mode: app.toml (manifest), build.sh, tracker.initd (the app's
                  service script, also installed by the installer), rehearse.sh (the CI `release` job)
ops/              tracker-backup
docs/             mcp-setup.md, wishlist-feed.md; superpowers/specs/, superpowers/plans/
```

Not every file exists yet; the plan says which task creates each.

## How the code is put together

- `db.connect()` opens connections in autocommit mode (`isolation_level=None`) with foreign keys on and WAL. A single statement commits by itself; wrap anything that must be atomic in `with db.transaction(con):` (`BEGIN IMMEDIATE`).
- `app.db()` is the per-request connection in `flask.g`. `app.init_db()` runs `migrate()` at import, so every start migrates.
- `identity.resolve_user(headers, remote_addr)` returns `{"email", "name"}` or `None`. The `before_request` guard in `app.py` turns `None` into 403 `{"error": "Forbidden"}` on every path except `/healthz`, then applies the mutation guard to every `/api/` request that is not GET or HEAD.
- Raise `common.ApiError(status, message)` from routes and modules; it becomes `{"error": message}` (extra keyword
  arguments become extra keys). `common.locked()` is the 423 the UI turns into the PIN pad.
- The idle lock (`lock.py`): `app.unlocked()` reads the `gt_unlock` cookie once per request; `slide_unlock`
  re-issues it on every unlocked response and clears it otherwise. `lock.load_secret()` runs in `init_db()`.
- "Now" is `common.now()` (seconds) and "today" is `common.today()`; tests move them with `clock` and `freeze_today`.

## Tests

- `tests/conftest.py` sets the environment before importing `app`, and gives every test a fresh database (`client`, `con`).
- Cloudflare is simulated: `identity._jwk_client` is stubbed with a test RSA key. `auth(email)` returns Cloudflare headers with a signed JWT (keyword arguments `aud`, `iss`, `exp`, `key` forge bad ones); `mut(email)` adds `X-Tracker: 1`, a same-origin `Origin` and a JSON content type.
- Every test client starts locked. `unlock()` sets a PIN if needed and unlocks that client; `mk_protected_gift(ids, ...)`
  inserts through `gifts.create`, past the lock. `ids` gives protected `kid1` to `kid3`.
- The Flask test client's default remote address is `127.0.0.1`; `conftest.py` clears `DEV_EMAIL` so loopback is not admitted by accident. Use `environ_base={"REMOTE_ADDR": "192.0.2.50"}` for a LAN request.

## Verification gate

Run before every commit; all of it must pass:

```sh
python -m pytest -q && ruff check && for f in static/js/*.js; do node --check "$f"; done
node --test tests/frontend.test.mjs
shellcheck -s sh installer/setup-head.sh installer/build.sh deploy/build.sh ops/tracker-backup
```

CI (`.github/workflows/ci.yml`) runs pytest on Python 3.12 and the latest Python, pytest on Alpine's `py3-*` packages, `ruff check`, `node --check`, `node --test tests/frontend.test.mjs`, `shellcheck -s sh` and the `release` job (`deploy/rehearse.sh` in an Alpine container). The backup tests need the `sqlite3` CLI and skip without it; the Alpine job installs it.
