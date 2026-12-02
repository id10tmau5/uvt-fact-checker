# ==============================================================================
#  Script Name      : standby.py
#  Author           : Rocky Cooper (id10tmau5)
#  Version          : 2.1.0
#  Description      : The web interface's standby listener and the pieces it
#                     shares with webui.py (session file, Host check, response
#                     headers, the offline service worker, detached start).
#                     After Stop, the web interface starts this small listener
#                     as a separate process and exits, so the page (and the
#                     notification) can start it again with one tap. It imports
#                     only the standard library and UVT's lean modules, and
#                     answers nothing but the page, a ping, Start and Shut down.
#  Requirements     : Python 3.10+
#  Associated Files : webui.py (the full server), webui.html (the page),
#                     notify.py (notifications), integrate.py (app command)
# ==============================================================================
"""Standby listener for the web interface, plus the helpers it shares with webui."""

import base64
import ipaddress
import json
import os
import pkgutil
import secrets
import shlex
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import APP_NAME, __version__, env, integrate, notify

SESSION_FILE = "web_session.json"
BACKGROUND_ENV = "UVT_WEB_BACKGROUND"
TOKEN_ENV = "UVT_WEB_TOKEN"          # hands the session token to a restarted or woken server
LAUNCH_ENV = "UVT_WEB_LAUNCH"        # identifies one detached start, recorded in the session file
BACKGROUND_LOG = "web.log"
STANDBY_ARG = "--web-standby"        # internal: handled by __main__.py before the CLI loads
SERVICE_WORKER = b"""'use strict';
// UVT offline copy: only the page itself is kept, never API answers or reports.
const SHELL = 'uvt-shell-v1';
self.addEventListener('install', function () { self.skipWaiting(); });
self.addEventListener('activate', function (event) { event.waitUntil(self.clients.claim()); });
self.addEventListener('fetch', function (event) {
  var url = new URL(event.request.url);
  if (event.request.mode !== 'navigate' || (url.pathname !== '/' && url.pathname !== '/index.html')) { return; }
  event.respondWith(fetch(event.request).then(function (response) {
    if (response.ok) { var copy = response.clone(); caches.open(SHELL).then(function (cache) { cache.put('/', copy); }); }
    return response;
  }).catch(function () {
    return caches.match('/').then(function (cached) { return cached || Response.error(); });
  }));
});
"""


# -- shared helpers ---------------------------------------------------------------------
def session_path():
    """Return the path of the session file."""
    return os.path.join(env.config_dir(), SESSION_FILE)


def load_session():
    """Return the saved web session (token, host, port, pid, standby), or {}."""
    try:
        with open(session_path(), encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_session(data):
    """Write the session file readable by this user only (it holds the session token)."""
    os.makedirs(env.config_dir(), exist_ok=True)
    path = session_path()
    temp = path + ".tmp"
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(data, handle)
    os.replace(temp, path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def forget_server():
    """Keep only the token in the session file once this process stops serving."""
    session = load_session()
    if session.get("pid") == os.getpid():
        save_session({"token": session.get("token")})


def codespaces_link(port, token):
    """Return the forwarded https address in GitHub Codespaces, or '' elsewhere."""
    name = os.environ.get("CODESPACE_NAME")
    domain = os.environ.get("GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN")
    if os.environ.get("CODESPACES") != "true" or not (name and domain):
        return ""
    return "https://%s-%d.%s/#t=%s" % (name, port, domain, token)


def link_for(host, port, token):
    """Return the page address with the session token."""
    shown = "127.0.0.1" if host in ("0.0.0.0", "::", "") else ("[%s]" % host if ":" in host else host)
    return "http://%s:%d/#t=%s" % (shown, port, token)


def local_call(session, path, method="GET", body=None, timeout=3):
    """Call a UVT server on this device. Returns (status, body) or (0, {}) when nothing answers."""
    host = session.get("host") or "127.0.0.1"
    host = "127.0.0.1" if host in ("0.0.0.0", "", "localhost") else ("::1" if host == "::" else host)
    shown = "[%s]" % host if ":" in host else host
    data = json.dumps(body or {}).encode("utf-8") if method == "POST" else None
    request = urllib.request.Request("http://%s:%s%s" % (shown, session.get("port"), path), method=method, data=data,
                                     headers={"X-UVT-Token": session.get("token") or "", "Content-Type": "application/json"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))      # never send the token to a proxy
    try:
        with opener.open(request, timeout=timeout) as response:
            return response.status, json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, json.loads(exc.read() or b"{}")
        except ValueError:
            return exc.code, {}
    except (OSError, ValueError):
        return 0, {}


def extra_allowed_hosts():
    """Hostnames allowed besides this device (UVT_ALLOWED_HOSTS, comma-separated; '*.example.com' or '*').

    For proxies that put UVT behind their own name: GitHub Codespaces port forwarding, Google Colab,
    a reverse proxy. The session token is still required for everything but the page itself.
    """
    raw = os.environ.get("UVT_ALLOWED_HOSTS", "")
    if os.environ.get("CODESPACES") == "true" and os.environ.get("GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN"):
        raw += ",*." + os.environ["GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN"]
    return [h.strip().lower() for h in raw.split(",") if h.strip()]


def _matches_allowed(host):
    """Return True when a hostname is in the UVT_ALLOWED_HOSTS list (exact, '*.suffix' or '*')."""
    for rule in extra_allowed_hosts():
        if rule == "*" or rule == host or (rule.startswith("*.") and host.endswith(rule[1:])):
            return True
    return False


def _host_only(value):
    """Return the hostname part of a Host header or netloc (no port, no IPv6 brackets), lowercased."""
    host = (value or "").strip().lower()
    if host.startswith("["):
        return host[1:].split("]")[0]
    return host.rsplit(":", 1)[0] if host.count(":") == 1 else host


def host_allowed(host_header, bound_host):
    """Reject requests whose Host header is a foreign name (DNS-rebinding defence)."""
    host = _host_only(host_header)
    if host in ("localhost", "127.0.0.1", "::1", bound_host.lower()) or _matches_allowed(host):
        return True
    try:
        ipaddress.ip_address(host)
        return True          # reached by IP address (LAN mode); rebinding needs a hostname
    except ValueError:
        return False


def send(handler, status, body, content_type="application/json; charset=utf-8", nonce=""):
    """Send one complete response with UVT's security headers. Scripts only run with this response's nonce."""
    data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", content_type)
    handler.send_header("Content-Length", str(len(data)))
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.send_header("X-Frame-Options", "DENY")
    handler.send_header("Referrer-Policy", "no-referrer")
    handler.send_header("Content-Security-Policy",
                        "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src %s; " % (("'nonce-%s'" % nonce) if nonce else "'none'") +
                        "img-src 'self' data:; worker-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
    handler.end_headers()
    handler.wfile.write(data)


def authorised(handler, bound_host, token):
    """Check the Host header, the Origin (for writes) and the session token; reply and return False on failure."""
    if not host_allowed(handler.headers.get("Host"), bound_host):
        send(handler, 403, {"error": "Forbidden host."})
        return False
    origin = handler.headers.get("Origin")
    origin_host = urllib.parse.urlparse(origin or "").netloc
    if origin and origin_host != (handler.headers.get("Host") or "") and not _matches_allowed(_host_only(origin_host)):
        send(handler, 403, {"error": "Cross-site request refused."})
        return False
    supplied = handler.headers.get("X-UVT-Token") or ""
    if not secrets.compare_digest(supplied.encode("utf-8"), token.encode("utf-8")):
        send(handler, 401, {"error": "Missing or wrong session token. Open the link UVT printed when it started."})
        return False
    return True


def page_bytes():
    """Return the page with the logo embedded (read once: an update may replace the app file while this runs).

    The logo is a data: URI so the offline copy of the page shows it too.
    """
    page = pkgutil.get_data("uvt", "webui.html") or b"UVT web page is missing from this build."
    icon = pkgutil.get_data("uvt", "brand/favicon.svg") or b""
    return page.replace(b"__UVT_LOGO__", b"data:image/svg+xml;base64," + base64.b64encode(icon))


def favicon_bytes():
    """Return favicon.ico for browsers that ask for /favicon.ico on their own."""
    return pkgutil.get_data("uvt", "brand/favicon.ico") or b""


def serve_page(handler, page, bound_host):
    """Serve the page (with a fresh script nonce) or the service worker; return True when the path was one of them."""
    path = urllib.parse.urlparse(handler.path).path
    if path not in ("/", "/index.html", "/sw.js", "/favicon.ico"):
        return False
    if not host_allowed(handler.headers.get("Host"), bound_host):
        send(handler, 403, b"Forbidden host.", "text/plain; charset=utf-8")
        return True
    if path == "/sw.js":
        send(handler, 200, SERVICE_WORKER, "text/javascript; charset=utf-8")
        return True
    if path == "/favicon.ico":
        send(handler, 200, favicon_bytes(), "image/x-icon")
        return True
    nonce = secrets.token_urlsafe(16)
    send(handler, 200, page.replace(b"__UVT_NONCE__", nonce.encode("ascii")), "text/html; charset=utf-8", nonce=nonce)
    return True


def uvt_command(*extra):
    """Return the argument list that runs this copy of UVT with extra arguments."""
    python, args = integrate.app_target()
    return [python] + args + list(extra)


def shell_command(*extra):
    """Return uvt_command() as one shell string (for notification buttons)."""
    return " ".join(shlex.quote(part) for part in uvt_command(*extra))


def spawn_detached(command, extra_env=None):
    """Start a UVT process that outlives this one (and the terminal). Returns (launch id, Popen).

    The launch id lets the caller find the new process in the session file. Process ids
    cannot be compared: on Windows a virtual environment's python.exe is a launcher that
    runs the real interpreter as a child with another pid.
    """
    launch = secrets.token_hex(8)
    child_env = dict(os.environ, **(extra_env or {}))
    child_env[LAUNCH_ENV] = launch
    options = dict(detach_options(os.name == "nt"), stdin=subprocess.DEVNULL, env=child_env, close_fds=True)
    os.makedirs(env.config_dir(), exist_ok=True)
    log_path = os.path.join(env.config_dir(), BACKGROUND_LOG)
    # Owner-only: a server prints its session link into this log.
    with os.fdopen(os.open(log_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), "a", encoding="utf-8") as log:
        log.write("\n=== %s starting %s ===\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), " ".join(command[-6:])))
        log.flush()
        process = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT, **options)
    return launch, process


def detach_options(windows):
    """Popen options that let a process outlive the terminal without showing a window.

    Windows: CREATE_NO_WINDOW gives the process its own console that is never shown, and
    every process it starts shares it. DETACHED_PROCESS (no console at all) is not enough:
    the virtual environment's python.exe launcher then starts the real interpreter with a
    new, visible console window, and closing that window stops the web interface.
    """
    if windows:
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
                | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)}
    return {"start_new_session": True}                  # survives the terminal (and Termux session) closing


def take_launch_id():
    """Return (and clear) the launch id this process was started with, or ''."""
    return os.environ.pop(LAUNCH_ENV, "")


def show_off_notification():
    """After a full shut down: a dismissable notification whose Start button brings the web interface back."""
    notify.web_off_notification(shell_command("--gui", "--background"),
                                shell_command("--gui", "--background", "--no-browser"))


# -- the standby listener -------------------------------------------------------------------
class _StandbyHandler(BaseHTTPRequestHandler):
    """Answers the page, a ping, Start and Shut down; everything else says 'stopped'."""

    server_version = "UVT"
    protocol_version = "HTTP/1.0"     # one request per connection: a browser cannot hold the listener open
    standby = None

    def log_message(self, fmt, *args):
        """Stay quiet: the standby has no console worth writing to."""

    def do_GET(self):
        """Serve the page, the service worker and a ping that says 'standby'."""
        standby = self.standby
        if serve_page(self, standby.page, standby.host):
            return None
        if not urllib.parse.urlparse(self.path).path.startswith("/api/"):
            return send(self, 404, {"error": "Not found."})
        if not authorised(self, standby.host, standby.token):
            return None
        if urllib.parse.urlparse(self.path).path == "/api/ping":
            return send(self, 200, {"app": APP_NAME, "version": __version__, "pid": os.getpid(), "standby": True})
        return send(self, 503, {"error": "The web interface is stopped.", "standby": True})

    def do_POST(self):
        """Start the full web interface, or shut down completely."""
        standby = self.standby
        if not urllib.parse.urlparse(self.path).path.startswith("/api/"):
            return send(self, 404, {"error": "Not found."})
        if not authorised(self, standby.host, standby.token):
            return None
        try:
            length = min(int(self.headers.get("Content-Length") or 0), 4096)
        except ValueError:
            length = 0
        self.rfile.read(length)
        route = urllib.parse.urlparse(self.path).path
        if route == "/api/standby/start":
            send(self, 200, {"ok": True})
            self.wfile.flush()
            standby.request("start")
            return None
        if route == "/api/shutdown":
            send(self, 200, {"ok": True, "standby": False})
            self.wfile.flush()
            standby.request("shutdown")
            return None
        return send(self, 503, {"error": "The web interface is stopped.", "standby": True})


class Standby:
    """The standby listener: one port, one token, two actions."""

    def __init__(self, host, port, token):
        self.host, self.port, self.token = host, port, token
        self.page = page_bytes()
        self.action = None
        self.done = threading.Event()
        handler = type("UVTStandbyHandler", (_StandbyHandler,), {"standby": self})
        server_class = type("UVTStandbyServer", (ThreadingHTTPServer,), {
            "daemon_threads": True,
            "address_family": socket.AF_INET6 if ":" in host else socket.AF_INET,
            "allow_reuse_address": os.name != "nt",
        })
        self.server = server_class((host, port), handler)

    def request(self, action):
        """Record what to do once the current response is out, then stop listening."""
        if self.action is None:
            self.action = action
            threading.Thread(target=self.server.shutdown, daemon=True).start()

    def run(self):
        """Listen until Start or Shut down; return the action."""
        try:
            self.server.serve_forever(poll_interval=0.5)
        except KeyboardInterrupt:
            self.action = self.action or "shutdown"
        finally:
            self.server.server_close()
        return self.action or "shutdown"


def start_full_server(host, port, token):
    """Start the full web interface as a separate background process (Start from standby)."""
    command = uvt_command("--gui", "--host", host, "--port", str(port), "--no-browser")
    return spawn_detached(command, {TOKEN_ENV: token, BACKGROUND_ENV: "1"})


def main(argv):
    """Entry point for '<uvt> --web-standby HOST PORT' (token in UVT_WEB_TOKEN). Returns an exit code."""
    token = os.environ.pop(TOKEN_ENV, "") or load_session().get("token") or ""
    launch = take_launch_id()
    if len(argv) != 2 or not token:
        return 2
    host, port = argv[0], int(argv[1])
    standby = None
    for _ in range(40):                       # the full server's socket may take a moment to close
        try:
            standby = Standby(host, port, token)
            break
        except OSError:
            time.sleep(0.25)
    if standby is None:
        show_off_notification()
        return 1
    save_session({"token": token, "host": host, "port": port, "pid": os.getpid(), "launch": launch,
                  "started": int(time.time()), "background": True, "standby": True})
    url = link_for(host, port, token)
    notify.web_standby_notification(url, shell_command("--gui", "--background"),
                                    shell_command("--gui", "--background", "--no-browser"),
                                    shell_command("--gui", "--stop"))
    action = standby.run()
    forget_server()                           # before the new server writes its own session
    if action == "start":
        try:
            start_full_server(host, port, token)
            return 0
        except OSError:
            pass
    show_off_notification()
    return 0
