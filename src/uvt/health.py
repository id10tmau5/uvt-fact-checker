# ==============================================================================
#  Script Name      : health.py
#  Author           : Rocky Cooper (id10tmau5)
#  Version          : 2.1.1
#  Description      : Remembers, between runs, which models, web-search allowances
#                     and search backends failed recently, so the next run does
#                     not spend minutes re-discovering the same failures.
#  Requirements     : Python 3.10+
#  Associated Files : providers/base.py, research.py, deps.py (--clear-cache),
#                     <config dir>/health.json
# ==============================================================================
"""Short-lived memory of recent failures, shared by every run.

Entries are keyed by a short string ("model:gemini:models/x", "search:gemini",
"backend:duckduckgo") and expire on their own. A model that is cooling down is
only moved to the back of the queue, never removed, so a wrong guess costs at
most the time it would have cost anyway.
"""

import json
import os
import threading
import time

from . import env

FILE_NAME = "health.json"
_LOCK = threading.Lock()


def _path():
    """Return the location of the health file."""
    return os.path.join(env.config_dir(), FILE_NAME)


def _load():
    """Read the live (unexpired) entries; a missing or damaged file means none."""
    try:
        with open(_path(), encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {}
    now = time.time()
    if not isinstance(data, dict):
        return {}
    return {key: value for key, value in data.items()
            if isinstance(value, dict) and isinstance(value.get("until"), (int, float)) and value["until"] > now}


def _save(entries):
    """Write the entries atomically; failures are ignored (this is only an optimisation)."""
    path = _path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        temp = path + ".tmp"
        with open(temp, "w", encoding="utf-8") as handle:
            json.dump(entries, handle, indent=1, sort_keys=True)
        os.replace(temp, path)
    except OSError:
        pass


def cooling(key):
    """Return the stored reason when the key failed recently, else an empty string."""
    with _LOCK:
        entry = _load().get(key)
    return entry.get("reason", "recent failure") if entry else ""


def until(key):
    """Return the local time (HH:MM) at which a key stops cooling down, or an empty string."""
    with _LOCK:
        entry = _load().get(key)
    return time.strftime("%H:%M", time.localtime(entry["until"])) if entry else ""


def mark(key, seconds, reason):
    """Remember that something failed and should be avoided for a while."""
    with _LOCK:
        entries = _load()
        entries[key] = {"until": time.time() + max(1, int(seconds)), "reason": str(reason)[:160]}
        _save(entries)


def forget(key):
    """Drop one entry (used when the thing just worked again)."""
    with _LOCK:
        entries = _load()
        if entries.pop(key, None) is not None:
            _save(entries)


def entries():
    """Return every active hold for display: kind, provider/backend, model, reason and expiry."""
    with _LOCK:
        data = _load()
    rows = []
    for key, value in sorted(data.items(), key=lambda item: item[1]["until"]):
        parts = key.split(":", 2)
        kind = parts[0]
        rows.append({
            "key": key,
            "kind": {"model": "Model", "search": "Provider web search", "backend": "Search backend"}.get(kind, kind),
            "provider": parts[1] if len(parts) > 1 else "",
            "name": parts[2].replace("models/", "") if len(parts) > 2 else (parts[1] if len(parts) > 1 else key),
            "reason": value.get("reason", ""),
            "until": value["until"],
        })
    return rows


def forget_many(keys):
    """Drop several entries at once. Returns how many were removed."""
    with _LOCK:
        data = _load()
        removed = [key for key in keys if data.pop(key, None) is not None]
        if removed:
            _save(data)
    return len(removed)


def clear():
    """Forget every recent failure. Returns True when there was anything to forget."""
    with _LOCK:
        existed = os.path.exists(_path())
        try:
            os.remove(_path())
        except OSError:
            pass
    return existed
