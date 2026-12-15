# file-import

Puts the files in a few folders on your computer into [Nogon](../../docs/services/nogon.md), so Shiori can search them. It walks the folders you name and hands each file it may send to Nogon's own CLI, `nogon import file`, with your computer's hostname as the source. **It never sends a private vault**: any folder holding `.obsidian/` stays home unless you list it.

One stdlib Python 3 script ([`nogon_file_import.py`](nogon_file_import.py)), Python 3.9 or later, no packages. The service page is [docs/services/file-import.md](../../docs/services/file-import.md).

## What a run does

1. **Walks each folder** you give, without following symlinked folders.
2. **Leaves out**, on the real path after every symlink is resolved:
   - **anything inside an Obsidian vault** (a folder with a `.obsidian/` folder): the folder you name, any folder above it, or one found while walking. Only a vault root you list with `--allow-vault` (your default vault, a shared one) is sent. Every other vault counts as private, and the list is empty by default;
   - hidden files and folders (a name starting with `.`) below the folder you name;
   - **files named like secrets**: `.env*`, `*.pem`, `*.key`, `id_*`, `*.gpg`, `*.age`, `secrets*`, `*.p12`, `*.pfx`, `*.kdbx` (any case; the symlink's own name and its target's both count);
   - a file whose symlink leads out of the folder it was found in;
   - anything but `.md`, `.markdown`, `.txt`, `.org`, `.pdf` and `.docx` (`--extensions` changes the list). `.json`, `.jsonl`, `.7z`, `.html`, `.htm` and `.xhtml` are never sent, even when listed: the CLI reads a Nogon export as documents at whatever URLs it names, and HTML with a canonical link as that web page.
3. **Sends what's left** in batches of 50 (`--batch`): `nogon import file --source <host> -- <file>…`. Nogon stores each file as `remote-file://<host>/<full path>`, its text extracted on your computer.
4. **Logs one line**: files sent, and what it left out, by count and reason. It never logs a refused file's name or text.

```
file-import: source laptop: 812 files sent in 17 calls; refused: 3 named like a secret, 41 hidden; folders left out: 2 private vaults, 9 hidden; skipped: 120 not a document type
```

`<host>` is `socket.gethostname()` cut at the first dot and lowercased: `Laptop.local` sends as `laptop`. Keep it stable (on a Mac, `sudo scutil --set HostName laptop`), or a renamed computer sends every file again under a new URL.

## Settings

Folders come as arguments, from a config file, or both.

| Flag | Config key | |
|---|---|---|
| `FOLDER…` | `folders` (one per line) | the folders to send |
| `--allow-vault DIR` (repeatable) | `allow_vaults` (one per line) | a vault root that may be sent: your default vault, or a shared one. Must hold `.obsidian/` |
| `--token-file FILE` | `token_file` | your Nogon token on the first line. Unset: the CLI uses its own config (`app.access_token`) |
| `--server-url URL` | `server_url` | Nogon's address, e.g. `https://nogon.example.ts.net`. Unset: the CLI's own config. A URL with a user, password or query is refused |
| `--extensions ".md .txt"` | `extensions` | the file types to send |
| `--batch N` | `batch` | files per CLI call (default 50) |
| `--nogon PATH` | `nogon` | the CLI (default: `nogon` on `PATH`) |
| `--timeout S` | | seconds per CLI call (default 600) |
| `--dry-run` | | print the files that would be sent; send nothing |

The config is INI with one `[file-import]` section; [`file-import.ini.example`](file-import.ini.example) has every key.

**The token** goes to the CLI in its environment (`NOGON__APP__ACCESS_TOKEN`), never in argv (no `--token`), a URL or a log. The server address goes as `NOGON__SERVER__BASE_URL`. Both are the CLI's own config settings, tested on Nogon v0.22.0. A token file that's missing, empty or not one word stops the run without echoing it.

Exit codes: 0 done, 1 a CLI call failed (the others still ran), 2 a settings error (nothing sent).

## Running

```sh
python3 nogon_file_import.py --dry-run ~/Documents                       # what would go, nothing sent
python3 nogon_file_import.py --token-file ~/.config/nogon/token \
    --server-url https://nogon.example.ts.net ~/Documents ~/Projects
python3 nogon_file_import.py --config ~/.config/nogon/file-import.ini
```

On a schedule, every 6 hours: [`systemd/`](systemd/) has a user service and timer (Linux), [`launchd/`](launchd/) a LaunchAgent (macOS). Each file says how to install it, and both read `~/.config/nogon/file-import.ini`. Every run sends every file again (the CLI replaces each document), so don't run it often, and keep it out of Nogon's backup window.

## Tests

```sh
cd contrib/file-import && python3 -m unittest discover -s tests
```

They run the script as you would, against a fake `nogon` on `PATH` that records every call. They cover a plain folder, a folder that is a vault, one inside a vault, a vault met while walking (its siblings still go), allowed vaults, symlinks into a vault, secret-named and hidden files, exports and HTML, the hostname as the source, and that no token reaches argv or the log.
