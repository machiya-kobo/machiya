"""Which parts of a note's Markdown are code, and which are Obsidian comments (v0.44).

    code, hidden = regions(text)      [(start, end)] of each, in order
    visible(text)                     the text without its %% comments %%
    outside_code(regex, text)         the matches that aren't in code, as regex.finditer
    sub_outside_code(regex, f, text)  regex.sub(f, text), with code left as it is

Code is a fenced block (at any indentation, closed), a code span and an indented block outside a list. A comment is what
stands between two %%, on one line or over many, and isn't code. As in Obsidian, the first %% after the opening one closes
it. A %% that opens a line and is never closed hides the rest of the note; one in the middle of a line is just text (100%%).
A comment that starts in an indented block and closes after it, or starts on a fence's opening line, is a comment: when in
doubt, hide.
An <!-- HTML comment --> is neither: it is passed over whole.

One pass, in time proportional to the text. Give it a note's body, without frontmatter.
"""
import bisect
import re

_TOKEN = re.compile(r"%%|<!--|^[ \t>]*(?:(?:[-*+]|\d+[.)])[ \t]+)*(?P<fence>`{3,}|~{3,})(?P<info>.*)$|`+", re.M)
_CLOSE = re.compile(r"^[ \t>]*(`{3,}|~{3,})[ \t\r]*$", re.M)
_TICKS = re.compile(r"`+")
_MARK = re.compile("%%")
_INFO = re.compile(r"[ ]*+(?:\{.*\}|\.?[\w#.+-]*[ ]*(?:hl_lines=(?:\"[^\"]*\"|'[^']*')[ ]*)?)\r?\Z")   # as Python-Markdown's
# where a code span can't go on: a blank line, or the start of a list item, a heading, a table row or a fence
_BREAK = re.compile(r"\n(?=[ \t>]*(?:\r?(?:\n|\Z)|[-*+][ \t]|\d+[.)][ \t]|#{1,6}[ \t]|\||```|~~~))")
_SLASHES = re.compile(r"\\+\Z")
_ITEM = re.compile(r" {0,3}(?:[-*+]|\d+[.)])(?:[ \t]|$)")


def _indented(text):
    """[(start, end)] of the indented code blocks: lines four columns in, after a blank line, with no list before them
    that they could belong to."""
    if "    " not in text and "\t" not in text:
        return []
    out, at, blank, in_list, inside = [], 0, True, False, False
    for line in text.split("\n"):
        end = at + len(line)
        if not line.strip():
            blank = at > 0 or not line.strip("\r")          # Python-Markdown takes spaces on the first line for text
        else:
            deep = line.startswith(("    ", "\t"))
            if deep and not in_list and (blank or inside):
                if inside:
                    out[-1] = (out[-1][0], end)
                else:
                    out.append((at, end))
                inside = True
            else:
                inside = False
                if not deep:
                    in_list = bool(_ITEM.match(line)) or (in_list and not blank)
            blank = False
        at = end + 1
    return out


def regions(text):
    """(code, hidden): see the module docstring."""
    if "%%" not in text and "`" not in text and "~~~" not in text and "    " not in text and "\t" not in text:
        return [], []
    code, hidden = [], []
    indented = _indented(text)
    closers = [(m.start(), m.end(), m.group(1)) for m in _CLOSE.finditer(text)]
    longest, best = [], {"`": 0, "~": 0}                    # the longest closing fence from each one on
    for _, _, fence in reversed(closers):
        best = {**best, fence[0]: max(best[fence[0]], len(fence))}
        longest.append(best)
    longest.reverse()
    ticks = {}
    for m in _TICKS.finditer(text):
        ticks.setdefault(len(m.group()), []).append(m.start())
    breaks = [m.start() for m in _BREAK.finditer(text)]
    starts = [c[0] for c in closers]
    marks = [m.start() for m in _MARK.finditer(text)] if indented else []
    html = True                                             # could an HTML comment still be closed?

    def leaves(start, end):
        """The comment that starts in the indented block (start, end) and closes after it, or None. The %% in the block
        could also be code (a LaTeX comment) and the one that closes it here be the start of a comment: when that one
        has a partner on its line, or an odd number of %% is left for the rest, both are hidden."""
        at = text.find("%%", start, end)
        while at >= 0:
            close = text.find("%%", at + 2) + 2
            if close < 2:
                return None                                 # never closed: code
            if close > end:
                more = text.find("%%", close)
                if more >= 0 and ("\n" not in text[close:more] or (len(marks) - bisect.bisect_left(marks, close)) % 2):
                    close = more + 2
                return at, close
            at = text.find("%%", close, end)
        return None

    def on_fence(m):
        """The closed comments that start on a fence's opening line, and what the line says after the fence without
        them. Python-Markdown takes no line with a comment on it for a fence."""
        cuts, line, at = [], "", m.start("info")
        while True:
            stop = text.find("\n", at)
            stop = len(text) if stop < 0 else stop
            start = text.find("%%", at, stop)
            close = text.find("%%", start + 2) + 2 if start >= 0 else 0
            if close < 2:
                return cuts, line + text[at:stop]
            cuts.append((start, close))
            line += text[at:start]
            at = close

    def fenced(m, info, after):
        """The end of the fenced block that opens at m, or None."""
        fence = m.group("fence")
        if fence[0] == "`" and "`" in info:
            return None
        i = bisect.bisect_left(starts, after)
        if i == len(closers) or longest[i][fence[0]] < len(fence):
            return None
        while closers[i][2][0] != fence[0] or len(closers[i][2]) < len(fence):
            i += 1
        return closers[i][1]

    def span(at, size):
        """The end of the code span opened by the `size` backticks at `at`, or None."""
        same = ticks.get(size, [])
        i = bisect.bisect_left(same, at + size)
        b = bisect.bisect_left(breaks, at)
        stop = breaks[b] if b < len(breaks) else len(text)
        return same[i] + size if i < len(same) and same[i] < stop else None

    pos, block, m = 0, 0, _TOKEN.search(text)
    while True:
        while block < len(indented) and indented[block][0] < pos:
            block += 1                                      # inside a comment or a fenced block
        if m and m.start() < pos:
            m = _TOKEN.search(text, pos)
        if block < len(indented) and (not m or m.start() >= indented[block][0]):
            start, pos = indented[block]
            cut = leaves(start, pos)
            if cut:                                         # a comment that starts in the block and ends after it
                hidden.append(cut)
                pos = cut[1]
            if text[start:cut[0] if cut else pos].strip():
                code.append((start, cut[0] if cut else pos))
            continue
        if not m:
            return code, hidden
        at, token = m.start(), m.group()
        if token == "%%":
            end = text.find("%%", at + 2)
            if end >= 0:
                hidden.append((at, end + 2))
                pos = end + 2
            elif not text[text.rfind("\n", 0, at) + 1:at].strip(" \t>"):
                hidden.append((at, len(text)))
                pos = len(text)
            else:
                pos = at + 2
            continue
        if token == "<!--":
            end = text.find("-->", at + 4) if html else -1
            html = end >= 0
            pos = end + 3 if html else at + 4
            continue
        if m.group("fence"):
            cuts, line = on_fence(m)
            if cuts and _INFO.match(line):                  # a fence once the comments on its line are out
                end = fenced(m, line, cuts[-1][1])
                if end is not None:
                    for start, stop in cuts:
                        code.append((at, start))
                        hidden.append((start, stop))
                        at = stop
                    code.append((at, end))
                    pos = end
                    continue
            end = None if cuts else fenced(m, m.group("info"), m.end())
            if end is not None:
                code.append((at, end))
                pos = end
                continue
            at = m.start("fence")
            if text[at] == "~":
                pos = at + len(m.group("fence"))
                continue
        size = len(_TICKS.match(text, at).group())
        slashes = _SLASHES.search(text, max(pos, at - 64), at)
        if slashes and len(slashes.group()) % 2:            # \` is a backtick, not the start of a code span
            at, size = at + 1, size - 1
        end = span(at, size) if size else None
        if end is not None:
            code.append((at, end))
        pos = end if end is not None else at + size


def visible(text):
    """text without its Obsidian comments. A comment with nothing else on its lines takes the lines with it."""
    hidden = regions(text)[1] if "%%" in text else []
    out, at = [], 0
    for start, end in hidden:
        head = text.rfind("\n", 0, start) + 1
        tail = text.find("\n", end)
        tail = len(text) if tail < 0 else tail
        if head >= at and not text[head:start].strip() and not text[end:tail].strip():
            start, end = head, min(tail + 1, len(text))
        elif text[start - 1:start] == " " and text[end:end + 1] == " ":
            end += 1                                        # a %%x%% b: one space, not two
        out.append(text[at:start])
        at = end
    return "".join(out) + text[at:]


def outside_code(regex, text, whole=True):
    """The matches of `regex` that aren't in code. One that holds a code span whole counts ([[Note|`name`]]); one that
    starts before a span and ends inside it doesn't (whole=False: it does, only where it starts matters)."""
    m = regex.search(text)
    code = regions(text)[0] if m else []
    i = 0
    while m:
        while i < len(code) and code[i][1] <= m.start():
            i += 1
        if i < len(code) and code[i][0] <= m.start():
            m = regex.search(text, code[i][1])
            continue
        if whole:
            j = i
            while j < len(code) and code[j][1] <= m.end():
                j += 1
            if j < len(code) and code[j][0] < m.end():
                m = regex.search(text, m.start() + 1)
                continue
        yield m
        m = regex.search(text, max(m.end(), m.start() + 1))


def sub_outside_code(regex, f, text, whole=True):
    out, at = [], 0
    for m in outside_code(regex, text, whole):
        out += (text[at:m.start()], f(m))
        at = m.end()
    return "".join(out) + text[at:]
