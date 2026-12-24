"""Today, for the launcher at / (docs/services/landing.md): what the rooms say is going on, read from their own APIs.

- Working on: Konbini's WIP cards (GET /api/cards), in its own order (rank, priority), the most recently updated first
  after that; with each card's next step.
- Due soon: cards with a `due` date in the next 14 days (or overdue), not done.
- Notes changed: Kura's newest changes (GET /api/recent).
- Saved & read: Nogon's newest pages, vault notes left out, a feed reader's reads and stars marked (the Nogon probe's
  search; the owner's token when Nogon has users).
- Garden: Niwa's most recently tended published notes (GET /feed.xml), the last 30 days.

Every section is optional: an app that isn't set up leaves its section out (None). One that is set up but down, or that
refuses or fails to answer, is None too and named in "missing" (0.11.2), so the page can say why; never with the error's
own words.
Only GETs; the same timeouts and size limit as the probes. These reads are the owner's (the rooms run AUTH=nogon), so
they carry the owner's token (probes.owner_headers: only to the room's configured address, never across a redirect).
"""
import datetime
import sys
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime

import probes

WORKING, DUE, NOTES, PAGES, GARDEN = 5, 6, 5, 5, 5
DUE_DAYS, GARDEN_DAYS = 14, 30
CLOSED = ("done", "archived")


def day(value):
    try:
        return datetime.date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def konbini(base, link, today, timeout, headers):
    """(working, due, wip count) from Konbini's /api/cards."""
    d = probes.fetch_json(probes.owner_url(base, "/api/cards"), headers, timeout)
    if "cards" not in d:
        raise probes.FetchError("no cards in the answer")
    cards = [c for c in d["cards"] or [] if isinstance(c, dict) and c.get("slug")]

    def card(c, **extra):
        return dict({"title": probes.text(c.get("title"), 200) or c["slug"], "url": "%s/p/%s" % (link, probes.quote(str(c["slug"]))),
                     "next": probes.text(c.get("next"), 200), "area": probes.text(c.get("area"), 40),
                     "board": probes.text(c.get("board"), 20)}, **extra)

    wip = [c for c in cards if c.get("board") == "wip"]
    wip.sort(key=lambda c: (str(c.get("updated") or "")), reverse=True)
    wip.sort(key=lambda c: (c["rank"] if isinstance(c.get("rank"), (int, float)) else 1e9,
                            c["priority"] if isinstance(c.get("priority"), int) else 9))
    due = []
    for c in cards:
        when = day(c.get("due")) if c.get("due") else None
        if when and c.get("board") not in CLOSED and (when - today).days <= DUE_DAYS:
            due.append(card(c, due=when.isoformat(), days=(when - today).days))
    due.sort(key=lambda c: c["due"])
    return [card(c) for c in wip[:WORKING]], due[:DUE], len(wip)


def kura(base, timeout, headers):
    d = probes.fetch_json(probes.owner_url(base, "/api/recent?limit=%d" % NOTES), headers, timeout)
    if "results" not in d:
        raise probes.FetchError("no notes in the answer")
    out = []
    for n in (d["results"] or [])[:NOTES]:
        if isinstance(n, dict) and n.get("url"):
            out.append({"title": probes.text(n.get("title"), 200) or probes.text(n.get("path"), 200),
                        "url": probes.text(n.get("url"), 2000), "folder": probes.text(n.get("folder"), 120),
                        "at": probes.num(n.get("changed"))})
    return out


def niwa(base, now, timeout, headers):
    _, _, body = probes.fetch(probes.owner_url(base, "/feed.xml"), dict(headers, Accept="application/rss+xml, application/xml"), timeout)
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        raise probes.FetchError("not a feed")
    out = []
    for item in root.iter("item"):
        at = None
        try:
            at = parsedate_to_datetime(item.findtext("pubDate") or "").timestamp()
        except (TypeError, ValueError):
            pass
        if at is not None and now - at > GARDEN_DAYS * 86400:
            continue
        link = (item.findtext("link") or "").strip()
        if link.startswith(("http://", "https://")):
            out.append({"title": probes.text(item.findtext("title"), 200) or link, "url": link, "at": at,
                        "summary": probes.text(item.findtext("description"), 160)})
        if len(out) >= GARDEN:
            break
    return out


def gather(config, apps, now, today=None):
    """{"working", "due", "notes", "pages", "garden", "wip"}: each a list, or None when its app can't say; and "missing":
    {app: "down" | "starting" | "silent"} for the apps that are set up and didn't give theirs ("silent": it answers, but
    refused this or failed at it)."""
    today = today or datetime.datetime.fromtimestamp(now, config.tz or datetime.timezone.utc).date()   # LANDING_TZ's day
    out = {"working": None, "due": None, "notes": None, "pages": None, "garden": None, "wip": None}
    missing = out["missing"] = {}

    def ask(key, read):
        """read(address, headers), or None with the reason in `missing`. Whatever an app sends, the others' lists stand."""
        state, t = (apps.get(key) or {}).get("state", "absent"), config.targets.get(key, "").rstrip("/")
        if not t or state == "absent":
            return None
        if state == "down":
            missing[key] = "down"
            return None
        try:
            return read(t, probes.owner_headers(key, t, config.token, config.nogon_token))
        except probes.FetchError:
            pass
        except Exception as e:                               # an answer of another shape
            sys.stderr.write("machiya-landing: today: %s: %s\n" % (key, type(e).__name__))
        missing[key] = "starting" if state == "starting" else "silent"
        return None

    out["working"], out["due"], out["wip"] = ask("konbini", lambda t, headers: konbini(
        t, (config.links.get("konbini") or t).rstrip("/"), today, config.timeout, headers)) or (None, None, None)
    out["notes"] = ask("kura", lambda t, headers: kura(t, config.timeout, headers))
    out["garden"] = ask("niwa", lambda t, headers: niwa(t, now, config.timeout, headers)) or None
    h = apps.get("nogon") or {}
    if h.get("state") == "down":
        missing["nogon"] = "down"
    elif h.get("state", "absent") != "absent":
        data = h.get("data") or {}
        out["pages"] = (data.get("pages") or [])[:PAGES] or None
        if not data.get("pages_read"):
            missing["nogon"] = "silent"
    return out
