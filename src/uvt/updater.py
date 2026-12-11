# ==============================================================================
#  Script Name      : updater.py
#  Author           : Rocky Cooper (id10tmau5)
#  Version          : 2.1.1
#  Description      : "Update UVT" for the web interface: remembers which git
#                     checkout UVT was installed from, checks the remote for new
#                     commits (git fetch), and installs them (git pull --ff-only,
#                     then the platform installer). Records when it last checked
#                     and when UVT was last installed or updated.
#  Requirements     : Python 3.10+, git (for checking and updating)
#  Associated Files : <config dir>/install.json (written by 'uvt --install'),
#                     <config dir>/update.json (last check result),
#                     install.sh / install.ps1 in the recorded checkout
# ==============================================================================
"""Check for and install UVT updates from the git checkout it came from."""

import json
import os
import shutil
import subprocess
import time

from . import __version__, console, env

INSTALL_FILE = "install.json"
UPDATE_FILE = "update.json"
GIT_TIMEOUT = 90
INSTALL_TIMEOUT = 1800
SOURCE_ENV = "UVT_SOURCE_DIR"


class UpdateError(Exception):
    """An update step that cannot be done (shown to the user as is)."""


def _path(name):
    """Return the path of an updater state file in the config folder."""
    return os.path.join(env.config_dir(), name)


def _read(name):
    """Read an updater state file; a missing or damaged file reads as empty."""
    try:
        with open(_path(name), encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(name, data):
    """Write an updater state file atomically (temp file, then rename)."""
    os.makedirs(env.config_dir(), exist_ok=True)
    temp = _path(name) + ".tmp"
    with open(temp, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=1, sort_keys=True)
    os.replace(temp, _path(name))


def record_install():
    """Remember the install time and, when the installer passed it, the source checkout."""
    data = _read(INSTALL_FILE)
    source = os.environ.get(SOURCE_ENV, "").strip()
    if source and os.path.isdir(os.path.join(source, ".git")):
        data["source_dir"] = os.path.abspath(source)
    data["installed_at"] = int(time.time())
    data["version"] = __version__
    try:
        _write(INSTALL_FILE, data)
    except OSError:
        pass


def source_dir():
    """Return the recorded git checkout, or an empty string."""
    folder = _read(INSTALL_FILE).get("source_dir") or ""
    return folder if folder and os.path.isdir(os.path.join(folder, ".git")) else ""


def _git(folder, *args, timeout=GIT_TIMEOUT):
    """Run git in the checkout without ever waiting for a password prompt."""
    git = shutil.which("git")
    if not git:
        raise UpdateError("git is not installed, so UVT cannot check for updates.")
    env_vars = dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_ASKPASS="", SSH_ASKPASS="")
    try:
        done = subprocess.run([git, "-C", folder] + list(args), capture_output=True, text=True,
                              timeout=timeout, env=env_vars)
    except subprocess.TimeoutExpired:
        raise UpdateError("git %s took longer than %ds (no network?)." % (args[0], timeout))
    if done.returncode != 0:
        message = (done.stderr or done.stdout or "").strip().splitlines()
        raise UpdateError("git %s failed: %s" % (args[0], message[-1] if message else "exit %d" % done.returncode))
    return done.stdout.strip()


def status():
    """Return what the System tab shows about versions and updates."""
    install = _read(INSTALL_FILE)
    last = _read(UPDATE_FILE)
    folder = source_dir()
    info = {
        "version": __version__,
        "source_dir": folder,
        "installed_at": install.get("installed_at") or 0,
        "last_checked": last.get("checked_at") or 0,
        "behind": last.get("behind"),
        "commits": last.get("commits") or [],
        "branch": last.get("branch") or "",
        "error": last.get("error") or "",
        "git": bool(shutil.which("git")),
        "dirty": False,
    }
    if folder and info["git"]:
        try:
            info["branch"] = _git(folder, "rev-parse", "--abbrev-ref", "HEAD", timeout=15)
            info["dirty"] = bool(_git(folder, "status", "--porcelain", "--untracked-files=no", timeout=15))
        except UpdateError:
            pass
    return info


def check():
    """Fetch from the remote and count the commits this install is missing."""
    folder = source_dir()
    if not folder:
        raise UpdateError("UVT does not know which git checkout it was installed from. Run install.sh (or install.ps1) "
                          "from your clone once; after that this button works.")
    result = {"checked_at": int(time.time()), "behind": None, "commits": [], "branch": "", "error": ""}
    try:
        result["branch"] = _git(folder, "rev-parse", "--abbrev-ref", "HEAD", timeout=15)
        _git(folder, "fetch", "--quiet")
        result["behind"] = int(_git(folder, "rev-list", "--count", "HEAD..@{u}") or 0)
        log = _git(folder, "log", "--format=%h %s", "-n", "15", "HEAD..@{u}")
        result["commits"] = [line for line in log.splitlines() if line.strip()]
    except UpdateError as exc:
        result["error"] = str(exc)
    except ValueError:
        result["error"] = "git returned an unexpected commit count."
    _write(UPDATE_FILE, result)
    if result["error"]:
        raise UpdateError(result["error"])
    return status()


def installer_command(folder):
    """Return the command that reinstalls UVT from the checkout on this platform."""
    if env.IS_WINDOWS:
        shell = shutil.which("powershell") or shutil.which("pwsh") or "powershell"
        return [shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", os.path.join(folder, "install.ps1"), "-Yes"]
    return [shutil.which("bash") or "bash", os.path.join(folder, "install.sh"), "--yes"]


def apply():
    """Pull the new commits and run the installer, streaming its output. Returns the exit code."""
    folder = source_dir()
    if not folder:
        raise UpdateError("UVT does not know which git checkout it was installed from.")
    console.section("UVT Update")
    console.status("UPDATE", "Pulling the latest commits into %s..." % folder)
    output = _git(folder, "pull", "--ff-only", timeout=300)
    for line in output.splitlines()[-20:]:
        console.status("GIT", line)
    console.status("UPDATE", "Running the installer...")
    environment = dict(os.environ, **{SOURCE_ENV: folder})
    process = subprocess.Popen(installer_command(folder), cwd=folder, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               stdin=subprocess.DEVNULL, text=True, errors="replace", env=environment)
    started = time.time()
    for line in process.stdout:
        line = line.rstrip()
        if line:
            console.status("INSTALL", line)
        if time.time() - started > INSTALL_TIMEOUT:
            process.kill()
            raise UpdateError("The installer took longer than %d minutes and was stopped." % (INSTALL_TIMEOUT // 60))
    code = process.wait()
    if code == 0:
        _write(UPDATE_FILE, dict(_read(UPDATE_FILE), behind=0, commits=[], checked_at=int(time.time()), error=""))
        console.ok("UVT was updated. The web interface restarts itself to load the new version.")
    else:
        console.error("The installer stopped with exit code %d. See the lines above." % code)
    return code
