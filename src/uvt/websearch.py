# ==============================================================================
#  Script Name      : websearch.py
#  Author           : Rocky Cooper (id10tmau5)
#  Version          : 2.1.1
#  Description      : Provider-independent evidence retrieval: SearXNG, Brave,
#                     Tavily and a keyless DuckDuckGo fallback, plus a page
#                     reader that pulls the passages most relevant to a claim
#                     and a source-quality ranking (official > academic >
#                     news > reference > fact-check > other > social).
#  Requirements     : Python 3.10+ (standard library only)
#  Associated Files : net.py, research.py
# ==============================================================================
"""Web search backends and page-text extraction."""

import html
import ipaddress
import re
import socket
import urllib.parse
import urllib.request
from html.parser import HTMLParser

from . import __version__, net

BROWSER_AGENT = "Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0"
MAX_PAGE_BYTES = 600000
EXCERPT_JOIN = " [...] "
# Wikimedia asks automated clients to identify themselves; anonymous browser-like agents are throttled first.
WIKI_AGENT = "UVT-Fact-Checker/%s (https://github.com/id10tmau5/uvt-fact-checker)" % __version__
BACKENDS = ("searxng", "brave", "tavily", "duckduckgo", "wikipedia")
BACKEND_LABELS = {
    "searxng": "SearXNG (self-hosted)",
    "brave": "Brave Search API",
    "tavily": "Tavily Search API",
    "duckduckgo": "DuckDuckGo (keyless fallback)",
    "wikipedia": "Wikipedia (keyless reference)",
}

TIER_ORDER = ("official", "academic", "news", "reference", "fact-check", "other", "social")
_TIER_DOMAINS = {
    "official": ("who.int", "europa.eu", "un.org", "sec.gov", "justice.gov", "congress.gov", "parliament.uk", "gov.uk"),
    "academic": ("nih.gov", "nature.com", "science.org", "thelancet.com", "nejm.org", "jamanetwork.com", "bmj.com",
                 "sciencedirect.com", "springer.com", "arxiv.org", "jstor.org", "cochranelibrary.com"),
    "fact-check": ("snopes.com", "politifact.com", "factcheck.org", "fullfact.org", "leadstories.com",
                   "factcheck.afp.com", "checkyourfact.com", "africacheck.org", "sciencefeedback.co"),
    "news": ("reuters.com", "apnews.com", "bbc.com", "bbc.co.uk", "npr.org", "pbs.org", "nytimes.com",
             "washingtonpost.com", "wsj.com", "theguardian.com", "bloomberg.com", "ft.com", "economist.com",
             "usatoday.com", "cbsnews.com", "nbcnews.com", "abcnews.go.com", "aljazeera.com", "dw.com"),
    "reference": ("wikipedia.org", "britannica.com", "history.com", "loc.gov", "archives.gov", "si.edu"),
    "social": ("facebook.com", "instagram.com", "tiktok.com", "x.com", "twitter.com", "reddit.com", "youtube.com",
               "youtu.be", "threads.net", "t.me", "rumble.com", "quora.com", "pinterest.com"),
}


def domain_of(url):
    """Return the host of a URL without a leading 'www.'."""
    try:
        host = urllib.parse.urlparse(url).netloc.lower().split("@")[-1].split(":")[0]
    except ValueError:
        return ""
    return host[4:] if host.startswith("www.") else host


def source_tier(url):
    """Classify a URL into a rough source-quality tier."""
    host = domain_of(url)
    if not host:
        return "other"
    for tier in ("social", "fact-check", "academic", "news", "reference", "official"):
        for domain in _TIER_DOMAINS[tier]:
            if host == domain or host.endswith("." + domain):
                return tier
    if re.search(r"\.(gov|mil|int)(\.[a-z]{2})?$", host) or re.search(r"\.gov\.[a-z]{2}$", host):
        return "official"
    if re.search(r"\.(edu|ac\.[a-z]{2})$", host) or ".edu." in host:
        return "academic"
    return "other"


def rank_results(results):
    """Sort results by source tier, keeping the engine's order within a tier."""
    return sorted(results, key=lambda item: TIER_ORDER.index(source_tier(item.get("url", ""))))


def _clean(text, limit=500):
    """Collapse whitespace, strip tags and trim a snippet."""
    text = re.sub(r"<[^>]+>", " ", html.unescape(str(text or "")))
    return re.sub(r"\s+", " ", text).strip()[:limit]


def _result(title, url, snippet, date=""):
    """Build one normalised search result."""
    return {"title": _clean(title, 200), "url": str(url or "").strip(), "snippet": _clean(snippet), "date": str(date or "")[:10]}


def search_searxng(query, base_url, timeout=30, count=8):
    """Query a SearXNG instance (its JSON output format must be enabled)."""
    url = net.with_query(net.join_url(base_url, "search"), {"q": query, "format": "json"})
    payload = net.request_json(url, timeout=timeout)
    rows = []
    for item in (payload.get("results") or [])[:count]:
        if isinstance(item, dict):
            rows.append(_result(item.get("title"), item.get("url"), item.get("content"), item.get("publishedDate")))
    return rows


def search_brave(query, api_key, timeout=30, count=8, base_url="https://api.search.brave.com/res/v1"):
    """Query the Brave Search API."""
    url = net.with_query(net.join_url(base_url, "web/search"), {"q": query, "count": count})
    payload = net.request_json(url, headers={"X-Subscription-Token": api_key}, timeout=timeout)
    rows = []
    for item in ((payload.get("web") or {}).get("results") or [])[:count]:
        if isinstance(item, dict):
            rows.append(_result(item.get("title"), item.get("url"), item.get("description"), item.get("page_age")))
    return rows


def search_tavily(query, api_key, timeout=30, count=8, base_url="https://api.tavily.com"):
    """Query the Tavily Search API."""
    payload = net.request_json(
        net.join_url(base_url, "search"),
        method="POST",
        headers={"Authorization": "Bearer " + api_key},
        body={"query": query, "max_results": count},
        timeout=timeout,
    )
    rows = []
    for item in (payload.get("results") or [])[:count]:
        if isinstance(item, dict):
            rows.append(_result(item.get("title"), item.get("url"), item.get("content"), item.get("published_date")))
    return rows


_DDG_LINK_RE = re.compile(r'<a[^>]+class="[^"]*result__a[^"]*"[^>]+href="([^"]+)"[^>]*>(.*?)</a>', re.S)
_DDG_SNIPPET_RE = re.compile(r'class="[^"]*result__snippet[^"]*"[^>]*>(.*?)</(?:a|td|div)>', re.S)


def parse_duckduckgo_html(page, count=8):
    """Extract results from DuckDuckGo's no-JavaScript results page."""
    links = _DDG_LINK_RE.findall(page)
    snippets = _DDG_SNIPPET_RE.findall(page)
    rows = []
    for index, (href, title) in enumerate(links):
        href = html.unescape(href)
        if href.startswith("//"):
            href = "https:" + href
        parsed = urllib.parse.urlparse(href)
        if "duckduckgo.com" in parsed.netloc and parsed.path.startswith("/l/"):
            target = urllib.parse.parse_qs(parsed.query).get("uddg", [""])[0]
            href = urllib.parse.unquote(target) if target else ""
        if "duckduckgo.com/y.js" in href or not net.is_http_url(href):
            continue   # adverts and malformed links
        snippet = snippets[index] if index < len(snippets) else ""
        rows.append(_result(title, href, snippet))
        if len(rows) >= count:
            break
    return rows


def search_duckduckgo(query, timeout=30, count=8, base_url="https://html.duckduckgo.com"):
    """Keyless fallback: scrape DuckDuckGo's HTML endpoint. May break or be rate limited."""
    url = net.with_query(net.join_url(base_url, "html/"), {"q": query})
    page = net.request_json(url, headers={"User-Agent": BROWSER_AGENT, "Accept": "text/html"}, timeout=timeout, expect_json=False)
    rows = parse_duckduckgo_html(page, count)
    if not rows and ("anomaly" in page.lower() or "challenge" in page.lower()):
        raise net.ApiError(net.RATE_LIMIT, "DuckDuckGo is asking for a human check; try again later or use another search backend.")
    return rows


def search_wikipedia(query, timeout=30, count=4, base_url="https://en.wikipedia.org/w"):
    """Search Wikipedia through its public API (no key, no bot check)."""
    url = net.with_query(net.join_url(base_url, "api.php"),
                         {"action": "query", "list": "search", "srsearch": query, "srlimit": count, "format": "json", "utf8": 1})
    payload = net.request_json(url, headers={"User-Agent": WIKI_AGENT}, timeout=timeout)
    site = base_url.rsplit("/w", 1)[0] if base_url.endswith("/w") else base_url
    rows = []
    for item in ((payload.get("query") or {}).get("search") or [])[:count]:
        if isinstance(item, dict) and item.get("title"):
            page = net.join_url(site, "wiki/" + urllib.parse.quote(str(item["title"]).replace(" ", "_")))
            rows.append(_result(str(item["title"]) + " - Wikipedia", page, item.get("snippet"), item.get("timestamp")))
    return rows


def available_backends(settings, keystore):
    """Return configured backends in preference order; the keyless ones are always last."""
    ready = []
    if settings.get("searxng_url"):
        ready.append("searxng")
    if keystore.has("brave"):
        ready.append("brave")
    if keystore.has("tavily"):
        ready.append("tavily")
    ready.append("duckduckgo")
    ready.append("wikipedia")       # no key, no bot check: the last line of defence for sources
    return ready


def search(backend, query, settings, keystore, count=8):
    """Run one query on one backend and return tier-ranked results."""
    timeout = min(int(settings.get("http_timeout") or 120), 45)
    overrides = settings.get("base_urls") or {}
    if backend == "searxng":
        rows = search_searxng(query, overrides.get("searxng") or settings.get("searxng_url"), timeout, count)
    elif backend == "brave":
        kwargs = {"base_url": overrides["brave"]} if overrides.get("brave") else {}
        rows = search_brave(query, keystore.get("brave"), timeout, count, **kwargs)
    elif backend == "tavily":
        kwargs = {"base_url": overrides["tavily"]} if overrides.get("tavily") else {}
        rows = search_tavily(query, keystore.get("tavily"), timeout, count, **kwargs)
    elif backend == "duckduckgo":
        kwargs = {"base_url": overrides["duckduckgo"]} if overrides.get("duckduckgo") else {}
        rows = search_duckduckgo(query, timeout, count, **kwargs)
    elif backend == "wikipedia":
        kwargs = {"base_url": overrides["wikipedia"]} if overrides.get("wikipedia") else {}
        rows = search_wikipedia(query, timeout, **kwargs)
    else:
        raise ValueError("Unknown search backend: %s" % backend)
    return rank_results([row for row in rows if net.is_http_url(row["url"])])


# -- page reading --------------------------------------------------------------
class _TextExtractor(HTMLParser):
    """Collect visible text from HTML, skipping scripts, styles and page chrome."""

    _SKIP = {"script", "style", "noscript", "svg", "nav", "footer", "header", "form", "aside", "iframe"}
    _BLOCK = {"p", "div", "br", "li", "h1", "h2", "h3", "h4", "tr", "section", "article", "blockquote"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self._depth = 0
        self.parts = []

    def handle_starttag(self, tag, attrs):
        """Enter skipped elements (scripts, styles) and break lines at block tags."""
        if tag in self._SKIP:
            self._depth += 1
        elif tag in self._BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        """Leave skipped elements and break lines at block tags."""
        if tag in self._SKIP and self._depth:
            self._depth -= 1
        elif tag in self._BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        """Keep text that is not inside a skipped element."""
        if not self._depth:
            self.parts.append(data)


def html_to_text(page):
    """Return the readable text of an HTML document, one paragraph per line."""
    parser = _TextExtractor()
    try:
        parser.feed(page)
    except Exception:
        return ""
    lines = [re.sub(r"[ \t\r\f\v]+", " ", line).strip() for line in "".join(parser.parts).split("\n")]
    return "\n".join(line for line in lines if len(line) > 40)


def is_public_host(url):
    """Return False for URLs that point at this machine or a private network.

    Pages to read come from search results, so refusing internal addresses
    stops a malicious result from making UVT probe the local network.
    """
    host = urllib.parse.urlparse(url).hostname or ""
    try:
        infos = socket.getaddrinfo(host, None)
    except (socket.gaierror, UnicodeError):
        return False
    for info in infos:
        try:
            address = ipaddress.ip_address(info[4][0].split("%")[0])
        except ValueError:
            return False
        mapped = getattr(address, "ipv4_mapped", None)
        if mapped is not None:
            address = mapped
        # is_global also excludes carrier-grade NAT space (100.64.0.0/10), which tailnets use.
        if not address.is_global or address.is_multicast:
            return False
    return True


class _PublicOnlyRedirects(urllib.request.HTTPRedirectHandler):
    """Refuse redirects that lead from a public page to an internal address."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        """Refuse redirects to non-HTTP URLs or private addresses (SSRF guard)."""
        if not net.is_http_url(newurl) or not is_public_host(newurl):
            return None
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_page_text(url, timeout=20, allow_private=False):
    """Download a page and return its readable text ('' on any problem)."""
    if not net.is_http_url(url) or not (allow_private or is_public_host(url)):
        return ""
    agent = WIKI_AGENT if domain_of(url).endswith(("wikipedia.org", "wikimedia.org")) else BROWSER_AGENT
    request = urllib.request.Request(url, headers={"User-Agent": agent, "Accept": "text/html,application/xhtml+xml"})
    opener = urllib.request.build_opener() if allow_private else urllib.request.build_opener(_PublicOnlyRedirects())
    try:
        with opener.open(request, timeout=timeout) as response:
            content_type = (response.headers.get("Content-Type") or "").lower()
            if "html" not in content_type and "text/plain" not in content_type:
                return ""
            raw = response.read(MAX_PAGE_BYTES)
            charset = response.headers.get_content_charset() or "utf-8"
    except Exception:
        return ""
    try:
        page = raw.decode(charset, errors="replace")
    except LookupError:
        page = raw.decode("utf-8", errors="replace")
    return html_to_text(page) if "html" in content_type else page


_STOPWORDS = frozenset(
    "the a an and or of to in on for with by at from as is was were be been are that this it its his her their "
    "who whom which what when where how did does do has have had not no than then into about over after before".split()
)


def keywords(text):
    """Return the meaningful lowercase words of a claim."""
    return [word for word in re.findall(r"[a-z0-9][a-z0-9'-]+", text.lower()) if word not in _STOPWORDS and len(word) > 2]


def relevance(text, claim):
    """Return how many distinct keywords of a claim appear in a piece of text.

    Search engines (full-text Wikipedia search above all) return pages that
    merely share one word with a claim; this score is what lets the engine
    drop them before they reach the model.
    """
    found = set(re.findall(r"[a-z0-9][a-z0-9'-]+", str(text or "").lower()))
    return sum(1 for word in set(keywords(claim)) if word in found)


def mentions_all(text, names):
    """Return True when a text mentions every name (matched on the last word, e.g. the surname)."""
    found = set(re.findall(r"[a-z0-9][a-z0-9'-]+", str(text or "").lower()))
    tokens = [re.findall(r"[a-z0-9][a-z0-9'-]+", str(name or "").lower()) for name in names]
    return bool(tokens) and all(words and words[-1] in found for words in tokens)


def _name_pattern(name):
    """Return a regex for a full name that tolerates possessives, plurals and hyphen/space differences."""
    words = re.findall(r"[a-z0-9]+", str(name or "").lower())
    if not words:
        return None
    return re.compile(r"(?<![a-z0-9])" + r"[\s\-]+".join(re.escape(word) for word in words) + r"(?:'?s)?(?![a-z0-9])")


def names_found(text, names):
    """Return how many of the names appear in full (first and last word together) in a text."""
    lowered = str(text or "").lower().replace("\u2019", "'")
    patterns = [pattern for pattern in (_name_pattern(name) for name in names) if pattern]
    return sum(1 for pattern in patterns if pattern.search(lowered))


def on_topic(passage, claim, names=(), min_topic=1):
    """Return True when one passage is about what a claim asserts, not just about who it names.

    The passage must share enough keywords with the claim, and at least one
    of them must be a word that is not part of a name or a bare number: a
    page that only repeats "Bill Gates" and "2015" says nothing about what
    he is claimed to have done.
    """
    found = set(re.findall(r"[a-z0-9][a-z0-9'-]+", str(passage or "").lower()))
    words = set(keywords(claim))
    if sum(1 for word in words if word in found) < needed_relevance(claim):
        return False
    name_words = set(keywords(" ".join(str(name or "") for name in names)))
    topic_words = {word for word in words if word not in name_words and not word.isdigit()}
    return not topic_words or sum(1 for word in topic_words if word in found) >= min(min_topic, len(topic_words))


def is_entity_page(title, entities):
    """Return True when a result's title is one of the named entities (e.g. its encyclopedia article)."""
    name = re.sub(r"\s+(?:-|\u2013|\|)\s+.*$", "", str(title or "")).strip().casefold()
    name = re.sub(r"\s*\([^)]*\)$", "", name)
    return bool(name) and any(name == str(entity or "").strip().casefold() for entity in entities)


def needed_relevance(claim):
    """Return the lowest relevance score a source must reach to be used for a claim."""
    return 3 if len(set(keywords(claim))) >= 6 else 2


def relevant_excerpt(page_text, claim, limit=1200):
    """Return the paragraphs of a page that best match the claim's keywords."""
    words = set(keywords(claim))
    if not page_text or not words:
        return ""
    scored = []
    for index, paragraph in enumerate(page_text.split("\n")):
        lowered = paragraph.lower()
        score = sum(1 for word in words if word in lowered)
        if score:
            scored.append((score, -index, paragraph))
    scored.sort(reverse=True)
    chosen = sorted(scored[:4], key=lambda item: -item[1])     # back to page order
    excerpt = EXCERPT_JOIN.join(item[2] for item in chosen)
    return excerpt[:limit]
