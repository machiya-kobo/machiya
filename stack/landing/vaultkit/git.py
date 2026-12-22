"""git for vault services: a plain runner, and Mirror, a read-only copy of a remote kept up to date.

A credential for an https remote comes from a file (a token) and travels as an HTTP header through git's
environment config (GIT_CONFIG_COUNT/KEY/VALUE), so it is never in argv, never in .git/config, and never in a log.
"""
import base64
import os
import re
import subprocess
from urllib.parse import urlsplit

_USERINFO = re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://)[^/@\s]+@")


def redact(text):
    """Text with any URL's user name and password replaced by *** (v0.22, KURA-9): for logs and status."""
    return _USERINFO.sub(r"\1***@", str(text or ""))


def failure(args, e):
    """The one-line description of a failed git call: no `-c user.*` values, no credentials in URLs."""
    text = "git %s failed: %s" % (" ".join(a for a in args if not a.startswith("user.")),
                                  (getattr(e, "stderr", "") or str(e)).strip())
    return redact(text.encode("utf-8", "backslashreplace").decode())         # v0.44: a name in it may not be UTF-8


# v0.44: how git's output is read. Bytes that aren't UTF-8 (a file name, a note in another encoding) come through as
# Python's own escapes, which os and open() turn back into the same bytes, instead of an exception.
TEXT = {"encoding": "utf-8", "errors": "surrogateescape"}


class Git:
    def __init__(self, repo):
        self.repo = repo
        self.env = None             # extra environment for every call (Mirror's credential)
        self.error = ""             # the last failure (v0.22), "" after a call that worked

    def run(self, *args, timeout=300):
        """stdout, or "" when git fails (the failure is printed, minus any `-c user.*` values and any credentials in a
        URL, and kept in self.error until the next call that works)."""
        try:
            env = dict(os.environ, **self.env) if self.env else None
            out = subprocess.run(["git", "-C", self.repo, *args], capture_output=True, **TEXT,
                                 timeout=timeout, check=True, env=env).stdout
            self.error = ""
            return out
        except (subprocess.SubprocessError, OSError) as e:
            self.error = failure(args, e)
            print(self.error, flush=True)
            return ""

    def head(self):
        return self.run("rev-parse", "HEAD").strip()


def origin(url):
    """"https://host:port" of an http(s) URL, else "" (ssh, a file, a path)."""
    try:
        parts = urlsplit(url or "")
        host, port = parts.hostname or "", parts.port
    except ValueError:
        return ""
    if parts.scheme.lower() not in ("http", "https") or not host:
        return ""
    return "%s://%s%s" % (parts.scheme.lower(), "[%s]" % host if ":" in host else host, ":%d" % port if port else "")


def auth_env(token, user="token", url=""):
    """git environment that sends `token` as HTTP basic auth (Forgejo, Gitea and GitHub accept a token as the
    password). Empty when there is no token.

    v0.44: git follows no redirect while it carries a token, so the token stays with the server it is for. Give the
    remote's `url` and the token is sent to that scheme, host and port only, whatever else git talks to; a remote that
    isn't http(s) gets none."""
    if not token or url and not origin(url):
        return {}
    basic = base64.b64encode(("%s:%s" % (user, token)).encode()).decode()
    return {"GIT_CONFIG_COUNT": "2",
            "GIT_CONFIG_KEY_0": "http.%s/.extraHeader" % origin(url) if url else "http.extraHeader",
            "GIT_CONFIG_VALUE_0": "Authorization: Basic " + basic,
            "GIT_CONFIG_KEY_1": "http.followRedirects", "GIT_CONFIG_VALUE_1": "false", "GIT_TERMINAL_PROMPT": "0"}


def read_secret(path):
    """The first line of a secret file ('' when path is empty or unreadable)."""
    if not path:
        return ""
    try:
        with open(path, encoding="utf-8") as f:
            return f.readline().strip()
    except OSError:
        return ""


class Mirror(Git):
    """A read-only clone of `url` at `dest`: clone once, then fetch and hard-reset to the remote branch.
    Local changes are thrown away by design (nothing writes here)."""

    def __init__(self, url, dest, branch="", token="", user="token"):
        super().__init__(dest)
        self.url, self.branch = url, branch
        self.env = auth_env(token, user, url)
        self.failed = ""            # v0.22: why the last update() didn't reach the remote ("" when it did)

    def step(self, *args, timeout=300):
        out = self.run(*args, timeout=timeout)
        if self.error and not self.failed:
            self.failed = self.error
        return out

    def update(self):
        """Clone or fetch; returns (HEAD, changed?). v0.22 (MACH-F-4): when the clone, fetch or reset fails, `failed`
        says why (and HEAD is the old one); a caller must not report that as synced.

        Symlinks are never checked out (v0.22, KURA-2): the clone has core.symlinks=false, so a committed link is a
        small plain file holding its target's name, and an existing clone is switched over (its links replaced) on the
        next update."""
        self.failed = ""
        before = self.head() if os.path.isdir(os.path.join(self.repo, ".git")) else ""
        if not before:
            os.makedirs(self.repo, exist_ok=True)
            args = ["clone", "-q", "-c", "core.symlinks=false"] + (["-b", self.branch] if self.branch else []) \
                + ["--", self.url, "."]
            self.step(*args, timeout=1800)
        else:
            self.no_symlinks()
            self.step("fetch", "-q", "--prune", "origin")
            if not self.failed:
                self.step("reset", "-q", "--hard", "origin/" + self.branch if self.branch else "@{upstream}")
        after = self.head()
        if not after and not self.failed:
            self.failed = self.error or "no commit after the update"
        return after, bool(after) and after != before

    def no_symlinks(self):
        """Set core.symlinks=false and replace every symlink git checked out with its plain-file form (v0.22)."""
        if self.run("config", "--get", "--default", "", "core.symlinks").strip() != "false":
            self.run("config", "core.symlinks", "false")
        for entry in self.run("ls-files", "-s", "-z").split("\0"):
            meta, _, rel = entry.partition("\t")
            if meta.startswith("120000 ") and os.path.islink(os.path.join(self.repo, rel)):
                os.unlink(os.path.join(self.repo, rel))
                self.run("checkout", "-q", "--", rel)


def borrow(repo, reference, sparse=(), timeout=1800):
    """Make the clone at `repo` share objects with `reference` (the Machiya stack's vault-mirror) and, with `sparse`,
    check out only those top-level paths (cone mode, e.g. ("personal", ".board")). Idempotent: run it at start-up.

    A fresh clone would use `git clone --reference`; this does the same for a clone that already exists: it writes
    .git/objects/info/alternates, then `git repack -a -d -l` drops every object the reference already has (so the
    history is on disk once). New commits the app makes stay in its own object store. The reference must be
    mounted at the same absolute path wherever this repo is opened, and must never prune (vault-mirror sets
    gc.pruneExpire=never). Returns True when the alternates were already in place, False after adopting them."""
    g = Git(repo)
    objects = os.path.join(reference.rstrip("/"), ".git", "objects")
    if not os.path.isdir(objects):
        raise FileNotFoundError("no git objects at %s (is the mirror mounted?)" % objects)
    alt = os.path.join(repo, ".git", "objects", "info", "alternates")
    try:
        with open(alt, encoding="utf-8") as f:
            present = objects in f.read().split()
    except OSError:
        present = False
    if not present:
        os.makedirs(os.path.dirname(alt), exist_ok=True)
        with open(alt, "a", encoding="utf-8") as f:
            f.write(objects + "\n")
        g.run("repack", "-a", "-d", "-l", "-q", timeout=timeout)
    if sparse:
        want = sorted(p.strip("/") for p in sparse)
        enabled = g.run("config", "--get", "--default", "false", "core.sparseCheckout").strip() == "true"
        have = sorted(g.run("sparse-checkout", "list").split()) if enabled else []
        if have != want:
            g.run("sparse-checkout", "set", "--cone", *want, timeout=timeout)
    return present
