# vaultkit

The shared core of Machiya's vault services, in `vaultkit/` of this repo. Each service is standalone (its own repo, stack, copy of the vault and state), and all of them need the same vault code:

| Module | What |
|---|---|
| `front.py` | frontmatter (`note_front`, `tags_of`; v0.22: YAML aliases refused and at most `MAX_FRONT` = 64 KiB, `load_yaml`; v0.44: `YAMLError` is all it raises, `broken_front`), git conflict markers, conflict copies written by a sync tool (Obsidian LiveSync), `_str`, `_unlink` |
| `notes.py` | `read_notes(root, skipped=None)` (v0.44: one bad note never stops the rest; v0.22: symlinks skipped, files opened with `O_NOFOLLOW`), `read_file(path)`, `safe_path(root, rel)` (the path to write, or `ValueError` for `..`, an absolute path or any symlinked part: every writer uses it), `Note` (title, tags, published, stage, type, confidence, summary), `relative()` dates |
| `vault.py` | `Vault`: the index (notes, wikilink names, images, links, backlinks, last-changed dates from git) and the Markdown renderer (`garden` and `all`/`kura` link modes; a `retro` flag for HTML 3.2 tables, unused). v0.22: needs Python-Markdown 3.11 or later (`MIN_MARKDOWN`; older ones run out of memory on one note under Python 3.13, so the import refuses them); symlinked images are not indexed |
| `regions.py` | v0.44: which parts of a note are code and which are Obsidian comments (`regions`), the text without the comments (`visible`), and a pattern's matches outside code (`outside_code`, `sub_outside_code`) |
| `limits.py` | v0.44: how large a note may be and how much work it may take (`MAX_NOTE`, `MAX_RENDER`, `BUDGET`, `TOO_LARGE`), `convert()` (`markdown.markdown()` within that) and `TooLarge`; v0.44.1: `TESTED`, the Python-Markdown versions it is tested with |
| `frontmatter.py` | `edit_front` (set/remove top-level keys or the tags block, touching nothing else), `merge_note` (three-way frontmatter merge), `version_of`, `EditError` |
| `gitsync.py` | `GitSync`: a read-write clone a service commits to in batches (author, paths, an events log with union merge), pull with rebase and a file-by-file replay on conflict (never commits conflict markers), push. v0.22: `core.symlinks=false` before the first pull, and replay never writes through a link. `lock` is re-entrant: a writer holds it around its own edit so a pull can't wipe it (NIWA-8) |
| `git.py` | `Git` (a runner; v0.22: `.error` keeps the last failure, URL credentials redacted in every log line, `redact()`) and `Mirror` (a read-only clone of an https/ssh/file remote kept up to date; a token travels as a header in git's environment, never in argv or `.git/config`, and since v0.44 only to the remote's own scheme, host and port; v0.22: `core.symlinks=false`, and `.failed` says why the last `update()` didn't reach the remote: a caller must not report that as synced) |
| `websafe.py` | v0.22, the sweep's shared rules: `base_headers()` for every non-HTML answer (nosniff, `X-Frame-Options: SAMEORIGIN`, `Referrer-Policy`), `asset_headers(name)` for a vault file (sandboxed: an SVG never runs script in the room; anything not an image is a download), `header_value()` (refuses CR/LF/control characters), `location(path)` (a safe local redirect target), `private()` / `vet()` (the private-address rule, the same as smallweb's), `public_opener(allow)` (outside URLs: every connection and redirect vetted at connect time; a credential never follows a redirect) and `token_opener()` (no redirects at all) |
| `identity.py` | who is calling and what they may do ([identity.md](identity.md)): the read-only TOML identity file, `Identity.resolve` (bearer tokens, Tailscale logins and tagged nodes, a trusted proxy header, the built-in sign-in's session cookie), grants, sign-in and device pairing with throttling, and the CLI `python3 -m vaultkit.identity` |
| `signin.py` | the built-in sign-in page and its POST, sign-out, Shiori's device pairing (`POST /api/pair`) and per-user preferences (`Prefs`, `GET/PUT /api/prefs`) over `identity.py`, as plain functions a room wires in a few lines |
| `nogonauth.py` | `*_AUTH=nogon` ([identity.md](identity.md#nogon-sign-in-authnogon), [nogon-login](services/nogon-login.md); formerly `histerauth.py` and `AUTH=hister`, before v0.41): v0.22 keeps each room's own host-only cookie (`__Host-<base>_<room>`, a room session from a one-time code: `resolve` answers `/machiya/callback` itself, `respond` redirects it; every check names the room, `X-Machiya-Room`, plus `<P>_AUTH_ACCEPT_ORIGINS`), takes room tokens (`Bearer mht_…`), and `TokenGate`/`token_gate_for` give a service with a gate of its own (machiya-mcp, smallweb) room tokens beside it; `load_for` with the start-up refusals, `NogonAuth.resolve` (the token, the `machiya_sso` id (renamed by `MACHIYA_SSO_COOKIE`, `sso_cookie_name`), the check against the helper with its cache and health flag, the Tailscale fallback or 503, the loop guard; v0.21: the automatic sign-in through `MACHIYA_SIGNIN_PROVIDER` and the account's shared preferences on `Result.prefs`), `signout` (with the signed-out marker), `forward_prefs` and `prefs_state` (a room's `/api/prefs` is the account's, [contracts/prefs.md](contracts/prefs.md)), `safe_return`, `nogon_headers(token_file)` (`Origin: nogon://` and the owner's token, re-read on change), default refusal pages; standard library only, tested in `tests/test_nogonauth.py` |
| `names.py` | Machiya's names after the rename ([contracts/nogon.md](contracts/nogon.md#names-hister-is-now-nogon)): `setting(name)` reads a `NOGON` setting and refuses one under its old `HISTER` name (`OldName`, naming the new one); `room_key()` reads a stored room id `hister` as `nogon`; `auth_mode()` refuses `AUTH=hister` (use `AUTH=nogon`) |
| `prefs.py` | v0.21, [contracts/prefs.md](contracts/prefs.md): the schema of the settings that follow a person (`SHARED`, `<app>.<key>`, `validate`, `schema()`; `python3 -m vaultkit.prefs` prints it as JSON), `Store` (per principal: values, `updated`, `rev`), `read_rows` and `merge` (the migration rule); tested in `tests/test_prefs.py`, with `ui/machiya.js`'s sync rules run in Node (`tests/js/prefs_sim.mjs`; its menus and pull to refresh in `tests/js/ui_sim.mjs`, from `tests/test_vaultkit.py`) |
| `verify.py` | drift check for a vendored copy |

Consumers: **Konbini** (the board), **Kura** (every note, search, API) and **Niwa** (the published garden). The principles are in [principles.md](principles.md).

## Vendored, not installed

Services copy the package in at a tag, so their builds need no network and no private-repo access:

```sh
./vendor.sh <service>/app v0.1.0     # from this repo's root     # -> <service>/app/vaultkit/ + VENDORED (version + sha256 per file)
python3 -m vaultkit.verify           # in the service: fails if the copy was edited in place
```

Each service's Dockerfile runs `python3 -m vaultkit.verify`, so an edited copy fails the build. To fix something, change it here, add a test, tag it, and re-vendor it into every consumer.

## Using it

```python
from vaultkit import Vault, Mirror, read_secret

m = Mirror("https://forgejo.example/owner/obsidian.git", "/data/repo", token=read_secret("/secrets/token"))
head, changed = m.update()          # clone, or fetch + hard reset
v = Vault("/data/repo", "personal")
v.revision = head                   # the index rebuilds when this changes
v.index()
html = v.render(v.get("Projects/Kura"), "", mode="all")
```

**Indexing** (v0.28). `index()` builds the new index aside and puts it in place at the end, so a reader in another
thread sees the previous index whole until the new one is ready. `read_notes()` re-reads only notes whose stat
(device, inode, size, modification and change times) changed since its last call for that root, and frontmatter goes
through LibYAML when PyYAML has it (aliases still refused; anything LibYAML refuses goes to the Python loader). The
tended dates walk the git history once, then only the commits added since; the same walk gives `Vault.tended_at`, each
note's commit time in seconds. On 3,000 notes and 400 commits, a re-index after a commit takes 0.14 s (1.64 s in 0.27).

**Hardening** (v0.29).
- **Trusted proxies:** `identity.load_for` and `nogonauth.load_for` read `<ROOM>_TRUSTED_PROXIES`, and an identity header from any other peer counts for nothing inside vaultkit too (`Identity.resolve(headers, client)`; pass `client=` to `NogonAuth.resolve`). `identity.trusted_proxies()` and `identity.peer_trusted()` replace the rooms' own copies.
- **Note classes:** a note's raw-HTML `class` survives only when every class is vaultkit's own (`task`, `wikilink`, `seed`, `mermaid`, `language-*`).
- **Remote images:** `render(..., remote_images="click")` shows an image from another site as a placeholder with a Load image button (`ui/machiya.js`), or a link on a retro page; the default `"load"` is unchanged, for API answers.
- **Pairing and devices:** a pairing code works once per room; a paired device's token lasts 90 days (older ones until 2027-01-06).
- **Room tokens:** rooms explain nogon-login 0.6.0's `token-expired`.

**Hister is now Nogon, stage 3** (v0.41, owner 2026-11-19: rename everything; [the names](contracts/nogon.md#names-hister-is-now-nogon)). The house's own names are Nogon's, and the old Machiya settings stop a room instead of being read:
- **`nogonauth`** (`NogonAuth`, `nogon_headers`) replaces `histerauth` (`HisterAuth`, `hister_headers`), which stayed one release as an alias and went in v0.42.0. `nogon_headers()` sends `Origin: nogon://` (Nogon v0.22 and later). Nogon's own session cookie is still `hister`, and stored names (the `hi:` preferences key, nogon-login's columns) don't change.
- **The room id is `nogon`**: `MACHIYA_ROOMS`, `shell.rooms()`, `NEIGHBOURS`, `prefs.APPS` and `machiya.js`'s `APPS`, the switcher's `data-room` and the Apps switch `show_nogon`. What people saved still reads: `hister=` in `MACHIYA_ROOMS`, a `machiya_show_hister` cookie, a switch a room's page kept, and an account's `apps_hidden` holding `hister` are read as `nogon` (a choice under `nogon` wins); writes say `nogon`, and an account row is rewritten at its next write. `machiya.css` and `machiya.js` also matched `data-room="hister"` and a `show_hister` switch, for a page that still used the old id (genkan); v0.42 dropped that. An extra room can't take `hister`.
- **Old settings refuse to start**, naming the new one: `<P>_AUTH=hister` (use `<P>_AUTH=nogon`) and any `<P>_HISTER_*` read through `names.setting()` without its `<P>_NOGON_*` twin (`names.OldName`, a `ValueError`; `nogonauth.load_for` and `token_gate_for` raise it as `IdentityError`). An old name beside its new one is ignored, and said once.
- **A browser signed in by its cookie** is `via="nogon"` (was `"hister"`); its log actor is `nogon:<user>`.

Re-vendoring v0.41, a room changes:
- `from vaultkit import nogonauth`: `nogonauth.NogonAuth`, `nogonauth.nogon_headers`, `nogonauth.load_for` and the rest (same names otherwise);
- its own comparisons: `names.auth_mode()` returns `"nogon"` and raises on `"hister"`; a principal's `via == "hister"` is now `"nogon"` (Kura's and Konbini's Settings, landing's Sign Out row);
- any `rooms()["hister"]` or `"hister"` room key it reads (it is `"nogon"`), and its tests' `AUTH=hister` and `*_HISTER_*` settings;
- its deployment: every `<P>_HISTER_*` setting read through `names.setting()`, and `AUTH=hister`, are now a start-up error (production already uses the NOGON names).

**Hister is now Nogon, the last step** (v0.42.0, owner 2026-11-20; the rename's stage 3d). What the 0.41 alias and the old-page matches kept for one release goes:
- **`histerauth.py` is deleted** (`HisterAuth`, `hister_headers` and the rest were the same objects as `nogonauth`'s). Every room, landing, machiya-mcp and nogon-login had re-vendored 0.41 and nobody imported it; genkan was on 0.41 too.
- **`ui/machiya.css` and `ui/machiya.js` no longer match a page that renders the old id:** the `.seal.icon[data-room="hister"]` selector, the `data-room="hister"` row in the Rooms menu and the old page's `data-set="show_hister"` switch (and its mapping to `show_nogon`) are gone, since no page renders them any more (genkan is on `nogon`).
- **What people saved still reads, for good:** `names.room_key("hister")` is `nogon`; a `hister` in an account's `apps_hidden` (and in `prefs.check`, `merge`, `shared_only`); a `machiya_show_hister` or `show_hister` cookie and a stored `show_hister` switch in the browser; `hister=` in `MACHIYA_ROOMS`. Writes say `nogon`. Tests cover each (`tests/test_names.py`, the prefs simulation).
- **Docstring links** in `names.py` and `nogonauth.py` point to [contracts/nogon.md](contracts/nogon.md) (they said `hister.md`).
- **The shell's output is byte-identical to 0.41** (`ExtraRoomsTest.UNSET_SHA256` is unchanged), and so is every rendered sample-vault note (336 renders: every note, each wikilink mode, retro on and off, remote images load and click). Only the two UI files changed, and only by those removals.

Re-vendoring v0.42, a room changes nothing, unless it still imports `histerauth` (use `nogonauth`; nothing in the stack does). It is not required now: a room takes 0.42 at its next release.

**Settings opens at its top, and the sheet's buttons clear iOS 26's blur** (v0.42.1, owner 2026-11-28, relayed by services):
- **The person button** (`header(who=…)`) and the Rooms menu's name row link to `/settings`, not `/settings#account`, so the sheet opens at the top instead of scrolled to Account. `settings_page`'s `#account` id stays, for a link that means it. The shell's only output change is those two hrefs (`ExtraRoomsTest.UNSET_SHA256` hashes to 0.42.0's with them put back).
- **The sheet's Cancel and Save** start at `--sat + 32px` in the installed iPhone app (`-webkit-touch-callout` + standalone + phone width), as the search box has since v0.34.0. At `--sat + 10px` their top edge sat in the system's edge blur and looked faded. A browser tab and the desktop keep 10px.

Re-vendoring v0.42.1, a room changes nothing.

**No unmotivated decoration** (v0.43.0, the owner's picks from a UI review, 2026-12-06):
- **The footer's status line** draws a dot only when it's stale (yellow) or down (red). A fine status is the text alone; until now a green dot marked every one. CSS only.
- **The footer's "Part of Machiya"** links to the project's site, `https://machiya-kobo.github.io/` (`shell.SITE_URL`, `rel="noopener"`), when there's no house room: a standalone room, the public garden's `house={}`, and the landing page itself. It was a bare `<span>`. With a `machiya` room, it still links to the landing page. `ExtraRoomsTest.UNSET_SHA256` changes for that alone (13 footers; with the span put back it hashes to 0.42.1's).
- **[style-guide.md](style-guide.md) rule 6** (no unmotivated decoration) and a line in [voice.md](voice.md) (copy is about the person's task). `tests/test_css_lint.py` holds `ui/machiya.css` and `site/style.css` to the rule: it fails on new uppercase, animation, gradients or `.badge`/`.live`/`.pulse` classes, with what's there today allowed by name.

Re-vendoring v0.43.0, a room changes nothing, unless its own tests pin the footer's `<span>Part of Machiya</span>` (none in the stack do).

**A documentation address in an error** (v0.43.1, 2026-12-07):
- **The trusted-proxy error's example address** is a documentation address (192.0.2.1/32). Message text only.

Re-vendoring v0.43.1, a room changes nothing.

**One bad note never stops a room** (v0.44.0, 2026-12-21). What a note can hold no longer decides whether the others can be read:
- **Frontmatter that can't be used reads as none.** `load_yaml` raises `yaml.YAMLError` and nothing else, and `note_front` returns `None`, for a date that doesn't exist (`2024-02-30`), a value its tag can't build, half a surrogate pair, nesting deeper than `MAX_NESTING` (32) and a whole number over `MAX_INT_BITS` (1024). A valid date is still a date. `broken_front(text)` tells a block that can't be used from no block.
- **A note that can't be read or indexed is left out**, and the rest of the vault is indexed. Each one is logged by path (`vault: <path>: <reason>`), once, and listed in `Vault.skipped` (`{path: reason}`) for a room's status, together with the notes shown without their frontmatter. `read_notes(root, skipped={})` fills the same dict for a caller that reads notes itself.
- **Reading a note takes time in proportion to its length.** The link and image patterns (`WIKILINK_RE`, `LINK_RE`, `EMBED_RE`, `MDIMG_RE`: same groups) read text once: a link's target is at most 512 characters, its heading, its alias and an image's alt text 1,024. The sanitizer and `first_paragraph` read once too. They use possessive quantifiers, so Python 3.11 is a must (as it was for the identity file).
- **Sizes and work have a limit** (`limits.py`), far above any note written by hand: a note over `MAX_NOTE` (2 MB) isn't indexed and is listed in `skipped`; one over `MAX_RENDER` (1,000,000 characters), or one that would take Python-Markdown or the sanitizer more than `BUDGET` units of work, renders as `limits.TOO_LARGE` ("This note is too large to render.") and is logged by path. The work is counted, not timed, so a note renders everywhere or nowhere. `limits.convert()` is `markdown.markdown()` with that count, for an app that renders Markdown of its own; it raises `limits.TooLarge`.
- **An edit changes its own key or nothing.** `edit_front` finds keys where the YAML parser says they are: quoted, written twice (one is left), over a list that isn't indented, or over text with blank lines. New tags go after the first key and everything under it. Empty frontmatter can be edited, and removing the last key leaves it empty. The result is read back, and `EditError` (422) is raised unless only the keys asked for changed and the body is byte for byte the same. CRLF stays CRLF; read and write the file with `newline=""` to keep it. `frontmatter.key_extent(lines, key)`, for an app that edits the file's own lines (Niwa), finds a key the same way, and raises `EditError` when the lines aren't keys.
- **Values and tags are quoted whenever they'd read back as something else** (`2025`, `yes`, `a #b`, a line break). `yaml_scalar` leaves a date bare only when it exists. An ordinary edit gives the same bytes as before.
- **Obsidian's `%% comments %%` are hidden**, on one line or over many, in `render()`, `Note.description` and `first_paragraph`, and a link inside one is no link or backlink. In code they are text (a fenced or indented block, a code span, a mermaid diagram's own `%%`). When in doubt, they are hidden: a comment that starts in an indented block and closes after it, or on a fence's opening line, is a comment. If the `%%` in the block could be code and the next one the start of a comment, both are hidden. A `%%` that opens a line and is never closed hides the rest of the note; one in the middle of a line is text (`100%%`). `visible(text)` (`regions.py`) does it for anything else an app makes from `Note.text`, which still holds everything: search, plain text, Gemini. Use it on a note's whole body, before cutting a part out.
- **A git token goes to its own server only.** `Mirror` scopes the token's header to the remote's scheme, host and port, and git follows no redirect while it carries one. A remote whose address redirects (a renamed repository, `http` to `https`) now fails, and `Mirror.failed` says so: set the address it redirects to. `auth_env(token, user, url=…)` scopes it for an app's own git calls; without `url` it only stops the redirects.
- **An image from another site always waits for a click** on a page that asks for it. An address is read as a browser reads it (`https:/host`, a backslash for a slash, the first of two `src`), and one that names another host without a scheme (`//host`, `/\host`) is dropped. A Mermaid diagram that could fetch something when it is drawn (an image, `url()`, `themeCSS`, a tag with a `style` or `src`) shows its source on those pages instead. The check errs on the careful side. `remote_images="load"` still leaves diagrams alone.
- **A file whose name isn't UTF-8 is left out** and listed in `Vault.skipped`, since no page could link to it. It used to stop the whole index. Git's output is now read so that such a name, or a note in another encoding, raises nothing.
- **A replay after a conflict keeps every byte it doesn't change**: CRLF line ends, text that isn't UTF-8, and a line separator inside a JSON string in the events files. A staged file that isn't UTF-8 is committed instead of raising. An app that edits a note should read and write it with `newline=""`, so its line ends stay too.
- **Code shows as it is written.** A `[[link]]`, an `![[embed]]`, an image or a callout marker inside a fenced or indented block or a code span is left alone in `render()` and in a description, and a link there is no link or backlink. It used to become a link's HTML, shown as text (a shell `[[ test ]]`, a mermaid `A[[box]]`). An alias may still hold a code span (``[[Note|`name`]]``). `outside_code(regex, text)` and `sub_outside_code(regex, f, text)` do the same for an app's own patterns.
- **Which token it was, and whether a person is there.** `Principal.label` is the name a token was given, when nogon-login's `/v1/check` answer has a `label` (one line, at most 80 characters, `""` otherwise): for a room's log, never for a decision. `Principal.at_browser` is true when a person signed in at a browser (`via` is `nogon`, `fallback` or `tailscale`), and false for a token, an app's session or a paired device: for an action only a person should take. `owner` keeps its meaning, and both come through `NogonAuth` and `TokenGate` as before.
- **What a credential is decides `via`, not where it was sent.** nogon-login's `/v1/check` answer says the `kind`. An id in the old shared cookie is a browser's (`nogon`) only when that kind is `browser`. An app's id is `app` wherever it sits, and so is an id a helper doesn't name (one before nogon-login 0.3.0). A room's own cookie works as before, and nothing sent in a header is a browser. `Result.from_cookie` says whether the credential came in a cookie.
- **Only a browser falls back.** While sign-in is down, the tailnet login admits a request that has the room's own cookie or no credential. One that presents a token or an id, in a header or in the old shared cookie, gets a 503.
- **A settings write the sign-in service refuses is a 403.** `forward_prefs` passes on its answer to a token or an app that may only read (nogon-login 0.13). Before, it was a 401 that asked for a sign-in.
- **`edit_front` writes lists of strings.** A value in `scalars` may be a list: it is written as `key:` and one `  - item` a line, in place of whatever the key held (a flow list, a block list with the comments in it, a single value). Items are quoted where they need to be, a `[[link]]` always. An empty list removes the key. Anything in the list that isn't a string is an `EditError` (422), and the list is read back like every other value.

Re-vendoring v0.44.0, a room must run on Python 3.11 or later. It changes nothing else to keep working, but should:
- show `Vault.skipped` on its status page;
- pass `Note.text` through `visible()` before it makes anything else from it (a search index, plain text, a feed), and use `sub_outside_code()` for its own link patterns;
- use `limits.convert()` in place of `markdown.markdown()`, and catch `limits.TooLarge`;
- read and write a note it edits with `newline=""`, and answer an `EditError` as before (its status can now be 422);
- pass the remote's address to `auth_env(token, user, url=…)` if it calls git itself, and check that no configured address redirects;
- ask `Result.from_cookie`, not `via == "nogon"`, whether a write needs the same-origin check (Niwa);
- drop its own guards around `note_front` and its copies of `edit_front` or `yaml_scalar`, if it has any: `edit_front` takes lists of strings now (Konbini's `dependsOn` and `repos`).

**Every Python-Markdown from 3.11 to 3.11.4** (v0.44.1, 2026-12-21). v0.44.0 didn't import with 3.11.1 or later, which an image that installs `markdown>=3.11` gets. The limit on a note's work counts inside Python-Markdown's own classes, and 3.11.1 replaced the ones for emphasis:
- **Tested with 3.11, 3.11.1, 3.11.2, 3.11.3 and 3.11.4**, the newest on that day: the output is `markdown.markdown()`'s own on each. `limits.TESTED` names the oldest and the newest.
- **`tools/test-markdown` runs the tests with the oldest and the newest version.** It installs both beside the venv's own, and fails when PyPI has a newer one than `limits.TESTED` names. Run it before every vaultkit release.
- **A later Markdown that renames something doesn't stop a room.** What only saves time is left out. A pattern vaultkit doesn't know is counted from outside, as if each use read the rest of the text, and a `RuntimeWarning` says so. Only when the limit can't work at all does the import fail, with the version it found and the ones it is tested with. Importing vaultkit renders a few short texts to find out (about 30 ms).
- **The verdict belongs to a version.** The work is still counted, not timed, but a newer Markdown does some of it differently, so a very odd text can be too large with one version and not with another. No ordinary note comes near.
- **A paragraph with very many links is quick with 3.11.4 too**, which reads the whole paragraph again after each link: 1,200 links took it 15 seconds. The text and the links are the same.
- **Spaces after a code fence are counted.** A fence line with many thousands of them could still keep a page waiting in v0.44.0, with any Python-Markdown.
- **A file name stays on one line of the log:** a line break or another control character in it is written as an escape (`notes.for_log`).

Markdown's own output changed a little from 3.11 to 3.11.4: a `*` in a list of file patterns (`*.a, *.b`) is text more often, where 3.11 took two of them for emphasis.

Re-vendoring v0.44.1, a room changes nothing.

**Room for a finger** (v0.44.3, 2026-12-22), in `ui/machiya.css`, on phones and any touch screen (`(max-width: 760px), (pointer: coarse)`; a mouse sees no change):
- **Settings' pickers and text fields are 16px.** iOS zooms the page when a smaller field gets the focus.
- **The Rooms menu's rows are 44px**, in the header and in the tab bar's sheet, and Sign Out stands apart from the row above it. The menu is never higher than the screen: it scrolls.
- **The header's tabs answer over 44px** and look the same.
- **Back is one rule.** `.topbar > .back` is the installed app's quiet arrow. A room drops its own `.back` rule.
- **The offline page can lead somewhere.** `shell.offline(room, link=("/visit", "Open the Garden"))` adds a second button. Without `link` the page is the same to the byte. The worker's new `ahead` option keeps the linked page on the device before anyone has opened it ([ui.md](ui.md), Service worker).

Re-vendoring v0.44.3, a room deletes its own `.back` rule. Kura and Niwa had one with the same look; Konbini had none, and its button color showed.

**Escape keeps your place** (v0.44.4, 2026-12-24), in `ui/machiya.js`: Escape in an open menu (`details.rooms`, `details[data-menu]`) puts the keyboard back on the button that opened it. The focus was lost, and the next Tab began at the top of the page. When the focus is outside the menu, it stays where it is.

Re-vendoring v0.44.4, a room changes nothing.

**The offline copies tell the truth** (v0.44.2, 2026-12-22), in the shared service worker (`ui/machiya-sw.js`) and the offline page:
- **A slow answer is waited for.** A page with no stored copy that took longer than 2.5 s showed `/offline` although the answer was on its way, as when a phone's VPN wakes up. A stored copy still shows after 2.5 s; without one, `/offline` shows only when the network fails.
- **A page that is gone is forgotten.** A 404 or a 410 drops the stored copy, as `no-store` already did. A note that was deleted, renamed or unpublished stayed readable offline after its address had answered 404.
- **Try Again asks for the same page.** `shell.offline()`'s button links to the page's own address (`href=""`), not to `/`.

Re-vendoring v0.44.2, a room changes nothing. Its worker's cache gets a new name, so an open page shows "New Version · Reload" once.

**One top menu** (v0.30, owner 2026-10-10). `shell.header()` takes `below=` (an app's own HTML for a row inside the pinned header, under the search: Konbini's stats and alert row, replacing a string replace) and `cls=` (extra classes on the header). From 1100px `ui/machiya.css` lays the header out as one row: mark, wordmark, tabs, then at the right the app's own tools (Kura's vault chip, genkan's status pill), the search pill, Rooms, person and gear (v0.31, owner 2026-10-11; v0.30 centred the pill between the tabs and the tools, so it moved with each room's tab count). The pill's width depends only on the window (`clamp(180px, 75vw - 540px, 420px)`; v0.31.2, owner 2026-10-11: three quarters of v0.31.0's `clamp(240px, 100vw - 720px, 560px)`), so the pill, Rooms and the gear sit in the same place in every room; its text is 15px (v0.31.4, owner 2026-10-11; 13px, the tabs', in v0.31.3 read too small); at every width the field is 38px tall, a fixed height (v0.31.4: Shiori Search's field as Safari draws it; v0.31.3's 44.4px) and, focused, shows one solid 2px ring on its edge (outline-offset -2px), as Shiori Search does; narrower, and on phones, the pill stays the second row as before. The markup is unchanged (the pill is still the `.searchrow` after the top bar), so no app changes to get the layout. `ui/machiya.js` publishes the pinned header's height as `--hdr-h` on `<html>`, so an app's sticky row under it needn't measure it. Apps that don't use `header()` (genkan) copy the same CSS and follow the same rule. Settings opens as a sheet over the page, with ✕ Cancel and ✓ Save, and the page no longer sets a status-bar style (v0.32, owner 2026-10-14; [ui.md](ui.md#the-settings-sheet-v032)). On phones, one tab is lit at a time (v0.31.5, owner 2026-10-14): while the tab bar's Rooms sheet is open, Rooms is the lit tab and the page's own tab goes plain until it closes. A long subtitle (a note's title) is cut with an ellipsis (v0.30.1: at most 14vw, between 96 and 320px) so it never wraps the row, and the tools stay at the right when there is no search pill.

**A note is data, never code** (v0.13). `render()` returns clean HTML (`vaultkit.sanitize.clean`): raw HTML in a note
keeps only known tags and attributes; scripts, styles, frames, forms and event handlers are dropped, and a link or
image keeps only an `http(s)`, `mailto`, `obsidian`, `gemini` or `gopher` URL (or a relative one). `- [ ]` / `- [x]`
items become disabled checkboxes (`li.task`), bare URLs in the text become links (never inside `<a>`, `<code>` or
`<pre>`), and table alignment is an `align` attribute, not a style. An API answer read outside the room uses
`clean(html, base=URL, schemes=API_SCHEMES)` (relative URLs made absolute, gemini/gopher dropped).

Behind the sanitizer, every HTML page a room serves carries `shell.security_headers()`: a Content-Security-Policy
(`script-src 'self'`: no inline script and no `on…=` attributes anywhere in a room's own markup either; images from
anywhere; forms and frames only to and by the room), `X-Content-Type-Options: nosniff` and `Referrer-Policy:
same-origin`.

**Themes** (v0.15): `vaultkit.palettes` holds ten palettes, each with a dark and a light variant, and writes machiya.css's palette section (`css()`). `shell.prefs()` reads the `palette` cookie (`machiya_palette` when shared) into `ctx.palette`, `page()` puts `palette-<key>` on `<body>` and uses the palette's bar colours in the theme-color metas, and `appearance_section` (now titled Display) offers Theme (the palette) and Appearance (System / Light / Dark). Rooms pass `ctx.palette` to `manifest_colors`.

**The installed app's colours** (v0.14): `shell.manifest_colors(theme, headers, palette)` gives the manifest's
`background_color` and `theme_color` (the splash screen and title bar): Night or Day as chosen, and with System the
device's own scheme when the browser sends `Sec-CH-Prefers-Color-Scheme` (`security_headers()` now includes the
`Accept-CH` that asks for it), else Night, plus `user_preferences.color_scheme_dark` for browsers that read per-scheme
manifest colours. Serve the manifest with `Vary: ` + `shell.MANIFEST_VARY` and `Cache-Control: no-cache`. An Android
install keeps the colours it saw when installed; iOS draws its own launch screen.

Shared page pieces (v0.13): `shell.title(room, what)` ("Lantern - Kura"), `shell.message(heading, text, actions)`,
`shell.not_found(room, what)`, `shell.offline(room, link=None)` (the precached `/offline`: no status line, no network named; `link` is a second button, `(href, label)`),
`signin.needed(room, next, ctx, signin=True)` (the 401 page: the plain header, no Rooms switcher), and `who=` on
`header()` / `page()` (the signed-in name: a person button to `/settings`, and a row in the phone's Rooms
sheet; both went to `/settings#account` until v0.42.1). `settings_page` gives each section an id (`#account`); `appearance_section(ctx, synced=True)` says the theme
follows the person when the page has a `prefs_url`.

Turning identity on for the first time is one command:

```sh
python3 -m vaultkit.identity [--file PATH] setup [--owner NAME] [--tailscale LOGIN] [--password] [--proxy LOGIN] \
    [--rooms kura,niwa,konbini,mcp] [--yes]
```

PATH defaults to `$MACHIYA_IDENTITY_FILE`, else `./machiya-identity/identity.toml` (the directory is created 0700).
A new file and its `session.key` are written as `init` writes them (0600), with an owner (`owner` unless `--owner`: a
person, `owner = true`, a random id) and the logins asked for; `--password` asks twice (at least 12 characters). On a
TTY with none of these flags (and no `--yes`) it asks for a Tailscale login and whether to set a password. It never
overwrites: on an existing file it validates it, refuses when another principal is the owner, and only adds the
requested logins to the owner (a login another principal holds, or replacing a password, is refused). It also refuses
to leave the owner with no way to sign in. Then it prints, per room in `--rooms`, the lines to paste
(`MACHIYA_IDENTITY_FILE=<absolute path>`; with a password, `<PREFIX>_SIGNIN=1` and the room's public-URL setting
(`KURA_PUBLIC_URL` / `NIWA_PUBLIC_URL` / `KANBAN_BOARD_URL`) to fill in; with a Tailscale or proxy login,
`<PREFIX>_BIND_BEHIND_PROXY=1` for a Docker or sidecar setup; prefixes `KURA`, `NIWA`, `KANBAN`, `MCP`) and the next
steps for the rooms asked for: mount the directory read-only, then (with `mcp`) `add`, `grant` and `token mint`, and
(with `kura`) `pair` for Shiori.
It never prints a password, hash or key. Exit codes: 0 done, 2 usage, 1 refused (nothing written).

A room's owner gate, once it reads an identity file (`MACHIYA_IDENTITY_FILE`):

```python
from vaultkit import identity

ident = identity.load_for("konbini", os.environ, bind=BIND)   # None without the file: keep the old *_USERS gate
who = ident.resolve(self.headers, client=self.client_address[0])
for c in who.cookies:                                         # a renewed or cleared session
    self.send_header("Set-Cookie", c)
if not who:                                                   # 401: no or a bad proof; 403: nobody in the file
    return self.send(who.status, who.error)
if not who.principal.can("konbini", "write"):
    return self.send(403, "not allowed")
```

`principal.vaults()` is Kura's scope: `"*"` for the owner, else vault names plus `"default"`/`"shared"`. Mount the
identity file's **directory** read-only into the room (the CLI replaces the file atomically, and a file mount would
keep the old one).

`load_for(..., secure=True)`: the session cookie gets `Secure`, and `signin` counts only an https page as
same-origin. A room passes `secure=False` only when it is really served over plain http (no https public URL: a
localhost or LAN setup), since a browser drops a `Secure` cookie set over http. Leave it on whenever a proxy in front
speaks https. (Niwa will take it from `NIWA_PUBLIC_URL`'s scheme or a `NIWA_SECURE_COOKIES` setting.)

### Sign-in, pairing and preferences (`vaultkit.signin`)

Every function takes the request's headers (http.server's message, or any mapping with `.get`), its body as bytes and
the client address, and returns `(status, [(header, value), ...], body bytes)`:

| Route | Call | What it does |
|---|---|---|
| `GET /signin` | `handle_get(ident, headers, query)` | the form (name, password, a hidden `next`) in the shared shell; 404 when sign-in is off |
| `POST /signin` | `handle_post(ident, headers, body, client, origins)` | same-origin only (403); urlencoded, at most `MAX_FORM` (4 KB); 303 to the safe `next` with the session cookie; the page again with 401 (one message for a wrong name or password) or 429 (throttled) |
| `POST /signout` | `handle_signout(ident, headers)` | same-origin only (403); clears the cookie and (v0.13) the browser's HTTP cache (`Clear-Site-Data`), 303 to `/`; machiya.js empties the offline copies before posting |
| `POST /api/pair` | `handle_pair(ident, headers, body, client)` | `{"code", "device"}` (JSON, at most 1 KB) → `{"token": "mcd_…", "principal"}` or `{"error"}` with 401/429; no cookie, so no same-origin rule |
| `GET/PUT /api/prefs` | `handle_prefs(prefs, principal, method, headers, body, secure, origins)` | the room's own store ([contracts/prefs.md](contracts/prefs.md)): `{"v", "rev", "prefs", "updated"}` with `ETag: "<rev>"` (`If-None-Match`: 304); a PUT merges only the keys sent (`null` removes), checked against the schema (400), all or nothing. In nogon mode with the helper the room forwards instead (`nogonauth.forward_prefs`) |

- **Same-origin** (`same_origin(headers, secure, origins)`): `Origin`, or `Referer` when there's no `Origin`, must
  be one of the room's own `origins` (its public address(es); every handler takes `origins=`), or without those
  have the request's own `Host`, over https only. **Over plain http a room must pass `origins`**: there `Host` and
  `Origin` both come from whatever page pointed its name at the room (DNS rebinding), so without them every
  same-origin check refuses. Neither header, `null`, a duplicate or another host is a refusal.
  A prefs PUT proven by a bearer token (`principal.via` `token:…`/`device:…`) needs no `Origin`; one made with a
  session cookie, a Tailscale or proxy login or open mode does (all of those ride along with any request a browser
  makes).
- **`next`** (`safe_next`): one leading `/`, not `//` or `/\`, no control characters or whitespace, at most 2048
  characters, never `/signin` or `/signout`; anything else is `/`. Non-ASCII is percent-encoded.
- **Bodies:** `read_body(headers, rfile, limit)` reads at most `limit` bytes (`MAX_FORM`, `MAX_PAIR`, `MAX_PREFS`) and
  answers None for a larger, chunked or short body: answer 413 and close the connection.
- **Preferences** (`Prefs(path)`, a `prefs.Store`): table `prefs(principal, key, value, updated)` keyed by the
  principal's id in the room's own SQLite file, plus `prefs_rev(principal, rev)` (v0.21; an older file opens as it is).
  `snapshot(principal)` → `(rev, values, updated)`, `write(principal, changes)`; the older `get_all(principal)` and
  `put(principal, changes)` (keys `[a-z0-9_.-]{1,64}`, values of at most 4 KB, at most 100 keys; `PrefsError`) stay.
  `handle_prefs` checks every PUT against the schema in `vaultkit.prefs`. The shared ones also travel as the
  `machiya_*` cookies, the first-paint and offline path.
- Sign-in pages answer `Cache-Control: no-store` and refuse framing (`X-Frame-Options: DENY`,
  `frame-ancestors 'none'`). Every JSON answer is `no-store`.

Wiring, in a room's `http.server` handler (Kura shown; `ident` from `load_for`, `prefs = signin.Prefs(DB)`):

```python
from vaultkit import signin

def reply(self, status, headers, body):
    self.send_response(status)
    for k, v in headers:
        self.send_header(k, v)
    self.send_header("Content-Length", str(len(body)))
    self.end_headers()
    self.wfile.write(body)

# do_GET
if path == "/signin":
    return self.reply(*signin.handle_get(ident, self.headers, url.query))
# do_POST: these three before the room's own gate (they are how you get past it)
limits = {"/signin": signin.MAX_FORM, "/signout": signin.MAX_FORM, "/api/pair": signin.MAX_PAIR}
if path in limits:
    body = signin.read_body(self.headers, self.rfile, limits[path])
    if body is None:
        self.close_connection = True
        return self.reply(413, [("Content-Type", "text/plain")], b"request body too large\n")
    if path == "/signin":
        return self.reply(*signin.handle_post(ident, self.headers, body, self.client_address[0]))
    if path == "/signout":
        return self.reply(*signin.handle_signout(ident, self.headers))
    return self.reply(*signin.handle_pair(ident, self.headers, body, self.client_address[0]))
# /api/prefs (GET and PUT): after the room's gate (and its read grant), as the resolved principal
if path == "/api/prefs":
    body = signin.read_body(self.headers, self.rfile, signin.MAX_PREFS) if self.command == "PUT" else b""
    status, headers, out = signin.handle_prefs(prefs, who.principal, self.command, self.headers, body, ident.secure)
    return self.reply(status, headers + [("Set-Cookie", c) for c in who.cookies], out)   # a renewed session
```

Behind a proxy, `client` is the proxy's address for everyone, so the per-address throttles (20 sign-in failures, 5
pairing tries per window) are shared; the per-name one (5) still holds. A room with sign-in on links to `/signin` from
its 401 page and offers a sign-out button (a same-origin form post) in its settings.

**Preferences without an identity file.** A room with no `MACHIYA_IDENTITY_FILE` (`load_for` gave None) keeps its
old gate (`*_USERS`, or open mode's Host allow-list), and that alone decides who gets in. `identity.ambient(auth,
headers)` only names whose preferences these are, so the room calls it only after the old gate admitted the request:

- `"tailscale"`: the one `Tailscale-User-Login` as `Principal(login, "person", owner=True, via="tailscale",
  uid=tailscale_uid(login), tailscale=(login,))`; None when the header is missing, empty, sent twice or holds a
  control character. `tailscale_uid(login)` is always `"ts:"` + the first 32 hex digits of the SHA-256 of the
  trimmed, lowercased login: 35 characters however long the login, and no email address in the room's database.
- `"open"`: `OPEN_OWNER` (uid `":open"`).
- anything else: None (no preferences: `handle_prefs` answers 401).

```python
# /api/prefs without an identity file: after the room's *_USERS gate admitted the request
who = identity.ambient(AUTH, self.headers)                  # AUTH: the room's own tailscale | open setting
status, headers, out = signin.handle_prefs(prefs, who, self.command, self.headers, body, SECURE, ORIGINS)
```

These principals are not bearer, so a PUT still needs same-origin with the room's `origins`.

Konbini subclasses `Vault` to plug in its own cache: `key()` returns the board's HEAD + revision, and `source()` returns its timeline's note list.

### Response and fetch safety (`vaultkit.websafe`, v0.22)

What every room does with it (the sweep of 2026-10; the per-room findings are KURA-1, NIWA-1, KONB-2, NIWA-4..6, KONB-7, KONB-10):

```python
from vaultkit import websafe, shell

# every answer: HTML pages already send shell.security_headers(); everything else (JSON, text, CSS, images, 3xx):
for k, v in websafe.base_headers(): self.send_header(k, v)

# /a/<file> from the vault: never the room's own headers
for k, v in websafe.asset_headers(rel): self.send_header(k, v)        # Content-Type included

# a redirect built from the request: percent-encoded, never //host, never a CR/LF
self.send_header("Location", websafe.location(path))                  # or websafe.header_value(url) for a full URL

# link checkers (outside URLs): public addresses only, on every hop
with websafe.public_opener().open(req, timeout=10) as r: ...            # raises websafe.Blocked for a private one

# a call that carries a token (Nogon, another room): no redirect is ever followed
with websafe.token_opener().open(req, timeout=10) as r: ...

# a writer: the path to write, or ValueError (a symlink, .., an absolute path)
path = vaultkit.safe_path(vault_root, rel)
```

A Mirror's caller checks `m.failed` after `m.update()` and reports it instead of a fresh "synced" (MACH-F-4).

## Tests

`tools/test-markdown` runs them with the oldest and the newest Python-Markdown vaultkit supports (v0.44.1; it needs pip and `pyyaml`). With the one that is installed: `python3 -m unittest discover -s tests`, run in any service image (it needs `markdown` 3.11 or later and `pyyaml`, which a bare host may lack; since v0.22 vaultkit refuses to import with an older markdown, which can run out of memory on one note):

```sh
docker run --rm --user 1000:1000 -e HOME=/tmp -v "$PWD":/v -w /v --entrypoint python3 <registry>/konbini:<tag> -m unittest discover -s tests
```
