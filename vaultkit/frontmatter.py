"""Frontmatter line editing: change a note's top-level scalar keys or its tags without touching anything else
(the body, key order, comments, formatting of other keys), so Niwa's garden fields and Konbini's board fields are
written the same way.
"""
import datetime
import hashlib
import json
import re

import yaml

from .front import _C, FRONT_RE, load_yaml, note_front, tags_of


class EditError(Exception):
    """A note that can't be edited safely (status: an HTTP-ish code for callers that serve it)."""

    def __init__(self, status, message, **extra):
        super().__init__(message)
        self.status, self.message, self.extra = status, message, extra


DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
UNPRINTABLE = re.compile("[\x7f-\x9f\u2028\u2029\ufeff\ufffe\uffff]")      # YAML refuses these raw, or reads a line end


def _quoted(text):
    """text as a double-quoted YAML string (a JSON string is one, once what YAML won't take raw is escaped)."""
    return UNPRINTABLE.sub(lambda m: "\\u%04x" % ord(m.group()), json.dumps(text, ensure_ascii=False))


def _reads_as(text, value):
    """Does this YAML mean exactly `value`, type included?"""
    try:
        return repr(load_yaml(text)) == repr(value)
    except yaml.YAMLError:
        return False


def yaml_scalar(value):
    """value as it is written after `key: `. v0.44: a date is left bare only when it is one (2026-02-30 is quoted), and
    a date, time or float reads back as what it was."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return yaml.representer.SafeRepresenter().represent_float(value).value
    if isinstance(value, int):
        return repr(value)
    if isinstance(value, (datetime.date, datetime.datetime)):
        return value.isoformat()
    text = str(value)
    if DATE.fullmatch(text):
        try:
            datetime.date.fromisoformat(text)
            return text  # YAML date, like every note's date: field
        except ValueError:
            return _quoted(text)
    if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 _./()+-]*", text) and not text.endswith(" ") \
            and _reads_as("k: " + text, {"k": text}):
        return text
    return _quoted(text)


def _tag(tag):
    """A tag as it is written after `- `: bare when it reads back as the same text, else quoted (v0.44)."""
    return tag if _reads_as("- " + tag, [tag]) else _quoted(tag)


def _item(text):
    """A list's entry as it is written after `- `: a plain name bare when it reads back as the same text, else quoted (so
    a [[link]] always is)."""
    return text if re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9._-]*", text) and _reads_as("- " + text, [text]) else _quoted(text)


def _written(key, value):
    """The lines that set key to value: none for None, "" and an empty list (the key goes)."""
    if isinstance(value, (list, tuple)):
        if not all(isinstance(x, str) for x in value):
            raise EditError(422, "frontmatter can't be edited: a list holds something that isn't text")
        return [_key(key) + ":"] + ["  - " + _item(x) for x in value] if value else []
    return [] if value in (None, "") else ["%s: %s" % (_key(key), yaml_scalar(value))]


def _key(key):
    return str(key) if _reads_as("%s: 1" % key, {key: 1}) else _quoted(str(key))


def _spans(lines):
    """[(key, first line, line after the last)] of the top-level keys, in order, a key written twice included, and the
    column they start in. v0.44: from the YAML parser's own positions, so a quoted key, `key : value`, a list under an
    unindented key and a block of text with blank lines are found whole. Blank lines and comments after a value belong
    to nobody and stay."""
    inner = "\n".join(lines)

    def line(mark):
        return inner.count("\n", 0, mark.index)
    for loader_type in ([yaml.CSafeLoader] if _C else []) + [yaml.SafeLoader]:
        loader = loader_type(inner)
        try:
            node = loader.get_single_node()
            if node is None:
                return [], 0
            if not isinstance(node, yaml.MappingNode) or node.flow_style:
                raise EditError(422, "frontmatter can't be edited: it isn't one key a line")
            found = []
            for k, v in node.value:
                scalar = isinstance(v, yaml.ScalarNode) and v.style not in ("|", ">")
                exact = scalar or getattr(v, "flow_style", False)          # the parser knows where these end
                found.append((loader.construct_object(k, deep=True), line(k.start_mark),
                              line(v.end_mark) + 1 if exact else line(k.start_mark) + 1))
            column = node.start_mark.column
            break
        except yaml.YAMLError:
            if loader_type is yaml.SafeLoader:
                raise
        finally:
            loader.dispose()
    out = []
    for i, (key, start, least) in enumerate(found):
        end = found[i + 1][1] if i + 1 < len(found) else len(lines)
        while end > least and (not lines[end - 1].strip() or lines[end - 1].startswith("#")):
            end -= 1
        out.append((key, start, end))
    return out, column


def key_extent(lines, key):
    """(first line, line after the last) of a top-level key, where it first stands, or None: for an app that edits the
    file's own lines. v0.44: found as edit_front finds it (_spans); EditError when the lines aren't keys to edit."""
    try:
        return next(((a, b) for k, a, b in _spans(lines)[0] if k == key and type(k) is type(key)), None)
    except yaml.YAMLError:
        raise EditError(422, "frontmatter can't be edited: invalid YAML, aliases or too large") from None


def _set(lines, key, new, after_first=False):
    """lines with the top-level key replaced by the lines `new` (none: removed), where it first stood. A key that isn't
    there goes last, or after the first key."""
    spans, column = _spans(lines)
    new = [" " * column + x for x in new]
    mine = [(a, b) for k, a, b in spans if k == key and type(k) is type(key)]
    if not mine:
        at = spans[0][2] if after_first and spans else len(lines)
        return lines[:at] + new + lines[at:]
    for a, b in reversed(mine[1:]):
        lines = lines[:a] + lines[b:]
    a, b = mine[0]
    return lines[:a] + new + lines[b:]


def edit_front(text, scalars=None, tags=None):
    """Set (or, with None/"", remove) top-level scalar keys and optionally replace the tags block.

    v0.44: a value may also be a list of strings, written one `  - item` a line in place of whatever the key held (a
    comment inside the old list goes with it); an empty list removes the key. EditError for anything else in a list.

    v0.44: the result is read back, and EditError raised unless the keys asked for, and no others, changed. Everything
    else in the block and the whole body stay byte for byte, CRLF included (read and write the file with newline="" to
    keep that). Of a key written twice, one is left."""
    m = FRONT_RE.match(text)
    if not m:
        raise EditError(422, "note has no frontmatter")
    start, close = m.start(1), text.index("\n", m.end(1)) + 1     # the block, up to and with its last line's end
    eol = "\r" if text.startswith("---\r\n") else ""
    lines = text[start:close].split("\n")[:-1]
    if not m.group(1).strip():
        lines = []
    try:
        wanted = {k: _written(k, v) for k, v in (scalars or {}).items()}
        before = _mapping("\n".join(lines) + "\n")
        for key, new in wanted.items():
            lines = _set(lines, key, [x + eol for x in new])
        if tags is not None:
            tags = [str(t) for t in tags]
            lines = _set(lines, "tags", ["tags:" + eol] + ["  - %s%s" % (_tag(t), eol) for t in tags], after_first=True)
        out = text[:start] + ("\n".join(lines) if lines else eol) + "\n" + text[close:]
        done = FRONT_RE.match(out)
        after = _mapping(done.group(1) + "\n") if done else {}
        expected = dict(before)
        for key, new in wanted.items():
            expected.pop(key, None)
            if new:
                value = scalars[key]
                expected[key] = list(value) if isinstance(value, (list, tuple)) else load_yaml("k: " + yaml_scalar(value))["k"]
    except yaml.YAMLError:
        raise EditError(422, "frontmatter can't be edited: invalid YAML, aliases or too large") from None
    if tags is not None:
        expected["tags"] = after.get("tags")
    if not done or out[done.end():] != text[m.end():] or not _same(after, expected) \
            or (tags is not None and tags_of(after) != tags_of({"tags": tags})):
        raise EditError(422, "frontmatter can't be edited without changing something else")
    return out


def _mapping(inner):
    fm = load_yaml(inner)
    if fm is None:                                          # empty, or comments only
        return {}
    if not isinstance(fm, dict):
        raise EditError(422, "frontmatter can't be edited: it isn't a list of keys")
    return fm


def _same(a, b):
    """The same keys and values, types included (True is not 1, and a NaN is itself), in any order."""
    return {repr(k): repr(v) for k, v in a.items()} == {repr(k): repr(v) for k, v in b.items()}


def merge_note(base, ours, theirs):
    """Three-way merge of a note a service edited (ours) with an upstream edit (theirs). Services write
    frontmatter only, so the body is always theirs; a key we changed takes our value, every other key keeps
    upstream's, and tags merge as add/remove sets (status/* follows our move). Returns the merged text, or
    None if it can't be merged safely."""
    fb, fo, ft = note_front(base) or {}, note_front(ours), note_front(theirs)
    if fo is None or ft is None:
        return None
    scalars = {}
    for key in dict.fromkeys([*fo, *fb]):
        if key == "tags" or fo.get(key) == fb.get(key) or fo.get(key) == ft.get(key):
            continue
        if isinstance(fo.get(key), (list, dict)) or isinstance(ft.get(key), (list, dict)):
            return None  # services never write lists; don't guess
        scalars[key] = fo.get(key)
    tb, to, tt = tags_of(fb), tags_of(fo), tags_of(ft)
    added = [t for t in to if t not in tb]
    removed = set(tb) - set(to)
    moved = any(t.startswith("status/") for t in added)
    tags = [t for t in tt if t not in removed and not (moved and t.startswith("status/"))]
    tags += [t for t in added if t not in tags]
    try:
        return edit_front(theirs, scalars, tags if tags != tt else None)
    except (EditError, yaml.YAMLError):
        return None


def version_of(text):
    m = FRONT_RE.match(text)
    return hashlib.sha1((m.group(1) if m else "").encode()).hexdigest()[:12]
