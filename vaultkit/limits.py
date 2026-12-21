"""How much work one note may cost (v0.44), so no note keeps a page waiting or an index from finishing.

MAX_NOTE and MAX_RENDER are plain sizes, far above any note written by hand. Size alone isn't enough: Python-Markdown and
html.parser read some texts many times over. convert() renders Markdown
exactly as markdown.markdown() does, and counts the characters its parsers go through; past the budget it raises
TooLarge. The count depends on the text alone, never on the clock, so a note renders everywhere or nowhere. An ordinary
note uses a few percent of it.
"""
import re

import markdown

# v0.22: the oldest Python-Markdown vaultkit runs with. 3.7 to 3.10 on Python 3.13 run out of memory on a note with two
# unclosed `<!--` in separate paragraphs (their HTML-block preprocessor and the newer html.parser): one note takes a
# room down. 3.11 renders it in milliseconds.
MIN_MARKDOWN = (3, 11)


def markdown_ok(version):
    """Is this Python-Markdown version string at least MIN_MARKDOWN?"""
    parts = re.findall(r"\d+", str(version or ""))[:2]
    return len(parts) == 2 and tuple(int(p) for p in parts) >= MIN_MARKDOWN


# Before the imports below, which an older version may not have: the message says what to do, an import error doesn't.
if not markdown_ok(getattr(markdown, "__version__", "")):
    raise ImportError("vaultkit needs Python-Markdown %d.%d or later, found %s: older versions can be driven out of "
                      "memory by a single note. Install it with pip (pip install 'markdown>=%d.%d'), in a venv if the "
                      "system's package is older." % (MIN_MARKDOWN + (getattr(markdown, "__version__", "?"),) + MIN_MARKDOWN))

from markdown import inlinepatterns                         # noqa: E402
from markdown.blockprocessors import BlockProcessor         # noqa: E402
from markdown.extensions import Extension                   # noqa: E402
from markdown.htmlparser import HTMLExtractor               # noqa: E402
from markdown.preprocessors import Preprocessor             # noqa: E402

MAX_NOTE = 2_000_000                # bytes: a bigger note isn't read or indexed
MAX_RENDER = 1_000_000              # characters: a longer note is indexed, but shown as TOO_LARGE
TOO_LARGE = "<p>This note is too large to render.</p>"
BUDGET = 12_000_000                 # units of work for one render; a unit is about one step of a Python loop
SCAN = 8                            # characters a regular expression reads in the time of one unit
COPY = 1024                         # characters copied in that time


class TooLarge(ValueError):
    """The text is too large, or takes too much work, to render."""


class Budget:
    def __init__(self, units=None):
        self.left = BUDGET if units is None else units

    def spend(self, units):
        self.left -= units
        if self.left < 0:
            raise TooLarge("too much work to render")


class CountedParser:
    """For an html.parser.HTMLParser subclass with a `budget`: a tag, comment or declaration that never ends is looked
    for up to the end of the text, so each of those costs that much."""

    def counted(self, parse, i):
        end = parse(i)
        self.budget.spend(4 + ((len(self.rawdata) - i) // 3 if end < i + 3 else 0))
        return end

    def parse_starttag(self, i):
        return self.counted(super().parse_starttag, i)

    def parse_endtag(self, i):
        return self.counted(super().parse_endtag, i)

    def parse_comment(self, i, report=True):
        return self.counted(lambda at: super(CountedParser, self).parse_comment(at, report), i)

    def parse_html_declaration(self, i):
        return self.counted(super().parse_html_declaration, i)

    def parse_pi(self, i):
        return self.counted(super().parse_pi, i)


class _Extractor(CountedParser, HTMLExtractor):
    def __init__(self, md, budget):
        self.budget = budget
        super().__init__(md)

    def handle_endtag(self, tag):
        # it looks the tag up in the list of open ones, and after the last one it copies the rest of the text
        self.budget.spend(len(self.stack) // SCAN + (len(self.rawdata) // COPY if len(self.stack) < 2 else 0))
        super().handle_endtag(tag)

    def handle_empty_tag(self, data, is_block):
        self.budget.spend(len(self.rawdata) // COPY if is_block else 0)                 # the same copy
        super().handle_empty_tag(data, is_block)


class _HtmlBlocks(Preprocessor):
    """Python-Markdown's html_block preprocessor, with the counted parser."""

    def __init__(self, md, budget):
        super().__init__(md)
        self.budget = budget

    def run(self, lines):
        parser = _Extractor(self.md, self.budget)
        parser.feed("\n".join(lines))
        parser.close()
        return "".join(parser.cleandoc).split("\n")


class _Fences(Preprocessor):
    """Before fenced_code: it looks for each opening fence's closing one up to the end of the text."""
    LINE = re.compile(r"^(~{3,}|`{3,})(.*)$", re.M)

    def __init__(self, md, budget):
        super().__init__(md)
        self.budget = budget

    def run(self, lines):
        text, closing = "\n".join(lines), {}
        for m in reversed(list(self.LINE.finditer(text))):
            fence, info = m.groups()
            left = len(text) - m.start()
            if "hl_lines=" in info:                             # its value may run on over any number of lines
                self.budget.spend((text.count('"', m.start()) + text.count("'", m.start())) * left // SCAN)
            if not info.strip(" "):
                closing[fence] = True
            elif fence not in closing:
                self.budget.spend(left // SCAN)
        return lines


class _Paragraphs(Preprocessor):
    """After everything else: the block parser takes blocks off the front of a list, one by one."""

    def __init__(self, md, budget):
        super().__init__(md)
        self.budget = budget

    def run(self, lines):
        blocks = "\n".join(lines).count("\n\n")
        self.budget.spend(blocks * blocks // COPY)
        return lines


class _Blocks(BlockProcessor):
    """Sees every block first, at every level, and leaves it to the others: what reading it will cost."""
    TABLE = re.compile(r"[^\n]*\n[ |:-]*(?:\n|\Z)")
    LIST = re.compile(r" {0,3}(?:[*+-]|\d+\.) ")
    HASHES = re.compile(r"#{64,}")
    REFERENCE = re.compile(r"^ {0,3}\[[^\[\]]*\]:(.*\n?.*\n?.*)", re.M)

    def __init__(self, parser, budget):
        super().__init__(parser)
        self.budget = budget

    def test(self, parent, block):
        size, lines = len(block), block.count("\n") + 1
        cost = 16 + size // 2                              # a dozen expressions look through it
        if "|" in block and self.TABLE.match(block):
            columns = block.split("\n", 2)[1].count("|") + 1
            cost += 16 * columns * lines                        # every row gets every column, however short it is
            if "`" in block:
                for line in block.split("\n"):
                    ticks = line.count("`")
                    cost += ticks * (ticks + line.count("|"))
        if self.LIST.match(block):
            cost += lines * size // COPY
        for m in self.HASHES.finditer(block):
            cost += len(m.group()) ** 2 // SCAN
        for m in self.REFERENCE.finditer(block):
            rest = m.group(1)
            cost += (rest.count('"') + rest.count("'") + rest.count("(")) * len(rest) // SCAN
        self.budget.spend(cost)
        return False

    def run(self, parent, blocks):
        return False


class _Counted:
    """One of the emphasis patterns, counted. `possible(data, pos)` says no when it can't match from there, which the
    pattern alone finds out by trying every pair of marks."""

    def __init__(self, pattern, budget, possible=None):
        self.pattern, self.budget, self.possible = pattern, budget, possible

    def match(self, data, pos=0):
        m = self.pattern.match(data, pos) if self.possible is None or self.possible(data, pos) else None
        self.budget.spend(2 + ((m.end() - pos) if m else (len(data) - pos) // SCAN))
        return m


def _strong_then_em(mark):
    """`***a**b*`: two marks, then one."""
    def possible(data, pos):
        if not data.startswith(mark * 3, pos):
            return False
        two = data.find(mark * 2, pos + 4)
        return two >= 0 and data.find(mark, two + 2) >= 0
    return possible


def _em_then_strong(mark):
    """`***a*b**`: one mark, then two."""
    def possible(data, pos):
        if not data.startswith(mark * 3, pos):
            return False
        one = data.find(mark, pos + 4)
        return one >= 0 and data.find(mark * 2, one + 1) >= 0
    return possible


_OPENS_EM = re.compile(r"(?<!\w)_(?!_)")
_THREE = re.compile(r"_{3}(?!\w)")


def _strong_em_end(data, pos):
    """`__a _b___`."""
    if not data.startswith("__", pos) or data.startswith("_", pos + 2):
        return False
    opens = _OPENS_EM.search(data, pos + 3)
    return bool(opens and _THREE.search(data, opens.end() + 1))


POSSIBLE = {inlinepatterns.EM_STRONG_RE: _em_then_strong("*"), inlinepatterns.EM_STRONG2_RE: _em_then_strong("_"),
            inlinepatterns.STRONG_EM_RE: _strong_then_em("*"), inlinepatterns.STRONG_EM2_RE: _strong_then_em("_"),
            inlinepatterns.SMART_STRONG_EM_RE: _strong_em_end}


class _Counting(Extension):
    """Puts the budget into one Markdown instance. The parsers' own code does the work, so the output is the same."""

    def __init__(self, budget):
        super().__init__()
        self.budget = budget

    def extendMarkdown(self, md):
        md.preprocessors.register(_Fences(md, self.budget), "count_fences", 26)         # fenced_code is 25
        md.preprocessors.register(_HtmlBlocks(md, self.budget), "html_block", 20)       # in place of its own
        md.preprocessors.register(_Paragraphs(md, self.budget), "count_paragraphs", 1)
        md.parser.blockprocessors.register(_Blocks(md.parser, self.budget), "count_blocks", 1000)
        for p in md.inlinePatterns:
            self.pattern(p)

    def pattern(self, p):
        spend, handle = self.budget.spend, p.handleMatch

        def handle_match(m, data):
            spend(16 + len(data) // COPY)
            return handle(m, data)
        p.handleMatch = handle_match
        if isinstance(p, inlinepatterns.LinkInlineProcessor):
            text, link = p.getText, p.getLink

            def get_text(data, index):
                found = text(data, index)
                spend(found[1] - index)
                return found

            def get_link(data, index):
                found = link(data, index)
                spend(found[2] - index if found[3] else len(data) - index)
                return found
            p.getText, p.getLink = get_text, get_link
        if isinstance(p, inlinepatterns.BacktickInlineProcessor):
            spans = p.find_code_spans

            def find_code_spans(start, data):
                found = spans(start, data)
                spend((found[1] if found and data[found[1]:found[1] + 1] == "`" else len(data)) - start)
                return found
            p.find_code_spans = find_code_spans
        if isinstance(p, inlinepatterns.AsteriskProcessor):
            p.PATTERNS = [item._replace(pattern=_Counted(item.pattern, self.budget, POSSIBLE.get(item.pattern.pattern)))
                          for item in p.PATTERNS]


def convert(text, budget=None, extensions=(), **options):
    """markdown.markdown(text, ...), or TooLarge."""
    try:
        return markdown.markdown(text, extensions=[*extensions, _Counting(budget or Budget())], **options)
    except RecursionError:
        raise TooLarge("nested too deeply") from None
