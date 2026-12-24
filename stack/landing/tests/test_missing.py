"""An app that is set up but can't say what's going on keeps its place on Home and says why (0.11.2), and the status page
links only what a person can open. Read from the served pages; the browser half needs Playwright for Python."""
import os, sys, threading, unittest
from http.server import ThreadingHTTPServer
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "..")]
import json       # noqa: E402
import re         # noqa: E402
import urllib.request    # noqa: E402
import landing    # noqa: E402
import probes     # noqa: E402
from test_landing import CARDS, FEED, KURA, NOW, PAGES, RECENT, Stack    # noqa: E402

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

REFUSED = (403, "token mht_secret refused at http://192.0.2.7:8080", "text/plain")
LISTS = {"konbini": "/api/cards", "kura": "/api/recent", "niwa": "/feed.xml"}
SHARED = {"konbini": "Konbini is up but didn't share its cards.", "kura": "Kura is up but didn't share its notes.",
          "niwa": "Niwa is up but didn't share the garden.", "nogon": "Nogon is up but didn't share its pages."}
DOWN = {"konbini": "Konbini is down, so no cards or due dates.", "kura": "Kura is down, so no notes.",
        "niwa": "Niwa is down, so no garden.", "nogon": "Nogon is down, so no pages."}


class Served(Stack):
    def setUp(self):
        super().setUp()
        self.fakes["konbini"].routes["/api/cards"] = CARDS
        self.fakes["kura"].routes["/api/recent"] = RECENT
        self.fakes["niwa"].routes["/feed.xml"] = FEED
        nogon = self.fakes["nogon"]
        nogon.routes["/search"] = lambda: {"total": 0, "documents": []} if "code_kind" in nogon.seen[-1]["query"] else PAGES
        self.clock = [NOW]

    def serve(self, **env):
        self.landing_ = landing.Landing(landing.Config(self.env(LANDING_TIMEOUT="0.5", **env)), now=lambda: self.clock[0])
        self.landing_.poll()
        srv = ThreadingHTTPServer(("127.0.0.1", 0), landing.make_handler(self.landing_))
        threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        self.base = "http://127.0.0.1:%d" % srv.server_address[1]

    def get(self, path="/"):
        with urllib.request.urlopen(self.base + path, timeout=10) as r:
            return r.read().decode().replace("&#x27;", "'").replace("&#39;", "'")

    def refuse(self, *keys):
        for key in keys:
            self.fakes[key].routes[LISTS[key]] = REFUSED

    def stop(self, key):
        """Down: nothing it serves works (its port stays, so tearDown can close it)."""
        self.fakes[key].routes.clear()

    def pill(self, html):
        m = re.search(r'<a class="pill"[^>]*data-state="(\w+)"[^>]*title="([^"]*)"[^>]*>.*?</i>([^<]*)</a>', html)
        return m.group(1), m.group(3), m.group(2)

    def section(self, html, title):
        m = re.search(r'<section class="card tsec"><h2 class="sechead">%s<.*?</section>' % re.escape(title), html)
        return m.group(0) if m else ""


class Home(Served):
    def test_all_well_is_as_quiet_as_before(self):
        self.serve()
        html = self.get()
        self.assertEqual(self.pill(html)[:2], ("up", "All up"))
        self.assertNotIn("didn't share", html)
        self.assertNotIn("is down", html)

    def test_up_but_refusing(self):
        self.refuse("konbini", "kura", "niwa")
        self.serve()
        html = self.get()
        self.assertEqual(self.pill(html)[:2], ("behind", "3 not answering"))
        for title, key in (("Working On", "konbini"), ("Notes Changed", "kura"), ("Garden", "niwa")):
            self.assertIn('<p class="none">%s</p>' % SHARED[key], self.section(html, title), key)
        self.assertEqual(self.section(html, "Due Soon"), "")          # said once, not twice
        self.assertIn("A Read Story", self.section(html, "Saved &amp; Read"))
        self.assertIn('data-app="konbini" data-state="up"', html)
        status = self.get("/status")
        self.assertNotIn("Everything is up</p>", status)              # the pill leads here: it says the same
        self.assertIn("3 didn't share their lists: Konbini, Niwa, Kura</p>", status)

    def test_one_refusing(self):
        self.refuse("kura")
        self.serve()
        self.assertEqual(self.pill(self.get())[:2], ("behind", "1 not answering"))
        self.assertIn("1 didn't share its list: Kura</p>", self.get("/status"))

    def test_every_way_to_fail_to_answer(self):
        page = (200, "<!doctype html><title>Sign in</title>", "text/html")
        for key, route in LISTS.items():
            for bad in ((500, "Traceback in app.py", "text/plain"), page, (302, "", "text/plain"), {"error": "token mht_x"}):
                with self.subTest(key=key, answer=bad):
                    good = self.fakes[key].routes[route]
                    self.fakes[key].routes[route] = bad
                    self.serve()
                    html = self.get()
                    self.assertIn(SHARED[key], html)
                    self.assertEqual(self.pill(html)[:2], ("behind", "1 not answering"))
                    for other in set(LISTS) - {key}:                  # the others' lists are still there
                        self.assertNotIn(SHARED[other], html)
                    self.fakes[key].routes[route] = good

    def test_an_answer_of_another_shape(self):
        self.fakes["kura"].routes["/api/recent"] = {"results": 7}
        self.fakes["konbini"].routes["/api/cards"] = {"cards": 7}      # Konbini's own check reads this one: an error, in red
        self.serve()
        html = self.get()
        self.assertIn(SHARED["kura"], html)
        self.assertIn("Konbini didn't share its cards.", html)
        self.assertEqual(self.pill(html)[:2], ("error", "1 needs a look"))
        self.assertIn("Culture", self.section(html, "Garden"))         # the others' lists stand

    def test_nogon_up_without_its_pages(self):
        self.fakes["nogon"].routes["/api/stats"] = REFUSED
        self.serve()
        html = self.get()
        self.assertIn(SHARED["nogon"], self.section(html, "Saved &amp; Read"))
        self.assertEqual(self.pill(html)[:2], ("behind", "1 not answering"))

    def test_down(self):
        for key in DOWN:
            self.stop(key)
        self.serve()
        html = self.get()
        self.assertEqual(self.pill(html)[:2], ("error", "4 need a look"))
        for title, key in (("Working On", "konbini"), ("Notes Changed", "kura"), ("Garden", "niwa"), ("Saved &amp; Read", "nogon")):
            self.assertIn('<p class="none">%s</p>' % DOWN[key], self.section(html, title), key)
            self.assertRegex(html, r'data-app="%s" data-state="down".*?<span class="mcount"><i class="dot" data-state="down" '
                                   r'aria-hidden="true"></i>Down</span></a>' % key)
        self.assertEqual(self.section(html, "Due Soon"), "")
        self.assertNotIn("not answering", html)

    def test_an_extra_room_that_is_down_says_so(self):
        with mock.patch.dict(os.environ, {"MACHIYA_EXTRA_ROOMS": "desk|Desk|机|https://desk.example.ts.net||agents"}), \
                mock.patch.object(probes, "extra_status", lambda *a: probes.result("down", error="HTTP 401")):
            self.serve(LANDING_EXTRA_STATUS="desk=http://desk:8095/api/status")
            self.assertIn('<i class="dot" data-state="down" aria-hidden="true"></i>Down</span>', self.get())

    def test_down_and_refusing_together(self):
        """Red is for what is down; the pill's title and the status page name the rest."""
        self.stop("niwa")
        self.refuse("kura")
        self.serve()
        html = self.get()
        state, word, title = self.pill(html)
        self.assertEqual((state, word), ("error", "1 needs a look"))
        self.assertIn("Kura", title)
        self.assertIn(DOWN["niwa"], html)
        self.assertIn(SHARED["kura"], html)

    def test_an_app_that_is_starting(self):
        self.fakes["kura"].routes["/api/status"] = dict(KURA, ready=False)
        self.refuse("kura")
        self.serve()
        html = self.get()
        self.assertIn("Kura is starting, so no notes yet.", self.section(html, "Notes Changed"))
        self.assertEqual(self.pill(html)[:2], ("behind", "1 behind"))

    def test_a_stale_check_wins_over_everything(self):
        self.stop("niwa")
        self.refuse("konbini", "kura")
        self.serve()
        self.clock[0] += 3600
        self.assertEqual(self.pill(self.get())[:2], ("behind", "Last check 00:00"))

    def test_an_app_that_is_not_set_up_is_left_out(self):
        self.refuse("konbini")
        self.serve(MACHIYA_ROOMS="konbini=%s" % self.fakes["konbini"].url)
        html = self.get()
        self.assertIn(SHARED["konbini"], html)
        for word in ("Kura", "Niwa", "Nogon", "Notes Changed", "Garden", "Saved &amp; Read"):
            self.assertNotIn(word, html.split("<main")[1].split("</main>")[0])

    def test_nothing_to_show_stays_quiet(self):
        self.fakes["konbini"].routes["/api/cards"] = {"cards": []}
        self.fakes["kura"].routes["/api/recent"] = {"total": 0, "results": []}
        self.fakes["niwa"].routes["/feed.xml"] = (200, "<rss><channel></channel></rss>", "application/rss+xml")
        self.fakes["nogon"].routes["/search"] = {"total": 0, "documents": []}
        self.serve()
        html = self.get()
        self.assertEqual(self.pill(html)[:2], ("up", "All up"))
        for word in ("Nothing in progress.", "Nothing due in the next two weeks.", "No notes yet."):
            self.assertIn(word, html)
        self.assertEqual((self.section(html, "Garden"), self.section(html, "Saved &amp; Read")), ("", ""))

    def test_never_an_errors_own_words(self):
        self.refuse("konbini", "kura", "niwa")
        self.serve()
        for path in ("/", "/status", "/api/today", "/api/status"):
            for word in ("mht_secret", "192.0.2.7", "HTTP 403"):
                self.assertNotIn(word, self.get(path), path)
        self.assertEqual(json.loads(self.get("/api/today"))["missing"], {"konbini": "silent", "kura": "silent", "niwa": "silent"})


class StatusLinks(Served):
    """land-6: a name on the status page is a link only when it opens a page."""

    def row(self, html, key):
        return re.search(r'<li class="app" data-app="%s".*?</li>' % key, html).group(0)

    def test_services(self):
        files = {}
        for name in ("feeds", "code", "mirror"):
            files[name] = os.path.join(self.tmp, name + ".json")
            with open(files[name], "w") as f:
                json.dump({"version": "0.1.0", "ok": True, "last_success": NOW - 60, "synced_at": NOW - 60}, f)
        self.serve(LANDING_FEED_STATUS=files["feeds"], LANDING_CODE_STATUS=files["code"], LANDING_MIRROR_STATUS=files["mirror"])
        html = self.get("/status")
        for key in ("feed-import", "code-import", "vault-mirror", "machiya-mcp"):
            self.assertIn('data-state="up"', self.row(html, key))
            self.assertNotIn("<a ", self.row(html, key), key)
        self.assertIn('<a href="%s/">smallweb</a>' % self.fakes["smallweb"].url, self.row(html, "smallweb"))
        self.assertNotIn(self.tmp, html)

    def test_an_address_only_the_server_can_open_is_never_a_link(self):
        inside = {k: self.fakes[k].url.replace("127.0.0.1", "localhost") for k in ("nogon", "searxng", "smallweb", "kura")}
        rooms = "konbini=%s,nogon=https://nogon.example.ts.net" % self.fakes["konbini"].url
        self.serve(MACHIYA_ROOMS=rooms, LANDING_APPS="smallweb=https://smallweb.example.ts.net",
                   LANDING_PROBES=",".join("%s=%s" % x for x in inside.items()))
        html = self.get("/status")
        for key, url in inside.items():
            self.assertNotIn(url, html, key)
        self.assertIn('<a href="https://nogon.example.ts.net">Nogon</a>', self.row(html, "nogon"))
        self.assertNotIn("<a ", self.row(html, "searxng"))
        self.assertIn('<a href="https://smallweb.example.ts.net/">smallweb</a>', self.row(html, "smallweb"))
        self.assertIn('<div class="tile" data-app="kura" data-state="up">', html)

    def test_a_container_name_in_landing_apps(self):
        with mock.patch.object(probes, "smallweb", lambda *a: probes.result("up", "0.2.0")), \
                mock.patch.dict(probes.READERS, {"smallweb": lambda *a: probes.result("up", "0.2.0")}):
            self.serve(LANDING_APPS="smallweb=http://smallweb:8080")
            self.assertNotIn("<a ", self.row(self.get("/status"), "smallweb"))


@unittest.skipUnless(sync_playwright, "no Playwright for Python")
class Heard(Served):
    """What a screen reader gets, and that the lines fit a phone."""
    engine = "chromium"

    def test_a_tile_that_is_down_and_the_lines(self):
        self.stop("niwa")
        self.stop("konbini")
        self.refuse("kura")
        self.serve()
        pw = sync_playwright().start()
        self.addCleanup(pw.stop)
        try:
            browser = getattr(pw, self.engine).launch()
        except Exception as e:
            self.skipTest(str(e).splitlines()[0][:120])
        self.addCleanup(browser.close)
        page = browser.new_page(viewport={"width": 320, "height": 700})
        page.set_default_timeout(8000)
        page.goto(self.base + "/")
        nav = page.get_by_role("navigation", name="Rooms").last
        for name in ("Niwa Down", "Konbini Down"):
            self.assertEqual(nav.get_by_role("link", name=name, exact=True).count(), 1, nav.aria_snapshot())
        self.assertEqual(nav.get_by_role("link", name=re.compile("Kura.*Down")).count(), 0)
        for line in (DOWN["konbini"], DOWN["niwa"], SHARED["kura"]):
            self.assertTrue(page.get_by_text(line, exact=True).is_visible(), line)
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), 320)


class HeardWebKit(Heard):
    engine = "webkit"


if __name__ == "__main__":
    unittest.main()
