#!/usr/bin/env python3
"""nogon_file_import - send the files in a few folders on this computer to Nogon, so Shiori can search them.

It walks the folders you name and hands the files it may send to Nogon's own CLI, `nogon import file`, a batch at a
time, with this computer's hostname as the source (Nogon stores each one as `remote-file://<host>/<path>`).

What it never sends (fail closed, checked on the real path after every symlink is resolved):
- anything inside an Obsidian vault (a folder holding `.obsidian/`: the folder you name, one above it, or one found
  while walking), unless that vault's root is listed with --allow-vault. Every vault is private until you allow it;
- hidden files and folders, below the folder you name;
- files named like secrets (.env*, *.pem, *.key, id_*, *.gpg, *.age, secrets*, *.p12, *.pfx, *.kdbx);
- a file whose symlink leads out of the folder it was found in;
- anything but the document types below (no Nogon exports, archives or HTML: those would not be file snapshots).

The token comes from a file (--token-file) and reaches the CLI in its environment, never in argv, a URL or a log.
Logs carry counts and reasons, never a refused file's name or text. Stdlib only; Python 3.9 or later.

Usage: nogon_file_import.py [--config FILE] [--allow-vault DIR]... [--dry-run] [FOLDER...]
The README next to this file and docs/services/file-import.md have the rest.
"""
import argparse
import configparser
import fnmatch
import os
import shutil
import socket
import stat
import subprocess
import sys
from urllib.parse import urlsplit

VERSION = "0.1.0"

# The same list as code-import's secret-name rule (stack/code-import/README.md), matched case-insensitively.
SECRET_NAMES = (".env*", "*.pem", "*.key", "id_*", "*.gpg", "*.age", "secrets*", "*.p12", "*.pfx", "*.kdbx")

# What `nogon import file` (v0.22.0) turns into a remote file snapshot.
DEFAULT_EXTENSIONS = (".md", ".markdown", ".txt", ".org", ".pdf", ".docx")
# Never sent, even when listed: the CLI reads a Nogon JSON export (or a .7z holding one) as documents at whatever URLs
# it names, and an HTML file with a canonical link as that web page. None of them would be a file from this computer.
NEVER_EXTENSIONS = (".json", ".jsonl", ".7z", ".html", ".htm", ".xhtml")

DEFAULT_BATCH = 50
DEFAULT_TIMEOUT = 600

# The settings `nogon` v0.22.0 reads from its environment (tested): the token and the server's address.
ENV_TOKEN = "NOGON__APP__ACCESS_TOKEN"
ENV_SERVER = "NOGON__SERVER__BASE_URL"

REFUSED = {  # reason: how the summary says it
    "vault": "in a private vault",
    "secret": "named like a secret",
    "hidden": "hidden",
    "outside": "linked from outside the folder",
    "broken": "a broken link",
}
FOLDERS = {  # folders left out, with everything below them
    "given_vault": ("given folder in a private vault", "given folders in a private vault"),
    "given_missing": ("given folder missing", "given folders missing"),
    "vault": ("private vault", "private vaults"),
    "hidden": ("hidden", "hidden"),
    "linked": ("linked", "linked"),
    "unreadable": ("unreadable", "unreadable"),
}
SKIPPED = {
    "type": "not a document type",
    "special": "not a regular file",
    "unreadable": "unreadable",
}


class ConfigError(Exception):
    pass


def log(msg):
    print(f"file-import: {msg}", file=sys.stderr, flush=True)


def source_name():
    """This computer's hostname, short and lowercase (`laptop`, not `Laptop.local`), so the URLs stay put."""
    name = socket.gethostname().split(".")[0].strip().lower()
    if not name:
        raise ConfigError("this computer has no hostname to use as the source")
    return name


def secret_named(name):
    low = name.lower()
    return any(fnmatch.fnmatchcase(low, pat) for pat in SECRET_NAMES)


class Rules:
    """The fail-closed checks. Vault answers are cached per folder; a folder we can't look into counts as a vault."""

    def __init__(self, allowed_vaults, extensions):
        self.allowed = set()  # (st_dev, st_ino) of each allowed vault's root: immune to case, links and spelling
        for path in allowed_vaults:
            real = os.path.realpath(os.path.expanduser(path))
            if not self._has_obsidian(real):
                raise ConfigError(f"--allow-vault {path}: not a vault's root (no .obsidian folder in it)")
            st = os.stat(real)
            self.allowed.add((st.st_dev, st.st_ino))
        self.extensions = tuple(e.lower() for e in extensions)
        for ext in self.extensions:
            if ext in NEVER_EXTENSIONS:
                raise ConfigError(f"extension {ext} is never sent: the CLI wouldn't make it a file snapshot")
        self._vault = {}

    @staticmethod
    def _has_obsidian(folder):
        try:
            return stat.S_ISDIR(os.stat(os.path.join(folder, ".obsidian")).st_mode)
        except (FileNotFoundError, NotADirectoryError):
            return False
        except OSError:
            return True  # can't tell: treat it as a vault

    def private_vault(self, folder):
        """True when `folder` (a real path) is a vault's root that isn't allowed."""
        hit = self._vault.get(folder)
        if hit is None:
            hit = False
            if self._has_obsidian(folder):
                try:
                    st = os.stat(folder)
                    hit = (st.st_dev, st.st_ino) not in self.allowed
                except OSError:
                    hit = True
            self._vault[folder] = hit
        return hit

    def under_private_vault(self, real):
        """True when `real` or any folder above it, up to /, is a vault that isn't allowed."""
        folder = real
        while True:
            if self.private_vault(folder):
                return True
            parent = os.path.dirname(folder)
            if parent == folder:
                return False
            folder = parent

    def check_file(self, root, path, name):
        """(real path, None) to send, or (None, reason). `root` is the real folder the walk started in."""
        if name.startswith("."):
            return None, "hidden"
        if secret_named(name):
            return None, "secret"
        real = os.path.realpath(path)
        try:
            st = os.stat(real)
        except FileNotFoundError:
            return None, "broken"
        except OSError:
            return None, "unreadable"
        if os.path.commonpath([root, real]) != root:
            return None, "outside"
        rel = os.path.relpath(real, root)
        if any(part.startswith(".") for part in rel.split(os.sep)):
            return None, "hidden"
        if secret_named(os.path.basename(real)):
            return None, "secret"
        if not stat.S_ISREG(st.st_mode):
            return None, "special"
        if self.under_private_vault(os.path.dirname(real)):
            return None, "vault"
        if os.path.splitext(real)[1].lower() not in self.extensions:
            return None, "type"
        return real, None


def walk(folder, rules, counts, folders):
    """Yield the real paths under `folder` that may be sent, counting the files (`counts`) and folders (`folders`)
    left out by reason."""
    root = os.path.realpath(os.path.expanduser(folder))
    if not os.path.isdir(root):
        folders["given_missing"] = folders.get("given_missing", 0) + 1
        return
    if rules.under_private_vault(root):
        folders["given_vault"] = folders.get("given_vault", 0) + 1
        return

    def onerror(_err):
        folders["unreadable"] = folders.get("unreadable", 0) + 1

    for dirpath, dirnames, filenames in os.walk(root, onerror=onerror, followlinks=False):
        keep = []
        for d in sorted(dirnames):
            sub = os.path.join(dirpath, d)
            if d.startswith("."):
                folders["hidden"] = folders.get("hidden", 0) + 1
            elif os.path.islink(sub):
                folders["linked"] = folders.get("linked", 0) + 1
            elif rules.private_vault(sub):
                folders["vault"] = folders.get("vault", 0) + 1
            else:
                keep.append(d)
        dirnames[:] = keep
        for f in sorted(filenames):
            real, reason = rules.check_file(root, os.path.join(dirpath, f), f)
            if real:
                yield real
            else:
                counts[reason] = counts.get(reason, 0) + 1


def summary(sent, calls, counts, folders, dry_run):
    parts = [f"{sent} files {'would be sent' if dry_run else 'sent'}" + ("" if dry_run else f" in {calls} calls")]
    refused = [f"{counts[k]} {v}" for k, v in REFUSED.items() if counts.get(k)]
    skipped = [f"{counts[k]} {v}" for k, v in SKIPPED.items() if counts.get(k)]
    left = [f"{folders[k]} {v[folders[k] != 1]}" for k, v in FOLDERS.items() if folders.get(k)]
    if refused:
        parts.append("refused: " + ", ".join(refused))
    if left:
        parts.append("folders left out: " + ", ".join(left))
    if skipped:
        parts.append("skipped: " + ", ".join(skipped))
    return "; ".join(parts)


def read_token(path):
    try:
        with open(os.path.expanduser(path), encoding="utf-8") as f:
            token = f.readline().strip()
    except OSError as e:
        raise ConfigError(f"token file {path}: {e.strerror or 'unreadable'}")
    if not token or any(c.isspace() for c in token):
        raise ConfigError(f"token file {path}: no token on its first line")
    return token


def check_server_url(url):
    try:
        parts = urlsplit(url)
    except ValueError:
        parts = None
    if not parts or parts.scheme not in ("http", "https") or not parts.hostname:
        raise ConfigError("server URL: not an http(s) URL")
    if parts.username or parts.password or parts.query or parts.fragment:
        raise ConfigError("server URL: no credentials, query or fragment in it (the token goes in --token-file)")
    return url


def load_config(path):
    """The [file-import] section of an INI file: folders, allow_vaults (one per line), token_file, server_url,
    extensions (space-separated), batch, nogon."""
    cp = configparser.ConfigParser(interpolation=None)
    try:
        with open(os.path.expanduser(path), encoding="utf-8") as f:
            cp.read_file(f)
    except OSError as e:
        raise ConfigError(f"config {path}: {e.strerror or 'unreadable'}")
    except configparser.Error as e:
        raise ConfigError(f"config {path}: {e.__class__.__name__}")
    if not cp.has_section("file-import"):
        raise ConfigError(f"config {path}: no [file-import] section")
    sec = cp["file-import"]
    known = {"folders", "allow_vaults", "token_file", "server_url", "extensions", "batch", "nogon"}
    unknown = set(sec) - known
    if unknown:
        raise ConfigError(f"config {path}: unknown keys {', '.join(sorted(unknown))}")

    def lines(key):
        return [ln.strip() for ln in sec.get(key, "").splitlines() if ln.strip()]

    out = {"folders": lines("folders"), "allow_vaults": lines("allow_vaults")}
    for key in ("token_file", "server_url", "nogon"):
        if sec.get(key, "").strip():
            out[key] = sec[key].strip()
    if sec.get("extensions", "").strip():
        out["extensions"] = sec["extensions"].split()
    if sec.get("batch", "").strip():
        try:
            out["batch"] = int(sec["batch"])
        except ValueError:
            raise ConfigError(f"config {path}: batch is not a number")
    return out


def parse_args(argv):
    p = argparse.ArgumentParser(
        prog="nogon_file_import.py",
        description="Send the files in some folders to Nogon (`nogon import file`), never a private vault's.")
    p.add_argument("folders", nargs="*", metavar="FOLDER", help="a folder to import (added to the config's)")
    p.add_argument("--config", help="an INI file with a [file-import] section (see the README)")
    p.add_argument("--allow-vault", action="append", default=[], metavar="DIR",
                   help="the root of a vault that may be sent (the default or a shared vault); repeatable")
    p.add_argument("--token-file", help="a file holding your Nogon token on its first line")
    p.add_argument("--server-url", help="Nogon's address, e.g. https://nogon.example.ts.net")
    p.add_argument("--extensions", help=f"space-separated, default: {' '.join(DEFAULT_EXTENSIONS)}")
    p.add_argument("--batch", type=int, help=f"files per `nogon import file` call (default {DEFAULT_BATCH})")
    p.add_argument("--nogon", help="the nogon executable (default: `nogon` on PATH)")
    p.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT, help="seconds per call (default %(default)s)")
    p.add_argument("--dry-run", action="store_true", help="list what would be sent; send nothing")
    p.add_argument("--version", action="version", version=VERSION)
    return p.parse_args(argv)


def settings(args):
    conf = load_config(args.config) if args.config else {}
    folders = conf.get("folders", []) + list(args.folders)
    if not folders:
        raise ConfigError("no folders to import (give them as arguments or in the config's folders)")
    ext = args.extensions.split() if args.extensions else conf.get("extensions", list(DEFAULT_EXTENSIONS))
    batch = args.batch if args.batch is not None else conf.get("batch", DEFAULT_BATCH)
    if not 1 <= batch <= 1000:
        raise ConfigError("batch: 1 to 1000 files")
    return {
        "folders": folders,
        "rules": Rules(conf.get("allow_vaults", []) + list(args.allow_vault), ext),
        "token_file": args.token_file or conf.get("token_file"),
        "server_url": args.server_url or conf.get("server_url"),
        "batch": batch,
        "nogon": args.nogon or conf.get("nogon") or "nogon",
    }


def main(argv=None):
    args = parse_args(sys.argv[1:] if argv is None else argv)
    try:
        s = settings(args)
        source = source_name()
        env = dict(os.environ)
        if s["server_url"]:
            env[ENV_SERVER] = check_server_url(s["server_url"])
        if s["token_file"]:
            env[ENV_TOKEN] = read_token(s["token_file"])
        nogon = None
        if not args.dry_run:
            nogon = shutil.which(os.path.expanduser(s["nogon"]))
            if not nogon:
                raise ConfigError(f"no nogon executable ({s['nogon']}); install Nogon's CLI or pass --nogon")
    except ConfigError as e:
        log(str(e))
        return 2

    counts, folders, files, seen = {}, {}, [], set()
    for folder in s["folders"]:
        for real in walk(folder, s["rules"], counts, folders):
            if real not in seen:
                seen.add(real)
                files.append(real)

    calls = failed = sent = 0
    if args.dry_run:
        for f in files:
            print(f)
    else:
        for i in range(0, len(files), s["batch"]):
            chunk = files[i:i + s["batch"]]
            # --source names this computer; `--` so no path is read as a flag. Never --token or --allow-sensitive.
            cmd = [nogon, "import", "file", "--source", source, "--", *chunk]
            calls += 1
            try:
                rc = subprocess.run(cmd, env=env, stdin=subprocess.DEVNULL, timeout=args.timeout).returncode
            except subprocess.TimeoutExpired:
                rc = "timeout"
            except OSError as e:
                rc = e.strerror or "could not run"
            if rc == 0:
                sent += len(chunk)
            else:
                failed += 1
                log(f"call {calls} ({len(chunk)} files) failed: {rc}")
    log(f"source {source}: " + summary(len(files) if args.dry_run else sent, calls, counts, folders, args.dry_run))
    if failed:
        log(f"{failed} of {calls} calls failed")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
