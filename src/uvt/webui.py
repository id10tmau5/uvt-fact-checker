# ==============================================================================
#  Script Name      : webui.py
#  Author           : Rocky Cooper (id10tmau5)
#  Version          : 2.1.0
#  Description      : The local web interface. A small HTTP server (standard
#                     library only) that serves one page and a JSON API for
#                     starting a job, following its progress, reading reports
#                     and managing settings and keys. Listens on this device
#                     only unless --host says otherwise; every API call needs
#                     the session token printed at start-up.
#  Requirements     : Python 3.10+
#  Associated Files : webui.html (the page), standby.py (standby listener and
#                     shared helpers), pipeline.py, progress.py, library.py,
#                     updater.py, health.py, settings.py, keystore.py
# ==============================================================================
"""Local web interface for UVT."""

import json
import os
import re
import secrets
import shutil
import socket
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import APP_NAME, __version__, console, env, health, library, net, notify, progress, providers, updater
from . import standby as standby_mod
from .standby import (BACKGROUND_ENV, STANDBY_ARG, TOKEN_ENV, host_allowed, link_for,  # noqa: F401
                      load_session, save_session)
from . import settings as settings_mod
from .keystore import SERVICE_KEY_URLS, SERVICE_KEYS, KeystoreError
from .pipeline import JobOptions, run_job

MAX_JSON_BYTES = 256 * 1024
MAX_UPLOAD_BYTES = 4 * 1024 * 1024 * 1024
MAX_LOG_LINES = 2000
_UPLOAD_NAME_RE = re.compile(r"[^\w.\- ]+")
EDITABLE_SETTINGS = ("default_provider", "quality", "whisper_model", "language", "research_mode", "max_claims",
                     "fetch_pages", "searxng_url", "local_base_url", "export_dir", "auto_open", "models.local")


class AppState:
    """Everything the server shares between requests."""

    def __init__(self, keystore, token, host):
        self.keystore = keystore
        self.token = token
        self.host = host
        self.port = 0
        self.lock = threading.Lock()
        self.job = {"id": 0, "kind": "check", "status": "idle", "log": [], "base": 0, "result": None, "source": ""}
        self.dashboard = None
        self.server = None
        self.worker = None
        self.restarting = False
        self.background = False
        self.stop_mode = "full"          # "standby" when Stop should leave the standby listener
        self.started = time.time()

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
            dashboard = self.dashboard if self.job["status"] == "running" else None
        if dashboard is not None and tag in ("WARNING", "ERROR"):
            dashboard.warning(message)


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
                              "has_key": bool(keystore and keystore.has(provider_id)), "key_url": cls.key_url,
                              "custom": bool(getattr(cls, "custom", False)),
                              "url": cls.default_base if getattr(cls, "custom", False) else ""})
    services = [{"id": name, "label": label, "has_key": bool(keystore and keystore.has(name)),
                 "key_url": SERVICE_KEY_URLS.get(name, "")} for name, label in SERVICE_KEYS.items()]
    view = {key: settings.get(key) for key in settings_mod.DEFAULTS if key not in ("models", "base_urls", "custom_providers")}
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
        "phases": [{"id": pid, "label": label} for pid, label in progress.PHASES],
    }


def _claim_job_slot(state, kind, source):
    """Reserve the single job slot. Returns the job id, or None when something is running."""
    with state.lock:
        if state.job["status"] == "running":
            return None
        state.job = {"id": state.job["id"] + 1, "kind": kind, "status": "running", "log": [], "base": 0,
                     "result": None, "source": source}
        return state.job["id"]


def _finish_job(state, job_id, outcome):
    """Record how a job ended."""
    with state.lock:
        if state.job["id"] == job_id:
            state.job["result"] = outcome
            state.job["status"] = "done"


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
        for key in ("whisper_model", "research_mode", "language", "max_claims"):
            if payload.get(key) not in (None, ""):
                settings_mod.set_value(settings, key, payload[key])
    except (ValueError, TypeError) as exc:
        return 400, {"error": str(exc)}
    if state.restarting:
        return 409, {"error": "UVT is restarting after an update. Try again in a few seconds."}
    problems = deps.missing(deps.check(deep=False))
    if problems:
        return 409, {"error": "Missing dependencies: %s. Run 'uvt --doctor' in a terminal." % ", ".join(problems)}
    job_id = _claim_job_slot(state, "check", source)
    if job_id is None:
        return 409, {"error": "A job is already running. Wait for it to finish."}
    blocker = ""
    if provider_id != "none" and state.keystore is None:
        blocker = "Saved API keys could not be opened."
    provider_label = "none" if provider_id == "none" else providers.BY_ID[provider_id].label
    dashboard = progress.Dashboard(source, provider_label, settings["whisper_model"])
    with state.lock:
        state.dashboard = dashboard
    options = JobOptions(source=source, provider_id=provider_id, whisper_model=settings["whisper_model"],
                         language=settings.get("language") or "", auto_open=False, analysis_blocker=blocker)

    def worker():
        """Run the job and record how it ended."""
        progress.add_listener(dashboard)
        progress.arm()
        try:
            result = run_job(options, settings, state.keystore)
            outcome = {"exit_code": result.exit_code, "status": result.status, "message": result.message,
                       "report": os.path.basename(result.report_path) if result.report_path else ""}
        except progress.Cancelled:
            outcome = {"exit_code": 130, "status": "cancelled", "message": "The check was cancelled.", "report": ""}
        except Exception as exc:
            console.debug_exception("web job")
            outcome = {"exit_code": 1, "status": "failed", "message": "%s: %s" % (exc.__class__.__name__, exc), "report": ""}
        finally:
            progress.disarm()
            progress.remove_listener(dashboard)
        dash_status = {0: "complete", 2: "partial", 130: "cancelled"}.get(outcome["exit_code"], "failed")
        dashboard.finish(dash_status)
        uploads = os.path.join(env.temp_root(), "uploads") + os.sep
        try:
            if os.path.abspath(source).startswith(uploads) and os.path.isfile(source):
                os.remove(source)                   # uploaded copies are only needed for their own job
        except OSError:
            pass                                    # a locked file must not leave the job stuck as "running"
        _finish_job(state, job_id, outcome)

    # Not a daemon thread: if the server stops, the job still finishes and cleans up
    # (working folder, uploaded file, Android wake lock).
    state.worker = threading.Thread(target=worker, name="uvt-job", daemon=False)   # explicit: request threads are daemons and it would inherit that
    state.worker.start()
    return 200, {"job": job_id}


def start_update(state):
    """Pull and install an update on a worker thread, then restart the server. Return (status, body)."""
    job_id = _claim_job_slot(state, "update", "Update UVT")
    if job_id is None:
        return 409, {"error": "A check is running. Update when it has finished."}
    with state.lock:
        state.dashboard = None

    def worker():
        """Run the update and restart into the new version when it worked."""
        try:
            code = updater.apply()
            outcome = {"exit_code": code, "status": "updated" if code == 0 else "failed",
                       "message": "Updated. Restarting the web interface..." if code == 0 else
                       "The installer failed (exit code %d)." % code, "report": ""}
        except updater.UpdateError as exc:
            code, outcome = 1, {"exit_code": 1, "status": "failed", "message": str(exc), "report": ""}
        except Exception as exc:
            console.debug_exception("web update")
            code, outcome = 1, {"exit_code": 1, "status": "failed", "message": "%s: %s" % (exc.__class__.__name__, exc), "report": ""}
        _finish_job(state, job_id, outcome)
        if code == 0:
            restart_server(state)

    state.worker = threading.Thread(target=worker, name="uvt-update", daemon=False)
    state.worker.start()
    return 200, {"job": job_id}


def restart_server(state, delay=3.0):
    """Replace this process with the newly installed UVT, keeping the port and session token.

    The page keeps polling and reconnects on its own. When UVT is not running
    from an installed single-file app (a development checkout) it asks the user
    to restart instead.
    """
    from . import integrate

    python, args = integrate.app_target()
    if not args or not args[0].endswith(".pyz"):
        console.warn("Restart the web interface yourself to load the new version.")
        return
    state.restarting = True
    time.sleep(delay)                    # let the page fetch the final "updated" state first
    command = [python] + args + ["--gui", "--host", state.host, "--port", str(state.port), "--no-browser"]
    os.environ[TOKEN_ENV] = state.token
    if state.background:
        os.environ[BACKGROUND_ENV] = "1"
    session = load_session()
    if session.get("pid") == os.getpid():
        save_session({"token": state.token})       # the new process must not mistake this one for a running server
    console.info("Restarting the web interface...")
    try:
        os.execv(python, command)
    except OSError as exc:
        state.restarting = False
        console.error("Could not restart automatically (%s). Stop and start 'uvt --gui' again." % exc)


def edit_custom_provider(payload):
    """Add or remove a user-defined OpenAI-compatible provider (Settings tab). Returns (status, body)."""
    from .providers.custom import PRESETS, CustomError, make_spec

    stored = settings_mod.load()
    custom = dict(stored.get("custom_providers") or {})
    name = str(payload.get("name") or "").strip().lower()
    if payload.get("action") == "remove":
        if name not in custom:
            return 404, {"error": "No custom provider called '%s'." % name}
        del custom[name]
        if stored.get("default_provider") == name:
            stored["default_provider"] = ""
        stored["custom_providers"] = custom
        settings_mod.save(stored)
        return 200, {"ok": True}
    if payload.get("action") == "presets":
        return 200, {"presets": [{"name": k, "label": v[0], "url": v[1], "needs_key": v[2]} for k, v in sorted(PRESETS.items())]}
    try:
        name, spec = make_spec(name, url=payload.get("url"), model=payload.get("model"), label=payload.get("label"),
                               needs_key=None if payload.get("needs_key") is None else bool(payload.get("needs_key")),
                               reserved=providers.BUILTIN_IDS + ("none",))
    except CustomError as exc:
        return 400, {"error": str(exc)}
    custom[name] = spec
    stored["custom_providers"] = custom
    settings_mod.save(stored)
    return 200, {"ok": True, "name": name, "provider": spec}


def key_test(state, name):
    """Check one saved key with the cheapest real request. Return (status, body)."""
    from . import factcheck, websearch

    keystore = state.keystore
    if keystore is None:
        return 409, {"error": "The key store is locked or unreadable."}
    if not keystore.has(name):
        return 400, {"error": "No key is saved for this service."}
    settings = settings_mod.load()
    try:
        if name in providers.BY_ID:
            provider = providers.build(name, keystore, settings)
            models = provider.discover()
            return 200, {"ok": True, "message": "Key works: %d models listed." % len(models)}
        if name == "google_factcheck":
            factcheck.search_claims("vaccine", keystore.get(name), limit=1)
            return 200, {"ok": True, "message": "Key works: the Fact Check search answered."}
        if name in ("brave", "tavily"):
            rows = websearch.search(name, "fact check", settings, keystore, count=1)
            return 200, {"ok": True, "message": "Key works: %d result(s). This used one search from the plan." % len(rows)}
    except net.ApiError as exc:
        return 200, {"ok": False, "message": str(exc)}
    except Exception as exc:
        return 200, {"ok": False, "message": "%s: %s" % (exc.__class__.__name__, exc)}
    return 400, {"error": "Unknown key name."}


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
        """Send one complete response with UVT's security headers."""
        standby_mod.send(self, status, body, content_type, nonce)

    def _authorised(self):
        """Check the Host header, the Origin (for writes) and the session token."""
        return standby_mod.authorised(self, self.state.host, self.state.token)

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
        arg = lambda name, default="": query.get(name, [default])[0]
        if standby_mod.serve_page(self, standby_mod.page_bytes(), self.state.host):
            return None
        if not parsed.path.startswith("/api/"):
            return self._send(404, {"error": "Not found."})
        if not self._authorised():
            return None
        route = parsed.path
        if route == "/api/ping":
            return self._send(200, {"app": APP_NAME, "version": __version__, "pid": os.getpid()})
        if route == "/api/session":
            return self._send(200, {"url": link_for(self.state.host, self.state.port, self.state.token),
                                    "lan": ("http://%s:%d/#t=%s" % (lan_address(), self.state.port, self.state.token))
                                    if self.state.host in ("0.0.0.0", "::") else "",
                                    "background": self.state.background, "pid": os.getpid(),
                                    "standby": True, "termux": env.IS_TERMUX,
                                    "started": self.state.started})
        if route == "/api/state":
            return self._send(200, public_state(self.state))
        if route == "/api/job":
            try:
                since = max(0, int(arg("since", "0")))
            except ValueError:
                since = 0
            with self.state.lock:
                job = self.state.job
                offset = max(0, since - job["base"])
                body = {"id": job["id"], "kind": job["kind"], "status": job["status"], "source": job["source"],
                        "result": job["result"], "log": job["log"][offset:], "next": job["base"] + len(job["log"])}
                dashboard = self.state.dashboard if job["kind"] == "check" else None
            body["dash"] = dashboard.snapshot() if dashboard else None
            body["now"] = time.time()
            body["restarting"] = self.state.restarting
            return self._send(200, body)
        if route == "/api/reports":
            return self._send(200, library.list_reports(arg("q"), pinned_only=arg("pinned") == "1",
                                                        locked_only=arg("locked") == "1", full_text=arg("full") == "1"))
        if route == "/api/report":
            try:
                return self._send(200, library.read_report(arg("name")))
            except library.LibraryError as exc:
                return self._send(404, {"error": str(exc)})
        if route == "/api/trash":
            return self._send(200, {"items": library.trash_listing(), "days": library.TRASH_DAYS})
        if route == "/api/holds":
            return self._send(200, {"holds": health.entries(), "now": time.time()})
        if route == "/api/update":
            return self._send(200, updater.status())
        if route == "/api/doctor":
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
        route = parsed.path
        try:
            return self._post(route, payload)
        except (library.LibraryError, updater.UpdateError) as exc:
            return self._send(400, {"error": str(exc)})
        except OSError as exc:
            console.debug_exception("web " + route)
            return self._send(500, {"error": "%s failed: %s" % (route, exc)})

    def _post(self, route, payload):
        """Dispatch one POST request."""
        names = payload.get("names") if isinstance(payload.get("names"), list) else []
        if route == "/api/jobs":
            return self._send(*start_job(self.state, payload))
        if route == "/api/job/cancel":
            with self.state.lock:
                running = self.state.job["status"] == "running" and self.state.job["kind"] == "check"
            if not running or not progress.request_cancel():
                return self._send(409, {"error": "No check is running."})
            return self._send(200, {"ok": True})
        if route == "/api/settings":
            return self._save_settings(payload)
        if route == "/api/keys":
            return self._save_key(payload)
        if route == "/api/providers/custom":
            return self._send(*edit_custom_provider(payload))
        if route == "/api/keys/test":
            return self._send(*key_test(self.state, str(payload.get("name") or "")))
        if route == "/api/report/meta":
            changes = {key: payload[key] for key in ("notes", "tags", "locked", "pinned") if key in payload}
            return self._send(200, {"meta": library.update_meta(str(payload.get("name") or ""), changes)})
        if route == "/api/reports/delete":
            if payload.get("all"):
                names = [row["name"] for row in library.list_reports()["reports"]]
            return self._send(200, library.delete(names))
        if route == "/api/reports/restore":
            restored = library.restore(batch=str(payload.get("batch") or ""), ids=payload.get("ids") or [])
            return self._send(200, {"restored": restored})
        if route == "/api/trash/purge":
            removed = library.purge_trash(ids=payload.get("ids") or [], everything=bool(payload.get("all")))
            return self._send(200, {"removed": removed})
        if route == "/api/reports/zip":
            filename, data = library.build_zip(names, include_diagnostics=bool(payload.get("diagnostics")))
            return self._send_file(filename, data)
        if route == "/api/holds/clear":
            keys = [row["key"] for row in health.entries()] if payload.get("all") else payload.get("keys") or []
            return self._send(200, {"cleared": health.forget_many([str(key) for key in keys])})
        if route == "/api/update/check":
            return self._send(200, updater.check())
        if route == "/api/update/apply":
            return self._send(*start_update(self.state))
        if route == "/api/session/rotate":
            # A new link: tabs and devices holding the old one must use the new one.
            self.state.token = secrets.token_urlsafe(24)
            session = load_session()
            session["token"] = self.state.token
            save_session(session)
            return self._send(200, {"token": self.state.token, "url": link_for(self.state.host, self.state.port, self.state.token)})
        if route == "/api/session/restart":
            with self.state.lock:
                busy = self.state.job["status"] == "running"
            if busy:
                return self._send(409, {"error": "A job is running. Restart when it has finished."})
            from . import integrate

            if not integrate.app_target()[1][0].endswith(".pyz"):
                return self._send(409, {"error": "This copy is not an installed app; restart it from the terminal."})
            self._send(200, {"ok": True})
            threading.Thread(target=restart_server, args=(self.state, 1.0), daemon=True).start()
            return None
        if route == "/api/shutdown":
            with self.state.lock:
                busy = self.state.job["status"] == "running"
            if busy:
                return self._send(409, {"error": "A job is still running. Wait for it to finish, then stop the web interface."})
            full = bool(payload.get("full"))
            self.state.stop_mode = "full" if full else "standby"
            self._send(200, {"ok": True, "standby": not full})
            threading.Thread(target=self.state.server.shutdown, daemon=True).start()
            return None
        return self._send(404, {"error": "Not found."})

    def _send_file(self, filename, data):
        """Send a download (the page saves it with the given name)."""
        self.send_response(200)
        self.send_header("Content-Type", "application/zip")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Content-Disposition", 'attachment; filename="%s"' % filename)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)
        return None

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
        if not has_room_for(folder, length):
            self.close_connection = True
            return self._send(507, {"error": "Not enough free space on this device for a file this size."})
        try:
            path, descriptor = create_upload_file(folder, name)
        except OSError as exc:
            self.close_connection = True
            return self._send(500, {"error": "Could not store the upload: %s" % exc})
        remaining = length
        try:
            with os.fdopen(descriptor, "wb") as handle:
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


UPLOAD_SPARE_BYTES = 200 * 1024 * 1024     # left free after an upload, for the audio extract and the report


def has_room_for(folder, size):
    """Return True when folder's drive can take size bytes and still keep some spare room."""
    try:
        return shutil.disk_usage(folder).free >= size + UPLOAD_SPARE_BYTES
    except OSError:
        return True                         # unknown: let the write itself fail if it must


def create_upload_file(folder, name):
    """Create a new, empty upload file and return (path, open descriptor).

    The name is time-stamped; two uploads with the same name in the same
    second get "-2", "-3" ... instead of overwriting each other. O_EXCL makes
    the check-and-create a single step, so parallel uploads cannot collide.
    """
    stem = "%s_%s" % (time.strftime("%Y%m%d_%H%M%S"), name[-120:])
    base, ext = os.path.splitext(stem)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    for attempt in range(1, 1000):
        candidate = stem if attempt == 1 else "%s-%d%s" % (base, attempt, ext)
        path = os.path.join(folder, candidate)
        try:
            return path, os.open(path, flags, 0o600)
        except FileExistsError:
            continue
    raise OSError("too many uploads with the same name")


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


class _TrackingServer(ThreadingHTTPServer):
    """A threading server that can close its open keep-alive connections when it stops.

    Without this, a browser keeps talking to a stopped server over connections that
    were opened before Stop, so the page never notices the server is gone.
    """

    def server_activate(self):
        """Start listening and begin tracking open connections."""
        self._open = set()
        self._open_lock = threading.Lock()
        super().server_activate()

    def process_request(self, request, client_address):
        """Remember each new connection so stopping can close it."""
        with self._open_lock:
            self._open.add(request)
        super().process_request(request, client_address)

    def shutdown_request(self, request):
        """Forget a connection once it is closed."""
        with self._open_lock:
            self._open.discard(request)
        super().shutdown_request(request)

    def close_connections(self):
        """Close the listening socket and every open connection."""
        self.server_close()
        with self._open_lock:
            open_now = list(self._open)
        for request in open_now:
            try:
                request.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


def make_server(host, port, keystore, token=None):
    """Create the HTTP server (not yet serving). Port 0 picks a free port."""
    state = AppState(keystore, token or os.environ.pop(TOKEN_ENV, "") or secrets.token_urlsafe(24), host)
    handler = type("UVTHandler", (Handler,), {"state": state})
    server_class = type("UVTServer", (_TrackingServer,), {
        "address_family": socket.AF_INET6 if ":" in host else socket.AF_INET,
        # On Windows SO_REUSEADDR would let a second copy bind the same port silently.
        "allow_reuse_address": os.name != "nt",
        "daemon_threads": True,
    })
    server = server_class((host, port), handler)
    state.server = server
    state.port = server.server_address[1]
    return server, state


# -- session file, "already running", background mode, standby and stop -------------------
BACKGROUND_LOG = standby_mod.BACKGROUND_LOG
_session_path = standby_mod.session_path
_local_call = standby_mod.local_call


def running_session():
    """Return the session of a UVT web interface answering right now, or None.

    The result's "standby" says whether it is the full interface or the standby listener.
    """
    session = load_session()
    if not session.get("port") or not session.get("token"):
        return None
    status, body = _local_call(session, "/api/ping")
    if status != 200 or body.get("app") != APP_NAME:
        return None
    session["standby"] = bool(body.get("standby"))
    return session


def wake_standby(session, wait=25):
    """Ask the standby listener to start the full web interface; return its session, or None."""
    status, _body = _local_call(session, "/api/standby/start", "POST")
    if status != 200:
        return None
    deadline = time.time() + wait
    while time.time() < deadline:
        time.sleep(0.4)
        current = running_session()
        if current and not current.get("standby"):
            return current
    return None


def _open_existing(session, host, open_browser, label):
    """Reuse a server that is already there (waking it from standby first). Returns an exit code."""
    if session.get("standby"):
        console.info("Starting the web interface from standby...")
        session = wake_standby(session)
        if not session:
            console.error("The web interface did not start from standby. Details are in %s"
                          % os.path.join(env.config_dir(), BACKGROUND_LOG))
            return 1
    url = link_for(session.get("host", host), session["port"], session["token"])
    console.plain("[OK]".ljust(console.TAG_WIDTH) + label + url)      # not logged: the link carries the token
    forwarded = standby_mod.codespaces_link(session["port"], session["token"])
    if forwarded:
        console.plain("[OK]".ljust(console.TAG_WIDTH) + "Open in Codespaces: " + forwarded)
    if open_browser:
        notify.open_url(url)
    return 0


def stop_running(standby=False):
    """Stop the web interface recorded in the session file. Returns an exit code.

    standby=True leaves the small standby listener (background servers only), so the
    page or the notification can start it again; otherwise everything shuts down.
    """
    session = running_session()
    if not session:
        console.info("The web interface is not running.")
        return 0
    if session.get("standby") and standby:
        console.info("The web interface is already stopped (standing by). 'uvt --gui --stop' shuts it down completely.")
        return 0
    status, body = _local_call(session, "/api/shutdown", "POST", {"full": not standby})
    if status == 200:
        console.ok("The web interface is stopping; it stands by for a restart." if body.get("standby")
                   else "The web interface is shutting down.")
        return 0
    console.error(body.get("error") or "The web interface did not accept the stop request (HTTP %s)." % status)
    return 1


def stop_command():
    """Return the shell command for the notification's Stop button (stop, keep the standby listener)."""
    return standby_mod.shell_command("--gui", "--stop", "--standby")


def shutdown_command():
    """Return the shell command for the notification's Shut down button."""
    return standby_mod.shell_command("--gui", "--stop")


def start_background(host, port, open_browser=True, wait=25):
    """Start the web interface as a detached process, so the terminal can close. Returns an exit code."""
    existing = running_session()
    if existing:
        return _open_existing(existing, host, open_browser, "The web interface is running: ")
    command = standby_mod.uvt_command("--gui", "--host", host, "--port", str(port), "--no-browser")
    log_path = os.path.join(env.config_dir(), BACKGROUND_LOG)
    launch, process = standby_mod.spawn_detached(command, {BACKGROUND_ENV: "1"})
    deadline = time.time() + wait
    while time.time() < deadline:
        session = running_session()
        if session and session.get("launch") == launch and not session.get("standby"):
            url = link_for(host, session["port"], session["token"])
            console.plain("[OK]".ljust(console.TAG_WIDTH) + "Running in the background: " + url)   # not logged: token
            forwarded = standby_mod.codespaces_link(session["port"], session["token"])
            if forwarded:
                console.plain("[OK]".ljust(console.TAG_WIDTH) + "Open in Codespaces: " + forwarded)
            console.info("This terminal can be closed. Stop it from the page (System tab), the notification, or 'uvt --gui --stop'.")
            if open_browser:
                notify.open_url(url)
            return 0
        if process.poll() is not None:
            break
        time.sleep(0.4)
    console.error("The web interface did not start. Details are in %s" % log_path)
    return 1


def enter_standby(host, port, token, background):
    """Start the standby listener as its own process; this process then exits."""
    command = standby_mod.uvt_command(STANDBY_ARG, host, str(port))
    try:
        standby_mod.spawn_detached(command, {TOKEN_ENV: token})
    except OSError as exc:
        console.warn("Could not stand by (%s); the web interface is off." % exc)
        if background:
            notify.clear_web_notification()
            standby_mod.show_off_notification()
        return
    console.info("Web interface stopped. The page keeps a Start button; 'uvt --gui --stop' turns it off completely.")


def _make_server_waiting(host, port, keystore, token, handoff):
    """Create the server. After a hand-over (restart or Start from standby) the old process may
    still hold the port for a moment, so keep trying for a few seconds."""
    deadline = time.time() + (8 if handoff else 0)
    while True:
        try:
            return make_server(host, port, keystore, token=token)
        except OSError:
            if time.time() >= deadline:
                raise
            time.sleep(0.25)


def serve(host, port, keystore, open_browser=True):
    """Run the web interface until Ctrl+C, the page's Stop button or 'uvt --gui --stop'."""
    existing = running_session()
    if existing:
        return _open_existing(existing, host, open_browser, "Already running; opening it: ")
    background = os.environ.pop(BACKGROUND_ENV, "") == "1"
    launch = standby_mod.take_launch_id()
    # The token survives restarts (kept in a file only this user can read), so a browser tab that lost it
    # can be reopened from the widget or the terminal without starting a new server.
    handed_token = os.environ.pop(TOKEN_ENV, "")
    token = handed_token or load_session().get("token") or secrets.token_urlsafe(24)
    try:
        server, state = _make_server_waiting(host, port, keystore, token, handoff=bool(handed_token))
    except OSError as exc:
        console.error("The web interface could not start on %s:%s (%s). Try another --port." % (host, port, exc))
        return 1
    state.background = background
    actual_port = server.server_address[1]
    save_session({"token": state.token, "host": host, "port": actual_port, "pid": os.getpid(), "launch": launch,
                  "started": int(time.time()), "background": background})
    url = link_for(host, actual_port, state.token)
    if not background:
        console.banner(__version__)
    console.section("UVT Web Interface")
    console.plain("[OK]".ljust(console.TAG_WIDTH) + "Open: " + url)      # not logged: the link carries the session token
    forwarded = standby_mod.codespaces_link(actual_port, state.token)
    if forwarded:
        console.plain("[OK]".ljust(console.TAG_WIDTH) + "Codespaces: " + forwarded)   # not logged: carries the token
    if host in ("0.0.0.0", "::"):
        address = lan_address()
        console.warn("Listening on your whole network. Anyone with the link below can start jobs and change keys; "
                     "the connection is not encrypted, so use this only on a network you trust.")
        if address:
            console.plain("[INFO]".ljust(console.TAG_WIDTH) + "From another device: http://%s:%d/#t=%s" % (address, actual_port, state.token))
    console.info("Press Ctrl+C here (or Stop in the page) to shut it down.")
    console.add_sink(state.log_sink)
    held = False
    if background:
        held = notify.wake_lock(True)          # keeps Android from suspending Termux while nobody watches
        notify.web_notification(url, stop_command(), shutdown_command())
    if open_browser:
        notify.open_url(url)
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        server.close_connections()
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
        standby_mod.forget_server()                    # keep the token, forget the dead server
        if held:
            notify.wake_lock(False)
    if state.stop_mode == "standby":
        enter_standby(host, actual_port, state.token, background)
        return 0
    if background:
        notify.clear_web_notification()
        standby_mod.show_off_notification()
    console.info("Web interface stopped.")
    return 0
