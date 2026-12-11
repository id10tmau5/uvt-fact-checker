# ==============================================================================
#  Script Name      : deps.py
#  Author           : Rocky Cooper (id10tmau5)
#  Version          : 2.1.1
#  Description      : Dependency health: a cheap check that runs before a job
#                     (no heavy imports), a deep check for --doctor (real
#                     imports), and repair/update commands that show what they
#                     will do before doing it. Termux keeps its native NumPy
#                     and PyTorch packages and the Numba shim; a remaining
#                     'pip check' complaint about Numba there is expected.
#  Requirements     : Python 3.10+
#  Associated Files : env.py, termux_patches.py, install.sh, install.ps1
# ==============================================================================
"""Dependency checks, bootstrap, repair and update."""

import importlib
import importlib.util
import os
import shutil
import subprocess
import sys

from . import console, env, health
from .exitcodes import EXIT_DEPENDENCY, EXIT_OK

PY_MODULES = (
    ("yt_dlp", "yt-dlp"),
    ("whisper", "openai-whisper"),
    ("torch", "torch"),
    ("numpy", "numpy"),
    ("tiktoken", "tiktoken"),
    ("tqdm", "tqdm"),
    ("more_itertools", "more-itertools"),
    ("cryptography", "cryptography"),
)
COMMANDS = ("ffmpeg", "ffprobe")
TERMUX_PKGS_BASE = ["python-cryptography", "ffmpeg", "termux-api", "which"]
TERMUX_PKGS_ML = ["python-numpy", "python-torch", "rust", "binutils", "cmake", "ninja"]
TERMUX_PIP = ["yt-dlp", "more-itertools", "tiktoken", "tqdm", "regex"]


def _check_command(command):
    """Check that a command exists AND starts (a present-but-unlinkable ffmpeg is still broken)."""
    path = shutil.which(command)
    if not path:
        return {"name": command, "kind": "command", "ok": False, "detail": "not found on PATH"}
    try:
        result = subprocess.run([path, "-version"], capture_output=True, text=True, errors="replace", timeout=20)
    except (OSError, subprocess.SubprocessError) as exc:
        return {"name": command, "kind": "command", "ok": False, "detail": "cannot start: %s" % exc}
    if result.returncode != 0:
        lines = (result.stderr or result.stdout or "").strip().splitlines()
        hint = " Fix with: pkg upgrade -y" if env.IS_TERMUX else ""
        return {"name": command, "kind": "command", "ok": False,
                "detail": "installed but cannot start: %s.%s" % (lines[0][:160] if lines else "exit code %s" % result.returncode, hint)}
    return {"name": command, "kind": "command", "ok": True, "detail": path}


def check(deep=False):
    """Return a list of {'name', 'kind', 'ok', 'detail'} for every dependency.

    The quick form only asks whether a module can be found. The deep form
    really imports it, which catches a package that is on disk but broken
    (for example after a Termux Python upgrade) at the cost of a few seconds.
    """
    results = []
    for command in COMMANDS:
        results.append(_check_command(command))
    for module, dist in PY_MODULES:
        try:
            found = importlib.util.find_spec(module) is not None
        except (ImportError, ValueError):
            found = False
        entry = {"name": dist, "kind": "python", "ok": found, "detail": "installed" if found else "missing"}
        if found and deep:
            try:
                loaded = importlib.import_module(module)
                version = getattr(loaded, "__version__", None) or getattr(getattr(loaded, "version", None), "__version__", None)
                entry["detail"] = "imports OK (%s)" % (version or "version unknown")
            except Exception as exc:
                entry["ok"] = False
                entry["detail"] = "installed but broken: %s: %s" % (exc.__class__.__name__, exc)
        results.append(entry)
    return results


def missing(results):
    """Return the names of dependencies that are not healthy."""
    return [item["name"] for item in results if not item["ok"]]


def _pip(*args):
    """Return a pip command line for the running interpreter."""
    return [sys.executable, "-m", "pip"] + list(args)


def repair_plan(force=False):
    """Return (commands, notes) describing how to install what is missing."""
    commands = []
    notes = []
    if env.IS_TERMUX:
        # Termux is a rolling release: upgrade everything first, or a freshly installed package
        # (ffmpeg, for one) is linked against libraries newer than the ones on the device.
        commands.append(["pkg", "upgrade", "-y"])
        commands.append(["pkg", "install", "-y"] + TERMUX_PKGS_BASE)
        commands.append(["pkg", "install", "-y", "tur-repo"])
        commands.append(["pkg", "install", "-y"] + TERMUX_PKGS_ML)
        commands.append(_pip("install", "setuptools-rust"))
        commands.append(_pip("install") + (["--force-reinstall"] if force else []) + TERMUX_PIP)
        commands.append(_pip("install", "--no-deps") + (["--force-reinstall"] if force else []) + ["openai-whisper>=20240930"])
        notes.append("Termux keeps its own NumPy/PyTorch packages; Numba is replaced by a built-in shim on purpose.")
    elif env.in_virtualenv() or env.IS_WINDOWS:
        packages = ["yt-dlp>=2025.10.22", "openai-whisper>=20240930", "cryptography>=42.0"]   # same floors as requirements.txt
        commands.append(_pip("install", "--upgrade") + (["--force-reinstall", "--no-cache-dir"] if force else []) + packages)
        if not shutil.which("ffmpeg"):
            if env.IS_WINDOWS:
                notes.append("ffmpeg is missing. Install it with:  winget install --id Gyan.FFmpeg -e")
            else:
                notes.append("ffmpeg is missing. Install it with your package manager, e.g.:  sudo apt-get install -y ffmpeg")
    else:
        notes.append(
            "This Python is managed by the operating system, so UVT will not install packages into it. "
            "Run the project's install.sh once: it creates a private virtual environment for UVT."
        )
        if not shutil.which("ffmpeg"):
            notes.append("ffmpeg is missing. Install it with your package manager, e.g.:  sudo apt-get install -y ffmpeg")
    return commands, notes


def run_plan(commands, notes, assume_yes=False):
    """Show the plan, ask, then run it. Return True when every command succeeded."""
    for note in notes:
        console.status("INIT", note)
    if not commands:
        return False
    console.status("INIT", "The following commands will be run:")
    for command in commands:
        console.plain(" " * console.TAG_WIDTH + " ".join(command))
    if not console.confirm("Proceed?", default=True, assume_yes=assume_yes):
        console.status("INIT", "Nothing was changed.")
        return False
    all_ok = True
    for command in commands:
        console.status("INIT", "Running: " + " ".join(command[:6]) + (" ..." if len(command) > 6 else ""))
        try:
            code = subprocess.run(command).returncode
        except OSError as exc:
            console.error("Could not run %s: %s" % (command[0], exc))
            code = 1
        if code != 0:
            console.error("Command failed with exit code %s." % code)
            all_ok = False
    return all_ok


HEAVY_MODULES = ("numpy", "torch", "whisper", "yt_dlp")


def _import_stamp():
    """Return a fingerprint of the interpreter and the heavy packages on disk."""
    parts = [sys.version, sys.executable]
    for module in HEAVY_MODULES:
        try:
            spec = importlib.util.find_spec(module)
            origin = spec.origin if spec else ""
            parts.append("%s:%s:%s" % (module, origin, int(os.path.getmtime(origin)) if origin and os.path.exists(origin) else 0))
        except (ImportError, ValueError, OSError):
            parts.append(module + ":?")
    return "|".join(parts)


def _stamp_path():
    """Return where the last successful import check is remembered."""
    return os.path.join(env.config_dir(), "import_check.txt")


def _forget_import_check():
    """Force the next job to re-run the real import check."""
    try:
        os.remove(_stamp_path())
    except OSError:
        pass


def import_check():
    """Really import the heavy modules; return a list of 'module: error' strings.

    This is what catches a package that is on disk but broken, for example
    after a Termux Python upgrade. It is run in a child process by
    _import_check_problems() so a hard crash cannot take UVT down with it.
    """
    problems = []
    for module in HEAVY_MODULES:
        try:
            importlib.import_module(module)
        except Exception as exc:
            problems.append("%s: %s: %s" % (module, exc.__class__.__name__, exc))
    return problems


def _import_check_problems():
    """Run the real import check once per environment change (result is cached)."""
    stamp = _import_stamp()
    try:
        with open(_stamp_path(), "r", encoding="utf-8") as handle:
            if handle.read() == stamp:
                return []
    except OSError:
        pass
    console.status("INIT", "Checking that Whisper and PyTorch load (only after an install or upgrade)...")
    try:
        from . import integrate

        python, target = integrate.app_target()
        child = subprocess.run([python] + target + ["--import-check"], capture_output=True, text=True, timeout=600)
        problems = [line.strip() for line in child.stdout.splitlines() if line.startswith("IMPORT-FAIL ")]
        problems = [line[len("IMPORT-FAIL "):] for line in problems]
        if child.returncode != 0 and not problems:
            problems = ["the import check crashed (exit code %s)" % child.returncode]
    except (OSError, subprocess.SubprocessError) as exc:
        console.debug("import check could not run: %s" % exc)
        return []           # cannot check; the job itself will report any failure
    if not problems:
        try:
            env.ensure_private_dir(env.config_dir())
            with open(_stamp_path(), "w", encoding="utf-8") as handle:
                handle.write(stamp)
        except OSError:
            pass
    return problems


def ensure_ready(assume_yes=False):
    """Make sure a job can run; offer to install what is missing.

    Returns True when ready. After a successful install the process restarts
    itself once so freshly installed modules are importable.
    """
    problems = missing(check(deep=False))
    if not problems:
        problems = _import_check_problems()
        if not problems:
            return True
        console.status("INIT", "Installed but not working: %s" % "; ".join(problems))
    else:
        console.status("INIT", "Missing dependencies: %s" % ", ".join(problems))
    if os.environ.get("UVT_BOOTSTRAPPED") == "1":
        console.error("Dependencies are still missing after installation. Run 'uvt --doctor' for details.")
        return False
    commands, notes = repair_plan()
    if not run_plan(commands, notes, assume_yes=assume_yes):
        return False
    console.status("INIT", "Dependencies installed. Restarting UVT...")
    os.environ["UVT_BOOTSTRAPPED"] = "1"
    try:
        sys.stdout.flush()
        if env.IS_WINDOWS:
            # Windows has no real exec: os.execv re-joins arguments unquoted (breaking paths
            # with spaces) and detaches from the terminal, so run a child and pass its code on.
            sys.exit(subprocess.call([sys.executable] + sys.argv))
        os.execv(sys.executable, [sys.executable] + sys.argv)
    except OSError as exc:
        console.error("Could not restart automatically (%s). Please run UVT again." % exc)
    return False


def doctor():
    """Print a full health report. Return 0 when everything is healthy, else 5."""
    from . import __version__

    console.section("UVT Doctor")
    console.info("UVT Fact Checker %s on %s" % (__version__, env.platform_name()))
    console.info("Python %s (%s)" % (sys.version.split()[0], sys.executable))
    if sys.version_info < env.MIN_PYTHON:
        console.error("Python %d.%d or newer is required." % env.MIN_PYTHON)
    console.info("Config: %s" % env.config_dir())
    console.info("Reports: %s" % env.output_dir())
    results = check(deep=True)
    for item in results:
        console.status("OK" if item["ok"] else "MISSING", "%-16s %s" % (item["name"], item["detail"]))
    if env.IS_TERMUX:
        for tool in ("termux-notification", "termux-dialog", "termux-wake-lock", "termux-open"):
            found = shutil.which(tool)
            console.status("OK" if found else "MISSING", "%-16s %s" % (tool, found or "install the termux-api package and the Termux:API app"))
        numba = sys.modules.get("numba")
        console.info("Numba: %s" % ("built-in shim (expected on Termux)" if numba is not None and not getattr(numba, "__file__", None) else "native module"))
    problems = missing(results)
    if problems:
        console.warn("Problems found: %s. Run 'uvt --repair' to fix them." % ", ".join(problems))
        return EXIT_DEPENDENCY
    console.ok("Everything UVT needs is installed and importable.")
    return EXIT_OK


def repair(assume_yes=False):
    """Reinstall Python dependencies. Never touches saved keys or settings."""
    console.section("UVT Repair")
    console.info("Saved API keys, settings and reports are NOT touched (use --reset for that).")
    commands, notes = repair_plan(force=True)
    if not commands:
        # Nothing UVT may reinstall here (OS-managed Python): say so instead of claiming success.
        for note in notes:
            console.status("INIT", note)
        console.error("Nothing was repaired.")
        return EXIT_DEPENDENCY
    commands.insert(0, _pip("cache", "purge"))
    ok = run_plan(commands, notes, assume_yes=assume_yes)
    if ok:
        _forget_import_check()
        console.ok("Repair finished.")
    return EXIT_OK if ok else EXIT_DEPENDENCY


def update(assume_yes=False):
    """Upgrade yt-dlp, the component that breaks most often when sites change."""
    console.section("UVT Update")
    if not (env.IS_TERMUX or env.IS_WINDOWS or env.in_virtualenv()):
        console.warn("This Python is managed by the operating system. Re-run install.sh to update UVT's environment.")
        return EXIT_DEPENDENCY
    ok = run_plan([_pip("install", "--upgrade", "yt-dlp")], [], assume_yes=assume_yes)
    if ok:
        console.ok("yt-dlp is up to date.")
    return EXIT_OK if ok else EXIT_DEPENDENCY


def clear_cache(assume_yes=False):
    """Delete downloaded Whisper models and pip's cache after confirmation."""
    console.section("UVT Cache Clear")
    cache = env.whisper_cache_dir()
    if os.path.isdir(cache):
        console.warn("Whisper models at %s will be deleted and downloaded again on next use." % cache)
        if console.confirm("Delete the Whisper model cache?", assume_yes=assume_yes):
            shutil.rmtree(cache, ignore_errors=True)
            console.ok("Whisper cache cleared.")
        else:
            console.info("Whisper cache kept.")
    else:
        console.info("No Whisper cache found.")
    if health.clear():
        console.ok("Forgot recent model and search failures; the next run tries everything in its normal order.")
    if console.confirm("Also purge pip's download cache?", assume_yes=assume_yes):
        subprocess.run(_pip("cache", "purge"))
    return EXIT_OK
