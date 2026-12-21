"""nogon-login (machiya-kobo/machiya stack/nogon-login): Nogon's users as the one sign-in for every Machiya room.

Nogon keeps its session cookie (`hister`) on its own host. This helper sits on that host too (Tailscale Serve sends
it /machiya/… and /api/oauth/callback; everything else goes to Nogon) and turns a Nogon session into an opaque id,
its own host-only cookie `__Host-machiya_sso=mhs_…` (0.3.0; before, `machiya_sso` on the tailnet's shared domain,
which NOGON_LOGIN_LEGACY=domain-cookie still sets, an opt-in since 0.5.0). Each room gets a cookie of its own: the room sends the browser
here with a state, the helper sends it back to the room's /machiya/callback with a one-time code (60 s, one use,
bound to that room's origin and the browser's state), and the room trades it at POST /v1/redeem for a room session
(`mhr_…`) that only that room accepts. The rooms ask about a credential over the internal network (/v1/check, naming
themselves in X-Machiya-Room); the helper asks Nogon's GET /api/profile and caches the answer for 30 s. Signing out
anywhere ends the Nogon session, every id on it and every room session made from them. Headless callers get room
tokens (`mht_…`, scoped to rooms; the sessions page or `token mint`) instead of Nogon's raw token. Nogon itself is
not patched.

Two ports:
  public   (NOGON_LOGIN_PORT, 8080): GET /machiya/signin, GET /api/oauth/callback (a pass-through shim),
           POST /machiya/signout, GET/POST /machiya/sessions (sessions, the rooms each opened, room tokens),
           POST /machiya/api/app-session, GET /machiya/healthz
           (the probe's: 200 while the helper and its state work, with Nogon's state as "nogon"; 503 only when the
           helper's own state fails), GET/PUT /machiya/api/prefs (0.2.0: the account's settings, for Shiori's apps,
           extensions and hosted pages), /machiya/static/…; on a NOGON_LOGIN_PROXIED_ORIGINS host (the hosted pages,
           through their nginx with their Host) only GET /machiya/start, /machiya/callback, /machiya/signed-out,
           /machiya/api/prefs, /machiya/static/… and POST /machiya/signout, as that host's room
  internal (NOGON_LOGIN_INTERNAL_PORT, 8081; never routed by Serve): GET /v1/check, POST /v1/redeem (0.3.0),
           POST /v1/signout,
           GET /v1/nginx (nginx auth_request), GET /healthz (the rooms': 503 unless the helper AND Nogon are fine),
           GET/PUT /v1/prefs (0.2.0: a room's /api/prefs, forwarded with the caller's own credential)
  oauth    (NOGON_LOGIN_OAUTH_PORT, off when unset; 0.7.0): an OAuth 2.1 server for one public MCP connector, on the
           connector's own host (NOGON_LOGIN_OAUTH_ISSUER, Tailscale Funnel sends it /oauth/… and the metadata):
           GET /.well-known/oauth-authorization-server, POST /oauth/register (dynamic registration, redirects only from
           NOGON_LOGIN_OAUTH_REDIRECTS), GET/POST /oauth/authorize (the owner signs in through the usual room trip,
           which only a tailnet device can finish, then Allow or Deny), GET /oauth/callback, POST /oauth/token
           (S256 PKCE; mho_ access tokens for 1 h, mhf_ refresh tokens that rotate), POST /oauth/revoke,
           /oauth/static/…; nothing else. The connector asks /v1/check about an mho_, naming itself in X-Machiya-Room

State: one SQLite file (NOGON_LOGIN_DB). An id is stored only as its SHA-256; the Nogon session it maps to is
stored raw (the helper must present it to Nogon). The settings that follow each Nogon user are a second file
(NOGON_LOGIN_PREFS_DB, prefs.sqlite3 beside it; docs/contracts/prefs.md), keyed by hi:<sha256(username)>, so the
sessions file stays as small and as sensitive as it is. Standard library only, plus the vendored vaultkit.

    python3 nogon_login.py                                   serve
    python3 nogon_login.py prefs import --user NAME FILE…    seed NAME's settings from the rooms' old prefs files
    python3 nogon_login.py prefs show --user NAME            what NAME's account holds
    python3 nogon_login.py prefs delete --user NAME          forget NAME's settings (an account removed)
    python3 nogon_login.py token mint --user NAME --label L --rooms kura,konbini [--days N] [--out FILE]
    python3 nogon_login.py token add --user NAME --label L --rooms … --from-file FILE    (a value made elsewhere)
    python3 nogon_login.py token list | token revoke ID      room tokens for headless callers (0.3.0)
"""
import argparse
import base64
import hashlib
import html
import http.client
import http.server
import json
import os
import re
import secrets
import signal
import socketserver
import sqlite3
import sys
import threading
import time
from urllib.parse import parse_qs, quote, urlencode, urlsplit

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from vaultkit import names as vnames, nogonauth, prefs as vprefs, shell, signin as vsignin   # noqa: E402

VERSION = "0.13.0"
APPLE_APP_ID = re.compile(r"^[A-Z0-9]{10}\.[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+$")
SID_PREFIX = nogonauth.SID_PREFIX
SID_RE = nogonauth.SID_RE
NOGON_SESSION_RE = re.compile(r"[A-Za-z0-9_-]{43}\Z")         # Nogon's: 32 random bytes, base64url
# NOGON_COOKIE: upstream Nogon's own session cookie, still named hister (its storeName); SSO: the default name
SSO, RETURN_COOKIE, NOGON_COOKIE = nogonauth.SSO_COOKIE, "machiya_return", "hister"
COOKIE_NAME_RE = re.compile(r"[A-Za-z0-9_-]{1,60}\Z")
VERIFY_TTL = 30                 # an id checked with Nogon this recently is answered from the row
TOKEN_TTL_OK, TOKEN_TTL_OUT = 30, 5
SESSION_DAYS, CAP_DAYS = 30, 180
OUT_MAX_AGE = nogonauth.OUT_MAX_AGE    # the signed-out marker (<sign-in cookie>_out): until the next sign-in
FAILED_MAX_AGE = 600                    # after a failed automatic round trip: the page, not another try
HEALTH_TTL = 10
NOGON_TIMEOUT = 2.0
WRITERS = ("room", "browser")   # the kinds (resolve) that may change settings through a room: a browser's session
MAX_BODY = 4096
RETURN_MAX_AGE = 600
LOG = lambda *a: print(*a, file=sys.stderr, flush=True)        # noqa: E731


def old_names(env):
    """0.9.0, the rename's stage 3 (Hister is now Nogon; docs/contracts/nogon.md "Names"): the HISTER_LOGIN_<X> names
    are no longer read. One set without its NOGON_LOGIN_<X> stops the helper, naming the new variable, as vaultkit's
    vaultkit.names.setting() does in the rooms; beside it, it is ignored and said once. NOGON_LOGIN_HISTER_URL (0.8.0 read it
    as the Nogon URL) is NOGON_LOGIN_NOGON_URL. -> env."""
    for old in sorted(k for k in env if k.startswith("HISTER_LOGIN_")):
        try:
            vnames.setting(old.replace("HISTER", "NOGON"), env)     # HISTER_LOGIN_HISTER_URL -> NOGON_LOGIN_NOGON_URL
        except vnames.OldName as e:
            raise SystemExit("nogon-login: %s" % e)
    if "NOGON_LOGIN_HISTER_URL" in env and "NOGON_LOGIN_NOGON_URL" not in env:
        raise SystemExit("nogon-login: NOGON_LOGIN_HISTER_URL is an old name and is no longer read: rename it "
                         "NOGON_LOGIN_NOGON_URL (Hister is now Nogon)")
    return env


def now():
    return int(time.time())


def sha(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def b64e(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def b64d(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


# -- settings --------------------------------------------------------------------------------------------------------

class Settings:
    def __init__(self, env=None):
        env = old_names(os.environ if env is None else env)
        self.nogon_url = (env.get("NOGON_LOGIN_NOGON_URL") or "http://nogon:4433").strip().rstrip("/")
        self.public_url = (env.get("NOGON_LOGIN_PUBLIC_URL") or "").strip().rstrip("/")
        if not re.fullmatch(r"https?://[A-Za-z0-9.-]+(:[0-9]+)?", self.public_url):
            raise SystemExit("nogon-login: NOGON_LOGIN_PUBLIC_URL must be Nogon's public address, "
                             "https://nogon.example.ts.net (no path)")
        self.secure = self.public_url.startswith("https://")
        # MACHIYA_SSO_COOKIE: the sign-in cookie's name (vaultkit.nogonauth reads the same setting in the rooms)
        self.sso = (env.get("MACHIYA_SSO_COOKIE") or "").strip() or SSO
        if not COOKIE_NAME_RE.match(self.sso):
            raise SystemExit("nogon-login: MACHIYA_SSO_COOKIE must be a cookie name (letters, digits, _ and -)")
        # 0.3.0: the helper's own cookies are host-only (__Host- over https): its session never leaves Nogon's host
        self.prefix = nogonauth.HOST_PREFIX if self.secure else ""
        self.own = self.prefix + self.sso               # the helper's browser session (__Host-machiya_sso)
        self.out = self.prefix + self.sso + "_out"      # the signed-out marker: no automatic sign-in
        self.legacy_out = self.sso + "_out"             # (0.2.x) the marker on the shared domain
        self.return_cookie = self.prefix + RETURN_COOKIE
        self.origin = nogonauth.origin_of(self.public_url)
        # 0.5.0: none by default; each legacy credential is an explicit opt-in (domain-cookie, nogon-token). 0.9.0:
        # nogon-token is Nogon's raw token, formerly hister-token, which is still read (it is in deployments' settings)
        raw = env.get("NOGON_LOGIN_LEGACY") or ""
        legacy = {x.strip().lower() for x in raw.split(",") if x.strip()} - {"none"}
        legacy = {"nogon-token" if x == "hister-token" else x for x in legacy}
        if legacy - {"domain-cookie", "nogon-token"}:
            raise SystemExit("nogon-login: NOGON_LOGIN_LEGACY is a list of domain-cookie and nogon-token, or none")
        self.legacy = legacy
        self.proxied = []                               # Shiori's hosted pages: their nginx sends /machiya/… here
        for o in (env.get("NOGON_LOGIN_PROXIED_ORIGINS") or "").split(","):
            if o.strip():
                norm = nogonauth.origin_of(o.strip())
                if not norm or urlsplit(o.strip()).path not in ("", "/") or norm == self.origin:
                    raise SystemExit("nogon-login: NOGON_LOGIN_PROXIED_ORIGINS is a list of https://host[:port], "
                                     "not %r" % o)
                self.proxied.append(norm)
        self.proxied_cookie = self.prefix + self.sso + "_shiori"   # the hosted pages' room cookie, on their hosts
        provider = (env.get("MACHIYA_SIGNIN_PROVIDER") or "").strip().lower()
        self.auto_provider = provider if nogonauth.PROVIDER_RE.match(provider or "-") else ""
        u = urlsplit(self.public_url)
        own = u.hostname + ("" if u.port in (None, 443) else ":%d" % u.port)
        hosts = env.get("NOGON_LOGIN_RETURN_HOSTS")
        if hosts is None or not hosts.strip():          # default: the https rooms in MACHIYA_ROOMS, minus searxng
            hosts = []
            for key, url in shell.rooms(env).items():
                p = urlsplit(url)
                if key != "searxng" and p.scheme == "https" and p.hostname:
                    hosts.append(p.hostname + ("" if p.port in (None, 443) else ":%d" % p.port))
        else:
            hosts = [h.strip() for h in hosts.split(",") if h.strip()]
        for o in self.proxied:
            p = urlsplit(o)
            hosts.append(p.hostname + ("" if p.port in (None, 443) else ":%d" % p.port))
        self.return_hosts = sorted(set(hosts) | {own})
        # the rooms by name (token scopes: "kura" -> its origin), from MACHIYA_ROOMS (machiya = landing) and
        # NOGON_LOGIN_TOKEN_SERVICES (machiya-mcp, smallweb: services with a gate of their own that take room tokens)
        self.rooms = {k: o for k, o in token_rooms(env).items() if o != self.origin}
        self.app_schemes = [s.strip().lower() for s in (env.get("NOGON_LOGIN_APP_SCHEMES") or "shiori").split(",")
                            if s.strip()]
        # 0.11.0 (owner, 2026-11-30): the apps whose password AutoFill may use this host's saved passwords
        # ("<team ID>.<bundle ID>", comma-separated): served as /.well-known/apple-app-site-association
        # (webcredentials only), outside the sign-in; unset, that path is a 404
        self.webcredentials = [a.strip() for a in (env.get("NOGON_LOGIN_APPLE_WEBCREDENTIALS") or "").split(",")
                               if a.strip()]
        for a in self.webcredentials:
            if not APPLE_APP_ID.match(a):
                raise SystemExit("nogon-login: NOGON_LOGIN_APPLE_WEBCREDENTIALS: %r is not <team ID>.<bundle ID> "
                                 "(a 10-character team ID, then the app's bundle ID)" % a)
        self.cookie_domain = (env.get("MACHIYA_COOKIE_DOMAIN") or "").strip().lstrip(".")
        if "domain-cookie" in self.legacy and not self.cookie_domain:
            LOG("nogon-login: MACHIYA_COOKIE_DOMAIN is unset: the legacy machiya_sso stays on this host")
        self.db = (env.get("NOGON_LOGIN_DB") or "/data/hister-login.sqlite3").strip()
        self.prefs_db = prefs_path(env)
        self.bind = (env.get("NOGON_LOGIN_BIND") or "0.0.0.0").strip()
        self.port = int(env.get("NOGON_LOGIN_PORT") or 8080)
        self.internal_port = int(env.get("NOGON_LOGIN_INTERNAL_PORT") or 8081)
        self.providers = [p.strip().lower() for p in (env.get("NOGON_LOGIN_PROVIDERS") or "").split(",")
                          if p.strip()]
        self.oidc_label = (env.get("NOGON_LOGIN_OIDC_LABEL") or "Tailscale").strip()
        self.oauth(env)

    def oauth(self, env):
        """0.7.0: the OAuth server's settings. Off (oauth_port None) without NOGON_LOGIN_OAUTH_PORT; with it, a bad
        setting refuses to start: the issuer is the connector's own https origin (never http, even on a loopback host:
        the sign-in trip returns only to https addresses, nogonauth.safe_return), the resource an address on it, every
        redirect an exact https address, and the users named."""
        self.oauth_port, self.oauth_origin, self.oauth_resource = None, None, ""
        self.oauth_redirects, self.oauth_users = [], []
        raw = (env.get("NOGON_LOGIN_OAUTH_PORT") or "").strip()
        if not raw:
            return
        if not re.fullmatch(r"[0-9]{1,5}", raw):
            raise SystemExit("nogon-login: NOGON_LOGIN_OAUTH_PORT must be a port number")
        issuer = (env.get("NOGON_LOGIN_OAUTH_ISSUER") or "").strip().rstrip("/")
        origin = nogonauth.origin_of(issuer)
        if not origin or origin != issuer.lower() or not origin.startswith("https://"):
            raise SystemExit("nogon-login: NOGON_LOGIN_OAUTH_ISSUER must be the connector's own address, "
                             "https://host[:port] (no path)")
        if origin == self.origin or origin in self.proxied or origin in self.rooms.values():
            raise SystemExit("nogon-login: NOGON_LOGIN_OAUTH_ISSUER must be a host of its own, not Nogon's, a "
                             "room's or the hosted pages'")
        resource = (env.get("NOGON_LOGIN_OAUTH_RESOURCE") or "").strip()
        u = urlsplit(resource)
        if nogonauth.origin_of(resource) != origin or not u.path.startswith("/") or u.query or u.fragment \
                or "#" in resource or "?" in resource:
            raise SystemExit("nogon-login: NOGON_LOGIN_OAUTH_RESOURCE must be the connector's address on the "
                             "issuer's host, %s/mcp" % origin)
        redirects = [r.strip() for r in (env.get("NOGON_LOGIN_OAUTH_REDIRECTS") or "").split(",") if r.strip()]
        for r in redirects:
            p = urlsplit(r)
            if p.scheme != "https" or not p.hostname or "*" in r or p.fragment or "#" in r or "@" in p.netloc \
                    or any(ord(c) < 33 or ord(c) == 127 or c == "\\" for c in r):
                raise SystemExit("nogon-login: NOGON_LOGIN_OAUTH_REDIRECTS is a list of exact https addresses, "
                                 "not %r" % r)
        users = [x.strip() for x in (env.get("NOGON_LOGIN_OAUTH_USERS") or "").split(",") if x.strip()]
        if not users or "*" in users:
            raise SystemExit("nogon-login: NOGON_LOGIN_OAUTH_USERS names the Nogon users who may add a connector "
                             "(never *)")
        if not redirects:
            LOG("nogon-login: NOGON_LOGIN_OAUTH_REDIRECTS is empty: every registration is refused")
        self.oauth_port, self.oauth_origin, self.oauth_resource = int(raw), origin, resource
        self.oauth_redirects, self.oauth_users = redirects, users
        self.oauth_secure = True
        name = nogonauth.HOST_PREFIX + self.sso + "_oauth"
        self.oauth_cookie, self.oauth_state = name, name + "_state"
        p = urlsplit(origin)
        self.return_hosts = sorted(set(self.return_hosts) | {p.hostname + ("" if p.port in (None, 443)
                                                                            else ":%d" % p.port)})


def token_rooms(env):
    """{name: origin} a room token may be scoped to: MACHIYA_ROOMS (minus nogon, searxng and shiori: Shiori is a
    client; vaultkit reads a stored hister= as nogon) and NOGON_LOGIN_TOKEN_SERVICES (name=url, comma-separated: machiya-mcp, smallweb)."""
    out = {}
    for key, url in shell.rooms(env).items():
        o = nogonauth.origin_of(url)
        if o and key not in ("nogon", "searxng", "shiori"):
            out[key] = o
    for item in (env.get("NOGON_LOGIN_TOKEN_SERVICES") or "").split(","):
        key, _, url = item.strip().partition("=")
        o = nogonauth.origin_of(url.strip())
        if key.strip() and o:
            out[key.strip()] = o
    return out


def prefs_path(env):
    """NOGON_LOGIN_PREFS_DB, else prefs.sqlite3 beside NOGON_LOGIN_DB."""
    db = (env.get("NOGON_LOGIN_DB") or "/data/hister-login.sqlite3").strip()
    return (env.get("NOGON_LOGIN_PREFS_DB") or "").strip() or os.path.join(os.path.dirname(os.path.abspath(db)),
                                                                            "prefs.sqlite3")


def user_key(username):
    """The account's key in the prefs file: hi:<sha256(Nogon username)[:32]>, the rooms' own form (nogonauth's
    uid_for without a fallback login), so Kura's old rows carry over as they are."""
    return "hi:" + hashlib.sha256(username.encode("utf-8")).hexdigest()[:32]


# -- Nogon ----------------------------------------------------------------------------------------------------------

class Nogon:
    """The few calls the helper makes. Every one has a 2 s timeout; OSError means "no answer"."""

    def __init__(self, base, timeout=NOGON_TIMEOUT):
        u = urlsplit(base)
        self.host, self.port, self.timeout = u.hostname, u.port, timeout
        self.cls = http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection
        self.health_at, self.health_state = 0.0, "down"
        self.lock = threading.Lock()

    def request(self, method, path, headers=None, body=None):
        """-> (status, [(header, value)], body). OSError when Nogon didn't answer."""
        conn = self.cls(self.host, self.port, timeout=self.timeout)
        try:
            conn.request(method, path, body=body, headers=dict(headers or {}))
            resp = conn.getresponse()
            return resp.status, resp.getheaders(), resp.read(1 << 20)
        except (http.client.HTTPException, ValueError) as e:
            raise OSError(str(e))
        finally:
            conn.close()

    def profile(self, session=None, token=None):
        """-> ("ok", username, user_id) | ("out",) | ("off",) | ("down",). A bare 200 is never "signed in": with
        user_handling off Nogon answers 200 with an empty body to anyone."""
        headers = {"Accept": "application/json"}
        if session is not None:
            headers["Cookie"] = "%s=%s" % (NOGON_COOKIE, session)
        if token is not None:
            headers["X-Access-Token"] = token
        try:
            status, _, body = self.request("GET", "/api/profile", headers)
        except OSError:
            return ("down",)
        if status in (401, 403):
            return ("out",)
        if status != 200:
            return ("down",)
        try:
            data = json.loads(body) if body.strip() else None
        except ValueError:
            data = None
        if isinstance(data, dict) and isinstance(data.get("username"), str) and data["username"]:
            uid = data.get("user_id")
            return ("ok", data["username"], uid if isinstance(uid, int) else 0)
        return ("off",)

    def logout(self, session):
        """POST /api/logout with that session -> (ended, Set-Cookie values). Ended is also True when Nogon no longer
        knows the session (403): either way it is over."""
        try:
            status, headers, _ = self.request("POST", "/api/logout", {
                "Cookie": "%s=%s" % (NOGON_COOKIE, session), "Origin": "nogon://", "Content-Length": "0"}, b"")
        except OSError:
            return False, []
        return status in (200, 204, 401, 403), [v for k, v in headers if k.lower() == "set-cookie"]

    def health(self):
        """"ok" | "user-handling-off" | "down", cached HEALTH_TTL s: Nogon's /health, then an anonymous /api/profile
        (403 when users are on, 200 to anyone when they're off; neither creates a session row)."""
        with self.lock:
            if time.monotonic() - self.health_at < HEALTH_TTL:
                return self.health_state
        try:
            status, _, _ = self.request("GET", "/health")
            state = "down"
            if status == 200:
                state = {"out": "ok", "off": "user-handling-off"}.get(self.profile()[0], "down")
        except OSError:
            state = "down"
        with self.lock:
            if state != self.health_state:
                LOG("nogon-login: Nogon is %s" % state)
            self.health_at, self.health_state = time.monotonic(), state
        return state


# -- state -----------------------------------------------------------------------------------------------------------

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
  sid_hash TEXT PRIMARY KEY,
  hister_session TEXT NOT NULL,
  hister_hash TEXT NOT NULL,
  username TEXT NOT NULL DEFAULT '',
  user_id INTEGER NOT NULL DEFAULT 0,
  kind TEXT NOT NULL CHECK (kind IN ('browser', 'app')),
  label TEXT NOT NULL DEFAULT '',
  created_at INTEGER NOT NULL,
  last_seen INTEGER NOT NULL,
  verified_at INTEGER NOT NULL,
  expires_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS sessions_hister ON sessions (hister_hash);
CREATE TABLE IF NOT EXISTS pending_logout (
  hister_hash TEXT PRIMARY KEY,
  hister_session TEXT NOT NULL,
  since INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS room_sessions (
  rsid_hash TEXT PRIMARY KEY,
  parent TEXT NOT NULL,
  audience TEXT NOT NULL,
  created_at INTEGER NOT NULL,
  last_seen INTEGER NOT NULL,
  expires_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS room_sessions_parent ON room_sessions (parent);
CREATE TABLE IF NOT EXISTS codes (
  code_hash TEXT PRIMARY KEY,
  parent TEXT NOT NULL,
  audience TEXT NOT NULL,
  state TEXT NOT NULL,
  return_url TEXT NOT NULL,
  expires_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS tokens (
  token_hash TEXT PRIMARY KEY,
  username TEXT NOT NULL,
  user_id INTEGER NOT NULL DEFAULT 0,
  label TEXT NOT NULL,
  audiences TEXT NOT NULL,
  created_at INTEGER NOT NULL,
  last_used INTEGER NOT NULL DEFAULT 0,
  expires_at INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS ended (
  sid_hash TEXT PRIMARY KEY,
  at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS oauth_clients (
  client_id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  redirect_uris TEXT NOT NULL,
  created_at INTEGER NOT NULL,
  approved_at INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS oauth_codes (
  code_hash TEXT PRIMARY KEY,
  client_id TEXT NOT NULL,
  redirect_uri TEXT NOT NULL,
  challenge TEXT NOT NULL,
  resource TEXT NOT NULL,
  scope TEXT NOT NULL,
  username TEXT NOT NULL,
  user_id INTEGER NOT NULL DEFAULT 0,
  expires_at INTEGER NOT NULL,
  grant_id TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS oauth_grants (
  grant_id TEXT PRIMARY KEY,
  client_id TEXT NOT NULL,
  username TEXT NOT NULL,
  user_id INTEGER NOT NULL DEFAULT 0,
  scope TEXT NOT NULL,
  resource TEXT NOT NULL,
  refresh_hash TEXT NOT NULL,
  created_at INTEGER NOT NULL,
  last_used INTEGER NOT NULL,
  refresh_expires INTEGER NOT NULL,
  expires_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS oauth_grants_refresh ON oauth_grants (refresh_hash);
CREATE TABLE IF NOT EXISTS oauth_access (
  token_hash TEXT PRIMARY KEY,
  grant_id TEXT NOT NULL,
  expires_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS oauth_spent (
  refresh_hash TEXT PRIMARY KEY,
  grant_id TEXT NOT NULL,
  at INTEGER NOT NULL
);
"""
CODE_TTL = 60                           # a code's life: the browser is on its way back already
ROOM_SEEN_EVERY = 60

# 0.7.0: the OAuth server (NOGON_LOGIN_OAUTH_PORT). Its prefixes are new, so no other credential is ever read as one
CLIENT_PREFIX, OCODE_PREFIX, ACCESS_PREFIX, REFRESH_PREFIX = "mhk_", "mha_", "mho_", "mhf_"
CLIENT_RE = re.compile(r"mhk_[A-Za-z0-9_-]{22}\Z")     # a client_id: public, 16 random bytes
OCODE_RE = re.compile(r"mha_[A-Za-z0-9_-]{43}\Z")
ACCESS_RE = re.compile(r"mho_[A-Za-z0-9_-]{43}\Z")
REFRESH_RE = re.compile(r"mhf_[A-Za-z0-9_-]{43}\Z")
OAUTH_PREFIXES = (CLIENT_PREFIX, OCODE_PREFIX, ACCESS_PREFIX, REFRESH_PREFIX)
OAUTH_SCOPES = ("pages:read", "notes:read")
OAUTH_CALLBACK = "/oauth/callback"
OAUTH_CODE_TTL = 60
ACCESS_TTL = 3600
REFRESH_IDLE, REFRESH_MAX = 30 * 86400, 90 * 86400
OAUTH_SIGNIN_TTL = 3600                 # the connector host's own sign-in: long enough to say Allow, no longer
REGISTER_PER_HOUR = 10
UNUSED_CLIENT_TTL = 86400               # a client nobody ever allowed is forgotten after a day
OAUTH_ROOM = "mcp-public"              # the connector names itself so in X-Machiya-Room (it has no room session)
CHALLENGE_RE = re.compile(r"[A-Za-z0-9._~-]{43,128}\Z")    # RFC 7636: the verifier's alphabet and length


class Store:
    """The sessions table (an id's hash -> a Nogon session) and the Nogon sign-outs still to make."""

    def __init__(self, path):
        self.path = path
        if path != ":memory:":
            folder = os.path.dirname(os.path.abspath(path))
            os.makedirs(folder, mode=0o700, exist_ok=True)
            if not os.path.exists(path):
                os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
            os.chmod(path, 0o600)
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.Lock()
        with self.lock:
            # WAL lets the token CLI read while the server runs. Haiku's SQLite can't share WAL between
            # processes ("locking protocol" when the CLI opens a WAL file), so there it keeps the rollback journal.
            if path != ":memory:" and not sys.platform.startswith("haiku"):
                self.db.execute("PRAGMA journal_mode=WAL")
            self.db.execute("PRAGMA busy_timeout=3000")
            self.db.executescript(SCHEMA)
            self.db.execute("PRAGMA user_version=3")    # 2 (0.3.0): room sessions, codes, room tokens, ended;
            #                                             3 (0.7.0): the OAuth server's clients, codes and grants

    def q(self, sql, args=()):
        with self.lock:
            return self.db.execute(sql, args).fetchall()

    def create(self, hister_session, username, user_id, kind, label):
        sid = SID_PREFIX + b64e(secrets.token_bytes(32))
        t = now()
        self.q("INSERT INTO sessions VALUES (?,?,?,?,?,?,?,?,?,?,?)",
               (sha(sid), hister_session, sha(hister_session), username, user_id, kind, label[:80], t, t, t,
                t + SESSION_DAYS * 86400))
        return sid

    def get(self, sid):
        """The row of a live id, or None (an expired row is deleted on sight)."""
        if not isinstance(sid, str) or not SID_RE.match(sid):
            return None
        rows = self.q("SELECT rowid, * FROM sessions WHERE sid_hash = ?", (sha(sid),))
        if not rows:
            return None
        row = dict(rows[0])
        if row["expires_at"] <= now():
            self.drop_sid(row["sid_hash"])
            return None
        return row

    def verified(self, row, username, user_id):
        t = now()
        expires = min(t + SESSION_DAYS * 86400, row["created_at"] + CAP_DAYS * 86400)
        self.q("UPDATE sessions SET username = ?, user_id = ?, verified_at = ?, last_seen = ?, expires_at = ? "
               "WHERE sid_hash = ?", (username, user_id, t, t, expires, row["sid_hash"]))
        row.update(username=username, user_id=user_id, verified_at=t, last_seen=t, expires_at=expires)

    def seen(self, row):
        if now() - row["last_seen"] >= 60:
            self.q("UPDATE sessions SET last_seen = ? WHERE sid_hash = ?", (now(), row["sid_hash"]))

    def drop_hister(self, hister_hash, ended=False):
        """Delete every id on one Nogon session, with every room session and unused code made from them; `ended`: a
        deliberate sign-out, remembered (the ended table) so the browser isn't signed straight back in. -> how many
        ids."""
        with self.lock:
            hashes = [r[0] for r in self.db.execute("SELECT sid_hash FROM sessions WHERE hister_hash = ?",
                                                     (hister_hash,)).fetchall()]
            self._drop(hashes, ended)
            return len(hashes)

    def drop_sid(self, sid_hash, ended=False):
        with self.lock:
            self._drop([sid_hash], ended)

    def _drop(self, hashes, ended):
        """(lock held) the ids, their room sessions and codes; tombstones for a deliberate sign-out."""
        for h in hashes:
            self.db.execute("DELETE FROM room_sessions WHERE parent = ?", (h,))
            self.db.execute("DELETE FROM codes WHERE parent = ?", (h,))
            self.db.execute("DELETE FROM sessions WHERE sid_hash = ?", (h,))
            if ended:
                self.db.execute("INSERT OR REPLACE INTO ended VALUES (?, ?)", (h, now()))

    def by_hash(self, sid_hash):
        rows = self.q("SELECT rowid, * FROM sessions WHERE sid_hash = ?", (sid_hash,))
        if not rows:
            return None
        row = dict(rows[0])
        if row["expires_at"] <= now():
            self.drop_sid(row["sid_hash"])
            return None
        return row

    def was_ended(self, sid):
        """This id was signed out on purpose (within OUT_MAX_AGE)."""
        if not isinstance(sid, str) or not SID_RE.match(sid):
            return False
        return bool(self.q("SELECT 1 FROM ended WHERE sid_hash = ? AND at > ?", (sha(sid), now() - OUT_MAX_AGE)))

    # room sessions (0.3.0)

    def create_room(self, parent, audience, ttl=0):
        rsid = nogonauth.ROOM_PREFIX + b64e(secrets.token_bytes(32))
        t = now()
        expires = parent["created_at"] + CAP_DAYS * 86400
        if ttl:
            expires = min(expires, t + ttl)
        self.q("INSERT INTO room_sessions VALUES (?,?,?,?,?,?)", (sha(rsid), parent["sid_hash"], audience, t, t,
                                                                   expires))
        return rsid, max(expires - t, 60)

    def get_room(self, rsid):
        if not isinstance(rsid, str) or not nogonauth.RSID_RE.match(rsid):
            return None
        rows = self.q("SELECT * FROM room_sessions WHERE rsid_hash = ?", (sha(rsid),))
        if not rows:
            return None
        row = dict(rows[0])
        if row["expires_at"] <= now():
            self.q("DELETE FROM room_sessions WHERE rsid_hash = ?", (row["rsid_hash"],))
            return None
        if now() - row["last_seen"] >= ROOM_SEEN_EVERY:
            self.q("UPDATE room_sessions SET last_seen = ? WHERE rsid_hash = ?", (now(), row["rsid_hash"]))
        return row

    def rooms_of(self, parent_hash):
        return [r[0] for r in self.q("SELECT DISTINCT audience FROM room_sessions WHERE parent = ? AND expires_at > ? "
                                     "ORDER BY audience", (parent_hash, now()))]

    # codes (0.3.0): one use, CODE_TTL seconds

    def create_code(self, parent_hash, audience, state, return_url):
        code = nogonauth.CODE_PREFIX + b64e(secrets.token_bytes(32))
        self.q("INSERT INTO codes VALUES (?,?,?,?,?,?)", (sha(code), parent_hash, audience, state, return_url,
                                                           now() + CODE_TTL))
        return code

    def take_code(self, code):
        """The code's row, deleted in the same breath (a second redeem finds nothing); None when unknown or expired."""
        if not isinstance(code, str) or not nogonauth.CODE_RE.match(code):
            return None
        with self.lock:
            row = self.db.execute("SELECT * FROM codes WHERE code_hash = ?", (sha(code),)).fetchone()
            if row is None:
                return None
            self.db.execute("DELETE FROM codes WHERE code_hash = ?", (row["code_hash"],))
        row = dict(row)
        return row if row["expires_at"] > now() else None

    # room tokens (0.3.0): headless callers; only the hash is kept

    def add_token(self, value, username, label, audiences, days=0, user_id=0):
        t = now()
        self.q("INSERT INTO tokens VALUES (?,?,?,?,?,?,?,?)", (sha(value), username, user_id, label[:80],
                                                               ",".join(audiences), t, 0,
                                                               t + days * 86400 if days else 0))
        return sha(value)[:12]

    def get_token(self, value):
        if not isinstance(value, str) or not nogonauth.RTOKEN_RE.match(value):
            return None
        rows = self.q("SELECT * FROM tokens WHERE token_hash = ?", (sha(value),))
        if not rows:
            return None
        row = dict(rows[0])
        if row["expires_at"] and row["expires_at"] <= now():
            return None
        if now() - row["last_used"] >= ROOM_SEEN_EVERY:
            self.q("UPDATE tokens SET last_used = ? WHERE token_hash = ?", (now(), row["token_hash"]))
        row["audiences"] = [a for a in row["audiences"].split(",") if a]
        return row

    def tokens_of(self, username=None):
        sql, args = "SELECT * FROM tokens", ()
        if username is not None:
            sql, args = sql + " WHERE username = ?", (username,)
        out = []
        for r in self.q(sql + " ORDER BY created_at", args):
            r = dict(r)
            r["id"], r["audiences"] = r["token_hash"][:12], [a for a in r["audiences"].split(",") if a]
            out.append(r)
        return out

    def revoke_token(self, token_id, username=None):
        """Revoke by the id (the first 12 hex of the hash, as listed); -> how many (0 or 1)."""
        if not re.fullmatch(r"[0-9a-f]{12}", token_id or ""):
            return 0
        sql, args = "DELETE FROM tokens WHERE substr(token_hash, 1, 12) = ?", (token_id,)
        if username is not None:
            sql, args = sql + " AND username = ?", args + (username,)
        with self.lock:
            return self.db.execute(sql, args).rowcount

    # the OAuth server (0.7.0): clients by id (public), codes, grants and tokens only as hashes

    def add_client(self, name, redirect_uris):
        client_id = CLIENT_PREFIX + b64e(secrets.token_bytes(16))
        self.q("INSERT INTO oauth_clients VALUES (?,?,?,?,0)", (client_id, name, json.dumps(redirect_uris), now()))
        return client_id

    def client(self, client_id):
        if not isinstance(client_id, str) or not CLIENT_RE.match(client_id):
            return None
        rows = self.q("SELECT * FROM oauth_clients WHERE client_id = ?", (client_id,))
        if not rows:
            return None
        row = dict(rows[0])
        row["redirect_uris"] = json.loads(row["redirect_uris"])
        return row

    def clients_since(self, t):
        return self.q("SELECT count(*) FROM oauth_clients WHERE created_at > ?", (t,))[0][0]

    def create_ocode(self, client_id, redirect_uri, challenge, resource, scope, username, user_id):
        code = OCODE_PREFIX + b64e(secrets.token_bytes(32))
        self.q("INSERT INTO oauth_codes VALUES (?,?,?,?,?,?,?,?,?,'')", (
            sha(code), client_id, redirect_uri, challenge, resource, scope, username, user_id,
            now() + OAUTH_CODE_TTL))
        self.q("UPDATE oauth_clients SET approved_at = ? WHERE client_id = ?", (now(), client_id))
        return code

    def take_ocode(self, code):
        """The code's row, once. A code that comes back after it was spent revokes the grant it made (RFC 6749
        4.1.2: someone else has it); None then, and when unknown or expired."""
        if not isinstance(code, str) or not OCODE_RE.match(code):
            return None
        with self.lock:
            row = self.db.execute("SELECT * FROM oauth_codes WHERE code_hash = ?", (sha(code),)).fetchone()
            if row is None:
                return None
            row = dict(row)
            if row["grant_id"]:
                self._drop_grant(row["grant_id"])
                LOG("nogon-login: oauth: a spent code came back; its grant was revoked")
                return None
            self.db.execute("UPDATE oauth_codes SET grant_id = '-' WHERE code_hash = ?", (row["code_hash"],))
        return row if row["expires_at"] > now() else None

    def create_grant(self, code_row):
        """A spent code's grant: -> (access, refresh)."""
        grant_id = secrets.token_hex(8)
        refresh = REFRESH_PREFIX + b64e(secrets.token_bytes(32))
        t = now()
        self.q("INSERT INTO oauth_grants VALUES (?,?,?,?,?,?,?,?,?,?,?)", (
            grant_id, code_row["client_id"], code_row["username"], code_row["user_id"], code_row["scope"],
            code_row["resource"], sha(refresh), t, t, t + REFRESH_IDLE, t + REFRESH_MAX))
        self.q("UPDATE oauth_codes SET grant_id = ? WHERE code_hash = ?", (grant_id, code_row["code_hash"]))
        return self._access(grant_id), refresh

    def _access(self, grant_id):
        access = ACCESS_PREFIX + b64e(secrets.token_bytes(32))
        self.q("INSERT INTO oauth_access VALUES (?,?,?)", (sha(access), grant_id, now() + ACCESS_TTL))
        return access

    def grant(self, grant_id):
        rows = self.q("SELECT * FROM oauth_grants WHERE grant_id = ?", (grant_id,))
        return dict(rows[0]) if rows else None

    def rotate(self, refresh, client_id):
        """A refresh token for a new pair: -> ("ok", grant, access, refresh) | ("reused",) | ("bad",). The old one
        is spent; when a spent one comes back, the whole grant goes (OAuth 2.1 4.3.1: one of the two copies is
        someone else's)."""
        if not isinstance(refresh, str) or not REFRESH_RE.match(refresh):
            return ("bad",)
        h, t = sha(refresh), now()
        with self.lock:
            row = self.db.execute("SELECT * FROM oauth_grants WHERE refresh_hash = ?", (h,)).fetchone()
            if row is None:
                spent = self.db.execute("SELECT grant_id FROM oauth_spent WHERE refresh_hash = ?", (h,)).fetchone()
                if spent is None:
                    return ("bad",)
                self._drop_grant(spent[0])
                return ("reused",)
            row = dict(row)
            if row["client_id"] != client_id or row["refresh_expires"] <= t or row["expires_at"] <= t:
                return ("bad",)
            new = REFRESH_PREFIX + b64e(secrets.token_bytes(32))
            self.db.execute("INSERT OR REPLACE INTO oauth_spent VALUES (?,?,?)", (h, row["grant_id"], t))
            self.db.execute("UPDATE oauth_grants SET refresh_hash = ?, last_used = ?, refresh_expires = ? "
                            "WHERE grant_id = ?", (sha(new), t, min(t + REFRESH_IDLE, row["expires_at"]),
                                                   row["grant_id"]))
        return ("ok", row, self._access(row["grant_id"]), new)

    def get_access(self, access):
        """A live access token's grant (with its client), or None."""
        if not isinstance(access, str) or not ACCESS_RE.match(access):
            return None
        rows = self.q("SELECT g.*, a.expires_at AS access_expires FROM oauth_access a JOIN oauth_grants g "
                      "ON g.grant_id = a.grant_id WHERE a.token_hash = ?", (sha(access),))
        if not rows:
            return None
        row = dict(rows[0])
        if row["access_expires"] <= now() or row["expires_at"] <= now():
            return None
        if now() - row["last_used"] >= ROOM_SEEN_EVERY:
            self.q("UPDATE oauth_grants SET last_used = ? WHERE grant_id = ?", (now(), row["grant_id"]))
        return row

    def revoke_value(self, value):
        """POST /oauth/revoke: a refresh token ends its grant; an access token only itself."""
        if isinstance(value, str) and REFRESH_RE.match(value):
            rows = self.q("SELECT grant_id FROM oauth_grants WHERE refresh_hash = ?", (sha(value),))
            if rows:
                self.revoke_grant(rows[0][0])
        elif isinstance(value, str) and ACCESS_RE.match(value):
            self.q("DELETE FROM oauth_access WHERE token_hash = ?", (sha(value),))

    def revoke_grant(self, grant_id, username=None):
        """-> how many (0 or 1). With `username`, only that user's (the sessions page)."""
        with self.lock:
            if username is not None and not self.db.execute(
                    "SELECT 1 FROM oauth_grants WHERE grant_id = ? AND username = ?", (grant_id, username)).fetchone():
                return 0
            return self._drop_grant(grant_id)

    def _drop_grant(self, grant_id):
        """(lock held) a grant with its access tokens and spent refresh tokens."""
        self.db.execute("DELETE FROM oauth_access WHERE grant_id = ?", (grant_id,))
        self.db.execute("DELETE FROM oauth_spent WHERE grant_id = ?", (grant_id,))
        return self.db.execute("DELETE FROM oauth_grants WHERE grant_id = ?", (grant_id,)).rowcount

    def grants_of(self, username):
        return [dict(r) for r in self.q(
            "SELECT g.*, c.name, c.redirect_uris FROM oauth_grants g LEFT JOIN oauth_clients c "
            "ON c.client_id = g.client_id WHERE g.username = ? AND g.expires_at > ? ORDER BY g.created_at",
            (username, now()))]

    def of_user(self, user_id):
        return [dict(r) for r in self.q("SELECT rowid, * FROM sessions WHERE user_id = ? AND expires_at > ? "
                                        "ORDER BY last_seen DESC", (user_id, now()))]

    def by_rowid(self, rowid, user_id):
        rows = self.q("SELECT rowid, * FROM sessions WHERE rowid = ? AND user_id = ?", (rowid, user_id))
        return dict(rows[0]) if rows else None

    def cleanup(self):
        """Expired ids (with what was made from them), room sessions, codes, tokens and old tombstones."""
        t = now()
        with self.lock:
            n = self.db.execute("DELETE FROM sessions WHERE expires_at <= ?", (t,)).rowcount
            self.db.execute("DELETE FROM room_sessions WHERE expires_at <= ? OR parent NOT IN "
                            "(SELECT sid_hash FROM sessions)", (t,))
            self.db.execute("DELETE FROM codes WHERE expires_at <= ? OR parent NOT IN (SELECT sid_hash FROM sessions)",
                            (t,))
            self.db.execute("DELETE FROM tokens WHERE expires_at > 0 AND expires_at <= ?", (t,))
            self.db.execute("DELETE FROM ended WHERE at <= ?", (t - OUT_MAX_AGE,))
            # the OAuth server's: spent codes once they're too old to matter, dead tokens and grants, clients never
            # allowed after a day
            self.db.execute("DELETE FROM oauth_codes WHERE expires_at <= ?", (t - 86400,))
            self.db.execute("DELETE FROM oauth_access WHERE expires_at <= ?", (t,))
            for (gid,) in self.db.execute("SELECT grant_id FROM oauth_grants WHERE refresh_expires <= ? OR "
                                          "expires_at <= ?", (t, t)).fetchall():
                self._drop_grant(gid)
            self.db.execute("DELETE FROM oauth_clients WHERE approved_at = 0 AND created_at <= ? AND client_id NOT IN "
                            "(SELECT client_id FROM oauth_grants)", (t - UNUSED_CLIENT_TTL,))
            return n

    def count(self):
        return self.q("SELECT count(*) FROM sessions")[0][0]

    def pending_add(self, hister_session):
        self.q("INSERT OR IGNORE INTO pending_logout VALUES (?,?,?)", (sha(hister_session), hister_session, now()))

    def pending(self):
        return [dict(r) for r in self.q("SELECT * FROM pending_logout")]

    def pending_done(self, hister_hash):
        self.q("DELETE FROM pending_logout WHERE hister_hash = ?", (hister_hash,))


# -- the core --------------------------------------------------------------------------------------------------------

class Login:
    def __init__(self, settings, store=None, nogon=None, prefs=None):
        self.s = settings
        self.store = store or Store(settings.db)
        self.nogon = nogon or Nogon(settings.nogon_url)
        self.prefs = prefs or vprefs.Store(settings.prefs_db)
        self.tokens = {}                # sha(token) -> (expires, outcome)
        self.tokens_lock = threading.Lock()
        self.legacy_said = {}

    def who(self, kind, value, rooms=None):
        """A credential -> ("ok", username, kind) | ("out", reason) | ("off",) | ("down",): the same checks and the same
        kind as /v1/check (resolve)."""
        answer = self.resolve(kind, value, rooms)
        return ("ok", answer[1]["username"], answer[1]["kind"]) if answer[0] == "ok" else answer

    def resolve(self, kind, value, rooms=None):
        """One credential -> ("ok", info) | ("out", reason) | ("off",) | ("down",). info: username, user_id, kind
        (room | token | app | browser), room (a room session's origin), label, row (the helper session, when one).
        rooms: None for the helper's own callers (apps, its pages, the public prefs); else the asking room's origins
        (X-Machiya-Room; [] from a room too old to say), and then:
          - a room session (mhr_) must be one of those origins' (else "wrong-room"), and its helper session alive;
          - a room token (mht_) must name the room's own origin (the first);
          - a browser's helper id (the old shared-domain cookie) and Nogon's raw token only while
            NOGON_LOGIN_LEGACY allows them (else "legacy-off"); an app's id (mhs_, kind app) in every room;
          - an OAuth access token (mho_, 0.7.0) only from the connector itself (X-Machiya-Room: mcp-public), and
            nothing else from it; it never goes to Nogon. The OAuth server's other values (mhk_, mha_, mhf_) are never
            credentials.
          - a room session made for the connector's host (its sign-in, to say Allow) is good in no room."""
        if isinstance(value, str) and value.startswith(OAUTH_PREFIXES):
            return self.resolve_oauth(value, rooms) if value.startswith(ACCESS_PREFIX) else ("out", "signed-out")
        if rooms == [OAUTH_ROOM]:
            return ("out", "wrong-room")
        if kind == "sid" and isinstance(value, str) and value.startswith(nogonauth.ROOM_PREFIX):
            kind = "room"
        if kind == "sid" and isinstance(value, str) and value.startswith(nogonauth.RTOKEN_PREFIX):
            kind = "rtoken"
        if kind == "room":
            room = self.store.get_room(value)
            if room is None:
                return ("out", "signed-out")
            if room["audience"] == self.s.oauth_origin or rooms is not None and room["audience"] not in rooms:
                return ("out", "wrong-room")
            parent = self.store.by_hash(room["parent"])
            if parent is None:
                return ("out", "signed-out")
            outcome, row = self.check_row(parent)
            if outcome != "ok":
                return (outcome, "signed-out") if outcome == "out" else (outcome,)
            return ("ok", {"username": row["username"], "user_id": row["user_id"], "kind": "room",
                           "room": room["audience"], "row": row, "via": "session"})
        if kind == "rtoken":
            tok = self.store.get_token(value)
            if tok is None:
                return ("out", "signed-out")
            if rooms is not None and (not rooms or rooms[0] not in tok["audiences"]):
                return ("out", "wrong-room")
            return ("ok", {"username": tok["username"], "user_id": tok["user_id"], "kind": "token",
                           "label": tok["label"], "via": "token"})
        if kind == "sid":
            outcome, row = self.check_sid(value)
            if outcome != "ok":
                return (outcome, "signed-out") if outcome == "out" else (outcome,)
            if rooms is not None and row["kind"] == "browser" and "domain-cookie" not in self.s.legacy:
                return ("out", "legacy-off")
            if rooms is not None and row["kind"] == "browser":
                self.legacy_seen("the shared-domain cookie", rooms)
            return ("ok", {"username": row["username"], "user_id": row["user_id"], "kind": row["kind"], "row": row,
                           "via": "session"})
        if rooms is not None and "nogon-token" not in self.s.legacy:
            return ("out", "legacy-off")
        answer = self.check_token(value)
        if answer[0] != "ok":
            return (answer[0], "signed-out") if answer[0] == "out" else answer
        if rooms is not None:
            self.legacy_seen("Nogon's raw token", rooms)
        return ("ok", {"username": answer[1], "user_id": answer[2], "kind": "hister-token", "via": "token"})

    def resolve_oauth(self, value, rooms):
        """An access token (mho_) asked about by the connector: ("ok", info with its scopes, resource and client) or
        ("out", reason). A user since taken out of NOGON_LOGIN_OAUTH_USERS is out at once."""
        if self.s.oauth_port is None or rooms != [OAUTH_ROOM]:
            return ("out", "wrong-room")
        row = self.store.get_access(value)
        if row is None:
            return ("out", "signed-out")
        if row["username"] not in self.s.oauth_users:
            return ("out", "not-allowed")
        return ("ok", {"username": row["username"], "user_id": row["user_id"], "kind": "oauth", "via": "oauth",
                       "scopes": row["scope"], "resource": row["resource"], "client_id": row["client_id"]})

    def oauth_signed_in(self, headers):
        """The connector host's sign-in cookie -> ("ok", helper row) | ("out", None) | ("down"/"off", None): a room
        session made for that host only, its helper session alive and checked as every room's is."""
        for value in nogonauth.NogonAuth.cookie_values(headers.get("Cookie"), self.s.oauth_cookie)[:4]:
            room = self.store.get_room(value)
            if room is None or room["audience"] != self.s.oauth_origin:
                continue
            parent = self.store.by_hash(room["parent"])
            if parent is None:
                continue
            outcome, row = self.check_row(parent)
            if outcome == "ok":
                row = dict(row, room_hash=room["rsid_hash"])
            return outcome, row
        return "out", None

    def legacy_seen(self, what, rooms):
        """Say (at most hourly per room and kind) that a room still got a legacy credential: the gate before
        NOGON_LOGIN_LEGACY=none is a quiet log."""
        key = (what, rooms[0] if rooms else "an old room")
        with self.tokens_lock:
            last = self.legacy_said.get(key, 0)
            if time.monotonic() - last < 3600:
                return
            self.legacy_said[key] = time.monotonic()
        LOG("nogon-login: legacy: %s from %s (NOGON_LOGIN_LEGACY)" % key)

    def shared_prefs(self, username):
        """The account's Shared settings for /v1/check (a fresh browser's first render); {} when the file fails."""
        try:
            return vprefs.shared_only(self.prefs.snapshot(user_key(username))[1])
        except (sqlite3.Error, OSError, vprefs.PrefsError):
            return {}

    # checks

    def check_sid(self, sid):
        """-> (outcome, row): outcome "ok" | "out" | "off" | "down"."""
        row = self.store.get(sid)
        if row is None:
            return "out", None
        return self.check_row(row)

    def check_row(self, row):
        """A live helper session's row, checked with Nogon when it was last checked VERIFY_TTL s ago or more."""
        if now() - row["verified_at"] < VERIFY_TTL:
            self.store.seen(row)
            return "ok", row
        answer = self.nogon.profile(session=row["hister_session"])
        if answer[0] == "ok":
            self.store.verified(row, answer[1], answer[2])
            return "ok", row
        if answer[0] == "out":          # signed out at Nogon (its UI, another sign-in, expiry): every id on it goes
            n = self.store.drop_hister(row["hister_hash"])
            LOG("nogon-login: a Nogon session ended; dropped %d id(s)" % n)
            return "out", None
        if answer[0] == "off":
            LOG("nogon-login: NOGON USER HANDLING IS OFF: /api/profile answers anyone; nobody is signed in")
        return answer[0], None

    def check_token(self, token):
        key = sha(token)
        with self.tokens_lock:
            hit = self.tokens.get(key)
            if hit and hit[0] > time.monotonic():
                return hit[1]
        answer = self.nogon.profile(token=token)
        ttl = {"ok": TOKEN_TTL_OK, "out": TOKEN_TTL_OUT}.get(answer[0])
        if ttl:
            with self.tokens_lock:
                if len(self.tokens) > 4096:
                    self.tokens.clear()
                self.tokens[key] = (time.monotonic() + ttl, answer)
        return answer

    def end_nogon(self, hister_session, ended=True):
        """Sign one Nogon session out and drop every id on it, and every room session and code made from them; with
        `ended` (a sign-out someone asked for) the ids are remembered, so a browser that comes back with one sees the
        page, not an automatic sign-in. -> Set-Cookie values from Nogon's logout. When Nogon can't be reached the
        ids still go (the rooms see 401 at once) and the logout is retried later."""
        n = self.store.drop_hister(sha(hister_session), ended=ended)
        ended, cookies = self.nogon.logout(hister_session)
        if not ended:
            self.store.pending_add(hister_session)
            LOG("nogon-login: Nogon unreachable at sign-out; dropped %d id(s), Nogon's logout queued" % n)
        return cookies

    def retry_pending(self):
        for p in self.store.pending():
            ended, _ = self.nogon.logout(p["hister_session"])
            if ended:
                self.store.pending_done(p["hister_hash"])

    # cookies

    def cookie(self, name, value, max_age, domain=False, path="/"):
        attrs = ["%s=%s" % (name, value), "Path=" + path, "HttpOnly", "SameSite=Lax", "Max-Age=%d" % max_age]
        if self.s.secure:
            attrs.append("Secure")
        if domain and self.s.cookie_domain:
            attrs.append("Domain=" + self.s.cookie_domain)
        return "; ".join(attrs)

    def sso_cookie(self, sid):
        """The helper's own session cookie: host-only (__Host-machiya_sso), plus, while NOGON_LOGIN_LEGACY has
        domain-cookie, the old copy on the shared domain for rooms that haven't moved to their own cookie yet."""
        out = [self.cookie(self.s.own, sid, CAP_DAYS * 86400)]
        if "domain-cookie" in self.s.legacy:
            out.append(self.cookie(self.s.sso, sid, CAP_DAYS * 86400, domain=True))
        return out

    def sso_clear(self):
        """Drop the helper's session cookie, and the legacy shared-domain one wherever it may be (always: harmless)."""
        out = [self.cookie(self.s.own, "", 0)]
        if self.s.cookie_domain:
            out.append(self.cookie(self.s.sso, "", 0, domain=True))
        if self.s.own != self.s.sso:
            out.append(self.cookie(self.s.sso, "", 0))
        return out

    def own_sid(self, headers):
        """The browser's helper id: the host-only cookie, else (legacy) the shared-domain one."""
        sid = sso_value(headers, self.s.own)
        if sid is None and "domain-cookie" in self.s.legacy and self.s.own != self.s.sso:
            sid = sso_value(headers, self.s.sso)
        return sid

    def browser(self, headers):
        """The browser signed in here, by its own cookie: (outcome, row) as check_sid. Only an id of kind browser counts
        (0.13.0): an app's id in that cookie is signed out. For the sessions page and the sign-in's shortcut."""
        row = self.store.get(self.own_sid(headers))
        if row is None or row["kind"] != "browser":
            return "out", None
        return self.check_row(row)

    def signed_out(self):
        """A deliberate sign-out: the marker that stops the automatic sign-in (?provider=) until the next sign-in.
        Host-only (0.3.0): the rooms keep their own, and the helper remembers ended ids itself (the ended table)."""
        return [self.cookie(self.s.out, "1", OUT_MAX_AGE)]

    def marker_clear(self):
        out = [self.cookie(self.s.out, "", 0)]
        if self.s.cookie_domain:
            out.append(self.cookie(self.s.legacy_out, "", 0, domain=True))
        return out

    def marked(self, headers):
        """The browser signed out on purpose, or the last automatic round trip failed: show the page. Also when its
        own cookie names an id that was signed out on purpose (a room's Sign Out can't set this host's marker)."""
        names = [self.s.out] + ([self.s.legacy_out] if "domain-cookie" in self.s.legacy else [])
        if any(nogonauth.NogonAuth.cookie_values(headers.get("Cookie"), n) for n in names):
            return True
        return self.store.was_ended(sso_value(headers, self.s.own) or sso_value(headers, self.s.sso))

    def return_cookie(self, ret, app, state=""):
        data = {"r": ret, "a": 1 if app else 0}
        if state:
            data["s"] = state
        value = b64e(json.dumps(data, separators=(",", ":")).encode())
        return self.cookie(self.s.return_cookie, value, RETURN_MAX_AGE)

    def return_clear(self):
        return self.cookie(self.s.return_cookie, "", 0)

    def read_return(self, cookie_header):
        """The remembered (return, app, state) from the return cookie, checked again now; (None, False, "") if none
        holds."""
        for value in nogonauth.NogonAuth.cookie_values(cookie_header, self.s.return_cookie)[:2]:
            try:
                data = json.loads(b64d(value))
                app = data.get("a") == 1
                ret = self.safe(data.get("r"), app)
                state = data.get("s") if isinstance(data.get("s"), str) and nogonauth.NONCE_RE.match(data["s"]) \
                    else ""
                if ret:
                    return ret, app, state
            except (ValueError, TypeError, AttributeError, UnicodeError):
                continue
        return None, False, ""

    def safe(self, ret, app=False):
        if app:     # 0.2.1 (sweep LEAD-3): exactly <scheme>://signed-in (HisterKit's callbackURL), no other path
            return ret if isinstance(ret, str) and ret in ("%s://signed-in" % s for s in self.s.app_schemes) else None
        return nogonauth.safe_return(ret, self.s.return_hosts, ())

    def finish(self, hister_session, answer, ret, app, headers, label="", state=""):
        """A good Nogon session: an id for it, and where to go. -> (location, cookies). For a room's address with a
        state (0.3.0) the way back is that room's /machiya/callback with a one-time code; without a state it is the
        address itself (the room then makes its own trip; a proxied origin goes through its /machiya/start)."""
        username, user_id = answer[1], answer[2]
        if app:
            sid = self.store.create(hister_session, username, user_id, "app", label or "Shiori app")
            # 0.10.0: "nogon" only (the rename's stage 3c; Shiori apps read it since 1.30.0)
            return ret + "#" + urlencode({"sid": sid, "nogon": hister_session}), []
        cookies, row = [], None
        names = [self.s.own] + ([self.s.sso] if "domain-cookie" in self.s.legacy and self.s.own != self.s.sso
                                else [])
        have = {n: nogonauth.NogonAuth.cookie_values(headers.get("Cookie"), n)[:4] for n in names}
        for value in [v for n in names for v in have[n]]:
            r = self.store.get(value)
            if r and r["hister_hash"] == sha(hister_session) and r["kind"] == "browser":
                row, sid = r, value     # this browser already holds an id for this session
                break
        if row is None:
            sid = self.store.create(hister_session, username, user_id, "browser", device_label(headers))
            row = self.store.get(sid)
            cookies += self.sso_cookie(sid)
        else:
            if sid not in have[self.s.own]:
                cookies.append(self.cookie(self.s.own, sid, CAP_DAYS * 86400))     # moved to the host-only cookie
            if "domain-cookie" in self.s.legacy and self.s.own != self.s.sso and sid not in have.get(self.s.sso, []):
                cookies.append(self.cookie(self.s.sso, sid, CAP_DAYS * 86400, domain=True))
        if self.marked(headers):                # signed in again: the automatic sign-in is back
            cookies += self.marker_clear()
        return self.way_back(row, ret, state), cookies

    def way_back(self, row, ret, state):
        """Where a signed-in browser goes: a room's callback with a code (a state came with it), a proxied origin's
        start (no state: the hosted pages make their trip there), the address itself, or Nogon's front page."""
        if not ret:
            return self.s.public_url + "/"
        origin = nogonauth.origin_of(ret)
        if not origin or origin == self.s.origin:
            return ret
        if state:
            code = self.store.create_code(row["sid_hash"], origin, state, ret)
            path = OAUTH_CALLBACK if origin == self.s.oauth_origin else nogonauth.CALLBACK_PATH
            return origin + path + "?" + urlencode({"code": code})
        if origin in self.s.proxied:
            return origin + "/machiya/start?" + urlencode({"return": ret})
        return ret

    def redeem(self, code, room, nonce):
        """A room trades a code (POST /v1/redeem, or the proxied origins' callback here): -> (status, JSON). The code
        is gone after this, good or not. It must be the asking room's (its origin), carry this browser's nonce (its
        SHA-256 is the state the trip started with), and its helper session must still be alive."""
        row = self.store.take_code(code)
        if row is None or not room or row["audience"] != room or not isinstance(nonce, str) \
                or not nogonauth.NONCE_RE.match(nonce) \
                or not secrets.compare_digest(nogonauth.state_hash(nonce), row["state"]):
            return 401, {"reason": "bad-code"}
        parent = self.store.by_hash(row["parent"])
        if parent is None:
            return 401, {"reason": "bad-code"}
        outcome, parent = self.check_row(parent)
        if outcome == "out" or parent is None and outcome == "ok":
            return 401, {"reason": "bad-code"}
        if outcome != "ok":
            return 503, {"reason": "user-handling-off" if outcome == "off" else "hister-unavailable"}
        rsid, max_age = self.store.create_room(parent, room, OAUTH_SIGNIN_TTL if room == self.s.oauth_origin else 0)
        return 200, {"session": rsid, "return": row["return_url"], "username": parent["username"],
                     "user_id": parent["user_id"], "max_age": max_age, "prefs": self.shared_prefs(parent["username"])}


def device_label(headers):
    ua = headers.get("User-Agent") or ""
    browser = next((b for k, b in (("Edg/", "Edge"), ("Firefox/", "Firefox"), ("Chrome/", "Chrome"),
                                   ("Safari/", "Safari")) if k in ua), "Browser")
    device = next((d for k, d in (("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"),
                                  ("Macintosh", "Mac"), ("Windows", "Windows"), ("Linux", "Linux")) if k in ua), "")
    return browser + (" on " + device if device else "")


def nogon_cookie(headers):
    for value in nogonauth.NogonAuth.cookie_values(headers.get("Cookie"), NOGON_COOKIE)[:4]:
        if NOGON_SESSION_RE.match(value):
            return value
    return None


def sso_value(headers, name=SSO):
    for value in nogonauth.NogonAuth.cookie_values(headers.get("Cookie"), name)[:4]:
        if SID_RE.match(value):
            return value
    return None


# -- pages -----------------------------------------------------------------------------------------------------------

PAGE_HEADERS = [
    ("Content-Type", "text/html; charset=utf-8"), ("Cache-Control", "no-store"), ("X-Frame-Options", "DENY"),
    ("X-Content-Type-Options", "nosniff"), ("Referrer-Policy", "same-origin"),
    ("Content-Security-Policy", "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
                                "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'"),
]
JSON_HEADERS = [("Content-Type", "application/json"), ("Cache-Control", "no-store"),
                ("X-Content-Type-Options", "nosniff")]
STATIC = {
    "machiya.css": (os.path.join(shell.UI_DIR, "machiya.css"), "text/css; charset=utf-8"),
    "machiya.js": (os.path.join(shell.UI_DIR, "machiya.js"), "text/javascript; charset=utf-8"),
    "signin.js": (os.path.join(HERE, "static", "signin.js"), "text/javascript; charset=utf-8"),
    "icons/hister.svg": (os.path.join(HERE, "static", "hister.svg"), "image/svg+xml"),
    # the page shell's tab and home-screen icons for the "machiya" room these pages wear (vaultkit 0.26.1: <room>-small.svg,
    # <room>.ico, <room>-apple-180.png; the copies come from machiya's icons/)
    "icons/machiya-small.svg": (os.path.join(HERE, "static", "icons", "machiya-small.svg"), "image/svg+xml"),
    "icons/machiya.ico": (os.path.join(HERE, "static", "icons", "machiya.ico"), "image/x-icon"),
    "icons/machiya-apple-180.png": (os.path.join(HERE, "static", "icons", "machiya-apple-180.png"), "image/png"),
}
e = shell.e


def render(headers, title, body, scripts=()):
    ctx = shell.prefs(headers.get("Cookie"))
    page = shell.page(ctx, "machiya", title, shell.header("machiya", [], "", {}, settings=False)
                      + body, links={}, manifest=False, scripts=scripts)
    return page.replace('"/static/', '"/machiya/static/').encode()


def signin_page(s, headers, ret, app, error="", state=""):
    nxt = "/machiya/signin?" + urlencode([("return", ret or "")] + ([("state", state)] if state else [])
                                         + ([("app", "1")] if app else []))
    oauth = ""
    if "oidc" in s.providers:
        oauth = ('<p class="actions"><a class="button" href="/api/oauth?provider=oidc">Sign in with %s</a></p>'
                 % e(s.oidc_label))
    alert = '<p class="signin-error" role="alert" data-error%s>%s</p>' % ("" if error else " hidden", e(error))
    target = signin_target(s, ret, app)
    heading = "Sign In to %s" % target if target else "Sign In"
    # No <form>, as Nogon's own sign-in page: the script reads the fields (ids, no names) on the button's click or
    # Enter and sends the password to Nogon's /api/login, so nothing on this page can post anything to the helper,
    # and a password manager's auto-submit (a form.submit() from its own script world, which no page script sees)
    # has no form to submit: it clicks the button or presses Enter, as on Nogon's page.
    body = (
        '<main class="signin"><h1>%s</h1>%s'
        '<div class="group" id="hister-signin" data-next="%s">'
        '<label class="item"><span>Name</span><input id="signin-username" required maxlength="64" autofocus '
        'autocomplete="username" autocapitalize="none" autocorrect="off" spellcheck="false"></label>'
        '<label class="item"><span>Password</span><input id="signin-password" type="password" required '
        'maxlength="1024" autocomplete="current-password"></label>'
        '<button type="button">Sign In</button></div>'
        '<div class="empty">%s</div>'
        '<p class="footnote">Sign in once for every app on this device, until you sign out.</p>'
        '<noscript><p class="signin-error">The password form needs JavaScript.</p></noscript>'
        '</main>'
    ) % (e(heading), alert, e(nxt), oauth)
    return render(headers, heading + " · Machiya", body, ["/static/signin.js?v=%s" % VERSION])


def signin_target(s, ret, app):
    """The app a sign-in returns to, by name, for the heading: an app's scheme (shiori:) is Shiori; else the room or
    hosted pages the return address belongs to; '' when unknown or none."""
    if not ret:
        return ""
    if app:
        return "Shiori"
    origin = nogonauth.origin_of(ret)
    if not origin:
        return ""
    for key, o in s.rooms.items():
        if o == origin:
            return ROOM_NAMES.get(key, key.capitalize())
    if origin in s.proxied:
        return "Shiori"
    if origin == s.oauth_origin:
        return "Add a Connector"
    return ""


def confirm_page(headers, ret, provider=""):
    """The app sign-in asked for by a navigation that wasn't the app's own web session (0.2.1, sweep LEAD-3): one
    same-origin POST finishes it; nothing is created or remembered until then."""
    fields = [("return", ret), ("app", "1")] + ([("provider", provider)] if provider else [])
    body = (
        '<main class="signin"><h1>Sign In to the App?</h1>'
        '<p>An app on this device (%s) wants to sign in to Nogon and Machiya as you. '
        'Continue only if you just started this.</p>'
        '<form class="group" method="post" action="/machiya/signin">%s<button type="submit">Continue</button></form>'
        '<p class="footnote">Didn\'t start a sign-in? Close this page.</p></main>'
    ) % (e(ret.split(":", 1)[0]), "".join('<input type="hidden" name="%s" value="%s">' % (e(k), e(v)) for k, v in fields))
    return render(headers, "Sign In to the App? · Machiya", body)


def message_page(headers, heading, text, actions=()):
    return render(headers, heading + " · Machiya", shell.message(heading, text, actions))


ROOM_NAMES = {"kura": "Kura", "niwa": "Niwa", "konbini": "Konbini", "machiya": "Machiya", "shiori": "Shiori",
              "machiya-mcp": "machiya-mcp", "smallweb": "smallweb"}


def room_name(s, origin):
    """An origin as the sessions page names it: the room (from MACHIYA_ROOMS), the hosted pages, or its host."""
    for key, o in s.rooms.items():
        if o == origin:
            return ROOM_NAMES.get(key, key.capitalize())
    if origin in s.proxied:
        return "Shiori (%s)" % urlsplit(origin).hostname.split(".")[0]
    if origin == s.oauth_origin:
        return "Connector sign-in"
    return urlsplit(origin).netloc or origin


IDLE_AFTER = 7 * 86400     # the sessions page folds away a session not seen for a week, and a token unused after a week


def idle_session(row, me, at=None):
    """A session the sessions page folds away: not seen for IDLE_AFTER, and not this device's."""
    return (at or now()) - row["last_seen"] >= IDLE_AFTER and row["hister_hash"] != me["hister_hash"]


def idle_token(tok, at=None):
    """A room token never used in the IDLE_AFTER since it was made."""
    return not tok["last_used"] and (at or now()) - tok["created_at"] >= IDLE_AFTER


def days_ago(t, at=None):
    days = ((at or now()) - t) // 86400
    return "today" if days < 1 else "yesterday" if days < 2 else "%d days ago" % days


def folded(heading, noun, items, last="", note=""):
    """A section folded shut (works without JavaScript): its heading, a summary with the count, the rows inside."""
    if not items:
        return ""
    return ('<h2>%s</h2><details class="group"><summary class="item"><span>%d %s</span><small class="value">Show'
            '</small></summary>%s%s</details>%s' % (heading, len(items), noun if len(items) > 1 else noun[:-1],
                                                    "".join(items), last, note))


def connectors_section(s, grants, at=None):
    """The sessions page's Connectors (0.7.0): each app allowed through the OAuth server, with Revoke."""
    if s.oauth_port is None:
        return ""
    items = []
    for g in grants:
        try:
            host = urlsplit(json.loads(g["redirect_uris"] or "[]")[0]).hostname or "?"
        except (ValueError, IndexError, TypeError):
            host = "?"
        items.append(
            '<div class="item"><span>%s<br><small class="value">returns to %s · %s · allowed %s · last used %s</small>'
            '</span><form method="post" action="/machiya/sessions"><input type="hidden" name="grant" value="%s">'
            '<button type="submit" name="do" value="connector-revoke">Revoke</button></form></div>'
            % (e(g["name"] or "An app"), e(host), e(scope_words(g["scope"])),
               e(time.strftime("%Y-%m-%d", time.gmtime(g["created_at"]))), days_ago(g["last_used"], at),
               e(g["grant_id"])))
    return ('<h2>Connectors</h2><div class="group">%s</div><p class="footnote">Apps you allowed to read your saved '
            'pages and notes through %s. Revoke one and it stops within a minute.</p>'
            % ("".join(items) or '<div class="item"><span>None</span></div>', e(urlsplit(s.oauth_origin).hostname)))


def scope_words(scope):
    words = {"pages:read": "reads saved pages", "notes:read": "reads notes"}
    return ", ".join(words.get(x, x) for x in scope.split())


def sessions_page(s, headers, me, rows, done="", tokens=(), new_token=None, grants=()):
    at = now()
    active, idle = [], []
    for r in rows:      # newest first (of_user)
        this = r["sid_hash"] == me["sid_hash"]
        when = time.strftime("%Y-%m-%d %H:%M", time.gmtime(r["last_seen"]))
        rooms = ", ".join(room_name(s, o) for o in r.get("rooms") or ())
        (idle if idle_session(r, me, at) else active).append(
            '<div class="item"><span>%s<br><small class="value">%s · last seen %s UTC (%s)%s%s</small></span>'
            '<form method="post" action="/machiya/sessions"><input type="hidden" name="id" value="%d">'
            '<button type="submit" name="do" value="one">Sign&nbsp;Out</button></form></div>'
            % (e(r["label"] or r["kind"]), "app" if r["kind"] == "app" else "browser", e(when),
               days_ago(r["last_seen"], at), " · this device" if this else "", (" · " + e(rooms)) if rooms else "",
               r["rowid"]))
    note = '<div class="machiya-banner" role="status">%s</div>' % e(done) if done else ""
    used, unused = [], []
    for t in sorted(tokens, key=lambda t: (t["last_used"], t["created_at"]), reverse=True):
        when = ("last used " + days_ago(t["last_used"], at)) if t["last_used"] else "never used"
        (unused if idle_token(t, at) else used).append(
            '<div class="item"><span>%s<br><small class="value">%s · made %s · %s · id %s</small></span>'
            '<form method="post" action="/machiya/sessions"><input type="hidden" name="token" value="%s">'
            '<button type="submit" name="do" value="token-revoke">Revoke</button></form></div>'
            % (e(t["label"]), e(", ".join(room_name(s, o) for o in t["audiences"])),
               e(time.strftime("%Y-%m-%d", time.gmtime(t["created_at"]))), e(when), e(t["id"]), e(t["id"])))
    # a new token goes at the top of the page, where the answer opens: it is shown this once
    shown = ""
    if new_token and new_token.get("value"):
        shown = ('<div class="machiya-banner" role="status">New token for %s. Copy it now: it isn&#x27;t shown '
                 'again.<br><code class="token-value">%s</code></div>' % (e(new_token["label"]), e(new_token["value"])))
    elif new_token and new_token.get("error"):
        shown = '<p class="signin-error" role="alert">%s</p>' % e(new_token["error"])
    boxes = "".join('<label class="item"><span>%s</span><input type="checkbox" name="room" value="%s"></label>'
                    % (e(ROOM_NAMES.get(k, k.capitalize())), e(k)) for k in sorted(s.rooms))
    idle_out = ('<div class="item"><span>All Idle Sessions</span><form method="post" action="/machiya/sessions">'
                '<button type="submit" name="do" value="idle">Sign&nbsp;Out Idle</button></form></div>')
    body = (
        '<main class="settings sessions"><h1 class="sechead">Signed In as %s</h1>%s%s'
        '<h2>Sessions</h2><div class="group">%s<div class="item"><span>All Sessions</span>'
        '<form method="post" action="/machiya/sessions"><button type="submit" name="do" value="all">'
        'Sign&nbsp;Out Everywhere</button></form></div></div>'
        '<p class="footnote">Sign out a session here and every app ends it within a minute.</p>%s%s'
        '<h2>Room Tokens</h2><div class="group">%s</div>'
        '<p class="footnote">For scripts and agents. A token opens only the apps you check, never Nogon.</p>%s'
        '<h2>New Token</h2><form class="group" method="post" action="/machiya/sessions">'
        '<label class="item"><span>Name</span><input name="label" required maxlength="80" '
        'placeholder="pm on the laptop"></label>%s'
        '<div class="item"><span></span><button type="submit" name="do" value="token-new">New Token</button></div>'
        '</form>'
        '</main>'
    ) % (e(me["username"]), shown, note, "".join(active),
         folded("Idle a Week or More", "Sessions", idle, idle_out,
                '<p class="footnote">Not seen for a week. Each ends by itself 30 days after it was last seen.</p>'),
         connectors_section(s, grants, at),
         "".join(used) or '<div class="item"><span>None</span></div>',
         folded("Never Used", "Tokens", unused, "",
                '<p class="footnote">Made over a week ago and never used: revoke one if nothing needs it.</p>'),
         boxes)
    return render(headers, "Sessions · Machiya", body)


# -- HTTP ------------------------------------------------------------------------------------------------------------

class Handler(http.server.BaseHTTPRequestHandler):
    server_version = "nogon-login/" + VERSION
    protocol_version = "HTTP/1.1"
    login = None                        # set on the subclass
    _body_read = False                  # this request's body was read in full (reset per request)

    def handle_one_request(self):
        """Every request starts afresh (0.1.2). HTTP/1.1 keeps a connection, and one handler, for many requests, and
        Tailscale Serve sends different people's requests down the same connection: nothing from the last request may
        decide this one. A body this request didn't read would be parsed as the NEXT request on the connection (one
        smuggled past Serve, with headers Serve never saw), so the connection closes instead."""
        self._body_read = False
        super().handle_one_request()
        if not self.close_connection and self.unread_body():
            self.close_connection = True

    def unread_body(self):
        headers = getattr(self, "headers", None)
        if headers is None or self._body_read:
            return False
        lengths = headers.get_all("Content-Length") or []
        return headers.get("Transfer-Encoding") is not None or any(v.strip() != "0" for v in lengths)

    def end_headers(self):
        if not self.close_connection and self.unread_body():
            self.send_header("Connection", "close")     # sets close_connection: the unread bytes go with it
        super().end_headers()

    def log_message(self, fmt, *args):          # the path only: queries carry return addresses and OAuth codes
        LOG("%s %s %s" % (self.command, urlsplit(self.path).path[:120], args[1] if len(args) > 1 else ""))

    def send(self, status, headers, body=b""):
        self.send_response(status)
        for k, v in headers:
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def json(self, status, data, extra=()):
        self.send(status, JSON_HEADERS + list(extra), json.dumps(data).encode())

    def page(self, status, body, extra=()):
        self.send(status, PAGE_HEADERS + list(extra), body)

    def redirect(self, location, cookies=(), status=303):
        self.send(status, [("Location", location), ("Cache-Control", "no-store")]
                  + [("Set-Cookie", c) for c in cookies])

    def body(self):
        data = vsignin.read_body(self.headers, self.rfile, MAX_BODY)
        if data is None:
            self.close_connection = True
        else:
            self._body_read = True
        return data

    def query(self):
        try:
            return {k: v[0] for k, v in parse_qs(urlsplit(self.path).query, max_num_fields=8).items()}
        except ValueError:
            return {}

    def guard(self, fn):
        try:
            fn()
        except Exception as ex:             # never a traceback to a client
            LOG("nogon-login: %s on %s %s" % (type(ex).__name__, self.command, urlsplit(self.path).path))
            try:
                self.json(500, {"error": "internal error"})
            except OSError:
                pass

    def reply(self, answer):
        status, headers, body = answer
        self.send(status, headers, body)

    def prefs_for(self, kind, value, cookie=False, rooms=None, origins=None):
        """GET/PUT of the account's settings (docs/contracts/prefs.md) for one credential: the key is only ever the
        user that credential proves (resolved as /v1/check does; `rooms`: the asking room's origins, None for the
        helper's own callers). A PUT carried by a cookie must come from `origins` (default: the return hosts' pages).
        Through a room only a browser's session writes (0.13.0, WRITERS); a token or an app there reads. Values are
        never logged."""
        lg = self.login
        if self.command == "PUT":
            body = vsignin.read_body(self.headers, self.rfile, vprefs.MAX_BODY)
            if body is None:
                self.close_connection = True
                return self.json(413, {"error": "request body too large"})
            self._body_read = True
        elif self.command not in ("GET", "HEAD"):
            return self.json(405, {"error": "GET or PUT"}, [("Allow", "GET, PUT")])
        if isinstance(value, str) and value.startswith(OAUTH_PREFIXES):     # a connector reads pages and notes only
            return self.json(401, {"error": "sign in", "signin": lg.s.public_url + "/machiya/signin"})
        who = lg.who(kind, value, rooms)
        if who[0] == "out":
            return self.json(401, {"error": "sign in", "signin": lg.s.public_url + "/machiya/signin",
                                   "reason": who[1] if len(who) > 1 else "signed-out"})
        if who[0] != "ok":
            return self.json(503, {"error": "preferences unavailable",
                                   "reason": "user-handling-off" if who[0] == "off" else "hister-unavailable"})
        if self.command == "PUT" and rooms is not None and who[2] not in WRITERS:
            LOG("nogon-login: prefs write refused via room %s kind=%s" % (rooms[0] if rooms else "-", who[2]))
            return self.json(403, {"error": "only a browser's sign-in can change settings through a room",
                                   "reason": "read-only"})
        key = user_key(who[1])
        try:
            if self.command != "PUT":
                rev, values, updated = lg.prefs.snapshot(key)
                if vprefs.matches(self.headers.get("If-None-Match"), rev):
                    return self.reply(vsignin.not_modified(rev))
                return self.reply(vsignin.prefs_answer(200, rev, values, updated))
            if cookie and not vsignin.same_origin(self.headers, lg.s.secure, origins or self.prefs_origins()):
                return self.json(403, {"error": "cross-site write refused"})
            changes, refused = vsignin.parse_put(self.headers, body)
            if refused:
                return self.reply(refused)
            before = lg.prefs.snapshot(key)
            try:
                after = lg.prefs.write(key, changes)
            except vprefs.PrefsError as ex:
                return self.json(400, {"error": str(ex)})
            self.log_prefs_write(kind, cookie, rooms, origins, changes, before, after, who[2])
            return self.reply(vsignin.prefs_answer(200, *after))
        except (sqlite3.Error, OSError) as ex:
            LOG("nogon-login: the prefs file failed: %s" % type(ex).__name__)
            return self.json(503, {"error": "preferences unavailable"})

    def log_prefs_write(self, kind, cookie, rooms, origins, changes, before, after, said):
        """One line per prefs PUT: who wrote (the room, the hosted pages' host or how the credential came; what kind it
        is, as /v1/check says it (`said`, 0.13.0), never the credential; and the client's User-Agent), the keys sent
        and the keys whose value changed, and the rev. Key names only, never values: enough to tell which client keeps
        writing a setting back."""
        if rooms is not None:                       # "-": a room too old to say which it is
            via = "room %s" % (rooms[0] if rooms else "-")
        elif cookie and origins:
            via = "pages " + origins[0]
        elif cookie:
            via = "browser cookie"
        else:
            via = {"sid": "app session", "rtoken": "room token"}.get(kind, "nogon token")
        changed = sorted(k for k in changes if before[1].get(k) != after[1].get(k))
        ua = "".join(c for c in (self.headers.get("User-Agent") or "-") if " " <= c <= "~")[:100]
        LOG("nogon-login: prefs write via %s kind=%s keys=%s changed=%s rev %s->%s ua=%s"
            % (via, said, ",".join(sorted(changes))[:200] or "-", ",".join(changed)[:200] or "-", before[0], after[0], ua))

    def prefs_origins(self):
        s = self.login.s
        return [s.public_url] + ["https://" + h for h in s.return_hosts]


class Internal(Handler):
    """:8081, the rooms and nginx only."""

    def do_GET(self):
        self.guard(self._get)

    def do_PUT(self):
        self.guard(self._put)

    def _put(self):
        if urlsplit(self.path).path != "/v1/prefs":
            return self.json(404, {"error": "not found"})
        self.internal_prefs()

    def rooms(self):
        """X-Machiya-Room: the asking room's origins (its own first; v0.22 rooms always say), [] from an older room
        or an unreadable header (then only legacy credentials can pass)."""
        values = self.headers.get_all("X-Machiya-Room") or []
        if len(values) == 1 and values[0].strip() == OAUTH_ROOM:
            return [OAUTH_ROOM]                     # the connector (0.7.0): by name, it has no origin of its own here
        return nogonauth.origins_header(values[0]) if len(values) == 1 else []

    def one_credential(self):
        """Exactly one of X-Machiya-Session (mhs_, mhr_, mht_) and X-Access-Token (Nogon's), once: (kind, value), or
        None (the caller answers 400)."""
        sid = self.headers.get_all("X-Machiya-Session") or []
        token = self.headers.get_all("X-Access-Token") or []
        if len(sid) + len(token) != 1:
            return None
        return ("sid", sid[0].strip()) if sid else ("token", token[0].strip())

    def internal_prefs(self):
        """GET/PUT /v1/prefs: a room's /api/prefs, with the caller's own credential (exactly one, as /v1/check)."""
        cred = self.one_credential()
        if cred is None:                            # a PUT's unread body closes the connection (end_headers)
            return self.json(400, {"reason": "one credential"})
        return self.prefs_for(cred[0], cred[1], rooms=self.rooms())

    def do_POST(self):
        self.guard(self._post)

    def _get(self):
        lg = self.login
        path = urlsplit(self.path).path
        if path == "/healthz":
            state = lg.nogon.health()
            ok = state == "ok"
            return self.json(200 if ok else 503, {"ok": ok, "nogon": state, "version": VERSION,
                                                  "sessions": lg.store.count()})
        if path == "/v1/check":
            cred = self.one_credential()
            if cred is None:
                return self.json(400, {"reason": "one credential"})
            answer = lg.resolve(cred[0], cred[1], self.rooms())
            if answer[0] == "ok":
                info = answer[1]
                if info["kind"] == "oauth":
                    return self.json(200, {k: info[k] for k in ("username", "user_id", "via", "kind", "scopes",
                                                                "resource", "client_id")})
                data = {"username": info["username"], "user_id": info["user_id"], "via": info["via"],
                        "kind": info["kind"], "room": info.get("room"), "prefs": lg.shared_prefs(info["username"])}
                if info["kind"] == "token":         # 0.13.0: the name the token was given, for the room's log
                    data["label"] = info["label"]
                return self.json(200, data)
            if answer[0] == "out":
                return self.json(401, {"reason": answer[1] if len(answer) > 1 else "signed-out"})
            return self.json(503, {"reason": "user-handling-off" if answer[0] == "off" else "hister-unavailable"})
        if path == "/v1/nginx":
            return self.nginx()
        if path == "/v1/prefs":
            return self.internal_prefs()
        self.json(404, {"error": "not found"})

    def nginx(self):
        """GET /v1/nginx (auth_request for the hosted pages): the hosted pages' room session (X-Machiya-Session, or
        their room cookie in Cookie) with X-Machiya-Room (their origin) -> 200 and X-Nogon-Cookie (and X-Nogon-User)
        for nginx's own hop to Nogon (0.9.0: no X-Nogon-* twins; shiori-web reads X-Nogon-Cookie since 1.29.1).
        0.5.0: only for an origin in NOGON_LOGIN_PROXIED_ORIGINS (that nginx is the one caller) and a room session
        made for that same origin; anything else (another room's session, an app's or a browser's helper id, an origin
        not in the list, none) is answered as signed out, 401."""
        lg = self.login
        rooms = self.rooms()
        origin = rooms[0] if rooms else None
        if origin not in lg.s.proxied:
            return self.send(401, [("Cache-Control", "no-store")])
        sid = (self.headers.get("X-Machiya-Session") or "").strip()
        if not sid:
            sid = next((v for v in nogonauth.NogonAuth.cookie_values(self.headers.get("Cookie"),
                                                                       lg.s.proxied_cookie)[:4]
                        if nogonauth.RSID_RE.match(v)), "")
        if not nogonauth.RSID_RE.match(sid):
            return self.send(401, [("Cache-Control", "no-store")])
        answer = lg.resolve("room", sid, [origin])
        info = answer[1] if answer[0] == "ok" else {}
        row = info.get("row") if info.get("room") == origin else None
        if row is not None:
            cookie = "%s=%s" % (NOGON_COOKIE, row["hister_session"])   # Nogon's own cookie is still named hister
            return self.send(200, [("X-Nogon-Cookie", cookie), ("X-Nogon-User", row["username"]),
                                   ("Cache-Control", "no-store")])
        return self.send(401 if answer[0] in ("out", "ok") else 503, [("Cache-Control", "no-store")])

    def _post(self):
        path = urlsplit(self.path).path
        if path == "/v1/redeem":
            return self.redeem()
        if path != "/v1/signout":
            return self.json(404, {"error": "not found"})
        self.body()
        lg = self.login
        value = (self.headers.get("X-Machiya-Session") or "").strip()
        if value.startswith(nogonauth.ROOM_PREFIX):
            room = lg.store.get_room(value)
            rooms = self.rooms()
            row = lg.store.by_hash(room["parent"]) if room and (not rooms or room["audience"] in rooms) else None
        else:
            row = lg.store.get(value)
        if row:
            lg.end_nogon(row["hister_session"])
        self.send(204, [("Cache-Control", "no-store")])

    def redeem(self):
        """POST /v1/redeem: a room trades the code its callback got (X-Machiya-Code), saying who it is
        (X-Machiya-Room: its own origin) and what this browser's nonce is (X-Machiya-State)."""
        if self.body() is None:
            return self.json(413, {"error": "request body too large"})
        rooms = self.rooms()
        status, data = self.login.redeem((self.headers.get("X-Machiya-Code") or "").strip(),
                                         rooms[0] if len(rooms) == 1 else None,
                                         (self.headers.get("X-Machiya-State") or "").strip())
        self.json(status, data)


class Public(Handler):
    """:8080, browsers and apps through Tailscale Serve: /machiya/… and /api/oauth/callback."""

    def do_GET(self):
        self.guard(self._get)

    def do_HEAD(self):
        self.guard(self._get)

    def do_POST(self):
        self.guard(self._post)

    def do_PUT(self):
        self.guard(self._put)

    def _put(self):
        if urlsplit(self.path).path != "/machiya/api/prefs":
            return self.json(404, {"error": "not found"})
        origin = self.request_origin()
        if origin in self.login.s.proxied:
            return self.proxied_prefs(origin)
        self.public_prefs()

    # -- the hosted pages' hosts (NOGON_LOGIN_PROXIED_ORIGINS): their nginx sends /machiya/… here with their Host

    def proxied_get(self, origin, path):
        """A proxied origin's GET: the helper is that origin's room ("shiori") for these paths only."""
        if path.startswith("/machiya/static/"):
            return self.static(path[len("/machiya/static/"):])
        if path == "/machiya/start":
            return self.proxied_start(origin)
        if path == "/machiya/callback":
            return self.proxied_callback(origin)
        if path == "/machiya/api/prefs":
            return self.proxied_prefs(origin)
        if path == "/machiya/signed-out":
            return self.page(200, message_page(self.headers, "Signed Out", "You're signed out of Nogon and every "
                                               "Machiya room on this device.",
                                               [("/machiya/start?return=%2F", "Sign In Again")]))
        self.page(404, message_page(self.headers, "Not Found", "There's nothing here.", [("/", "Go Back")]))

    def proxied_names(self):
        c = self.login.s.proxied_cookie
        return c, c + "_state", c + "_out"

    def proxied_start(self, origin):
        """GET /machiya/start?return=<page> on a hosted pages' host: a fresh nonce in that host's own state cookie,
        then the helper's sign-in with its SHA-256 (and the automatic provider, unless this host signed out on
        purpose). The helper sends a browser here when a hosted page's address came without a state."""
        lg = self.login
        _, state_name, out_name = self.proxied_names()
        q = self.query()
        ret = q.get("return") or "/"
        if ret.startswith("/") and not ret.startswith(("//", "/\\")):
            ret = origin + ret
        if nogonauth.origin_of(ret) != origin or not lg.safe(ret):
            ret = origin + "/"
        nonce = nogonauth.new_nonce()
        params = [("return", ret), ("state", nogonauth.state_hash(nonce))]
        marked = bool(nogonauth.NogonAuth.cookie_values(self.headers.get("Cookie"), out_name))
        if lg.s.auto_provider and lg.s.auto_provider in lg.s.providers and not marked:
            params += [("provider", lg.s.auto_provider), ("auto", "1")]
        self.redirect(lg.s.public_url + "/machiya/signin?" + urlencode(params),
                      [lg.cookie(state_name, nonce, nogonauth.STATE_MAX_AGE)], status=302)

    def proxied_callback(self, origin):
        """GET /machiya/callback?code=… on a hosted pages' host: the code traded here (as a room would at
        /v1/redeem), the room cookie set on that host, then the page."""
        lg = self.login
        name, state_name, out_name = self.proxied_names()
        code = self.query().get("code") or ""
        nonce = next((v for v in nogonauth.NogonAuth.cookie_values(self.headers.get("Cookie"), state_name)[:4]
                      if nogonauth.NONCE_RE.match(v)), "")
        status, data = lg.redeem(code, origin, nonce) if code and nonce else (401, {})
        done = [lg.cookie(state_name, "", 0)]
        if status == 200:
            ret = data["return"] if nogonauth.origin_of(data["return"]) == origin else origin + "/"
            cookies = [lg.cookie(name, data["session"], data["max_age"])] + done + [lg.cookie(out_name, "", 0)]
            return self.send(302, [("Location", ret), ("Cache-Control", "no-store"), ("Referrer-Policy", "no-referrer")]
                             + [("Set-Cookie", c) for c in cookies])
        if status == 503:
            return self.page(503, message_page(self.headers, "Sign-In Is Unavailable", "Nogon can't be reached right "
                                               "now. Try again in a minute.", [("/", "Try Again")]),
                             [("Set-Cookie", c) for c in done])
        self.page(401, message_page(self.headers, "Sign In", "That sign-in didn't finish. Sign in to continue.",
                                    [("/machiya/start?return=%2F", "Sign In")]), [("Set-Cookie", c) for c in done])

    def proxied_prefs(self, origin):
        name, _, _ = self.proxied_names()
        sid = next((v for v in nogonauth.NogonAuth.cookie_values(self.headers.get("Cookie"), name)[:4]
                    if nogonauth.RSID_RE.match(v)), "")
        if not sid:
            if self.command == "PUT":
                self.body()
            return self.json(401, {"error": "sign in", "signin": origin + "/machiya/start?return=%2F"})
        return self.prefs_for("room", sid, cookie=True, rooms=[origin], origins=[origin])

    def proxied_post(self, origin, path):
        """POST /machiya/signout on a hosted pages' host (same-origin): the browser's helper session ends (Nogon's,
        every room's), this host's cookie goes, and its marker stops the automatic sign-in from here."""
        lg = self.login
        if self.body() is None:
            return self.json(413, {"error": "request body too large"})
        if path != "/machiya/signout":
            return self.json(404, {"error": "not found"})
        if not vsignin.same_origin(self.headers, lg.s.secure, (origin,)):
            return self.page(403, message_page(self.headers, "Refused", "A sign-out must come from this page."))
        name, state_name, out_name = self.proxied_names()
        for value in nogonauth.NogonAuth.cookie_values(self.headers.get("Cookie"), name)[:4]:
            room = lg.store.get_room(value)
            parent = lg.store.by_hash(room["parent"]) if room and room["audience"] == origin else None
            if parent:
                lg.end_nogon(parent["hister_session"])
        self.redirect("/machiya/signed-out", [lg.cookie(name, "", 0), lg.cookie(state_name, "", 0),
                                              lg.cookie(out_name, "1", OUT_MAX_AGE)])

    def public_prefs(self):
        """GET/PUT /machiya/api/prefs: Shiori's apps (Authorization: Bearer mhs_…), extensions and scripts (a room
        token, Bearer mht_…, or a Nogon token: X-Access-Token or Bearer; this is Nogon's own host), the browser's
        own sign-in cookie (a PUT then needs an Origin among the return hosts), and the hosted pages through their
        nginx (proxied(): their room cookie). No CORS: no other site's page may read or write it."""
        auth = self.headers.get_all("Authorization") or []
        tok = self.headers.get_all("X-Access-Token") or []
        if len(auth) > 1 or len(tok) > 1 or (auth and tok):
            if self.command == "PUT":
                self.body()
            return self.json(400, {"error": "one credential"})
        refused = {"error": "sign in", "signin": self.login.s.public_url + "/machiya/signin"}
        if tok:
            value = tok[0].strip()
            if not nogonauth.TOKEN_RE.match(value):
                return self.json(401, refused)
            return self.prefs_for("token", value)
        if auth:
            scheme, _, value = auth[0].strip().partition(" ")
            value = value.strip()
            if scheme.lower() != "bearer" or not nogonauth.TOKEN_RE.match(value or " "):
                return self.json(401, refused)
            if value.startswith((SID_PREFIX, nogonauth.RTOKEN_PREFIX)):
                return self.prefs_for("sid" if value.startswith(SID_PREFIX) else "rtoken", value)
            return self.prefs_for("token", value)
        sid = self.login.own_sid(self.headers)
        if not sid:
            if self.command == "PUT":
                self.body()
            return self.json(401, refused)
        return self.prefs_for("sid", sid, cookie=True)

    def same_origin(self):
        return vsignin.same_origin(self.headers, self.login.s.secure, (self.login.s.public_url,))

    def request_origin(self):
        """The origin this request was made to, from Host: a proxied origin (the hosted pages, through their nginx,
        which passes Host on) or anything else (the helper's own host)."""
        host = (self.headers.get("Host") or "").strip()
        return nogonauth.origin_of(("https://" if self.login.s.secure else "http://") + host) if host else None

    def _get(self):
        lg, s = self.login, self.login.s
        path = urlsplit(self.path).path
        origin = self.request_origin()
        if origin in s.proxied:
            return self.proxied_get(origin, path)
        if path in ("/machiya", "/machiya/"):
            return self.redirect("/machiya/sessions")
        if path == "/machiya/healthz":         # the probe's: the helper's own health; Nogon's is its own probe's
            try:
                sessions = lg.store.count()
            except (sqlite3.Error, OSError) as ex:
                LOG("nogon-login: the state file failed: %s" % type(ex).__name__)
                return self.json(503, {"ok": False, "state": "error", "version": VERSION})
            health = lg.nogon.health()                 # "nogon" since 0.8.0; 0.9.0: no "hister" twin
            return self.json(200, {"ok": True, "nogon": health, "sessions": sessions,
                                   "version": VERSION})
        if path.startswith("/machiya/static/"):
            return self.static(path[len("/machiya/static/"):])
        if path == "/machiya/signin":
            return self.signin()
        if path == "/api/oauth/callback":
            return self.callback()
        if path == "/machiya/sessions":
            return self.sessions()
        if path == "/machiya/api/prefs":
            return self.public_prefs()
        if path == "/.well-known/apple-app-site-association":    # 0.11.0: the apps' password AutoFill, no sign-in
            if not s.webcredentials:
                return self.send(404, [("Content-Type", "text/plain")], b"not found\n")
            return self.json(200, {"webcredentials": {"apps": s.webcredentials}})
        if path == "/machiya/signed-out":
            return self.page(200, message_page(self.headers, "Signed Out", "You're signed out of Nogon and every "
                                               "Machiya room on this device.", [("/machiya/signin", "Sign In Again")]))
        self.page(404, message_page(self.headers, "Not Found", "There's nothing here.",
                                    [(s.public_url + "/", "Go to Nogon")]))

    def static(self, name):
        entry = STATIC.get(name)
        if not entry:
            return self.send(404, [("Content-Type", "text/plain")], b"not found\n")
        try:
            with open(entry[0], "rb") as f:
                data = f.read()
        except OSError:
            return self.send(404, [("Content-Type", "text/plain")], b"not found\n")
        self.send(200, [("Content-Type", entry[1]), ("Cache-Control", "public, max-age=86400"),
                        ("X-Content-Type-Options", "nosniff")], data)

    def signin(self, form=None):
        """GET /machiya/signin, or (form) the confirmed app sign-in's same-origin POST."""
        lg = self.login
        q = self.query() if form is None else form
        app = q.get("app") == "1"
        ret = lg.safe(q.get("return"), app)
        state = q.get("state") or ""
        state = state if not app and nogonauth.NONCE_RE.match(state) else ""   # a room's trip: a code goes back
        if q.get("return") and not ret:
            LOG("nogon-login: refused a return address (not an allowed host)")
        if app and not ret:
            return self.page(400, message_page(self.headers, "Can't Sign In", "This app's sign-in address isn't one "
                                               "Machiya knows."))
        if app and form is None and (self.headers.get("Sec-Fetch-Site") or "").strip().lower() not in ("none",
                                                                                                    "same-origin"):
            # not the app's own web session, nor this page: a cross-site link must never hand the app's scheme a
            # session (LEAD-3); confirm with a same-origin POST, creating and remembering nothing until then
            return self.page(200, confirm_page(self.headers, ret, (q.get("provider") or "").strip().lower()[:20]))
        session = nogon_cookie(self.headers)
        answer = lg.nogon.profile(session=session) if session else None
        if answer is None or answer[0] == "out":
            outcome, row = lg.browser(self.headers)     # this browser's helper id, when Nogon's own cookie is gone
            if outcome == "ok":
                session, answer = row["hister_session"], ("ok", row["username"], row["user_id"])
            elif outcome in ("down", "off"):
                return self.unavailable(outcome)
        if answer is not None and answer[0] == "ok":
            location, cookies = lg.finish(session, answer, ret, app, self.headers, state=state)
            cookies.append(lg.return_clear())
            return self.redirect(location, cookies)
        if answer is not None and answer[0] in ("down", "off"):
            return self.unavailable(answer[0])
        if answer is None and lg.nogon.health() != "ok":
            return self.unavailable(lg.nogon.health_state)
        cookies = [lg.return_cookie(ret, app, state)] if ret else [lg.return_clear()]
        marked = lg.marked(self.headers)
        if marked and lg.store.was_ended(lg.own_sid(self.headers) or sso_value(self.headers, lg.s.sso)):
            # a room's Sign Out ended this browser's id: remember it here, and drop the dead cookie
            cookies += lg.signed_out() + lg.sso_clear()
        provider = (q.get("provider") or "").strip().lower()
        # straight to that sign-in, the return cookie set as for the page: a tap on Shiori's "Sign In with Tailscale"
        # (provider=) always; a room's automatic sign-in (provider=…&auto=1, MACHIYA_SIGNIN_PROVIDER) unless the
        # browser signed out on purpose or the last round trip failed (the marker): then the page, never a loop
        if provider and provider in lg.s.providers and not (q.get("auto") == "1" and marked):
            return self.redirect("/api/oauth?provider=" + provider, cookies)
        self.page(200, signin_page(lg.s, self.headers, ret, app, state=state), [("Set-Cookie", c) for c in cookies])

    def unavailable(self, state):
        text = ("Nogon's user accounts are switched off, so nobody can sign in." if state == "user-handling-off"
                else "Nogon can't be reached right now. Try again in a minute.")
        self.page(503, message_page(self.headers, "Sign-In Is Unavailable", text, [(self.again(), "Try Again")]))

    def again(self):
        """This request's own path and query, for a Try Again link (0.2.1, sweep LEAD-6): never the raw target, which
        may be `//other.host/…` (routing reads only its path), and never a `//` or `/\\` path another site would be."""
        u = urlsplit(self.path)
        path = u.path if u.path.startswith("/") and u.path[1:2] not in ("/", "\\") else "/machiya/signin"
        return path + ("?" + u.query if u.query else "")

    def callback(self):
        """The OAuth callback shim: Nogon's own callback, unchanged, then an id for the new session and the way back
        to where the sign-in started (Nogon itself always goes to /)."""
        lg = self.login
        forward = {k: v for k, v in self.headers.items() if k.lower() in (
            "user-agent", "accept", "accept-language", "x-forwarded-for", "x-forwarded-proto", "x-forwarded-host",
            "sec-fetch-site", "sec-fetch-mode", "sec-fetch-dest")}
        session = nogon_cookie(self.headers)
        if session:
            forward["Cookie"] = "%s=%s" % (NOGON_COOKIE, session)
        try:
            status, headers, body = lg.nogon.request("GET", self.path, forward)
        except OSError:
            return self.unavailable("down")
        out = [(k, v) for k, v in headers if k.lower() not in ("content-length", "connection", "transfer-encoding",
                                                                 "keep-alive", "date", "server")]
        new = None
        for k, v in headers:
            if k.lower() == "set-cookie":
                name, _, rest = v.partition("=")
                value = rest.split(";", 1)[0].strip()
                if name.strip() == NOGON_COOKIE and NOGON_SESSION_RE.match(value) and "max-age=0" not in v.lower():
                    new = value
        if status in (302, 303) and new:
            answer = lg.nogon.profile(session=new)
            if answer[0] == "ok":
                ret, app, state = lg.read_return(self.headers.get("Cookie"))
                location, cookies = lg.finish(new, answer, ret, app, self.headers, state=state)
                if not ret:
                    location = dict((k.lower(), v) for k, v in out).get("location", location)
                out = [(k, v) for k, v in out if k.lower() != "location"] + [("Location", location)]
                out += [("Set-Cookie", c) for c in cookies + [lg.return_clear()]]
                return self.send(status, out, body)
        ret, app, state = lg.read_return(self.headers.get("Cookie"))
        if ret:     # a sign-in this helper started (a room's automatic one, a tap) that didn't finish: the page, with
            LOG("nogon-login: a sign-in through the provider didn't finish (Nogon answered %s)" % status)
            cookies = [v for k, v in out if k.lower() == "set-cookie"]          # Nogon's own, for its host
            cookies += [lg.return_clear(), lg.cookie(lg.s.out, "failed", FAILED_MAX_AGE)]
            return self.page(401, signin_page(lg.s, self.headers, ret, app, error="Sign in with %s didn't work. Try "
                                              "again, or sign in with your password." % lg.s.oidc_label, state=state),
                             [("Set-Cookie", c) for c in cookies])
        self.send(status, out, body)

    def sessions(self, new_token=None, status=200):
        lg = self.login
        outcome, row = lg.browser(self.headers)
        if outcome in ("down", "off"):
            return self.unavailable("user-handling-off" if outcome == "off" else "down")
        if outcome != "ok":
            return self.redirect("/machiya/signin?" + urlencode({"return": lg.s.public_url + "/machiya/sessions"}))
        done = {"one": "Signed that session out.", "token": "Revoked that token.",
                "idle": "Signed the idle sessions out.", "connector": "Revoked that connector."
                }.get(self.query().get("done"), "")
        rows = lg.store.of_user(row["user_id"])
        for r in rows:
            r["rooms"] = lg.store.rooms_of(r["sid_hash"])
        self.page(status, sessions_page(lg.s, self.headers, row, rows, done, lg.store.tokens_of(row["username"]),
                                        new_token, lg.store.grants_of(row["username"])))

    def _post(self):
        path = urlsplit(self.path).path
        origin = self.request_origin()
        if origin in self.login.s.proxied:
            return self.proxied_post(origin, path)
        if path == "/machiya/signin":
            return self.signin_post()
        if path == "/machiya/signout":
            return self.signout()
        if path == "/machiya/sessions":
            return self.revoke()
        if path == "/machiya/api/app-session":
            return self.app_session()
        self.json(404, {"error": "not found"})

    def signin_post(self):
        """POST /machiya/signin (0.2.1): the confirmation page's Continue for the app sign-in. Same-origin only; the app
        flow only (a browser's own sign-in is a GET)."""
        data = self.body()
        if data is None:
            return self.json(413, {"error": "request body too large"})
        if not self.same_origin():
            return self.page(403, message_page(self.headers, "Refused", "That must come from the sign-in page."))
        try:
            form = {k: v[0] for k, v in parse_qs(data.decode("utf-8"), max_num_fields=8).items()}
        except (ValueError, UnicodeError):
            return self.json(400, {"error": "unreadable form"})
        if form.get("app") != "1":
            # a password form posted here: the 0.4.0 page's direct submit (a cached copy; today's page has no form). It
            # carries no fields, so show the page again, same return address, with what to do
            q = self.query()
            ret = self.login.safe(q.get("return"), False)
            state = q.get("state") or ""
            state = state if nogonauth.NONCE_RE.match(state) else ""
            return self.page(200, signin_page(self.login.s, self.headers, ret, False, state=state,
                                              error="Press Sign In to finish signing in."))
        return self.signin(form)

    def signout(self):
        """POST /machiya/signout: a browser (same-origin, its machiya_sso and hister cookies) or an app
        (Authorization: Bearer mhs_…): Nogon's logout for the session, and every id on it gone."""
        lg = self.login
        data = self.body()
        if data is None:
            return self.json(413, {"error": "request body too large"})
        auth = (self.headers.get("Authorization") or "").strip()
        if auth.lower().startswith("bearer "):
            row = lg.store.get(auth[7:].strip())
            if row:
                lg.end_nogon(row["hister_session"])
            return self.send(204, [("Cache-Control", "no-store")])
        if not self.same_origin():
            return self.page(403, message_page(self.headers, "Refused", "A sign-out must come from this page."))
        cookies, ended = [], set()
        row = lg.store.get(lg.own_sid(self.headers))
        if row:
            cookies += lg.end_nogon(row["hister_session"])
            ended.add(row["hister_hash"])
        own = nogon_cookie(self.headers)
        if own and sha(own) not in ended:
            cookies += lg.end_nogon(own)
        cookies = [c for c in cookies if c.split("=", 1)[0].strip() == NOGON_COOKIE][:1] \
            or [lg.cookie(NOGON_COOKIE, "", 0)]
        self.redirect("/machiya/signed-out", lg.sso_clear() + lg.signed_out() + cookies)

    def revoke(self):
        lg = self.login
        data = self.body()
        if data is None:
            return self.json(413, {"error": "request body too large"})
        if not self.same_origin():
            return self.page(403, message_page(self.headers, "Refused", "That must come from the sessions page."))
        outcome, me = lg.browser(self.headers)
        if outcome != "ok":
            return self.redirect("/machiya/sessions")
        try:
            lists = parse_qs(data.decode("utf-8"), max_num_fields=24)
        except (ValueError, UnicodeError):
            return self.json(400, {"error": "unreadable form"})
        form = {k: v[0] for k, v in lists.items()}
        if form.get("do") == "token-new":
            return self.token_new(me, form.get("label", ""), lists.get("room", []))
        if form.get("do") == "token-revoke":
            lg.store.revoke_token(form.get("token", ""), me["username"])
            return self.redirect("/machiya/sessions?done=token")
        if form.get("do") == "connector-revoke":
            if lg.store.revoke_grant(form.get("grant", ""), me["username"]):
                LOG("nogon-login: oauth: a connector was revoked on the sessions page")
            return self.redirect("/machiya/sessions?done=connector")
        if form.get("do") == "idle":
            # every session folded under Idle: not this device's, and not one whose Nogon session another, live id
            # still uses
            rows = lg.store.of_user(me["user_id"])
            live = {r["hister_hash"] for r in rows if not idle_session(r, me)}
            ended = set()
            for r in rows:
                if r["hister_hash"] not in live and r["hister_hash"] not in ended:
                    ended.add(r["hister_hash"])
                    lg.end_nogon(r["hister_session"])
            return self.redirect("/machiya/sessions?done=idle")
        if form.get("do") == "all":
            seen = set()
            for r in lg.store.of_user(me["user_id"]):
                if r["hister_hash"] not in seen:
                    seen.add(r["hister_hash"])
                    lg.end_nogon(r["hister_session"])
            return self.redirect("/machiya/signed-out", lg.sso_clear() + lg.signed_out()
                                 + [lg.cookie(NOGON_COOKIE, "", 0)])
        try:
            target = lg.store.by_rowid(int(form.get("id", "")), me["user_id"])
        except ValueError:
            target = None
        if target:
            lg.end_nogon(target["hister_session"])
            if target["hister_hash"] == me["hister_hash"]:
                return self.redirect("/machiya/signed-out", lg.sso_clear() + lg.signed_out()
                                     + [lg.cookie(NOGON_COOKIE, "", 0)])
        self.redirect("/machiya/sessions?done=one")

    def token_new(self, me, label, rooms):
        """New Token on the sessions page: a room token (mht_) for the rooms ticked, shown once on the answer."""
        lg = self.login
        label = re.sub(r"[\x00-\x1f\x7f]", "", label).strip()[:80]
        audiences = [lg.s.rooms[r] for r in rooms if r in lg.s.rooms]
        if not label or not audiences:
            return self.sessions(new_token={"error": "Name the token and tick at least one room."}, status=400)
        value = nogonauth.RTOKEN_PREFIX + b64e(secrets.token_bytes(32))
        lg.store.add_token(value, me["username"], label, sorted(set(audiences)), user_id=me["user_id"])
        LOG("nogon-login: a room token was made on the sessions page (%s)" % ", ".join(sorted(set(rooms))))
        self.sessions(new_token={"value": value, "label": label})

    def app_session(self):
        """POST /machiya/api/app-session {"nogon": S, "label": "iPhone"}: an app that signed in to Nogon with a
        password trades its own Nogon session for an id (kind app). No cookie is involved. The old spelling
        {"hister": S} is no longer taken (0.10.0, the rename's stage 3c): Shiori sends "nogon" since 1.30.0."""
        lg = self.login
        data = self.body()
        if data is None:
            return self.json(413, {"error": "request body too large"})
        if (self.headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/json":
            return self.json(415, {"error": "send JSON"})
        try:
            req = json.loads(data)
            session, label = req.get("nogon"), req.get("label", "")     # 0.10.0: nogon only (stage 3c)
        except (ValueError, AttributeError):
            return self.json(400, {"error": "unreadable JSON"})
        if not isinstance(session, str) or not NOGON_SESSION_RE.match(session) or not isinstance(label, str):
            return self.json(400, {"error": "nogon must be a Nogon session"})
        answer = lg.nogon.profile(session=session)
        if answer[0] == "out":
            return self.json(401, {"error": "signed out"})
        if answer[0] != "ok":
            return self.json(503, {"error": "sign-in is unavailable"})
        sid = lg.store.create(session, answer[1], answer[2], "app", re.sub(r"[\x00-\x1f\x7f]", "", label)[:80]
                              or "Shiori app")
        self.json(200, {"sid": sid, "username": answer[1], "user_id": answer[2]})


# -- the OAuth server (0.7.0) ----------------------------------------------------------------------------------------

def oauth_render(headers, title, body):
    """A page on the connector's host: Funnel sends it only /oauth/…, so the shell's files come from /oauth/static/."""
    return render(headers, title, body).replace(b'"/machiya/static/', b'"/oauth/static/')


def oauth_message(headers, heading, text):
    return oauth_render(headers, heading + " · Machiya", shell.message(heading, text, ()))


def consent_page(s, headers, client, req, csrf):
    fields = [(k, req[k]) for k in ("client_id", "redirect_uri", "response_type", "code_challenge",
                                     "code_challenge_method", "scope", "state", "resource") if req.get(k)]
    hidden = "".join('<input type="hidden" name="%s" value="%s">' % (e(k), e(v)) for k, v in fields + [("csrf", csrf)])
    body = (
        '<main class="signin"><h1>Allow %s?</h1>'
        '<p>%s wants to %s, as you. It can&#x27;t change or save anything, and it never sees work or private '
        'vaults.</p><p>It will send you back to <strong>%s</strong>.</p>'
        '<form class="group" method="post" action="/oauth/authorize">%s'
        '<button type="submit" name="decision" value="allow">Allow</button> '
        '<button type="submit" name="decision" value="deny">Deny</button></form>'
        '<p class="footnote">Didn&#x27;t just add a connector? Deny. You can revoke it later on the sessions page.'
        '</p></main>'
    ) % (e(client["name"]), e(client["name"]), e(scope_words(req["scope"])),
         e(urlsplit(req["redirect_uri"]).hostname or ""), hidden)
    return oauth_render(headers, "Allow %s? · Machiya" % client["name"], body)


def clean_name(value):
    """A client's name as the consent page shows it: no control or direction characters, at most 80."""
    if not isinstance(value, str):
        return ""
    return re.sub(r"[\x00-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]", "", value).strip()[:80]


class OAuth(Handler):
    """The OAuth listener (NOGON_LOGIN_OAUTH_PORT): Funnel sends it /oauth/… and the metadata from the public
    internet. It answers only its own routes, and hands out nothing but its own codes and tokens: never a Nogon
    session or token, never a room session or room token."""

    def do_GET(self):
        self.guard(self._get)

    def do_HEAD(self):
        self.guard(self._get)

    def do_POST(self):
        self.guard(self._post)

    def issuer(self):
        return self.login.s.oauth_origin

    def oauth_cookie(self, name, value, max_age):
        attrs = ["%s=%s" % (name, value), "Path=/", "HttpOnly", "SameSite=Lax", "Max-Age=%d" % max_age]
        if self.login.s.oauth_secure:
            attrs.append("Secure")
        return "; ".join(attrs)

    def fail(self, status, error, text=""):
        """An OAuth error answer (RFC 6749 5.2) to a client, never a page."""
        extra = [("Pragma", "no-cache")]
        if status == 401:
            extra.append(("WWW-Authenticate", 'Basic realm="oauth"'))
        return self.json(status, dict({"error": error}, **({"error_description": text} if text else {})), extra)

    def _get(self):
        path = urlsplit(self.path).path
        if path == "/.well-known/oauth-authorization-server":
            return self.metadata()
        if path.startswith("/oauth/static/"):
            return self.static(path[len("/oauth/static/"):])
        if path == "/oauth/authorize":
            return self.authorize(self.query())
        if path == OAUTH_CALLBACK:
            return self.callback()
        self.json(404, {"error": "not found"})

    def _post(self):
        path = urlsplit(self.path).path
        data = self.body()
        if data is None:
            return self.json(413, {"error": "request body too large"})
        if path == "/oauth/register":
            return self.register(data)
        if path == "/oauth/token":
            return self.token(data)
        if path == "/oauth/revoke":
            return self.revoke_token(data)
        if path == "/oauth/authorize":
            return self.consent(data)
        self.json(404, {"error": "not found"})

    static = Public.static

    def metadata(self):
        """RFC 8414."""
        i = self.issuer()
        self.json(200, {
            "issuer": i, "authorization_endpoint": i + "/oauth/authorize", "token_endpoint": i + "/oauth/token",
            "registration_endpoint": i + "/oauth/register", "revocation_endpoint": i + "/oauth/revoke",
            "response_types_supported": ["code"], "grant_types_supported": ["authorization_code", "refresh_token"],
            "code_challenge_methods_supported": ["S256"], "token_endpoint_auth_methods_supported": ["none"],
            "revocation_endpoint_auth_methods_supported": ["none"], "scopes_supported": list(OAUTH_SCOPES),
            "authorization_response_iss_parameter_supported": True})

    def form(self, data):
        try:
            return {k: v[0] for k, v in parse_qs(data.decode("utf-8"), max_num_fields=16).items()}
        except (ValueError, UnicodeError):
            return None

    # registration (RFC 7591): open to anyone, so it only ever names Claude's own redirects

    def register(self, data):
        lg = self.login
        if (self.headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/json":
            return self.json(415, {"error": "invalid_client_metadata", "error_description": "send JSON"})
        try:
            meta = json.loads(data)
        except ValueError:
            meta = None
        if not isinstance(meta, dict):
            return self.json(400, {"error": "invalid_client_metadata", "error_description": "unreadable JSON"})
        uris = meta.get("redirect_uris")
        if not isinstance(uris, list) or not 1 <= len(uris) <= 4 or not all(isinstance(u, str) for u in uris):
            return self.json(400, {"error": "invalid_redirect_uri", "error_description": "one to four redirect_uris"})
        if any(u not in lg.s.oauth_redirects for u in uris):
            LOG("nogon-login: oauth: refused a registration (a redirect that isn't allowed)")
            return self.json(400, {"error": "invalid_redirect_uri",
                                   "error_description": "a redirect_uri this server doesn't allow"})
        method = meta.get("token_endpoint_auth_method", "none")
        grants = meta.get("grant_types", ["authorization_code"])
        types = meta.get("response_types", ["code"])
        if method != "none" or not isinstance(grants, list) or not isinstance(types, list) \
                or set(grants) - {"authorization_code", "refresh_token"} or set(types) - {"code"}:
            return self.json(400, {"error": "invalid_client_metadata", "error_description": "a public client: "
                                   "token_endpoint_auth_method none, the code flow and refresh tokens"})
        if lg.store.clients_since(now() - 3600) >= REGISTER_PER_HOUR:
            return self.json(429, {"error": "invalid_client_metadata", "error_description": "too many "
                                   "registrations: try again in an hour"}, [("Retry-After", "3600")])
        name = clean_name(meta.get("client_name")) or "An app"
        client_id = lg.store.add_client(name, uris)
        LOG("nogon-login: oauth: registered client %s" % client_id)
        self.json(201, {"client_id": client_id, "client_id_issued_at": now(), "client_name": name,
                        "redirect_uris": uris, "grant_types": ["authorization_code", "refresh_token"],
                        "response_types": ["code"], "token_endpoint_auth_method": "none"})

    # the authorization request: checked the same way on the GET and the consent POST

    def checked(self, q):
        """-> (client, request, None) when the request holds, else (None, None, an answer): an error page for an
        unknown client or a redirect_uri it didn't register (never a redirect there), else the error sent back to
        the client's redirect_uri (RFC 6749 4.1.2.1)."""
        lg = self.login
        client = lg.store.client(q.get("client_id"))
        if client is None:
            return None, None, (400, "Unknown App", "That app isn't registered here. Add the connector again.")
        redirect = q.get("redirect_uri") or (client["redirect_uris"][0] if len(client["redirect_uris"]) == 1 else "")
        if redirect not in client["redirect_uris"] or redirect not in lg.s.oauth_redirects:
            return None, None, (400, "Can't Sign In", "That app's return address doesn't match its registration.")
        state = q.get("state") or ""
        req = {"client_id": client["client_id"], "redirect_uri": redirect, "state": state}
        error = None
        # the scopes asked for that this server has; other words are ignored, and none of ours means both: the consent
        # page shows exactly what is granted
        scope = " ".join(x for x in OAUTH_SCOPES if x in (q.get("scope") or "").split()) or " ".join(OAUTH_SCOPES)
        if len(state) > 512 or any(ord(c) < 32 or ord(c) == 127 for c in state):
            req["state"], error = "", "invalid_request"
        elif q.get("response_type") != "code":
            error = "unsupported_response_type"
        elif q.get("code_challenge_method") != "S256" or not CHALLENGE_RE.match(q.get("code_challenge") or ""):
            error = "invalid_request"          # PKCE is required, and only S256 (OAuth 2.1)
        elif q.get("resource") and q["resource"] != lg.s.oauth_resource:
            error = "invalid_target"           # RFC 8707
        if error:
            return None, None, ("redirect", self.back(req, {"error": error}))
        req.update(response_type="code", code_challenge=q["code_challenge"], code_challenge_method="S256",
                   scope=scope, resource=lg.s.oauth_resource)
        return client, req, None

    def back(self, req, params):
        """The client's redirect_uri with `params`, its state and this issuer (RFC 9207)."""
        params = dict(params, **({"state": req["state"]} if req.get("state") else {}))
        params["iss"] = self.issuer()
        sep = "&" if "?" in req["redirect_uri"] else "?"
        return req["redirect_uri"] + sep + urlencode(params)

    def refuse(self, answer):
        if answer[0] == "redirect":
            return self.send(302, [("Location", answer[1]), ("Cache-Control", "no-store"),
                                   ("Referrer-Policy", "no-referrer")])
        self.page(answer[0], oauth_message(self.headers, answer[1], answer[2]))

    def csrf(self, row):
        return b64e(hashlib.sha256(("oauth-consent:" + row["room_hash"]).encode()).digest())

    def authorize(self, q):
        """GET /oauth/authorize: the request checked, then the owner: signed in on this host (its own room cookie)
        or sent on the usual room trip to the helper's sign-in, on Nogon's host. That host is tailnet-only, so only
        a tailnet device can finish it. Then Allow or Deny."""
        lg = self.login
        client, req, refused = self.checked(q)
        if refused:
            return self.refuse(refused)
        outcome, row = lg.oauth_signed_in(self.headers)
        if outcome in ("down", "off"):
            return self.page(503, oauth_message(self.headers, "Sign-In Is Unavailable", "Nogon can't be reached right "
                                                "now. Try again in a minute."))
        if outcome != "ok":
            return self.trip(req)
        if row["username"] not in lg.s.oauth_users:
            return self.page(403, oauth_message(self.headers, "Not Allowed", "This account can't add connectors."))
        self.page(200, consent_page(lg.s, self.headers, client, req, self.csrf(row)))

    def trip(self, req):
        """To the helper's sign-in with a fresh nonce in this host's state cookie (as the hosted pages' start does);
        it comes back to /oauth/callback with a one-time code, then here again."""
        lg = self.login
        nonce = nogonauth.new_nonce()
        ret = self.issuer() + "/oauth/authorize?" + urlencode([(k, req[k]) for k in (
            "client_id", "redirect_uri", "response_type", "code_challenge", "code_challenge_method", "scope", "state",
            "resource") if req.get(k)])
        params = [("return", ret), ("state", nogonauth.state_hash(nonce))]
        if lg.s.auto_provider and lg.s.auto_provider in lg.s.providers:
            params += [("provider", lg.s.auto_provider), ("auto", "1")]
        self.send(302, [("Location", lg.s.public_url + "/machiya/signin?" + urlencode(params)),
                        ("Cache-Control", "no-store"), ("Referrer-Policy", "no-referrer"),
                        ("Set-Cookie", self.oauth_cookie(lg.s.oauth_state, nonce, nogonauth.STATE_MAX_AGE))])

    def callback(self):
        """GET /oauth/callback?code=…: the helper's code traded here (as a room's /v1/redeem), this host's sign-in
        cookie set (for OAUTH_SIGNIN_TTL), then the authorization request again."""
        lg = self.login
        code = self.query().get("code") or ""
        nonce = next((v for v in nogonauth.NogonAuth.cookie_values(self.headers.get("Cookie"), lg.s.oauth_state)[:4]
                      if nogonauth.NONCE_RE.match(v)), "")
        status, data = lg.redeem(code, self.issuer(), nonce) if code and nonce else (401, {})
        done = [self.oauth_cookie(lg.s.oauth_state, "", 0)]
        ret = data.get("return") or ""
        if status == 200 and nogonauth.origin_of(ret) == self.issuer() and urlsplit(ret).path == "/oauth/authorize":
            cookies = [self.oauth_cookie(lg.s.oauth_cookie, data["session"], data["max_age"])] + done
            return self.send(302, [("Location", ret), ("Cache-Control", "no-store"),
                                   ("Referrer-Policy", "no-referrer")] + [("Set-Cookie", c) for c in cookies])
        if status == 503:
            return self.page(503, oauth_message(self.headers, "Sign-In Is Unavailable", "Nogon can't be reached "
                                                "right now. Try again in a minute."), [("Set-Cookie", c) for c in done])
        self.page(401, oauth_message(self.headers, "Sign In", "That sign-in didn't finish. Add the connector again."),
                  [("Set-Cookie", c) for c in done])

    def consent(self, data):
        """POST /oauth/authorize: Allow or Deny, from this host's own consent page (same origin, its sign-in, the
        CSRF token bound to that sign-in), the request checked again."""
        lg = self.login
        form = self.form(data)
        if form is None:
            return self.json(400, {"error": "unreadable form"})
        if not vsignin.same_origin(self.headers, lg.s.oauth_secure, (self.issuer(),)):
            return self.page(403, oauth_message(self.headers, "Refused", "That must come from the Allow page."))
        outcome, row = lg.oauth_signed_in(self.headers)
        if outcome != "ok":
            return self.page(401, oauth_message(self.headers, "Sign In", "Your sign-in here ended. Add the connector "
                                                "again."))
        if not secrets.compare_digest(form.get("csrf") or "", self.csrf(row)):
            return self.page(403, oauth_message(self.headers, "Refused", "That must come from the Allow page."))
        client, req, refused = self.checked(form)
        if refused:
            return self.refuse(refused)
        if row["username"] not in lg.s.oauth_users:
            return self.page(403, oauth_message(self.headers, "Not Allowed", "This account can't add connectors."))
        if form.get("decision") != "allow":
            return self.refuse(("redirect", self.back(req, {"error": "access_denied"})))
        code = lg.store.create_ocode(client["client_id"], req["redirect_uri"], req["code_challenge"],
                                     req["resource"], req["scope"], row["username"], row["user_id"])
        LOG("nogon-login: oauth: %s allowed client %s" % (row["username"], client["client_id"]))
        self.refuse(("redirect", self.back(req, {"code": code})))

    # the token endpoint (public clients: the client_id and PKCE, no secret)

    def token(self, data):
        lg = self.login
        form = self.form(data)
        if form is None or (self.headers.get("Content-Type") or "").split(";")[0].strip().lower() \
                != "application/x-www-form-urlencoded":
            return self.fail(400, "invalid_request", "a form body")
        client = lg.store.client(form.get("client_id"))
        if client is None:
            return self.fail(401, "invalid_client")
        if form.get("resource") and form["resource"] != lg.s.oauth_resource:
            return self.fail(400, "invalid_target")
        grant_type = form.get("grant_type")
        if grant_type == "authorization_code":
            row = lg.store.take_ocode(form.get("code"))
            verifier = form.get("code_verifier") or ""
            if row is None or row["client_id"] != client["client_id"] or row["redirect_uri"] != form.get(
                    "redirect_uri", row["redirect_uri"]) or not CHALLENGE_RE.match(verifier) \
                    or not secrets.compare_digest(b64e(hashlib.sha256(verifier.encode()).digest()), row["challenge"]):
                return self.fail(400, "invalid_grant")
            if row["username"] not in lg.s.oauth_users:
                return self.fail(400, "invalid_grant")
            access, refresh = lg.store.create_grant(row)
            scope = row["scope"]
        elif grant_type == "refresh_token":
            answer = lg.store.rotate(form.get("refresh_token"), client["client_id"])
            if answer[0] == "reused":
                LOG("nogon-login: oauth: a spent refresh token came back; its grant was revoked")
            if answer[0] != "ok" or answer[1]["username"] not in lg.s.oauth_users:
                return self.fail(400, "invalid_grant")
            _, grant, access, refresh = answer
            scope = grant["scope"]
        else:
            return self.fail(400, "unsupported_grant_type")
        self.json(200, {"access_token": access, "token_type": "Bearer", "expires_in": ACCESS_TTL,
                        "refresh_token": refresh, "scope": scope}, [("Pragma", "no-cache")])

    def revoke_token(self, data):
        """RFC 7009: 200 whatever the token was, so it tells nobody anything."""
        form = self.form(data) or {}
        self.login.store.revoke_value(form.get("token"))
        self.send(200, [("Cache-Control", "no-store"), ("Content-Type", "application/json")], b"{}")


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def housekeeping(login, stop):
    last_cleanup = 0.0
    while not stop.wait(60):
        try:
            if login.store.pending() and login.nogon.health() == "ok":
                login.retry_pending()
            if time.monotonic() - last_cleanup >= 3600:
                last_cleanup = time.monotonic()
                n = login.store.cleanup()
                if n:
                    LOG("nogon-login: removed %d expired id(s)" % n)
        except Exception as ex:
            LOG("nogon-login: housekeeping: %s" % type(ex).__name__)


def serve(login, bind, port, internal_port, oauth_port=None):
    pub = type("PublicH", (Public,), {"login": login})
    internal = type("InternalH", (Internal,), {"login": login})
    servers = [Server((bind, port), pub), Server((bind, internal_port), internal)]
    if oauth_port is not None and login.s.oauth_port is not None:
        servers.append(Server((bind, oauth_port), type("OAuthH", (OAuth,), {"login": login})))
    for srv in servers:
        threading.Thread(target=srv.serve_forever, daemon=True).start()
    return servers


# -- the prefs command (docs/contracts/prefs.md, "Migration") ---------------------------------------------------------

def prefs_cli(argv, env=None, out=sys.stdout):
    """`prefs import|show|delete --user NAME`: run on the helper's host (in its container), against its prefs file.
    import: the rooms' old prefs.sqlite3 files (Kura's, Niwa's, Konbini's, landing's), read-only; for each key the value
    with the newest `updated` across them wins, and only when it is newer than what the account already holds (so a
    second run changes nothing). A file's rows are the user's when their principal is hi:<sha256(NAME)>, the
    tailscale_uid of a --tailscale login, or a --principal given; a file with one principal and none of those is taken
    as that one (said so). -> exit code."""
    env = old_names(os.environ if env is None else env)
    ap = argparse.ArgumentParser(prog="nogon_login.py prefs")
    sub = ap.add_subparsers(dest="what", required=True)
    imp = sub.add_parser("import", help="seed an account from the rooms' old prefs files")
    imp.add_argument("--user", required=True, help="the Nogon username")
    imp.add_argument("--tailscale", action="append", default=[], help="a Tailscale login the rooms keyed it by")
    imp.add_argument("--principal", action="append", default=[], help="a principal key to take as the user's")
    imp.add_argument("--dry-run", action="store_true")
    imp.add_argument("files", nargs="+")
    for name, text in (("show", "what the account holds"), ("delete", "forget the account's settings")):
        p = sub.add_parser(name, help=text)
        p.add_argument("--user", required=True)
    a = ap.parse_args(argv)
    path = prefs_path(env)
    key = user_key(a.user)
    store = vprefs.Store(path)
    say = lambda *x: print(*x, file=out)                    # noqa: E731
    if a.what == "show":
        rev, values, updated = store.snapshot(key)
        say("%s (%s), rev %d, %d key(s), in %s" % (a.user, key, rev, len(values), path))
        for k in sorted(values):
            say("  %-24s %-20s %s UTC" % (k, values[k][:60], time.strftime("%Y-%m-%d %H:%M", time.gmtime(updated[k]))))
        return 0
    if a.what == "delete":
        say("%s: %d key(s) deleted from %s" % (a.user, store.delete(key), path))
        return 0
    from vaultkit.identity import tailscale_uid
    mine = {key} | {tailscale_uid(t) for t in a.tailscale} | set(a.principal)
    sources = []
    for f in a.files:
        try:
            rows = vprefs.read_rows(f)
        except sqlite3.Error as ex:
            say("%s: not a prefs file (%s)" % (f, ex))
            return 1
        found = sorted({r[0] for r in rows})
        take = [r for r in rows if r[0] in mine]
        if not take and len(found) == 1:
            say("%s: one principal (%s), taken as %s" % (f, found[0], a.user))
            take = rows
        elif not take and found:
            say("%s: %d principals (%s), none of them %s: name one with --principal or --tailscale"
                % (f, len(found), ", ".join(found), a.user))
            return 1
        sources.append((f, [(r[1], r[2], r[3]) for r in take]))
    values, stamps, source, refused = vprefs.merge(sources)
    have = store.snapshot(key)
    for k in sorted(values):
        older = k in have[2] and have[2][k] >= stamps[k]
        say("  %-24s %-20s from %s (%s UTC)%s" % (k, values[k][:60], source[k],
                                                time.strftime("%Y-%m-%d %H:%M", time.gmtime(stamps[k])),
                                                "; the account's is newer: kept" if older else ""))
    for r in refused:
        say("  skipped (not in the schema): %s" % r)
    if a.dry_run:
        say("dry run: nothing written")
        return 0
    rev, after, _ = store.write(key, values, stamps=stamps, only_newer=True)
    say("%s (%s): rev %d, %d key(s) in %s" % (a.user, key, rev, len(after), path))
    return 0


# -- the token command (0.3.0): room tokens for headless callers ----------------------------------------------------

def token_cli(argv, env=None, out=sys.stdout):
    """`token mint|add|list|revoke`, run where the helper runs (its sessions file, NOGON_LOGIN_DB). A token's value
    never goes in argv: mint prints it once (or writes it to --out, 0600), add reads it from --from-file.
    --rooms takes room names from MACHIYA_ROOMS (machiya = landing) or origins (https://host[:port]). -> exit code."""
    env = old_names(os.environ if env is None else env)
    ap = argparse.ArgumentParser(prog="nogon_login.py token")
    sub = ap.add_subparsers(dest="what", required=True)
    for name, text in (("mint", "make a room token (printed once, or --out FILE)"),
                       ("add", "register a token made elsewhere (--from-file FILE)")):
        p = sub.add_parser(name, help=text)
        p.add_argument("--user", required=True, help="the Nogon username the token acts as")
        p.add_argument("--label", required=True, help="who holds it (pm on the laptop, machiya-mcp, …)")
        p.add_argument("--rooms", required=True, help="kura,niwa,konbini,machiya or origins, comma-separated")
        p.add_argument("--days", type=int, default=0, help="expire after N days (default: never)")
        if name == "mint":
            p.add_argument("--out", help="write the token to FILE (0600) instead of printing it")
        else:
            p.add_argument("--from-file", required=True, dest="src")
    sub.add_parser("list", help="every token: id, user, label, rooms, made, last used")
    p = sub.add_parser("revoke", help="revoke a token by its id (as listed)")
    p.add_argument("id")
    a = ap.parse_args(argv)
    say = lambda *x: print(*x, file=out)                    # noqa: E731
    store = Store((env.get("NOGON_LOGIN_DB") or "/data/hister-login.sqlite3").strip())
    named = token_rooms(env)
    if a.what == "list":
        for t in store.tokens_of():
            say("%s  %-12s %-28s %s  made %s  last used %s%s" % (
                t["id"], t["username"], t["label"][:28], ",".join(t["audiences"]),
                time.strftime("%Y-%m-%d", time.gmtime(t["created_at"])),
                time.strftime("%Y-%m-%d", time.gmtime(t["last_used"])) if t["last_used"] else "never",
                "  expires %s" % time.strftime("%Y-%m-%d", time.gmtime(t["expires_at"])) if t["expires_at"] else ""))
        return 0
    if a.what == "revoke":
        n = store.revoke_token(a.id.strip().lower())
        say("revoked %s" % a.id if n else "no token %s" % a.id)
        return 0 if n else 1
    audiences = []
    for r in [x.strip() for x in a.rooms.split(",") if x.strip()]:
        o = named.get(r) if r in named else nogonauth.origin_of(r) if "://" in r else None
        if not o or (r not in named and urlsplit(r).path not in ("", "/")):
            say("%s: not a room in MACHIYA_ROOMS (%s) nor an origin" % (r, ", ".join(sorted(named)) or "none"))
            return 1
        audiences.append(o)
    if not audiences or not a.label.strip() or not a.user.strip():
        say("a token needs a user, a label and at least one room")
        return 1
    if a.what == "add":
        try:
            with open(a.src, encoding="utf-8") as f:
                value = f.readline().strip()
        except OSError as ex:
            say("%s: %s" % (a.src, ex.strerror))
            return 1
        if not nogonauth.RTOKEN_RE.match(value):
            say("%s: not a room token (mht_ and 43 characters)" % a.src)
            return 1
        if store.get_token(value) is not None:
            say("already registered (%s)" % sha(value)[:12])
            return 0
    else:
        value = nogonauth.RTOKEN_PREFIX + b64e(secrets.token_bytes(32))
    tid = store.add_token(value, a.user.strip(), a.label.strip(), sorted(set(audiences)), days=max(a.days, 0))
    if a.what == "mint":
        if a.out:
            fd = os.open(a.out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as f:
                f.write(value + "\n")
            os.chmod(a.out, 0o600)
            say("token %s for %s (%s) written to %s" % (tid, a.user, ",".join(sorted(set(audiences))), a.out))
        else:
            say(value)
            say("token %s for %s (%s): copy it now, it isn't shown again" % (tid, a.user,
                                                                           ",".join(sorted(set(audiences)))))
    else:
        say("token %s for %s (%s) registered" % (tid, a.user, ",".join(sorted(set(audiences)))))
    return 0


def main():
    if sys.argv[1:2] == ["token"]:
        os.umask(0o077)
        sys.exit(token_cli(sys.argv[2:]))
    if sys.argv[1:2] == ["prefs"]:
        os.umask(0o077)
        sys.exit(prefs_cli(sys.argv[2:]))
    os.umask(0o077)
    s = Settings()
    login = Login(s)
    LOG("nogon-login %s: public :%d, internal :%d, Nogon %s, return hosts %s, cookie %s, domain %s"
        % (VERSION, s.port, s.internal_port, s.nogon_url, ",".join(s.return_hosts), s.sso,
           s.cookie_domain or "(none)"))
    if s.oauth_port is not None:
        LOG("nogon-login: OAuth server :%d for %s (%d redirect(s) allowed, users %s)"
            % (s.oauth_port, s.oauth_resource, len(s.oauth_redirects), ",".join(s.oauth_users)))
    servers = serve(login, s.bind, s.port, s.internal_port, s.oauth_port)
    stop = threading.Event()
    # PID 1 in its container with no init: without a handler, SIGTERM does nothing and `docker stop` ends in a
    # SIGKILL after 10 s (0.4.2). Stop the housekeeping loop, finish the servers, exit 0.
    signal.signal(signal.SIGTERM, lambda signum, frame: stop.set())
    try:
        housekeeping(login, stop)
    except KeyboardInterrupt:
        stop.set()
    for srv in servers:
        srv.shutdown()
        srv.server_close()
    LOG("nogon-login: stopped")


if __name__ == "__main__":
    main()
