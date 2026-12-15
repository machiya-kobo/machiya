# file-import (files from your other computers)

file-import sends the files in a few folders on your laptop or desktop to [Nogon](nogon.md), so [Shiori](shiori.md) can search them with the rest. It runs on that computer, on a schedule, and calls Nogon's own CLI, `nogon import file`. **It never sends a private vault.**

- **Code:** [contrib/file-import/](../../contrib/file-import/), one stdlib Python 3 script. Its README has every setting and the tests.
- **Where:** each computer whose files you want to search. It listens on nothing.
- **Needs:** Nogon's CLI (`nogon`) on that computer, the same version as your server (v0.22.0 in the reference compose), and your Nogon token.

## What it does

```mermaid
flowchart LR
    f["your folders<br/>(laptop)"] --> w["nogon_file_import.py<br/>walks, leaves out vaults,<br/>hidden and secret files"]
    w -->|"nogon import file --source laptop -- file…<br/>token in the environment"| c["nogon CLI<br/>extracts the text locally"]
    c -->|"POST /api/add"| n["Nogon<br/>remote-file://laptop/…"]
    s["Shiori"] -->|"search"| n
```

1. It walks each folder you name.
2. It leaves out what must stay home (below).
3. It hands the rest to `nogon import file`, 50 files a call, with your computer's hostname as the source.
4. The CLI extracts each file's text on your computer and sends it to Nogon, which stores it as `remote-file://<host>/<full path>`.

Files: Markdown, plain text, Org, PDF and Word (`.docx`). Every run sends every file again, and the CLI replaces each one.

## Private vaults never leave the computer

Owner decisions (2026-12-15): Shiori's file search may hold text from files on other computers, through Nogon (01M9WA6FS7). **Private vault folders are never imported**: Machiya's importer skips them, so their text never reaches Nogon, and Shiori has no rule of its own (01M9WA99HX).

A private vault is one that is neither your default vault nor a `+shared` one ([contracts/kura-api.md](../contracts/kura-api.md#vaults)). file-import can't ask Kura, so it fails closed:
- **Every Obsidian vault is private** (any folder with a `.obsidian/` folder in it) until you list its root with `--allow-vault`. The list is empty by default.
- It checks the folder you name, every folder above it, and every folder it meets while walking. A vault met while walking is skipped and its siblings still go. A private vault inside an allowed one stays private.
- It checks the **real path**, after resolving every symlink, so a link can't bring a vault's file in. It never follows a symlinked folder, and it refuses a file whose link leads out of the folder it was found in.
- A folder it can't look into counts as a vault.

It also leaves out:
- hidden files and folders (`.git/`, `.config/`, `.trash/`, …);
- files named like secrets, as [code-import](code-import.md) does: `.env*`, `*.pem`, `*.key`, `id_*`, `*.gpg`, `*.age`, `secrets*`, `*.p12`, `*.pfx`, `*.kdbx`;
- Nogon exports, `.7z` archives and HTML. The CLI would read those as documents at the URLs inside them, not as your files.

The log says how many files it left out and why, never their names or text.

## Machines and folders

> **To fill in.** The owner names the computers and folders later. Until then nothing runs anywhere.

| Computer (source) | Folders | Allowed vaults |
|---|---|---|
| `laptop` (example) | `~/Documents`, `~/Projects` (example) | none |

## The CLI (Nogon v0.22.0, tested)

- `nogon import file [FILE_OR_FOLDER…]` takes files and folders. Given a folder, it walks it itself, skipping hidden paths, and it knows nothing of vaults. So file-import **only ever passes files**, after its own checks, and puts `--` before them.
- `--source` names the computer in each URL. It defaults to the hostname the CLI sees. file-import passes the short, lowercase hostname (`laptop`, not `Laptop.local`), so the URLs don't move.
- The token comes from the CLI's config (`app.access_token`), the `NOGON__APP__ACCESS_TOKEN` environment variable, or `--token`. The server comes from `server.base_url`, `NOGON__SERVER__BASE_URL`, or `--server-url`. file-import uses the environment and never the flags, so the token is never in a process list.
- Every document gets the CLI's default label, `import`. file-import never passes `--allow-sensitive`, so Nogon's own sensitive-content check still runs.
- The CLI never removes anything: a file you delete or move stays in Nogon until you delete it there.
- It exits non-zero when a file fails, and file-import logs that call as failed.

## Installing it

On each computer:
1. Install Nogon's CLI (see [Nogon's docs](https://nogon.eu/)) and check it with `nogon --version`.
2. Copy `nogon_file_import.py` to `~/.local/bin/`, and [`file-import.ini.example`](../../contrib/file-import/file-import.ini.example) to `~/.config/nogon/file-import.ini`. Fill in the folders, and any vault you mean to send.
3. Put your Nogon token in `~/.config/nogon/token`, `chmod 600`, from your secret store (for example `pass show nogon/token`).
4. Look first: `python3 ~/.local/bin/nogon_file_import.py --config ~/.config/nogon/file-import.ini --dry-run` prints every file it would send.
5. Run it by hand once without `--dry-run`, then on a schedule:
   - Linux: the systemd user [service and timer](../../contrib/file-import/systemd/), every 6 hours;
   - macOS: the [LaunchAgent](../../contrib/file-import/launchd/), every 6 hours. macOS asks once for access to Documents.

Keep the schedule out of Nogon's backup window: calls hang while it's stopped.

## Credentials

- Your Nogon token, in a file only you can read, filled from your secret store, or in the CLI's own config.
- file-import reads it and hands it to the CLI in its environment. It never puts it in argv, a URL, a log or a file in a repository, and it refuses a server URL with a user, password or query.
- On a shared computer, anyone who can read your files or your processes' environment can read the token. Use a computer only you sign in to.

## What it never does

- It never sends a file inside a vault you haven't allowed, a hidden file, or a file named like a secret.
- It never logs a refused file's name or text.
- It never deletes from Nogon: removing a folder from the list, or a file from disk, leaves the old documents there. Delete them with Nogon's CLI, by URL: `nogon delete --dry "url:remote-file://laptop/Users/you/old.md"`, then without `--dry`.
- It never sends files from a computer you haven't set it up on, and the server never reaches into your computer: the computer sends.
