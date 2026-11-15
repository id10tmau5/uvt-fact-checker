# ==============================================================================
#  Script Name      : standby.py
#  Author           : Rocky Cooper (id10tmau5)
#  Version          : 2.0.0
#  Description      : The web interface's standby listener and the pieces it
#                     shares with webui.py (session file, Host check, response
#                     headers, the offline service worker). After Stop, a
#                     background web interface becomes this small listener so
#                     the page (and the notification) can start it again with
#                     one tap. It imports only the standard library and UVT's
#                     lean modules, and answers nothing but the page, a ping,
#                     Start and Shut down.
#  Requirements     : Python 3.9+
#  Associated Files : webui.py (the full server), webui.html (the page),
#                     notify.py (notifications), integrate.py (app command)
# ==============================================================================
"""Standby listener for the web interface, plus the helpers it shares with webui."""

import ipaddress
import json
import os
import pkgutil
import secrets
import shlex
import socket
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


def host_allowed(host_header, bound_host):
    """Reject requests whose Host header is a foreign name (DNS-rebinding defence)."""
    host = (host_header or "").strip().lower()
    if host.startswith("["):
        host = host[1:].split("]")[0]
    else:
        host = host.rsplit(":", 1)[0] if host.count(":") == 1 else host
    if host in ("localhost", "127.0.0.1", "::1", bound_host.lower()):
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
    if origin and urllib.parse.urlparse(origin).netloc != (handler.headers.get("Host") or ""):
        send(handler, 403, {"error": "Cross-site request refused."})
        return False
    supplied = handler.headers.get("X-UVT-Token") or ""
    if not secrets.compare_digest(supplied.encode("utf-8"), token.encode("utf-8")):
        send(handler, 401, {"error": "Missing or wrong session token. Open the link UVT printed when it started."})
        return False
    return True


def page_bytes():
    """Return the page template (read once: an update may replace the app file while this process runs)."""
    return pkgutil.get_data("uvt", "webui.html") or b"UVT web page is missing from this build."


def serve_page(handler, page, bound_host):
    """Serve the page (with a fresh script nonce) or the service worker; return True when the path was one of them."""
    path = urllib.parse.urlparse(handler.path).path
    if path not in ("/", "/index.html", "/sw.js"):
        return False
    if not host_allowed(handler.headers.get("Host"), bound_host):
        send(handler, 403, b"Forbidden host.", "text/plain; charset=utf-8")
        return True
    if path == "/sw.js":
        send(handler, 200, SERVICE_WORKER, "text/javascript; charset=utf-8")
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


def standby_supported(background):
    """Standby replaces the process in place, which only works where exec keeps the process (not Windows)."""
    return background and os.name != "nt"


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


def wake_command(host, port):
    """Return the command that replaces the standby with the full web interface."""
    return uvt_command("--gui", "--host", host, "--port", str(port), "--no-browser")


def main(argv):
    """Entry point for '<uvt> --web-standby HOST PORT' (token in UVT_WEB_TOKEN). Returns an exit code."""
    token = os.environ.pop(TOKEN_ENV, "") or load_session().get("token") or ""
    if len(argv) != 2 or not token:
        return 2
    host, port = argv[0], int(argv[1])
    standby = None
    for _ in range(20):                       # the full server's socket may take a moment to close
        try:
            standby = Standby(host, port, token)
            break
        except OSError:
            time.sleep(0.25)
    if standby is None:
        forget_server()
        show_off_notification()
        return 1
    save_session({"token": token, "host": host, "port": port, "pid": os.getpid(),
                  "started": int(time.time()), "background": True, "standby": True})
    url = link_for(host, port, token)
    notify.web_standby_notification(url, shell_command("--gui", "--background"),
                                    shell_command("--gui", "--background", "--no-browser"),
                                    shell_command("--gui", "--stop"))
    action = standby.run()
    if action == "start":
        command = wake_command(host, port)
        os.environ[TOKEN_ENV] = token
        os.environ[BACKGROUND_ENV] = "1"
        save_session({"token": token})       # the woken server must not mistake this process for a running one
        try:
            os.execv(command[0], command)
        except OSError:
            pass
    forget_server()
    show_off_notification()
    return 0
