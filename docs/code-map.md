# Code map: where things live

The file-by-file map of this repo and the test fixtures, moved out of `CLAUDE.md` so it is read on demand. Open it
when you need to find where something lives, or before writing a test. Paths are from the repo root. Add a line
here when a module, directory or fixture is added.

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
docs/             code-map.md, mcp-setup.md, wishlist-feed.md; superpowers/specs/, superpowers/plans/
```

## Tests

- `tests/conftest.py` sets the environment before importing `app`, and gives every test a fresh database (`client`, `con`).
- Cloudflare is simulated: `identity._jwk_client` is stubbed with a test RSA key. `auth(email)` returns Cloudflare headers with a signed JWT (keyword arguments `aud`, `iss`, `exp`, `key` forge bad ones); `mut(email)` adds `X-Tracker: 1`, a same-origin `Origin` and a JSON content type.
- Every test client starts locked. `unlock()` sets a PIN if needed and unlocks that client; `mk_protected_gift(ids, ...)`
  inserts through `gifts.create`, past the lock. `ids` gives protected `kid1` to `kid3`.
- The Flask test client's default remote address is `127.0.0.1`; `conftest.py` clears `DEV_EMAIL` so loopback is not admitted by accident. Use `environ_base={"REMOTE_ADDR": "192.0.2.50"}` for a LAN request.

## Build history

While the app was being built from `docs/superpowers/plans/2026-11-12-gift-tracker-core.md`, the file structure
above ended with this line. Every file it lists exists now.

> Not every file exists yet; the plan says which task creates each.
