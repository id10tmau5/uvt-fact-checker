# ==============================================================================
#  Script Name      : report.py
#  Author           : Rocky Cooper (id10tmau5)
#  Version          : 2.1.0
#  Description      : Builds the Markdown report: metadata (URL provenance,
#                     provider, the models that actually produced content and
#                     the ones only attempted), shareable debunk, claim-by-claim
#                     findings with numbered clickable sources, rhetoric flags,
#                     summaries and the full timestamped transcript.
#  Requirements     : Python 3.10+
#  Associated Files : research.py (input), pipeline.py (caller)
# ==============================================================================
"""Markdown report builder."""

import re
import time

from . import __version__
from .websearch import domain_of

STATUS_COMPLETE = "complete"
STATUS_PARTIAL = "partial"
STATUS_TRANSCRIPT_ONLY = "transcript-only"


def md_escape(text):
    """Escape characters that would break Markdown link text or tables."""
    return re.sub(r"([\[\]|])", r"\\\1", str(text or "")).replace("\n", " ").strip()


def md_url(url):
    """Percent-encode the characters that could end a Markdown link or an HTML attribute early."""
    return re.sub(r"[\s()<>\"'`\[\]]", lambda match: "%%%02X" % ord(match.group(0)), str(url or ""))


def slugify(text, limit=40):
    """Return a filesystem-safe slug for report filenames."""
    slug = re.sub(r"[^A-Za-z0-9]+", "-", str(text or "")).strip("-")
    return slug[:limit].rstrip("-")


def report_filename(title, when=None):
    """Return a sortable, collision-resistant report filename."""
    stamp = time.strftime("%Y-%m-%d_%H%M%S", when or time.localtime())
    slug = slugify(title)
    return "UVT_%s%s.md" % (stamp, ("_" + slug) if slug else "")


def format_timestamp(seconds):
    """Return a transcript position as m:ss or h:mm:ss."""
    seconds = int(max(0, seconds or 0))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return "%d:%02d:%02d" % (hours, minutes, secs) if hours else "%d:%02d" % (minutes, secs)


def transcript_paragraphs(segments, full_text, window=45):
    """Group Whisper segments into timestamped paragraphs of about window seconds."""
    if not segments:
        return [full_text.strip()] if full_text.strip() else []
    paragraphs = []
    start = None
    texts = []
    for segment in segments:
        if start is None:
            start = segment.get("start", 0)
        texts.append(str(segment.get("text") or "").strip())
        if segment.get("end", 0) - start >= window:
            paragraphs.append("**[%s]** %s" % (format_timestamp(start), " ".join(t for t in texts if t)))
            start, texts = None, []
    if texts:
        paragraphs.append("**[%s]** %s" % (format_timestamp(start), " ".join(t for t in texts if t)))
    return paragraphs


def _attempt_summary(attempts):
    """Describe the attempts once per model, e.g. 'x (success x9, HTTP 503 x2), y (success)'."""
    totals = {}
    for attempt in attempts or []:
        outcomes = totals.setdefault(attempt["model"].replace("models/", ""), {})
        outcomes[attempt["outcome"]] = outcomes.get(attempt["outcome"], 0) + attempt.get("count", 1)
    parts = []
    for model, outcomes in totals.items():
        parts.append("%s (%s)" % (model, ", ".join(
            "%s x%d" % (outcome, count) if count > 1 else outcome for outcome, count in outcomes.items())))
    return ", ".join(parts)


def _meta_lines(meta):
    """Return the metadata block as a Markdown list (one item per line everywhere)."""
    rows = [("Date", meta.get("date"))]
    source = meta.get("source") or {}
    if source.get("kind") == "file":
        rows.append(("Source File", "`%s`" % source.get("input")))
    else:
        rows.append(("Input URL", source.get("input")))
        if source.get("canonical") and source.get("canonical") != source.get("input"):
            rows.append(("Resolved/Canonical URL", source.get("canonical")))
        if source.get("alternates"):
            rows.append(("Alternate URL(s)", ", ".join(source["alternates"])))
    if source.get("title"):
        rows.append(("Title", md_escape(source["title"])))
    if source.get("uploader"):
        rows.append(("Uploader", md_escape(source["uploader"])))
    if source.get("duration"):
        rows.append(("Duration", format_timestamp(source["duration"])))
    audit = meta.get("audit") or {}
    if audit.get("provider"):
        rows.append(("Provider", audit["provider"]))
        used = [m.replace("models/", "") for m in audit.get("models_used") or []]
        rows.append(("Model", ", ".join(used) if used else "none (no model produced content)"))
        if audit.get("attempts"):
            rows.append(("Attempted Models", _attempt_summary(audit["attempts"])))
    else:
        rows.append(("Provider", "none (AI analysis skipped)"))
    if meta.get("research_mode"):
        rows.append(("Research Mode", meta["research_mode"]))
    rows.append(("Transcript Model", "Whisper %s%s" % (meta.get("whisper_model", "?"),
                 (" (language: %s)" % meta["language"]) if meta.get("language") else "")))
    rows.append(("Report Status", meta.get("status", STATUS_COMPLETE)))
    rows.append(("Generated By", "UVT Fact Checker %s" % __version__))
    return ["- **%s:** %s" % (label, value) for label, value in rows if value]


def collect_sources(claims):
    """Number every distinct source once across all claims; return (list, url->n)."""
    ordered = []
    index = {}
    for claim in claims:
        for source in claim.get("sources") or []:
            url = source["url"]
            if url not in index:
                index[url] = len(ordered) + 1
                ordered.append(source)
    return ordered, index


def cited_first(claims, sources):
    """Return the sources with the ones a verdict actually cites first.

    The short list under the shareable summary should show what the findings
    rest on, not whatever happened to be retrieved first.
    """
    cited = []
    for claim in claims:
        own = claim.get("sources") or []
        for item in claim.get("evidence") or []:
            for number in item.get("sources") or []:
                if 1 <= number <= len(own) and own[number - 1]["url"] not in cited:
                    cited.append(own[number - 1]["url"])
        for match in claim.get("factchecks") or []:
            if match["url"] not in cited:
                cited.append(match["url"])
    rank = {url: position for position, url in enumerate(cited)}
    return sorted(sources, key=lambda source: rank.get(source["url"], len(rank)))


def _source_label(source):
    """Return 'Title - publisher (date)' for the sources list."""
    title = md_escape(source.get("title")) or domain_of(source["url"]) or "Source"
    extras = []
    host = domain_of(source["url"])
    if host and host.lower() not in title.lower():
        extras.append(host)
    if source.get("date"):
        extras.append(source["date"])
    if source.get("tier") and source["tier"] != "other":
        extras.append(source["tier"])
    return "[%s](%s)%s" % (title, md_url(source["url"]), (" - " + ", ".join(extras)) if extras else "")


def _refs(numbers):
    """Return ' [1][3]' style reference markers."""
    return (" " + "".join("[%d]" % n for n in numbers)) if numbers else ""


def _bullets(items, empty="None identified."):
    """Return a Markdown bullet list, or a placeholder sentence when empty."""
    return ["- " + str(item) for item in items] if items else [empty]


def build_report(meta, research, transcript, segments, failure_note=""):
    """Assemble the complete Markdown report and return it as one string."""
    out = ["# UVT GENERATED REPORT", ""]
    out.extend(_meta_lines(meta))
    out.extend(["", "---", ""])

    if research:
        claims = research["claims"]
        synthesis = research.get("synthesis") or {}
        sources, index = collect_sources(claims)

        if not research.get("grounded"):
            out.extend(["> **Not source-grounded.** No live sources were consulted for this report. The verdicts "
                        "below reflect the model's own knowledge and should be treated as leads, not findings.", ""])
        if research.get("grounded") and research.get("ungrounded_claims"):
            out.extend(["> **Partly source-grounded.** No live sources could be retrieved for %d of %d claims; those verdicts "
                        "rest on the model's own knowledge and are marked below." % (research["ungrounded_claims"], len(claims)), ""])
        if research.get("incomplete"):
            out.extend(["> **Incomplete analysis.** Parts of the research failed (details below), so this report is a "
                        "partial result.", ""])
        for warning in research.get("warnings") or []:
            out.append("> **Note:** %s" % warning)
        if research.get("warnings"):
            out.append("")

        out.extend(["## 1. Shareable Debunk", ""])
        out.append("**OVERALL VERDICT: %s**" % (synthesis.get("overall_verdict") or "See claim-by-claim findings"))
        out.append("")
        if synthesis.get("summary"):
            out.extend([synthesis["summary"], ""])
        if synthesis.get("strongest_points"):
            out.append("**Strongest evidence:**")
            out.extend("%d. %s" % (n, point) for n, point in enumerate(synthesis["strongest_points"], start=1))
            out.append("")
        if synthesis.get("gets_right"):
            out.append("**What the video gets right:**")
            out.extend(_bullets(synthesis["gets_right"][:3]))
            out.append("")
        if synthesis.get("leaves_out"):
            out.append("**What it leaves out:**")
            out.extend(_bullets(synthesis["leaves_out"][:3]))
            out.append("")
        if sources:
            out.append("**Sources:**")
            out.extend("- %s" % _source_label(source) for source in cited_first(claims, sources)[:5])
            out.append("")

        out.extend(["## 2. Overall Fact-Check TL;DR", ""])
        out.extend(_bullets(synthesis.get("tldr"), "No summary was produced; see the findings below."))
        out.append("")

        out.extend(["## 3. Claim-by-Claim Findings", ""])
        if not claims:
            out.extend(["No checkable factual claims were found in the transcript.", ""])
        for claim in claims:
            out.append("### Claim %d%s" % (claim["id"], (" (%s)" % claim["timestamp"]) if claim.get("timestamp") else ""))
            out.append("")
            out.append("- **Verdict:** %s" % claim["verdict"])
            out.append("- **Confidence:** %s" % claim["confidence"])
            out.append("- **Claim:** %s" % claim["claim"])
            if claim.get("quote"):
                out.append("- **In the video:** \"%s\"" % claim["quote"])
            out.append("- **Finding:** %s" % claim["finding"])
            if claim.get("evidence"):
                out.append("- **Evidence:**")
                for item in claim["evidence"]:
                    numbers = [index[claim["sources"][n - 1]["url"]] for n in item.get("sources") or []]
                    out.append("  - %s%s" % (item["point"], _refs(numbers)))
            if claim.get("context"):
                out.append("- **Missing context:** %s" % claim["context"])
            if claim.get("factchecks"):
                # Each rating belongs to the statement that publisher reviewed, which may differ from this claim.
                out.append("- **Published fact checks (related):**")
                for m in claim["factchecks"]:
                    out.append("  - %s reviewed \"%s\" and rated it \"%s\" [%d]" % (
                        md_escape(m["publisher"]) or domain_of(m["url"]), md_escape(m["claim_text"] or m["title"]),
                        md_escape(m["rating"]) or "n/a", index[m["url"]]))
            if claim.get("sources"):
                numbers = sorted(index[source["url"]] for source in claim["sources"])
                out.append("- **Sources:**%s" % _refs(numbers))
            elif claim.get("failed"):
                out.append("- **Sources:** none (this claim was not researched)")
            else:
                out.append("- **Sources:** none found. This verdict rests on the model's own knowledge, not on live sources.")
            out.append("")
        if research.get("skipped_claims"):
            out.extend(["### Claims Identified but Not Researched", "",
                        "%d further claim(s) were found. Only the %d most important checkable claims are researched "
                        "per run; raise the limit with `uvt --set max_claims=%d` (or `--max-claims` for one run)." % (
                            research["skipped_claims"], len(claims), len(claims) + research["skipped_claims"]), ""])
            for item in research.get("skipped_list") or []:
                out.append("- %s%s%s" % (
                    ("(%s) " % item["timestamp"]) if item.get("timestamp") else "", item["claim"],
                    "" if item.get("verifiable", True) else " *(judged not checkable)*"))
            out.append("")

        out.extend(["## 4. What the Video Gets Right", ""])
        out.extend(_bullets(synthesis.get("gets_right")))
        out.append("")
        out.extend(["## 5. Missing Context / Misleading Framing", ""])
        out.extend(_bullets(synthesis.get("leaves_out")))
        out.append("")
        out.extend(["## 6. Manipulation & Rhetoric Flags", ""])
        if synthesis.get("rhetoric"):
            for flag in synthesis["rhetoric"]:
                line = "- **%s**" % flag["technique"]
                if flag.get("example"):
                    line += " - \"%s\"" % flag["example"]
                if flag.get("why"):
                    line += " %s" % flag["why"]
                out.append(line)
        else:
            out.append("None identified.")
        out.append("")
        out.extend(["## 7. Video Content TL;DR", ""])
        out.extend(_bullets(synthesis.get("content_tldr"), "No content summary was produced."))
        out.append("")
        out.extend(["## 8. Research Sources", ""])
        if sources:
            out.extend("%d. %s" % (n, _source_label(source)) for n, source in enumerate(sources, start=1))
        else:
            out.append("No sources were retrieved.")
        out.append("")
        transcript_heading = "## 9. Full Video Transcript"
    else:
        out.extend(["## Analysis Status", ""])
        out.append(failure_note or "*AI analysis was skipped. This report contains the transcript only.*")
        out.extend(["", "---", ""])
        transcript_heading = "## Full Video Transcript"

    out.extend([transcript_heading, ""])
    paragraphs = transcript_paragraphs(segments, transcript)
    for paragraph in paragraphs:
        out.extend([paragraph, ""])
    out.extend(["---", "", disclaimer(analysed=bool(research))])
    return "\n".join(out).rstrip() + "\n"


def disclaimer(analysed):
    """Return the closing note every report carries.

    AI models can be confidently wrong and speech recognition mishears words,
    so each report says so where a reader who only skims will still see it.
    """
    parts = []
    if analysed:
        parts.append("The fact-check above was written by an AI model and can be wrong: "
                     "check the linked sources before relying on it or sharing it.")
    parts.append("The transcript was made automatically from a third-party video and may mishear words; "
                 "the video belongs to its creator.")
    return "*" + " ".join(parts) + "*"
