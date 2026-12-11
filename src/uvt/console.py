# ==============================================================================
#  Script Name      : console.py
#  Author           : Rocky Cooper (id10tmau5)
#  Version          : 2.1.1
#  Description      : All user-facing terminal output: tagged status lines that
#                     wrap with a hanging indent, section spacing, an elapsed
#                     time ticker for slow phases, and a debug log file. Output
#                     can also be mirrored to listeners (the web UI job log).
#                     Optional colour (NO_COLOR, TERM=dumb and pipes turn it
#                     off) and the width-aware ASCII banner.
#  Requirements     : Python 3.10+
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


def detach_log():
    """Stop writing the debug log file (used before the log is deleted, so it is not re-created)."""
    global _log_path
    _log_path = None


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


# -- colour --------------------------------------------------------------------------------
# Tags keep their text ([OK], [ERROR] ...), so colour is never the only signal. Colour is used only
# on a terminal, never in pipes, logs or the web job log, and is off for NO_COLOR, TERM=dumb or --no-color.
_color = None                    # None = decide on first use
_TAG_COLORS = {                  # palette.json brand/ui colours as 24-bit RGB, with a basic ANSI fallback
    "OK": ((45, 212, 191), "32"), "DONE": ((45, 212, 191), "32"), "PASS": ((45, 212, 191), "32"),
    "WARN": ((245, 185, 74), "33"), "WARNING": ((245, 185, 74), "33"), "HOLD": ((245, 185, 74), "33"),
    "ERROR": ((255, 138, 128), "31"), "FAIL": ((255, 138, 128), "31"), "ABORT": ((255, 138, 128), "31"),
}
_DEFAULT_TAG_COLOR = ((124, 147, 255), "34")       # indigo-light for INFO, SOURCE, AI, ...
_BANNER_ROWS = ((51, 85, 224), (60, 110, 230), (60, 140, 225), (45, 170, 205), (35, 195, 190), (45, 212, 191))


def _enable_windows_ansi():
    """Turn on escape-code support in the Windows console; return False when it is not available."""
    try:
        import ctypes

        kernel = ctypes.windll.kernel32
        handle = kernel.GetStdHandle(-11)                     # standard output
        mode = ctypes.c_uint32()
        if not kernel.GetConsoleMode(handle, ctypes.byref(mode)):
            return False
        return bool(kernel.SetConsoleMode(handle, mode.value | 0x0004))   # ENABLE_VIRTUAL_TERMINAL_PROCESSING
    except Exception:
        return False


def set_color(enabled):
    """Force colour on or off (None = automatic)."""
    global _color
    _color = enabled


def color_enabled():
    """Return True when status tags and headers should be coloured."""
    global _color
    if _color is None:
        import os

        wanted = (sys.stdout.isatty() and not os.environ.get("NO_COLOR")
                  and os.environ.get("TERM", "") != "dumb")
        if wanted and os.name == "nt":
            wanted = _enable_windows_ansi()
        _color = bool(wanted)
    return _color


def _truecolor():
    """Return True when the terminal says it can show 24-bit colour."""
    import os

    return os.environ.get("COLORTERM", "").lower() in ("truecolor", "24bit") or os.name == "nt"


def paint(text, rgb, basic="0", bold=False):
    """Wrap text in a colour escape (24-bit when supported, else a basic ANSI colour)."""
    if not color_enabled():
        return text
    code = ("38;2;%d;%d;%d" % rgb) if _truecolor() else basic
    return "\033[%s%sm%s\033[0m" % ("1;" if bold else "", code, text)


def _paint_tag(line, tag):
    """Colour only the leading [TAG] of a formatted status line."""
    if not color_enabled():
        return line
    token = "[" + tag + "]"
    if not line.startswith(token):
        return line
    rgb, basic = _TAG_COLORS.get(tag, _DEFAULT_TAG_COLOR)
    return paint(token, rgb, basic, bold=True) + line[len(token):]


# -- banner --------------------------------------------------------------------------------
_BIG = (
    "██╗   ██╗██╗   ██╗████████╗",
    "██║   ██║██║   ██║╚══██╔══╝",
    "██║   ██║██║   ██║   ██║   ",
    "██║   ██║╚██╗ ██╔╝   ██║   ",
    "╚██████╔╝ ╚████╔╝    ██║   ",
    " ╚═════╝   ╚═══╝     ╚═╝   ",
)
_BIG_ASCII = (
    " _   ___     _______ ",
    "| | | \\ \\   / /_   _|",
    "| | | |\\ \\ / /  | |  ",
    "| |_| | \\ V /   | |  ",
    " \\___/   \\_/    |_|  ",
    "                     ",
)


def _can_show_unicode():
    """Return True when stdout can print the block characters of the big banner."""
    encoding = (getattr(sys.stdout, "encoding", None) or "").lower()
    try:
        "█╗✓·".encode(encoding or "ascii")
        return True
    except (LookupError, UnicodeEncodeError):
        return False


def banner_lines(version, width=None, unicode=None):
    """Return the banner as plain lines that fit the width: big letters beside the text, stacked, or one line."""
    width = width or terminal_width()
    unicode = _can_show_unicode() if unicode is None else unicode
    letters = _BIG if unicode else _BIG_ASCII
    dot = "·" if unicode else "-"
    check = "✓" if unicode else "+"
    text = ["F A C T   C H E C K E R", "Transcribe any video. Check every claim.", "v%s %s on-device Whisper %s cited verdicts" % (version, dot, dot)]
    art = len(letters[0])
    if width >= art + 4 + max(len(t) for t in text):
        rows = [letters[i] + "    " + ("", text[0], "", text[1], text[2], "")[i] for i in range(6)]
        return [r.rstrip() for r in rows]
    if width >= art + 2:
        return [l.rstrip() for l in letters] + [t for t in text[:2] if len(t) <= width] + ["v%s" % version]
    short = "UVT Fact Checker %s v%s" % (check, version)
    return [short if len(short) <= width else "UVT v%s" % version]


def banner(version):
    """Print the banner when writing to a terminal (never in pipes, logs or the web job log)."""
    import os

    if not sys.stdout.isatty() or os.environ.get("UVT_NO_BANNER"):
        return
    lines = banner_lines(version)
    with _lock:
        _clear_ticker_line()
        _emit("")
        for index, line in enumerate(lines):
            rgb = _BANNER_ROWS[min(index, len(_BANNER_ROWS) - 1)]
            _emit(paint(line, rgb, "36" if index < 6 else "0", bold=index < 6))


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
        _emit(_paint_tag(format_status(tag, message), tag))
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
        _emit("\n" + paint("--- " + title + " ---", (124, 147, 255), "34", bold=True))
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
