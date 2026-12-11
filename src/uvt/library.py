# ==============================================================================
#  Script Name      : library.py
#  Author           : Rocky Cooper (id10tmau5)
#  Version          : 2.1.1
#  Description      : The report library behind the web interface: per-report
#                     notes, #tags, lock and pin flags; header parsing and
#                     search; splitting a report into copyable sections; bulk
#                     delete into a 30-day trash with restore; and zip export
#                     of reports, optionally as a diagnostics bundle.
#  Requirements     : Python 3.10+
#  Associated Files : <reports folder>/.uvt-library.json (notes, tags, flags),
#                     <reports folder>/.uvt-trash/ (deleted reports + index.json),
#                     webui.py (consumer), health.py, deps.py, settings.py
# ==============================================================================
"""Report library: metadata, search, sections, trash and zip export."""

import io
import json
import os
import platform
import re
import threading
import time
import zipfile

from . import __version__, env

META_FILE = ".uvt-library.json"
TRASH_DIR = ".uvt-trash"
TRASH_INDEX = "index.json"
TRASH_DAYS = 30
MAX_NOTES = 4000
MAX_TAGS = 20
MAX_TAG_LENGTH = 32
LOG_TAIL_LINES = 3000
REPORT_NAME_RE = re.compile(r"^[\w.\- ]+\.md$")
_TAG_RE = re.compile(r"[^\w\-]+", re.UNICODE)
_SECRET_PATTERNS = (
    re.compile(r"(?i)([?&](?:key|api_key|apikey|token)=)[^&\s\"']+"),
    re.compile(r"(?i)(bearer\s+)[\w.\-]+"),
    re.compile(r"AIza[0-9A-Za-z_\-]{20,}"),
    re.compile(r"\b(?:sk|xai|pplx|tvly|BSA)[-_][0-9A-Za-z_\-]{16,}"),
)

_lock = threading.RLock()
_header_cache = {}


class LibraryError(Exception):
    """A library request that cannot be done (shown to the user as is)."""


# -- paths and storage -------------------------------------------------------------
def folder():
    """Return the reports folder."""
    return env.output_dir()


def valid_name(name):
    """Return True for a plain report file name (no folders, ends in .md)."""
    return isinstance(name, str) and bool(REPORT_NAME_RE.match(name)) and name == os.path.basename(name)


def report_path(name):
    """Return the full path of an existing report, or None."""
    if not valid_name(name):
        return None
    path = os.path.join(folder(), name)
    return path if os.path.isfile(path) else None


def _read_json(path, default):
    """Read a JSON file; a missing or damaged file gives the default."""
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, type(default)) else default
    except (OSError, ValueError):
        return default


def _write_json(path, data):
    """Write a JSON file atomically."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    temp = path + ".tmp"
    with open(temp, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=1, sort_keys=True, ensure_ascii=False)
    os.replace(temp, path)


def _meta_path():
    """Return the path of the library's metadata file (tags, locks, titles)."""
    return os.path.join(folder(), META_FILE)


def load_meta():
    """Return {report name: {notes, tags, locked, pinned, pinned_at}}."""
    data = _read_json(_meta_path(), {})
    reports = data.get("reports")
    return reports if isinstance(reports, dict) else {}


def _save_meta(reports):
    """Write the metadata for all reports in one atomic step."""
    _write_json(_meta_path(), {"version": 1, "reports": reports})


def meta_for(name, reports=None):
    """Return the metadata of one report with defaults filled in."""
    entry = (reports if reports is not None else load_meta()).get(name) or {}
    return {
        "notes": str(entry.get("notes") or ""),
        "tags": [str(tag) for tag in entry.get("tags") or []],
        "locked": bool(entry.get("locked")),
        "pinned": bool(entry.get("pinned")),
        "pinned_at": entry.get("pinned_at") or 0,
    }


def normalise_tags(values):
    """Turn user input ('#Work, client-a') into clean, unique, lower-case tags."""
    if isinstance(values, str):
        values = re.split(r"[\s,]+", values)
    tags = []
    for value in values or []:
        tag = _TAG_RE.sub("", str(value).strip().lstrip("#").lower())[:MAX_TAG_LENGTH]
        if tag and tag not in tags:
            tags.append(tag)
    return tags[:MAX_TAGS]


def update_meta(name, changes):
    """Change notes, tags, locked or pinned for one report. Returns the new metadata."""
    if not report_path(name):
        raise LibraryError("Report not found.")
    with _lock:
        reports = load_meta()
        entry = meta_for(name, reports)
        if "notes" in changes:
            notes = str(changes["notes"] or "")
            if len(notes) > MAX_NOTES:
                raise LibraryError("Notes are limited to %d characters." % MAX_NOTES)
            entry["notes"] = notes
        if "tags" in changes:
            entry["tags"] = normalise_tags(changes["tags"])
        if "locked" in changes:
            entry["locked"] = bool(changes["locked"])
        if "pinned" in changes:
            pinned = bool(changes["pinned"])
            if pinned and not entry["pinned"]:
                entry["pinned_at"] = int(time.time())
            entry["pinned"] = pinned
            if not pinned:
                entry["pinned_at"] = 0
        reports[name] = entry
        _save_meta(reports)
    return entry


# -- header parsing ----------------------------------------------------------------
def parse_report(text):
    """Extract the fields the library shows and searches from a report's text."""
    fields = {}
    for match in re.finditer(r"^- \*\*([^*]+):\*\* (.*)$", text.split("\n## ", 1)[0], re.M):
        fields[match.group(1).strip().lower()] = match.group(2).strip()
    verdict = re.search(r"^\*\*OVERALL VERDICT: (.+?)\*\*\s*$", text, re.M)
    verdicts = re.findall(r"^- \*\*Verdict:\*\* (.+)$", text, re.M)
    counts = {}
    for item in verdicts:
        counts[item.strip()] = counts.get(item.strip(), 0) + 1
    return {
        "title": fields.get("title", ""),
        "url": fields.get("input url", ""),
        "uploader": fields.get("uploader", ""),
        "duration": fields.get("duration", ""),
        "date": fields.get("date", ""),
        "model": fields.get("model", ""),
        "provider": fields.get("provider", ""),
        "research": fields.get("research mode", ""),
        "status": fields.get("report status", ""),
        "verdict": verdict.group(1).strip() if verdict else "",
        "claims": len(re.findall(r"^### Claim \d+", text, re.M)),
        "verdicts": counts,
        "claim_text": " ".join(re.findall(r"^- \*\*Claim:\*\* (.+)$", text, re.M)),
    }


def _header(path):
    """Parse a report once per version of the file."""
    stat = os.stat(path)
    key = (stat.st_mtime, stat.st_size)
    cached = _header_cache.get(path)
    if cached and cached[0] == key:
        return cached[1]
    with open(path, encoding="utf-8", errors="replace") as handle:
        parsed = parse_report(handle.read())
    _header_cache[path] = (key, parsed)
    return parsed


def _matches(row, terms, tags, body_path):
    """Return True when a report matches every search term and tag."""
    if any(tag not in row["tags"] for tag in tags):
        return False
    if not terms:
        return True
    haystack = " ".join([row["name"], row["title"], row["url"], row["uploader"], row["verdict"], row["notes"],
                         " ".join(row["tags"]), row["claim_text"], row["date"]]).lower()
    missing = [term for term in terms if term not in haystack]
    if missing and body_path:
        with open(body_path, encoding="utf-8", errors="replace") as handle:
            body = handle.read().lower()
        missing = [term for term in missing if term not in body]
    return not missing


def list_reports(query="", pinned_only=False, locked_only=False, full_text=False):
    """Return reports (pinned first, then newest) with metadata, filtered by a search."""
    purge_trash()
    base = folder()
    reports = load_meta()
    # "quoted phrases" stay together; #words are tags; everything else must appear somewhere.
    words = [phrase or word for phrase, word in re.findall(r'"([^"]+)"|(\S+)', str(query or "").lower()) if phrase or word]
    tags = normalise_tags([word for word in words if word.startswith("#")])
    terms = [word for word in words if not word.startswith("#")]
    rows = []
    tag_counts = {}
    if os.path.isdir(base):
        for name in os.listdir(base):
            path = os.path.join(base, name)
            if not (name.endswith(".md") and os.path.isfile(path) and valid_name(name)):
                continue
            meta = meta_for(name, reports)
            for tag in meta["tags"]:
                tag_counts[tag] = tag_counts.get(tag, 0) + 1
            try:
                header = _header(path)
            except OSError:
                continue
            row = dict(header, name=name, size=os.path.getsize(path), modified=int(os.path.getmtime(path)), **meta)
            if pinned_only and not row["pinned"]:
                continue
            if locked_only and not row["locked"]:
                continue
            if not _matches(row, terms, tags, path if full_text else None):
                continue
            row.pop("claim_text", None)
            rows.append(row)
    rows.sort(key=lambda row: (not row["pinned"], -row["pinned_at"] if row["pinned"] else 0, -row["modified"]))
    tag_list = sorted(tag_counts.items(), key=lambda item: (-item[1], item[0]))
    return {"reports": rows, "tags": [{"tag": tag, "count": count} for tag, count in tag_list],
            "trash": len(load_trash()), "folder": base}


# -- sections ----------------------------------------------------------------------
def _plain(markdown):
    """Turn report Markdown into plain text suitable for pasting into a message."""
    text = re.sub(r"\[([^\]]+)\]\((https?://[^)]+)\)", r"\1 (\2)", markdown)
    text = text.replace("**", "").replace("\\|", "|")
    text = re.sub(r"^#{1,4}\s+", "", text, flags=re.M)
    text = re.sub(r"(^|\s)\*([^*\n]+)\*", r"\1\2", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def sections(markdown):
    """Split a report into the parts the viewer can show and copy on their own."""
    parts = re.split(r"^(## .+)$", markdown, flags=re.M)
    out = [{"id": "overview", "title": "Overview", "kind": "overview", "markdown": parts[0].strip()}]
    for index in range(1, len(parts), 2):
        heading = parts[index][3:].strip()
        body = parts[index + 1].strip() if index + 1 < len(parts) else ""
        number = re.match(r"(\d+)\.\s*(.*)", heading)
        title = number.group(2) if number else heading
        sid = "s%s" % (number.group(1) if number else index)
        out.append({"id": sid, "title": title, "kind": "section", "markdown": ("## %s\n\n%s" % (heading, body)).strip()})
        if title.lower().startswith("claim-by-claim"):
            pieces = re.split(r"^(### Claim .+)$", body, flags=re.M)
            for cindex in range(1, len(pieces), 2):
                claim_heading = pieces[cindex][4:].strip()
                claim_body = pieces[cindex + 1].strip() if cindex + 1 < len(pieces) else ""
                verdict = re.search(r"^- \*\*Verdict:\*\* (.+)$", claim_body, re.M)
                statement = re.search(r"^- \*\*Claim:\*\* (.+)$", claim_body, re.M)
                cnum = re.match(r"Claim (\d+)", claim_heading)
                out.append({"id": "claim-%s" % (cnum.group(1) if cnum else cindex), "kind": "claim",
                            "title": claim_heading, "verdict": verdict.group(1).strip() if verdict else "",
                            "claim": statement.group(1).strip() if statement else "",
                            "markdown": ("### %s\n\n%s" % (claim_heading, claim_body)).strip()})
    for item in out:
        item["text"] = _plain(item["markdown"])
    return out


def read_report(name):
    """Return a report with its metadata and sections."""
    path = report_path(name)
    if not path:
        raise LibraryError("Report not found.")
    with open(path, encoding="utf-8", errors="replace") as handle:
        markdown = handle.read()
    return {"name": name, "markdown": markdown, "meta": meta_for(name), "header": parse_report(markdown),
            "sections": sections(markdown)}


# -- trash -------------------------------------------------------------------------
def _trash_dir():
    """Return the folder that holds deleted reports until they are emptied."""
    return os.path.join(folder(), TRASH_DIR)


def load_trash():
    """Return the trash index: a list of deleted reports."""
    items = _read_json(os.path.join(_trash_dir(), TRASH_INDEX), {}).get("items")
    return items if isinstance(items, list) else []


def _save_trash(items):
    """Write the trash index (where each deleted report came from)."""
    _write_json(os.path.join(_trash_dir(), TRASH_INDEX), {"items": items})


def _unique_name(name):
    """Return a report name that does not exist yet (for restoring next to a newer copy)."""
    base, ext = os.path.splitext(name)
    candidate, number = name, 2
    while os.path.exists(os.path.join(folder(), candidate)):
        candidate = "%s (%d)%s" % (base, number, ext)
        number += 1
    return candidate


def delete(names):
    """Move reports to the trash. Locked reports are skipped. Returns a summary with an undo id."""
    batch = "%d-%s" % (int(time.time() * 1000), os.urandom(3).hex())
    moved, locked, missing = [], [], []
    with _lock:
        reports = load_meta()
        items = load_trash()
        os.makedirs(_trash_dir(), exist_ok=True)
        for name in dict.fromkeys(names or []):
            path = report_path(name)
            if not path:
                missing.append(str(name))
                continue
            meta = meta_for(name, reports)
            if meta["locked"]:
                locked.append(name)
                continue
            stored = "%s__%s" % (batch, name)
            os.replace(path, os.path.join(_trash_dir(), stored))
            items.append({"id": stored, "name": name, "batch": batch, "deleted": int(time.time()), "meta": meta})
            reports.pop(name, None)
            moved.append(name)
        _save_trash(items)
        _save_meta(reports)
    return {"deleted": moved, "locked": locked, "missing": missing, "batch": batch if moved else ""}


def restore(batch="", ids=None):
    """Bring reports back from the trash (a whole delete batch, or chosen items)."""
    wanted = set(ids or [])
    restored = []
    with _lock:
        items = load_trash()
        reports = load_meta()
        keep = []
        for item in items:
            if (batch and item.get("batch") == batch) or item.get("id") in wanted:
                source = os.path.join(_trash_dir(), os.path.basename(str(item.get("id"))))
                if os.path.isfile(source) and valid_name(item.get("name")):
                    name = _unique_name(item["name"])
                    os.replace(source, os.path.join(folder(), name))
                    reports[name] = item.get("meta") or {}
                    restored.append(name)
                continue
            keep.append(item)
        _save_trash(keep)
        _save_meta(reports)
    return restored


def purge_trash(ids=None, everything=False, now=None):
    """Delete trash items for good: chosen ones, all of them, or those older than 30 days."""
    now = now or time.time()
    cutoff = now - TRASH_DAYS * 86400
    wanted = set(ids or [])
    removed = 0
    with _lock:
        items = load_trash()
        if not items:
            return 0
        keep = []
        for item in items:
            if everything or item.get("id") in wanted or (item.get("deleted") or 0) < cutoff:
                try:
                    os.remove(os.path.join(_trash_dir(), os.path.basename(str(item.get("id")))))
                except OSError:
                    pass
                removed += 1
            else:
                keep.append(item)
        if removed:
            _save_trash(keep)
    return removed


def trash_listing():
    """Return the trash for the page, newest first, with days left before automatic removal."""
    purge_trash()
    now = time.time()
    rows = []
    for item in load_trash():
        left = TRASH_DAYS - int((now - (item.get("deleted") or now)) // 86400)
        rows.append({"id": item.get("id"), "name": item.get("name"), "batch": item.get("batch"),
                     "deleted": item.get("deleted"), "days_left": max(0, left)})
    rows.sort(key=lambda row: -(row["deleted"] or 0))
    return rows


# -- zip export --------------------------------------------------------------------
def redact(text):
    """Remove anything that looks like an API key or bearer token."""
    for pattern in _SECRET_PATTERNS:
        text = pattern.sub(lambda match: (match.group(1) if match.groups() else "") + "[redacted]", text)
    return text


def _log_tail():
    """Return the last lines of uvt.log, redacted."""
    try:
        with open(env.log_file(), encoding="utf-8", errors="replace") as handle:
            lines = handle.readlines()[-LOG_TAIL_LINES:]
    except OSError:
        return "(no log file)\n"
    return redact("".join(lines))


def diagnostics():
    """Collect the diagnostic files (never the key store or key values)."""
    from . import deps, health, settings as settings_mod

    settings = settings_mod.load()
    info = {
        "uvt_version": __version__,
        "platform": env.platform_name(),
        "python": platform.python_version(),
        "system": platform.platform(),
        "created": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    return {
        "diagnostics/about.json": json.dumps(info, indent=1),
        "diagnostics/settings.json": redact(json.dumps(settings, indent=1, sort_keys=True)),
        "diagnostics/doctor.json": json.dumps(deps.check(deep=False), indent=1),
        "diagnostics/holds.json": json.dumps(health.entries(), indent=1),
        "diagnostics/uvt.log": _log_tail(),
        "diagnostics/README.txt": ("UVT diagnostics bundle. API keys are never included; anything that looked like a key "
                                   "in the log or settings was replaced with [redacted].\n"),
    }


def build_zip(names, include_diagnostics=False):
    """Return (file name, zip bytes) for the chosen reports, optionally with diagnostics."""
    paths = []
    for name in dict.fromkeys(names or []):
        path = report_path(name)
        if not path:
            raise LibraryError("Report not found: %s" % name)
        paths.append((name, path))
    if not paths and not include_diagnostics:
        raise LibraryError("Choose at least one report.")
    buffer = io.BytesIO()
    reports = load_meta()
    # strict_timestamps=False: a file dated before 1980 (copied from some phones) must not break the export.
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED, strict_timestamps=False) as archive:
        for name, path in paths:
            archive.write(path, "reports/" + name)
        if paths:
            chosen = {name: meta_for(name, reports) for name, _ in paths}
            archive.writestr("reports/notes-and-tags.json", json.dumps(chosen, indent=1, ensure_ascii=False))
        if include_diagnostics:
            for arcname, content in diagnostics().items():
                archive.writestr(arcname, content)
    stamp = time.strftime("%Y-%m-%d_%H%M%S")
    label = "UVT_diagnostics" if include_diagnostics else "UVT_reports"
    return "%s_%s.zip" % (label, stamp), buffer.getvalue()
