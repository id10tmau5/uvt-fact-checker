# ==============================================================================
#  Script Name      : env.py
#  Author           : Rocky Cooper (id10tmau5)
#  Version          : 2.1.1
#  Description      : Platform detection and every filesystem location UVT uses.
#                     Nothing here creates or changes files at import time.
#  Requirements     : Python 3.10+
#  Associated Files : ~/.config/uvt (POSIX) or %APPDATA%\UVT (Windows),
#                     ~/UVT_transcripts
# ==============================================================================
"""Platform flags and paths. Importing this module has no side effects."""

import os
import sys

MIN_PYTHON = (3, 10)

IS_WINDOWS = os.name == "nt"
IS_TERMUX = os.name == "posix" and "com.termux" in os.environ.get("PREFIX", "")
IS_MACOS = sys.platform == "darwin"
IS_LINUX = sys.platform.startswith("linux") and not IS_TERMUX


def platform_name():
    """Return a short human-readable platform label."""
    if IS_TERMUX:
        return "Android/Termux"
    if IS_WINDOWS:
        return "Windows"
    if IS_LINUX:
        return "Linux"
    if IS_MACOS:
        return "macOS (unsupported, best effort)"
    return sys.platform


def home_dir():
    """Return the user's home directory (UVT_HOME overrides, used by tests)."""
    return os.environ.get("UVT_HOME") or os.path.expanduser("~")


def config_dir():
    """Return the directory that holds settings and encrypted keys."""
    if os.environ.get("UVT_CONFIG_DIR"):
        return os.environ["UVT_CONFIG_DIR"]
    if IS_WINDOWS and not os.environ.get("UVT_HOME"):
        base = os.environ.get("APPDATA") or os.path.join(home_dir(), "AppData", "Roaming")
        return os.path.join(base, "UVT")
    return os.path.join(home_dir(), ".config", "uvt")


def output_dir():
    """Return the directory where reports are saved."""
    return os.environ.get("UVT_OUTPUT_DIR") or os.path.join(home_dir(), "UVT_transcripts")


def temp_root():
    """Return the parent directory for per-job working folders."""
    return os.path.join(output_dir(), "Processing")


def log_file():
    """Return the path of the rolling debug log."""
    return os.path.join(config_dir(), "uvt.log")


def whisper_cache_dir():
    """Return the directory where Whisper stores downloaded models.

    Matches Whisper's own default (XDG_CACHE_HOME or ~/.cache), except that UVT_HOME (tests, the
    portable Windows build) keeps the models inside UVT's own folder.
    """
    if os.environ.get("UVT_HOME"):
        return os.path.join(home_dir(), ".cache", "whisper")
    return os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.join(home_dir(), ".cache"), "whisper")


def shortcuts_dir():
    """Return the Termux:Widget shortcuts directory."""
    return os.path.join(home_dir(), ".shortcuts")


def shared_documents_dir():
    """Return Android shared storage for reports, or '' when not available."""
    shared = os.path.join(home_dir(), "storage", "shared")
    if IS_TERMUX and os.path.isdir(shared):
        return os.path.join(shared, "Documents", "UVT")
    return ""


def in_virtualenv():
    """Return True when running inside a Python virtual environment."""
    return sys.prefix != getattr(sys, "base_prefix", sys.prefix)


def ensure_private_dir(path):
    """Create a directory readable only by the current user and return it."""
    os.makedirs(path, exist_ok=True)
    if not IS_WINDOWS:
        try:
            os.chmod(path, 0o700)
        except OSError:
            pass
    return path


def ensure_dir(path):
    """Create a normal directory and return it."""
    os.makedirs(path, exist_ok=True)
    return path
