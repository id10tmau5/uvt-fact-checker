# ==============================================================================
#  Script Name      : net.py
#  Author           : Rocky Cooper (id10tmau5)
#  Version          : 2.1.1
#  Description      : Small HTTP layer on urllib: JSON requests with a timeout
#                     on every call, and one place that turns HTTP/network
#                     failures into a provider-neutral ApiError category
#                     (auth, quota, rate limit, server, timeout, ...).
#  Requirements     : Python 3.10+ (standard library only)
#  Associated Files : providers/*.py, websearch.py, factcheck.py
# ==============================================================================
"""HTTP helpers and provider-neutral error classification."""

import json
import re
import socket
import urllib.error
import urllib.parse
import urllib.request

USER_AGENT = "UVT-Fact-Checker/2 (+local research tool)"

# Error categories ("kind"). RETRYABLE kinds are worth trying again on the same
# model. NOT_FOUND, QUOTA and BAD_REQUEST move straight to the next model; AUTH
# and BLOCKED stop the call (see providers/base.py).
AUTH = "auth"
BAD_REQUEST = "bad_request"
NOT_FOUND = "not_found"
RATE_LIMIT = "rate_limit"
QUOTA = "quota"
SERVER = "server"
TIMEOUT = "timeout"
NETWORK = "network"
BLOCKED = "blocked"
EMPTY = "empty"

RETRYABLE = frozenset({RATE_LIMIT, SERVER, TIMEOUT, NETWORK, EMPTY})

_HARD_QUOTA_RE = re.compile(
    r"\b(credit balance|credits?|exceeded your current quota|quota exceeded|out of quota)\b",
    re.IGNORECASE,
)
# No word boundaries on purpose: Google quota ids look like "...RequestsPerDayPerProject...".
# "billing" is deliberately absent: Gemini mentions it in every 429, even per-minute ones.
_DAILY_OR_BILLING_RE = re.compile(r"per ?day|daily|insufficient_quota|billing_hard_limit", re.IGNORECASE)
_SOFT_LIMIT_RE = re.compile(
    r"\b(rate limit|rate_limit|ratelimit|per minute|perminute|temporar\w*|try again in|retry in|overloaded)\b",
    re.IGNORECASE,
)


_BAD_KEY_RE = re.compile(r"api[ _]key not valid|api_key_invalid|invalid api key|incorrect api key", re.IGNORECASE)
_NO_CREDIT_RE = re.compile(r"credit balance is too low|insufficient (?:credit|balance|funds)", re.IGNORECASE)


class ApiError(Exception):
    """A failed API call with a category the retry logic can act on."""

    def __init__(self, kind, message, status=None, retry_after=None):
        super().__init__(message)
        self.kind = kind
        self.status = status
        self.retry_after = retry_after

    def short(self):
        """Return a compact label such as 'HTTP 503' for the audit trail."""
        return ("HTTP %s" % self.status) if self.status else self.kind


def _parse_retry_after(headers, body_json):
    """Return a wait in seconds from Retry-After or a Google RetryInfo detail."""
    value = None
    try:
        value = headers.get("Retry-After") if headers else None
    except Exception:
        value = None
    if value:
        try:
            return max(1.0, float(value))
        except ValueError:
            pass
    error = body_json.get("error") if isinstance(body_json, dict) else None
    if isinstance(error, dict):
        for detail in error.get("details") or []:
            delay = detail.get("retryDelay") if isinstance(detail, dict) else None
            if isinstance(delay, str) and delay.endswith("s"):
                try:
                    return max(1.0, float(delay[:-1]))
                except ValueError:
                    pass
    return None


def _error_text(body_json, raw_body):
    """Return (text for classification, text for display) from an error body.

    Classification needs every code and quota id; the user only needs the
    provider's sentence, not "UNAVAILABLE | 503 |" repeated around it.
    """
    pieces = []
    display = ""
    if isinstance(body_json, dict):
        error = body_json.get("error")
        if isinstance(error, dict):
            for key in ("status", "type", "code", "message"):
                if error.get(key):
                    pieces.append(str(error[key]))
            display = str(error.get("message") or "")
            for detail in error.get("details") or []:
                if isinstance(detail, dict):
                    for violation in detail.get("violations") or []:
                        if isinstance(violation, dict) and violation.get("quotaId"):
                            pieces.append(str(violation["quotaId"]))
        elif isinstance(error, str):
            pieces.append(error)
            display = error
        for key in ("message", "detail"):
            if isinstance(body_json.get(key), str):
                pieces.append(body_json[key])
                display = display or body_json[key]
    if not pieces and raw_body:
        pieces.append(raw_body[:500])
        display = raw_body[:200]
    display = " ".join(display.split())
    if len(display) > 170:
        display = display[:170].rsplit(" ", 1)[0] + "..."
    return " | ".join(pieces), display


def classify_rate_limit(text, retry_after):
    """Decide whether a 429 is a hard quota ceiling or temporary throttling.

    Word-boundary matching matters: the v1 check looked for the substring
    "rate", which also matches "generate" and hid every Gemini quota error.
    """
    text = text or ""
    # A daily or billing ceiling will not clear in seconds, whatever else is said.
    if _DAILY_OR_BILLING_RE.search(text):
        return QUOTA
    hard = bool(_HARD_QUOTA_RE.search(text))
    soft = bool(_SOFT_LIMIT_RE.search(text))
    if hard and not soft and not retry_after:
        return QUOTA
    return RATE_LIMIT


def classify_http(status, text, retry_after=None):
    """Map an HTTP status (plus the error text) to an ApiError kind."""
    if status in (401, 403):
        return AUTH
    if status == 404:
        return NOT_FOUND
    if status == 429:
        return classify_rate_limit(text, retry_after)
    if status in (408, 504):
        return TIMEOUT
    if status in (409, 425) or status >= 500:
        return SERVER
    if status == 402:
        return QUOTA
    if status == 400 and _BAD_KEY_RE.search(text or ""):
        return AUTH             # Gemini reports an invalid key as 400
    if status == 400 and _NO_CREDIT_RE.search(text or ""):
        return QUOTA            # Anthropic reports an empty balance as 400
    return BAD_REQUEST


class _SameHostRedirects(urllib.request.HTTPRedirectHandler):
    """Follow redirects only within the same host, so API keys in headers never leak elsewhere."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        """Follow a redirect only within the same host, so a key header never leaks elsewhere."""
        if urllib.parse.urlparse(newurl).netloc.lower() != urllib.parse.urlparse(req.full_url).netloc.lower():
            return None
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = urllib.request.build_opener(_SameHostRedirects())


def request_json(url, method="GET", headers=None, body=None, timeout=120, expect_json=True):
    """Perform one HTTP request and return the decoded JSON (or text).

    Raises ApiError for every failure so callers handle one exception type.
    Secrets belong in headers, never in the URL, so they cannot leak into logs.
    """
    data = None
    request_headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if headers:
        request_headers.update(headers)
    if body is not None:
        data = json.dumps(body).encode("utf-8") if not isinstance(body, bytes) else body
        request_headers.setdefault("Content-Type", "application/json")
    request = urllib.request.Request(url, data=data, headers=request_headers, method=method)
    try:
        with _OPENER.open(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        raw_body = ""
        try:
            raw_body = exc.read().decode("utf-8", errors="replace")
        except Exception:
            pass
        try:
            body_json = json.loads(raw_body) if raw_body else {}
        except ValueError:
            body_json = {}
        retry_after = _parse_retry_after(exc.headers, body_json)
        text, display = _error_text(body_json, raw_body)
        kind = classify_http(exc.code, text, retry_after)
        message = "HTTP %s" % exc.code
        if display:
            message += ": " + display
        elif exc.reason:
            message += " " + str(exc.reason)
        raise ApiError(kind, message, status=exc.code, retry_after=retry_after)
    except (socket.timeout, TimeoutError):
        raise ApiError(TIMEOUT, "The request timed out after %ss." % timeout)
    except urllib.error.URLError as exc:
        reason = getattr(exc, "reason", exc)
        if isinstance(reason, (socket.timeout, TimeoutError)):
            raise ApiError(TIMEOUT, "The request timed out after %ss." % timeout)
        raise ApiError(NETWORK, "Network error: %s" % reason)
    except (ConnectionError, OSError) as exc:
        raise ApiError(NETWORK, "Network error: %s" % exc)
    if not expect_json:
        return raw
    try:
        return json.loads(raw) if raw.strip() else {}
    except ValueError:
        raise ApiError(SERVER, "The server returned a response that is not valid JSON.")


def join_url(base, path):
    """Join a base URL and a path without doubling or dropping slashes."""
    return base.rstrip("/") + "/" + path.lstrip("/")


def with_query(url, params):
    """Append URL-encoded query parameters, skipping empty values."""
    clean = {key: value for key, value in params.items() if value not in (None, "")}
    if not clean:
        return url
    return url + ("&" if "?" in url else "?") + urllib.parse.urlencode(clean)


def is_http_url(value):
    """Return True for a syntactically valid http(s) URL."""
    try:
        parsed = urllib.parse.urlparse(str(value).strip())
    except ValueError:
        return False
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)
