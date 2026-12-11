# ==============================================================================
#  Script Name      : mock_services.py
#  Author           : Rocky Cooper (id10tmau5)
#  Version          : 2.1.1
#  Description      : A local HTTP server that imitates every outside service
#                     UVT talks to (seven AI providers, four search backends,
#                     Google Fact Check and source web pages) so the whole
#                     pipeline can be tested offline with scripted failures.
#  Requirements     : Python 3.10+ (standard library only)
#  Associated Files : tests/test_*.py
# ==============================================================================
"""Mock AI, search and fact-check services for the test suite."""

import json
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CLAIMS = {
    "summary": "The video links Moderna, Fauci and Soros.",
    "claims": [
        {"claim": "Anthony Fauci was the first CEO of Moderna.", "quote": "first CEO of Moderna", "timestamp": "0:05",
         "type": "corporate", "importance": 5, "verifiable": True, "entities": ["Moderna", "Anthony Fauci"], "queries": ["Moderna first CEO"]},
        {"claim": "Robert Maxwell founded Pergamon Press.", "quote": "founder of Pergamon Press", "timestamp": "1:10",
         "type": "historical", "importance": 3, "verifiable": True, "queries": ["Robert Maxwell Pergamon Press"]},
        {"claim": "Anthony Fauci was the first CEO of Moderna", "importance": 2, "verifiable": True},
        {"claim": "This is a crazy world.", "importance": 1, "verifiable": False},
    ],
}
MISSED = {"claims": []}          # tests replace the list to simulate claims the first pass left out
VERDICT = {"verdict": "FALSE", "confidence": "High", "finding": "Records show otherwise.",
           "evidence": [{"point": "Stephane Bancel became CEO in 2011.", "sources": [1, 99]}], "context": ""}
SYNTH = {"overall_verdict": "Mostly False", "summary": "Most central claims fail verification.",
         "strongest_points": ["[C1] Fauci never worked at Moderna."], "gets_right": ["Maxwell did run Pergamon Press."],
         "leaves_out": ["Moderna was founded in 2010."], "tldr": ["Claim 1 is false."],
         "rhetoric": [{"technique": "Guilt by association", "example": "roommate of Gates", "why": "implies a link"}],
         "content_tldr": ["The narrator connects public figures."]}

GEMINI_MODELS = ["models/gemini-3.7-flash", "models/gemini-3.6-flash", "models/gemini-3.10-flash", "models/gemini-3.5-flash-lite",
                 "models/gemini-3.5-pro", "models/gemini-3.7-flash-preview", "models/gemini-embedding-001", "models/gemini-3.1-flash-image"]
OPENAI_MODELS = ["gpt-image-1", "gpt-5.5", "gpt-5.5-mini", "gpt-5-mini", "gpt-5-nano", "gpt-4o", "gpt-4o-transcribe", "gpt-5.5-2026-03-01",
                 "gpt-realtime", "text-embedding-3-large"]
ANTHROPIC_MODELS = [("claude-haiku-5-5", "2026-05-01T00:00:00Z"), ("claude-sonnet-5-5", "2026-05-01T00:00:00Z"),
                    ("claude-sonnet-4-5-20250929", "2025-09-29T00:00:00Z"), ("claude-opus-5-5", "2026-05-01T00:00:00Z")]


def pick_reply(system_text):
    """Choose the canned JSON answer that matches the stage being requested."""
    if "extract checkable factual claims" in system_text:
        return CLAIMS
    if "review a claim list for completeness" in system_text:
        return MISSED
    if "judging ONE claim" in system_text:
        return VERDICT
    return SYNTH


class MockState:
    """Scripted behaviour and a record of every request."""

    def __init__(self):
        self.lock = threading.Lock()
        self.script = {}      # key -> list of actions consumed one per request
        self.requests = []    # (method, path, headers, body)
        self.port = 0

    def next_action(self, key):
        """Pop the next scripted action for key ('' when none)."""
        with self.lock:
            queue = self.script.get(key)
            return queue.pop(0) if queue else ""

    def calls(self, fragment):
        """Return recorded requests whose path contains fragment."""
        with self.lock:
            return [request for request in self.requests if fragment in request[1]]

    def url(self, path=""):
        """Return the base URL of a mocked service."""
        return "http://127.0.0.1:%d/%s" % (self.port, path.lstrip("/"))


class MockHandler(BaseHTTPRequestHandler):
    """Routes requests to the fake services."""

    state = None
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def _reply(self, status, body, content_type="application/json", headers=None):
        data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        try:
            self.end_headers()
            self.wfile.write(data)
        except OSError:
            pass      # the client gave up (timeout tests do this on purpose)

    def _scripted(self, key):
        """Apply a scripted failure for key; return True when a reply was sent."""
        action = self.state.next_action(key)
        if not action:
            return False
        if action == "timeout":
            time.sleep(2.5)
            self._reply(200, {})
        elif action == "captcha":
            self._reply(200, b"<html><body>Unfortunately, bots use DuckDuckGo too. Please complete the following challenge "
                             b"to confirm this search was made by a human. anomaly-modal</body></html>", "text/html")
        elif action == "no-results":
            self._reply(200, {"query": {"search": []}, "results": [], "web": {"results": []}})
        elif action == "empty":
            return self._empty(key)
        elif action == "block":
            return self._block(key)
        elif action == "429-hard":
            self._reply(429, {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message":
                              "You exceeded your current quota. Quota exceeded for metric: generativelanguage.googleapis.com/"
                              "generate_content_free_tier_requests, limit: 20",
                              "details": [{"violations": [{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}]}]}})
        elif action == "429":
            self._reply(429, {"error": {"message": "Rate limit reached, please try again in 1s.", "type": "rate_limit_error"}},
                        headers={"Retry-After": "0"})
        else:
            self._reply(int(action), {"error": {"message": "scripted failure %s" % action}})
        return True

    def _empty(self, key):
        if key.startswith("gemini"):
            self._reply(200, {"candidates": [{"finishReason": "MAX_TOKENS", "content": {}}], "usageMetadata": {"thoughtsTokenCount": 6000}})
        elif key.startswith("anthropic"):
            self._reply(200, {"content": [], "stop_reason": "end_turn"})
        elif key.startswith(("openai", "xai")):
            self._reply(200, {"status": "completed", "output": []})
        else:
            self._reply(200, {"choices": [{"message": {"content": ""}, "finish_reason": "stop"}]})
        return True

    def _block(self, key):
        if key.startswith("gemini"):
            self._reply(200, {"promptFeedback": {"blockReason": "SAFETY"}})
        elif key.startswith("anthropic"):
            self._reply(200, {"content": [], "stop_reason": "refusal"})
        elif key.startswith(("openai", "xai")):
            self._reply(200, {"status": "completed", "output": [{"type": "message", "content": [{"type": "refusal", "refusal": "policy"}]}]})
        else:
            self._reply(200, {"choices": [{"message": {"content": ""}, "finish_reason": "content_filter"}]})
        return True

    def _record(self, body):
        with self.state.lock:
            self.state.requests.append((self.command, self.path, dict(self.headers.items()), body))

    def _source(self, number):
        return self.state.url("page/%d" % number)

    # -- GET -----------------------------------------------------------------
    def do_GET(self):
        self._record(None)
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        service = path.strip("/").split("/")[0]
        if path.endswith("/models"):
            if self._scripted(service + ":models"):
                return
            if service == "gemini":
                return self._reply(200, {"models": [{"name": name, "supportedGenerationMethods": ["generateContent"]} for name in GEMINI_MODELS]})
            if service == "anthropic":
                return self._reply(200, {"data": [{"id": mid, "created_at": created} for mid, created in ANTHROPIC_MODELS]})
            if service in ("openai",):
                return self._reply(200, {"data": [{"id": mid} for mid in OPENAI_MODELS]})
            if service == "xai":
                return self._reply(200, {"data": [{"id": mid} for mid in ("grok-4.7", "grok-4.7-fast", "grok-imagine-2", "grok-3-mini")]})
            if service == "deepseek":
                return self._reply(200, {"data": [{"id": "deepseek-chat"}, {"id": "deepseek-reasoner"}]})
            return self._reply(200, {"data": [{"id": "nomic-embed-text"}, {"id": "qwen3:8b"}, {"id": "llama3"}]})
        if service in ("searxng", "brave", "ddg", "factcheck", "wikipedia") and not path.startswith("/wikipedia/wiki/") and self._scripted(service):
            return
        if service == "wikipedia" and path.endswith("/api.php"):
            return self._reply(200, {"query": {"search": [
                {"title": "IG Farben", "snippet": "<span class=\"searchmatch\">IG Farben</span> was a German chemical conglomerate, seized by the Allies in 1945.",
                 "timestamp": "2026-09-01T10:00:00Z"},
                {"title": "Moderna", "snippet": "Moderna, Inc. is an American company founded in 2010 in Cambridge, Massachusetts.", "timestamp": "2026-10-02T10:00:00Z"},
                {"title": "Robert Maxwell", "snippet": "Robert Maxwell was a British media proprietor.", "timestamp": "2026-10-03T10:00:00Z"}]}})
        if service == "wikipedia":
            pages = {
                "IG_Farben": "IG Farben was a German chemical and pharmaceutical conglomerate formed in 1925 and broken up after 1945.",
                "Moderna": "Moderna was founded in 2010 in Cambridge, Massachusetts, and Stephane Bancel became CEO in 2011.",
                "Robert_Maxwell": "Robert Maxwell built Pergamon Press into a major academic publisher after acquiring it in 1951.",
            }
            body = "<html><body><p>%s</p></body></html>" % pages.get(path.rsplit("/", 1)[-1], "Nothing is known about this subject at all here.")
            return self._reply(200, body.encode(), "text/html; charset=utf-8")
        if service == "searxng":
            return self._reply(200, {"results": [
                {"title": "Moderna leadership", "url": self._source(1), "content": "Bancel has been CEO since 2011.", "publishedDate": "2024-01-02T00:00:00"},
                {"title": "Forum thread", "url": "https://www.reddit.com/r/x/1", "content": "someone said"},
                {"title": "SEC filing", "url": "https://www.sec.gov/moderna-10k", "content": "Annual report."}]})
        if service == "brave":
            return self._reply(200, {"web": {"results": [{"title": "Brave result", "url": self._source(2), "description": "<b>Moderna</b> was founded in 2010."}]}})
        if service == "ddg":
            target = urllib.parse.quote(self._source(3), safe="")
            page = ('<div class="result"><a rel="nofollow" class="result__a" href="//duckduckgo.com/l/?uddg=%s&amp;rut=abc">DDG <b>result</b></a>'
                    '<a class="result__snippet" href="x">Pergamon Press was founded by Maxwell.</a></div>'
                    '<div class="result"><a class="result__a" href="https://duckduckgo.com/y.js?ad=1">Advert</a></div>') % target
            return self._reply(200, page.encode(), "text/html")
        if service == "factcheck":
            return self._reply(200, {"claims": [{"text": "Fauci was Moderna CEO", "claimant": "Viral video", "claimReview": [
                {"publisher": {"name": "Example Check", "site": "factcheck.org"}, "url": "https://www.factcheck.org/2024/moderna-fauci/",
                 "title": "No, Fauci was not Moderna's CEO", "reviewDate": "2024-03-01T00:00:00Z", "textualRating": "False"}]}]})
        if service == "page":
            body = ("<html><head><script>var x=1;</script></head><body><nav>menu menu menu menu menu menu menu menu</nav>"
                    "<p>Moderna was founded in 2010 and Stephane Bancel became chief executive (CEO) in 2011, the company says.</p>"
                    "<p>Unrelated paragraph about gardening that is long enough to be kept by the reader.</p></body></html>")
            return self._reply(200, body.encode(), "text/html; charset=utf-8")
        self._reply(404, {"error": {"message": "not found"}})

    # -- POST ----------------------------------------------------------------
    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length).decode("utf-8") if length else ""
        body = json.loads(raw) if raw else {}
        self._record(body)
        path = urllib.parse.urlparse(self.path).path
        service = path.strip("/").split("/")[0]
        if service == "tavily":
            if self._scripted("tavily"):
                return
            return self._reply(200, {"results": [{"title": "Tavily result", "url": self._source(4), "content": "Moderna CEO history.", "published_date": "2023-05-05"}]})
        if service == "gemini":
            model = path.split("/gemini/")[1].split(":")[0]
            if self._scripted("gemini:" + model) or self._scripted("gemini"):
                return
            text = json.dumps(pick_reply(body["systemInstruction"]["parts"][0]["text"]))
            candidate = {"finishReason": "STOP", "content": {"parts": [{"thought": True, "text": "thinking"}, {"text": "```json\n" + text + "\n```"}]}}
            if body.get("tools"):
                candidate["groundingMetadata"] = {"groundingChunks": [{"web": {"uri": "https://vertexaisearch.cloud.google.com/redirect/abc", "title": "sec.gov"}}]}
            return self._reply(200, {"candidates": [candidate]})
        model = body.get("model", "")
        if self._scripted("%s:%s" % (service, model)) or self._scripted(service):
            return
        if service == "anthropic":
            text = json.dumps(pick_reply(body.get("system", "")))
            content = [{"type": "text", "text": text}]
            if body.get("tools"):
                content = [{"type": "web_search_tool_result", "content": [{"type": "web_search_result", "url": "https://www.sec.gov/a", "title": "SEC"}]},
                           {"type": "text", "text": text, "citations": [{"type": "web_search_result_location", "url": "https://www.reuters.com/b", "title": "Reuters"}]}]
            return self._reply(200, {"content": content, "stop_reason": "end_turn"})
        if path.endswith("/responses"):
            text = json.dumps(pick_reply(body.get("instructions", "")))
            notes = [{"type": "url_citation", "url": "https://www.sec.gov/c", "title": "SEC filing"}] if body.get("tools") else []
            reply = {"status": "completed", "output": [{"type": "web_search_call"}, {"type": "message", "content": [
                {"type": "output_text", "text": "Here you go: " + text, "annotations": notes}]}]}
            if service == "xai" and body.get("tools"):
                reply["citations"] = ["https://x.ai/source"]
            return self._reply(200, reply)
        if path.endswith("/chat/completions"):
            system = body["messages"][0]["content"]
            reply = {"choices": [{"message": {"content": json.dumps(pick_reply(system))}, "finish_reason": "stop"}]}
            if service == "perplexity":
                reply["citations"] = ["https://www.nih.gov/p"]
                reply["search_results"] = [{"title": "NIH page", "url": "https://www.nih.gov/p", "date": "2024-02-02"}]
            return self._reply(200, reply)
        self._reply(404, {"error": {"message": "not found"}})


def start():
    """Start the mock server on a free port; return (server, state)."""
    state = MockState()
    handler = type("Handler", (MockHandler,), {"state": state})
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    server.daemon_threads = True
    state.port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, state


def base_urls(state):
    """Return the settings 'base_urls' block that points UVT at the mocks."""
    urls = {name: state.url(name) for name in ("openai", "xai", "anthropic", "gemini", "deepseek", "perplexity", "local",
                                              "searxng", "brave", "tavily", "factcheck", "wikipedia")}
    urls["duckduckgo"] = state.url("ddg")
    urls["google_factcheck"] = state.url("factcheck")
    urls["allow_private_pages"] = "1"
    return urls
