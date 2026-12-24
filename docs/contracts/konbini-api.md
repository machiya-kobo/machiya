# Konbini API

JSON on the board's host (`https://konbini.example.ts.net`), owner-only. Writes come from the web UI or `pm`.

**Access** (`KANBAN_AUTH`): `tailscale` (the default) admits only requests whose `Tailscale-User-Login` is in `KANBAN_TAILNET_USERS`, anything else gets 403; `open` (localhost or a trusted LAN only) admits every request with a startup warning; the `Tailscale-User-Login` header is ignored there (nothing vouches for it) and every event names `local`. Any other value refuses to start. `/api/health` reports the mode as `auth`. In both modes form posts must be same-origin, and API callers name themselves with `X-Agent`. `KANBAN_BIND` sets the listener's address (a native install behind `tailscale serve` binds `127.0.0.1`).
 Agents may move cards and edit board fields, but get 403 for `publish` and the other garden fields, for new `area/*` tags, and for unknown `topic/*` tags. **Exception (2026-10-10, Konbini 0.22.0):** `POST /api/cards` and `PATCH /api/cards/<slug>` accept `new_topics: ["name", …]` (names without the `topic/` prefix; lower-case letters, digits, `.`, `_`, `-`; up to 40 characters; up to 20 names). A new `topic/<name>` that is listed there and used by the card (`topics` on create, `tags_add` on PATCH) is created for any caller with the `write` grant, with no `areas` grant and no `confirm_new_tags`, and one `topic_created` event is logged on the card: `{"ts":"2026-10-10T19:45:37Z","card":"b","type":"topic_created","actor":"local","agent":"smoke","tag":"topic/brandnewtopic"}`. No event for a no-op (the tag exists) or for a listed name the card doesn't use. Callers pass it only after the owner said yes. Still refused: a new `area/*` (403, even with `new_topics`), an unlisted new topic (409, or 403 without the `areas` grant), malformed names or a non-list `new_topics` (422). An older Konbini ignores the field.

**With Machiya's identity file** (`MACHIYA_IDENTITY_FILE`, [identity.md](../identity.md)) the file replaces `KANBAN_TAILNET_USERS` and the `X-Agent` test: a caller proves who it is (`Authorization: Bearer mch_…` or `mcd_…`, a Tailscale login or tagged node, a proxy header with `KANBAN_AUTH=header`, or the `machiya_session` cookie with `KANBAN_SIGNIN=1`), and the `konbini` grants decide: `read` for pages and read APIs, `write` for every change (cards, comments, claims, the board's forms), `areas` for new `area/*` lanes and new tags. No proof or a bad one is **401**, a missing grant **403**; an event's actor is the principal, and `X-Agent` stays a label. With the file the board also answers `POST /api/pair` and `GET`/`PUT /api/prefs` (404 without it). The exact fields are in `app/app.py` and `app/store.py` (`parse_note`) in [machiya-kobo/konbini](https://github.com/machiya-kobo/konbini).

**Nogon sign-in** (`KANBAN_AUTH=nogon`, formerly `hister`; [identity.md](../identity.md#nogon-sign-in-authnogon), [nogon-login](../services/nogon-login.md)): the board asks the sign-in helper who is calling. Credentials, the first present decides: a room token (`Authorization: Bearer mht_…`: `pm`, the iOS Shortcut, Niwa, machiya-mcp; [identity.md](../identity.md#room-tokens)), `Authorization: Bearer mhs_…` (Shiori's apps), or the board's own cookie `__Host-machiya_sso_konbini` (browsers; vaultkit 0.22); until nogon-login's switch also the owner's Nogon token (`X-Access-Token`, or another Bearer) and the shared `machiya_sso` cookie (after it: **401** `{"reason": "legacy-off"}`); a present but invalid one is **401**. An API call without one gets **401** `{"error": "sign in", "signin": "<the helper's sign-in address>"}`, never a redirect (the board's page follows it by navigating there); a page gets a 302. A Nogon account that isn't the owner's is **403**. When sign-in is unavailable (the helper or Nogon down, or Nogon's user handling off) the board admits the owner's Tailscale login in `KANBAN_TAILNET_USERS` with a banner (`KANBAN_AUTH_FALLBACK=tailscale`); a signed-out caller never gets that fallback, and from 0.34.0 it is for a browser only: a room token or an app gets **503** until it can be checked. Clients should handle the 401 now; the board gives it once a deployment switches the mode. `/healthz` stays open, and in this mode `/api/health` is answered before the sign-in check, so the probes keep working.

With Nogon sign-in, only a signed-in browser (or the Tailscale fallback) counts as the owner for new lanes and tags (0.33.2), whatever `Origin` or `X-Agent` says. A room token or an app gets **403** for a new `area/*` tag, and for `confirm_new_tags` with any new tag; `new_topics` still works, and another unknown tag is **409** `unknown_tag`. One that names no agent, or calls itself `web` or `api`, is recorded as `token` or `app`.

## Read by other services

### `GET /api/cards[?board=&area=&machine=&topic=&tag=]`

→ `{"cards": [card, …], "imported": "<iso time>", "head": "<commit>"}`. A card:

```json
{"slug": "example-project", "title": "Example Project", "path": "Projects/Example Project.md", "board": "wip", "priority": 1,
 "summary": "…", "next": "…", "blocked_by": "", "area": "tools", "areas": ["tools"], "effort": "l",
 "topics": ["search"], "machines": ["server1"], "type": "project", "status": "active", "tags": ["…"],
 "repo": "…", "repos": ["…"], "publish": false, "growth": "", "updated": "2026-01-15", "post": "", "post_url": "",
 "rank": null, "checks_done": 3, "checks_total": 5,
 "waiting": "", "created": "2026-01-02", "started": "2026-01-05", "completedDate": "", "due": "",
 "stream": "Example Stream", "goal": "", "dependsOn": ["Other Project"]}
```

Field names follow the [frontmatter schema](../frontmatter.md). Konbini reads both the legacy and the current names, and the card keeps its legacy keys with the same values: `board` is the column (from `status:` or `board:`), `priority` is 1-3 (from `high`/`normal`/`low` or 1-3), `blocked_by` is the `waiting:` text (or `blocked_by:`), and `status` is the old `status/*` value (derived from the column when a note has no tag). Added beside them: `waiting` (= `blocked_by`), `created`, `started`, `completedDate`, `due` (YYYY-MM-DD or ""), `stream` and `goal` (link targets or text, ""), `dependsOn` (link targets without `[[ ]]`, []).

`repos` (Konbini 0.29.0, with the Now page's stage 1) is the card's repo list: `repos:` when the note has it, else `[repo]` when it has `repo:`, else `[]`. Names are as written; compare them case-insensitively.

Readers:
- **Shiori** maps slug ↔ path for notes it meets through Nogon at `/p/<slug>` URLs. It keeps this lookup for as long as such URLs remain in Nogon.
- A dashboard or any other reader may use it too; it is plain JSON.

### `GET /api/now` (Konbini 0.29, owner 2026-11-20)

What's being worked on, the Now page's data. **The one home of the "active in the last N days" rule**: `NOW_DAYS = 7` in Konbini's `app/common.py`, days counted in the board's time zone (America/Los_Angeles). Oyakata's Wednesday WIP check reads `quiet` from here (through machiya-mcp `board_now`) and never recomputes it.

→ `{"days": 7, "since": "<iso>", "working": [card, …], "quiet": [card, …], "uncarded": [host, …], "live": [agent, …]}`

- `working`: cards with activity since `since`, newest first: `{"slug", "title", "path", "board", "at": "<iso>", "line": "the latest thing that happened", "source": "commit" | "event" | "claim" | "changelog" | "log", "live": ["<agent>", …]}`. Activity is commits on the card's `repos`, board events and claims, change-log rows (`Systems/Change Logs`) that name the card, and the card's Log rows. They are weighted in that order when picking `line`; any of them makes the card active.
- `quiet`: WIP cards with no activity since `since`: `{"slug", "title", "path", "last_at": "<iso>" | null}`, oldest first.
- `uncarded`: change-log rows since `since` that name no card, by host: `{"host", "rows": [{"date", "change", "path"}]}`. Rows the triage agent wrote (the change text starts with 🤖) are left out, since incidents track them (owner, 2026-11-20; Konbini 0.29.1); one that names a card still counts as that card's activity in `working`. Read-only: neither Konbini nor this endpoint proposes cards (Oyakata's nightly scan is the one thing that does).
- `live` (stage 3, `[]` until then): agents working right now, from the workshop bus's presence (read-only observer identity `konbini`): `{"agent", "state", "since", "note", "card": "<slug>" | null, "card_known": true | false}`. Only states `working` and `waiting_owner` are live. An unknown slug is `card_known: false` ("working, no card"). **`session_url` is dropped on read: never stored, logged, rendered or returned.**

### `GET /api/digest?days=30`

The board half of Niwa's stream: `{start, end, days, now: {wip, blocked}, entries, head}`. Entries are per project per day (`kind: project`: slug, title, date, moves, top Log rows, more, next, board, area, `path` of the card's note, done, started) and per host per day (`kind: systems`). Niwa adds its garden half and renders it.

### `GET /api/health` (alias `GET /api/status`, the probe path every room answers)

→ `{"ok", "imported", "head", "cards", "sync", "nogon", "livesync", "auth"}`, for monitoring (`auth`: `tailscale` or `open`; `nogon`: the Nogon CLI's link-rot state, `ok`, an error or `off`). Konbini 0.28.0 also sends it as `hister`, the name before the rename, until Konbini's stage-3 release drops it (nothing reads it: ops, 2026-11-20).

### `GET /healthz`

For the container health check: `200 ok`, plain text, no data, no identity, whatever `KANBAN_AUTH` says. `/api/health` and `/api/status` stay gated on the Tailscale identity, so a check inside the container can't use them.

### `GET /api/changelog`

→ Konbini's `CHANGELOG.md` as `text/markdown; charset=utf-8` (at most 64 KiB, an `ETag`; 404 without the file), gated like `/api/health`. Read by the [landing page](../services/landing.md) for Recent Deploys. Served with `vaultkit.changelog` ([ui.md](../ui.md#the-changelog-endpoint-vaultkitchangelog-v018)).

### `GET /api/review`

The weekly review (the board's `/review` page) as JSON. Read by `pm review`.

→ `{"week_start": "2026-01-12", "counts": {"wip": 4, "blocked": 1, "stale": 1, "nonext": 1, "done": 2, "ideas": 5}, "areas": [{"area": "tools", "wip": 4, "limit": 3, "over": true}, …], "sections": [section, …]}`.

Sections come in a fixed order: `wip` (WIP over the area's limit; 3 per area by default), `blocked` (the Blocked column, a `waiting:` reason or an unfinished dependency, for 7+ days), `stale` (WIP/Ready with no change for 14+ days), `nonext` (WIP/Ready without `next`), `done` (finished since Monday), `ideas` (Backlog, oldest first). A section is `{"key", "title", "hint", "cards": [card, …]}`; each card appears once, in the first section that applies:

```json
{"slug": "example-project", "title": "Example Project", "board": "wip", "area": "tools", "path": "Projects/Example Project.md",
 "priority": null, "next": "", "waiting": "", "updated": "2026-01-01", "waiting_on": [],
 "reasons": [{"key": "wip", "text": "tools over its limit"}, {"key": "stale", "text": "idle 17d"},
             {"key": "nonext", "text": "no next action"}]}
```

`reasons[0]` is the card's section; `waiting_on` lists the titles of unfinished `dependsOn` cards.

## Board-only

| | |
|---|---|
| `GET /api/cards/<slug>/kit` | a card's writing kit |
| `GET /api/events`, `/api/roundup`, `/api/links`, `/api/rev`, `/api/stream` (SSE) | history, roundups, link rot, change feed |
| `PATCH /api/cards/<slug>` | board fields (`board` or `status`, `next`, `blocked_by` or `waiting`, `priority` as 1-3 or high/normal/low, `rank`, `dependsOn`, `stream`, `goal`, `due`, `repos`); the note is written under the names it already uses. A move sets `started` (first move to WIP) and `completedDate` (move to done; cleared when reopened) |
| `POST /api/cards` | a new stub note (`pm new`); also takes `description` and `stream` (0.16.0) |
| `POST /api/cards/<slug>/events` | a log line. `type` defaults to `comment`; the types the board and the garden write (`create`, `move`, `edit`, `topic_created`, `publish`, `unpublish`, `garden`, `suggest`, `unsuggest`) are 422 (0.34.0) |
| `POST`/`DELETE /api/cards/<slug>/claim` | an agent's "working on this" badge (15 min) |
| `POST /api/order` | ranks within a column. A card that can't be changed is listed in `skipped`, with the reason in `failed: {slug: why}` (present only when there is one); the others are still ordered. An unknown `board` is 422 and changes nothing (0.34.0) |
| `POST /api/garden/suggest` | answers 308 to Niwa's `/api/suggest` (`pm suggest` posts to Niwa directly) |

**`client_id` (Konbini 0.15.1, optional, additive):** the card form (`POST /p/<slug>`), `POST /api/cards` and `POST /api/cards/<slug>/events` accept `client_id`, 8-64 characters of `[A-Za-z0-9-]` (anything else is ignored). The board keeps it on the event it makes; a repeat with the same id answers with what was already done (the same card for a create, no second note) instead of doing it twice. A repeat counts as a retry only for the same kind of change on the same card; for a create, any earlier create with that id (0.34.0). Konbini's offline outbox sends one with every queued create and note; other callers may leave it out.

**Descriptions and Won't do (Konbini 0.16.0, additive):**
- `GET /api/cards/<slug>` gains `description`: the text under the note's title heading, up to the next heading (`/api/cards` and `/api/digest` are unchanged).
- A PATCH also takes:
  - `description`, written in place, the one part of a body the board writes;
  - `area`, an existing lane;
  - `outcome: "wontdo"` with a `reason`, when archiving.
- Won't do is a move event carrying `outcome` and `reason` in `.board/events`, with no new frontmatter field. Posts skips a card whose newest archive move says `wontdo`.
- When an upstream edit and the board both changed the description, the board's edit is dropped and the alert says so. A board description edit is kept over an upstream edit elsewhere in the body.

**`dependsOn` in a PATCH:** a list of names, or one string of names separated by commas; each is a card's slug or title, or a note name (`[[X]]` is accepted too). It's stored as a block list of quoted links to the note's file name (`dependsOn:\n  - "[[Kura]]"`, the frontmatter schema), compared by the card each name points to, so re-sending the same dependencies changes nothing. `""` or `[]` removes the field. A card that depends on itself → 422. `pm dep <slug> +x -y` builds on it.

**Text limits in a PATCH (Konbini 0.34.3):** `next` and `summary` hold 500 characters, `blocked_by` (`waiting`) 300, `title`, `stream` and `goal` 120, counted after line breaks and runs of spaces become one space. A longer text is 422 ("next is too long: 612 characters, the board keeps 500") and nothing is written; before, it was cut without a word. Sending back a longer text the note already has isn't a change, and the note keeps it whole.

**Text limits everywhere else (Konbini 0.34.4):** the same rule and the same words for every text a caller sends, so nothing is cut without a word any more. Over the limit is 422 and nothing is written.
- `POST /api/cards` and `/new`: `title`, `stream` and `project` 120, `summary` 500, `description` 20,000. Its refusal now reads as the others do ("description is too long: 20412 characters, the board keeps 20000").
- `POST /api/cards/<slug>/events`: `body` 2,000 ("comment is too long: …"), `type` 20. A retry with the `client_id` of an event already written still answers with that event.
- The card form (`POST /p/<slug>`): `comment` 2,000, checked before the fields are written, so a refused form saves nothing.
- `reason` with `outcome: "wontdo"`: 300.
- `POST /share` is the exception, since a phone's share sheet can't correct anything: it never refuses for length. The card's title (120) and summary (300) are shortened with "…", and the description holds the whole title, text and address. It accepts a `client_id`.
- A refused page form (not `/api/`) answers with the "Not Saved" page: the reason is the first `main.msg p`, and the form is on it again as it was filled in.
- The page forms only (0.34.5): archiving a card that somebody else has archived meanwhile is a 302 to the card, not a 409; with `outcome: "wontdo"` it stays a 409 ("somebody else archived this card since you opened the page"). The same 409 answers a won't-do without `o_board` on an archived card (0.34.6; it was a 302 that saved nothing). 0.34.4 and 0.34.5 were never deployed: a server goes from 0.34.3 to 0.34.6.

**`stream` in a PATCH:** the card's workstream, a string (a name, or a `[[link]]` kept as written); `""` removes the field. Written as the `stream:` scalar (the frontmatter schema) and logged as a change. `pm stream <slug> <name|->` sets or clears it.

**`repos` in a PATCH (Konbini 0.31.0, the Now page's stage 2; machiya-mcp 0.13.0's `board_set_repos`):** a list of repo names, or one string of names separated by commas; each is 1-100 characters of `[A-Za-z0-9._-]` (a URL is cut to its last segment, `.git` dropped), deduplicated case-insensitively, keeping the first spelling. Written as the `repos:` block list, and a legacy `repo:` is removed in the same write (its value is kept only if it's in the new list). Logged as a change. `[]` or `""` removes both. The board sets it when the owner confirms a mapping; machiya-mcp `board_set_repos(slug, repos)` sends it.

**`rank` in a PATCH:** a finite number; `null` or `""` clears it; anything else is 422 (0.34.0).

**`goal` and `due` in a PATCH:** `goal` is a string (the goal the card counts toward; `""` removes it); `due` is a date `YYYY-MM-DD` (`""` removes it, anything else → 422). Written as the `goal:` / `due:` scalars (the frontmatter schema) and logged as changes; a goal's target on `/goals` is the latest `due` among its cards. `pm goal <slug> <name|->` and `pm due <slug> <YYYY-MM-DD|->` set or clear them.

**New cards (0.33.2, 0.34.0):** read the slug from the answer; don't derive it from the title. Accents fold (`Café` is `cafe`), and a title that still has letters or digits outside a-z and 0-9 gets an 8-character hash suffix. A card named after an AI agent's instructions (`CLAUDE`, `CLAUDE.local`, `AGENTS`, `AGENTS.override`, `GEMINI`) is 422, and so is any new or edited note that wouldn't read back as meant or isn't UTF-8.

**Events say how the caller got in (0.33.2, additive):** `via` is `nogon`, `token`, `app`, `fallback`, `tailscale` or `open`; with the identity file `session`, `token`, `device`, `proxy` or `tailscale-tag`. Older events have none. `X-Agent` is read as UTF-8.

**When a write is refused:** 409 `version_conflict` when the note changed since it was read, or is no longer a card; 503 while the event log is a symbolic link. A note whose frontmatter can't be read is left off the board and listed in `sync.broken` (`/api/health`).
