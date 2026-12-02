# ==============================================================================
#  Script Name      : __init__.py
#  Author           : Rocky Cooper (id10tmau5)
#  Version          : 2.1.0
#  Description      : Provider registry: the menu order, lookup by number, id
#                     or name, user-added providers, and a factory that builds
#                     a ready adapter.
#  Requirements     : Python 3.10+
#  Associated Files : base.py, openai_style.py, anthropic.py, gemini.py,
#                     custom.py (user-added providers)
# ==============================================================================
"""Provider registry."""

from .anthropic import AnthropicProvider
from .base import AllModelsFailed, LLMResult, Provider
from .gemini import GeminiProvider
from .openai_style import DeepSeekProvider, LocalProvider, OpenAIProvider, PerplexityProvider, XAIProvider

# Menu order is the same as v1.x so muscle memory still works.
PROVIDER_CLASSES = (
    OpenAIProvider,
    AnthropicProvider,
    GeminiProvider,
    PerplexityProvider,
    XAIProvider,
    DeepSeekProvider,
    LocalProvider,
)
BUILTIN_IDS = tuple(cls.id for cls in PROVIDER_CLASSES)
BY_ID = {cls.id: cls for cls in PROVIDER_CLASSES}
CUSTOM_CLASSES = []                 # user-added providers, refreshed by sync()
SKIP_LABEL = "Skip Fact-Check (no AI analysis)"

__all__ = ["AllModelsFailed", "LLMResult", "Provider", "PROVIDER_CLASSES", "BY_ID", "SKIP_LABEL", "resolve", "build", "menu",
           "sync", "all_classes"]


def sync(settings):
    """Load the user's custom providers from settings into the registry (call after loading settings).

    Built-in ids always win; an unusable stored entry is skipped rather than breaking the menu.
    """
    from .custom import CustomError, provider_class, validate

    for cls in CUSTOM_CLASSES:
        BY_ID.pop(cls.id, None)
    del CUSTOM_CLASSES[:]
    for name, spec in sorted(((settings or {}).get("custom_providers") or {}).items()):
        if not isinstance(spec, dict):
            continue
        try:
            validate(name, spec.get("url"), reserved=BUILTIN_IDS + ("none",))
        except CustomError:
            continue
        cls = provider_class(name, spec)
        CUSTOM_CLASSES.append(cls)
        BY_ID[cls.id] = cls


def all_classes():
    """Return the built-in provider classes followed by the user's custom ones."""
    return tuple(PROVIDER_CLASSES) + tuple(CUSTOM_CLASSES)


def menu():
    """Return [(number, id, label)] for the provider menu, ending with skip.

    Built-in providers keep the numbers 1-7 (as in v1.x); custom ones follow.
    """
    rows = [(str(index), cls.id, cls.label) for index, cls in enumerate(all_classes(), start=1)]
    rows.append(("0", "none", SKIP_LABEL))
    return rows


def resolve(value):
    """Turn a menu number, id or (partial) label into a provider id.

    Returns "none" for skip, or None when the value matches nothing.
    """
    text = str(value or "").strip().lower()
    if not text:
        return None
    if text in ("0", "none", "skip", "off", "no-ai"):
        return "none"
    for number, provider_id, label in menu():
        if text in (number, provider_id):
            return provider_id
    matches = [pid for _, pid, label in menu() if pid != "none" and text in label.lower()]
    return matches[0] if len(matches) == 1 else None


def build(provider_id, keystore, settings):
    """Create the adapter for provider_id with its key and settings."""
    cls = BY_ID[provider_id]
    return cls(api_key=keystore.get(provider_id), settings=settings)
