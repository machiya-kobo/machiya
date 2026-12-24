"""How old the last check is, said honestly (0.11.1): no "All up" and no "checked just now" once the checks have stopped,
whether it is the server that stopped checking the apps or the page that can't reach the server. The browser half needs
Playwright for Python; it is skipped without it."""
import datetime, os, sys, threading, time, unittest
from http.server import ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "..")]
import landing    # noqa: E402
import render     # noqa: E402
from test_landing import KONBINI, KURA, NOGON, Stack    # noqa: E402

UTC = datetime.timezone.utc
AT = datetime.datetime(2026, 9, 25, 14, 34, 10, tzinfo=UTC).timestamp()


class Clocked(Stack):
    def setUp(self):
        super().setUp()
        self.clock = [AT]
        at = lambda: self.clock[0] - 10                    # the vault's sync keeps running, so everything stays up
        self.fakes["kura"].routes["/api/status"] = lambda: dict(KURA, synced_at=at(), push=dict(KURA["push"], at=at()))
        self.fakes["konbini"].routes["/api/health"] = lambda: dict(
            KONBINI, livesync={"status": dict(KONBINI["livesync"]["status"], last_cycle_ts=at())})
        self.fakes["nogon"].routes["/search"] = lambda: dict(NOGON["/search"], documents=[
            {"url": "https://example.com/", "added": at(), "updated": at()}])
        self.landing_ = landing.Landing(landing.Config(self.env(LANDING_SEARCH_URL="https://search.example.ts.net/")),
                                        now=lambda: self.clock[0])
        self.landing_.poll()

    def pages(self):
        l, c = self.landing_, self.landing_.config
        snap, now = l.current(), self.clock[0]
        return (render.home_html(snap, c.links, c.targets, c.search, now, UTC) + render.footer(snap, now, UTC),
                render.main_html(snap, l.history, l.logs, c.links, c.targets, now, UTC) + render.footer(snap, now, UTC))


class ServerStopped(Clocked):
    """The page loads, but the server's own round of checks hasn't finished for a while."""

    def test_fresh(self):
        home, status = self.pages()
        self.assertIn(">All up</a>", home)
        self.assertIn("Everything is up", status)
        for html in (home, status):
            self.assertIn("checked just now · ", html)
            self.assertNotIn("ast check", html)
        self.clock[0] += 299                               # a slow round isn't a stopped one
        self.assertIn(">All up</a>", self.pages()[0])

    def test_stopped(self):
        self.clock[0] += 3 * 3600
        home, status = self.pages()
        for html in (home, status):
            self.assertNotIn("All up", html)
            self.assertNotIn("Everything is up", html)
            self.assertNotIn("just now", html.split("<footer")[1])
            self.assertIn('<span class="status stale">Machiya · last checked 3 h ago, at 14:34 · ', html)
        self.assertRegex(home, r'<a class="pill" href="/status" data-state="behind"[^>]*><i [^>]*data-state="behind"[^>]*></i>Last check 14:34</a>')
        self.assertRegex(status, r'<section class="overview" data-state="behind"><p class="overall"><i [^>]*data-state="behind"[^>]*></i>'
                                 r"Not checked since 14:34</p>")

    def test_another_day_says_which(self):
        self.clock[0] += 20 * 3600
        self.assertIn("Last check Sep 25, 14:34</a>", self.pages()[0])

    def test_a_slower_round_is_allowed_for(self):
        self.landing_.config.poll = 600
        self.landing_.poll()
        self.clock[0] += 1700
        self.assertIn(">All up</a>", self.pages()[0])
        self.clock[0] += 200
        self.assertNotIn("All up", self.pages()[0])

    def test_trouble_still_shows_as_trouble_when_fresh(self):
        self.fakes["smallweb"].routes["/api/status"] = (500, b"", "text/plain")
        self.landing_.poll()
        self.assertIn(">1 needs a look</a>", self.pages()[0])
        self.clock[0] += 3600
        self.assertIn(">Last check 14:34</a>", self.pages()[0])


try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None


@unittest.skipUnless(sync_playwright, "no Playwright for Python")
class Browser(Clocked):
    engine = "chromium"

    def setUp(self):
        super().setUp()
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), landing.make_handler(self.landing_))
        threading.Thread(target=self.srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        self.base = "http://127.0.0.1:%d" % self.srv.server_address[1]
        pw = sync_playwright().start()
        self.addCleanup(pw.stop)
        try:
            self.browser = getattr(pw, self.engine).launch()
        except Exception as e:
            self.skipTest(str(e).splitlines()[0][:120])
        self.addCleanup(self.browser.close)

    def open(self, path="/", skew=0):
        ctx = self.browser.new_context(viewport={"width": 393, "height": 852}, timezone_id="UTC")
        self.page = ctx.new_page()
        self.page.set_default_timeout(8000)
        self.page.clock.install(time=self.clock[0] + skew)
        self.page.goto(self.base + path)

    def later(self, seconds, poll=True):
        """Both clocks move on, a minute at a time as the page lives it; the server checks its apps too unless told not to."""
        for _ in range(max(1, round(seconds / 60))):
            self.clock[0] += 60
            if poll:
                self.landing_.poll()
            self.page.clock.run_for(60_000)
            time.sleep(0.12)

    def said(self):
        return (self.page.locator(".pill").inner_text(), self.page.locator("footer .status").inner_text())

    def wait(self, want):
        end = time.monotonic() + 6
        while want not in " | ".join(self.said()):
            self.assertLess(time.monotonic(), end, (want, self.said()))
            time.sleep(0.05)

    def gone(self):
        self.page.context.route("**/*", lambda r: r.abort())


class InTheBrowser(Browser):
    def test_the_server_is_gone_and_comes_back(self):
        self.open()
        self.assertEqual(self.said()[0], "All up")
        self.later(120)
        self.wait("All up")
        self.gone()
        self.later(60, poll=False)
        self.wait("Last check 14:36")                       # at the first failure: the last good check's own time
        self.assertIn("last checked", self.said()[1])
        self.assertEqual(self.page.locator(".pill").get_attribute("data-state"), "behind")
        self.assertIn("reach", self.page.locator(".pill").get_attribute("title"))
        self.later(1200, poll=False)
        self.assertIn("last checked 21 min ago, at 14:36", self.said()[1])
        self.assertNotIn("just now", self.said()[1])
        self.page.context.unroute("**/*")
        self.landing_.poll()
        self.later(60)
        self.wait("All up")
        self.assertIn("checked just now", self.said()[1])
        self.assertIsNone(self.page.evaluate("document.body.dataset.offline ?? null"))

    def test_a_request_that_never_ends(self):
        self.open()
        self.page.context.route("**/*", lambda r: None)
        self.later(420, poll=False)
        self.wait("Last check 14:34")

    def test_another_page_instead_of_ours_is_no_check(self):
        self.open()
        self.page.context.route("**/*", lambda r: r.fulfill(status=200, content_type="text/html", body="<h1>Welcome to the hotel</h1>"))
        self.later(60, poll=False)
        self.wait("Last check 14:34")

    def test_the_servers_checks_stop_while_the_page_is_open(self):
        self.open()
        self.later(420, poll=False)
        self.wait("Last check 14:34")

    def test_waking_up_after_hours_says_so_at_once(self):
        self.open()
        self.gone()
        self.clock[0] += 3 * 3600
        self.page.clock.set_system_time(self.clock[0])
        self.page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        self.assertEqual(self.said()[0], "Last check 14:34")
        self.assertIn("last checked 3 h ago, at 14:34", self.said()[1])

    def test_a_half_typed_search_is_kept_and_the_pill_stays_true(self):
        self.open()
        self.page.fill("form.launch input[type=search]", "lant")
        self.later(420)
        self.assertEqual(self.said()[0], "All up")
        self.assertIn("checked just now", self.said()[1])
        self.assertEqual(self.page.input_value("form.launch input[type=search]"), "lant")
        self.gone()
        self.later(60, poll=False)
        self.wait("Last check")
        self.assertEqual(self.page.input_value("form.launch input[type=search]"), "lant")

    def test_a_device_with_a_wrong_clock(self):
        self.open(skew=3600)
        self.later(60)
        self.wait("All up")
        self.assertIn("checked just now", self.said()[1])

    def test_the_status_page(self):
        self.open("/status")
        self.gone()
        self.later(600, poll=False)
        self.assertEqual(self.page.locator(".overview .overall").inner_text(), "Not checked since 14:34")
        self.assertIn("10 min ago", self.page.locator(".overview .checked").inner_text())
        self.assertIn("last checked 10 min ago, at 14:34", self.page.locator("footer .status").inner_text())


class AroundSleep(Browser):
    """0.11.2: what a request or an answer that spans the device's sleep may say, and a device clock that is far off."""

    def held(self, only=1):
        """Keep the page's next request(s) waiting; the list fills as they arrive."""
        held = []

        def route(r):
            if len(held) < only:
                held.append(r)
            else:
                r.continue_()
        self.page.context.route("**/*", route)
        return held

    def until(self, true):
        end = time.monotonic() + 6
        while not true():
            self.assertLess(time.monotonic(), end, self.said())
            self.page.wait_for_timeout(30)

    def sleep(self, hours):
        """The device sleeps: its clock jumps, no timer runs. The server goes on checking."""
        self.clock[0] += hours * 3600
        self.landing_.poll()
        self.page.clock.set_system_time(self.clock[0])

    def test_an_old_request_that_fails_late_changes_nothing(self):
        """0.11.2: one still open when the device sleeps, failing after a newer one worked."""
        self.open()
        held = self.held()
        self.later(60)
        self.until(lambda: held)
        self.sleep(3)
        self.page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        self.wait("All up")
        self.wait("checked just now")
        held[0].abort()
        self.page.wait_for_timeout(300)
        self.assertEqual(self.said()[0], "All up")
        self.assertIsNone(self.page.evaluate("document.body.dataset.offline ?? null"))

    def test_an_old_answer_that_comes_late_changes_nothing(self):
        """0.11.2: the older request's page must not replace the newer one's."""
        self.open()
        held = self.held()
        self.later(60)
        self.until(lambda: held)
        old = held[0].fetch()
        self.sleep(3)
        self.page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        self.wait("checked just now")
        now = self.page.evaluate("document.querySelector('main').dataset.now")
        held[0].fulfill(response=old)
        self.page.wait_for_timeout(300)
        self.assertEqual(self.page.evaluate("document.querySelector('main').dataset.now"), now)
        self.assertEqual(self.said()[0], "All up")

    def test_an_answer_read_after_the_sleep_is_as_old_as_it_is(self):
        """0.11.2: received before the device slept, read after it: hours old, not "just now"."""
        self.open()
        self.later(60)
        self.wait("All up")
        self.page.evaluate("""() => { const text = Response.prototype.text; window.reading = 0;
            Response.prototype.text = async function () { const t = await text.call(this); window.reading++;
              await new Promise((go) => { window.wake = go; }); return t; }; }""")
        self.later(60)
        self.until(lambda: self.page.evaluate("window.reading"))
        self.clock[0] += 3 * 3600 + 300
        self.page.clock.set_system_time(self.clock[0])
        self.page.evaluate("window.wake()")
        self.page.wait_for_timeout(300)
        self.assertEqual(self.said()[0], "Last check 14:36")
        self.assertIn("last checked 3 h ago, at 14:36", self.said()[1])

    def test_a_device_clock_far_behind_never_says_a_moment_ago(self):
        """0.11.2: the server's checks have stopped, and the device's clock is hours behind: the first minute, before the
        answer is in, doesn't turn the page's own true words into "checked just now"."""
        self.clock[0] += 3 * 3600
        self.open(skew=-5 * 3600)
        self.assertIn("last checked 3 h ago", self.said()[1])
        held = self.held()
        self.later(60, poll=False)
        self.until(lambda: held)
        self.assertIn("last checked 3 h ago", self.said()[1])
        self.assertIn("Last check", self.said()[0])


class InWebKit(InTheBrowser):
    engine = "webkit"


class AroundSleepWebKit(AroundSleep):
    engine = "webkit"


if __name__ == "__main__":
    unittest.main()
