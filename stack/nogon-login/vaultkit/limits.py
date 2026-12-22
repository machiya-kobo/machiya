"""How much work one note may cost (v0.44), so no note keeps a page waiting or an index from finishing.

MAX_NOTE and MAX_RENDER are plain sizes, far above any note written by hand. Size alone isn't enough: Python-Markdown and
html.parser read some texts many times over. convert() renders Markdown exactly as markdown.markdown() does, and counts
the characters its parsers go through; past the budget it raises TooLarge. The count depends on the text and the
Python-Markdown version, never on the clock, so a note renders every time or never. An ordinary note uses a few percent
of it.

The counting reaches into Python-Markdown's own classes, and those change even in its small releases (v0.44.1: 3.11.1
has new emphasis code, 3.11.3 and 3.11.4 changed more). So: what only saves time is left out when it isn't there; a part
that can't be counted from inside is counted from outside, more roughly, with a warning; and when the limit doesn't work
at all, the import says so. tools/test-markdown runs the tests with the oldest and the newest version.
"""
import re
import warnings
from collections import deque
from xml.etree.ElementTree import Element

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

TESTED = ("3.11", "3.11.4")         # the oldest and the newest Python-Markdown the tests ran with
NO_LIMIT = ("vaultkit can't limit the work one note takes with Python-Markdown %s (%%s). It is tested with %s to %s: "
            "install one of those (pip install 'markdown==%s')." % ((markdown.__version__,) + TESTED + TESTED[1:]))

try:
    from markdown import inlinepatterns
    from markdown.blockprocessors import BlockProcessor
    from markdown.extensions import Extension
    from markdown.htmlparser import HTMLExtractor
    from markdown.preprocessors import Preprocessor
except ImportError as e:
    raise ImportError(NO_LIMIT % e) from e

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
    BLANK = re.compile(r"\n[ \t]*\n")

    def __init__(self, md, budget):
        self.budget = budget
        super().__init__(md)

    def handle_endtag(self, tag):
        # it looks the tag up in the lists of open ones, and after the last one it copies the rest of the text
        blocks, inline = len(getattr(self, "stack", ())), len(getattr(self, "inline_stack", ()))
        self.budget.spend((blocks + 2 * inline) // SCAN + (len(self.rawdata) // COPY if blocks < 2 else 0))
        super().handle_endtag(tag)

    def inline_close_follows(self, text):
        # 3.11.3: for a comment, it looks for the end of each open inline tag up to the next blank line
        tags = len(self.inline_stack)
        if tags:
            blank = self.BLANK.search(self.rawdata, self.line_offset + self.offset)
            left = (blank.start() if blank else len(self.rawdata)) - self.line_offset - self.offset
            self.budget.spend(len(self.rawdata) // COPY + tags * (64 + left // SCAN))
        return super().inline_close_follows(text)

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
            spaces = len(info) - len(info.lstrip(" "))
            self.budget.spend(spaces * spaces // 2)             # it splits them in two in every way
            if fence not in closing:
                self.budget.spend((1 + spaces) * left // SCAN)
            if not info.strip(" "):
                closing[fence] = True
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


# Python-Markdown 3.11's emphasis patterns; 3.11.1 has none of them.
POSSIBLE = {getattr(inlinepatterns, name, name): possible for name, possible in (
    ("EM_STRONG_RE", _em_then_strong("*")), ("EM_STRONG2_RE", _em_then_strong("_")),
    ("STRONG_EM_RE", _strong_then_em("*")), ("STRONG_EM2_RE", _strong_then_em("_")),
    ("SMART_STRONG_EM_RE", _strong_em_end))}


class _Run:
    """3.11.1's pattern for a run of one mark, counted: it tries every length of the run."""

    def __init__(self, pattern, token, budget):
        self.pattern, self.run, self.budget = pattern, re.compile(re.escape(token) + "+"), budget

    def match(self, data, pos=0):
        run = self.run.match(data, pos)
        self.budget.spend(1 + (3 * (run.end() - pos) // SCAN if run else 0))
        return self.pattern.match(data, pos)


class _Open(deque):
    """The marks still open, counted: 3.11.3 looks through them for one that fits."""

    def __init__(self, items, budget):
        super().__init__(items)
        self.budget = budget

    def __getitem__(self, i):
        size = len(self) or 1
        self.budget.spend(4 + min(i % size, -i % size) // (4 * COPY))       # a deque is walked from its nearer end
        return super().__getitem__(i)


class _Unpaired(list):
    """The marks left over, counted: up to 3.11.3 they are taken off the front, which moves the rest."""

    def __init__(self, items, budget):
        super().__init__(items)
        self.budget = budget

    def pop(self, i=-1):
        self.budget.spend(1 + len(self) // 64)
        return super().pop(i)


_BRACKET = re.compile(r"[\[\]]")


def _bracket_text(data, index):
    """LinkInlineProcessor.getText: the text up to the bracket that closes the one before `index`."""
    depth = 1
    for m in _BRACKET.finditer(data, index):
        depth += 1 if m.group() == "[" else -1
        if not depth:
            return data[index:m.start()], m.end(), True
    return data[index:], len(data), False


def _depths(node):
    """What the tree of an element costs: the list of its parents is copied and searched for each element in it, and from
    3.11.1 emphasis nests to any depth."""
    cost, level, depth = 0, [node], 1
    while level:
        cost += len(level) * (depth // SCAN)
        level, depth = [child for parent in level for child in parent], depth + 1
    return cost


class _Counting(Extension):
    """Puts the budget into one Markdown instance. The parsers' own code does the work, so the output is the same."""
    # the patterns that read no further than their own match
    SHORT = ("EscapeInlineProcessor", "AutolinkInlineProcessor", "AutomailInlineProcessor", "SubstituteTagInlineProcessor",
             "HtmlInlineProcessor", "SimpleTagInlineProcessor", "SimpleTextInlineProcessor")

    def __init__(self, budget):
        super().__init__()
        self.budget, self.rough = budget, []

    def extendMarkdown(self, md):
        if "html_block" not in md.preprocessors:                # the counted one would run beside it, not in its place
            raise LookupError("no html_block preprocessor")
        md.preprocessors.register(_Fences(md, self.budget), "count_fences", 26)         # fenced_code is 25
        md.preprocessors.register(_HtmlBlocks(md, self.budget), "html_block", 20)       # in place of its own
        md.preprocessors.register(_Paragraphs(md, self.budget), "count_paragraphs", 1)
        md.parser.blockprocessors.register(_Blocks(md.parser, self.budget), "count_blocks", 1000)
        for p in md.inlinePatterns:
            self.pattern(p)

    def pattern(self, p):
        """Count a pattern from inside; if it isn't one we know, count each of its calls as reading the rest of the text."""
        spend, handle = self.budget.spend, p.handleMatch
        inside = self.links(p) or self.code_spans(p) or self.emphasis(p) or type(p).__name__ in self.SHORT
        if not inside:
            self.rough.append(type(p).__name__)

        def handle_match(m, data):
            spend(16 + len(data) // COPY + (0 if inside else len(data) - m.start()))
            found = handle(m, data)
            if len(found[0] if isinstance(found[0], Element) else ()):
                spend(_depths(found[0]))
            return found
        p.handleMatch = handle_match

    def links(self, p):
        text, link, spend = getattr(p, "getText", None), getattr(p, "getLink", None), self.budget.spend
        if not (text and link):
            return False
        if hasattr(p, "_findBracketEnds"):                      # 3.11.4 reads the whole paragraph again after every link
            text = _bracket_text

        def get_text(data, index):
            found = text(data, index)
            spend(found[1] - index)
            return found

        def get_link(data, index):
            found = link(data, index)
            spend(found[2] - index if found[3] else len(data) - index)
            return found
        p.getText, p.getLink = get_text, get_link
        return True

    def code_spans(self, p):
        spans, spend = getattr(p, "find_code_spans", None), self.budget.spend
        if not spans:
            return False

        def find_code_spans(start, data):
            found = spans(start, data)
            end = found[1] if found else None                   # nothing found: None, and from 3.11.3 (start, None)
            spend((end if end is not None and data[end:end + 1] == "`" else len(data)) - start)
            return found
        p.find_code_spans = find_code_spans
        return True

    def emphasis(self, p):
        budget, delimiters, search = self.budget, getattr(p, "delimiters", None), getattr(p, "search", None)
        if getattr(p, "PATTERNS", None):                        # 3.11
            p.PATTERNS = [item._replace(pattern=_Counted(item.pattern, budget, POSSIBLE.get(item.pattern.pattern)))
                          for item in p.PATTERNS]
            return True
        if not (search and isinstance(delimiters, dict) and delimiters and isinstance(getattr(p, "stack", None), list)
                and all(hasattr(d, "boundary") and isinstance(getattr(d, "stack", None), deque) for d in delimiters.values())):
            return False
        for token, d in delimiters.items():                     # 3.11.1 and later
            d.boundary, d.stack = _Run(d.boundary, token, budget), _Open(d.stack, budget)
        p.stack = _Unpaired(p.stack, budget)

        def counted_search(data, start):
            m = search(data, start)
            budget.spend((m.start() if m else len(data)) - start)
            return m
        p.search = counted_search
        return True


def convert(text, budget=None, extensions=(), **options):
    """markdown.markdown(text, ...), or TooLarge."""
    try:
        return markdown.markdown(text, extensions=[*extensions, _Counting(budget or Budget())], **options)
    except RecursionError:
        raise TooLarge("nested too deeply") from None


def _check():
    """Does the limit work with this Python-Markdown? Each part of a note has to cost what reading it takes."""
    counting = None
    try:
        for what, text, least in (("HTML", "<a " * 200, 10000), ("code fences", "~~~a\n" * 200, 10000),
                                  ("blocks", "a\n\n" * 200, 3000), ("code spans", "`" + "a " * 1500, 3000),
                                  ("links", "[a](" * 100, 10000), ("emphasis", "*a " + "*" * 300 + " ***b" * 100, 10000)):
            counting = _Counting(Budget())
            markdown.markdown(text, extensions=[counting])
            if BUDGET - counting.budget.left < (len(text) if counting.rough else least):
                raise LookupError("%s: not counted" % what)
        markdown.markdown("<b><!-- a --></b> <p>*a* _b_ ***c** d* `e` [f](g) ![h][i]</p>\n\n*a* _b_ ***c** d* `e` [f](g) ![h][i]",
                          extensions=[_Counting(Budget())])
    except Exception as e:
        raise ImportError(NO_LIMIT % ("%s: %s" % (type(e).__name__, e))) from e
    if counting.rough:
        warnings.warn("vaultkit counts the work of %s only roughly with Python-Markdown %s: it is tested with %s to %s"
                      % ((", ".join(sorted(set(counting.rough))), markdown.__version__) + TESTED), RuntimeWarning, stacklevel=2)


_check()
