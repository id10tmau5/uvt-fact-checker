# ==============================================================================
#  Script Name      : helpers.py
#  Author           : Rocky Cooper (id10tmau5)
#  Version          : 2.1.1
#  Description      : Shared test scaffolding: puts src/ on the import path,
#                     gives each test an isolated home folder, removes retry
#                     delays, and provides stand-ins for Whisper, PyTorch and
#                     yt-dlp so the pipeline can run without them. Also finds
#                     a real bash on Windows (Git for Windows, not the WSL
#                     launcher) and checks permission bits only where they exist.
#  Requirements     : Python 3.10+
#  Associated Files : tests/test_*.py, tests/mock_services.py
# ==============================================================================
"""Shared helpers for the UVT test suite."""

import os
import shutil
import stat
import subprocess
import sys
import tempfile
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

from uvt import console, settings as settings_mod  # noqa: E402
from uvt.providers import base as provider_base  # noqa: E402
from uvt import websearch  # noqa: E402

_real_fetch_page_text = websearch.fetch_page_text


def _offline_fetch_page_text(url, *args, **kwargs):
    """Keep the tests off the internet: pages on named hosts read as empty.

    Mock search results link to real sites (factcheck.org and so on); without
    this, research would download them during tests. Local addresses and IP
    literals still go to the real function, so its own safety checks are tested.
    """
    import ipaddress
    import urllib.parse
    host = (urllib.parse.urlsplit(url).hostname or "").strip("[]")
    try:
        ipaddress.ip_address(host)
        literal = True
    except ValueError:
        literal = host == "localhost"
    return _real_fetch_page_text(url, *args, **kwargs) if literal or not host else ""


websearch.fetch_page_text = _offline_fetch_page_text


def find_bash():
    """Return the path of a real bash, or None.

    On Windows, C:\\Windows\\System32\\bash.exe is only the WSL launcher and fails
    when no Linux distribution is installed, so Git for Windows' bash is used.
    """
    if os.name != "nt":
        return shutil.which("bash")
    candidates = []
    git = shutil.which("git")
    if git:
        candidates.append(os.path.join(os.path.dirname(os.path.dirname(git)), "bin", "bash.exe"))
    for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramW6432")):
        if base:
            candidates.append(os.path.join(base, "Git", "bin", "bash.exe"))
    for candidate in candidates:
        if os.path.isfile(candidate):
            return candidate
    found = shutil.which("bash")
    system_root = (os.environ.get("SystemRoot") or "C:\\Windows").lower()
    return found if found and not found.lower().startswith(system_root) else None


BASH = find_bash()
NEEDS_BASH = "needs bash (Git for Windows' bash on Windows)"
POSIX_MODES = os.name != "nt"     # Windows has no permission bits: os.chmod only sets read-only


def write_script(path, body):
    """Write a shell script with LF line endings (bash rejects CR) and mark it executable."""
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(body)
    os.chmod(path, 0o755)


TRANSCRIPT = ("Guess who the first CEO of Moderna was? Anthony Fauci. "
              "Robert Maxwell was the founder of Pergamon Press. Crazy world.")


class IsolatedCase(unittest.TestCase):
    """A test case with its own home/config/output folders and no retry delays."""

    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="uvt_test_")
        self._env = {key: os.environ.get(key) for key in ("UVT_HOME", "UVT_CONFIG_DIR", "UVT_OUTPUT_DIR", "UVT_BIN_DIR",
                                                           "UVT_PASSPHRASE", "UVT_KEY_OPENAI")}
        os.environ["UVT_HOME"] = self.home
        for key in ("UVT_CONFIG_DIR", "UVT_OUTPUT_DIR", "UVT_BIN_DIR", "UVT_PASSPHRASE", "UVT_KEY_OPENAI"):
            os.environ.pop(key, None)
        self._backoff = provider_base.BACKOFF_SECONDS
        provider_base.BACKOFF_SECONDS = (0, 0, 0)
        self.lines = []
        self._sink = lambda tag, message: self.lines.append((tag, message))
        console.add_sink(self._sink)

    def tearDown(self):
        console.remove_sink(self._sink)
        provider_base.BACKOFF_SECONDS = self._backoff
        for key, value in self._env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        shutil.rmtree(self.home, ignore_errors=True)

    def assert_mode(self, path, expected):
        """Check a file's permission bits on POSIX systems; on Windows only that it exists."""
        self.assertTrue(os.path.exists(path), path)
        if POSIX_MODES:
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), expected, path)

    def log_text(self):
        """Return everything printed through the console during the test."""
        return "\n".join("[%s] %s" % line for line in self.lines)


def make_settings(mock_state=None, **overrides):
    """Return default settings, optionally pointed at the mock services."""
    data = settings_mod.load()
    if mock_state is not None:
        from mock_services import base_urls

        data["base_urls"] = base_urls(mock_state)
    data.update(overrides)
    return data


class DictKeystore:
    """In-memory stand-in for the encrypted key store."""

    def __init__(self, **keys):
        self.keys = dict(keys)
        self.mode = "keyfile"

    def get(self, name):
        return self.keys.get(name, "")

    def has(self, name):
        return bool(self.keys.get(name))

    def names(self):
        return sorted(self.keys)

    def set(self, name, value):
        self.keys[name] = value

    def delete(self, name):
        return self.keys.pop(name, None) is not None


def install_fake_media_modules(transcript=TRANSCRIPT):
    """Register fake whisper, torch and yt_dlp modules; return a cleanup function."""
    saved = {name: sys.modules.get(name) for name in ("whisper", "torch", "yt_dlp")}

    torch = types.ModuleType("torch")
    torch.threads = None
    torch.set_num_threads = lambda count: setattr(torch, "threads", count)
    torch.cuda = types.SimpleNamespace(is_available=lambda: False)

    whisper = types.ModuleType("whisper")

    class FakeModel:
        def transcribe(self, path, **options):
            whisper.last_options = options
            assert os.path.isfile(path), "audio file must exist when Whisper is called"
            return {"text": " " + transcript, "language": "en",
                    "segments": [{"start": 0.0, "end": 30.0, "text": " " + transcript[:60]},
                                 {"start": 30.0, "end": 70.0, "text": transcript[60:]}]}

    whisper.load_model = lambda size, device="cpu", download_root=None: setattr(whisper, "last_model", (size, device)) or FakeModel()

    yt_dlp = types.ModuleType("yt_dlp")

    class FakeDownloader:
        def __init__(self, options):
            self.options = options

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def extract_info(self, url, download=True):
            if "broken" in url:
                raise RuntimeError("ERROR: [facebook] Unsupported URL")
            with open(self.options["outtmpl"].replace("%(ext)s", "mp3"), "wb") as handle:
                handle.write(b"ID3" + b"\0" * 4096)
            for hook in self.options.get("progress_hooks", []):
                hook({"status": "finished"})
            return {"title": "Crazy conspiracy: Moderna / Fauci!", "uploader": "Some Page", "duration": 71,
                    "webpage_url": "https://www.facebook.com/reel/1234567890", "original_url": url,
                    "url": "https://video.fbcdn.net/v/t42/secret.mp4?token=abc", "extractor_key": "Facebook"}

    yt_dlp.YoutubeDL = FakeDownloader
    sys.modules.update({"whisper": whisper, "torch": torch, "yt_dlp": yt_dlp})

    def cleanup():
        for name, module in saved.items():
            if module is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = module

    return cleanup


def read_text(path, mode="r"):
    """Return a file's contents and close it."""
    if "b" in mode:
        with open(path, mode) as handle:
            return handle.read()
    with open(path, mode, encoding="utf-8-sig") as handle:
        return handle.read()


def make_tone(path, seconds=1):
    """Create a short audio/video test file with ffmpeg."""
    subprocess.run(["ffmpeg", "-nostdin", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=%d" % seconds,
                    "-loglevel", "error", path], check=True)
    return path
