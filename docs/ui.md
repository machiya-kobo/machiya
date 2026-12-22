# Shared UI (`ui/` + `vaultkit.shell`)

This is how the web rooms (Kura, Niwa, Konbini) put the [design language](design.md) into practice. It's vendored with vaultkit: `./vendor.sh <service>/app <tag>` copies `vaultkit/*.py` and `ui/machiya.css`, `ui/machiya.js` into `app/vaultkit/` (the ui files land in `app/vaultkit/ui/`). The build's `python3 -m vaultkit.verify` covers them, so never edit them in place.

## Wiring an app

1. **Serve the two files**: `/static/machiya.css` → `app/vaultkit/ui/machiya.css`, `/static/machiya.js` → `app/vaultkit/ui/machiya.js` (ignore the query). `shell.page` links them as `?v=<content hash>`, so they may be cached as immutable; put `shell.UI_VERSION` into your service worker's cache name.
2. **Rooms**: set `MACHIYA_ROOMS` in the stack's compose (deployment config, not app code), for example:
   `MACHIYA_ROOMS=shiori=https://shiori.example.ts.net,konbini=https://konbini.example.ts.net,niwa=https://niwa.example.ts.net,kura=https://kura.example.ts.net,nogon=https://nogon.example.ts.net,searxng=https://searxng.example.ts.net`
   `shell.rooms()` reads it. Unset, there's no switcher (standalone). The old key `hister=` is still read as `nogon=` ([the rename](contracts/nogon.md#names-hister-is-now-nogon); the house's id is `nogon` since vaultkit 0.41). Your own `*_NIWA_URL` / `*_KONBINI_URL` settings can stay for in-page links.
   Add `machiya=https://machiya.example.ts.net` when the stack runs the [landing page](services/landing.md) (v0.18): every Rooms menu then ends with a **Machiya · home** row before Settings (v0.19.1; "status" in v0.18–0.19.0), the footer's "Part of Machiya" links there, and Apps gets a Machiya switch. Without the key there's no row or switch, and "Part of Machiya" links to the project's site, `https://machiya-kobo.github.io/` (v0.43; a plain label before).
   A deployment's own rooms, outside Machiya, go in `MACHIYA_EXTRA_ROOMS` ([Extra rooms](#extra-rooms-machiya_extra_rooms)).
3. **Pages**: build every page with `shell.page(ctx, room, title, body, tabs, current, stylesheets=["/static/<app>.css?v=…"], scripts=["/static/<app>.js?v=…"], icons={…})`, with `shell.header(room, nav, current, links, subtitle, tools)` at the top of `body` and `shell.footer(room, status, links)` at the end. The footer sits at the bottom of the window when the page is shorter than it, and right after the content otherwise (`ui/machiya.js` adds the free height above it; v0.31.3).
   - `ctx = shell.prefs(self.headers.get("Cookie"))` gives `.theme` (the appearance: system/night/day; `auto` is read as system), `.palette` (the theme, v0.15: a `vaultkit.palettes` key, `tokyo-night` when unset or unknown) and `.text` (text size).
   - `room` is `kura`, `niwa` or `konbini`: it sets the seal, the wordmark and `--room`.
   - Nav labels are Title Case. Up to four phone tabs, plus the automatic Rooms tab, whose menu ends in Settings.
   - **Icons** (v0.26.1): serve `/static/icons/<room>.svg` (the drawing), `<room>-small.svg` (the same drawing with the detail that doesn't read at 16 px dropped, for the browser tab), `<room>.ico` (16, 32 and 48 px, from the small variant) and `<room>-apple-180.png`. `shell.page` links the small SVG and the .ico as the tab icon. The manifest's 192, 512 and maskable icons come from the full drawing. All of them are the room's own icon ([style-guide.md](style-guide.md#icons-and-favicons)).
4. **Theme**: keep `/theme?set=` working as a no-JavaScript fallback (set the `theme` cookie, accept `system` and `auto`), but link the header to `/settings`, not the old night/day/auto links.
5. **`/settings`** (v0.21: the same order in every app, [Settings](#settings-appearance-per-app-this-device) below):
   `shell.settings_page([shell.shared_section(ctx, room, links, state, who, signin), <your section>, shell.device_section(ctx, [shell.offline_row(), …]), <account>, shell.about_section(room, VERSION, status_text, vaultkit)], room)`.
   `settings_page` puts the sections in the house order (below) whatever order they come in, so this call needs no change.
   - Build your section with `shell.toggle`, `shell.select` and `shell.text_field` rows, plus a footnote written in Shiori's style: name each setting and say what on and off do, and end it "Follows you to your other devices when signed in." for settings in `APP_PREFS`.
   - `state` says where the Shared choices are kept: in nogon mode `NOGON.prefs_state(result)` (`account`, or `unavailable` in the fallback); a room's own store (identity file) `room`; no store `standalone`.
   - Each room's settings are kept in localStorage under `<room>Settings`, plus a cookie for anything marked `cookie=True` that the server needs for the first render. The ones that follow the person are declared once in `shell.APP_PREFS`.
   - React to live changes by listening for `machiya:setting` events (also fired when a value arrives from the account).
   - `shell.appearance_section` and `shell.apps_section` (Display and Apps, before v0.21) stay for one release.
6. **CSS**: load machiya.css first, then your own. Delete your copies of the tokens, base, header, tab bar, chips, settings and footer rules, and keep only the room's own layout (Kura's three columns, Niwa's garden, Konbini's lanes). Use the tokens (`--room`, `--house`, `--fs-*`, `--sp-*`, `--r-*`) and the `.is-note` / `.is-card` / `.is-garden` classes with `.thing`, so things wear their room's colour.
7. **Verify**: take screenshots before and after (desktop and phone, both themes). Check no page is wider than the viewport at 390px, and that there are no console errors.

## The Settings sheet (v0.32)

The owner's convention (2026-10-14, from annai, relayed by ops): every app's Settings is one iOS-style sheet. In the rooms the gear, the Rooms menu's Settings row, the person button (`/settings`, its top since v0.42.1, owner 2026-11-28) and any other link to `/settings` open it over the page; machiya.js fetches `/settings` and shows its `<main>` in a `<dialog class="msheet">`, so a room changes nothing (its ids are prefixed `msheet-` there, since Konbini's board and Settings' Board heading share one).

- **Header:** a round grey ✕ (Cancel) at the left, the title in the middle, a round ✓ (Save) filled with the room's colour at the right; 44px circles, `aria-label`/`title` "Cancel" and "Save". There is no ✕-only close.
- **Changes preview, Save keeps them.** Theme, mode, text size, the Apps switches and a room's own settings (through `machiya:setting`) show at once, but nothing is written until Save: then the cookies, localStorage and the account change exactly as a change on the page would. Cancel, Esc, a tap on the backdrop, or anything else that closes it (a link in it, the page going away) puts the page back as it was. When Save keeps a setting only the server draws (a room's own, such as a Konbini board option or Kura's vault name) the page reloads.
- **Phones:** the sheet is the whole screen (safe areas padded inside it); its backdrop is never blurred; while any dialog is open, `<html class="dialog-open">` hides the header and the tab bar and stops the page scrolling. On opening, the title has the focus, not Cancel (a ring on Cancel looked like a pressed button).
- **Layout:** the sheet's body is one `minmax(0, 1fr)` column with rows as tall as their content, so a long option can't widen the sheet and a short window scrolls rather than squeezing a group.
- An app that draws its pages in the browser (genkan) can give its Settings itself (v0.32.1): `window.machiyaSettingsHTML(url)` returns the `<main class="settings">`, as an element or its HTML (or a promise of either); machiya.js uses it instead of fetching `/settings`, and falls back to the fetch when it returns nothing.
- `/settings` stays a page: without JavaScript, or opened directly (a bookmark, a reload). There it keeps each change at once, as before, with no Cancel or Save. Offline, or when `/settings` can't be fetched, the link is followed.

**One search field and one tab bar (v0.35.0, owner 2026-10-14)**, for a unified look across Kura, Niwa, Konbini, genkan and annai (Shiori is not part of it):

- **The search field is annai's** at every width: 44px tall, 16px text, on `--card` (a raised surface a little lighter than the page) with `--line2` and `--shadow-1`. The text and placeholder use `--menu-fg` and `--menu-muted`, the colours the palettes test on a card. v0.31.4's field was 38px on `--dark`.
- **The tab bar wears the header's frost** (v0.35.2, owner): `--bg` at 70%, `saturate(180%) blur(20px)`, as the installed app's header.
- **The first tab is the app.** `tabbar()` (and so `page(tabs=…)`) draws the first tab with the room's icon and name, linking to the room's home page. The room passes its home tab first, and its icon and label are replaced (`brand=False` keeps them). It replaces each app's old home tab (Kura's Home, Niwa's Garden, Konbini's Board). Each app's artwork is the same size there (v0.35.2): the rooms' icons are zoomed (`--tab-zoom`: Kura 124%, Konbini 126%, Niwa 138%) to match genkan's, whose artwork fills 83% of its tile against their 60-67%.
- **A tab may be the room's own HTML**: a `<button>` that opens something (Konbini's New), or a sheet `<details class="tabsheet" data-menu><summary>icon<span>Label</span></summary><nav class="menu">…</nav></details>` (Kura's Vault). Either is drawn like the other tabs. A sheet opens above the bar, looks like the Rooms menu, closes like the other menus, and is the one lit tab while it's open.
- Rooms decide their own tabs. Kura: Kura · Recent · Tags · Vault · Rooms (the vault chip leaves the phone header, and the field says "Search Personal"). Konbini: Konbini · Now · New · Roundup · Rooms (Review is linked from Now, and New Card leaves the phone header). On wider screens, which have no tab bar, the chip and New Card stay in the header.

**The status bar (v0.33.0, owner 2026-10-14).** Pages carry `apple-mobile-web-app-status-bar-style`: `black-translucent`, or `default` when Day is chosen (its clock is dark). An installed app draws under a see-through status bar, and its header is plain frost to the top edge, annai's (`--bg` at 70%, `saturate(180%) blur(20px)`). iOS 26 lays its own Liquid Glass edge blur over the top ~110 points of such an app, which no CSS can lift, so on iOS (`@supports (-webkit-touch-callout: none)`) the header's contents start 12px lower, past most of it, and the names stay sharp (v0.33.1: 24px, v0.16.8's, left "a rather large gap" under the clock; the owner checked 12 on genkan). On a phone (v0.34.0, owner 2026-10-14, settled on genkan: "Better") a header with a search box drops its name row, since the Home Screen icon already names the app, and the search box starts at `--sat` + 32px, past the ~90 points iOS softens, under empty frost. The room's own buttons (Konbini's New Card, Kura's vaults) sit beside the box, centred on it ("Beside the search box"). Rooms, the person and the gear are in the tab bar. A room's Back button (`.back`, prepended to `.topbar` on inner pages) stays, at the left of the box (v0.34.1). A header without a search box keeps its name row with the 12px drop, and wider screens and browser tabs are unchanged. History: v0.32 dropped the style for an opaque bar, v0.32.2 faded the header out of it and v0.32.3 made that colour the page's `--bg`. After comparing with an installed Shiori that still drew under the clock, the owner asked for the see-through bar "everywhere" with the names lower. `theme-color` stays `--bg` (the pages' meta, the manifest, machiya.js after a theme change), which is what browsers that paint a bar use. iOS reads the style only when the app is added to the Home Screen, so an installed room must be removed and added again once.

## Settings: Appearance, per-app, This Device

The owner's rule (2026-10-05): settings that affect every app follow the signed-in person to every app and every device. The contract (schema, API, conflict rule, migration) is [contracts/prefs.md](contracts/prefs.md); this is the web rooms' side.

**Every Settings page has the same order** (v0.23, the lead's decision on the owner's "flow logically and not be overwhelming", 2026-10-05): everyday choices first, connections and rare things later; a dependent setting directly under its parent; short Title Case headers. `shell.settings_page` sorts the sections into this order (`shell.ORDER`); the keys and cookies never changed, only placement and names.
1. **Appearance** (`shell.shared_section`, titled "Shared" in v0.21–0.22): Theme (the palette), Mode (System / Light / Dark), Text Size, and **Use This Device's Size** directly under Text Size (with its size row while it is on; this browser's own size, a cookie the rooms of this browser share, `machiya_textSizeDevice`, never sent). Footnote "Follows you on every Machiya app when signed in." (only where an account exists), then a state line of a few words:

   | `state` | The line |
   |---|---|
   | `account` | "Saved to your account." (the Account section names the person) |
   | `signed-out` | "Kept in this browser. Sign In" |
   | `unavailable` | "Kept here until sign-in is back." (machiya.js also switches to it when the account stops answering) |
   | `standalone` | "Kept for every room in this browser." with a shared cookie domain, else "Kept in this browser." |
   | `room` | "Saved for you in <Room>." (a room's own store, identity file) |

2. **The room's own sections**, in the order the room passes them (Kura's Reading, Niwa's Garden, Konbini's Board). A device-only row may sit here (Kura's Obsidian Vault): machiya.js keeps every row in this browser unless the room declared it in `APP_PREFS`.
3. **Rooms**: which apps the Rooms menu shows (`show_<app>`, the account's `apps_hidden`). `shared_section` brings it along; pass `apps=False` and place `shell.rooms_section(ctx, room, links)` yourself if you must.
4. **This Device** (`shell.device_section(ctx, rows, note="")`): device-only rows (Offline Copies). Footnote "Only on this device." No rows, no section; a room with a single device row may fold it into its own section instead.
5. **Account**: who is signed in, Sessions, Sign Out (the room's own section titled "Account").
6. **About**: version, What's New, Source (`shell.about_section`).

**Copy** (the owner, 2026-10-05: "Reduce it to a sentence or two"): a footnote is at most two short sentences saying only what the person needs to decide (no internals, history or cross-references); a tooltip is a few words; an empty state or alert is one sentence plus at most a short hint.

**One choice covers every room in this browser.**
- Set `MACHIYA_COOKIE_DOMAIN` in the stack's compose (for a tailnet: `<tailnet>.ts.net`). `shell.page` puts it on `<body data-cookie-domain>`.
- machiya.js then writes theme, palette, textSize, textSizeDevice and the Apps `show_*` switches as `machiya_<key>` cookies on that domain. `ts.net` is on the Public Suffix List, so `<tailnet>.ts.net` is the site and every room shares them.
- `shell.prefs()` prefers `machiya_<key>` over the room's own cookie, and `textSizeDevice` over `textSize` for the size the page shows (`ctx.text`; the account's is `ctx.text_shared`).
- Unset (standalone on its own host): per-room cookies, as before.
- Shiori's web pages read the same `machiya_*` cookies.

**The account (the settings follow the person).**
- A room passes `prefs_url="/api/prefs"` to `shell.page` on every page whose request has a principal with preferences. The page then carries `<meta name="machiya-prefs" content="/api/prefs">` (`shell.prefs_meta`; a local path only) and, when the room set `shell.APP_PREFS`, `<meta name="machiya-app-prefs">`. Leave it out where nobody is signed in (the sign-in page, a 401), so a stranger's page never asks.
- `/api/prefs` in **nogon mode with the helper** forwards to it: `out = NOGON.forward_prefs(result, method, headers, body, origins)`. It returns `None` without a helper, and then (or **without nogon mode**) the room's own store answers: `signin.handle_prefs(store, principal, method, headers, body, secure, origins)`. Both give the contract's JSON with its `ETag`.
- **A fresh browser** (no cookies yet): `shell.prefs(cookie_header, account=result.prefs)` draws the first page in the account's theme (the check's answer carries it).
- **machiya.js** follows the contract's client rules: a change PUTs only that key; one it can't send waits in `localStorage["machiyaPrefsPending"]` and goes first next time; on load and on return to the tab (30 s or more, `If-None-Match`) the account's value wins unless this browser changed the key since the account last said it (then this browser's is newer, and is sent: the fix for one room's stale copy reverting another's choice); a value the account lacks is filled in from this browser. Other tabs of the room follow at once (`BroadcastChannel`), other rooms on return to their tab (from the cookies). Every failure is silent.
- **A room's own settings that follow the person:** declare them once, `shell.APP_PREFS = {"previewPane": {"type": "bool", "cookie": True}, "group": {"type": "choice", "values": ["area", "family"], "cookie": True}}`. The account key is `<room>.<snake_case>` (`kura.preview_pane`), and booleans travel as `on`/`off`. machiya.js applies only values that pass (a choice in `values`, on/off), writes the cookie when `cookie`, and fires `machiya:setting`.
- The service worker never touches `/api/prefs` (it is in the core's `bypass`; the rooms' `^/api/` covers it too), and the answer is `no-store`.

## Colours on raised panels (v0.25, owner 2026-10-07)

Every accent (`--blue`, `--orange`, `--red`, `--yellow`, `--green`, `--teal`, `--magenta`, `--cyan`, `--slate`) is ≥ 4.5:1 on `--bg` (slate 4:1 in a dark variant), but not always on a raised panel: `--dark` in a light variant (cards, settings and sign-in groups, the Rooms menu) or `--hl` in a dark one (raised rows, such as the Rooms menu's current one). So each accent has a **panel shade**, `--<accent>-panel` (`--blue-panel` … `--slate-panel`), generated in `vaultkit/palettes.py` (`tokens()`): the same hue and saturation, its lightness moved only as far as it takes to reach the minimum on both `--dark` and `--hl`; where the accent already passes, the shade is the accent itself. Each room also names its pair, `--room-panel` and `--room2-panel`.

Inside `.card`, `.settings .group`, `.signin .group`, `.rooms .menu`, `.update-toast` and `.nbody pre`, `machiya.css` sets every accent, `--house`, `--room` and `--room2` to its panel shade, so links, chips, `.thing` and anything a room colours with `var(--orange)` inside them need nothing of their own; the page outside keeps the accents as they are. For a room:

- **A new raised surface** (`background: var(--dark)` or `var(--hl)` with accent text in it): add its selector to that rule in `machiya.css` (through the lead), or use `var(--<accent>-panel)` directly in the room's CSS.
- **A colour of the room's own defined on `<body>` from an accent** (`body { --notes: var(--orange) }`) is resolved on `<body>` and keeps the page's shade inside a panel: define it on the element that wears it (`.note-chip { --chip: var(--orange) }`), or use the panel token.
- Plain text on a panel uses `--menu-fg` / `--menu-muted` (above); `test_accents_are_readable_on_the_raised_panels` and `test_shared_components_are_readable_where_they_are_drawn` check both as drawn.

## Room search, update toast

**Room search (a room searches its own things, then hands off to Shiori).**
- `shell.search_box(q, action="/search", placeholder="Search Cards")` goes in the header's `tools` (or at the top of your search page). machiya.js focuses it on `/`.
- End your results with `shell.handoff(q, links)`, "Search everything in Shiori ›", which links to `<shiori>/#/search?q=<q>`. It's empty without a Shiori address or a query.
- What each room searches: Konbini its cards, Niwa its published notes, Kura every note (it already has search; move it onto the shared field).

**Update toast (PWA card).**
- machiya.js shows "New Version · Reload" when a new service worker is waiting. Reload posts `{type: "SKIP_WAITING"}`, and the page reloads once the new worker controls it. Refreshing the page, plain or hard, does the same (v0.31.1, owner 2026-10-11): a page the old worker served loads once more, a hard refresh (already from the network) doesn't. machiya.js also checks for an update when the app comes back to the foreground (at most once a minute), since iOS rarely closes installed apps.
- Your `sw.js` must:
  1. **not** call `self.skipWaiting()` in `install` (the new worker waits for the user);
  2. handle the message: `self.addEventListener("message", (e) => { if (e.data && e.data.type === "SKIP_WAITING") self.skipWaiting(); });`
  3. keep `clients.claim()` in `activate`, and keep the version (with `shell.UI_VERSION`) in its cache names.
- Test it with a v1 → v2 worker: the toast appears after a reload, Reload swaps in about 1 s, and no worker is left waiting.

## Menus, pull to refresh (2026-10-05)

**Menus are closed whenever a page is shown again.** The owner's report: in an installed app, Rooms → Settings → back showed the Rooms menu still open. The cause: tapping a link inside the `<details class="rooms">` followed it with the menu open, and the back/forward cache (always on in an installed app on iOS) restored the page exactly as it was left. machiya.js now:
- closes the menu when a link or a form inside it is followed (so even the snapshot iOS shows during the back swipe is closed). A link that leaves the page where it is (`target="_blank"`, a modifier key, `download`, or one the room handled with `preventDefault`) keeps it open;
- closes every menu on `pageshow`, `popstate` and `pagehide`; open `<dialog>`s and popovers close too, except on a fresh load (a room may open one then on purpose). A dialog is closed with `close()`, so the room hears its `close` event;
- covers the Rooms menu in the header and the phone's Rooms sheet. **A room's own menus** (card menus and the like) join by being `<details data-menu>`; a room's `<dialog>` sheets are covered as they are. An ordinary `<details>` in the page is content and is left alone.

**Pull to refresh in the installed app.** An installed app has no reload button, so in `display-mode: standalone` (or iOS's `navigator.standalone`) machiya.js adds one gesture, made to feel like an iOS app's: at the top of the page, drag down and the page's content comes down after the finger, while the header and the tab bar stay put (like an iOS app's bars; the header also holds the status bar's band, so moving it would open a hole there). A round reload mark sits in the gap that opens under the header, centred in it, growing and turning with the pull; it turns house blue once letting go will reload. Let go short of that and the content springs back (200 ms ease-out); let go past it and the content eases to rest 56 px down with the mark spinning, and 200 ms later the page reloads (`location.reload()`; the old page keeps spinning until the new one shows). Browser tabs keep their own pull to refresh, untouched.
- The travel: the content moves 0.6 of the finger's travel past a 10 px slop, up to ready at 70 px (about 125 px of finger); past ready it gets stiffer and stiffer and never goes past 130 px. Drawn once a frame (`requestAnimationFrame`), as `transform: translate3d(0, --pull-y, 0)` on `.pull-move`.
- What moves: the body's children in the page's flow (`.pull-move`), not the header, the tab bar, a toast, a dialog, a popover, or anything `position: fixed`. The class comes off once the content is back, so nothing on the page is left transformed (a transform would change how `position: fixed` inside it behaves).
- `prefers-reduced-motion`: the content still follows the finger (direct manipulation), but a release snaps (no spring, no spin) and the reload goes at once.
- It never starts with a menu, sheet, dialog or popover open, in a field, on the tab bar, inside a pane that scrolls on its own, with text selected, with two fingers, on a sideways or upward swipe, or once the page has scrolled; a gesture another script takes over (`preventDefault` on `touchmove`, like Konbini's card drag) cancels it.
- A room opts an area out with `data-no-pull`.
- The listeners are passive. In the installed app the page doesn't rubber-band (`overscroll-behavior-y: none` on `html.pull-refresh`), so iOS's bounce never competes with the pull (and that is why machiya.js moves the content itself: the first version, 2026-10-05, moved only the mark, and the owner saw the page stand still), and one pull reloads once.
- An app that scrolls a pane of its own instead of the window (Shiori's web app scrolls `#list`) gets nothing from this; it would do the same on its pane: start only at the pane's `scrollTop` 0, move the pane's content, keep its bars still.
- Tested in Node (`tests/js/ui_sim.mjs`, run by `tests/test_vaultkit.py`: the travel, once-a-frame drawing, what moves, the spring back, the hold and the reload's timing, reduced motion) and in WebKit and Chromium at 390×844 with touch, both themes (and Chromium with real touch input: the window never scrolls during a pull, scrolls normally after).

## Service worker (`ui/machiya-sw.js`)

One worker core for every room, vendored in `ui/` like `machiya.css`. A room's whole `/sw.js` is what `shell.service_worker()` renders:

```js
importScripts("/static/machiya-sw.js?v=<UI_VERSION>");
machiyaSW({"version": "<room build>-<core hash>", "precache": [...], "notes": {"match": "^/n/", "limit": 200}, ...});
```

**Wiring (each room):**
- Serve `/static/machiya-sw.js` from `app/vaultkit/ui/` next to `machiya.css`/`machiya.js`.
- Serve `/sw.js` as `shell.service_worker(BUILD, precache, **options)` with `Cache-Control: no-cache`. Delete the room's own `sw.js`. Keep registering `/sw.js` from the room's script.
- A room with a worker script of its own (a push handler, say) passes `imports=["/static/push-sw.js"]` (vaultkit 0.39.0): same-origin paths ending in `.js`, loaded after the core and before it is configured. Without it the worker is unchanged.
  - `BUILD` is the room's build hash, the same one as its versioned static URLs.
  - `precache` is the shell: the versioned CSS/JS, the icons and `/offline`.
- Options (all optional):

  | Option | Default | |
  |---|---|---|
  | `offline` | `/offline` | the page shown when a navigation has neither network nor a stored copy (precache it) |
  | `timeout` | `2500` | ms a navigation waits for the network before a stored copy is shown |
  | `bypass` | `/sw.js`, the manifest, `/api/prefs` | path regexps the worker never touches (the APIs: `^/api/`) |
  | `network` | – | navigations never stored (`^/search$`, `^/settings$`): the network, else `/offline` |
  | `notes` | – | `{"match": "^/n/", "limit": 200}`: the notes kept for offline reading |
  | `pages` | `30` | other pages kept (home, lists) |
  | `ahead` | – | pages kept before anyone opens them (v0.44.3), for the offline page's link (Niwa: `["/visit"]`): fetched with the sign-in's cookie once the worker runs, and again with a visit when the copy is over an hour old. Never in `precache`: a 401 there would stop the worker from installing. An answer that isn't the page (a sign-in, an error, `no-store`) is not kept, and signing out removes the copy |
  | `assetMatch`, `assets` | –, `100` | attachments (`^/a/`), stale-while-revalidate, the 100 most recent |
  | `pins` | – | a URL answering `{"urls": ["/n/…"]}`: notes kept for good and fetched ahead (at most hourly) |

**Caches** (per origin, so per room):
- `static-<version>`: precached, cache-first, replaced on each deploy.
- `notes-v1`, `pages-v1` and `assets-v1`: these survive deploys. Only old `static-*` and `pages-<hash>` caches are deleted.
- `notes-v1` keeps the `limit` most recently read notes (a read moves a note to the end). Pinned notes are never evicted.

**Rules:**
- **Updates:** a new worker waits for the "New Version · Reload" toast or a refresh of the page (`SKIP_WAITING`), then `clients.claim()`.
- **What gets stored:** only `ok`, same-origin, not redirected responses. A `Cache-Control: no-store` answer is never stored, and it drops any stored copy of that URL. So does a 404 or a 410: a note that was deleted, renamed or unpublished doesn't stay on the device once its address has been opened online.
- **Navigations are network-first for at most `timeout`.** An edit shows up at once online. On a timeout, a network error or a 5xx, the stored copy is shown, marked `<body data-offline="<time>">` for the room's offline banner. With nothing stored, a slow answer is waited for, a 5xx is shown as it is, and `/offline` shows only when the network fails; its Try Again asks for the same page again. An answer that arrives late still refreshes the stored copy.

**Pinning** (frontmatter `offline: true`):
- The note page carries `shell.OFFLINE_PIN` (`<meta name="machiya-offline" content="pin">`), passed as `page(head=…)`. The worker keeps that copy for good.
- The room's `pins` URL (e.g. `GET /api/offline` → `{"urls": [...]}`, owner-only) lets the worker fetch pinned notes before they're ever read. A note dropped from the list is unpinned.

**Never on a device:** notes under `Archive/`. The room answers those pages with `Cache-Control: no-store`, and leaves them out of `pins`.

**Settings:** `shell.offline_row()` in the room's section: "Offline Copies", with the counts from the worker ("200 notes (1 pinned), 3 pages") and a **Clear Offline Copies** button. `machiya.js` sends `OFFLINE_STATS` / `CLEAR_OFFLINE` over a `MessageChannel`. Name it in the section's footnote.

**Signing out** (v0.13): machiya.js catches every `form[action="/signout"]`, sends the worker `CLEAR_OFFLINE` (waiting
at most a second) and then posts the form, so the next person on the device can't read what was kept; the server's
answer also carries `Clear-Site-Data: "cache"`. A room's network-only list should also cover pages that show
unpublished or owner-only things (Niwa's `/queue` and `/stream`).

**Messages:** `SKIP_WAITING`, `CLEAR_OFFLINE` → `{cleared}`, `OFFLINE_STATS` → `{notes, pinned, pages, assets}`, `SYNC_PINS` → `{synced}` (forces a pins fetch).

**Expected behaviour** (what to check in a browser with a test vault):
- a pinned note is stored before it's ever read, and a note under `Archive/` never is;
- the notes cache caps at its `limit`, dropping the oldest and keeping the pinned notes;
- with the server paused, a stored note shows with the banner, an unread pinned note shows, and an evicted note shows `/offline`, each after the navigation `timeout`;
- a deploy renames the static cache, keeps the notes, and the toast swaps workers;
- Clear Offline Copies empties the caches.

## Per-room settings

| Room | Section | Settings (account key) | This Device |
|---|---|---|---|
| Kura | Reading | Preview Pane (toggle, cookie; `kura.preview_pane`) | Obsidian Vault (text: adds "Edit in Obsidian"), Offline Copies |
| Niwa | Garden | Link Previews (toggle; `niwa.link_previews`) | Offline Copies |
| Konbini | Board | Group By (Area / Family; `konbini.group`), Done Cards (5 / 10 / All; `konbini.done_cards`) | Offline Copies |
| landing | none | | |

All rooms get Appearance (Theme: the ten palettes; Mode: System / Light / Dark; Text Size; Use This Device's Size), Rooms, This Device (when they have device rows), Account and About. The page's `<body>` carries `theme-<appearance>` and, for any palette but Tokyo Night, `palette-<key>`; machiya.css's palette section is generated from `vaultkit/palettes.py` (`python3 -m vaultkit.palettes`), and machiya.js sets the browser bar to the new palette's `--dark` when the theme changes on the page.

## The source link (AGPL section 13)

The rooms are AGPL software, and people who use one over a network must be offered its source. vaultkit's shell does it: set **`MACHIYA_SOURCE_URL`** to the address of the room's source repository (a plain `http://` or `https://` URL), and the page footer gets a **Source code** link and Settings, About gets **Source code** and **License** rows. Unset (the default), nothing is shown and every page is byte-identical to one built without the setting. Anything that isn't a plain http(s) address is ignored. Each room sets its own repository's URL in its compose or env file; a fork must point it at its own source.

## Extra rooms (`MACHIYA_EXTRA_ROOMS`)

A deployment can add rooms of its own to every Rooms menu: a page on another host, a tool of yours. Set **`MACHIYA_EXTRA_ROOMS`** in the stack's compose, next to `MACHIYA_ROOMS`. Entries are separated by `;`, fields by `|`:

```
MACHIYA_EXTRA_ROOMS=example|Example Room|例|https://example.example.ts.net;tools|Tools||https://tools.example.ts.net|https://tools.example.ts.net/icon.png
```

| Field | |
|---|---|
| key | 1 to 32 of `a-z`, `0-9` and `-`, starting and ending with a letter or digit. Not a key Machiya uses (a room, a neighbour, `machiya`, an app namespace). |
| name | 1 to 40 characters, as shown. Spaces and any script are fine; `\|` and `;` are not. |
| seal | one character, or empty |
| url | `https://…`, or a path on the room's own origin (`/…`). Used as given: no `/` is added. |
| icon | optional: an image, `https://…` or `/…` |
| what | optional (v0.40): what it is, shown beside the name in the Rooms menu like a room's "notes" or "board". At most 20 characters; may be empty. Give the icon field (empty if none) before it: `key|Name|seal|url||what`. vaultkit before 0.40 skips a six-field entry, so add it only once every room that reads the setting runs 0.40. |

- **Where they show.** In every Rooms menu and the phone's Rooms sheet, after the rooms and before the neighbours, in the order given. Settings, Rooms gets a switch for each (`show_<key>`).
- **Their mark.** The icon when there is one; else the seal in an outlined square (`.seal.extra`); else a plain door glyph. vaultkit never draws a room of yours: bring its icon.
- **Their switches stay on the device.** machiya.js hides a switched-off extra room like any other row and writes the `machiya_show_<key>` cookie, so every room in the browser follows. The account's `apps_hidden` names only Machiya's own apps, so another device still shows it.
- **Strict.** An invalid entry is skipped with one line on stderr, once; the rest still show. There are at most 8. Every field is HTML-escaped.
- **Unset changes nothing.** Every page is byte-identical to one built without the setting (a test checks).
- `shell.extra_rooms()` returns them; `shell.room_info(key)` knows them, so a page of yours built with vaultkit's shell can be one.

## The changelog endpoint (`vaultkit.changelog`, v0.18)

Every app serves its own `CHANGELOG.md` at **`GET /api/changelog`**, for the [landing page](services/landing.md)'s Recent Deploys:

```python
from vaultkit import changelog
status, body, headers = changelog.handle(os.path.join(APP_DIR, "CHANGELOG.md"), self.headers)
```

- Put it behind the same gate as your `/api/status` (open where that is open). Answer HEAD like GET without the body.
- `COPY CHANGELOG.md` into the image next to the app.
- The answer: the file's first 64 KiB (cut at a whole line), `text/markdown; charset=utf-8`, an `ETag` (`If-None-Match` gets a 304), `Cache-Control: no-cache`. No file: 404.
- Keep the file's shape: `## X.Y.Z` per version, newest first, bullets under it. The landing page shows each version's first bullet.
