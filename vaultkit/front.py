"""Frontmatter and the small text helpers every vault service needs."""
import datetime
import re

import yaml

FRONT_RE = re.compile(r"\A---\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.S)
# v0.44: a link's target is at most 512 characters, its heading and alias 1,024, and none is given back once read (`}+`):
# text full of brackets that close nothing is read once, not once per bracket. A link within those sizes matches as before.
WIKILINK_RE = re.compile(r"\[\[([^\]|#]{1,512}+)(?:#[^\]|]{0,1024}+)?(?:\|([^\]]{1,1024}+))?\]\]")

# Unresolved git conflict lines. A note with these doesn't parse, so a service
# can list it as broken instead of silently dropping it.
CONFLICT_RE = re.compile(r"^(<<<<<<< |=======[ \t]*$|>>>>>>> )", re.M)

# A sync tool can write an edit that clashed with git next to the note as
# "<note> (phone conflict <date>).md". Copies carry the original's frontmatter, so they're
# never indexed as notes (no duplicates); a service may list them to merge.
PHONE_CONFLICT = " (phone conflict "

# v0.22 (LEAD-4): frontmatter bigger than this isn't parsed (the note reads as having none), and YAML aliases are
# refused, so a 450-byte "billion laughs" can't make a room build a 5 GB title.
MAX_FRONT = 64 * 1024
# v0.44: what else frontmatter may not hold, because a page, a copy or a JSON answer of it would fail later: nesting
# deeper than this, and a whole number longer than this many bits (Python refuses to print one of 4,300 digits).
MAX_NESTING = 32
MAX_INT_BITS = 1024


class _NoAliases(yaml.SafeLoader):
    """yaml.SafeLoader that refuses aliases (*name). Anchors alone are harmless and still load."""

    def compose_node(self, parent, index):
        if self.check_event(yaml.AliasEvent):
            event = self.peek_event()
            raise yaml.composer.ComposerError(None, None, "YAML aliases are not allowed in frontmatter",
                                              event.start_mark)
        return super().compose_node(parent, index)


def _shares_a_node(node):
    """Does the node graph reach any node twice? The composer turns an alias (*name) into a second reference to the
    anchored node, so a graph with a shared node is a document with an alias; one without is safe to construct (no
    expansion). Iterative, so a deep document can't exhaust the stack."""
    seen, stack = set(), [node]
    while stack:
        n = stack.pop()
        if id(n) in seen:
            return True
        seen.add(id(n))
        if isinstance(n, yaml.SequenceNode):
            stack.extend(n.value)
        elif isinstance(n, yaml.MappingNode):
            for k, v in n.value:
                stack.extend((k, v))
    return False


class AliasError(yaml.YAMLError):
    """The frontmatter uses a YAML alias (refused since v0.22)."""


def _load_c(text):
    """v0.28: the document through LibYAML (PyYAML's C parser, about five times faster), with the same guard: the
    node graph is composed in C, checked for aliases, and only then constructed."""
    loader = yaml.CSafeLoader(text)
    try:
        node = loader.get_single_node()
        if node is None:
            return None
        if _shares_a_node(node):
            raise AliasError("YAML aliases are not allowed in frontmatter")
        return loader.construct_document(node)
    finally:
        loader.dispose()


def _load_py(text):
    loader = _NoAliases(text)
    try:
        return loader.get_single_data()
    finally:
        loader.dispose()


_MAYBE_DEEP = re.compile(r"^[ \t?:-]{%d}" % MAX_NESTING, re.M)


def _nesting(text):
    """v0.44: YAMLError when the document is nested deeper than MAX_NESTING, before anything is built from it: both
    loaders build nested values by recursion. The parser's events are read one by one instead. Only a document that
    could be that deep (enough brackets, or a line indented far enough) is looked at."""
    if text.count("[") + text.count("{") <= MAX_NESTING and not _MAYBE_DEEP.search(text):
        return
    for loader in ([yaml.CSafeLoader] if _C else []) + [yaml.SafeLoader]:
        depth = 0
        try:
            for event in yaml.parse(text, Loader=loader):
                if isinstance(event, yaml.CollectionStartEvent):
                    depth += 1
                    if depth > MAX_NESTING:
                        raise NestingError("frontmatter is nested deeper than %d levels" % MAX_NESTING)
                elif isinstance(event, yaml.CollectionEndEvent):
                    depth -= 1
            return
        except NestingError:
            raise
        except yaml.YAMLError:
            continue                                        # LibYAML refused it; the Python loader may not


class NestingError(yaml.YAMLError):
    """The frontmatter is nested deeper than MAX_NESTING (v0.44)."""


def _check(value):
    """v0.44: value back, or YAMLError when it couldn't be used safely: a whole number over MAX_INT_BITS, or text with
    half a surrogate pair in it (an escape like "\\ud800"), which can't be written as UTF-8."""
    stack = [value]
    while stack:
        v = stack.pop()
        if isinstance(v, str):
            if not v.isascii():
                try:
                    v.encode("utf-8")
                except UnicodeEncodeError:
                    raise yaml.YAMLError("frontmatter has text that isn't valid Unicode") from None
        elif isinstance(v, (dict, list, tuple, set)):
            stack.extend(v)
            if isinstance(v, dict):
                stack.extend(v.values())
        elif isinstance(v, int) and v.bit_length() > MAX_INT_BITS:
            raise yaml.YAMLError("frontmatter has a number that is too large")
    return value


def load_yaml(text):
    """yaml.safe_load without aliases and at most MAX_FRONT characters (v0.22); YAMLError otherwise. v0.28: through
    LibYAML when PyYAML has it; anything LibYAML refuses (other than an alias) is read by the pure-Python loader as
    before, so a note that loaded before still loads, the same.

    v0.44: YAMLError is the only error it raises. PyYAML lets others through for a value it can't build (a date like
    2024-02-30, `!!int abc`, very deep nesting); they, and what _check refuses, are a YAMLError too."""
    if len(text) > MAX_FRONT:
        raise yaml.YAMLError("frontmatter is larger than %d bytes" % MAX_FRONT)
    try:
        _nesting(text)
        return _check(_load(text))
    except yaml.YAMLError:
        raise
    except Exception as x:                                  # ValueError, KeyError, AttributeError, RecursionError, ...
        raise yaml.YAMLError("frontmatter has a value that can't be read (%s)" % type(x).__name__) from None


def _load(text):
    if _C:
        try:
            return _load_c(text)
        except AliasError:
            raise
        except yaml.YAMLError:
            pass
    return _load_py(text)


_C = hasattr(yaml, "CSafeLoader")


def _str(value):
    if value is None:
        return ""
    if isinstance(value, (datetime.date, datetime.datetime)):
        return value.isoformat()
    return str(value).strip()


def _unlink(value):
    """'[[Some Note]]' -> 'Some Note'."""
    m = WIKILINK_RE.search(_str(value))
    return (m.group(2) or m.group(1)).strip() if m else _str(value)


def note_front(text):
    """The frontmatter dict, or None when there is none or it can't be used: it doesn't parse, uses YAML aliases or is
    bigger than MAX_FRONT (v0.22), or holds a value load_yaml refuses (v0.44). It never raises for a note's text."""
    m = FRONT_RE.match(text)
    if not m:
        return None
    try:
        fm = load_yaml(m.group(1))
    except yaml.YAMLError:
        return None
    return fm if isinstance(fm, dict) else None


def broken_front(text):
    """v0.44: does the note have a frontmatter block that load_yaml refuses? (note_front says None for that and for no
    block at all; a block that is empty or plain text isn't broken, it just isn't frontmatter.)"""
    m = FRONT_RE.match(text)
    if not m:
        return False
    try:
        load_yaml(m.group(1))
    except yaml.YAMLError:
        return True
    return False


def tags_of(fm):
    tags = (fm or {}).get("tags")
    if tags is None or tags == "":
        return []
    if not isinstance(tags, (list, tuple)):                 # "a, b", a bare scalar like `tags: 2025` (YAML int), …
        tags = str(tags).replace(",", " ").split()
    return [str(t).lstrip("#").strip() for t in tags if t]
