# ==============================================================================
#  Script Name      : openai_style.py
#  Author           : Rocky Cooper (id10tmau5)
#  Version          : 2.1.0
#  Description      : Adapters for every provider that speaks an OpenAI-style
#                     API. OpenAI and xAI use the Responses API (which carries
#                     the built-in web_search tool); DeepSeek, Perplexity and
#                     Custom/Local use Chat Completions. One shared request
#                     function replaces the four copy-pasted blocks in v1.
#  Requirements     : Python 3.10+
#  Associated Files : base.py, net.py
# ==============================================================================
"""OpenAI-compatible provider adapters."""

import re

from .. import net
from .base import LLMResult, Provider, dedupe_citations, version_tuple

_BLOCK_WORDS = ("content_filter", "content_policy", "safety", "moderation")


def _bearer(api_key):
    """Return the Authorization header for a bearer token (empty when no key)."""
    return {"Authorization": "Bearer " + api_key} if api_key else {}


def _raise_if_blocked(exc):
    """Re-raise a 400 that is really a content-policy refusal as BLOCKED."""
    text = str(exc).lower()
    if exc.kind == net.BAD_REQUEST and any(word in text for word in _BLOCK_WORDS):
        raise net.ApiError(net.BLOCKED, "The provider blocked this request: %s" % exc, status=exc.status)
    raise exc


def list_model_ids(base_url, api_key, timeout):
    """Return ids from an OpenAI-style GET /models endpoint."""
    payload = net.request_json(net.join_url(base_url, "models"), headers=_bearer(api_key), timeout=min(timeout, 30))
    items = payload.get("data") if isinstance(payload, dict) else payload
    return [str(item.get("id")) for item in items or [] if isinstance(item, dict) and item.get("id")]


def chat_completion(base_url, api_key, model, system, user, timeout, max_tokens=None):
    """Call POST /chat/completions and return (text, citations, usage, truncated)."""
    body = {"model": model, "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
    if max_tokens:
        body["max_tokens"] = max_tokens
    try:
        payload = net.request_json(
            net.join_url(base_url, "chat/completions"), method="POST", headers=_bearer(api_key), body=body, timeout=timeout
        )
    except net.ApiError as exc:
        _raise_if_blocked(exc)
    choices = payload.get("choices") or []
    if not choices:
        raise net.ApiError(net.EMPTY, "%s returned no choices." % model)
    choice = choices[0] or {}
    finish = choice.get("finish_reason") or ""
    message = choice.get("message") or {}
    if finish == "content_filter" or message.get("refusal"):
        raise net.ApiError(net.BLOCKED, "%s declined the request (%s)." % (model, message.get("refusal") or finish))
    text = message.get("content") or ""
    if isinstance(text, list):
        text = "".join(part.get("text", "") for part in text if isinstance(part, dict))
    citations = []
    for result in payload.get("search_results") or []:
        if isinstance(result, dict):
            citations.append({"url": result.get("url"), "title": result.get("title"), "date": result.get("date")})
    for url in payload.get("citations") or []:
        if isinstance(url, str):
            citations.append({"url": url, "title": ""})
    for note in message.get("annotations") or []:
        inner = note.get("url_citation") if isinstance(note, dict) else None
        if isinstance(inner, dict):
            citations.append({"url": inner.get("url"), "title": inner.get("title")})
    return text.strip(), dedupe_citations(citations), payload.get("usage") or {}, finish == "length"


def responses_call(base_url, api_key, model, system, user, timeout, web_search=False, max_tokens=None):
    """Call POST /responses and return (text, citations, usage, truncated)."""
    body = {"model": model, "instructions": system, "input": [{"role": "user", "content": user}]}
    if web_search:
        body["tools"] = [{"type": "web_search"}]
    if max_tokens:
        body["max_output_tokens"] = max_tokens
    try:
        payload = net.request_json(
            net.join_url(base_url, "responses"), method="POST", headers=_bearer(api_key), body=body, timeout=timeout
        )
    except net.ApiError as exc:
        _raise_if_blocked(exc)
    error = payload.get("error")
    if isinstance(error, dict) and error.get("message"):
        raise net.ApiError(net.SERVER, "%s reported an error: %s" % (model, error.get("message")))
    texts = []
    citations = []
    for item in payload.get("output") or []:
        if not isinstance(item, dict) or item.get("type") != "message":
            continue
        for part in item.get("content") or []:
            if not isinstance(part, dict):
                continue
            if part.get("type") == "refusal":
                raise net.ApiError(net.BLOCKED, "%s declined the request (%s)." % (model, part.get("refusal") or "refusal"))
            if part.get("type") == "output_text" and isinstance(part.get("text"), str):
                texts.append(part["text"])
                for note in part.get("annotations") or []:
                    if isinstance(note, dict) and note.get("type") == "url_citation":
                        citations.append({"url": note.get("url"), "title": note.get("title")})
    for url in payload.get("citations") or []:      # xAI also lists sources at the top level
        if isinstance(url, str):
            citations.append({"url": url, "title": ""})
        elif isinstance(url, dict):
            citations.append({"url": url.get("url"), "title": url.get("title")})
    incomplete = payload.get("incomplete_details") or {}
    if incomplete.get("reason") == "content_filter":
        raise net.ApiError(net.BLOCKED, "%s stopped the response for content-policy reasons." % model)
    truncated = payload.get("status") == "incomplete"
    return "".join(texts).strip(), dedupe_citations(citations), payload.get("usage") or {}, truncated


class OpenAIProvider(Provider):
    """OpenAI via the Responses API, with the built-in web_search tool."""

    id = "openai"
    label = "OpenAI / ChatGPT"
    key_url = "https://platform.openai.com/api-keys"
    default_base = "https://api.openai.com/v1"
    native_search = True
    fallback_models = ("gpt-5.5", "gpt-5.4", "gpt-5-mini")
    # Plain chat families only: "gpt-5.5", "gpt-5-mini", "gpt-6-nano". Dated
    # snapshots, image, audio, realtime, search and codex variants never match,
    # which is what the alphabetical sort in v1 got wrong (it picked gpt-image-1).
    _MODEL_RE = re.compile(r"^gpt-(\d+(?:\.\d+)?)(?:-(mini|nano))?$")

    def discover(self):
        """List OpenAI model ids."""
        return list_model_ids(self.base_url, self.api_key, self.timeout)

    def tier_of(self, model_id):
        """Map gpt-N / gpt-N-mini / gpt-N-nano to best / balanced / fast."""
        match = self._MODEL_RE.match(model_id)
        if not match or version_tuple(match.group(1)) < (5,):
            return None
        return {"mini": "balanced", "nano": "fast"}.get(match.group(2), "best")

    def call(self, model, system, user, web_search=False, max_tokens=4096):
        """Send one Responses API request."""
        text, citations, usage, truncated = responses_call(
            self.base_url, self.api_key, model, system, user, self.timeout, web_search=web_search, max_tokens=max_tokens * 2
        )
        return LLMResult(text, model, citations, usage, truncated)


class XAIProvider(Provider):
    """xAI Grok via its OpenAI-compatible Responses API and web_search tool."""

    id = "xai"
    label = "xAI / Grok"
    key_url = "https://console.x.ai/team/default/api-keys"
    default_base = "https://api.x.ai/v1"
    native_search = True
    fallback_models = ("grok-4.7",)
    _SKIP = ("image", "imagine", "vision", "video", "code", "tts", "voice", "embed")

    def discover(self):
        """List xAI model ids."""
        return list_model_ids(self.base_url, self.api_key, self.timeout)

    def tier_of(self, model_id):
        """Treat general Grok chat models as usable; 'fast'/'mini' are cheaper tiers."""
        lowered = model_id.lower()
        if not lowered.startswith("grok-") or any(word in lowered for word in self._SKIP):
            return None
        if "mini" in lowered:
            return "fast"
        if "fast" in lowered:
            return "balanced"
        return "best"

    def rank(self, model_ids):
        """Rank as usual, but default to the flagship: xAI tier names are less regular."""
        ordered = super().rank(model_ids)
        if self.quality == "balanced":
            best = [m for m in ordered if self.tier_of(m) == "best"]
            ordered = sorted(best, key=self.sort_key, reverse=True) + [m for m in ordered if m not in best]
        return ordered

    def call(self, model, system, user, web_search=False, max_tokens=4096):
        """Send one Responses API request."""
        text, citations, usage, truncated = responses_call(
            self.base_url, self.api_key, model, system, user, self.timeout, web_search=web_search, max_tokens=max_tokens * 2
        )
        return LLMResult(text, model, citations, usage, truncated)


class DeepSeekProvider(Provider):
    """DeepSeek via Chat Completions (no built-in web search)."""

    id = "deepseek"
    label = "DeepSeek / DeepSeek"
    key_url = "https://platform.deepseek.com/api_keys"
    default_base = "https://api.deepseek.com"
    fallback_models = ("deepseek-chat", "deepseek-reasoner")

    def discover(self):
        """List DeepSeek model ids."""
        return list_model_ids(self.base_url, self.api_key, self.timeout)

    def tier_of(self, model_id):
        """Reasoning models are the 'best' tier; chat models are 'balanced'."""
        lowered = model_id.lower()
        if not lowered.startswith("deepseek"):
            return None
        return "best" if "reason" in lowered else "balanced"

    def call(self, model, system, user, web_search=False, max_tokens=4096):
        """Send one Chat Completions request."""
        text, citations, usage, truncated = chat_completion(
            self.base_url, self.api_key, model, system, user, self.timeout, max_tokens=max_tokens
        )
        return LLMResult(text, model, citations, usage, truncated)


class PerplexityProvider(Provider):
    """Perplexity Sonar: every answer is web-grounded and returns its sources."""

    id = "perplexity"
    label = "Perplexity AI / Perplexity"
    key_url = "https://console.perplexity.ai"
    default_base = "https://api.perplexity.ai"
    native_search = True
    fallback_models = ("sonar-pro", "sonar")
    _TIERS = {"sonar": "fast", "sonar-pro": "balanced", "sonar-reasoning-pro": "best"}

    def discover(self):
        """Perplexity has no model-list endpoint; return the documented names."""
        return list(self._TIERS)

    def tier_of(self, model_id):
        """Look the model up in the documented tier table."""
        return self._TIERS.get(model_id)

    def sort_key(self, model_id):
        """All listed models are current, so there is nothing to order by."""
        return (0,)

    def call(self, model, system, user, web_search=False, max_tokens=4096):
        """Send one Chat Completions request (search is always on for Sonar)."""
        text, citations, usage, truncated = chat_completion(
            self.base_url, self.api_key, model, system, user, self.timeout, max_tokens=max_tokens
        )
        return LLMResult(text, model, citations, usage, truncated)


class LocalProvider(Provider):
    """Any OpenAI-compatible endpoint: Ollama, LM Studio, llama.cpp, vLLM, ...

    The endpoint comes from the local_base_url setting (default: Ollama on
    this machine) and the model from 'models.local', or the first one listed.
    """

    id = "local"
    label = "Custom / Local"
    default_base = "http://127.0.0.1:11434/v1"
    needs_key = False
    fallback_models = ("llama3",)

    def __init__(self, api_key="", settings=None):
        super().__init__(api_key, settings)
        overrides = (self.settings.get("base_urls") or {})
        self.base_url = overrides.get(self.id) or self.settings.get("local_base_url") or self.default_base
        self.timeout = max(self.timeout, 600)   # local models on small hardware are slow

    def discover(self):
        """List whatever the local server offers."""
        return list_model_ids(self.base_url, self.api_key, self.timeout)

    def rank(self, model_ids):
        """Keep the server's own order, skipping embedding-only models."""
        return [m for m in model_ids if "embed" not in m.lower()]

    def call(self, model, system, user, web_search=False, max_tokens=4096):
        """Send one Chat Completions request."""
        text, citations, usage, truncated = chat_completion(
            self.base_url, self.api_key, model, system, user, self.timeout, max_tokens=None
        )
        return LLMResult(text, model, citations, usage, truncated)
