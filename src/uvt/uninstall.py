# ==============================================================================
#  Script Name      : uninstall.py
#  Author           : Rocky Cooper (id10tmau5)
#  Version          : 2.1.0
#  Description      : 'uvt --uninstall': removes everything UVT created on this
#                     device - the app and its private Python environment, the
#                     'uvt' command, widget shortcuts, share hook, compatibility
#                     launcher, settings, encrypted keys, logs, caches and
#                     temporary files, the Windows PATH entry - and optionally
#                     the saved reports and the downloaded Whisper models.
#                     Shows the full list first, supports --dry-run, and only
#                     deletes folders that are recognisably UVT's.
#  Requirements     : Python 3.10+
#  Associated Files : integrate.py (what --install creates), env.py (paths),
#                     webui.py (stops the web interface first)
# ==============================================================================
"""Remove UVT Fact Checker and everything it left on this device."""

import os
import shutil
import subprocess
import sys

from . import console, env, integrate
from .exitcodes import EXIT_ERROR, EXIT_OK


class Item:
    """One thing to remove: a path, a short description and how to remove it."""

    def __init__(self, path, what, kind="file", optional=False):
        self.path = path
        self.what = what
        self.kind = kind            # "file", "dir", "path-entry" (Windows PATH) or "env-var" (Windows user variable)
        self.optional = optional    # reports and Whisper models: only when the user says so


# -- what UVT created ------------------------------------------------------------------
def install_dir():
    """Return the folder this copy of UVT runs from when it is an installed app (uvt.pyz), else ''."""
    _python, args = integrate.app_target()
    entry = args[0] if args else ""
    if entry.endswith(".pyz") and os.path.isfile(entry):
        return os.path.dirname(os.path.abspath(entry))
    return ""


def _looks_like_install(folder):
    """True only for a folder holding UVT's app file or its private environment (and nothing like a home folder)."""
    if not folder or not os.path.isdir(folder):
        return False
    folder = os.path.abspath(folder)
    protected = {os.path.abspath(p) for p in (env.home_dir(), os.path.dirname(env.home_dir()), os.sep,
                                               os.environ.get("PREFIX", os.sep), os.environ.get("LOCALAPPDATA", os.sep))}
    if folder in protected or len(folder) < 6:
        return False
    return os.path.isfile(os.path.join(folder, "uvt.pyz")) or (
        os.path.isdir(os.path.join(folder, "venv")) and os.path.basename(folder).lower() in ("uvt", "uvt-fact-checker"))


def _ours(path):
    """True when a generated file carries UVT's marker (never remove someone else's script)."""
    return os.path.isfile(path) and integrate._is_ours(path)


def plan(include_reports=False, include_models=False):
    """Return the list of Items that exist on this device."""
    items = []
    launcher_dir = integrate.bin_dir()
    for name in ("uvt", "uvt.cmd"):
        path = os.path.join(launcher_dir, name)
        if _ours(path):
            items.append(Item(path, "'uvt' command"))
    stub = os.path.join(env.home_dir(), "universal_video_transcriber.py")
    if _ours(stub):
        items.append(Item(stub, "v1 compatibility launcher"))
    if env.IS_TERMUX:
        shortcuts = env.shortcuts_dir()
        for rel, what in (("UVT_Quick_Check.sh", "widget: quick check"), (os.path.join("tasks", "UVT_Web_UI.sh"), "widget: web interface"),
                          ("UVT_Web_UI.sh", "widget (older location)")):
            path = os.path.join(shortcuts, rel)
            if _ours(path):
                items.append(Item(path, what))
        for rel in (os.path.join("icons", "UVT_Quick_Check.sh.png"), os.path.join("icons", "UVT_Web_UI.sh.png")):
            path = os.path.join(shortcuts, rel)
            if os.path.isfile(path):
                items.append(Item(path, "widget icon"))
        opener = os.path.join(env.home_dir(), "bin", "termux-url-opener")
        if _ours(opener):
            items.append(Item(opener, "share-sheet hook"))
    if os.path.isdir(env.config_dir()):
        items.append(Item(env.config_dir(), "settings, encrypted API keys, logs and web session", "dir"))
    if os.path.isdir(env.temp_root()):
        items.append(Item(env.temp_root(), "temporary working files", "dir"))
    folder = install_dir()
    if _looks_like_install(folder):
        items.append(Item(folder, "the app and its private Python environment", "dir"))
    if env.IS_WINDOWS:
        items.append(Item(launcher_dir, "PATH entry for the 'uvt' command", "path-entry"))
        items.append(Item("UVT_INSTALL_DIR", "remembered install folder (user variable)", "env-var"))
    if os.path.isdir(env.whisper_cache_dir()):
        items.append(Item(env.whisper_cache_dir(), "downloaded Whisper speech models (shared with other Whisper apps)",
                          "dir", optional=not include_models))
    for folder, what in ((env.output_dir(), "saved reports"), (_export_dir(), "report copies in Documents")):
        if folder and os.path.isdir(folder):
            items.append(Item(folder, what, "dir", optional=not include_reports))
    return items


def _export_dir():
    """Return the Android Documents/UVT copy folder when it exists, else ''."""
    try:
        from . import settings as settings_mod

        return settings_mod.resolve_export_dir(settings_mod.load()) or ""
    except Exception:          # settings may already be gone or unreadable; nothing to remove then
        return ""


# -- removing --------------------------------------------------------------------------
def _remove_path_entry(folder):
    """Windows: remove the 'uvt' folder from the user PATH (registry), keeping every other entry as written."""
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_READ | winreg.KEY_WRITE) as key:
        try:
            current, kind = winreg.QueryValueEx(key, "Path")
        except FileNotFoundError:
            return False
        parts = [p for p in str(current).split(";") if p]
        keep = [p for p in parts if os.path.normcase(os.path.expandvars(p).rstrip("\\/")) != os.path.normcase(folder.rstrip("\\/"))]
        if len(keep) == len(parts):
            return False
        winreg.SetValueEx(key, "Path", 0, kind, ";".join(keep))
        return True


def _remove_env_var(name):
    """Windows: delete a user environment variable if it exists."""
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_READ | winreg.KEY_WRITE) as key:
        try:
            winreg.DeleteValue(key, name)
            return True
        except FileNotFoundError:
            return False


def _remove_later_on_windows(folder):
    """Windows keeps the running python.exe locked: delete the folder a few seconds after UVT exits."""
    command = 'ping 127.0.0.1 -n 6 >nul & rmdir /s /q "%s"' % folder
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200)
    subprocess.Popen(["cmd.exe", "/c", command], creationflags=flags, close_fds=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def remove(item):
    """Remove one item; return a short result text."""
    if item.kind == "path-entry":
        return "removed" if _remove_path_entry(item.path) else "was not set"
    if item.kind == "env-var":
        return "removed" if _remove_env_var(item.path) else "was not set"
    if item.kind == "dir":
        running_inside = os.path.abspath(sys.executable).startswith(os.path.abspath(item.path) + os.sep)
        if env.IS_WINDOWS and running_inside:
            _remove_later_on_windows(item.path)
            return "will be removed a few seconds after UVT exits"
        shutil.rmtree(item.path, ignore_errors=True)
        return "removed" if not os.path.exists(item.path) else "partly removed (some files were in use)"
    os.remove(item.path)
    return "removed"


def _stop_web_interface():
    """Shut down a running web interface (and its notification) before removing its files."""
    try:
        from . import notify, webui

        if webui.running_session():
            webui.stop_running()
        notify.clear_web_notification()
    except Exception:          # never let a stuck server block the uninstall
        console.debug_exception("uninstall: stop web interface")


# -- entry point -------------------------------------------------------------------------
def run(assume_yes=False, dry_run=False, include_reports=None, include_models=None):
    """Show what will be removed, confirm, remove it. Returns an exit code."""
    console.section("UVT Uninstall")
    interactive = sys.stdin.isatty() and not assume_yes
    if include_reports is None:
        include_reports = interactive and console.confirm(" Also delete your saved reports?", default=False)
    if include_models is None:
        include_models = interactive and console.confirm(" Also delete the downloaded Whisper speech models?", default=False)
    items = plan(include_reports=bool(include_reports), include_models=bool(include_models))
    removing = [i for i in items if not i.optional]
    keeping = [i for i in items if i.optional]
    if not removing:
        console.info("Nothing of UVT's was found on this device.")
        return EXIT_OK
    console.plain(" This removes:")
    for item in removing:
        console.plain("   - %s\n       %s" % (item.what, item.path))
    for item in keeping:
        console.plain(" Kept: %s (%s)" % (item.what, item.path))
    if dry_run:
        console.info("Dry run: nothing was removed.")
        return EXIT_OK
    if not console.confirm("\n Uninstall UVT now?", default=False, assume_yes=assume_yes):
        console.info("Uninstall canceled.")
        return EXIT_OK
    _stop_web_interface()
    failures = 0
    for item in removing:
        try:
            console.ok("%s: %s" % (item.what, remove(item)))
        except OSError as exc:
            failures += 1
            console.error("%s: could not remove %s (%s)" % (item.what, item.path, exc))
    console.info("UVT is uninstalled. The downloaded source folder (git clone), if any, was left alone; delete it "
                 "yourself if you no longer need it. Android: Termux packages such as python and ffmpeg are shared "
                 "with other apps and were kept.")
    return EXIT_ERROR if failures else EXIT_OK
