"""Notes: reading them off disk and the fields every view uses (title, tags, stage, type, summary)."""
import copy
import datetime
import html
import os
import re
import stat
import time

from .front import FRONT_RE, PHONE_CONFLICT, _str, broken_front, note_front, tags_of
from .limits import MAX_NOTE
from .regions import sub_outside_code, visible

STAGES = [("evergreen", "Evergreen", "green"), ("budding", "Budding", "teal"), ("seedling", "Seedling", "yellow")]
STAGE_MARK = {"evergreen": "[E]", "budding": "[B]", "seedling": "[S]"}
CONFIDENCE = ("certain", "likely", "possible", "speculative")
TYPES = [("note", "Notes"), ("project", "Projects"), ("idea", "Ideas"), ("map", "Maps"), ("log", "Logs")]
SKIP_DIRS = ("Templates",)         # besides dot directories

LINK_RE = re.compile(r"(?<!!)\[\[([^\]|#]{1,512}+)(#[^\]|]{0,1024}+)?(?:\|([^\]]{1,1024}+))?\]\]")   # v0.44: WIKILINK_RE's note


def e(text):
    return html.escape(str(text or ""), quote=True)


def shown(rel):
    """A path as text any log or JSON answer takes (v0.44): bytes that aren't UTF-8 are written \\xNN."""
    return os.fsencode(rel).decode("utf-8", "backslashreplace")


def for_log(rel):
    """shown(), on one line (v0.44.1): a line break or another control character in a file's name is written as an
    escape, so a name can't make a log line of its own."""
    return "".join(c if c.isprintable() else c.encode("unicode_escape").decode("ascii") for c in shown(rel))


UNREADABLE_FRONT = "its frontmatter can't be read; shown without it"
BAD_NAME = "left out: its name isn't UTF-8"
BIG = "left out: it is larger than %d bytes" % MAX_NOTE


def good_name(rel):
    """Can this path be written in a page or a link (v0.44)? One whose bytes aren't UTF-8 can't."""
    return rel.isascii() or shown(rel) == rel


def read_notes(root, skipped=None):
    """(rel, frontmatter, text) for every .md under root: dot directories and Templates/ skipped, sync-tool conflict copies left out, frontmatter {} when missing. os.walk order, unsorted: the first note seen wins a
    wikilink name (Vault.by_name), so callers must not reorder it.

    Symlinks are never followed (v0.22, KURA-2): a symlinked note is skipped (os.walk already doesn't descend into a
    symlinked folder), and the file is opened with O_NOFOLLOW, so a committed `x.md -> /proc/self/environ` reads
    nothing.

    One bad note never stops the rest (v0.44): a note whose frontmatter block can't be used is returned with {} (as
    before) and a note that fails altogether is left out. Both are logged by path, once for as long as the reason stands,
    and put in `skipped` ({path: reason}) when the caller passes a dict, for its status."""
    out, was, now = [], _READ.get(os.path.abspath(root), {}), {}
    skipped = {} if skipped is None else skipped
    racy_after = time.time_ns() - RACY_NS
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not d.startswith(".") and d not in SKIP_DIRS]
        for name in filenames:
            if name.endswith(".md") and PHONE_CONFLICT not in name:
                full = os.path.join(dirpath, name)
                try:
                    st = os.lstat(full)
                except OSError:
                    continue
                if not stat.S_ISREG(st.st_mode):        # a symlink or not a file: read_file would refuse it too
                    continue
                key = (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
                rel = os.path.relpath(full, root)
                hit = was.get(full)
                if hit and hit[0] == key:
                    fm, text, why = hit[1:]
                else:
                    why = BAD_NAME if not good_name(rel) else BIG if st.st_size > MAX_NOTE else ""
                    fm, text, why = ({}, None, why) if why else _read_note(full)
                    if why and not (hit and hit[3] == why):
                        print("vault: %s: %s" % (for_log(rel), why), flush=True)
                # a file changed this close to now could change again within the same timestamp tick, unseen: read
                # it again next time (git's "racy" rule)
                racy = max(st.st_mtime_ns, st.st_ctime_ns) >= racy_after
                now[full] = (None if racy or text is None else key, fm, text, why)
                if why:
                    skipped[shown(rel)] = why
                if text is not None:
                    out.append((rel, copy.deepcopy(fm), text))
    _READ[os.path.abspath(root)] = now
    return out


def _read_note(full):
    """(frontmatter, text, why): why is "" for a good note; text is None for one to leave out."""
    try:
        text = read_file(full)
        if text is None:
            return {}, None, "left out: the file can't be opened"
        fm = note_front(text)
        return fm or {}, text, UNREADABLE_FRONT if fm is None and broken_front(text) else ""
    except Exception as x:
        return {}, None, "left out: it can't be read (%s)" % type(x).__name__


# v0.28: what read_notes last read under each root, by file: (stat key, frontmatter, text, why). A file whose device, inode,
# size, modification and change times are all unchanged isn't read or parsed again (the change time can't be set back
# by a tool that keeps the modification time). Each call replaces its root's entry, so a deleted note drops out.
# File timestamps come from a coarse clock (a few milliseconds a tick), so a file changed within RACY_NS of a read
# isn't trusted from the cache: an edit in the same tick could keep size and every time the same.
_READ = {}
RACY_NS = 2 * 10 ** 9


def read_file(path):
    """A vault file's text, or None when it is a symlink, not a regular file or unreadable (v0.22). Opened with
    O_NOFOLLOW where the platform has it, and checked again with fstat, so nothing outside the vault is read through
    a link."""
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode) or os.path.islink(path):
            return None
        with os.fdopen(fd, encoding="utf-8", errors="replace") as f:
            fd = None
            return f.read()
    except OSError:
        return None
    finally:
        if fd is not None:
            os.close(fd)


def safe_path(root, rel):
    """The absolute path for writing `rel` under `root`, or ValueError (v0.22, KURA-2): `rel` must be relative with no
    `..`, and no part of it under root may be a symlink (the file itself included, when it exists), so a write never
    lands outside the vault or on a file a link points at. The parent folders may not exist yet."""
    if not isinstance(rel, str) or not rel or "\0" in rel or os.path.isabs(rel):
        raise ValueError("not a relative path")
    parts = rel.replace("\\", "/").split("/")
    if any(p in ("", ".", "..") for p in parts):
        raise ValueError("not a plain relative path")
    path = os.path.realpath(root)
    for part in parts:
        path = os.path.join(path, part)
        if os.path.islink(path):
            raise ValueError("%s is a symlink" % os.path.relpath(path, os.path.realpath(root)))
    return path


BOARD_STATUSES = ("backlog", "ready", "wip", "blocked", "done", "archived")
NOTE_STATUSES = ("draft", "active", "archive")


def note_status(fm):
    """A note's status: the `status:` field (docs/frontmatter.md), else the older `status/*` tag, else
    ''. Cards have board values (backlog...archived, falling back to the older `board:` field); other notes have
    draft/active/archive. Both spellings are read."""
    value = _str(fm.get("status")).lower()
    if value:
        return value
    board = _str(fm.get("board")).lower()
    if board:
        return board
    return next((t[7:] for t in tags_of(fm) if t.startswith("status/") and len(t) > 7), "")


def created_of(fm):
    """`created:` (the schema name), else the older `date:`, as YYYY-MM-DD or ''."""
    return (_str(fm.get("created")) or _str(fm.get("date")))[:10]


def stage_of(fm):
    """`growth:` wins. Otherwise drafts and ideas are seedlings and everything
    else is budding: evergreen has to be chosen."""
    growth = _str(fm.get("growth")).lower()
    if growth in ("seedling", "budding", "evergreen"):
        return growth
    tags = tags_of(fm)
    # A card in Backlog is a draft too: older notes carry the tag status/draft, newer ones only `status: backlog`,
    # so both keep it a seedling.
    if note_status(fm) in ("draft", "backlog") or "status/draft" in tags or "type/idea" in tags:
        return "seedling"
    return "budding"


def type_of(rel, fm):
    tags = tags_of(fm)
    if "type/moc" in tags or rel.startswith("MOC/"):
        return "map"
    for t in ("project", "idea", "log"):
        if "type/" + t in tags:
            return t
    return "note"


def relative(value, today=None):
    """'2024-03-01' -> '2 years ago' (today, yesterday, 3 days ago, 2 weeks ago, ...)."""
    try:
        d = datetime.date.fromisoformat(_str(value)[:10])
    except ValueError:
        return ""
    n = ((today or datetime.date.today()) - d).days
    if n <= 0:
        return "today"
    if n == 1:
        return "yesterday"
    if n < 14:
        return "%d days ago" % n
    if n < 60:
        return "%d weeks ago" % (n // 7)
    if n < 365:
        return "%d months ago" % (n // 30)
    years = n // 365
    return "a year ago" if years == 1 else "%d years ago" % years


PARA_SKIP = ("|", "<!--", "- ", "* ", "#", ">", "!", "```", "**Status", "**Host")


def no_comments(text):
    """text without its closed <!-- comments --> (v0.44: read once, however many are never closed)."""
    out, at = [], 0
    while (start := text.find("<!--", at)) >= 0 and (end := text.find("-->", start + 4)) >= 0:
        out.append(text[at:start])
        at = end + 3
    return "".join(out) + text[at:]


def first_paragraph(text, limit=160):
    """The first paragraph of prose, for a description (v0.44: without what an Obsidian %% comment %% hides)."""
    body = no_comments(visible(FRONT_RE.sub("", text, count=1)))
    fence = False
    for para in re.split(r"\n\s*\n", body):
        lines = []
        for l in para.splitlines():
            if l.startswith("```"):
                fence = not fence
                continue
            if fence or not l.strip() or l.lstrip().startswith(PARA_SKIP):
                continue
            lines.append(l.strip())
        if lines:
            t = " ".join(lines)
            t = sub_outside_code(LINK_RE, lambda m: (m.group(3) or m.group(1)).split("/")[-1], t)
            t = re.sub(r"[*_`]", "", t).strip().rstrip(",;: ")
            if len(t) < 24 and (lines[0].startswith("**") or ":" in t or not t.endswith(".")) and len(lines) == 1:
                continue  # a bold label or a field line, not prose
            return t if len(t) <= limit else t[:limit - 1].rstrip() + "…"
    return ""


class Note:
    __slots__ = ("rel", "fm", "text", "title", "tags", "published", "stage", "links", "slug",
                 "confidence", "pinned", "planted", "ntype", "_description")

    def __init__(self, rel, fm, text):
        self.rel, self.fm, self.text = rel, fm, text
        self.title = _str(fm.get("title")) or os.path.splitext(os.path.basename(rel))[0]
        self.tags = tags_of(fm)
        self.published = fm.get("publish") is True
        self.stage = stage_of(fm)
        conf = _str(fm.get("confidence")).lower()
        self.confidence = conf if conf in CONFIDENCE else ""
        self.pinned = fm.get("garden_pin") is True
        self.planted = created_of(fm)
        self.ntype = type_of(rel, fm)
        self.links = set()
        self.slug = rel[:-3] if rel.endswith(".md") else rel
        self._description = None

    @property
    def description(self):
        if self._description is None:
            self._description = _str(self.fm.get("summary")) or first_paragraph(self.text)
        return self._description
