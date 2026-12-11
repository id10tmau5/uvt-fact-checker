# ==============================================================================
#  Script Name      : media.py
#  Author           : Rocky Cooper (id10tmau5)
#  Version          : 2.1.1
#  Description      : Turns the user's input (a URL, share text containing a
#                     URL, or a local file) into an audio file for Whisper.
#                     Records URL provenance: the exact input, the canonical
#                     page URL and human-facing alternates, never CDN links.
#  Requirements     : Python 3.10+, yt-dlp, ffmpeg
#  Associated Files : per-job folder under <output dir>/Processing
# ==============================================================================
"""Source resolution, download and audio extraction."""

import os
import re
import shutil
import subprocess
import time
import urllib.parse
import urllib.request

from . import console, env, net

_URL_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
_CDN_HINTS = ("fbcdn.", "cdninstagram.", "googlevideo.", "akamaized.", "tiktokcdn", "cloudfront.net", "twimg.com", "/videoplayback")
_MEDIA_EXT_RE = re.compile(r"\.(mp4|m4a|mp3|webm|m3u8|mpd|ts|mov)(\?|$)", re.IGNORECASE)
STALE_JOB_SECONDS = 24 * 3600


class SourceError(Exception):
    """Raised when the input cannot be turned into audio; message is user-facing."""


def extract_source(raw):
    """Return ('url'|'file', value) from whatever the user pasted or shared.

    Share sheets often send "Check this out! https://..." so the first URL in
    the text is used. Surrounding whitespace and quotes are removed.
    """
    text = (raw or "").strip().strip("\"'").strip()
    if not text:
        raise SourceError("No video URL or file path was provided.")
    if text.lower().startswith("file://"):
        # url2pathname turns file:///C:/v.mp4 into C:\v.mp4 on Windows and decodes %20.
        text = urllib.request.url2pathname(urllib.parse.urlparse(text).path)
    expanded = os.path.expanduser(text)
    if os.path.isfile(expanded):
        return "file", os.path.abspath(expanded)
    match = _URL_RE.search(text)
    if match:
        return "url", match.group(0).rstrip(").,;]")
    raise SourceError("'%s' is not a video URL or an existing file." % text[:120])


def is_human_url(url):
    """Return True for page/share URLs, False for transient media or CDN links."""
    if not net.is_http_url(url):
        return False
    lowered = url.lower()
    return not any(hint in lowered for hint in _CDN_HINTS) and not _MEDIA_EXT_RE.search(lowered)


_STATS_PREFIX_RE = re.compile(
    r"^\s*[\d.,]+\s*[KMB]?\s+(?:views|plays)\s*(?:[\u00b7|,-]\s*[\d.,]+\s*[KMB]?\s+(?:reactions|likes|comments|shares)\s*)*\|\s*",
    re.IGNORECASE)


def clean_title(title, uploader=""):
    """Turn a site's raw title into something readable.

    Facebook titles arrive as "63K views · 28K reactions | <post text with
    hashtags and line breaks> | <page name>"; keep the first line of the post.
    """
    text = _STATS_PREFIX_RE.sub("", str(title or "").strip())
    uploader = str(uploader or "").strip()
    if uploader and text.endswith("| " + uploader):
        text = text[: -len("| " + uploader)]
    text = text.strip().splitlines()[0] if text.strip() else ""
    text = re.split(r"\s+https?://", text)[0]
    text = re.sub(r"\s+", " ", text).strip(" |-")
    if len(text) > 120:
        text = text[:117].rsplit(" ", 1)[0] + "..."
    return text


def tidy_url(url):
    """Return a share-friendly form of a resolved URL.

    Redirect markers such as Facebook's "_rdr" and mobile-only hosts are
    artefacts of how the page was fetched, not part of the video's address.
    """
    url = str(url or "").strip()
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return url
    if not parts.netloc:
        return url
    host = parts.netloc
    if host.lower() in ("m.facebook.com", "mbasic.facebook.com"):
        host = "www.facebook.com"
    query = "&".join(pair for pair in parts.query.split("&") if pair and pair.split("=", 1)[0] != "_rdr")
    return urllib.parse.urlunsplit((parts.scheme, host, parts.path, query, parts.fragment))


def build_provenance(input_url, info):
    """Collect canonical and alternate human-facing URLs from yt-dlp metadata."""
    info = info or {}
    canonical = ""
    for key in ("webpage_url", "original_url"):
        candidate = tidy_url(info.get(key))
        if is_human_url(candidate) and candidate != input_url:
            canonical = candidate
            break
    alternates = []
    for key in ("original_url", "webpage_url"):
        candidate = tidy_url(info.get(key))
        if is_human_url(candidate) and candidate not in (input_url, canonical) and candidate not in alternates:
            alternates.append(candidate)
    return {
        "kind": "url",
        "input": input_url,
        "canonical": canonical,
        "alternates": alternates,
        "title": clean_title(info.get("title"), info.get("uploader") or info.get("channel")),
        "uploader": str(info.get("uploader") or info.get("channel") or "").strip(),
        "duration": info.get("duration") or 0,
    }


def new_job_dir():
    """Create and return a private working folder for one job.

    Each run gets its own folder, so two runs at once cannot delete each
    other's audio (v1 wiped the shared folder on every start).
    """
    root = env.ensure_dir(env.temp_root())
    base = os.path.join(root, "job_%s_%d" % (time.strftime("%Y%m%d_%H%M%S"), os.getpid()))
    candidate = base
    suffix = 0
    while os.path.exists(candidate):
        suffix += 1
        candidate = "%s_%d" % (base, suffix)
    os.makedirs(candidate)
    return candidate


def remove_job_dir(path):
    """Delete a job's working folder; never raise."""
    if path and os.path.isdir(path):
        shutil.rmtree(path, ignore_errors=True)


def clean_stale_jobs():
    """Remove working folders left behind by crashed runs older than a day."""
    root = env.temp_root()
    if not os.path.isdir(root):
        return 0
    removed = 0
    cutoff = time.time() - STALE_JOB_SECONDS
    for name in os.listdir(root):
        path = os.path.join(root, name)
        try:
            if os.path.getmtime(path) < cutoff:
                if os.path.isdir(path):
                    shutil.rmtree(path, ignore_errors=True)
                else:
                    os.remove(path)
                removed += 1
        except OSError:
            pass
    return removed


class _QuietLogger:
    """Keep yt-dlp from printing over UVT's own status lines."""

    def debug(self, message):
        """Send yt-dlp debug chatter to the debug log only."""
        console.debug("yt-dlp: " + str(message))

    def warning(self, message):
        """Send yt-dlp warnings to the debug log only."""
        console.debug("yt-dlp warning: " + str(message))

    def error(self, message):
        """Errors are reported once by the caller, so only log them here."""
        console.debug("yt-dlp error: " + str(message))


def _progress_hook():
    """Return a yt-dlp hook that reports download progress in 25% steps."""
    state = {"last": -1}

    def hook(status):
        """yt-dlp progress callback: report download progress in 25% steps."""
        if status.get("status") == "downloading":
            total = status.get("total_bytes") or status.get("total_bytes_estimate") or 0
            if total:
                step = int(status.get("downloaded_bytes", 0) * 4 / total)
                if step > state["last"] and step < 4:
                    state["last"] = step
                    console.status("DOWNLOAD", "%d%% of %.1f MB" % (step * 25, total / 1048576.0))
        elif status.get("status") == "finished":
            console.status("DOWNLOAD", "Download finished; extracting audio...")

    return hook


def download_audio(url, job_dir):
    """Download a video's audio track with yt-dlp; return (audio_path, info)."""
    try:
        import yt_dlp
    except ImportError as exc:
        raise SourceError("yt-dlp is not installed (%s). Run 'uvt --doctor'." % exc)
    target = os.path.join(job_dir, "audio")
    options = {
        "format": "bestaudio/best",
        "outtmpl": target + ".%(ext)s",
        "postprocessors": [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "96"}],
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "logger": _QuietLogger(),
        "progress_hooks": [_progress_hook()],
    }
    console.status("SOURCE", "Resolving and downloading the video...")
    try:
        with yt_dlp.YoutubeDL(options) as downloader:
            info = downloader.extract_info(url, download=True)
    except Exception as exc:
        message = re.sub(r"\x1b\[[0-9;]*m", "", str(exc)).replace("ERROR: ", "").strip()
        raise SourceError(
            "The video could not be downloaded: %s. If this site worked before, run 'uvt --update' "
            "(sites change often and yt-dlp needs to keep up)." % (message[:400] or exc.__class__.__name__)
        )
    audio_path = target + ".mp3"
    if not os.path.isfile(audio_path):
        candidates = [name for name in os.listdir(job_dir) if name.startswith("audio.")]
        if not candidates:
            raise SourceError("The download finished but produced no audio file.")
        audio_path = os.path.join(job_dir, candidates[0])
    if isinstance(info, dict) and info.get("entries"):
        info = next((entry for entry in info["entries"] if entry), info)
    return audio_path, info if isinstance(info, dict) else {}


def extract_local_audio(path, job_dir):
    """Convert a local file to 16 kHz mono WAV, which is all Whisper needs."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise SourceError("ffmpeg is not installed. Run 'uvt --doctor'.")
    audio_path = os.path.join(job_dir, "audio.wav")
    command = [ffmpeg, "-nostdin", "-y", "-protocol_whitelist", "file,pipe", "-i", path, "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le",
               "-loglevel", "error", audio_path]
    console.status("SOURCE", "Extracting audio from the local file...")
    result = subprocess.run(command, capture_output=True, text=True, errors="replace")
    if result.returncode != 0 or not os.path.isfile(audio_path) or os.path.getsize(audio_path) < 1024:
        detail = (result.stderr or "").strip().splitlines()
        raise SourceError("ffmpeg could not extract audio from this file: %s" % (detail[-1] if detail else "no audio track found"))
    return audio_path


def get_audio(raw_source, job_dir):
    """Resolve the input and return (audio_path, provenance dict)."""
    kind, value = extract_source(raw_source)
    console.status("SOURCE", "Input: %s" % value)
    if kind == "file":
        audio = extract_local_audio(value, job_dir)
        provenance = {"kind": "file", "input": value, "canonical": "", "alternates": [],
                      "title": os.path.splitext(os.path.basename(value))[0], "uploader": "", "duration": 0}
        return audio, provenance
    audio, info = download_audio(value, job_dir)
    provenance = build_provenance(value, info)
    if provenance["title"]:
        console.ok("Source: %s" % provenance["title"])
    return audio, provenance
