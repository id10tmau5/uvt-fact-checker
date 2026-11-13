# ==============================================================================
#  Script Name      : factcheck.py
#  Author           : Rocky Cooper (id10tmau5)
#  Version          : 2.0.0
#  Description      : Google Fact Check Tools client. Queried once per
#                     normalised claim (v1 sent the first 200 characters of the
#                     transcript, which almost never matched anything). The key
#                     is optional: without it this source is simply skipped.
#  Requirements     : Python 3.9+
#  Associated Files : net.py, research.py
# ==============================================================================
"""Google Fact Check Tools API client."""

from . import net

DEFAULT_BASE = "https://factchecktools.googleapis.com/v1alpha1"


def search_claims(query, api_key, language="", timeout=30, base_url=DEFAULT_BASE, limit=5):
    """Return published fact-checks that match a claim.

    An empty list means "no database match" - which is not evidence that the
    claim is true or false.
    """
    url = net.with_query(net.join_url(base_url, "claims:search"), {"query": query[:300], "pageSize": limit, "languageCode": language})
    payload = net.request_json(url, headers={"x-goog-api-key": api_key}, timeout=timeout)
    reviews = []
    seen = set()
    for claim in payload.get("claims") or []:
        if not isinstance(claim, dict):
            continue
        for review in claim.get("claimReview") or []:
            if not isinstance(review, dict):
                continue
            link = str(review.get("url") or "").strip()
            if not net.is_http_url(link) or link in seen:
                continue
            seen.add(link)
            publisher = review.get("publisher") or {}
            reviews.append(
                {
                    "claim_text": str(claim.get("text") or "").strip(),
                    "claimant": str(claim.get("claimant") or "").strip(),
                    "publisher": str(publisher.get("name") or publisher.get("site") or "").strip(),
                    "title": str(review.get("title") or "").strip(),
                    "url": link,
                    "rating": str(review.get("textualRating") or "").strip(),
                    "date": str(review.get("reviewDate") or claim.get("claimDate") or "")[:10],
                }
            )
    return reviews[:limit]
