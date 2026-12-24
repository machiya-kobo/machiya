// machiya-landing: keep the page fresh without a reload. Every minute while the page is visible (and at once when it
// comes back to the foreground after a minute or more), fetch the page again and swap in its <main> and footer; under a
// search being typed, only the status pill and the footer (the whole swap would wipe the text).
// A failed fetch keeps what is shown and marks it, and so does an answer that has grown old (<main>'s data-old, seconds):
// the pill, the status page's headline and the footer then say when the last good check was, as render.py's do.
// Around a sleep, only the newest request counts, and an answer's time only when it came back at once.
const EVERY = 60_000, GIVE_UP = 20_000;
let last = Date.now(), newest = 0;
// This device's clock against the server's, in ms. Until an answer says, this page's own time does, but only for a clock
// that is behind: no page comes from the future, while one from the past may just be the browser's old copy.
const made = Number(document.querySelector("main.landing")?.dataset.now) * 1000;
let skew = made ? Math.min(0, Date.now() - made) : 0;

const typing = () => {
  const field = document.querySelector("form.launch input[type=search]");
  return field && (document.activeElement === field || field.value);
};
const mainOf = (doc) => { const m = doc.querySelector("main.landing"); return m && Number(m.dataset.checked) ? m : null; };

// render.py's ago()
function ago(s) {
  if (s < 45) return "just now";
  if (s < 3600) return Math.max(1, Math.round(s / 60)) + " min ago";
  if (s < 48 * 3600) return Math.floor(s / 3600) + " h ago";
  return Math.floor(s / 86400) + " days ago";
}

// render.py's last_check(), in this device's time zone
function clock(ms, now) {
  const at = new Date(ms), day = new Date(now);
  const time = [at.getHours(), at.getMinutes()].map((n) => String(n).padStart(2, "0")).join(":");
  return at.toDateString() === day.toDateString() ? time : at.toLocaleDateString("en-US", { month: "short", day: "numeric" }) + ", " + time;
}

const says = (el, text) => { if (el && el.lastChild) el.lastChild.data = text; };
const dotted = (el, state) => { el.dataset.state = state; const dot = el.querySelector(".dot"); if (dot) dot.dataset.state = state; };

function showAge() {
  const main = mainOf(document);
  if (!main) return;
  const checked = Number(main.dataset.checked) * 1000, now = Date.now(), age = Math.max(0, (now - skew - checked) / 1000);
  const lost = document.body.hasAttribute("data-offline"), old = lost || age > Number(main.dataset.old);
  const at = clock(checked + skew, now), foot = document.querySelector("footer.foot .status");
  const time = main.querySelector(".overview .checked time");
  if (time) time.textContent = ago(age);
  if (foot) foot.textContent = foot.textContent.replace(/(last )?checked [^·]*/, old ? "last checked " + ago(age) + ", at " + at + " " : "checked " + ago(age) + " ");
  if (!old) return;                                                // the next answer that arrives brings the real words back
  const since = "Not checked since " + at, pill = main.querySelector(".pill"), overview = main.querySelector(".overview");
  if (foot && !foot.classList.contains("down")) foot.classList.add("stale");
  if (pill) { dotted(pill, "behind"); pill.title = (lost ? "Can't reach Machiya. " : "") + since; says(pill, "Last check " + at); }
  if (overview) { dotted(overview, "behind"); says(overview.querySelector(".overall"), since); }
}

async function refresh() {
  const asked = last = Date.now(), mine = ++newest;
  try {
    const r = await fetch(location.pathname, { credentials: "same-origin", headers: { Accept: "text/html" }, cache: "no-store",
                                               signal: AbortSignal.timeout(GIVE_UP) });
    if (!r.ok) throw new Error(String(r.status));
    const text = await r.text(), took = Date.now() - asked;
    if (mine !== newest) return;                                   // a newer one was sent since: this one is old news
    const doc = new DOMParser().parseFromString(text, "text/html"), fresh = mainOf(doc), shown = mainOf(document);
    if (!fresh || !shown) throw new Error("not this page");        // a sign-in or a network's own page
    // longer than a request may take: the device slept, or its clock was set, in between. The skew known so far stands.
    if (Number(fresh.dataset.now) && took >= 0 && took <= GIVE_UP) skew = Date.now() - Number(fresh.dataset.now) * 1000;
    const swap = (now, next) => { if (now && next) now.replaceWith(next); };
    if (typing()) {
      swap(shown.querySelector(".pill"), fresh.querySelector(".pill"));
      Object.assign(shown.dataset, fresh.dataset);
    } else swap(shown, fresh);
    swap(document.querySelector("footer.foot"), doc.querySelector("footer.foot"));
    bindSearch();
    document.body.removeAttribute("data-offline");
  } catch {
    if (mine !== newest) return;
    document.body.dataset.offline = new Date().toISOString();
  }
  showAge();
}

// The launcher's search pill: X clears it (Shiori's field); Enter or the magnifier submits to Shiori's search page.
function bindSearch() {
  const form = document.querySelector("form.launch");
  if (!form || form.dataset.bound) return;
  form.dataset.bound = "1";
  const input = form.querySelector("input[type=search]");
  const clear = form.querySelector(".clear");
  if (clear && input) clear.addEventListener("click", () => { input.value = ""; input.focus(); });
  form.addEventListener("submit", (ev) => { if (input && !input.value.trim()) ev.preventDefault(); });
}

bindSearch();
if (document.querySelector("main.landing")) {
  const tick = () => { showAge(); refresh(); };
  setInterval(() => { if (document.visibilityState === "visible") tick(); }, EVERY);
  const back = () => { if (document.visibilityState === "visible" && Date.now() - last >= EVERY) tick(); };
  document.addEventListener("visibilitychange", back);
  addEventListener("pageshow", (ev) => { if (ev.persisted) back(); });
  const { checked, now } = document.querySelector("main.landing").dataset;
  if (Date.now() - Number(now) * 1000 >= EVERY && Number(checked)) refresh();      // a tab brought back from the browser's own copy
}
