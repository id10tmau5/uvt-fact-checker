# ==============================================================================
#  Script Name      : anthropic.py
#  Author           : Rocky Cooper (id10tmau5)
#  Version          : 2.1.1
#  Description      : Anthropic Claude adapter (Messages API) with the server
#                     side web_search tool and its citation blocks.
#  Requirements     : Python 3.10+
#  Associated Files : base.py, net.py
# ==============================================================================
"""Anthropic / Claude provider adapter."""

from .. import net
from .base import LLMResult, Provider, dedupe_citations

API_VERSION = "2023-06-01"
WEB_SEARCH_TOOL = {"type": "web_search_20250305", "name": "web_search", "max_uses": 5}


class AnthropicProvider(Provider):
    """Claude via the Messages API."""

    id = "anthropic"
    label = "Anthropic / Claude"
    key_url = "https://platform.claude.com/settings/keys"
    default_base = "https://api.anthropic.com/v1"
    native_search = True
    fallback_models = ("claude-sonnet-5-5", "claude-haiku-5-5", "claude-opus-5-5")
    _TIERS = (("haiku", "fast"), ("sonnet", "balanced"), ("opus", "best"))

    def __init__(self, api_key="", settings=None):
        super().__init__(api_key, settings)
        self._created = {}

    def _headers(self):
        """Return the authentication and version headers."""
        return {"x-api-key": self.api_key, "anthropic-version": API_VERSION}

    def discover(self):
        """List Claude model ids and remember their release dates for ranking."""
        payload = net.request_json(
            net.join_url(self.base_url, "models") + "?limit=100", headers=self._headers(), timeout=min(self.timeout, 30)
        )
        ids = []
        for item in payload.get("data") or []:
            if isinstance(item, dict) and item.get("id"):
                ids.append(str(item["id"]))
                self._created[str(item["id"])] = str(item.get("created_at") or "")
        return ids

    def tier_of(self, model_id):
        """Map haiku / sonnet / opus to fast / balanced / best."""
        lowered = model_id.lower()
        if not lowered.startswith("claude"):
            return None
        for word, tier in self._TIERS:
            if word in lowered:
                return tier
        return None

    def sort_key(self, model_id):
        """Newest release first (the API reports a creation date per model)."""
        return self._created.get(model_id, "")

    def call(self, model, system, user, web_search=False, max_tokens=4096):
        """Send one Messages API request and collect text plus cited sources."""
        body = {
            "model": model,
            "max_tokens": max_tokens,
            "system": system,
            "messages": [{"role": "user", "content": user}],
        }
        if web_search:
            body["tools"] = [dict(WEB_SEARCH_TOOL)]
        payload = net.request_json(
            net.join_url(self.base_url, "messages"), method="POST", headers=self._headers(), body=body, timeout=self.timeout
        )
        stop_reason = payload.get("stop_reason") or ""
        if stop_reason == "refusal":
            raise net.ApiError(net.BLOCKED, "%s declined the request." % model)
        texts = []
        citations = []
        for block in payload.get("content") or []:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "text" and isinstance(block.get("text"), str):
                texts.append(block["text"])
                for cite in block.get("citations") or []:
                    if isinstance(cite, dict) and cite.get("url"):
                        citations.append({"url": cite.get("url"), "title": cite.get("title")})
            elif block.get("type") == "web_search_tool_result" and isinstance(block.get("content"), list):
                for result in block["content"]:
                    if isinstance(result, dict) and result.get("url"):
                        citations.append({"url": result.get("url"), "title": result.get("title"), "date": result.get("page_age")})
        return LLMResult("".join(texts).strip(), model, dedupe_citations(citations), payload.get("usage") or {}, stop_reason == "max_tokens")
