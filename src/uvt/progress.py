# ==============================================================================
#  Script Name      : progress.py
#  Author           : Rocky Cooper (id10tmau5)
#  Version          : 2.1.0
#  Description      : Structured progress events for a running job (phases,
#                     counts, models, evidence sources, live timers and claim
#                     verdicts), a reducer that turns them into a dashboard
#                     snapshot for the web interface, and cooperative
#                     cancellation of a job from another thread.
#  Requirements     : Python 3.10+
#  Associated Files : pipeline.py, research.py, providers/base.py, console.py,
#                     webui.py (consumer)
# ==============================================================================
"""Progress events and the dashboard reducer.

Emitting is cheap and does nothing when nobody listens, so the command line
pays no cost. The terminal output is unchanged: these events are a second,
structured channel next to the console text.
"""

import itertools
import threading
import time

PHASES = (
    ("source", "Source"),
    ("transcribe", "Transcription"),
    ("claims", "Claim extraction"),
    ("review", "Second look for missed claims"),
    ("factchecks", "Published fact checks"),
    ("research", "Claim research"),
    ("summary", "Summary"),
    ("report", "Report"),
)
PHASE_IDS = tuple(phase for phase, _ in PHASES)
PENDING, RUNNING, DONE, WARN, FAILED, SKIPPED = "pending", "running", "done", "warn", "failed", "skipped"
MAX_WARNINGS = 50

_listeners = []
_lock = threading.Lock()
_timer_ids = itertools.count(1)


class Cancelled(BaseException):
    """Raised inside a job thread after the user pressed Cancel.

    A BaseException, like KeyboardInterrupt, so the broad "keep the
    transcript if analysis fails" handlers do not swallow it.
    """


# -- listeners -----------------------------------------------------------------
def add_listener(callback):
    """Receive every event as callback(kind, data)."""
    with _lock:
        _listeners.append(callback)


def remove_listener(callback):
    """Stop receiving events."""
    with _lock:
        if callback in _listeners:
            _listeners.remove(callback)


def emit(kind, **data):
    """Send one event to every listener; a broken listener never breaks the job."""
    with _lock:
        listeners = list(_listeners)
    if not listeners:
        return
    data.setdefault("time", time.time())
    for listener in listeners:
        try:
            listener(kind, data)
        except Exception:
            pass


def phase(name, state, detail=""):
    """Report that a phase started, finished, was skipped or failed."""
    emit("phase", name=name, state=state, detail=str(detail or ""))


def stat(**values):
    """Report counters (claims_found, claims_researched, sources, ...)."""
    emit("stat", values=values)


def engine(role, value, detail=""):
    """Report something the job used: a model, an evidence source, a skipped backend."""
    emit("engine", role=role, value=str(value), detail=str(detail or ""))


def claim_result(claim):
    """Report one researched claim."""
    emit("claim", id=claim.get("id"), claim=claim.get("claim", ""), verdict=claim.get("verdict", ""),
         confidence=claim.get("confidence", ""), sources=len(claim.get("sources") or []),
         timestamp=claim.get("timestamp", ""), failed=bool(claim.get("failed")))


def timer_start(label, limit=None, deadline=None):
    """Start a visible timer (a wait for a model, a retry pause). Returns its id."""
    timer_id = next(_timer_ids)
    emit("timer", id=timer_id, action="start", label=label, limit=limit, deadline=deadline)
    return timer_id


def timer_end(timer_id):
    """Stop a timer started with timer_start()."""
    emit("timer", id=timer_id, action="end")


# -- cancellation ----------------------------------------------------------------
_cancel = {"thread": None, "requested": False}


def arm(thread_ident=None):
    """Make the given thread (default: this one) cancellable and clear any old request."""
    with _lock:
        _cancel["thread"] = thread_ident or threading.get_ident()
        _cancel["requested"] = False


def disarm():
    """Stop treating any thread as cancellable."""
    with _lock:
        _cancel["thread"] = None
        _cancel["requested"] = False


def request_cancel():
    """Ask the armed job to stop at its next checkpoint. Returns False when no job is armed."""
    with _lock:
        if _cancel["thread"] is None:
            return False
        _cancel["requested"] = True
    emit("cancel")
    return True


def cancel_requested():
    """Return True when the armed job was asked to stop."""
    return bool(_cancel["requested"])


def checkpoint():
    """Raise Cancelled in the armed job thread after a cancel request; elsewhere do nothing."""
    if _cancel["requested"] and _cancel["thread"] == threading.get_ident():
        raise Cancelled("Cancelled by the user.")


# -- the dashboard -------------------------------------------------------------------
class Dashboard:
    """Fold progress events into the snapshot the web page draws."""

    def __init__(self, source="", provider="", whisper_model=""):
        self.lock = threading.Lock()
        self.data = {
            "source": source, "title": "", "status": "running", "started": time.time(), "ended": None,
            "phases": [{"id": pid, "label": label, "state": PENDING, "detail": "", "started": None, "ended": None}
                       for pid, label in PHASES],
            "stats": {"claims_found": 0, "claims_researched": 0, "claims_total": 0, "claims_skipped": 0,
                      "sources": 0, "factchecks": 0, "words": 0, "duration": ""},
            "engines": {"provider": provider, "whisper": whisper_model, "models": {}, "fallbacks": [],
                        "evidence": [], "skipped": []},
            "timers": [],
            "claims": [],
            "verdicts": {},
            "warnings": [],
            "cancel_requested": False,
        }

    def _phase(self, name):
        """Return the phase entry with this id, or None."""
        for item in self.data["phases"]:
            if item["id"] == name:
                return item
        return None

    def __call__(self, kind, data):
        """Route one progress event to its _on_<kind> handler, thread-safely."""
        with self.lock:
            handler = getattr(self, "_on_" + kind, None)
            if handler:
                handler(data)

    def _on_phase(self, data):
        """Record a phase starting, finishing or failing, with timings."""
        item = self._phase(data["name"])
        if item is None:
            return
        now = data["time"]
        state = data["state"]
        if state == RUNNING:
            # The pipeline is sequential: starting a phase finishes whichever one was running.
            for other in self.data["phases"]:
                if other is not item and other["state"] == RUNNING:
                    other["state"], other["ended"] = DONE, now
            if item["started"] is None:
                item["started"] = now
            item["ended"] = None
        else:
            if item["started"] is None and state != SKIPPED:
                item["started"] = now
            item["ended"] = now
        # A warning sticks: a later "done" for the same phase does not hide it.
        if not (item["state"] == WARN and state == DONE):
            item["state"] = state
        if data.get("detail"):
            item["detail"] = data["detail"]

    def _on_stat(self, data):
        """Store run statistics (title, counts) shown on the dashboard."""
        for key, value in data["values"].items():
            if key == "title":
                self.data["title"] = value
            else:
                self.data["stats"][key] = value

    def _on_engine(self, data):
        """Count which models and search engines were used."""
        engines = self.data["engines"]
        role, value = data["role"], data["value"]
        if role == "model":
            engines["models"][value] = engines["models"].get(value, 0) + 1
        elif role == "fallback":
            entry = "%s (%s)" % (value, data["detail"]) if data["detail"] else value
            if entry not in engines["fallbacks"]:
                engines["fallbacks"].append(entry)
        elif role in ("evidence", "skipped"):
            entry = "%s - %s" % (value, data["detail"]) if data["detail"] and role == "skipped" else value
            if entry not in engines[role]:
                engines[role].append(entry)
        else:
            engines[role] = value

    def _on_timer(self, data):
        """Start or stop a countdown shown while waiting on a slow request."""
        timers = [t for t in self.data["timers"] if t["id"] != data["id"]]
        if data["action"] == "start":
            timers.append({"id": data["id"], "label": data["label"], "started": data["time"],
                           "limit": data.get("limit"), "deadline": data.get("deadline")})
        self.data["timers"] = timers[-4:]

    def _on_claim(self, data):
        """Add or update one checked claim and recount the verdict totals."""
        entry = {key: data[key] for key in ("id", "claim", "verdict", "confidence", "sources", "timestamp", "failed")}
        self.data["claims"] = [c for c in self.data["claims"] if c["id"] != entry["id"]] + [entry]
        verdicts = {}
        for claim in self.data["claims"]:
            verdicts[claim["verdict"]] = verdicts.get(claim["verdict"], 0) + 1
        self.data["verdicts"] = verdicts
        self.data["stats"]["claims_researched"] = len(self.data["claims"])

    def _on_cancel(self, data):
        """Remember that the user asked to cancel this run."""
        self.data["cancel_requested"] = True

    def warning(self, message):
        """Record a console warning for the dashboard."""
        with self.lock:
            if message not in self.data["warnings"]:
                self.data["warnings"] = (self.data["warnings"] + [message])[-MAX_WARNINGS:]

    def finish(self, status):
        """Close the dashboard: stop timers, settle running phases, record the end time."""
        with self.lock:
            now = time.time()
            self.data["status"] = status
            self.data["ended"] = now
            self.data["timers"] = []
            settled = FAILED if status in ("failed", "cancelled") else DONE
            for item in self.data["phases"]:
                if item["state"] == RUNNING:
                    item["state"], item["ended"] = settled, now

    def snapshot(self):
        """Return a copy that is safe to serialise while the job keeps running."""
        import copy

        with self.lock:
            return copy.deepcopy(self.data)
