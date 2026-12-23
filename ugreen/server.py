#!/usr/bin/env python3
"""
iCloud Sync for UGREEN NAS — web server, login and scheduler supervision.

Takes over what DSM does for the package on Synology:

- serves the user interface: upstream's iCloudSync.js on top of Ext JS and
  the small DSM look-alike in web/shim.js
- signs users in: NAS users with their UGOS password (ugos.py), and one
  administrator with the app password (stored as scrypt hash), which also
  works when UGOS does not answer
- runs upstream's api.cgi as a CGI program, one process per request
- offers the folder chooser the mounted NAS folders
- keeps the scheduler (bin/scheduler.py) running

Only the standard library is used. HTTPS with a certificate of its own;
plain HTTP on the same port is redirected.
"""
import base64
import contextlib
import hashlib
import hmac
import http.server
import json
import logging
import mimetypes
import os
import re
import secrets
import signal
import socket
import ssl
import subprocess
import sys
import threading
import time
import urllib.parse

HERE = os.path.dirname(os.path.realpath(__file__))
PKG_DIR = os.environ.get("ICS_PKG_DIR") or os.path.join(
    os.path.dirname(HERE), "spk", "icloudsync", "src")
APP_DIR = os.path.join(PKG_DIR, "app")
WEB_DIR = os.path.join(HERE, "web")
CONFIG_DIR = os.environ.get("SYNOPKG_PKGVAR") or "/config"

os.environ["ICS_PLATFORM"] = "container"
sys.path.insert(0, os.path.join(PKG_DIR, "lib"))
import nas_platform  # noqa: E402  (needs ICS_PLATFORM and the path above)
sys.path.insert(0, HERE)
import ugos  # noqa: E402

LOGGER = logging.getLogger("server")

AUTH_FILE = os.path.join(CONFIG_DIR, "auth.json")
MACHINE_ID_FILE = os.path.join(CONFIG_DIR, "machine-id")
API_PATH = "/webman/3rdparty/iCloudSync/api.cgi"
COOKIE = "ics_session"  # plus an id of this installation, see Auth.cookie
SESSION_DAYS = 30
# Shorter for NAS users: a changed password or a disabled account in UGOS
# takes effect at the next sign-in
NAS_SESSION_DAYS = 7
OTP_SECONDS = 300
MIN_PASSWORD = 10
MAX_BODY = 16 * 1024 * 1024
MAX_BODY_ANONYMOUS = 64 * 1024  # before the sign-in: a form, nothing more
LANGS = {"de": "ger", "nl": "nld", "zh": "chs"}

# URL prefix -> directory; everything else is not served
STATIC = (
    ("/web/", WEB_DIR),
    ("/webman/3rdparty/iCloudSync/images/", os.path.join(APP_DIR, "images")),
    # Images the interface takes from DSM itself, redrawn in web/dsm
    ("/scripts/ext-3/ux/images/", os.path.join(WEB_DIR, "dsm")),
)
# Readable without a session: what the login page needs
# Upstream shows DSM's file icons; drawn here instead (see _file_icon)
FILE_ICONS = "/webman/modules/FileBrowser/images/1x/files_ext/"
PUBLIC = ("/web/login.css", "/web/login.js", "/webman/3rdparty/iCloudSync/images/")

# Ext JS compiles templates at runtime and upstream uses inline handlers,
# hence the two 'unsafe' sources; everything still has to come from here.
CSP = ("default-src 'self'; script-src 'self' 'unsafe-inline' 'unsafe-eval'; "
       "style-src 'self' 'unsafe-inline'; img-src 'self' data:; object-src 'none'; "
       "base-uri 'none'; form-action 'self'; frame-ancestors 'none'")


# --- login ------------------------------------------------------------------

class Auth:
    """The app password, signed session cookies and the limit on attempts.

    A session is "<user>.<generation>.<expiry>.<random>.<HMAC>", the user name
    in base64; nothing is stored per session. Logging out raises the user's
    generation, which ends all sessions of this user and of nobody else.
    """

    def __init__(self, path=AUTH_FILE):
        self.path = path
        self.lock = threading.Lock()
        self.attempts = {}  # client address or ("user", name) -> times
        self.pending = {}   # ticket -> (expiry, client address, name, UGOS token id)
        try:
            with open(path, "r") as f:
                self.data = json.load(f)
        except FileNotFoundError:
            self.data = {}
        # Whoever reaches the port first must not be able to take over the
        # app: choosing the password needs this code from the container log
        self.setup_code = None if self.data else "%s-%s" % (
            secrets.token_hex(3), secrets.token_hex(3))

    @property
    def needs_setup(self):
        return not self.data

    def _save(self):
        write_private(self.path, self.data)

    @staticmethod
    def _hash(password, salt):
        return hashlib.scrypt(password.encode("utf-8"), salt=bytes.fromhex(salt),
                              n=2 ** 15, r=8, p=1, maxmem=64 * 1024 * 1024).hex()

    def attempt(self, key, limit):
        """Count an attempt; False if there were `limit` within 5 minutes.

        Counted before the check, so that parallel requests cannot get past
        the limit; a success takes it back with succeeded().
        """
        with self.lock:
            now = time.time()
            for k in list(self.attempts):
                self.attempts[k] = [t for t in self.attempts[k] if now - t < 300]
                if not self.attempts[k]:
                    del self.attempts[k]
            if len(self.attempts.get(key, ())) >= limit:
                return False
            self.attempts.setdefault(key, []).append(now)
            return True

    def succeeded(self, *keys):
        with self.lock:
            for k in keys:
                self.attempts.pop(k, None)

    def setup(self, code, password):
        """Set the first password. Returns an error key or None."""
        if not self.needs_setup:
            return "already_set_up"
        if not hmac.compare_digest(code.strip().lower().encode(), self.setup_code.encode()):
            return "wrong_code"
        if len(password) < MIN_PASSWORD:
            return "password_too_short"
        salt = secrets.token_hex(16)
        digest = self._hash(password, salt)
        with self.lock:
            if self.data:
                return "already_set_up"
            self.data = {"salt": salt, "hash": digest, "key": secrets.token_hex(32)}
            self.setup_code = None
            self._save()
        return None

    def login(self, password):
        return not self.needs_setup and hmac.compare_digest(
            self._hash(password, self.data["salt"]), self.data["hash"])

    # The second step of a sign-in with 2FA. UGOS's token id stays here, the
    # browser gets a ticket that is good for a few tries.

    def new_ticket(self, client, username, token_id):
        with self.lock:
            now = time.time()
            self.pending = {k: v for k, v in self.pending.items() if v[0] > now}
            ticket = secrets.token_urlsafe(24)
            self.pending[ticket] = (now + OTP_SECONDS, client, username, token_id)
            return ticket

    def ticket(self, ticket, client):
        """(user name, UGOS token id) or None."""
        with self.lock:
            entry = self.pending.get(ticket)
        if not entry or entry[0] < time.time() or entry[1] != client:
            return None
        return entry[2:]

    def drop_ticket(self, ticket):
        with self.lock:
            self.pending.pop(ticket, None)

    # sessions

    @property
    def cookie(self):
        """Name of the session cookie, different for every installation.

        Browsers do not tell ports apart: with one name, signing in to a second
        container on the same NAS would end the session of the first one.
        """
        return COOKIE if self.needs_setup else "%s_%s" % (COOKIE, self._sign("cookie name")[:8])

    def _sign(self, payload):
        return hmac.new(bytes.fromhex(self.data["key"]), payload.encode(), "sha256").hexdigest()

    def _generation(self, user):
        return self.data.get("generations", {}).get(user, 0)

    def new_session(self, user, days):
        payload = "%s.%d.%d.%s" % (base64.urlsafe_b64encode(user.encode()).decode().rstrip("="),
                                   self._generation(user), time.time() + days * 86400, secrets.token_hex(8))
        return payload + "." + self._sign(payload)

    def user_of(self, session):
        """The signed-in user, or "" if the session is not valid."""
        if self.needs_setup or not session or session.count(".") != 4:
            return ""
        payload, mac = session.rsplit(".", 1)
        if not hmac.compare_digest(mac.encode(), self._sign(payload).encode()):
            return ""
        name, generation, expiry, _ = payload.split(".")
        user = base64.urlsafe_b64decode(name + "=" * (-len(name) % 4)).decode()
        if int(expiry) <= time.time() or int(generation) != self._generation(user):
            return ""
        return user

    def logout(self, user):
        with self.lock:
            generations = self.data.setdefault("generations", {})
            generations[user] = generations.get(user, 0) + 1
            self._save()


def write_private(path, data):
    """Write JSON so that a crash leaves the old or the new file, mode 600."""
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


_users_lock = threading.Lock()


def remember_user(user, admin):
    """Keep UGOS's answer on who is an administrator (nas_platform.is_admin)."""
    with _users_lock:
        try:
            with open(nas_platform.USERS_FILE, "r", encoding="utf-8") as f:
                known = json.load(f)
        except (FileNotFoundError, ValueError):
            known = {}
        if known.get(user) != {"admin": admin}:
            known[user] = {"admin": admin}
            write_private(nas_platform.USERS_FILE, known)


# --- texts ------------------------------------------------------------------

def load_texts(lang):
    """Upstream's strings file as {section: {key: text}}, English underneath,
    with the DSM-specific texts replaced from web/texts.json."""
    texts = {}
    with open(os.path.join(WEB_DIR, "texts.json"), "r", encoding="utf-8") as f:
        overrides = json.load(f)
    for name in dict.fromkeys(("enu", lang)):
        section = None
        with open(os.path.join(APP_DIR, "texts", name, "strings"), "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line.startswith("[") and line.endswith("]"):
                    section = texts.setdefault(line[1:-1], {})
                    continue
                m = re.match(r'^(\w+)\s*=\s*"(.*)"$', line)
                if m and section is not None:
                    section[m.group(1)] = m.group(2)
        for key, text in overrides.get(name, {}).items():
            sec, sub = key.split(":", 1)
            texts.setdefault(sec, {})[sub] = text
    return texts


# --- folder chooser -----------------------------------------------------------

def list_folders(path, user):
    """Subfolders of a folder; for "" the folders this user may use."""
    if not path:
        return [{"path": r, "name": r, "writable": os.access(r, os.W_OK)}
                for r in nas_platform.allowed_roots(user)]
    if not nas_platform.allowed(path, user):
        raise PermissionError(path)
    out = []
    with os.scandir(path) as entries:
        for e in entries:
            # NAS internals: recycle bin, thumbnails, hidden folders
            if e.name[0] in ".@#" or not e.is_dir(follow_symlinks=False):
                continue
            out.append({"path": e.path, "name": e.name, "writable": os.access(e.path, os.W_OK)})
    return sorted(out, key=lambda d: d["name"].casefold())


def create_folder(parent, name, user):
    name = name.strip()
    if not name or "/" in name or "\0" in name or name[0] in ".@#":
        raise ValueError("invalid name")
    if not nas_platform.allowed(parent, user):
        raise PermissionError(parent)
    path = os.path.join(parent, name)
    os.mkdir(path)
    return path


# --- HTTP -------------------------------------------------------------------

class Handler(http.server.BaseHTTPRequestHandler):
    server_version = "iCloudSync"
    sys_version = ""
    timeout = 300  # idle connections; a running CGI does not count

    # Every api.cgi call starts a Python process
    cgi_slots = threading.BoundedSemaphore(12)
    auth = None  # set by main()
    ugos = None  # set by main() if NAS users may sign in

    def log_message(self, fmt, *args):
        LOGGER.debug("%s %s", self.client_address[0], fmt % args)

    # helpers

    def _headers(self, status, ctype, length=None, extra=()):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        if length is not None:
            self.send_header("Content-Length", str(length))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in extra:
            self.send_header(k, v)
        self.end_headers()

    def _send(self, status, body, ctype="text/plain; charset=utf-8", extra=()):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self._headers(status, ctype, len(body), extra)
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, status, data, extra=()):
        self._send(status, json.dumps(data), "application/json", (("Cache-Control", "no-store"),) + tuple(extra))

    def _session(self):
        for part in self.headers.get("Cookie", "").split(";"):
            name, _, value = part.strip().partition("=")
            if name == self.auth.cookie:
                return value
        return ""

    def _user(self):
        return self.auth.user_of(self._session())

    def _secure(self):
        """HTTPS up to here, or up to a reverse proxy in front."""
        return (isinstance(self.connection, ssl.SSLSocket)
                or self.headers.get("X-Forwarded-Proto", "").lower() == "https")

    def _to_https(self):
        """Send plain HTTP on to HTTPS. True if the request is answered.

        No HSTS: it would apply to every other port of the NAS as well.
        """
        if self.server.tls is None or self._secure() or self.path == "/healthz":
            return False
        host = self.headers.get("Host", "")
        if self.command == "POST" or not re.fullmatch(r"[A-Za-z0-9.:\[\]_-]+", host):
            self.close_connection = True  # the body stays unread
            self._json(403, {"success": False, "error": "https_required"})
        else:
            self._send(307, "", extra=(("Location", "https://" + host + "/"), ("Cache-Control", "no-store")))
        return True

    def _cookie(self, value, age):
        secure = "; Secure" if self._secure() else ""
        return ("Set-Cookie", "%s=%s; Path=/; Max-Age=%d; HttpOnly; SameSite=Strict%s"
                % (self.auth.cookie, value, age, secure))

    def _same_origin(self):
        """Refuse POSTs from other pages. SameSite alone is not enough:
        another app on the NAS (same address, other port) is the same site."""
        origin = self.headers.get("Origin")
        if not origin:
            return True
        host = urllib.parse.urlsplit(origin).netloc.lower()
        return host in {self.headers.get(h, "").lower() for h in ("Host", "X-Forwarded-Host")} - {""}

    def _body(self, limit):
        """The request body, or None if it is missing its length or too big."""
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return None
        if length < 0 or length > limit:
            return None
        return self.rfile.read(length)

    def _lang(self):
        if nas_platform.language():
            lang = nas_platform.language()
        else:
            first = self.headers.get("Accept-Language", "").split(",")[0].strip().lower()
            lang = LANGS.get(first[:2], "enu")
        return lang if lang in ("enu", "ger", "nld", "chs") else "enu"

    # requests

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        if self._to_https():
            return None
        url = urllib.parse.urlsplit(self.path)
        path = url.path
        if path == "/healthz":
            ok = self.server.scheduler.alive()
            return self._send(200 if ok else 503, "ok" if ok else "scheduler not running")
        user = self._user()
        if path == "/":
            page = "index.html" if user else "login.html"
            with open(os.path.join(WEB_DIR, page), "rb") as f:
                return self._send(200, f.read(), "text/html; charset=utf-8",
                                  (("Cache-Control", "no-store"), ("Content-Security-Policy", CSP)))
        if path == "/auth/state":
            return self._json(200, {"setup": self.auth.needs_setup, "lang": self._lang(),
                                    "nas": self.ugos is not None and self._secure(),
                                    "min_password": MIN_PASSWORD})
        if not path.startswith(PUBLIC) and not user:
            return self._json(401, {"success": False, "error": {"code": 401, "message": "Not logged in"}})
        if path == API_PATH:
            return self._cgi(user, url.query, b"")
        if path == "/web/env.js":
            lang = self._lang()
            env = {"user": user, "lang": lang, "texts": load_texts(lang)}
            return self._send(200, "window.ICS_ENV = %s;" % json.dumps(env),
                              "application/javascript; charset=utf-8", (("Cache-Control", "no-store"),))
        if path == "/web/iCloudSync.js":
            return self._file(os.path.join(APP_DIR, "iCloudSync.js"))
        if path.startswith(FILE_ICONS):
            return self._file_icon(path[len(FILE_ICONS):])
        self._static(path)

    def do_POST(self):
        if self._to_https():
            return None
        url = urllib.parse.urlsplit(self.path)
        if not self._same_origin():
            return self._json(403, {"success": False, "error": {"code": 403, "message": "Foreign origin"}})
        user = self._user()
        body = self._body(MAX_BODY if user else MAX_BODY_ANONYMOUS)
        if body is None:
            return self._json(413, {"success": False, "error": {"code": 413, "message": "Request too large"}})
        if url.path in ("/auth/setup", "/auth/login", "/auth/nas", "/auth/otp"):
            return self._sign_in(url.path, body)
        if not user:
            return self._json(401, {"success": False, "error": {"code": 401, "message": "Not logged in"}})
        if url.path == "/auth/logout":
            self.auth.logout(user)
            return self._json(200, {"success": True}, [self._cookie("", 0)])
        if url.path == "/folders":
            return self._folders(user, body)
        if url.path == API_PATH:
            return self._cgi(user, url.query, body)
        self._json(404, {"success": False, "error": {"code": 404, "message": "Not found"}})

    @staticmethod
    def _form(body):
        return {k: v[0] for k, v in urllib.parse.parse_qs(
            body.decode("utf-8", "replace"), keep_blank_values=True).items()}

    def _sign_in(self, path, body):
        client = self.client_address[0]
        if not self.auth.attempt(client, 8):
            return self._json(429, {"success": False, "error": "too_many"})
        form = self._form(body)
        password = form.get("password", "")
        user, days, error, extra = nas_platform.ADMIN_USER, SESSION_DAYS, None, {}
        if path == "/auth/setup":
            error = self.auth.setup(form.get("code", ""), password)
        elif path == "/auth/login":
            error = None if self.auth.login(password) else "wrong_password"
        else:
            days = NAS_SESSION_DAYS
            try:
                user = self._nas_user(path, form, client)
            except ugos.CodeNeeded as e:
                self.auth.succeeded(client)
                error = "otp"
                extra["ticket"] = self.auth.new_ticket(client, form["username"].strip(), e.token_id)
            except ugos.Refused as e:
                error = e.key
        if error:
            if error != "otp":
                LOGGER.warning("Sign-in refused for %s: %s", client, error)
            return self._json(403, dict(extra, success=False, error=error))
        self.auth.succeeded(client, ("user", user.casefold()))
        self._json(200, {"success": True}, [self._cookie(self.auth.new_session(user, days), days * 86400)])

    def _nas_user(self, path, form, client):
        """Let UGOS check a NAS user. Returns the name as UGOS spells it."""
        if self.ugos is None or self.auth.needs_setup:
            raise ugos.Refused("failed")
        if not self._secure():
            raise ugos.Refused("https_required")
        ticket = form.get("ticket", "")
        if path == "/auth/otp":
            entry = self.auth.ticket(ticket, client)
            if not entry:
                raise ugos.Refused("otp_expired")
            name, token_id = entry
        else:
            name, token_id = form.get("username", "").strip(), None
            if not name or not form.get("password"):
                raise ugos.Refused("wrong_nas_login")
        # UGOS locks an account for 5 minutes after 6 failures, for its own
        # login page and SSH too: stop earlier
        if not self.auth.attempt(("user", name.casefold()), 4):
            raise ugos.Refused("too_many")
        if token_id is None:
            answer = self.ugos.login(name, form["password"])
        else:
            answer = self.ugos.verify_code(token_id, re.sub(r"\s", "", form.get("code", "")))
            self.auth.drop_ticket(ticket)
        user = answer["username"]
        if not answer["admin"] and user != nas_platform.ADMIN_USER and not nas_platform.home_of(user):
            raise ugos.Refused("no_home")
        remember_user(user, answer["admin"])
        self.auth.succeeded(("user", name.casefold()))
        LOGGER.info("NAS user %s signed in from %s", user, client)
        return user

    def _folders(self, user, body):
        form = self._form(body)
        try:
            if form.get("action") == "create":
                data = {"path": create_folder(form.get("path", ""), form.get("name", ""), user)}
            else:
                data = {"folders": list_folders(form.get("path", ""), user)}
        except FileExistsError:
            return self._json(200, {"success": False, "error": "exists"})
        except (OSError, ValueError):
            return self._json(200, {"success": False, "error": "denied"})
        self._json(200, {"success": True, "data": data})

    def _file_icon(self, name):
        """A folder, or a sheet with the file extension on it, as SVG."""
        m = re.fullmatch(r"([a-z0-9-]{1,12})\.png", name)
        if not m:
            return self._send(404, "Not found")
        kind = m.group(1)
        if kind == "folder":
            shape = '<path d="M1.5 4h5l1.5 2h6.5v7.5h-13z" fill="#6db3f2" stroke="#3b8fd9"/>'
        else:
            label = "" if kind == "misc" or len(kind) > 4 else kind.upper()
            shape = ('<path d="M3 1.5h7l3 3v10H3z" fill="#fff" stroke="#8a949e"/>'
                     '<text x="8" y="11.5" font-size="4.2" font-family="sans-serif" font-weight="bold" '
                     'text-anchor="middle" fill="#4a5560">%s</text>' % label)
        self._send(200, '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16" width="32" height="32">%s</svg>'
                   % shape, "image/svg+xml", (("Cache-Control", "private, max-age=604800"),))

    def _static(self, path):
        for prefix, directory in STATIC:
            if path.startswith(prefix):
                file = os.path.realpath(os.path.join(directory, urllib.parse.unquote(path[len(prefix):])))
                if file.startswith(os.path.realpath(directory) + os.sep) and os.path.isfile(file):
                    return self._file(file)
        self._send(404, "Not found")

    def _file(self, path):
        stamp = '"%x-%x"' % (os.stat(path).st_mtime_ns, os.path.getsize(path))
        extra = (("ETag", stamp), ("Cache-Control", "no-cache"))
        if self.headers.get("If-None-Match") == stamp:
            self.send_response(304)
            self.send_header("ETag", stamp)
            self.end_headers()
            return
        ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype.endswith("javascript"):
            ctype += "; charset=utf-8"
        with open(path, "rb") as f:
            self._send(200, f.read(), ctype, extra)

    def _cgi(self, user, query, body):
        """Run api.cgi and pass its answer on while it is being written.

        The environment is built from scratch: api.cgi trusts ICS_AUTH_USER,
        and no request header may ever reach it under such a name.
        """
        env = {k: v for k, v in os.environ.items()
               if k in ("PATH", "HOME", "LANG", "TZ") or k.startswith(("ICS_", "SYNOPKG_"))}
        env.update({
            "ICS_AUTH_USER": user,
            "GATEWAY_INTERFACE": "CGI/1.1",
            "REQUEST_METHOD": "GET" if self.command == "HEAD" else self.command,
            "QUERY_STRING": query,
            "CONTENT_TYPE": self.headers.get("Content-Type", ""),
            "CONTENT_LENGTH": str(len(body)),
            "PYTHONIOENCODING": "utf-8",
            "PYTHONWARNINGS": "ignore::DeprecationWarning",  # the cgi module
        })
        with self.cgi_slots:
            proc = subprocess.Popen([sys.executable, os.path.join(APP_DIR, "api.cgi")], env=env,
                                    stdin=subprocess.PIPE, stdout=subprocess.PIPE)
            try:
                try:
                    proc.stdin.write(body)
                    proc.stdin.close()
                except BrokenPipeError:
                    pass  # answered without reading the body
                self._relay(proc.stdout)
            except (ConnectionError, TimeoutError):
                proc.kill()  # the browser went away
            finally:
                proc.stdout.close()
                proc.wait()

    def _relay(self, out):
        status, headers = 200, []
        while True:
            line = out.readline()
            if not line:
                return self._json(502, {"success": False, "error": {
                    "code": 502, "message": "The API ended without an answer — see the container log."}})
            line = line.decode("latin-1").rstrip("\r\n")
            if not line:
                break
            name, _, value = line.partition(":")
            if name.lower() == "status":
                status = int(value.split()[0])
            else:
                headers.append((name.strip(), value.strip()))
        self.send_response(status)
        names = {n.lower() for n, _ in headers}
        if "cache-control" not in names:
            headers.append(("Cache-Control", "no-store"))
        for name, value in headers:
            self.send_header(name, value)
        self.send_header("X-Content-Type-Options", "nosniff")
        # Data and downloads, never a page: opened directly, nothing in it runs
        self.send_header("Content-Security-Policy", "default-src 'none'")
        self.end_headers()
        while self.command != "HEAD":
            chunk = out.read1(65536)
            if not chunk:
                break
            self.wfile.write(chunk)


# --- scheduler ----------------------------------------------------------------

class Scheduler:
    """Keeps upstream's scheduler process running."""

    def __init__(self):
        self.proc = None
        self.stopping = threading.Event()

    def alive(self):
        return self.proc is not None and self.proc.poll() is None

    def run(self):
        while not self.stopping.is_set():
            self.proc = subprocess.Popen([sys.executable, os.path.join(PKG_DIR, "bin", "scheduler.py")])
            code = self.proc.wait()
            if not self.stopping.is_set():
                LOGGER.error("Scheduler ended with code %s, restarting in 10 s", code)
                self.stopping.wait(10)

    def stop(self):
        self.stopping.set()
        if self.alive():
            self.proc.terminate()
            try:
                self.proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                self.proc.kill()


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True
    scheduler = None
    tls = None  # ssl.SSLContext; None: plain HTTP only

    def finish_request(self, request, client_address):
        """HTTPS and HTTP on one port, told apart by the first byte.

        Runs in the request's own thread, so a client that connects and stays
        silent holds up nobody else.
        """
        if self.tls is None:
            return super().finish_request(request, client_address)
        request.settimeout(15)
        if request.recv(1, socket.MSG_PEEK) != b"\x16":  # TLS handshake record
            return super().finish_request(request, client_address)
        with self.tls.wrap_socket(request, server_side=True) as connection:
            super().finish_request(connection, client_address)
            with contextlib.suppress(OSError):
                connection.shutdown(socket.SHUT_WR)

    def handle_error(self, request, client_address):
        # SSLError: browsers drop the connection while they ask the user
        # about the certificate
        if not isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError, ssl.SSLError)):
            LOGGER.exception("Request from %s failed", client_address[0])


def tls_context():
    """The certificate in config/tls, created on first start. Put your own
    cert.pem and key.pem there to replace it; ICS_TLS=off for plain HTTP."""
    if os.environ.get("ICS_TLS", "").lower() in ("off", "0", "no", "false"):
        return None
    directory = os.path.join(CONFIG_DIR, "tls")
    cert, key = os.path.join(directory, "cert.pem"), os.path.join(directory, "key.pem")
    own = os.path.join(directory, "self-signed")  # marks a certificate made here
    os.makedirs(directory, mode=0o700, exist_ok=True)
    expired = os.path.exists(own) and subprocess.run(
        ["openssl", "x509", "-in", cert, "-noout", "-checkend", "604800"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode != 0
    if expired or not (os.path.exists(cert) and os.path.exists(key)):
        subprocess.run(
            ["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
             "-nodes", "-days", "825", "-subj", "/CN=iCloud Sync", "-addext", "subjectAltName=DNS:icloudsync",
             "-addext", "extendedKeyUsage=serverAuth", "-keyout", key, "-out", cert],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        os.chmod(key, 0o600)
        with open(own, "w"):
            pass
        LOGGER.info("Created a self-signed certificate in %s", directory)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(cert, key)
    return context


def ugos_client():
    """UGOS as login, if a folder with home folders is set (ICS_HOMES)."""
    if not nas_platform.HOMES:
        return None
    with open(MACHINE_ID_FILE, "r") as f:
        machine_id = f.read().strip()
    # Always the same id, so that UGOS sees one device, not a new one each time
    client_id = hashlib.sha256(b"ugos-client:" + machine_id.encode()).hexdigest()[:24] + "WEB"
    return ugos.Client(os.environ.get("ICS_UGOS_URL") or "https://host.docker.internal:9443", client_id)


def adopt_accounts():
    """Hand accounts of the built-in "admin" to the NAS user in ICS_ADMIN_USER.

    Before NAS users existed, everything belonged to "admin". Runs before the
    scheduler starts; target folders and sync state stay as they are.
    """
    new = nas_platform.ADMIN_USER
    if new == "admin":
        return
    import config_manager
    with config_manager._locked(config_manager.CONFIG_FILE + ".lock"):
        config = config_manager.load_config()
        changed = []
        for account in config.get("accounts", []):
            if account.get("owner") == "admin":
                account["owner"] = new
                changed.append(account["id"])
            if account.get("dsm_user") == "admin":
                account["dsm_user"] = new
        notifications = config.get("user_notifications") or {}
        moved = "admin" in notifications and new not in notifications
        if moved:
            notifications[new] = notifications.pop("admin")
        if changed or moved:
            config_manager.save_config(config)
            LOGGER.info("Accounts of \"admin\" now belong to %s: %s", new, ", ".join(changed) or "none")


def prepare():
    """Persistent files and the environment api.cgi and the scheduler share."""
    os.makedirs(os.path.join(CONFIG_DIR, "logs"), exist_ok=True)
    os.chmod(CONFIG_DIR, 0o700)  # Apple sessions: not for other NAS users
    if not os.path.isfile(MACHINE_ID_FILE):
        # Key material for the stored secrets (SMTP password, Immich API key)
        fd = os.open(MACHINE_ID_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(secrets.token_hex(32))
    # Updates are looked up in this fork; upstream publishes DSM packages only
    os.environ.setdefault("ICS_UPDATE_REPO", "Netzwerkfreunde/iCloudSync")
    os.environ.update({
        "SYNOPKG_PKGVAR": CONFIG_DIR,
        "ICS_MACHINE_ID_FILE": MACHINE_ID_FILE,
        "ICLOUD_STARTUP_ERR": os.path.join(CONFIG_DIR, "logs", "startup-error.log"),
    })


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    prepare()
    adopt_accounts()
    Handler.auth = Auth()
    Handler.ugos = ugos_client()
    if Handler.auth.needs_setup:
        LOGGER.warning("First start. Setup code: %s", Handler.auth.setup_code)
    roots = nas_platform.roots()
    if roots:
        LOGGER.info("NAS folders: %s", ", ".join(roots))
    else:
        LOGGER.error("No NAS folder is mounted below /volume… — nothing can be synced. "
                     "Check the volumes in docker-compose.yml.")
    if Handler.ugos:
        LOGGER.info("NAS users sign in through %s, home folders in %s", Handler.ugos.base, nas_platform.HOMES)
        if not nas_platform.root_of(nas_platform.HOMES):
            LOGGER.error("%s (ICS_HOMES) is not mounted — nobody has a home folder", nas_platform.HOMES)

    server = Server(("", int(os.environ.get("ICS_PORT") or 8080)), Handler)
    server.tls = tls_context()
    server.scheduler = Scheduler()
    threading.Thread(target=server.scheduler.run, name="scheduler", daemon=True).start()

    def stop(signum, frame):
        # shutdown() waits for serve_forever(), which runs in this thread
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    LOGGER.info("Listening on port %d (%s)", server.server_port, "HTTPS" if server.tls else "plain HTTP")
    server.serve_forever()
    server.scheduler.stop()


if __name__ == "__main__":
    main()
