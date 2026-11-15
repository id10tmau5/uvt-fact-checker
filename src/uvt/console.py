# ==============================================================================
#  Script Name      : console.py
#  Author           : Rocky Cooper (id10tmau5)
#  Version          : 2.0.0
#  Description      : All user-facing terminal output: tagged status lines that
#                     wrap with a hanging indent, section spacing, an elapsed
#                     time ticker for slow phases, and a debug log file. Output
#                     can also be mirrored to listeners (the web UI job log).
#  Requirements     : Python 3.9+
#  Associated Files : env.py (log file path)
# ==============================================================================
"""Console output helpers shared by the CLI and the web UI."""

import shutil
import sys
import textwrap
import threading
import time
import traceback

from . import progress

TAG_WIDTH = 11
IN_PLACE_WIDTH = 52      # timer lines stay this short so rotating a phone does not re-wrap them
_sinks = []
_lock = threading.Lock()
_debug = False
_log_path = None
_line_dirty = False


def set_debug(enabled, log_path=None):
    """Turn debug output on/off and choose where the debug log is written."""
    global _debug, _log_path
    _debug = bool(enabled)
    _log_path = log_path


def add_sink(callback):
    """Mirror every status line to callback(tag, message)."""
    with _lock:
        _sinks.append(callback)


def remove_sink(callback):
    """Stop mirroring to a callback added with add_sink()."""
    with _lock:
        if callback in _sinks:
            _sinks.remove(callback)


def terminal_width():
    """Return the usable terminal width with a safe fallback."""
    try:
        return max(40, shutil.get_terminal_size((80, 24)).columns)
    except Exception:
        return 80


def format_status(tag, message, width=None):
    """Return a tagged line wrapped so continuation lines align with the text."""
    width = width or terminal_width()
    prefix = ("[" + tag + "]").ljust(TAG_WIDTH)
    indent = " " * len(prefix)
    lines = []
    for paragraph in str(message).splitlines() or [""]:
        wrapped = textwrap.wrap(
            paragraph,
            width=max(20, width - 1),
            initial_indent=prefix if not lines else indent,
            subsequent_indent=indent,
            break_long_words=False,
            break_on_hyphens=False,
        )
        lines.extend(wrapped or [prefix.rstrip() if not lines else ""])
    return "\n".join(lines)


def _write_log(text):
    """Append a line to the debug log file; never raise."""
    if not _log_path:
        return
    try:
        with open(_log_path, "a", encoding="utf-8") as handle:
            handle.write(time.strftime("%Y-%m-%d %H:%M:%S ") + text + "\n")
    except OSError:
        pass


def _clear_ticker_line():
    """Erase an in-place ticker line before printing a normal line."""
    global _line_dirty
    if _line_dirty:
        sys.stdout.write("\r" + " " * (terminal_width() - 1) + "\r")
        _line_dirty = False


def _emit(text):
    """Print text, replacing characters the terminal's encoding cannot show."""
    try:
        print(text, flush=True)
    except UnicodeEncodeError:
        encoding = getattr(sys.stdout, "encoding", None) or "ascii"
        print(text.encode(encoding, "replace").decode(encoding), flush=True)


def status(tag, message):
    """Print one tagged status line and mirror it to listeners and the log.

    Also a cancellation checkpoint: a job asked to stop from the web page
    stops at its next status line.
    """
    progress.checkpoint()
    with _lock:
        _clear_ticker_line()
        _emit(format_status(tag, message))
        sinks = list(_sinks)
    _write_log("[" + tag + "] " + str(message))
    for sink in sinks:
        try:
            sink(tag, str(message))
        except Exception:
            pass


def info(message):
    """Print an informational line."""
    status("INFO", message)


def ok(message):
    """Print a success line."""
    status("OK", message)


def warn(message):
    """Print a warning line."""
    status("WARNING", message)


def error(message):
    """Print an error line."""
    status("ERROR", message)


def debug(message):
    """Print a line only in --debug mode (always written to the log file)."""
    if _debug:
        status("DEBUG", message)
    else:
        _write_log("[DEBUG] " + str(message))


def debug_exception(context):
    """Record the current exception's traceback (shown only with --debug)."""
    text = traceback.format_exc()
    _write_log("[TRACEBACK] " + context + "\n" + text)
    if _debug:
        with _lock:
            _clear_ticker_line()
            _emit(text)


def section(title):
    """Print a blank line and a phase header so phases are visually separated."""
    with _lock:
        _clear_ticker_line()
        _emit("\n--- " + title + " ---")
        sinks = list(_sinks)
    _write_log("--- " + title + " ---")
    for sink in sinks:
        try:
            sink("PHASE", title)
        except Exception:
            pass


def plain(text=""):
    """Print text with no tag (menus, banners)."""
    with _lock:
        _clear_ticker_line()
        _emit(text)


def format_elapsed(seconds):
    """Return seconds as M:SS or H:MM:SS."""
    seconds = int(max(0, seconds))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return "%d:%02d:%02d" % (hours, minutes, secs)
    return "%d:%02d" % (minutes, secs)


def _write_in_place(tag, text):
    """Rewrite the current terminal line (used for timers); the text is cut to fit the screen."""
    global _line_dirty
    line = ("[" + tag + "]").ljust(TAG_WIDTH) + text
    with _lock:
        width = min(terminal_width() - 1, IN_PLACE_WIDTH)
        sys.stdout.write("\r" + line[:width].ljust(width))
        sys.stdout.flush()
        _line_dirty = True


class Ticker:
    """Show that a slow phase is alive without printing a line every second.

    On a terminal it rewrites one line in place. The timer comes FIRST so it
    stays visible on a narrow phone screen (the label is what gets cut off).
    With a limit it also counts down to the timeout. For listeners (web UI)
    and non-terminals it reports every sink_interval seconds.
    """

    def __init__(self, tag, label, sink_interval=20, limit=None):
        self.tag = tag
        self.label = label
        self.sink_interval = sink_interval
        self.limit = limit
        self._stop = threading.Event()
        self._thread = None
        self._start = 0.0

    def __enter__(self):
        self._start = time.time()
        status(self.tag, self.label + "...")
        self._timer = progress.timer_start(self.label, limit=self.limit)
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *exc):
        progress.timer_end(getattr(self, "_timer", 0))
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)
        with _lock:
            _clear_ticker_line()
        return False

    def elapsed(self):
        """Return seconds since the ticker started."""
        return time.time() - self._start

    def timer_text(self, elapsed):
        """Return '0:45 elapsed' or, with a limit, '0:45 elapsed, times out in 1:15'."""
        text = format_elapsed(elapsed) + " elapsed"
        if self.limit:
            text += ", times out in " + format_elapsed(max(0, self.limit - elapsed))
        return text

    def _run(self):
        """Background loop that refreshes the timer line."""
        last_sink = 0.0
        is_tty = sys.stdout.isatty()
        while not self._stop.wait(1.0):
            elapsed = self.elapsed()
            if is_tty:
                _write_in_place(self.tag, self.timer_text(elapsed) + " | " + self.label)
            if elapsed - last_sink >= self.sink_interval:
                last_sink = elapsed
                message = self.label + "... " + self.timer_text(elapsed)
                _write_log("[" + self.tag + "] " + message)
                with _lock:
                    sinks = list(_sinks)
                for sink in sinks:
                    try:
                        sink(self.tag, message)
                    except Exception:
                        pass
                if not is_tty and not sinks:
                    _emit(format_status(self.tag, message))


def countdown(tag, label, seconds):
    """Wait for a number of seconds while showing a live countdown on a terminal."""
    remaining = int(round(seconds))
    if remaining <= 0:
        return
    is_tty = sys.stdout.isatty()
    deadline = time.time() + seconds
    timer = progress.timer_start(label, deadline=deadline)
    try:
        _wait_until(tag, label, deadline, is_tty)
    finally:
        progress.timer_end(timer)
    with _lock:
        _clear_ticker_line()


def _wait_until(tag, label, deadline, is_tty):
    """Sleep until the deadline, refreshing the countdown and honouring cancel requests."""
    while True:
        progress.checkpoint()
        left = deadline - time.time()
        if left <= 0:
            break
        if is_tty:
            _write_in_place(tag, "%s in %ds" % (label, int(left) + 1))
        time.sleep(min(1.0, left))
    with _lock:
        _clear_ticker_line()


def ask(prompt, default=""):
    """Read a line from the user; return default when input is not possible."""
    with _lock:
        _clear_ticker_line()
    try:
        return input(prompt).strip()
    except EOFError:
        return default


def confirm(prompt, default=False, assume_yes=False):
    """Ask a yes/no question. assume_yes (the -y flag) answers yes silently."""
    if assume_yes:
        return True
    suffix = " [Y/n]: " if default else " [y/N]: "
    answer = ask(prompt + suffix, "").lower()
    if not answer:
        return default
    return answer in ("y", "yes")
