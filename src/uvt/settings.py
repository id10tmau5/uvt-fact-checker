# ==============================================================================
#  Script Name      : settings.py
#  Author           : Rocky Cooper (id10tmau5)
#  Version          : 2.1.0
#  Description      : Non-secret user settings (default provider, Whisper model,
#                     research mode and so on) stored as plain JSON. Secrets
#                     live in keystore.py, never here.
#  Requirements     : Python 3.10+
#  Associated Files : <config dir>/settings.json
# ==============================================================================
"""Load, validate and save UVT settings."""

import json
import os

from . import env

WHISPER_MODELS = ("tiny", "base", "small", "medium")
QUALITY_LEVELS = ("fast", "balanced", "best")
RESEARCH_MODES = ("auto", "native", "searxng", "brave", "tavily", "duckduckgo", "wikipedia", "none")

DEFAULTS = {
    "default_provider": "",          # provider id, "none" to skip AI, "" to ask
    "quality": "balanced",           # which model tier to prefer
    "whisper_model": "base",
    "language": "",                  # "" lets Whisper detect the language
    "research_mode": "auto",
    "max_claims": 8,
    "fetch_pages": True,             # read top result pages, not only snippets
    "searxng_url": "",
    "local_base_url": "http://127.0.0.1:11434/v1",
    "models": {},                    # provider id -> pinned model name
    "base_urls": {},                 # provider/service id -> endpoint override
    "custom_providers": {},          # name -> {label, url, model, needs_key, key_url}; see providers/custom.py
    "export_dir": "auto",            # "auto", "" (off) or an absolute path
    "auto_open": False,
    "threads": 0,                    # 0 = automatic
    "http_timeout": 90,
    "factcheck_language": "",
}

_CHOICES = {
    "quality": QUALITY_LEVELS,
    "whisper_model": WHISPER_MODELS,
    "research_mode": RESEARCH_MODES,
}


def _coerce_custom(value):
    """Keep only well-formed custom provider entries (name -> fields); see providers/custom.py."""
    if not isinstance(value, dict):
        raise ValueError("custom_providers must be a JSON object")
    clean = {}
    for name, spec in value.items():
        if isinstance(spec, dict) and str(spec.get("url") or "").strip():
            clean[str(name)] = {"label": str(spec.get("label") or name)[:40], "url": str(spec["url"]).strip(),
                                "model": str(spec.get("model") or ""), "needs_key": bool(spec.get("needs_key")),
                                "key_url": str(spec.get("key_url") or "")}
    return clean


def settings_path():
    """Return the path of settings.json."""
    return os.path.join(env.config_dir(), "settings.json")


def _coerce(key, value):
    """Convert a raw value to the type of the default; raise ValueError if bad."""
    default = DEFAULTS[key]
    if isinstance(default, bool):
        if isinstance(value, bool):
            return value
        text = str(value).strip().lower()
        if text in ("1", "true", "yes", "y", "on"):
            return True
        if text in ("0", "false", "no", "n", "off", ""):
            return False
        raise ValueError("%s must be true or false" % key)
    if isinstance(default, int):
        number = int(value)
        if key == "max_claims" and not 1 <= number <= 25:
            raise ValueError("max_claims must be between 1 and 25")
        if key == "threads" and not 0 <= number <= 64:
            raise ValueError("threads must be between 0 and 64")
        if key == "http_timeout" and not 10 <= number <= 900:
            raise ValueError("http_timeout must be between 10 and 900 seconds")
        return number
    if key == "custom_providers":
        return _coerce_custom(value)
    if isinstance(default, dict):
        if not isinstance(value, dict):
            raise ValueError("%s must be a JSON object" % key)
        return {str(k): str(v) for k, v in value.items() if str(v).strip()}
    text = str(value).strip()
    if key in _CHOICES and text not in _CHOICES[key]:
        raise ValueError("%s must be one of: %s" % (key, ", ".join(_CHOICES[key])))
    if key in ("searxng_url", "local_base_url") and text:
        if not text.lower().startswith(("http://", "https://")):
            raise ValueError("%s must start with http:// or https://" % key)
        text = text.rstrip("/")
    return text


def load():
    """Return settings merged over defaults; unknown or invalid keys are ignored."""
    data = json.loads(json.dumps(DEFAULTS))
    try:
        with open(settings_path(), "r", encoding="utf-8") as handle:
            stored = json.load(handle)
    except (OSError, ValueError):
        stored = {}
    if isinstance(stored, dict):
        for key, value in stored.items():
            if key in DEFAULTS:
                try:
                    data[key] = _coerce(key, value)
                except (ValueError, TypeError):
                    pass
    _sync_providers(data)
    return data


def _sync_providers(data):
    """Offer the user's custom providers in every menu (imported late: providers import modules that use settings)."""
    try:
        from . import providers

        providers.sync(data)
    except ImportError:
        pass


def save(data):
    """Write settings atomically, keeping only known keys."""
    env.ensure_private_dir(env.config_dir())
    clean = {key: data.get(key, DEFAULTS[key]) for key in DEFAULTS}
    tmp_path = settings_path() + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as handle:
        json.dump(clean, handle, indent=2, sort_keys=True)
    os.replace(tmp_path, settings_path())


def set_value(data, key, value):
    """Validate and set one setting in data. Dotted keys reach into dicts."""
    if "." in key:
        parent, child = key.split(".", 1)
        if parent not in DEFAULTS or not isinstance(DEFAULTS[parent], dict):
            raise ValueError("Unknown setting: %s" % key)
        bucket = dict(data.get(parent) or {})
        if str(value).strip():
            bucket[child] = str(value).strip()
        else:
            bucket.pop(child, None)
        data[parent] = bucket
        return data
    if key not in DEFAULTS:
        raise ValueError("Unknown setting: %s (known: %s)" % (key, ", ".join(sorted(DEFAULTS))))
    data[key] = _coerce(key, value)
    return data


def resolve_export_dir(data):
    """Return the folder reports are copied to, or '' when exporting is off."""
    value = data.get("export_dir", "auto")
    if value == "auto":
        return env.shared_documents_dir()
    return os.path.expanduser(value) if value else ""
