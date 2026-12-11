# ==============================================================================
#  Script Name      : notify.py
#  Author           : Rocky Cooper (id10tmau5)
#  Version          : 2.1.1
#  Description      : Platform notifications, wake lock and "open the report".
#                     On Android the notification is tappable (opens the
#                     report) and has a Share button. Failures notify too, so a
#                     widget run never ends silently.
#  Requirements     : Python 3.10+; Termux:API on Android, notify-send on Linux
#  Associated Files : none
# ==============================================================================
"""Notifications, wake lock and file opening."""

import os
import shlex
import shutil
import subprocess
import threading

from . import console, env

_QUIET = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}


def _run(command, timeout=15):
    """Run a helper command quietly; return True when it exited with 0."""
    try:
        return subprocess.run(command, timeout=timeout, **_QUIET).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


_wake = {"holders": 0}
_wake_lock_guard = threading.Lock()


def wake_lock(acquire):
    """Hold or release the Android wake lock so long jobs survive screen-off.

    Counted: a check that finishes inside a background web interface releases
    its own hold without dropping the server's.
    """
    if not env.IS_TERMUX:
        return False
    tool = "termux-wake-lock" if acquire else "termux-wake-unlock"
    if not shutil.which(tool):
        return False
    with _wake_lock_guard:
        if acquire:
            _wake["holders"] += 1
            return _run([tool]) if _wake["holders"] == 1 else True
        if _wake["holders"] <= 0:
            return False
        _wake["holders"] -= 1
        return _run([tool]) if _wake["holders"] == 0 else True


WEB_NOTIFICATION_ID = "uvt-web"


def web_notification(url, stop_command, shutdown_command):
    """Show a lasting notification for a running background web interface: Open, Stop (standby), Shut down."""
    if not (env.IS_TERMUX and shutil.which("termux-notification")):
        return False
    return _run(["termux-notification", "--id", WEB_NOTIFICATION_ID, "--ongoing", "--priority", "low",
                 "-t", "UVT web interface is running",
                 "-c", "Tap to open it. Stop pauses it (the page can start it again); Shut down turns it off.",
                 "--action", "termux-open-url " + shlex.quote(url),
                 "--button1", "Open", "--button1-action", "termux-open-url " + shlex.quote(url),
                 "--button2", "Stop", "--button2-action", stop_command,
                 "--button3", "Shut down", "--button3-action", shutdown_command])


def web_standby_notification(url, start_and_open, start_command, shutdown_command):
    """Show the notification for a stopped (standby) web interface: tap starts and opens it."""
    if not (env.IS_TERMUX and shutil.which("termux-notification")):
        return False
    return _run(["termux-notification", "--id", WEB_NOTIFICATION_ID, "--ongoing", "--priority", "low",
                 "-t", "UVT web interface is stopped",
                 "-c", "Start brings it back (an open page reconnects by itself). Shut down turns it off completely.",
                 "--action", start_and_open,
                 "--button1", "Start", "--button1-action", start_command,
                 "--button2", "Shut down", "--button2-action", shutdown_command])


def web_off_notification(start_and_open, start_command):
    """After a full shut down: a dismissable notification that can start the web interface again."""
    if not (env.IS_TERMUX and shutil.which("termux-notification")):
        return False
    return _run(["termux-notification", "--id", WEB_NOTIFICATION_ID, "--priority", "low",
                 "-t", "UVT web interface is off",
                 "-c", "Start brings it back (an open page reconnects by itself). Swipe to dismiss.",
                 "--action", start_and_open,
                 "--button1", "Start", "--button1-action", start_command])


def clear_web_notification():
    """Remove the background web interface notification."""
    if env.IS_TERMUX and shutil.which("termux-notification-remove"):
        _run(["termux-notification-remove", WEB_NOTIFICATION_ID])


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
