"""No unmotivated decoration (docs/style-guide.md, rule 6): ui/machiya.css and site/style.css add no new uppercase
text, animation, gradient or badge/live/pulse class. What's there today is allowed below, each with its reason; an
entry that no longer matches anything fails too, so the list stays exact. Standard library only."""
import os
import re
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")

STYLESHEETS = ("ui/machiya.css", "site/style.css")

# (stylesheet, what, selector): why it's allowed
ALLOWED = {
    ("ui/machiya.css", "uppercase", ".settings h2"): "Settings' section headings, after Shiori's (owner kept)",
    ("ui/machiya.css", "uppercase", ".signin .item > span"): "the sign-in's field labels, after Shiori's (owner kept)",
    ("ui/machiya.css", "gradient", '[data-fade="end"]'): "the edge mask on a row that scrolls on (data-fade)",
    ("ui/machiya.css", "gradient", '[data-fade="start"]'): "the edge mask on a row that scrolls on (data-fade)",
    ("ui/machiya.css", "gradient", '[data-fade="both"]'): "the edge mask on a row that scrolls on (data-fade)",
    ("ui/machiya.css", "animation", ".pull.loading svg"): "pull to refresh's spinner, while the page reloads",
    ("ui/machiya.css", "infinite", ".pull.loading svg"): "pull to refresh's spinner, while the page reloads",
    ("ui/machiya.css", "class", "main.live-loading"): "dims the results while a live search is in flight",
    ("site/style.css", "animation", ".spin .w"): "the hero's word flip (owner's choice)",
    ("site/style.css", "infinite", ".spin .w"): "the hero's word flip (owner's choice)",
    ("site/style.css", "animation", ".spin .all"): "the hero's word flip and its \"everything\" (owner's choice)",
    ("site/style.css", "infinite", ".spin .all"): "the hero's word flip and its \"everything\" (owner's choice)",
    ("site/style.css", "gradient", ".spin .all"): "the gradient \"everything\" in the hero (owner's choice)",
}

DECORATION = [
    ("uppercase", re.compile(r"text-transform\s*:\s*uppercase", re.I)),
    ("animation", re.compile(r"(?:^|[;\s])animation\s*:(?!\s*none\s*(?:!important\s*)?(?:;|$))", re.I)),
    ("infinite", re.compile(r"\binfinite\b", re.I)),
    ("gradient", re.compile(r"\b(?:linear|radial)-gradient\(", re.I)),
]
CLASSES = ("badge", "live", "pulse")


def rules(css):
    """(selector, declarations) for each rule, comments dropped; a rule inside @media or @supports counts as its own,
    and an @keyframes step (from, to, 50%) is skipped."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", css):
        for sel in m.group(1).split(","):
            sel = " ".join(sel.split())
            if sel and not re.fullmatch(r"from|to|[\d.]+%", sel):
                yield sel, m.group(2)


def findings(css):
    """{(what, selector)} for every piece of decoration in css."""
    out = set()
    for sel, body in rules(css):
        for what, pattern in DECORATION:
            if pattern.search(body):
                out.add((what, sel))
        names = re.findall(r"\.(-?[A-Za-z_][\w-]*)", sel)
        if any(n == c or n == c + "s" or n.startswith(c + "-") for n in names for c in CLASSES):
            out.add(("class", sel))
    return out


class CssLintTest(unittest.TestCase):

    def test_no_new_decoration(self):
        for path in STYLESHEETS:
            with open(os.path.join(ROOT, path), encoding="utf-8") as f:
                found = findings(f.read())
            allowed = {(what, sel) for (p, what, sel) in ALLOWED if p == path}
            self.assertEqual(sorted(found - allowed), [], "%s: new decoration; see docs/style-guide.md rule 6" % path)
            self.assertEqual(sorted(allowed - found), [], "%s: allowed but gone; drop it from ALLOWED" % path)

    def test_the_checks_catch_each_kind(self):
        css = """
        .x { text-transform: UPPERCASE; }   /* a comment { .badge { } } */
        .y { animation: spin 1s; }
        .y2 { transition: none; animation-delay: 2s; }
        .z { opacity: 1 } .z2 { animation: none; }
        .g { background: radial-gradient(red, blue); }
        .h { mask-image: linear-gradient(red, blue); }
        .i { animation-iteration-count: infinite; }
        @media (min-width: 1px) { .card .badge, .ok { color: red; } }
        .live { color: red; } .pulse-dot { color: red; } .badges { color: red; } .alive { color: red; }
        @keyframes k { from { opacity: 0; } 50% { opacity: .5; } to { opacity: 1; } }
        """
        self.assertEqual(findings(css), {
            ("uppercase", ".x"), ("animation", ".y"), ("gradient", ".g"), ("gradient", ".h"), ("infinite", ".i"),
            ("class", ".card .badge"), ("class", ".live"), ("class", ".pulse-dot"), ("class", ".badges")})


if __name__ == "__main__":
    unittest.main()
