# ==============================================================================
#  Script Name      : notify.py
#  Author           : Rocky Cooper (id10tmau5)
#  Version          : 2.0.0
#  Description      : Platform notifications, wake lock and "open the report".
#                     On Android the notification is tappable (opens the
#                     report) and has a Share button. Failures notify too, so a
#                     widget run never ends silently.
#  Requirements     : Python 3.9+; Termux:API on Android, notify-send on Linux
#  Associated Files : none
# ==============================================================================
"""Notifications, wake lock and file opening."""

import os
import shlex
import shutil
import subprocess

from . import console, env

_QUIET = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}


def _run(command, timeout=15):
    """Run a helper command quietly; return True when it exited with 0."""
    try:
        return subprocess.run(command, timeout=timeout, **_QUIET).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def wake_lock(acquire):
    """Hold or release the Android wake lock so long jobs survive screen-off."""
    if not env.IS_TERMUX:
        return False
    tool = "termux-wake-lock" if acquire else "termux-wake-unlock"
    if not shutil.which(tool):
        return False
    return _run([tool])


def notify(title, text, report_path=""):
    """Show a system notification; return True when one was sent."""
    if env.IS_TERMUX:
        if not shutil.which("termux-notification"):
            return False
        command = ["termux-notification", "--id", "uvt", "-t", title, "-c", text]
        if report_path:
            quoted = shlex.quote(report_path)
            command += ["--action", "termux-open --content-type text/markdown " + quoted,
                        "--button1", "Share", "--button1-action", "termux-open --send --content-type text/markdown " + quoted]
        return _run(command)
    if env.IS_WINDOWS:
        script = (
            "Add-Type -AssemblyName System.Windows.Forms; Add-Type -AssemblyName System.Drawing; "
            "$n = New-Object System.Windows.Forms.NotifyIcon; $n.Icon = [System.Drawing.SystemIcons]::Information; "
            "$n.Visible = $true; $n.ShowBalloonTip(8000, $env:UVT_NOTIFY_TITLE, $env:UVT_NOTIFY_TEXT, 'Info'); "
            "Start-Sleep -Seconds 9; $n.Dispose()"
        )
        try:
            child_env = dict(os.environ, UVT_NOTIFY_TITLE=title, UVT_NOTIFY_TEXT=text)
            subprocess.Popen(["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", script], env=child_env, **_QUIET)
            return True
        except OSError:
            return False
    if shutil.which("notify-send"):
        return _run(["notify-send", title, text])
    return False


def open_report(path, share=False):
    """Open the report in the default app (or the Android share sheet)."""
    console.info("Opening %s..." % os.path.basename(path))
    if env.IS_TERMUX:
        command = ["termux-open", "--content-type", "text/markdown", path]
        if share:
            command.insert(1, "--send")
        return _run(command)
    if env.IS_WINDOWS:
        try:
            os.startfile(path)   # noqa: only exists on Windows
            return True
        except OSError:
            return False
    opener = shutil.which("xdg-open") or shutil.which("open")
    return _run([opener, path]) if opener else False


def open_url(url):
    """Open a URL in the default browser; return True on success."""
    if env.IS_TERMUX and shutil.which("termux-open-url"):
        return _run(["termux-open-url", url])
    try:
        import webbrowser

        return bool(webbrowser.open(url))
    except Exception:
        return False
