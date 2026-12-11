# ==============================================================================
#  Script Name      : gemini.py
#  Author           : Rocky Cooper (id10tmau5)
#  Version          : 2.1.1
#  Description      : Google Gemini adapter. Carries over the v1.15.5-v1.15.7
#                     resilience work (stable-model filtering, safe response
#                     parsing, finish-reason diagnostics, thinking disabled on
#                     2.5 Flash) and adds Grounding with Google Search.
#  Requirements     : Python 3.10+
#  Associated Files : base.py, net.py
# ==============================================================================
"""Google / Gemini provider adapter."""

import re

from .. import net
from .base import LLMResult, Provider, dedupe_citations, version_tuple

HARD_FINISH_REASONS = frozenset({"SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII"})


def extract_text(payload, model_name):
    """Return the non-thought text of a Gemini response or raise a useful error.

    Gemini can answer HTTP 200 with no content parts. Instead of crashing on a
    missing key, report the finish reason so the caller can retry (empty but
    retryable) or stop (explicit safety block).
    """
    feedback = payload.get("promptFeedback") or {}
    if feedback.get("blockReason"):
        raise net.ApiError(net.BLOCKED, "%s blocked the prompt: %s" % (model_name, feedback["blockReason"]))
    candidates = payload.get("candidates") or []
    if not candidates:
        status = payload.get("modelStatus") or {}
        detail = status.get("message") or status.get("status") or "unknown"
        raise net.ApiError(net.EMPTY, "%s returned no candidates (model status: %s)." % (model_name, detail))
    candidate = candidates[0] or {}
    finish = candidate.get("finishReason") or "UNSPECIFIED"
    parts = (candidate.get("content") or {}).get("parts") or []
    texts = []
    for part in parts:
        if not isinstance(part, dict) or part.get("thought"):
            continue    # never mix internal reasoning into the report
        value = part.get("text")
        if isinstance(value, str) and value.strip():
            texts.append(value)
    if texts:
        return "".join(texts).strip(), finish
    usage = payload.get("usageMetadata") or {}
    details = ["finishReason=%s" % finish]
    if candidate.get("finishMessage"):
        details.append("finishMessage=%s" % candidate["finishMessage"])
    for label, key in (("promptTokens", "promptTokenCount"), ("candidateTokens", "candidatesTokenCount"), ("thoughtTokens", "thoughtsTokenCount")):
        if usage.get(key) is not None:
            details.append("%s=%s" % (label, usage[key]))
    message = "%s returned no usable text (%s)." % (model_name, ", ".join(details))
    raise net.ApiError(net.BLOCKED if finish in HARD_FINISH_REASONS else net.EMPTY, message)


def generation_config(model_name, max_tokens):
    """Return generation settings appropriate to the model family."""
    config = {"maxOutputTokens": max(max_tokens, 6144)}
    # Gemini 2.5 Flash can spend its whole output budget on thinking and return
    # nothing; for that fallback model, switch thinking off.
    if "gemini-2.5-flash" in model_name and "lite" not in model_name:
        config["thinkingConfig"] = {"thinkingBudget": 0}
    return config


class GeminiProvider(Provider):
    """Gemini via the generateContent REST API."""

    id = "gemini"
    label = "Google / Gemini"
    key_url = "https://aistudio.google.com/app/apikey"
    default_base = "https://generativelanguage.googleapis.com/v1beta"
    native_search = True
    fallback_models = (
        "models/gemini-3.7-flash",
        "models/gemini-3.6-flash",
        "models/gemini-3.5-flash",
        "models/gemini-2.5-flash",
        "models/gemini-3.5-flash-lite",
        "models/gemini-3.1-flash-lite",
        "models/gemini-2.5-flash-lite",
    )
    # Stable names only (no -preview, -exp, -latest, dated or image variants).
    _MODEL_RE = re.compile(r"^models/gemini-(\d+(?:\.\d+)*)-(pro|flash|flash-lite)$")
    _TIERS = {"flash-lite": "fast", "flash": "balanced", "pro": "best"}

    def _headers(self):
        """Send the key in a header so it never appears in a URL or a log."""
        return {"x-goog-api-key": self.api_key}

    def discover(self):
        """List models that support generateContent."""
        payload = net.request_json(
            net.join_url(self.base_url, "models") + "?pageSize=200", headers=self._headers(), timeout=min(self.timeout, 30)
        )
        ids = []
        for model in payload.get("models") or []:
            name = model.get("name", "") if isinstance(model, dict) else ""
            methods = model.get("supportedGenerationMethods") or []
            if name and (not methods or "generateContent" in methods):
                ids.append(name)
        return ids

    def tier_of(self, model_id):
        """Map flash-lite / flash / pro to fast / balanced / best."""
        match = self._MODEL_RE.match(model_id)
        return self._TIERS.get(match.group(2)) if match else None

    def sort_key(self, model_id):
        """Sort by numeric version so that 3.10 ranks above 3.7."""
        match = self._MODEL_RE.match(model_id)
        return version_tuple(match.group(1)) if match else (0,)

    def call(self, model, system, user, web_search=False, max_tokens=4096):
        """Send one generateContent request."""
        name = model if model.startswith("models/") else "models/" + model
        body = {
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "systemInstruction": {"parts": [{"text": system}]},
            "generationConfig": generation_config(name, max_tokens),
        }
        if web_search:
            body["tools"] = [{"google_search": {}}]
        payload = net.request_json(
            net.join_url(self.base_url, name + ":generateContent"),
            method="POST",
            headers=self._headers(),
            body=body,
            timeout=self.timeout,
        )
        text, finish = extract_text(payload, name)
        citations = []
        candidate = (payload.get("candidates") or [{}])[0] or {}
        for chunk in (candidate.get("groundingMetadata") or {}).get("groundingChunks") or []:
            web = chunk.get("web") if isinstance(chunk, dict) else None
            if isinstance(web, dict) and web.get("uri"):
                citations.append({"url": web.get("uri"), "title": web.get("title")})
        return LLMResult(text, model, dedupe_citations(citations), payload.get("usageMetadata") or {}, finish == "MAX_TOKENS")
