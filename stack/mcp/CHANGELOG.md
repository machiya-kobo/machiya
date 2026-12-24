# Changelog: machiya-mcp

## 0.14.3

- **Text that is too long is refused, not cut.** `board_set_next`, `board_log`, `board_block`, `board_move` (its `log`), `board_set_stream`, `board_set_goal` and `board_add_backlog` kept the first 80 to 300 characters, dropped the rest without a word and answered that all was saved. Now they answer `next is too long: 342 characters, at most 300`, with `code: "too_long"`, and nothing is written. The limits are the same as before and stand in each tool's description.
- The same goes for every other text and list entry a tool takes: a long search, path or tag was cut to a different one. `notes_create` and `notes_update` refused before and now name both numbers.
- A topic of 36 to 40 characters written as `topic/<name>` works in `board_add_backlog`. It was cut and then called unknown.
- vaultkit 0.44.1 → 0.44.4. The tools don't use what changed.
- The base image is pinned to its current digest.

## 0.14.2

- **`notes_update` keeps a note's line ends**, in every mode. A note with CRLF line ends was rewritten with plain ones. New text takes the note's line ends; in a note that mixes them, the lines an edit doesn't touch stay as they are and new ones take the most common. A commit that fails puts the same bytes back. Versions don't change: line ends never counted.
- **The answer is right when someone else edits the note at the same moment:**
  - `merged` (new) says your change landed and theirs was merged in too. `conflict`, which says to read the note again and redo the change, now comes only when your change is missing or altered. It used to come with every merge, so an append done again was in the note twice.
  - `replaced` (new) names a field both edits changed (`summary`, say), whose other value yours replaced. Yours won before too, without a word.
  - A note moved or deleted meanwhile has its own `conflict` text: your change may be in the note at its new path, so look before you redo it.
- **Text that isn't UTF-8 no longer fails a write that landed**, when the other edit brought it. A note that holds some can be updated, and those bytes stay as they are. Text sent to `notes_create` or `notes_update` must still be valid Unicode, and the refusal now says so.
- **A heading that `replace_section` adds is checked like any other text**, is one line and has at most 200 characters. The managed-block check also looks at the note as a whole before it is written, for `notes_create` too. An existing heading is found as before, now up to 1,000 characters long.
- `notes_create` with CRLF in the body writes plain line ends and no longer reports a conflict nobody caused.

## 0.14.1

- vaultkit 0.43.1 → 0.44.1. The tools and their answers have the same shape. What it changes here:
  - **`notes_update` in `frontmatter` mode changes only the fields asked for, or nothing.** It finds a field where the YAML parser says it is (a quoted key, one written twice, a list that isn't indented), and refuses an edit that would change anything else.
  - **A write that meets someone else's edit keeps every byte it doesn't change** when it is put on top of theirs: line ends, and text that isn't UTF-8.
- The image's Python base is re-pinned to today's digest.

## 0.14.0

- **`notes_update` edits an existing note whatever its name.** The name rule (letters, digits, spaces and `- _ . ( ) & ' , !`) is now for new notes only: the board names a card's note after its title, so a card with `+` or an accent in its title got a note that `notes_update` refused. The path is checked before the write clone pulls and again after, so a note the board pushed a moment ago is found; a name the rule refuses must exist. Every other check stays (length, no leading `/`, backslash, control characters, no empty, `.`, `..` or hidden part, `.md`, `CLAUDE.md`, the never-write rules, symlinks). `notes_create` keeps the rule.
- **A 404 from `notes_read` says the note may be new.** Kura reads the vault on a timer, so a note pushed a few minutes ago (a new board card, `notes_create`) isn't in Kura yet. The error names the path, says to retry in about 5 minutes or check the path with `notes_search`, and carries `code: "not_found"`. `notes_lookup` adds the same text as `missing_hint` when anything is missing.
- A test pins that a path with `(`, `,`, `+` and an accent reaches Kura exactly as written (by path, bare stem, Kura's URL and `notes_lookup`).
- vaultkit 0.41.0 → 0.43.1 (no change to the server's tools; the trusted-proxy error's example is a documentation address).

## 0.13.0

- Stage 2 of Konbini's Now page: repos on cards (owner, 2026-11-21). A repo matches as the frontmatter schema says: case-insensitive, a bare name or a URL's last segment with `.git` dropped.
  - **`board_list_cards`**: each row has `repos`, Konbini's merged list (`[]` when Konbini doesn't send it). New `repo=` filter, a name or a URL; it combines with the others and is never written to the audit log.
  - **`board_now`** (read): Konbini's `GET /api/now` as it comes (`days`, `since`, `working`, `quiet`, `uncarded`, `live`), wrapped like the other board reads. The day window stays Konbini's. A `session_url` in `live` is dropped. Needs Konbini 0.29.0.
  - **`board_set_repos(slug, repos)`** (write): replaces a card's repos with `PATCH {"repos": [...]}`; `[]` clears them. The board writes' rate limits and X-Agent. Needs Konbini 0.31.0: a 400/422, or a 200 whose card doesn't carry the list (an older Konbini drops the field), is an error naming the version, never a silent success.
  - Every board write's returned row now has `repos` too.

## 0.12.0

- The rename's stage 3 (Hister is now Nogon):
  - **The old settings stop the start.** `HISTER_URL`, `HISTER_PUBLIC_URL`, `HISTER_TOKEN_FILE`, `MCP_HISTER_USERS`, `MCP_HISTER_BACKUP_WINDOW` and `MCP_HISTER_WRITES_PER_MIN` are no longer read; one set without its `NOGON` twin stops the server with a message naming the new one (beside its twin it is ignored, and said once).
  - **Calls to Nogon send `Origin: nogon://`** (Nogon v0.22 and later), not `hister://`.
  - **The room is `nogon`**: `/api/status`'s `rooms`, `machiya_status`'s keys and a prompt's `requires`. `/api/status` says `nogon_token`, not `hister_token`. **The tools' names don't change.**
  - An identity file's `limits` take `nogon_writes_per_min`; `hister_writes_per_min`, which files already hold, is still read (the new name wins).
  - The code's own names say Nogon: `rooms/nogon.py` and `rooms/nogon_write.py` (were `hister*.py`), `NOGON_ORIGIN`, the `nogon_write` bucket, `nogonauth`.
- vaultkit 0.38.0 → 0.41.0.

## 0.11.0

- Says Nogon, upstream Hister's new name (owner, 2026-11-19): the pages and collections tools' descriptions, their errors and notes, and the server's instructions.
- The rename's stage 1: `NOGON_URL`, `NOGON_PUBLIC_URL`, `NOGON_TOKEN_FILE`, `MCP_NOGON_USERS`, `MCP_NOGON_BACKUP_WINDOW` and `MCP_NOGON_WRITES_PER_MIN` are read first. The `HISTER_*` names still work until stage 3, each logged once. A NOGON name that is set wins, even when empty. Tool names and the `hister` room key are unchanged.
- vaultkit 0.29.0 → 0.38.0. The Python base re-pinned to today's digest.

## 0.10.1

- The image's Python base is re-pinned to today's digest. 0.10.0 was tagged but never built: its pin had gone stale.

## 0.10.0

- **The public connector** (owner, 2026-10-28): `MCP_AUTH=oauth` serves Claude Duet, read-only, from a Tailscale Funnel host. Only `Authorization: Bearer mho_…`, an OAuth access token hister-login issued for this server's resource, gets in (checked at `MCP_AUTH_URL` as the room `mcp-public`, cached 30 s); a login header, room token, identity-file token or Hister's token never does. No token or a bad one is 401 with `WWW-Authenticate: Bearer resource_metadata=…`, a missing scope 403 `insufficient_scope`. `GET /.well-known/oauth-protected-resource` (RFC 9728) names `MCP_OAUTH_ISSUER`. Only the tools in `MCP_TOOLS` exist, some of `pages_search`, `pages_read`, `notes_search` and `notes_read`; no resources, no prompts. It refuses to start with `MCP_NOTES_DIR`, `KONBINI_URL`, `NIWA_URL`, the identity file, or any other tool. `/api/status` and `/api/changelog` are 404 there, `/healthz` says ok, and reads default to 60 a minute. The audit log names the caller `oauth:<user>/<client_id>`.
- `MCP_TOOLS` works in every mode: only the named tools exist, and a name that isn't a tool refuses to start.
- `MCP_ALLOW_CIDRS` (with `MCP_CLIENT_ADDR_HEADER` and `MCP_TRUSTED_PROXIES`): `/mcp` only from those client addresses, for a proxy that passes the real one.

## 0.9.0

- **New topics, after the owner says yes.** `board_add_backlog` and `board_tag` take `new_topics` (topic names without `topic/`). A topic that does not exist yet is created with the call only when it is listed there and used by the card; without it the call is still refused as a question for the owner. The tool descriptions tell the model to ask first and pass `new_topics` only after a yes in the conversation. New areas stay the owner's. Needs Konbini 0.22.0: `board_add_backlog` checks the version first and creates nothing on an older one.

## 0.8.3

- Base image re-pinned to the current digest (security fixes in the base layers). No other changes.

## 0.8.2

- vaultkit re-vendored (vaultkit 0.23.0 → 0.29.0): identity headers are believed only from the trusted proxies inside vaultkit itself, single-use pairing codes, the indexing speedups, and the shared hover and card styles. Base images pinned by digest.

## 0.8.1

- **`MCP_NOTES_KNOWN_HOSTS`**: a known_hosts file with the forge's host key. Set, the write clone's ssh accepts only that key (`StrictHostKeyChecking=yes`). Unset, it still trusts the first key it sees (`accept-new`), so set it. A `GIT_SSH_COMMAND` of your own still wins. The key and file paths are quoted now, so a space can't split them.
- **The notes write clone never checks out a symlink.** The first clone writes `core.symlinks=false` before its checkout (before, only the first sync set it, after the clone had checked links out), and every git call the server makes carries it too. A link committed upstream is a plain file holding its target's path.

## 0.8.0

- **Room tokens beside the Tailscale header** (decided 2026-10-05: rooms and tools stop taking Hister's raw token; the agents' VM is a tagged node with no Tailscale login). With `MCP_AUTH_URL` (hister-login's internal address), `MCP_PUBLIC_URL` and `MCP_HISTER_USERS`, a caller may send `Authorization: Bearer mht_…`, a room token hister-login issued for this server; it acts as that Hister user. A bad, revoked or other service's token is 401 and never falls back to the header; without a token the header decides as before. `MCP_TOKEN_FILE` (this server's own credential for the rooms) should then hold a room token for Kura, Konbini and Niwa too. vaultkit re-vendored (`histerauth.TokenGate`).
- **Code and notes stay out of AI, enforced** (decided 2026-10-05; sweep MACH-M-4, MACH-F-10). `pages_search` and `pages_read` are back, and the machiya plugin stops connecting Hister's own MCP (whose `search` and `get_preview` hand vault notes and code documents to any client). Every page query still ends with the notes, code and cards exclusion, and now every document Hister returns is checked again before any of it reaches the model: a note, a card, a code document, a room's host, a non-page URL, or a document of a shape this server doesn't know (no `metadata` field) is withheld, and `pages_read` refuses anything but a page whose stored URL is the one asked for.
- **Note writes (security):** a symlinked note is refused (every path component is checked, the note too, and the protected paths against the resolved one); a commit that fails puts the file back; and uncommitted leftovers in the write clone are discarded before every write, never pushed with the next one (sweep MACH-M-3). An update can't add a frontmatter block to a note that has none, and changes no frontmatter field but summary, status and tags (MACH-M-2: a block saying `publish: true` would have published the note).
- **The login header is believed only behind the proxy (security, sweep MACH-M-5):** with `MCP_AUTH=tailscale` and no identity file the server refuses to start on a non-loopback `MCP_BIND` unless `MCP_BIND_BEHIND_PROXY=1` (set it only when the Tailscale sidecar is the only way in: machiya-mcp on a network of its own with it). A deployment on `0.0.0.0` needs the setting, with the network change, before this version starts.
- `MCP_TRUSTED_PROXIES` (addresses or CIDRs, the Tailscale sidecar's): the login header counts only from there, so the server can share a network with others (Hister's) without a neighbour forging the owner; it also satisfies the bind check. The reference compose gives machiya-mcp a network of its own with the sidecar at a fixed address.
- Each connection times out after 30 s of silence, so half-sent requests can't hold the server's threads (MACH-M-6).
- The label census pages to the end (it stopped at 8000 pages, so counts were wrong above that and a real label could be refused as new); `pages_labels` and `collections_audit` say `truncated: true` if Hister's paging stops early, and then a label missing from the census is looked up before it is called new (MACH-M-7).
- Rollback files get unique names (two writes in one second kept one), and `collections_set` saves its rollback before the change; a rollback that can't be saved stops the write (MACH-M-8).
- Apply tokens are minted and redeemed under a lock (MACH-M-9); `garden_suggest` checks and quotes a card slug before asking the board (MACH-M-10).

## 0.7.4

- **Code documents stay out** (docs/contracts/hister.md, the code documents section: code-import's repos, docs, issues, PRs and releases, `metadata.source:code`). Every Hister query this server sends now ends ` -label:vault -metadata.source:vault -metadata.source:code -label:konbini`, so the label census, relabel plans and collection audits count pages only. `pages_set_label` refuses a code document. `@code` joins `@notes` and `@pages` as Hister's own aliases: never listed by `collections_list` (nor any alias naming `metadata.source:code`), never created, changed or removed. The server's instructions say `@pages` leaves the code out, and that it stays out of AI context.

## 0.7.3

- **Keep-alive (security):** a request body the server didn't read (a refused caller's 401/403, a browser Origin's
  403, a 404, a GET's) stayed on the connection and was parsed as the next request: one smuggled past Tailscale Serve,
  with a `Tailscale-User-Login` Serve never saw, so anyone who could reach the server could make tool calls as the
  owner. Such a request now ends with `Connection: close`, and every request starts with no state from the one before
  (`handle_one_request`). Tests send several callers' requests down one kept-alive connection, as Serve does.

## 0.7.2

- **`HISTER_TOKEN_FILE`** (phase 1 of the Hister sign-in, docs/contracts/hister.md): the owner's Hister token, sent as `X-Access-Token` on every Hister call and to nothing else. Unset sends none, as before (a Hister without users ignores it). A set file that is missing, empty or not a token stops the server at start; the file is re-read when it changes, so a rotated token needs no restart (a file that vanishes keeps the last good value). Never logged, never in a repr or an error; redirects from Hister are not followed while it is set. `/api/status` says `hister_token: true|false`.
- **Never a page's owner:** a Hister `/api/update` that carries `changes.user_id` is refused inside the server (the token is admin, so Hister itself would accept it). Updates still change a label and nothing else.

## 0.7.1

- **`GET /api/changelog`** serves this server's own `CHANGELOG.md` (`text/markdown`, the first 64 KiB, an `ETag` with 304, 404 without the file; HEAD too), open like `/api/status`, so the landing page can say what a deploy brought. The image carries the file.
- `/api/status` (and `/healthz`) report the vendored vaultkit as `vaultkit` (its tag, as Kura and Niwa do).
- vaultkit v0.18.0.

## 0.7.0

- **Page search and page text come from Hister's own MCP now** (decided 2026-10-04: no overlap with Hister's MCP). `pages_search` and `pages_read` are removed: Hister's `search` (a query starting `@pages`, which keeps the vault notes out) and `get_preview` replace them, connected by the machiya plugin (0.2.0) beside this server, with `get_history` denied. `machiya_search` searches notes and cards only. `collections_list` and every label and collection tool stay (Hister's MCP has no aliases, labels or writes), and every Hister query this server sends still ends with the notes exclusion. The `capture` prompt searches pages with Hister's MCP when it is connected.
- **Identity** (phase 5 of the identity plan). With `MACHIYA_IDENTITY_FILE` callers are principals: a token, a Tailscale login or tagged node, or a trusted proxy's header (`MCP_AUTH=header`, only with the file); they need the `mcp` `use` grant (401 for no proof or a bad one, 403 without the grant). Buckets and apply tokens are per principal, its `limits` override the defaults, and the audit log records `principal` and `via`. Without the file nothing changes.
- `MCP_TOKEN_FILE`: the `mcp` principal's own token, sent as `Authorization: Bearer` to Kura, Konbini and Niwa (never Hister); redirects are not followed with it.
- vaultkit v0.15.0.

## 0.6.0

- The notes folder defaults to the repository root: `MCP_NOTES_SUBDIR` and `MCP_NOTES_SPARSE` are empty unless set (a vault kept in a folder sets both to it). An empty subdirectory works throughout the notes tools.

## 0.5.1

- Wording and the example `MCP_HISTER_BACKUP_WINDOW` value in the docs and the start-up error.

## 0.5.0

- **Settings.** `MCP_TZ` (default `UTC`) sets the notes' dates and the backup window; `MCP_HISTER_BACKUP_WINDOW` (a weekly slot such as `Sat 03:10-03:40`, local time) pauses Hister writes inside it, unset means no pause, an invalid value exits at start.
- **Notes layout rules** are configuration: `MCP_NOTES_NEVER_WRITE` (default `Templates/,Archive/`), `MCP_NOTES_NEVER_CREATE`, `MCP_NOTES_DEFAULT_FOLDER` (`Inbox/`), `MCP_NOTES_REFUSED_TAGS`, `MCP_NOTES_REQUIRED_TAGS`, `MCP_NOTES_CREATE_TAGS`, `MCP_NOTES_CARDS`, `MCP_NOTES_STATUS_LOCKED`, `MCP_NOTES_MANAGED_MARKERS`; the `notes_create` description spells out the vault's rules from them.
- `MCP_GARDEN_SKIP` (folders `garden_candidates` leaves out; default `Templates/,Archive/`), `MCP_RESERVED_LABELS` and `MCP_RESERVED_COLLECTIONS` (labels and alias names never touched, besides the built-in `vault`, `konbini`, `notes`, `pages`).

## 0.4.0

Page labels and collections: `pages_labels`, `collections_audit`, `pages_set_label`, `pages_relabel`, `collections_set`, `collections_remove`, the `tidy_collections` prompt and skill (dry run, one-use apply token, rollback file, Hister write limits).

## 0.3.0

Notes write tools: `notes_create` and `notes_update` (a write clone of the vault, one commit per call, version checks, path, tag and body rules).

## 0.2.0

Board and garden write tools, prompts, per-caller limits and the audit log.

## 0.1.0

One MCP endpoint over the rooms' APIs (read tools), the owner gate, the untrusted-content envelope.
