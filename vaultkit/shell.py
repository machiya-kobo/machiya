"""The shared page shell of Machiya's web rooms (docs/design.md, docs/ui.md): the document, the header (seal,
wordmark, nav, the Rooms switcher, the settings gear), the phone tab bar (the room's tabs + a Rooms tab), the footer
status line, and the /settings page. Pairs with ui/machiya.css and ui/machiya.js (vendored next to this package, in
app/vaultkit/ui/).

An app builds pages with `page(ctx, room, title, body, ...)`; `ctx` needs `.theme` (and optionally `.text`), which
`prefs(cookie_header)` reads from the cookies machiya.js writes. Room links come from MACHIYA_ROOMS (see rooms()):
a room or neighbour that isn't configured is simply left out, so an app standing alone shows no switcher at all.
A deployment can add rooms of its own with MACHIYA_EXTRA_ROOMS (see extra_rooms()).
"""
import hashlib
import html
import json
import os
import re
import sys
import unicodedata
from collections import namedtuple
from urllib.parse import unquote, urlsplit

from . import names, palettes

ROOMS = [   # (key, name, seal, what it is) front to back through the house, then the neighbours
    ("shiori", "Shiori", "栞", "search"),
    ("konbini", "Konbini", "店", "board"),
    ("niwa", "Niwa", "庭", "garden"),
    ("kura", "Kura", "蔵", "notes"),
]
NEIGHBOURS = [("nogon", "Nogon", "pages"), ("searxng", "SearXNG", "the web")]   # nogon: `hister` before 0.41
# The house itself: the stack's front door and status page (stack/landing). Not a room in the order above: with
# MACHIYA_ROOMS naming `machiya=<url>`, every Rooms menu ends with a "Machiya · home" row (v0.19.1) and the footer's
# "Part of Machiya" links there; without it, there's no row and "Part of Machiya" links to SITE_URL (v0.43).
HOUSE = ("machiya", "Machiya", "町", "home")
SITE_URL = "https://machiya-kobo.github.io/"                              # the project's public site (the footer)
THEMES = [("system", "System"), ("day", "Light"), ("night", "Dark")]     # the appearance (setting `theme`)
PALETTES = palettes.CHOICES                                              # the theme (setting `palette`, v0.15)
TEXT_SIZES = [("xsmall", "Extra Small"), ("small", "Small"), ("standard", "Standard"), ("large", "Large"),
              ("xlarge", "Extra Large")]

_SVG = ('<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" '
        'stroke-linejoin="round" aria-hidden="true">%s</svg>')
GLYPH = {   # one glyph per room everywhere (Shiori uses SF Symbols for the same shapes)
    "shiori": _SVG % '<path d="M7 3h10v18l-5-4-5 4z"/>',                                           # ribbon
    "konbini": _SVG % '<rect x="3" y="4" width="5" height="16" rx="1"/><rect x="10" y="4" width="5" height="10" rx="1"/>'
                      '<rect x="17" y="4" width="4" height="13" rx="1"/>',                           # columns
    "niwa": _SVG % '<path d="M12 22v-8M12 14c0-4 3-7 8-7-1 5-4 7-8 7zM12 14c0-4-3-7-8-7 1 5 4 7 8 7z"/>',  # sprout
    "kura": _SVG % '<path d="M4 5a2 2 0 0 1 2-2h13v16H6a2 2 0 0 0-2 2z"/><path d="M4 19V5M8 7h7"/>',     # book
    "nogon": _SVG % '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',                          # history
    "searxng": _SVG % '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18"/>',  # web
    "person": _SVG % '<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>',               # who's signed in
    "search": _SVG % '<circle cx="11" cy="11" r="7"/><path d="m20 20-4-4"/>',                                  # every room's Search tab (v0.16.2)
    "close": _SVG % '<path d="M6 6l12 12M18 6 6 18"/>',                                 # the search pill's clear X (v0.17.1)
    "rooms": _SVG % '<path d="M3 11 12 4l9 7v9H3z"/><path d="M9 20v-5h6v5"/>',                           # the house
    "door": _SVG % '<path d="M6 21V4a1 1 0 0 1 1-1h10a1 1 0 0 1 1 1v17M3 21h18M14 12v.01"/>',             # an extra room
    "gear": _SVG % '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1'
                   'a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0'
                   '-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1'
                   'a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9'
                   'a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1'
                   ' 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"/>',
}


def e(text):
    return html.escape(str(text or ""), quote=True)


def source_url(env=None):
    """MACHIYA_SOURCE_URL: where this room's source code is published, or "". The AGPL (section 13) says people who use a
    room over a network must be offered its source, so when this is set the footer and About link to it. Unset (the
    default): nothing is shown and every page is byte-identical to one built without this setting. Only a plain http(s)
    address is accepted (no scripts, no whitespace); anything else counts as unset."""
    url = ((env if env is not None else os.environ).get("MACHIYA_SOURCE_URL") or "").strip()
    return url if url.startswith(("http://", "https://")) and not any(c.isspace() or c in '<>"\'' for c in url) else ""


# -- configuration ----------------------------------------------------------------------------------------------

def rooms(env=None):
    """{key: url} from MACHIYA_ROOMS="shiori=https://…,konbini=https://…,niwa=…,kura=…,nogon=…,searxng=…,machiya=…"
    (no trailing slashes). Unset or empty = no links; a key may be left out. `machiya` is the house (HOUSE). The old
    key `hister=` is read as `nogon` (0.41)."""
    raw = (env if env is not None else os.environ).get("MACHIYA_ROOMS", "")
    out = {}
    for part in raw.split(","):
        if "=" in part:
            k, v = part.split("=", 1)
            if k.strip() and v.strip():
                out[names.room_key(k.strip().lower())] = v.strip().rstrip("/")   # hister= is read as nogon (0.41)
    return out


# -- extra rooms (MACHIYA_EXTRA_ROOMS, docs/ui.md "Extra rooms") ---------------------------------------------------
ExtraRoom = namedtuple("ExtraRoom", "key name seal url icon what", defaults=("",))   # what: v0.40
EXTRA_MAX = 8                                       # entries; any more are skipped
RESERVED_KEYS = set(names.ROOM_ALIASES)             # hister: the nogon neighbour's old id, still read as nogon (0.41)
EXTRA_KEY_RE = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,30}[a-z0-9])?\Z")
_extra_seen = {}                                    # the setting's value -> its rooms (each value is parsed and warned once)


def _builtin_keys():
    """Keys an extra room may not take: the rooms, the neighbours, the house, the Apps and the per-app namespaces."""
    from . import prefs
    return ({r[0] for r in ROOMS} | {n[0] for n in NEIGHBOURS} | {HOUSE[0]} | set(prefs.APPS) | set(prefs.APP_NAMES)
            | set(GLYPH) | RESERVED_KEYS)


def extra_url(url):
    """An extra room's address (or icon) as given, or "": https://host/... or a path on this room's own origin
    ("/..."). No other scheme, no user:password@, no whitespace, quotes, angle brackets or backslashes."""
    if not url or any(c.isspace() or ord(c) < 32 or ord(c) == 127 or c in '<>"\'`\\' for c in url):
        return ""
    if url.startswith("/"):
        return "" if url.startswith("//") else url
    if not url.startswith("https://"):
        return ""
    try:
        parts = urlsplit(url)
        parts.port                                  # raises on a malformed port
    except ValueError:
        return ""
    return url if parts.scheme == "https" and parts.hostname and "@" not in parts.netloc else ""


def _extra_seal(seal):
    """One printable character (a letter, number, punctuation or symbol), or "" for none; None when invalid."""
    if not seal:
        return ""
    if len(seal) != 1 or unicodedata.category(seal)[0] not in "LNPS":
        return None
    return seal


def _parse_extra(raw):
    out, taken, builtin = [], set(), _builtin_keys()
    for i, entry in enumerate((x.strip() for x in raw.split(";")), 1):
        if not entry:
            continue
        fields = [f.strip() for f in entry.split("|")]
        key = fields[0] if fields else ""
        why = ""
        if len(fields) not in (4, 5, 6):
            why = "needs key|name|seal|url, key|name|seal|url|icon or key|name|seal|url|icon|what"
        elif not EXTRA_KEY_RE.match(key):
            why = "the key is 1-32 of a-z, 0-9 and -"
        elif key in builtin:
            why = "%s is a built-in key" % key
        elif key in taken:
            why = "%s is already an extra room" % key
        elif not 1 <= len(fields[1]) <= 40 or not fields[1].isprintable():
            why = "the name is 1-40 printable characters"
        elif _extra_seal(fields[2]) is None:
            why = "the seal is one character, or empty"
        elif not extra_url(fields[3]):
            why = "the url is https:// or a path on this origin"
        elif len(fields) >= 5 and fields[4] and not extra_url(fields[4]):
            why = "the icon is https:// or a path on this origin, or empty"
        elif len(fields) == 6 and (len(fields[5]) > 20 or not fields[5].isprintable()):
            why = "what it is is at most 20 printable characters, or empty"
        elif len(out) >= EXTRA_MAX:
            why = "at most %d extra rooms" % EXTRA_MAX
        if why:
            print("MACHIYA_EXTRA_ROOMS: skipped entry %d (%s)" % (i, why), file=sys.stderr, flush=True)
            continue
        taken.add(key)
        out.append(ExtraRoom(key, fields[1], fields[2], fields[3], fields[4] if len(fields) >= 5 else "",
                             fields[5] if len(fields) == 6 else ""))
    return tuple(out)


def extra_rooms(env=None):
    """[ExtraRoom(key, name, seal, url, icon, what)] from MACHIYA_EXTRA_ROOMS: a deployment's own rooms, shown in every
    Rooms menu after the built-in rooms and before the neighbours, and in Settings, Rooms. Entries are separated by ";",
    fields by "|": `key|Name|seal|url`, `key|Name|seal|url|icon` or (v0.40) `key|Name|seal|url|icon|what`, e.g.
    "example|Example Room|例|https://example.example.ts.net". key: 1-32 of a-z, 0-9 and "-", not a built-in one; Name:
    1-40 printable characters (spaces and any script are fine; "|" and ";" are not); seal: one character or empty;
    url and icon: https:// or a path on the room's own origin (the icon may be empty); what: what it is, a word or two
    shown beside the name like a room's "notes" (at most 20 printable characters, may be empty). An invalid entry is skipped
    with one line on stderr (once per value of the setting); the rest still show. Unset or empty: [] and every page
    is byte-identical to one built without the setting."""
    raw = (env if env is not None else os.environ).get("MACHIYA_EXTRA_ROOMS") or ""
    if not raw.strip():
        return []
    if raw not in _extra_seen:
        if len(_extra_seen) > 16:
            _extra_seen.clear()
        _extra_seen[raw] = _parse_extra(raw)
    return list(_extra_seen[raw])


def _extra(key):
    return next((x for x in extra_rooms() if x.key == key), None)


def extra_mark(x):
    """An extra room's mark: its icon (icon URL), else its seal in an outlined square, else the door glyph. Never a
    room-specific drawing: that stays in the deployment."""
    if x.icon:
        return '<img class="seal icon" data-room="%s" src="%s" alt="" aria-hidden="true">' % (e(x.key), e(x.icon))
    if x.seal:
        return '<span class="seal extra" data-room="%s" aria-hidden="true">%s</span>' % (e(x.key), e(x.seal))
    return '<span class="neighbour" aria-hidden="true">%s</span>' % GLYPH["door"]


class Prefs:
    """The settings the server needs for the first render (cookies written by machiya.js). `text` is the size the page
    shows: the device's own (`text_device`, "Use This Device's Size") when it has one, else the shared one
    (`text_shared`, which Settings' Shared section shows)."""

    def __init__(self, theme="system", text="standard", extra=None, palette=palettes.DEFAULT, text_device=""):
        self.theme = theme if theme in ("system", "night", "day") else "system"
        self.text = text if text in dict(TEXT_SIZES) else "standard"
        self.palette = palette if palette in palettes.PALETTES else palettes.DEFAULT
        self.extra = extra or {}
        self.text_shared = self.text
        self.text_device = text_device if text_device in dict(TEXT_SIZES) else ""
        if self.text_device:
            self.text = self.text_device


COOKIE_DOMAIN = os.environ.get("MACHIYA_COOKIE_DOMAIN", "").strip().lstrip(".")   # e.g. example.ts.net
SHARED_PREFIX = "machiya_"      # shared cookies (Domain=COOKIE_DOMAIN): machiya_theme, machiya_textSize, machiya_show_*


def is_shared(key):
    """Settings one choice of which covers every room on the device (with MACHIYA_COOKIE_DOMAIN set). textSizeDevice
    is this device's own text size: shared by the rooms on the device, never sent to the account."""
    return key in ("theme", "palette", "textSize", "textSizeDevice") or key.startswith("show_")


def prefs(cookie_header, account=None):
    """The first render's settings. A shared cookie (machiya_<key>, written for every room when MACHIYA_COOKIE_DOMAIN
    is set) wins over the room's own cookie of the same key. account (v0.21): the account's shared preferences (a
    fresh browser has no cookies yet: nogonauth's Result.prefs, {"theme", "palette", "text_size", "apps_hidden"}),
    used for whatever the cookies don't say."""
    jar = {}
    for part in (cookie_header or "").split(";"):
        if "=" in part:
            k, v = part.split("=", 1)
            jar[k.strip()] = unquote(v.strip())
    for k in [k for k in jar if k.startswith(SHARED_PREFIX)]:
        jar[k[len(SHARED_PREFIX):]] = jar.pop(k)
    for old, new in names.ROOM_ALIASES.items():         # 0.41: a show_hister cookie is read as show_nogon (nogon wins)
        if "show_" + old in jar:
            jar.setdefault("show_" + new, jar.pop("show_" + old))
    if isinstance(account, dict):
        for key, local in (("theme", "theme"), ("palette", "palette"), ("text_size", "textSize")):
            if local not in jar and isinstance(account.get(key), str):
                jar[local] = account[key]
        hidden = account.get("apps_hidden")
        if isinstance(hidden, str):
            for app in [names.room_key(a.strip()) for a in hidden.split(",") if a.strip()]:
                jar.setdefault("show_" + app, "false")
    theme = jar.get("theme", "system")
    return Prefs("system" if theme == "auto" else theme, jar.get("textSize", "standard"),
                 {k: v for k, v in jar.items() if k not in ("theme", "textSize", "palette", "textSizeDevice")},
                 jar.get("palette", palettes.DEFAULT), jar.get("textSizeDevice", ""))


def search_box(q="", action="/search", placeholder="Search", label="Search"):
    """The room's search field (the header's tools slot, or the top of a search page). machiya.js focuses it on "/"."""
    return ('<form class="search" role="search" action="%s"><input type="search" name="q" value="%s" placeholder="%s" '
            'aria-label="%s" autocomplete="off" spellcheck="false" enterkeyhint="search"></form>'
            % (e(action), e(q), e(placeholder), e(label)))


def search_bar(q="", action="/search", placeholder="Search", label="Search"):
    """The room's search pill (v0.17): a second row of the pinned header at every width, as Shiori's field. Pass it to
    header(search=...). machiya.js shows results as you type (it fetches the room's search page and swaps <main>), and
    "/" focuses it."""
    return ('<form class="search searchbar" role="search" action="%s"><div class="field"><input type="search" name="q" value="%s" '
            'placeholder="%s" aria-label="%s" autocomplete="off" autocapitalize="off" spellcheck="false" enterkeyhint="search">'
            '<button type="button" class="clear" aria-label="Clear" title="Clear search">%s</button>'
            '<button type="submit" class="go" aria-label="Search" title="Search">%s</button></div></form>'
            % (e(action), e(q), e(placeholder), e(label), GLYPH["close"], GLYPH["search"]))


def handoff(q, links=None):
    """"Search everything in Shiori ›" for the end of a room's results (a room searches its own things first, then hands
    the query to Shiori). "" without a Shiori address or a query."""
    links = links if links is not None else rooms()
    if not q or "shiori" not in links:
        return ""
    from urllib.parse import quote
    return ('<a class="handoff" href="%s/#/search?q=%s"><span class="seal icon" data-room="shiori" aria-hidden="true"></span>'
            'Search everything in Shiori<span class="arrow" aria-hidden="true">›</span></a>' % (e(links["shiori"]), quote(q, safe="")))


# -- titles, headers, messages (v0.13) ---------------------------------------------------------------------------------

def title(room, what=""):
    """Every page's <title>: "What - Room" ("Lantern - Kura", "Not Found - Konbini"), the room alone for its home."""
    _, name, _, _ = room_info(room)
    return "%s - %s" % (what, name) if what else name


# Every HTML page a room serves: what a note's body may do is decided by the sanitizer (vaultkit.sanitize) and, behind
# it, by this policy. Scripts only from the room itself (no inline script, no handler attributes); images from anywhere
# a note links to; nothing framed except by the room itself; forms post only to the room.
CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob: https: http:; "
       "media-src 'self' https: http:; connect-src 'self'; font-src 'self'; object-src 'none'; base-uri 'self'; "
       "form-action 'self'; frame-src 'self'; frame-ancestors 'self'")


def security_headers(csp=CSP):
    """[(header, value)] for every HTML page (v0.13): the CSP above, no MIME sniffing, the path never leaves the
    room in a Referer. A room adds these to its own (Content-Type, Cache-Control). v0.14: also Accept-CH for the
    device's colour scheme, so the browser sends Sec-CH-Prefers-Color-Scheme with later requests (the manifest's).
    v0.22: X-Frame-Options SAMEORIGIN too (frame-ancestors for browsers that only know the old header). Every other
    response gets websafe.base_headers(), and vault files websafe.asset_headers(name)."""
    return [("Content-Security-Policy", csp), ("X-Content-Type-Options", "nosniff"), ("X-Frame-Options", "SAMEORIGIN"),
            ("Referrer-Policy", "same-origin"), ("Accept-CH", COLOR_HINT)]


# -- the manifest's colours (v0.14) -------------------------------------------------------------------------------------

COLOR_HINT = "Sec-CH-Prefers-Color-Scheme"
def _colors(palette, mode):
    v = palettes.PALETTES.get(palette, palettes.PALETTES[palettes.DEFAULT])[3][mode]
    return {"background_color": v["bg"], "theme_color": v["bg"]}   # v0.32.3: the bar is the page's --bg (iOS paints it so anyway)


NIGHT = _colors(palettes.DEFAULT, "dark")
DAY = _colors(palettes.DEFAULT, "light")
MANIFEST_VARY = "Cookie, " + COLOR_HINT      # the manifest's Vary header: the theme cookie and the hint choose it


def manifest_colors(theme, headers=None, palette=palettes.DEFAULT):
    """The manifest's background_color and theme_color: what an installed app's splash screen and title bar use.
    Night or Day as chosen in Settings; with System, the device's own scheme when the browser says it
    (Sec-CH-Prefers-Color-Scheme, which security_headers' Accept-CH asks for), else Night. With System the answer also
    carries user_preferences.color_scheme_dark (the manifest's per-scheme colours, where a browser supports them), so
    a light install still opens dark when the device is dark. Serve the manifest with Vary: MANIFEST_VARY.
    palette (v0.15): the chosen theme's colours (its bg and its bars' colour), Tokyo Night by default."""
    theme = "system" if theme == "auto" else theme
    night, day = _colors(palette, "dark"), _colors(palette, "light")
    if theme == "night":
        return night
    if theme == "day":
        return day
    hint = ((headers.get(COLOR_HINT) if headers is not None else "") or "").strip().strip('"').lower()
    out = dict(day if hint == "light" else night)
    out["user_preferences"] = {"color_scheme_dark": night}
    return out


def message(heading, text="", actions=()):
    """A short page body (not found, offline, sign in first): a heading, a sentence and a row of buttons
    [(href, label)], centred (machiya.css main.msg, .empty). The first action is the main one."""
    buttons = "".join('<a class="button%s" href="%s">%s</a>' % ("" if i else " primary", e(h), e(l))
                      for i, (h, l) in enumerate(actions))
    return ('<main class="msg"><div class="empty"><h2>%s</h2>%s%s</div></main>'
            % (e(heading), ('<p>%s</p>' % e(text)) if text else "", ('<p class="actions">%s</p>' % buttons) if buttons else ""))


def not_found(room, what=""):
    """The body of a 404: what wasn't found, and the way home."""
    _, name, _, _ = room_info(room)
    return message("Not Found", ("There's nothing at %s." % what) if what else "There's nothing here.",
                   [("/", "Go to %s" % name)])


def offline(room, link=None):
    """The body of the precached /offline page: no status line, no claims about the network the person uses. link (0.44.3):
    (href, label) of a page the room keeps on the device, for an app whose first page isn't kept (Niwa's desk); keep it
    there with service_worker(ahead=[href])."""
    _, name, _, _ = room_info(room)
    return message("Offline", "%s can't be reached. Pages you've opened before still work." % name,
                   [("", "Try Again")]       # "" is the page's own address: the worker shows this in place of the page asked for
                   + ([link] if link else []))


# -- header, tabs, footer ----------------------------------------------------------------------------------------

UI_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ui")   # vendored: app/vaultkit/ui
if not os.path.isdir(UI_DIR):                                                 # machiya-kobo/machiya itself: ui/ at the root
    UI_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ui")


def _ui_hash(name):
    try:
        with open(os.path.join(UI_DIR, name), "rb") as f:
            return hashlib.sha1(f.read()).hexdigest()[:10]
    except OSError:
        return "0"


UI_VERSION = {n: _ui_hash(n) for n in ("machiya.css", "machiya.js", "machiya-sw.js")}


def ui_url(name):
    """/static/machiya.css?v=<content hash>: a new vaultkit UI gets a new URL, so apps may cache these for good (and a
    service worker can put UI_VERSION into its cache name)."""
    return "/static/%s?v=%s" % (name, UI_VERSION.get(name, "0"))


# -- the service worker (ui/machiya-sw.js; docs/ui.md "Service worker") -----------------------------------------------

SW_IMPORT_RE = re.compile(r"/(?!/)[A-Za-z0-9._~/-]+\.js(\?[A-Za-z0-9._~=&-]*)?\Z")


def service_worker(version, precache, imports=(), **options):
    """A room's whole /sw.js: import the shared core and configure it. version: the room's build hash (it goes into
    the static cache's name, with the UI's); precache: the shell URLs, versioned; options (all optional, JSON):
    offline ("/offline"), timeout (ms, 2500), bypass / network / assetMatch (lists of path regexps: never touched /
    navigations never stored / attachments, stale-while-revalidate), notes ({"match": "^/n/", "limit": 200}),
    pages (30), assets (100), pins (a URL answering {"urls": [...]}: notes kept on the device for good).
    ahead (0.44.3; ["/visit"]): pages fetched before they are opened and kept with the other pages, so they work offline.
    imports (0.39.0): the room's own worker scripts, same-origin paths ending in .js ("/static/push-sw.js"), loaded
    after the core and before it is configured, e.g. a push handler; ValueError for anything else. None: byte-identical
    to before.
    Serve it with Cache-Control: no-cache, and /static/machiya-sw.js from app/vaultkit/ui/ like machiya.css."""
    imports = list(imports or ())
    bad = [i for i in imports if not isinstance(i, str) or not SW_IMPORT_RE.match(i)]
    if bad:
        raise ValueError("service_worker imports are same-origin paths ending in .js, not %r" % (bad[0],))
    cfg = dict(options, version="%s-%s" % (version, UI_VERSION.get("machiya-sw.js", "0")), precache=list(precache))
    extra = "".join("importScripts(%s);\n" % json.dumps(i) for i in imports)
    return "importScripts(%s);\n%smachiyaSW(%s);\n" % (json.dumps(ui_url("machiya-sw.js")), extra, json.dumps(cfg, indent=1))


OFFLINE_PIN = '<meta name="machiya-offline" content="pin">'   # in a note page's head (page(head=…)): kept for good


def offline_row():
    """The settings row for what this device keeps for offline reading, with "Clear Offline Copies" (machiya.js asks
    the service worker for the counts and sends it CLEAR_OFFLINE)."""
    return ('<div class="item offline-copies"><span>Offline Copies<small class="value" data-offline-count></small></span>'
            '<button type="button" class="quiet" data-clear-offline>Clear Offline Copies</button></div>')


def room_info(key):
    """(key, name, seal, what it is): a room, the house, an extra room (MACHIYA_EXTRA_ROOMS), or a guess."""
    hit = next((r for r in ROOMS + [HOUSE] if r[0] == key), None)
    if hit:
        return hit
    x = _extra(key)
    return (x.key, x.name, x.seal, x.what) if x else (key, key.title(), "", "")


def mark(room):
    """A room's mark: its own icon (the home-screen icon, drawn by machiya.css), the kanji kept as the tooltip and as a
    fallback for anything that doesn't load the stylesheet."""
    x = None if any(r[0] == room for r in ROOMS + [HOUSE]) else _extra(room)
    if x:
        return extra_mark(x)
    _, name, seal, _ = room_info(room)
    return '<span class="seal icon" data-room="%s" title="%s (%s)" aria-hidden="true">%s</span>' % (room, e(name), seal, seal)


def switcher(room, links, cls="rooms", settings=False, who=""):
    """The Rooms menu: the rooms front to back, the deployment's extra rooms (MACHIYA_EXTRA_ROOMS), then the
    neighbours; the current room is plain text. With settings, a Settings row closes the menu (phones, where the
    header's gear is hidden), and `who` (the signed-in name) a row for the account above it."""
    links = _links(links)
    rows = []
    for key, name, seal, what in ROOMS:
        if key == room:
            rows.append('<b data-room="%s">%s%s<small>here</small></b>' % (key, mark(key), e(name)))
        elif key in links:
            rows.append('<a href="%s/" data-room="%s">%s%s<small>%s</small></a>'
                        % (e(links[key]), key, mark(key), e(name), e(what)))
    for x in extra_rooms():                         # their address as given (no "/" added); "what it is" when given
        if x.key == room:
            rows.append('<b data-room="%s" data-extra-room="%s">%s%s<small>here</small></b>'
                        % (e(x.key), e(x.key), extra_mark(x), e(x.name)))
        else:
            rows.append('<a href="%s" data-room="%s" data-extra-room="%s">%s%s%s</a>'
                        % (e(x.url), e(x.key), e(x.key), extra_mark(x), e(x.name),
                           ("<small>%s</small>" % e(x.what)) if x.what else ""))
    nb = ['<a href="%s/" data-room="%s"><span class="seal icon neighbour-icon" data-room="%s" aria-hidden="true"></span>%s<small>%s</small></a>'
          % (e(links[k]), k, k, e(n), e(w)) for k, n, w in NEIGHBOURS if k in links]      # their own logos (machiya.css)
    key, name, _, what = HOUSE
    home = ""
    if room == key:
        home = '<b data-room="%s">%s%s<small>here</small></b>' % (key, mark(key), e(name))
    elif key in links:
        home = '<a href="%s/" data-room="%s">%s%s<small>%s</small></a>' % (e(links[key]), key, mark(key), e(name), e(what))
    gear = ('<hr><a href="/settings"><span class="neighbour">%s</span>Settings</a>' % GLYPH["gear"]) if settings else ""
    if settings and who:
        gear = ('<hr><a href="/settings" class="who"><span class="neighbour">%s</span>%s<small>signed in</small></a>'
                % (GLYPH["person"], e(who))) + gear[4:]
    if len(rows) <= 1 and not nb and not settings and not (home and room != key):
        return ""
    return ('<details class="%s"><summary title="Rooms" aria-label="Rooms">%s</summary><nav class="menu" aria-label="Rooms">%s%s%s%s%s</nav></details>'
            % (cls, GLYPH["rooms"], "".join(rows), "<hr>" if nb else "", "".join(nb), ("<hr>" + home) if home else "", gear))


def header(room, nav, current, links, subtitle="", tools="", settings=True, who="", search="", below="", cls=""):
    """nav = [(href, key, label)]; tools = extra HTML before the switcher; who = the signed-in name (v0.13): a person
    button before the gear, to Settings at the top (v0.42.1; it went to #account); search = search_bar(...) (v0.17):
    the pill under the top bar, and in it from 1100px (v0.30); below = the app's own HTML for a row inside the header under the search (a stats or alert row);
    cls = extra classes on the header element (a page's state)."""
    _, name, seal, _ = room_info(room)
    items = "".join(('<b class="here">%s</b>' % e(label)) if key == current else '<a href="%s">%s</a>' % (e(href), e(label))
                    for href, key, label in nav)
    gear = ('<a class="iconbtn gear" href="/settings" title="Settings" aria-label="Settings">%s</a>' % GLYPH["gear"]) if settings else ""
    if who and settings:
        gear = ('<a class="iconbtn who" href="/settings" title="Signed in as %s" aria-label="Signed in as %s">%s</a>'
                % (e(who), e(who), GLYPH["person"])) + gear
    return ('<header class="top%s"><div class="topbar"><a class="brand" href="/">%s'
            '<span class="word">%s</span></a>%s<nav class="nav">%s</nav><div class="tools">%s%s%s</div></div>%s%s</header>\n'
            % ((" " + e(cls)) if cls else "", mark(room), e(name), ('<span class="subtitle">%s</span>' % e(subtitle)) if subtitle else "",
               items, tools, switcher(room, links), gear, ('<div class="searchrow">%s</div>' % search) if search else "",
               ('<div class="below">%s</div>' % below) if below else ""))


def tabbar(tabs, current, room, links, icons=None, who="", brand=True):
    """Phones: the room's own tabs (at most four) plus a Rooms tab when there are rooms. A tab is (href, key, label), or
    the room's own HTML for a tab that isn't a link (v0.35: a <button> that opens something, or a
    <details data-menu><summary>…</summary><nav class="menu">…</nav></details> sheet), drawn like the others.
    brand (v0.35, owner 2026-10-14): the first tab is the app itself, its icon and name, to its home page; give the
    room's home as the first tab and its icon and label are replaced."""
    icons = icons or {}
    _, name, _, _ = room_info(room)
    out = []
    for i, tab in enumerate(tabs[:4]):
        if isinstance(tab, str):
            out.append(tab)
            continue
        href, key, label = tab
        icon = icons.get(key, GLYPH.get(key, ""))
        if brand and i == 0:
            icon, label = mark(room), name
        out.append('<a href="%s"%s>%s<span>%s</span></a>' % (e(href), ' class="here" aria-current="page"' if key == current else "",
                                                            icon, e(label)))
    menu = switcher(room, links, cls="rooms", settings=True, who=who)
    if menu:
        out.append(menu.replace('<summary title="Rooms" aria-label="Rooms">%s</summary>' % GLYPH["rooms"],
                                '<summary title="Rooms" aria-label="Rooms">%s<span>Rooms</span></summary>' % GLYPH["rooms"], 1))
    return '<nav class="tabbar" aria-label="Sections">%s</nav>' % "".join(out)


def footer(room, status=None, links=(), house=None):
    """status: {"text": "synced abc1234 3 min ago · 812 notes", "state": "ok|stale|down"}; links: [(href, label)].
    house: the rooms' addresses (default: MACHIYA_ROOMS); with a `machiya` one, "Part of Machiya" links there, else
    (a standalone room, the public garden's house={}, the landing page itself) to the project's site (v0.43)."""
    _, name, _, _ = room_info(room)
    parts = []
    if status:
        parts.append('<span class="status%s">%s · %s</span>' % (
            "" if status.get("state", "ok") == "ok" else " " + e(status["state"]), e(name), e(status.get("text", ""))))
    parts += ['<a href="%s">%s</a>' % (e(h), e(l)) for h, l in links]
    src = source_url()
    if src:
        parts.append('<a href="%s" rel="noopener">Source code</a>' % e(src))
    home = (house if house is not None else rooms()).get(HOUSE[0])
    if home and room != HOUSE[0]:
        parts.append('<a href="%s/" class="house">Part of Machiya</a>' % e(home))
    else:
        parts.append('<a href="%s" rel="noopener">Part of Machiya</a>' % e(SITE_URL))
    return '<footer class="foot">%s</footer>' % "".join(parts)


def prefs_meta(url):
    """<meta name="machiya-prefs" content="/api/prefs">: this page's viewer has server-side preferences there, so
    machiya.js syncs the shared settings (and the room's APP_PREFS) with it. Only a local path ("/...", not "//...");
    anything else is ""."""
    if not isinstance(url, str) or not url.startswith("/") or url[1:2] in ("/", "\\") \
            or any(c.isspace() or ord(c) < 32 for c in url):
        return ""
    return '<meta name="machiya-prefs" content="%s">\n' % e(url)


# A room's own settings that follow the person (docs/contracts/prefs.md, per-app keys), set once by the room:
# {local key: {"type": "bool" | "choice" | "text", "values": [...] (choice), "cookie": True when the server reads it
# for the first render}}. The account keeps each as "<room>.<snake_case(local key)>" (previewPane -> kura.preview_pane);
# "bool" travels as "on"/"off". machiya.js applies only values that pass (a choice in `values`, on/off for a bool).
APP_PREFS = {}


def account_key(room, local):
    """kura + previewPane -> kura.preview_pane."""
    return "%s.%s" % (room, re.sub(r"(?<!^)([A-Z])", r"_\1", local).lower())


def app_prefs_meta(room, spec=None):
    """<meta name="machiya-app-prefs" content="{json}">: the room's APP_PREFS, with each one's account key."""
    spec = APP_PREFS if spec is None else spec
    out = {}
    for local, d in (spec or {}).items():
        if not isinstance(local, str) or not local.isalnum() or not isinstance(d, dict):
            continue
        kind = d.get("type") if d.get("type") in ("bool", "choice", "text") else "text"
        item = {"key": account_key(room, local), "type": kind}
        if kind == "choice":
            item["values"] = [str(v) for v in d.get("values") or ()]
        if d.get("cookie"):
            item["cookie"] = True
        out[local] = item
    if not out:
        return ""
    return '<meta name="machiya-app-prefs" content="%s">\n' % e(json.dumps(out, separators=(",", ":"), sort_keys=True))


def page(ctx, room, title, body, tabs=(), current="", links=None, head="", stylesheets=(), scripts=(), manifest=True,
         icons=None, prefs_url="", who=""):
    """The HTML5 document. stylesheets/scripts: the app's own (machiya.css and machiya.js come first); icons: the SVG
    for each tab key (the room's own glyphs; GLYPH covers the rooms, rooms, gear). prefs_url: the room's /api/prefs
    when this request has a principal with preferences (prefs_meta); machiya.js then syncs theme and text size.
    who (v0.13): the signed-in name, for the phone's Rooms sheet (pass the same to header())."""
    links = links if links is not None else rooms()
    theme = getattr(ctx, "theme", "system")
    theme = "system" if theme == "auto" else theme
    text = getattr(ctx, "text", "standard")
    palette = getattr(ctx, "palette", palettes.DEFAULT)
    palette = palette if palette in palettes.PALETTES else palettes.DEFAULT
    _, name, _, _ = room_info(room)
    bar = {m: _colors(palette, m)["theme_color"] for m in ("dark", "light")}
    if theme == "night":
        scheme, colors = "dark", '<meta name="theme-color" content="%s">' % bar["dark"]
    elif theme == "day":
        scheme, colors = "light", '<meta name="theme-color" content="%s">' % bar["light"]
    else:
        scheme = "dark light"
        colors = ('<meta name="theme-color" content="%s" media="(prefers-color-scheme: dark)">'
                  '<meta name="theme-color" content="%s" media="(prefers-color-scheme: light)">' % (bar["dark"], bar["light"]))
    css = "".join('<link rel="stylesheet" href="%s">\n' % e(h) for h in [ui_url("machiya.css")] + list(stylesheets))
    js = "".join('<script type="module" src="%s"></script>\n' % e(h) for h in [ui_url("machiya.js")] + list(scripts))
    return (
        '<!DOCTYPE html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n<title>%s</title>\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">\n'
        '<meta name="color-scheme" content="%s">\n%s\n%s'
        '<link rel="icon" href="/static/icons/%s-small.svg" type="image/svg+xml">\n'
        '<link rel="alternate icon" href="/static/icons/%s.ico" sizes="16x16 32x32 48x48">\n'
        '<link rel="apple-touch-icon" href="/static/icons/%s-apple-180.png">\n'
        '<meta name="apple-mobile-web-app-capable" content="yes">\n<meta name="mobile-web-app-capable" content="yes">\n'
        '<meta name="apple-mobile-web-app-status-bar-style" content="%s">\n'
        '<meta name="apple-mobile-web-app-title" content="%s">\n%s%s%s%s'
        '</head>\n<body class="theme-%s%s room-%s" data-room="%s" data-text="%s"%s>\n%s\n%s\n</body>\n</html>\n'
    ) % (e(title), scheme, colors,
         '<link rel="manifest" href="/manifest.webmanifest" crossorigin="use-credentials">\n' if manifest else "",
         room, room, room, "default" if theme == "day" else "black-translucent", e(name),   # v0.33: back (owner)
         (prefs_meta(prefs_url) + app_prefs_meta(room)) if prefs_url else "", css, js, head, theme,
         "" if palette == palettes.DEFAULT else " palette-" + palette, room, room, e(text),
         (' data-cookie-domain="%s"' % e(COOKIE_DOMAIN)) if COOKIE_DOMAIN else "", body,
         tabbar(tabs, current, room, links, icons, who) if tabs else "")


# -- /settings ----------------------------------------------------------------------------------------------------

def appearance_section(ctx, synced=False):
    """Display (before v0.21; kept for one release): the theme, its appearance and the text size. New pages use
    shared_section."""
    theme = getattr(ctx, "theme", "system")
    text = getattr(ctx, "text_shared", getattr(ctx, "text", "standard"))
    palette = getattr(ctx, "palette", palettes.DEFAULT)
    return ("Display", [
        select("Theme", "palette", PALETTES, palette, cookie=True),
        select("Appearance", "theme", THEMES, theme, cookie=True),
        select("Text Size", "textSize", TEXT_SIZES, text, cookie=True),
    ], "Saved to your account, so your other devices follow." if synced else "Kept in this browser only.")


def toggle(label, key, on, cookie=False, disabled=False):
    return ('<label class="item"><span>%s</span><input type="checkbox" role="switch" class="switch" data-set="%s"%s%s%s></label>'
            % (e(label), e(key), " data-cookie" if cookie else "", " checked" if on else "", " disabled" if disabled else ""))


def select(label, key, choices, value, cookie=False):
    opts = "".join('<option value="%s"%s>%s</option>' % (e(v), " selected" if v == value else "", e(t)) for v, t in choices)
    return ('<label class="item"><span>%s</span><select data-set="%s"%s>%s</select></label>'
            % (e(label), e(key), " data-cookie" if cookie else "", opts))


def text_field(label, key, value, placeholder=""):
    return ('<label class="item"><span>%s</span><input type="text" data-set="%s" value="%s" placeholder="%s"></label>'
            % (e(label), e(key), e(value), e(placeholder)))


def row(label, value):
    return '<div class="item"><span>%s</span><span class="value">%s</span></div>' % (e(label), value)


def _links(links):
    """A room's links with the house's keys (0.41: a `hister` key, from a room that builds its own, is `nogon`)."""
    return {names.room_key(k): v for k, v in (links or {}).items()}


def _app_rows(room, links, shown):
    links, shown = _links(links), _links(shown)
    items = [toggle(name, "show_" + key, shown.get(key, True)) for key, name, _, _ in ROOMS if key != room and key in links]
    items += [toggle(x.name, "show_" + x.key, shown.get(x.key, True)) for x in extra_rooms() if x.key != room]
    items += [toggle(name, "show_" + key, shown.get(key, True)) for key, name, _ in NEIGHBOURS if key in links]
    if HOUSE[0] in links and room != HOUSE[0]:
        items.append(toggle(HOUSE[1], "show_" + HOUSE[0], shown.get(HOUSE[0], True)))
    return items


ROOMS_NOTE = "Which apps the Rooms menu shows."


def apps_section(room, links, shown):
    """Apps on its own (before v0.21; kept for one release): rooms_section is the same rows."""
    items = _app_rows(room, links, shown)
    if not items:
        return None
    return ("Apps", items, ROOMS_NOTE)


# -- the Settings order (v0.23, docs/ui.md "Settings") ------------------------------------------------------------
# Every Settings page: Appearance, the room's own sections, Rooms, This Device, Account, About. settings_page puts the
# sections in this order whatever order they are passed in; a section without a kind is the room's own.
ORDER = ("appearance", "", "rooms", "device", "account", "about")
_KIND_OF_TITLE = {"Shared": "appearance", "Display": "appearance", "Appearance": "appearance", "Apps": "rooms",
                  "Rooms": "rooms", "This Device": "device", "Account": "account", "About": "about"}


class Section(tuple):
    """A Settings section, (title, rows, footnote) or (title, rows, footnote, extra html), that knows its place in
    ORDER (`kind`). `then`: a section that goes with it in its own place (shared_section's Rooms)."""

    def __new__(cls, items, kind="", then=None):
        sec = tuple.__new__(cls, items)
        sec.kind, sec.then = kind, then
        return sec


def kind_of(sec):
    """A section's place in ORDER: its own kind, else known by its title (a room's Account), else the room's own."""
    kind = getattr(sec, "kind", None)
    return kind if kind in ORDER else _KIND_OF_TITLE.get(sec[0], "")


# Where the Appearance section's choices are kept right now (shell.shared_section's `state`, docs/contracts/prefs.md).
PREFS_STATES = ("account", "signed-out", "unavailable", "standalone", "room")
SHARED_NOTE = "Follows you on every Machiya app when signed in."
UNAVAILABLE_LINE = "Kept here until sign-in is back."


def shown_of(ctx):
    """{room: False} for the Apps switched off, from the show_* cookies shell.prefs() read."""
    extra = getattr(ctx, "extra", {}) or {}
    return {k[5:]: False for k, v in extra.items() if k.startswith("show_") and v in ("false", False)}


def state_line(state, who="", signin="", room=""):
    """The line under the Appearance section: where the choices are kept, in a few words (HTML, escaped). `who` is
    accepted for older callers; the Account section names the person."""
    if state == "account":
        return "Saved to your account."
    if state == "signed-out":
        link = (' <a href="%s">Sign In</a>' % e(signin)) if signin else ""
        return "Kept in this browser.%s" % link
    if state == "unavailable":
        return e(UNAVAILABLE_LINE)
    if state == "room":
        _, name, _, _ = room_info(room)
        return "Saved for you in %s." % e(name)
    return "Kept for every room in this browser." if COOKIE_DOMAIN else "Kept in this browser."


def device_size_rows(ctx):
    """"Use This Device's Size" (this browser's own text size, which the shared one then doesn't change here; the
    owner's one exception, 2026-10-05) and its size, shown only while it is on: under Text Size, its parent."""
    device = getattr(ctx, "text_device", "")
    current = device or getattr(ctx, "text_shared", getattr(ctx, "text", "standard"))
    opts = "".join('<option value="%s"%s>%s</option>' % (e(v), " selected" if v == current else "", e(t))
                   for v, t in TEXT_SIZES)
    return [
        '<label class="item"><span>Use This Device\'s Size</span><input type="checkbox" role="switch" class="switch" '
        'data-device-size%s></label>' % (" checked" if device else ""),
        '<label class="item device-size"%s><span>Text Size on This Device</span><select data-device-size-value>%s'
        '</select></label>' % ("" if device else " hidden", opts),
    ]


def rooms_section(ctx, room, links=None):
    """Rooms: which apps the Rooms menu shows (`show_<app>`, the account's apps_hidden). None when there are none."""
    links = links if links is not None else rooms()
    items = _app_rows(room, links, shown_of(ctx))
    return Section(("Rooms", items, ROOMS_NOTE), "rooms") if items else None


def shared_section(ctx, room, links=None, state="standalone", who="", signin="", apps=True):
    """Settings' first section (v0.23, docs/ui.md "Settings"): Theme, Appearance, Text Size and, under it, Use This
    Device's Size, the same rows in the same order in every app. The footnote, "Follows you on every Machiya app when
    signed in.", is there when an account exists; the state line says where the choices are kept now: `state` is
      account      signed in, saved to the account (nogon-login's store): "Saved to your account."
      signed-out   a sign-in exists, nobody is signed in: "Kept in this browser. Sign In" (signin= link)
      unavailable  the account can't be reached (the helper or Nogon down, the Tailscale fallback)
      standalone   no account here: "Kept for every room in this browser." (a shared cookie domain), else "Kept in
                   this browser."
      room         a room's own store (identity file): "Saved for you in <Room>."
    machiya.js keeps the line current (unavailable when the account doesn't answer). Titled "Appearance" since
    v0.23 ("Shared" in v0.21-0.22); the keys never changed. apps: the Rooms section goes with it (settings_page
    places it after the room's own sections); False leaves it to the room (rooms_section).
    -> Section (title, rows, note, extra)."""
    links = links if links is not None else rooms()
    state = state if state in PREFS_STATES else "standalone"
    theme = getattr(ctx, "theme", "system")
    text = getattr(ctx, "text_shared", getattr(ctx, "text", "standard"))
    palette = getattr(ctx, "palette", palettes.DEFAULT)
    items = [
        select("Theme", "palette", PALETTES, palette, cookie=True),
        select("Mode", "theme", THEMES, theme, cookie=True),
        select("Text Size", "textSize", TEXT_SIZES, text, cookie=True),
    ] + device_size_rows(ctx)
    note = SHARED_NOTE if state in ("account", "signed-out", "unavailable") else ""
    extra = '<p class="footnote prefs-state" data-prefs-state="%s" data-unavailable="%s">%s</p>' % (
        state, e(UNAVAILABLE_LINE), state_line(state, who, signin, room))
    return Section(("Appearance", items, note, extra), "appearance", rooms_section(ctx, room, links) if apps else None)



def device_section(ctx, rows=(), note=""):
    """Settings' This Device section: the room's device-only rows (Offline Copies, …). Nothing here leaves the
    device. None without rows (Use This Device's Size moved to Appearance in v0.23): a room with a single device row
    may put it in its own section instead, and pass nothing here."""
    items = [r for r in rows if r]
    if not items:
        return None
    text = "Only on this device."
    return Section(("This Device", items, (text + " " + note) if note else text), "device")


def about_section(room, version, status_text="", vaultkit=""):
    items = [row("Version", e(version))]
    if vaultkit:
        items.append(row("vaultkit", e(vaultkit)))
    if status_text:
        items.append(row("Vault", e(status_text)))
    src = source_url()
    if src:
        items.append(row("Source code", '<a href="%s" rel="noopener">%s</a>' % (e(src), e(src))))
        items.append(row("License", "GNU AGPL-3.0-or-later"))
    _, name, seal, _ = room_info(room)
    return Section(("About", items, "%s (%s) is part of Machiya. Install it from the browser's menu (Add to Home Screen)."
                    % (name, seal)), "about")


def settings_page(sections, room):
    """sections: [(title, [row html…], footnote or "")], or (title, rows, footnote, extra html) for a section with a
    line of its own under the footnote (appearance's state line); None entries are skipped. The sections are shown in
    ORDER (Appearance, the room's own in the order given, Rooms, This Device, Account, About), so a room may pass
    them in any order. machiya.js saves every change here; opened from a link it is the Settings sheet (v0.32), which keeps
    them on Save."""
    flat = []
    for sec in sections:
        if sec:
            flat.append(sec)
            if getattr(sec, "then", None):
                flat.append(sec.then)
    flat.sort(key=lambda sec: ORDER.index(kind_of(sec)))          # stable: a room's own keep their order
    out = ['<main class="settings" data-settings-room="%s"><h1 class="sechead" style="display:none">Settings</h1>' % e(room)]
    for sec in flat:
        title, items, note = sec[:3]
        extra = sec[3] if len(sec) > 3 else ""
        out.append('<h2 id="%s">%s</h2><div class="group">%s</div>%s%s' % (
            e(title.lower().replace(" ", "-")), e(title), "".join(items),
            ('<p class="footnote">%s</p>' % e(note)) if note else "", extra or ""))
    out.append("</main>")
    return "".join(out)


def settings_json(room):
    """The localStorage key the room's settings live under (machiya.js), e.g. kuraSettings."""
    return json.dumps(room + "Settings")
