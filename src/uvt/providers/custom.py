# ==============================================================================
#  Script Name      : custom.py
#  Author           : Rocky Cooper (id10tmau5)
#  Version          : 2.1.0
#  Description      : User-added AI providers: any OpenAI-compatible endpoint
#                     (OpenRouter, Groq, Mistral, Together, LM Studio, a remote
#                     Ollama, vLLM...) saved under a short name in settings and
#                     offered in every provider menu next to the built-in ones.
#                     Also the presets that fill in a known service's address.
#  Requirements     : Python 3.10+
#  Associated Files : openai_style.py (the request code), __init__.py
#                     (registry), ../settings.py ('custom_providers')
# ==============================================================================
"""Custom OpenAI-compatible providers defined by the user."""

import re
import urllib.parse

from .openai_style import chat_completion, list_model_ids
from .base import LLMResult, Provider

# Ids must work as a settings key and in the UVT_KEY_<NAME> environment variable.
NAME_RE = re.compile(r"^[a-z][a-z0-9_]{1,23}$")

# Well-known OpenAI-compatible services, so 'uvt --add-provider groq' needs nothing else.
# Each entry: label, base URL, whether a key is needed, and where to get one (checked November 2026).
PRESETS = {
    "openrouter": ("OpenRouter", "https://openrouter.ai/api/v1", True, "https://openrouter.ai/keys"),
    "groq": ("Groq", "https://api.groq.com/openai/v1", True, "https://console.groq.com/keys"),
    "mistral": ("Mistral AI", "https://api.mistral.ai/v1", True, "https://console.mistral.ai/api-keys"),
    "together": ("Together AI", "https://api.together.ai/v1", True, "https://api.together.ai/settings/api-keys"),
    "lmstudio": ("LM Studio (this computer)", "http://127.0.0.1:1234/v1", False, ""),
    "ollama": ("Ollama (this computer)", "http://127.0.0.1:11434/v1", False, ""),
}


class CustomError(ValueError):
    """A custom provider definition that cannot be used (bad name, address or clash)."""


def is_local_url(url):
    """Return True for an address on this device, where no key is normally needed."""
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    return host in ("localhost", "127.0.0.1", "::1") or host.endswith(".local")


def validate(name, url, reserved=()):
    """Check a new provider's name and address; return the cleaned (name, url) or raise CustomError."""
    name = str(name or "").strip().lower()
    if not NAME_RE.match(name):
        raise CustomError("Use 2-24 characters for the name: lowercase letters, digits and _, starting with a letter.")
    if name in reserved:
        raise CustomError("'%s' is already a provider name. Pick another one." % name)
    url = str(url or "").strip().rstrip("/")
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise CustomError("The address must start with http:// or https://, for example https://openrouter.ai/api/v1")
    if parsed.scheme == "http" and not is_local_url(url) and not _is_private_host(parsed.hostname or ""):
        raise CustomError("Plain http:// is only allowed for this device or your local network; the key would be sent "
                          "unencrypted. Use https:// for internet services.")
    return name, url


def _is_private_host(host):
    """Return True for a private network address (192.168.x.x, 10.x.x.x, ...): LAN servers often have no TLS."""
    import ipaddress

    try:
        return ipaddress.ip_address(host).is_private
    except ValueError:
        return False


def make_spec(name, url="", model="", label="", needs_key=None, reserved=()):
    """Build a stored definition from user input, filling the rest from a preset when the name is one."""
    preset = PRESETS.get(str(name or "").strip().lower())
    if preset and not url:
        label = label or preset[0]
        url = preset[1]
        needs_key = preset[2] if needs_key is None else needs_key
    name, url = validate(name, url, reserved)
    if needs_key is None:
        needs_key = not is_local_url(url)
    return name, {"label": (label or name).strip()[:40], "url": url, "model": str(model or "").strip(),
                  "needs_key": bool(needs_key), "key_url": preset[3] if preset else ""}


def provider_class(name, spec):
    """Create the adapter class for one stored definition."""

    class CustomProvider(Provider):
        """An OpenAI-compatible endpoint the user added."""

        id = name
        label = spec.get("label") or name
        key_url = spec.get("key_url") or ""
        default_base = spec.get("url") or ""
        needs_key = bool(spec.get("needs_key"))
        native_search = False                      # UVT does the research itself
        fallback_models = tuple(m for m in [spec.get("model") or ""] if m)
        custom = True

        def __init__(self, api_key="", settings=None):
            # A model saved with the provider wins unless the user pinned another one (models.<name> or --model).
            # Set before the base class reads the pinned model.
            settings = dict(settings or {})
            pinned = (settings.get("models") or {}).get(name)
            if not pinned and spec.get("model"):
                settings["models"] = dict(settings.get("models") or {}, **{name: spec["model"]})
            super().__init__(api_key, settings)
            self.timeout = max(self.timeout, 300)  # self-hosted models can be slow

        def discover(self):
            """List the endpoint's models (some services do not offer a list; the saved model is used then)."""
            return list_model_ids(self.base_url, self.api_key, self.timeout)

        def rank(self, model_ids):
            """Keep the service's own order, skipping embedding-only models."""
            return [m for m in model_ids if "embed" not in m.lower()]

        def call(self, model, system, user, web_search=False, max_tokens=4096):
            """Send one Chat Completions request."""
            text, citations, usage, truncated = chat_completion(self.base_url, self.api_key, model, system, user, self.timeout)
            return LLMResult(text, model, citations, usage, truncated)

    CustomProvider.__name__ = "CustomProvider_%s" % name
    return CustomProvider
