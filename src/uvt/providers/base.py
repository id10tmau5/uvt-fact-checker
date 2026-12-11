# ==============================================================================
#  Script Name      : base.py
#  Author           : Rocky Cooper (id10tmau5)
#  Version          : 2.1.1
#  Description      : The provider adapter contract plus the resilience logic
#                     every provider shares: model discovery, intentional
#                     ranking (never alphabetical), retries with backoff that
#                     respect Retry-After, fallback to the next model, and an
#                     audit trail of what was tried and what actually answered.
#  Requirements     : Python 3.10+
#  Associated Files : net.py, console.py, providers/*.py
# ==============================================================================
"""Shared provider adapter base class."""

import re
import time

from .. import console, health, net, progress

BACKOFF_SECONDS = (5, 15, 30)
MAX_ATTEMPTS_PER_MODEL = 3
MAX_MODELS_PER_CALL = 4
MAX_RETRY_WAIT = 60
MAX_CALL_SECONDS = 300      # one question to the provider may not hold the job longer than this
SEARCH_QUOTA_STRIKES = 2             # web-search quota errors before giving up on provider search
COOLDOWN_SLOW = 2 * 3600              # a model that timed out or was overloaded is tried last for this long
COOLDOWN_QUOTA = 6 * 3600            # a model whose request quota ran out is tried last for this long
QUALITY_ORDER = {
    "fast": ("fast", "balanced", "best"),
    "balanced": ("balanced", "fast", "best"),
    "best": ("best", "balanced", "fast"),
}


class LLMResult:
    """The outcome of one successful model call."""

    def __init__(self, text, model, citations=None, usage=None, truncated=False):
        self.text = text
        self.model = model
        self.citations = citations or []   # list of {"url":..., "title":...}
        self.usage = usage or {}
        self.truncated = truncated


class AllModelsFailed(Exception):
    """Raised when no candidate model produced a usable answer."""

    def __init__(self, message, last_error=None, errors=None):
        super().__init__(message)
        self.last_error = last_error
        self.errors = list(errors or ([last_error] if last_error else []))

    def kinds(self):
        """Return the set of error kinds seen across all attempts."""
        return {error.kind for error in self.errors}

    def first_of(self, kind):
        """Return the first error of a kind, or None."""
        return next((error for error in self.errors if error.kind == kind), None)


def version_tuple(text):
    """Turn '3.5' or '4-5' into (3, 5) for numeric (not alphabetical) sorting."""
    return tuple(int(part) for part in re.findall(r"\d+", text or "")[:3]) or (0,)


def dedupe_citations(citations):
    """Drop duplicate and non-http citations while keeping the first-seen order."""
    seen = set()
    clean = []
    for item in citations or []:
        url = str((item or {}).get("url") or "").strip()
        if not net.is_http_url(url) or url in seen:
            continue
        seen.add(url)
        clean.append({"url": url, "title": str(item.get("title") or "").strip(), "date": str(item.get("date") or "").strip()})
    return clean


class Provider:
    """Base class for one AI provider.

    Subclasses set the class attributes and implement discover() (optional),
    tier_of() and call(). Everything about retrying and falling back lives here
    so all providers behave the same way.
    """

    id = ""
    label = ""
    key_url = ""                 # where to create an API key (shown in the Keys tab and uvt --keys)
    default_base = ""
    native_search = False
    needs_key = True
    fallback_models = ()

    def __init__(self, api_key="", settings=None):
        self.api_key = api_key or ""
        self.settings = settings or {}
        self.base_url = (self.settings.get("base_urls") or {}).get(self.id) or self.default_base
        self.timeout = int(self.settings.get("http_timeout") or 120)
        self.quality = self.settings.get("quality") or "balanced"
        self.pinned = (self.settings.get("models") or {}).get(self.id, "")
        self.attempts = []        # audit trail: {"model", "outcome"}
        self.models_used = []     # models that actually produced content
        self._candidates = None
        self._last_dead_error = None
        self._cooled = set()
        self.inventory_time = ""

    # -- to be provided by subclasses ---------------------------------------
    def discover(self):
        """Return model ids from the provider's model-list endpoint (may raise)."""
        return []

    def tier_of(self, model_id):
        """Return 'fast', 'balanced', 'best' for a usable text model, else None."""
        return "balanced"

    def sort_key(self, model_id):
        """Return a key where larger means newer/preferred within a tier."""
        return version_tuple(model_id)

    def call(self, model, system, user, web_search=False, max_tokens=4096):
        """Send one request to one model and return an LLMResult (may raise ApiError)."""
        raise NotImplementedError

    # -- shared logic -------------------------------------------------------
    def rank(self, model_ids):
        """Order usable models: preferred quality tier first, newest first."""
        tiers = {"fast": [], "balanced": [], "best": []}
        for model_id in model_ids:
            tier = self.tier_of(model_id)
            if tier in tiers and model_id not in tiers[tier]:
                tiers[tier].append(model_id)
        order = QUALITY_ORDER.get(self.quality, QUALITY_ORDER["balanced"])
        ranked = {tier: sorted(tiers[tier], key=self.sort_key, reverse=True) for tier in order}
        # When one model family is overloaded its siblings usually are too, so after the two
        # newest models of the preferred tier, try the newest of each other tier before going
        # further back in the same family.
        head = ranked[order[0]][:2] + ranked[order[1]][:1] + ranked[order[2]][:1]
        tail = ranked[order[0]][2:] + ranked[order[1]][1:] + ranked[order[2]][1:]
        return head + tail

    def candidates(self):
        """Return the ordered list of models to try (discovered once per run)."""
        if self._candidates is not None:
            return self._candidates
        console.status("MODEL", "Discovering available %s models..." % self.label)
        discovered = []
        try:
            discovered = list(self.discover())
        except net.ApiError as exc:
            if exc.kind == net.AUTH:
                raise
            console.warn("Model list lookup failed (%s). Using the built-in fallback list." % exc)
        except Exception as exc:
            console.warn("Model list lookup failed (%s). Using the built-in fallback list." % exc)
        self.inventory_time = time.strftime("%Y-%m-%d %H:%M:%S")
        ordered = self.rank(discovered)
        if discovered:
            console.status("MODEL", "Found %d models, %d usable for analysis." % (len(discovered), len(ordered)))
        if not ordered:
            # Built-in names are a safety net for when discovery fails or finds nothing usable.
            ordered = list(self.fallback_models)
        if self.pinned:
            ordered = [self.pinned] + [m for m in ordered if m != self.pinned]
        # Models that timed out, were overloaded or ran out of quota in a recent run go to the back,
        # so a run does not spend minutes rediscovering the same failures. They are still tried last.
        self._cooled = {m for m in ordered if m != self.pinned and health.cooling(self._health_key(m))}
        if self._cooled and len(self._cooled) < len(ordered):
            ordered = [m for m in ordered if m not in self._cooled] + [m for m in ordered if m in self._cooled]
            console.status("MODEL", "%d model(s) that failed in a recent run will be tried last." % len(self._cooled))
        if not ordered:
            raise AllModelsFailed("No usable %s model was found." % self.label)
        console.status("MODEL", "Preferred model: %s" % ordered[0])
        self._candidates = ordered
        return ordered

    def _health_key(self, model):
        """Return the key under which a model's recent failures are remembered."""
        return "model:%s:%s" % (self.id, model)

    def _remember_failure(self, model, exc, web_search):
        """Remember a failure that is likely to repeat on the next run."""
        if exc.kind == net.TIMEOUT:
            health.mark(self._health_key(model), COOLDOWN_SLOW, "timed out")
        elif exc.kind in (net.SERVER, net.RATE_LIMIT):
            health.mark(self._health_key(model), COOLDOWN_SLOW, "overloaded (%s)" % exc.short())
        elif exc.kind == net.QUOTA and not web_search:
            health.mark(self._health_key(model), COOLDOWN_QUOTA, "request quota used up")

    def _promote(self, model):
        """Move a model that just worked to the front for the next call."""
        if self._candidates and model in self._candidates:
            self._candidates.remove(model)
            self._candidates.insert(0, model)

    def _retire(self, model, error):
        """Stop offering a model that is out of quota or does not exist for the rest of the run."""
        if self._candidates and model in self._candidates:
            self._candidates.remove(model)
        self._last_dead_error = error

    def _record(self, model, outcome):
        """Add one entry to the audit trail (consecutive duplicates are merged)."""
        if self.attempts and self.attempts[-1]["model"] == model and self.attempts[-1]["outcome"] == outcome:
            self.attempts[-1]["count"] += 1
        else:
            self.attempts.append({"model": model, "outcome": outcome, "count": 1})

    def generate(self, system, user, web_search=False, max_tokens=4096, purpose="analysis"):
        """Get an answer, retrying transient failures and falling back by model.

        Explicit safety/content blocks and authentication errors are raised
        immediately: fallback is for capacity problems, never a way around a
        provider's safeguards.
        """
        models = self.candidates()[:MAX_MODELS_PER_CALL]
        last_error = self._last_dead_error
        if not models:
            raise AllModelsFailed("No %s model is available any more. Last error: %s" % (self.label, last_error), last_error=last_error)
        started = time.time()
        errors = []
        for index, model in enumerate(models):
            for attempt in range(1, MAX_ATTEMPTS_PER_MODEL + 1):
                if time.time() - started > MAX_CALL_SECONDS:
                    console.warn("Giving up on this request after %s of waiting." % console.format_elapsed(time.time() - started))
                    raise AllModelsFailed(
                        "No %s model answered within %s. Last error: %s" % (
                            self.label, console.format_elapsed(MAX_CALL_SECONDS), last_error), last_error=last_error, errors=errors)
                try:
                    with console.Ticker("AI", "%s: waiting for %s" % (purpose.capitalize(), model), limit=self.timeout):
                        try:
                            result = self.call(model, system, user, web_search=web_search, max_tokens=max_tokens)
                        except net.ApiError:
                            raise
                        except Exception as exc:
                            # A 200 reply in an unexpected shape: treat like a server fault so it is retried and audited.
                            console.debug_exception("provider call")
                            raise net.ApiError(net.SERVER, "%s sent a reply UVT could not read (%s: %s)." % (
                                model, exc.__class__.__name__, exc))
                    if not (result.text or "").strip():
                        raise net.ApiError(net.EMPTY, "%s returned an empty response." % model)
                    self._record(model, "success")
                    if model not in self.models_used:
                        self.models_used.append(model)
                    self._promote(model)
                    if model in self._cooled:
                        self._cooled.discard(model)
                        health.forget(self._health_key(model))      # it recovered: no reason to hold it back next time
                    console.ok("Response received from %s." % model)
                    progress.engine("model", model.replace("models/", ""))
                    return result
                except net.ApiError as exc:
                    last_error = exc
                    errors.append(exc)
                    self._record(model, exc.short())
                    progress.engine("fallback", model.replace("models/", ""), exc.short())
                    if exc.kind in (net.AUTH, net.BLOCKED):
                        raise
                    # A request that hung until the timeout already cost minutes: try another model, not the same one.
                    if exc.kind in net.RETRYABLE and exc.kind != net.TIMEOUT and attempt < MAX_ATTEMPTS_PER_MODEL:
                        wait = exc.retry_after or BACKOFF_SECONDS[min(attempt - 1, len(BACKOFF_SECONDS) - 1)]
                        if wait > MAX_RETRY_WAIT:
                            console.warn("%s asked for a %ds wait; trying another model instead." % (model, wait))
                            self._remember_failure(model, exc, web_search)
                            break
                        console.warn("%s: %s Retrying in %ds (%d/%d)..." % (model, exc, wait, attempt, MAX_ATTEMPTS_PER_MODEL))
                        console.countdown("WAIT", "Retrying %s" % model.replace("models/", ""), wait)
                        continue
                    console.warn("%s did not produce a usable response (%s)." % (model, exc))
                    self._remember_failure(model, exc, web_search)
                    if exc.kind == net.NOT_FOUND or (exc.kind == net.QUOTA and not web_search):
                        # It will not recover during this run. A quota error on a web-search request is
                        # about the search allowance, so the model stays available for ordinary requests.
                        self._retire(model, exc)
                    if web_search and sum(1 for error in errors if error.kind == net.QUOTA) >= SEARCH_QUOTA_STRIKES:
                        # The search allowance belongs to the key, not to a model: asking more models changes nothing.
                        raise AllModelsFailed(
                            "%s web search is outside this key's quota. Last error: %s" % (self.label, exc),
                            last_error=exc, errors=errors)
                    break
            if index + 1 < len(models):
                console.status("MODEL", "Falling back to %s..." % models[index + 1])
        raise AllModelsFailed(
            "No %s model produced a usable response. Last error: %s" % (self.label, last_error),
            last_error=last_error,
            errors=errors,
        )

    def audit(self):
        """Return a summary of attempts for the report's metadata block."""
        return {
            "provider": self.label,
            "models_used": list(self.models_used),
            "attempts": list(self.attempts),
            "inventory_time": self.inventory_time,
        }
