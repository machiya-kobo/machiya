"""Allow-list HTML for a note's rendered body (v0.13): what Vault.render returns, and what a room puts in its pages.

A note is data, not code. Its Markdown may carry raw HTML (python-markdown passes it through), and a vault can be
written by someone other than the person reading it (a shared vault, a clipped web page), so every rendered body goes
through clean() before it reaches a page: known tags and attributes only; no script, style, iframe, form or event
handler; links and images only with a safe scheme (never javascript:, data:, vbscript:).

    clean(markup)                               pages: URLs kept as written; http(s), mailto, obsidian, gemini, gopher
    clean(markup, base=URL, schemes=API_SCHEMES)  an API answer read outside the room: relative URLs made absolute

autolink=True also turns bare http(s)/gemini/gopher URLs in text into links (never inside <a>, <code> or <pre>), with
trailing punctuation and an unbalanced closing bracket left out of the link.

v0.29: a `class` attribute is kept only when every class in it is on the allow-list (vaultkit's own: task, wikilink,
seed, mermaid, and language-* from fenced code); otherwise the whole attribute goes. remote_images="click" (pages
that ask for it) turns an image from another site into a placeholder (the address, the alt text and a Load image
button that ui/machiya.js answers), so opening a note doesn't tell that site; "link" (pages without script) makes it a
link. v0.44: with "click", a Mermaid diagram that could fetch something when it is drawn (an image, a style's url())
keeps its source on the page instead of its class, so it isn't drawn. An image under `own` (the room's /a/ path) or with
a relative address is the vault's and loads as before.
"""
import html
import re
from html.parser import HTMLParser
from urllib.parse import urljoin

from .limits import TOO_LARGE, Budget, CountedParser, TooLarge

ALLOWED = {"a", "abbr", "b", "blockquote", "br", "code", "dd", "del", "details", "div", "dl", "dt", "em",
           "figcaption", "figure", "h1", "h2", "h3", "h4", "h5", "h6", "hr", "i", "img", "input", "ins", "kbd", "li",
           "mark", "ol", "p", "pre", "s", "small", "span", "strong", "sub", "summary", "sup", "table", "tbody", "td",
           "tfoot", "th", "thead", "tr", "u", "ul"}
DROP_WITH_CONTENT = {"script", "style", "iframe", "object", "embed", "template", "noscript", "svg", "math",
                     "form", "textarea", "select", "button", "head", "title"}
ATTRS = {"a": {"href", "title"}, "img": {"src", "alt", "title", "width", "height"},
         "td": {"colspan", "rowspan", "align"}, "th": {"colspan", "rowspan", "align"}, "ol": {"start"},
         "table": {"border", "cellpadding", "cellspacing"},      # Niwa's retro pages (Netscape-era tables)
         "input": {"type", "checked", "disabled"}, "span": {"title"}, "abbr": {"title"}}
COMMON = {"class"}
VOID = {"br", "hr", "img", "input"}
PAGE_SCHEMES = ("http", "https", "mailto", "obsidian", "gemini", "gopher")
API_SCHEMES = ("http", "https", "mailto", "obsidian")
SCHEME_RE = re.compile(r"^([a-z][a-z0-9+.-]*):", re.I)
URL_RE = re.compile(r"\b(?:https?|gemini|gopher)://[^\s<>\"']+", re.I)
NO_LINK_IN = {"a", "code", "pre"}
CLASSES = {"task", "wikilink", "seed", "mermaid"}                       # v0.29: vaultkit's own classes
CLASS_RE = re.compile(r"language-[A-Za-z0-9_+#.-]{1,40}")              # fenced code's highlighting class
REMOTE_RE = re.compile(r"^https?://", re.I)
WEB_RE = re.compile(r"(https?):(?!//[^/\\])[/\\]*", re.I)                 # not followed by exactly //
OTHER_HOST_RE = re.compile(r"[/\\]{2}")


def keep_class(value):
    """v0.29: the class attribute's value to keep, or None when any class in it isn't on the allow-list."""
    names = (value or "").split()
    if not names or not all(n in CLASSES or CLASS_RE.fullmatch(n) for n in names):
        return None
    return " ".join(names)


def _trim(url):
    """A bare URL without the sentence around it: trailing .,;:!?'" and a closing bracket nobody opened."""
    end = len(url)
    extra = {c: url.count(c) - url.count(o) for o, c in ("()", "[]", "{}")}      # closing brackets nobody opened
    while end:
        last = url[end - 1]
        if extra.get(last, 0) > 0:
            extra[last] -= 1
        elif last not in ".,;:!?'\"":
            break
        end -= 1
    return url[:end]


def address(value):
    """An address as a browser reads it (v0.44): without the characters it ignores (controls, whitespace), and with the
    // after http: or https: that it puts there itself when it is missing or written with other slashes."""
    v = "".join(c for c in (value or "") if ord(c) > 32 and ord(c) != 127)
    m = WEB_RE.match(v)
    return m.group(1) + "://" + v[m.end():] if m else v


def safe_url(value, schemes=PAGE_SCHEMES, base=None):
    """The URL to keep, or None. It is read as a browser reads it (address), so "java\\tscript:" is seen for what it
    is. With base, a relative URL is made absolute on it."""
    v = address(value)
    m = SCHEME_RE.match(v)
    if m:
        return v if m.group(1).lower() in schemes else None
    if OTHER_HOST_RE.match(v):                   # another host, scheme-relative: only via a known scheme
        return None
    return urljoin(base, v) if base else v


def _decoded(source):
    """A diagram's text with its escapes undone: HTML's (&#47;), Mermaid's (#47;), and those of the JSON, YAML and CSS
    it may hold (\\u002f, \\x2f, \\2f). None when they are nested too deeply to be anything honest."""
    def char(m):
        n = int(m.group(m.lastindex), 10 if m.group(0).startswith("#") else 16)
        return chr(n) if n < 0x110000 else ""
    for _ in range(4):
        out = html.unescape(re.sub(r"#([a-z]+;)", r"&\1", source))
        out = re.sub(r"#([0-9]{1,7});|\\u([0-9a-f]{4})|\\x([0-9a-f]{2})|\\([0-9a-f]{1,6})\s?", char, out, flags=re.I)
        if out == source:
            return out
        source = out
    return None


DIAGRAM_MAX = 50_000                # characters: Mermaid itself refuses a longer one
DIAGRAM_LOADS_RE = re.compile(                                          # a class's <<use>> is only a label
    r"<\s*(?:img|image|picture|source|video|audio|link|style|use|svg|feimage|iframe|object|embed|input)\b(?!>>)"
    r"|\burl\s*\(|\bimage(?:-set)?\s*\(|\bsrc\s*\(|@import|themeCSS|!\[[^\]]{0,500}+\]\s*\(", re.I)
ANY_TAG_RE = re.compile(r"<\s*[a-z]", re.I)
LOADING_ATTR_RE = re.compile(r"\b(?:src|srcset|style|background|poster|data)\s*=", re.I)
IMAGE_SHAPE_RE = re.compile(r"\bimg\b", re.I)


def diagram_loads(source):
    """Could drawing this Mermaid source fetch something from another site (v0.44)? Errs on the side of yes."""
    text = _decoded(source) if len(source) <= DIAGRAM_MAX else None
    return text is None or bool(DIAGRAM_LOADS_RE.search(text) or ANY_TAG_RE.search(text) and LOADING_ATTR_RE.search(text)
                                or "@{" in text and IMAGE_SHAPE_RE.search(text) or "C4" in text and "//" in text)


class Sanitizer(CountedParser, HTMLParser):
    def __init__(self, base=None, schemes=PAGE_SCHEMES, autolink=False, remote_images="load", own=None):
        super().__init__(convert_charrefs=True)
        self.budget = Budget()
        self.base = base.rstrip("/") + "/" if base else None
        self.schemes, self.autolink = schemes, autolink
        if remote_images not in ("load", "click", "link"):
            raise ValueError("remote_images must be load, click or link, not %r" % (remote_images,))
        self.remote_images, self.own = remote_images, own
        self.out, self.skip, self.open = [], 0, []
        self.diagram = None                       # v0.44: (its place in out, its depth, its text) while inside a Mermaid block
        self.count = {}                           # v0.44: how many of each tag are open, so nothing searches the list

    def handle_starttag(self, tag, attrs):
        if tag in DROP_WITH_CONTENT:
            self.skip += 1
            return
        if self.skip or tag not in ALLOWED:
            return
        first = {}
        for k, v in attrs:
            first.setdefault(k, v)                # v0.44: of an attribute written twice, a browser takes the first
        attrs = list(first.items())
        if tag == "input" and dict(attrs).get("type") != "checkbox":
            return                                # a task list's box, nothing else
        if tag == "img" and self.remote_images != "load" and self.placeholder(dict(attrs)):
            return
        kept = []
        for k, v in attrs:
            if k not in ATTRS.get(tag, set()) | COMMON:
                continue
            if k == "checked":
                kept.append(" checked")
                continue
            if k == "disabled":
                continue                          # every box is disabled (below)
            if v is None:
                continue
            if k == "class":
                v = keep_class(v)
                if v is None:
                    continue
            if k in ("href", "src"):
                v = safe_url(v, self.schemes, self.base)
                if v is None:
                    continue
            kept.append(' %s="%s"' % (k, html.escape(v, quote=True)))
        if tag == "input":
            kept.append(" disabled")              # a page shows the note; it can't change it
        self.out.append("<%s%s>" % (tag, "".join(kept)))
        if tag == "code" and self.remote_images == "click" and "language-mermaid" in (keep_class(first.get("class")) or "").split():
            if self.diagram is None:
                self.diagram = (len(self.out) - 1, len(self.open), [])
            else:
                self.out[-1] = "<code>"           # one inside another: the outer one is looked at whole
        if tag not in VOID:
            self.open.append(tag)
            self.count[tag] = self.count.get(tag, 0) + 1

    def pop(self):
        tag = self.open.pop()
        self.count[tag] -= 1
        self.out.append("</%s>" % tag)
        if self.diagram and len(self.open) == self.diagram[1]:
            if diagram_loads("".join(self.diagram[2])):
                self.out[self.diagram[0]] = "<code>"        # the page doesn't draw it: its source shows instead
            self.diagram = None
        return tag

    def placeholder(self, attrs):
        """v0.29: an image from another site (an absolute http(s) address that isn't under `own`) as a placeholder
        (remote_images "click") or a link ("link"). -> True when it wrote one."""
        src = address(attrs.get("src"))
        if not REMOTE_RE.match(src) or (self.own and src.startswith(self.own)):
            return False
        url, alt = html.escape(src, quote=True), html.escape((attrs.get("alt") or "").strip(), quote=True)
        label = alt or "image"
        if self.remote_images == "link":
            self.out.append('<a href="%s">[%s]</a>' % (url, label))
            return True
        self.out.append('<span class="remote-img" data-src="%s" data-alt="%s"><span class="remote-img-alt">%s</span> '
                        '<span class="remote-img-url">%s</span> <button type="button" class="remote-img-load">'
                        'Load image</button></span>' % (url, alt, label, url))
        return True

    def handle_startendtag(self, tag, attrs):
        if tag in DROP_WITH_CONTENT:
            return                                # <script/>: nothing inside to skip
        self.handle_starttag(tag, attrs)
        if tag in self.open[-1:] and tag not in VOID:
            self.pop()

    def handle_endtag(self, tag):
        if tag in DROP_WITH_CONTENT:
            self.skip = max(0, self.skip - 1)
            return
        if self.skip or tag not in ALLOWED or tag in VOID or not self.count.get(tag):
            return
        while self.open:                          # close what was left open inside it, so the output stays balanced
            if self.pop() == tag:
                break

    def handle_data(self, data):
        if self.skip:
            return
        if self.diagram:
            self.diagram[2].append(data)
        if not self.autolink or any(self.count.get(t) for t in NO_LINK_IN):
            self.out.append(html.escape(data, quote=False))
            return
        at = 0
        for m in URL_RE.finditer(data):
            url = _trim(m.group(0))
            if not url or safe_url(url, self.schemes) is None:
                continue
            self.out.append(html.escape(data[at:m.start()], quote=False))
            self.out.append('<a href="%s">%s</a>' % (html.escape(url, quote=True), html.escape(url, quote=False)))
            at = m.start() + len(url)
        self.out.append(html.escape(data[at:], quote=False))

    def close(self):
        super().close()
        while self.open:
            self.pop()


def clean(markup, base=None, schemes=PAGE_SCHEMES, autolink=False, remote_images="load", own=None):
    """markup with everything not on the allow-list removed (see the module docstring). v0.44: TOO_LARGE for markup that
    takes too much work to read (limits.py)."""
    s = Sanitizer(base, schemes, autolink, remote_images, own)
    try:
        s.feed(markup or "")
        s.close()
    except TooLarge:
        return TOO_LARGE
    return "".join(s.out)
