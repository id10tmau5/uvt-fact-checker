# ==============================================================================
#  Script Name      : webui.py
#  Author           : Rocky Cooper (id10tmau5)
#  Version          : 2.0.0
#  Description      : The local web interface. A small HTTP server (standard
#                     library only) that serves one page and a JSON API for
#                     starting a job, following its progress, reading reports
#                     and managing settings and keys. Listens on this device
#                     only unless --host says otherwise; every API call needs
#                     the session token printed at start-up.
#  Requirements     : Python 3.9+
#  Associated Files : webui.html (the page), pipeline.py, settings.py, keystore.py
# ==============================================================================
"""Local web interface for UVT."""

import ipaddress
import json
import os
import pkgutil
import re
import secrets
import socket
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import APP_NAME, __version__, console, env, notify, providers, settings as settings_mod
from .keystore import SERVICE_KEYS, KeystoreError
from .pipeline import JobOptions, run_job

MAX_JSON_BYTES = 256 * 1024
MAX_UPLOAD_BYTES = 4 * 1024 * 1024 * 1024
MAX_LOG_LINES = 2000
_REPORT_NAME_RE = re.compile(r"^[\w.\- ]+\.md$")
_UPLOAD_NAME_RE = re.compile(r"[^\w.\- ]+")
EDITABLE_SETTINGS = ("default_provider", "quality", "whisper_model", "language", "research_mode", "max_claims",
                     "fetch_pages", "searxng_url", "local_base_url", "export_dir", "auto_open", "models.local")


class AppState:
    """Everything the server shares between requests."""

    def __init__(self, keystore, token, host):
        self.keystore = keystore
        self.token = token
        self.host = host
        self.lock = threading.Lock()
        self.job = {"id": 0, "status": "idle", "log": [], "base": 0, "result": None, "source": ""}
        self.server = None
        self.worker = None

    def log_sink(self, tag, message):
        """Receive console lines while a job runs."""
        if tag == "DEBUG":
            return          # includes this server's own access log; it would flood the job log
        with self.lock:
            if self.job["status"] == "running":
                self.job["log"].append([tag, message])
                extra = len(self.job["log"]) - MAX_LOG_LINES
                if extra > 0:
                    del self.job["log"][:extra]
                    self.job["base"] += extra       # keep line numbers stable for the page's "since"


def list_reports():
    """Return saved reports, newest first."""
    folder = env.output_dir()
    rows = []
    if os.path.isdir(folder):
        for name in os.listdir(folder):
            path = os.path.join(folder, name)
            if name.endswith(".md") and os.path.isfile(path):
                rows.append({"name": name, "size": os.path.getsize(path), "modified": int(os.path.getmtime(path))})
    rows.sort(key=lambda row: row["modified"], reverse=True)
    return rows


def report_path(name):
    """Return the full path of a report, or None when the name is not valid."""
    if not isinstance(name, str) or not _REPORT_NAME_RE.match(name) or name != os.path.basename(name):
        return None
    path = os.path.join(env.output_dir(), name)
    return path if os.path.isfile(path) else None


def public_state(state):
    """Describe the app for the page: providers, key status and settings (never key values)."""
    settings = settings_mod.load()
    keystore = state.keystore
    provider_rows = []
    for number, provider_id, label in providers.menu():
        if provider_id == "none":
            continue
        cls = providers.BY_ID[provider_id]
        provider_rows.append({"id": provider_id, "label": label, "needs_key": cls.needs_key, "web_search": cls.native_search,
                              "has_key": bool(keystore and keystore.has(provider_id))})
    services = [{"id": name, "label": label, "has_key": bool(keystore and keystore.has(name))} for name, label in SERVICE_KEYS.items()]
    view = {key: settings.get(key) for key in settings_mod.DEFAULTS if key not in ("models", "base_urls")}
    view["models.local"] = (settings.get("models") or {}).get("local", "")
    return {
        "app": APP_NAME,
        "version": __version__,
        "platform": env.platform_name(),
        "providers": provider_rows,
        "services": services,
        "settings": view,
        "choices": {"quality": settings_mod.QUALITY_LEVELS, "whisper_model": settings_mod.WHISPER_MODELS,
                    "research_mode": settings_mod.RESEARCH_MODES},
        "keys_locked": keystore is None,
        "output_dir": env.output_dir(),
    }


def start_job(state, payload):
    """Validate a job request and run it on a worker thread. Return (status, body)."""
    from . import deps

    source = str(payload.get("source") or "").strip()
    if not source:
        return 400, {"error": "Enter a video URL or a file path."}
    settings = settings_mod.load()
    provider_id = providers.resolve(payload.get("provider") or settings.get("default_provider") or "none")
    if provider_id is None:
        return 400, {"error": "Unknown provider."}
    try:
        for key in ("whisper_model", "research_mode", "language"):
            if payload.get(key) not in (None, ""):
                settings_mod.set_value(settings, key, payload[key])
    except (ValueError, TypeError) as exc:
        return 400, {"error": str(exc)}
    problems = deps.missing(deps.check(deep=False))
    if problems:
        return 409, {"error": "Missing dependencies: %s. Run 'uvt --doctor' in a terminal." % ", ".join(problems)}
    with state.lock:
        if state.job["status"] == "running":
            return 409, {"error": "A job is already running. Wait for it to finish."}
        state.job = {"id": state.job["id"] + 1, "status": "running", "log": [], "base": 0, "result": None, "source": source}
        job_id = state.job["id"]
    blocker = ""
    if provider_id != "none" and state.keystore is None:
        blocker = "Saved API keys could not be opened."
    options = JobOptions(source=source, provider_id=provider_id, whisper_model=settings["whisper_model"],
                         language=settings.get("language") or "", auto_open=False, analysis_blocker=blocker)

    def worker():
        """Run the job and record how it ended."""
        try:
            result = run_job(options, settings, state.keystore)
            outcome = {"exit_code": result.exit_code, "status": result.status, "message": result.message,
                       "report": os.path.basename(result.report_path) if result.report_path else ""}
        except Exception as exc:
            console.debug_exception("web job")
            outcome = {"exit_code": 1, "status": "failed", "message": "%s: %s" % (exc.__class__.__name__, exc), "report": ""}
        uploads = os.path.join(env.temp_root(), "uploads") + os.sep
        try:
            if os.path.abspath(source).startswith(uploads) and os.path.isfile(source):
                os.remove(source)                   # uploaded copies are only needed for their own job
        except OSError:
            pass                                    # a locked file must not leave the job stuck as "running"
        with state.lock:
            if state.job["id"] == job_id:
                state.job["result"] = outcome
                state.job["status"] = "done"

    # Not a daemon thread: if the server stops, the job still finishes and cleans up
    # (working folder, uploaded file, Android wake lock).
    state.worker = threading.Thread(target=worker, name="uvt-job", daemon=False)   # explicit: request threads are daemons and it would inherit that
    state.worker.start()
    return 200, {"job": job_id}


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


class Handler(BaseHTTPRequestHandler):
    """Request handler for the page and its JSON API."""

    server_version = "UVT"
    protocol_version = "HTTP/1.1"
    state = None

    def log_message(self, fmt, *args):
        """Send access logs to the debug log instead of the terminal."""
        console.debug("web: " + (fmt % args))

    # -- response helpers --------------------------------------------------
    def _send(self, status, body, content_type="application/json; charset=utf-8", nonce=""):
        """Send one complete response. Scripts only run when they carry this response's nonce."""
        data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src %s; " % (("'nonce-%s'" % nonce) if nonce else "'none'") +
                         "img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        self.end_headers()
        self.wfile.write(data)

    def _authorised(self):
        """Check the Host header, the Origin (for writes) and the session token."""
        if not host_allowed(self.headers.get("Host"), self.state.host):
            self._send(403, {"error": "Forbidden host."})
            return False
        origin = self.headers.get("Origin")
        if origin and urllib.parse.urlparse(origin).netloc != (self.headers.get("Host") or ""):
            self._send(403, {"error": "Cross-site request refused."})
            return False
        supplied = self.headers.get("X-UVT-Token") or ""
        if not secrets.compare_digest(supplied.encode("utf-8"), self.state.token.encode("utf-8")):
            self._send(401, {"error": "Missing or wrong session token. Open the link UVT printed when it started."})
            return False
        return True

    def _json_body(self):
        """Read and parse a small JSON request body; return None after replying on error."""
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if length < 0 or length > MAX_JSON_BYTES:
            self.close_connection = True
            self._send(413, {"error": "Request too large."})
            return None
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        except ValueError:
            self._send(400, {"error": "Invalid JSON."})
            return None
        if not isinstance(payload, dict):
            self._send(400, {"error": "Expected a JSON object."})
            return None
        return payload

    # -- GET ---------------------------------------------------------------
    def do_GET(self):
        """Serve the page and read-only API calls."""
        parsed = urllib.parse.urlparse(self.path)
        query = urllib.parse.parse_qs(parsed.query)
        if parsed.path in ("/", "/index.html"):
            if not host_allowed(self.headers.get("Host"), self.state.host):
                return self._send(403, b"Forbidden host.", "text/plain; charset=utf-8")
            page = pkgutil.get_data("uvt", "webui.html") or b"UVT web page is missing from this build."
            nonce = secrets.token_urlsafe(16)
            return self._send(200, page.replace(b"__UVT_NONCE__", nonce.encode("ascii")), "text/html; charset=utf-8", nonce=nonce)
        if not parsed.path.startswith("/api/"):
            return self._send(404, {"error": "Not found."})
        if not self._authorised():
            return None
        if parsed.path == "/api/state":
            return self._send(200, public_state(self.state))
        if parsed.path == "/api/job":
            try:
                since = max(0, int(query.get("since", ["0"])[0]))
            except ValueError:
                since = 0
            with self.state.lock:
                job = self.state.job
                offset = max(0, since - job["base"])
                body = {"id": job["id"], "status": job["status"], "source": job["source"], "result": job["result"],
                        "log": job["log"][offset:], "next": job["base"] + len(job["log"])}
            return self._send(200, body)
        if parsed.path == "/api/reports":
            return self._send(200, {"reports": list_reports()})
        if parsed.path == "/api/report":
            path = report_path(query.get("name", [""])[0])
            if not path:
                return self._send(404, {"error": "Report not found."})
            with open(path, "r", encoding="utf-8", errors="replace") as handle:
                return self._send(200, {"name": os.path.basename(path), "markdown": handle.read()})
        if parsed.path == "/api/doctor":
            from . import deps

            return self._send(200, {"checks": deps.check(deep=False)})
        return self._send(404, {"error": "Not found."})

    # -- POST --------------------------------------------------------------
    def do_POST(self):
        """Handle API calls that change something."""
        parsed = urllib.parse.urlparse(self.path)
        if not parsed.path.startswith("/api/"):
            return self._send(404, {"error": "Not found."})
        if not self._authorised():
            return None
        if parsed.path == "/api/upload":
            return self._upload()
        payload = self._json_body()
        if payload is None:
            return None
        if parsed.path == "/api/jobs":
            status, body = start_job(self.state, payload)
            return self._send(status, body)
        if parsed.path == "/api/settings":
            return self._save_settings(payload)
        if parsed.path == "/api/keys":
            return self._save_key(payload)
        if parsed.path == "/api/report/delete":
            path = report_path(payload.get("name"))
            if not path:
                return self._send(404, {"error": "Report not found."})
            os.remove(path)
            return self._send(200, {"ok": True})
        if parsed.path == "/api/shutdown":
            with self.state.lock:
                busy = self.state.job["status"] == "running"
            if busy:
                return self._send(409, {"error": "A check is still running. Wait for it to finish, then stop the web interface."})
            self._send(200, {"ok": True})
            threading.Thread(target=self.state.server.shutdown, daemon=True).start()
            return None
        return self._send(404, {"error": "Not found."})

    def _save_settings(self, payload):
        """Validate and save the settings the page is allowed to change."""
        data = settings_mod.load()
        try:
            for key, value in payload.items():
                if key not in EDITABLE_SETTINGS:
                    raise ValueError("Setting '%s' cannot be changed here." % key)
                if key == "default_provider" and str(value).strip():
                    value = providers.resolve(value)
                    if value is None:
                        raise ValueError("Unknown provider.")
                settings_mod.set_value(data, key, value)
            settings_mod.save(data)
        except (ValueError, TypeError, OSError) as exc:
            return self._send(400, {"error": str(exc)})
        return self._send(200, {"ok": True})

    def _save_key(self, payload):
        """Store or remove one API key. Key values are never sent back."""
        keystore = self.state.keystore
        name = str(payload.get("name") or "")
        if keystore is None:
            return self._send(409, {"error": "The key store is locked or unreadable. Fix it with 'uvt --keys' in a terminal."})
        if name not in providers.BY_ID and name not in SERVICE_KEYS:
            return self._send(400, {"error": "Unknown key name."})
        value = str(payload.get("value") or "").strip()
        try:
            if value:
                keystore.set(name, value)
            else:
                keystore.delete(name)
        except KeystoreError as exc:
            return self._send(400, {"error": str(exc)})
        return self._send(200, {"ok": True})

    def _upload(self):
        """Receive a video file from the browser and store it for processing."""
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0 or length > MAX_UPLOAD_BYTES:
            self.close_connection = True
            return self._send(413, {"error": "The file is empty or larger than 4 GB."})
        raw_name = urllib.parse.unquote(self.headers.get("X-Filename") or "upload.bin")
        name = _UPLOAD_NAME_RE.sub("_", os.path.basename(raw_name)).strip(". ") or "upload.bin"
        folder = env.ensure_dir(os.path.join(env.temp_root(), "uploads"))
        path = os.path.join(folder, "%s_%s" % (time.strftime("%Y%m%d_%H%M%S"), name[-120:]))
        remaining = length
        try:
            with open(path, "wb") as handle:
                while remaining > 0:
                    chunk = self.rfile.read(min(1024 * 1024, remaining))
                    if not chunk:
                        raise OSError("upload interrupted")
                    handle.write(chunk)
                    remaining -= len(chunk)
        except OSError as exc:
            self.close_connection = True
            if os.path.exists(path):
                os.remove(path)
            return self._send(400, {"error": "Upload failed: %s" % exc})
        return self._send(200, {"path": path})


def lan_address():
    """Return this device's LAN address for the 'open from another device' hint."""
    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe.connect(("192.0.2.1", 9))      # no packet is sent; this only picks a route
        address = probe.getsockname()[0]
        probe.close()
        return address
    except OSError:
        return ""


def make_server(host, port, keystore, token=None):
    """Create the HTTP server (not yet serving). Port 0 picks a free port."""
    state = AppState(keystore, token or secrets.token_urlsafe(24), host)
    handler = type("UVTHandler", (Handler,), {"state": state})
    server_class = type("UVTServer", (ThreadingHTTPServer,), {
        "address_family": socket.AF_INET6 if ":" in host else socket.AF_INET,
        # On Windows SO_REUSEADDR would let a second copy bind the same port silently.
        "allow_reuse_address": os.name != "nt",
        "daemon_threads": True,
    })
    server = server_class((host, port), handler)
    state.server = server
    return server, state


def serve(host, port, keystore, open_browser=True):
    """Run the web interface until Ctrl+C or the page's Stop button."""
    try:
        server, state = make_server(host, port, keystore)
    except OSError as exc:
        console.error("The web interface could not start on %s:%s (%s). Try another --port." % (host, port, exc))
        return 1
    actual_port = server.server_address[1]
    shown_host = "127.0.0.1" if host in ("0.0.0.0", "::", "") else ("[%s]" % host if ":" in host else host)
    url = "http://%s:%d/#t=%s" % (shown_host, actual_port, state.token)
    console.section("UVT Web Interface")
    console.plain("[OK]".ljust(console.TAG_WIDTH) + "Open: " + url)      # not logged: the link carries the session token
    if host in ("0.0.0.0", "::"):
        address = lan_address()
        console.warn("Listening on your whole network. Anyone with the link below can start jobs and change keys; "
                     "the connection is not encrypted, so use this only on a network you trust.")
        if address:
            console.plain("[INFO]".ljust(console.TAG_WIDTH) + "From another device: http://%s:%d/#t=%s" % (address, actual_port, state.token))
    console.info("Press Ctrl+C here (or Stop in the page) to shut it down.")
    console.add_sink(state.log_sink)
    if open_browser:
        notify.open_url(url)
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        worker = state.worker
        if worker is not None and worker.is_alive():
            console.info("A check is still running; waiting for it to finish (Ctrl+C again to abandon it)...")
            try:
                worker.join()
            except KeyboardInterrupt:
                notify.wake_lock(False)
                console.warn("The running check was abandoned.")
                os._exit(130)
        console.remove_sink(state.log_sink)
    console.info("Web interface stopped.")
    return 0
