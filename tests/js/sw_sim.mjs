// The shared service worker (ui/machiya-sw.js) with fake caches and a fake network: node tests/js/sw_sim.mjs
import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

const src = fs.readFileSync(new URL("../../ui/machiya-sw.js", import.meta.url), "utf8");
const ORIGIN = "https://room.test";
const url = (r) => (typeof r === "string" ? new URL(r, ORIGIN).href : r.url);
class FakeCache {
  constructor() { this.m = new Map(); }
  async match(r) { const v = this.m.get(url(r)); return v && v.clone(); }
  async put(r, v) { this.m.delete(url(r)); this.m.set(url(r), v); }
  async delete(r) { return this.m.delete(url(r)); }
  async keys() { return [...this.m.keys()].map((u) => new Request(u)); }
  async addAll(list) { for (const u of list) this.m.set(url(u), new Response("OFFLINE")); }
}
const stores = new Map();
const caches = {
  async open(n) { if (!stores.has(n)) stores.set(n, new FakeCache()); return stores.get(n); },
  async has(n) { return stores.has(n); },
  async keys() { return [...stores.keys()]; },
  async delete(n) { return stores.delete(n); },
  async match(r) { for (const c of stores.values()) { const got = await c.match(r); if (got) return got; } },
};
const basic = (res) => {      // what a same-origin fetch answers: type "basic", its clones too
  const clone = res.clone.bind(res);
  Object.defineProperty(res, "type", { value: "basic" });
  res.clone = () => basic(clone());
  return res;
};
let network;
const on = {};
const ctx = { self: { location: { origin: ORIGIN }, addEventListener: (t, f) => { on[t] = f; }, clients: { claim() {} }, skipWaiting() {} },
  caches, Request, Response, Headers, URL, setTimeout, clearTimeout, fetch: () => network() };
vm.createContext(ctx);
vm.runInContext(src + '\nmachiyaSW({version: "1", precache: ["/offline"], timeout: 50, network: ["^/search$"], notes: {match: "^/n/", limit: 200}});', ctx);
const waits = [];
on.install({ waitUntil: (p) => waits.push(p) });
await Promise.all(waits);

async function go(path) {
  const late = [];
  let answer;
  on.fetch({ request: new Request(ORIGIN + path, { headers: { accept: "text/html" } }), waitUntil: (p) => late.push(p), respondWith: (p) => { answer = p; } });
  const res = await answer;
  const text = await res.text();
  while (late.length) await Promise.allSettled(late.splice(0));      // the late answer's store() is queued while waiting
  return [res.status, text];
}
const says = (text, { ms = 0, status = 200, headers = {} } = {}) => () =>
  new Promise((resolve) => setTimeout(() => resolve(basic(new Response(text, { status, headers }))), ms));
const down = () => Promise.reject(new TypeError("network"));

// a slow answer with nothing stored is waited for, not replaced by /offline
network = says("fresh", { ms: 150 });
assert.deepEqual(await go("/slow"), [200, "fresh"]);
assert.deepEqual(await go("/search"), [200, "fresh"]);
// a slow answer with a stored copy: the copy, marked, after the timeout; the late answer still refreshes it
network = says("<body >one");
await go("/n/a");
network = says("<body >two", { ms: 150 });
assert.match((await go("/n/a"))[1], /^<body data-offline="[^"]+" >one$/);
network = down;
assert.match((await go("/n/a"))[1], />two$/);
// no network: /offline when nothing is stored, also for a page that is never stored
assert.deepEqual(await go("/never-seen"), [200, "OFFLINE"]);
assert.deepEqual(await go("/search"), [200, "OFFLINE"]);
// the server's own error: the stored copy, else the error as it is
network = says("bad gateway", { status: 502 });
assert.match((await go("/n/a"))[1], />two$/);
assert.deepEqual(await go("/never-seen"), [502, "bad gateway"]);
// a deleted, renamed or unpublished page is forgotten once the server says so; a refused one (signed out) isn't
network = says("sign in", { status: 401 });
await go("/n/a");
network = down;
assert.match((await go("/n/a"))[1], />two$/);
for (const answer of [says("gone", { status: 404 }), says("gone", { status: 410 }), says("private", { headers: { "Cache-Control": "no-store" } })]) {
  network = says("<body >kept");
  await go("/n/b");
  network = answer;
  await go("/n/b");
  network = down;
  assert.deepEqual(await go("/n/b"), [200, "OFFLINE"]);
}
console.log("sw_sim: ok");
