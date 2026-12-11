# ==============================================================================
#  Script Name      : cli.py
#  Author           : Rocky Cooper (id10tmau5)
#  Version          : 2.1.1
#  Description      : Command-line interface: argument parsing, the interactive
#                     menu, provider selection, the key and settings managers,
#                     and maintenance commands. main() only dispatches and owns
#                     the exit code.
#  Requirements     : Python 3.10+
#  Associated Files : pipeline.py, webui.py, deps.py, integrate.py, README.md
# ==============================================================================
"""UVT command-line interface."""

import argparse
import getpass
import os
import shutil
import sys

from . import APP_NAME, __version__, console, env, providers, settings as settings_mod
from .exitcodes import EXIT_DEPENDENCY, EXIT_ERROR, EXIT_INTERRUPTED, EXIT_MEANINGS, EXIT_OK
from .keystore import SERVICE_KEYS, Keystore, KeystoreError, PassphraseRequired, quarantine_unreadable_store
from .pipeline import JobOptions, run_job

MAX_LOG_BYTES = 1024 * 1024
CONFIG_FILES = ("settings.json", "secrets.json", ".uvt_key", "config.json", "uvt.log", "uvt.log.1")


class UvtArgumentParser(argparse.ArgumentParser):
    """ArgumentParser whose usage errors exit with 1 (argparse's default of 2 means 'partial success' here)."""

    def error(self, message):
        """Print usage and exit with UVT's general error code (1) instead of argparse's 2."""
        self.print_usage(sys.stderr)
        self.exit(EXIT_ERROR, "%s: error: %s\n" % (self.prog, message))


def claim_count(text):
    """argparse type for --max-claims: an integer from 1 to 25."""
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError("must be a number from 1 to 25")
    if not 1 <= value <= 25:
        raise argparse.ArgumentTypeError("must be a number from 1 to 25")
    return value


def build_parser():
    """Create the argument parser (every v1 flag still works)."""
    codes = "\n".join("  %-3d %s" % (code, text) for code, text in sorted(EXIT_MEANINGS.items()))
    parser = UvtArgumentParser(
        prog="uvt",
        description="%s v%s\nTranscribes a video locally, then researches and fact-checks its claims." % (APP_NAME, __version__),
        epilog="Run without arguments for the interactive menu.\n\nExit codes:\n%s\n\nFull guide: README.md" % codes,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("source", nargs="?", help="Video URL, shared text containing a URL, or a local file path.")
    parser.add_argument("-v", "--version", action="version", version="%s %s" % (APP_NAME, __version__))

    run = parser.add_argument_group("processing")
    run.add_argument("-P", "--provider", metavar="NAME", help="AI provider (name, id or menu number); 'ask' shows the menu.")
    run.add_argument("--no-ai", action="store_true", help="Transcribe only; skip the fact-check.")
    run.add_argument("-l", "--low-power", action="store_true", help="Use the 'tiny' Whisper model (faster, less accurate).")
    run.add_argument("--whisper-model", choices=settings_mod.WHISPER_MODELS, help="Whisper model size (default: saved setting).")
    run.add_argument("--language", metavar="CODE", help="Spoken language, e.g. en (default: auto-detect).")
    run.add_argument("--research", choices=settings_mod.RESEARCH_MODES, help="Where live evidence comes from.")
    run.add_argument("--quality", choices=settings_mod.QUALITY_LEVELS, help="Which model tier to prefer.")
    run.add_argument("--max-claims", type=claim_count, metavar="N", help="How many claims to research (1-25).")
    run.add_argument("-o", "--open", action="store_true", help="Open the report when it is finished.")
    run.add_argument("--model", metavar="NAME", help="Model for this run (overrides the saved or automatic choice).")
    run.add_argument("--base-url", metavar="URL", help="Endpoint for this run's provider (an OpenAI-compatible server, a proxy).")
    run.add_argument("--search-url", metavar="URL", help="SearXNG instance for this run (implies --research searxng).")

    ui = parser.add_argument_group("web interface")
    ui.add_argument("--gui", action="store_true", help="Start the local web interface.")
    ui.add_argument("--host", default="127.0.0.1", help="Address for --gui (use 0.0.0.0 to allow your network).")
    ui.add_argument("--port", type=int, default=8787, help="Port for --gui (default 8787).")
    ui.add_argument("--no-browser", action="store_true", help="Do not open the browser automatically.")
    ui.add_argument("--background", action="store_true",
                    help="With --gui: run the web interface detached, so the terminal (or Termux session) can close.")
    ui.add_argument("--stop", action="store_true", help="With --gui: shut down the running web interface completely.")
    ui.add_argument("--standby", action="store_true",
                    help="With --gui --stop: stop a background web interface but leave a small listener, so the page "
                         "or the notification can start it again.")

    cfg = parser.add_argument_group("configuration")
    cfg.add_argument("--keys", action="store_true", help="Add, replace or remove saved API keys.")
    cfg.add_argument("--set", action="append", metavar="KEY=VALUE", default=[], help="Change a setting (repeatable).")
    cfg.add_argument("--show-settings", action="store_true", help="Print current settings.")
    cfg.add_argument("--install", action="store_true", help="Create the 'uvt' command, widget shortcuts and share hook.")
    cfg.add_argument("--force", action="store_true", help="With --install: replace files UVT did not create (backups kept).")

    ext = parser.add_argument_group("custom providers and search")
    ext.add_argument("--add-provider", metavar="NAME",
                     help="Add (or update) an OpenAI-compatible provider under a short name. Presets: %s. "
                          "Others need --url." % ", ".join(sorted(custom_presets())))
    ext.add_argument("--url", metavar="URL", help="With --add-provider: its base URL, e.g. https://openrouter.ai/api/v1")
    ext.add_argument("--label", metavar="TEXT", help="With --add-provider: the name shown in menus.")
    ext.add_argument("--no-key", action="store_true", help="With --add-provider: the server needs no API key.")
    ext.add_argument("--remove-provider", metavar="NAME", help="Remove a provider added with --add-provider.")
    ext.add_argument("--list-providers", action="store_true", help="List built-in and custom providers.")
    ext.add_argument("--add-search", metavar="URL", help="Save a SearXNG instance as a research source.")

    fix = parser.add_argument_group("maintenance")
    fix.add_argument("--doctor", action="store_true", help="Check every dependency and report problems.")
    fix.add_argument("--update", action="store_true", help="Upgrade yt-dlp (fixes most 'site stopped working' errors).")
    fix.add_argument("--repair", action="store_true", help="Reinstall dependencies. Keys and settings are kept.")
    fix.add_argument("-c", "--clear-cache", action="store_true", help="Delete cached Whisper models (asks first) and forget recent model/search failures.")
    fix.add_argument("-p", "--purge", action="store_true", help="Delete all saved reports (asks first).")
    fix.add_argument("-r", "--reset", action="store_true", help="Erase keys, settings and shortcuts (asks first).")
    fix.add_argument("--uninstall", action="store_true",
                     help="Remove UVT and everything it created (asks first; reports and Whisper models only if you say so).")
    fix.add_argument("--dry-run", action="store_true", help="With --uninstall: only list what would be removed.")
    fix.add_argument("--clear-log", action="store_true", help="Delete UVT's log files (they can contain video titles and links).")
    fix.add_argument("-y", "--yes", action="store_true", help="Answer yes to confirmation prompts.")
    fix.add_argument("--debug", action="store_true", help="Show tracebacks and extra detail.")
    fix.add_argument("--no-color", action="store_true", help="Plain output without colour (also: NO_COLOR=1). UVT_NO_BANNER=1 hides the banner.")
    fix.add_argument("--import-check", action="store_true", help=argparse.SUPPRESS)   # used internally by the dependency check
    return parser


# -- setup helpers ---------------------------------------------------------------
def start_logging(debug):
    """Point the debug log at the config folder and keep it from growing forever."""
    try:
        env.ensure_private_dir(env.config_dir())
        path = env.log_file()
        if os.path.exists(path) and os.path.getsize(path) > MAX_LOG_BYTES:
            os.replace(path, path + ".1")
        console.set_debug(debug, path)
    except OSError:
        console.set_debug(debug, None)


def check_python():
    """Return True when the interpreter is new enough."""
    if sys.version_info < env.MIN_PYTHON:
        console.error("Python %d.%d or newer is required (this is %s)." % (env.MIN_PYTHON + (sys.version.split()[0],)))
        return False
    return True


def open_keystore(interactive):
    """Open the key store. Return (keystore or None, problem text)."""
    try:
        store = Keystore()
        if store.migrated:
            console.ok("Imported %d saved API key(s) from UVT v1." % len(store.names()))
        return store, ""
    except PassphraseRequired as exc:
        if interactive:
            for _ in range(3):
                try:
                    return Keystore(passphrase=getpass.getpass("Key store passphrase: ")), ""
                except PassphraseRequired:
                    continue
                except KeystoreError as inner:
                    console.error(str(inner))
        return None, str(exc)
    except KeystoreError as exc:
        return None, str(exc)
    except ImportError as exc:
        return None, "The 'cryptography' package is missing (%s). Run 'uvt --doctor'." % exc


def open_keystore_for_editing():
    """Open the key store for the key manager, offering a fresh start when it is unreadable."""
    keystore, problem = open_keystore(True)
    if keystore is not None or not problem:
        return keystore
    console.error(problem)
    if "passphrase" in problem.lower() or "cryptography" in problem.lower():
        return None
    console.info("You can start a new, empty key store. The unreadable files are renamed, not deleted, and settings are kept.")
    if not console.confirm("Start a new key store now?", default=False):
        return None
    for path in quarantine_unreadable_store():
        console.info("Kept as %s" % path)
    keystore, problem = open_keystore(True)
    if problem:
        console.error(problem)
    return keystore


def apply_overrides(settings, args):
    """Apply command-line overrides to the loaded settings (not saved)."""
    if args.low_power:
        settings["whisper_model"] = "tiny"
    if args.whisper_model:
        settings["whisper_model"] = args.whisper_model
    if args.language:
        settings["language"] = args.language.strip()
    if args.research:
        settings["research_mode"] = args.research
    if args.quality:
        settings["quality"] = args.quality
    if args.max_claims is not None:
        settings["max_claims"] = args.max_claims
    if args.search_url:
        settings["searxng_url"] = check_url(args.search_url, "--search-url")
        if not args.research:
            settings["research_mode"] = "searxng"
    if args.base_url:
        check_url(args.base_url, "--base-url")
    return settings


def check_url(url, option):
    """Validate a URL given on the command line; raise SystemExit with a clear message when it is unusable."""
    from .providers.custom import is_local_url, _is_private_host
    import urllib.parse

    parsed = urllib.parse.urlparse(str(url).strip())
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise SystemExit("%s must start with http:// or https:// (got %r)." % (option, url))
    if parsed.scheme == "http" and not (is_local_url(url) or _is_private_host(parsed.hostname or "")):
        console.warn("%s uses plain http:// to an internet address: anything sent, including an API key, is unencrypted." % option)
    return str(url).strip().rstrip("/")


def apply_run_provider_overrides(settings, args, provider_id):
    """Point this run's provider at --base-url / --model (not saved)."""
    if provider_id in ("none", "", None):
        return settings
    if args.base_url:
        settings["base_urls"] = dict(settings.get("base_urls") or {}, **{provider_id: args.base_url.strip().rstrip("/")})
    if args.model:
        settings["models"] = dict(settings.get("models") or {}, **{provider_id: args.model.strip()})
    return settings


# -- custom providers and search ----------------------------------------------------------
def custom_presets():
    """Return the preset names for --add-provider (imported late to keep startup light)."""
    from .providers.custom import PRESETS

    return PRESETS


def edit_custom_provider(args):
    """Add, update or remove a user-defined provider and save it in settings. Returns an exit code."""
    from .providers.custom import CustomError, make_spec

    stored = settings_mod.load()
    custom = dict(stored.get("custom_providers") or {})
    if args.remove_provider:
        name = args.remove_provider.strip().lower()
        if name not in custom:
            console.error("No custom provider called '%s'. See 'uvt --list-providers'." % name)
            return EXIT_ERROR
        del custom[name]
        stored["custom_providers"] = custom
        if stored.get("default_provider") == name:
            stored["default_provider"] = ""
        settings_mod.save(stored)
        console.ok("Removed the provider '%s'. Its saved key (if any) is still in the key store; remove it with 'uvt --keys'." % name)
        return EXIT_OK
    try:
        name, spec = make_spec(args.add_provider, url=args.url, model=args.model, label=args.label,
                               needs_key=False if args.no_key else None, reserved=providers.BUILTIN_IDS + ("none",))
    except CustomError as exc:
        console.error(str(exc))
        return EXIT_ERROR
    existed = name in custom
    custom[name] = spec
    stored["custom_providers"] = custom
    settings_mod.save(stored)
    console.ok("%s the provider '%s' (%s, %s)." % ("Updated" if existed else "Added", name, spec["label"], spec["url"]))
    if spec["needs_key"]:
        where = (" Get one at %s" % spec["key_url"]) if spec["key_url"] else ""
        console.info("It needs an API key: add it with 'uvt --keys' or set UVT_KEY_%s.%s" % (name.upper(), where))
    console.info("Use it with:  uvt -P %s \"<video link>\"   (or pick it in the web interface)" % name)
    return EXIT_OK


def list_providers():
    """Print every provider, custom ones with their address. Returns an exit code."""
    keystore, _problem = open_keystore(False)
    console.section("Providers")
    for number, provider_id, label in providers.menu():
        if provider_id == "none":
            continue
        cls = providers.BY_ID[provider_id]
        key = "no key needed" if not cls.needs_key else ("key saved" if keystore and keystore.has(provider_id) else "no key yet")
        extra = ("  [custom: %s]" % cls.default_base) if getattr(cls, "custom", False) else ""
        console.plain(" %2s. %-12s %-28s %s%s" % (number, provider_id, label, key, extra))
    console.plain("\n Add one:  uvt --add-provider NAME --url https://.../v1 [--model M] [--no-key]")
    return EXIT_OK


def save_search_url(url):
    """Save a SearXNG instance as the search backend. Returns an exit code."""
    clean = check_url(url, "--add-search")
    settings_mod.save(settings_mod.set_value(settings_mod.load(), "searxng_url", clean))
    console.ok("Saved SearXNG at %s. 'auto' research uses it when the provider has no web search of its own; "
               "force it with --research searxng." % clean)
    console.info("SearXNG must allow JSON output (search.formats: [html, json] in its settings.yml).")
    return EXIT_OK


def clear_logs():
    """Delete uvt.log, its rotated copy and the web interface log. Returns an exit code."""
    removed = 0
    console.detach_log()               # otherwise the message below would start a new log file
    for path in (env.log_file(), env.log_file() + ".1", os.path.join(env.config_dir(), "web.log")):
        try:
            os.remove(path)
            removed += 1
        except FileNotFoundError:
            pass
        except OSError as exc:
            console.error("Could not delete %s (%s)" % (path, exc))
            return EXIT_ERROR
    console.ok("Deleted %d log file(s)." % removed)
    return EXIT_OK


# -- provider and keys -----------------------------------------------------------
def print_provider_menu(keystore):
    """Show the numbered provider list with key status."""
    console.plain("\n--- AI Provider ---")
    for number, provider_id, label in providers.menu():
        note = ""
        if provider_id != "none":
            cls = providers.BY_ID[provider_id]
            if keystore is not None and keystore.has(provider_id):
                note = "[KEY SAVED]"
            elif not cls.needs_key:
                note = "[no key needed]"
            if cls.native_search:
                note = (note + " [web search]").strip()
        console.plain(" %s. %-34s %s" % (number, label, note))


def ask_provider(keystore, settings):
    """Ask until a valid provider is chosen; optionally save it as the default."""
    while True:
        print_provider_menu(keystore)
        choice = providers.resolve(console.ask("\n Select a provider (number): ", "0"))
        if choice is not None:
            break
        console.error("That is not one of the options. Enter a number from the list.")
    if console.confirm(" Use this choice every time (skip this question)?", default=False):
        settings["default_provider"] = choice
        try:
            settings_mod.save(settings_mod.set_value(settings_mod.load(), "default_provider", choice))
            console.ok("Saved. Change it later with: uvt --set default_provider=<name>   (or -P ask)")
        except (OSError, ValueError) as exc:
            console.warn("The default could not be saved (%s)." % exc)
    return choice


def choose_provider(args, settings, keystore):
    """Decide which provider this run uses. Return a provider id or 'none'."""
    if args.no_ai:
        return "none"
    interactive = sys.stdin.isatty()
    if args.provider:
        if args.provider.strip().lower() == "ask":
            return ask_provider(keystore, settings) if interactive else "none"
        chosen = providers.resolve(args.provider)
        if chosen is None:
            raise ValueError("Unknown provider '%s'. Options: %s" % (
                args.provider, ", ".join(pid for _, pid, _ in providers.menu())))
        return chosen
    saved = providers.resolve(settings.get("default_provider"))
    if saved:
        if saved != "none":
            console.info("Provider: %s (saved default; use -P ask to choose another)" % providers.BY_ID[saved].label)
        return saved
    if interactive:
        return ask_provider(keystore, settings)
    console.warn("No provider was chosen and there is no terminal to ask in; transcribing only.")
    return "none"


def ensure_provider_key(provider_id, keystore):
    """Prompt for a missing provider key when a terminal is available."""
    if provider_id == "none" or keystore is None:
        return
    cls = providers.BY_ID[provider_id]
    if not cls.needs_key or keystore.has(provider_id) or not sys.stdin.isatty():
        return
    if cls.key_url:
        console.info("No key saved for %s yet. Get one at %s" % (cls.label, cls.key_url))
    value = getpass.getpass("Enter the API key for %s (input is hidden): " % cls.label).strip()
    if value:
        try:
            keystore.set(provider_id, value)
            console.ok("Key saved (encrypted) for %s." % cls.label)
        except KeystoreError as exc:
            console.error(str(exc))


def manage_keys(keystore):
    """Interactive key manager: add, replace or remove one key at a time."""
    if keystore is None:
        return EXIT_ERROR
    entries = [(cls.id, cls.label) for cls in providers.all_classes() if cls.needs_key] + list(SERVICE_KEYS.items())
    while True:
        console.plain("\n--- Saved API Keys (%s) ---" % ("passphrase-protected" if keystore.mode == "passphrase" else "key-file encryption"))
        for index, (name, label) in enumerate(entries, start=1):
            console.plain(" %2d. %-30s %s" % (index, label, "[KEY SAVED]" if name in keystore.names() else ""))
        console.plain("  P. %s passphrase protection" % ("Turn off" if keystore.mode == "passphrase" else "Turn on"))
        console.plain("  0. Back")
        choice = console.ask("\n Select: ", "0").lower()
        if choice in ("0", ""):
            return EXIT_OK
        try:
            if choice == "p":
                if keystore.mode == "passphrase":
                    keystore.disable_passphrase()
                    console.ok("Passphrase protection is off.")
                else:
                    console.info("With a passphrase, keys are only as safe as the passphrase, and every run asks for it "
                                 "(or reads UVT_PASSPHRASE). There is no recovery if you forget it.")
                    first = getpass.getpass("New passphrase (8+ characters): ")
                    if first != getpass.getpass("Repeat passphrase: "):
                        console.error("The passphrases did not match.")
                        continue
                    keystore.enable_passphrase(first)
                    console.ok("Passphrase protection is on.")
                continue
            index = int(choice)
            if not 1 <= index <= len(entries):
                raise IndexError
            name, label = entries[index - 1]
        except (ValueError, IndexError):
            console.error("That is not one of the options.")
            continue
        except KeystoreError as exc:
            console.error(str(exc))
            continue
        where = key_url(name)
        if where:
            console.info("Get a %s key at %s" % (label, where))
        value = getpass.getpass("New key for %s (hidden; Enter = keep, '-' = remove): " % label).strip()
        try:
            if value == "-":
                console.ok("Key removed." if keystore.delete(name) else "There was no saved key.")
            elif value:
                keystore.set(name, value)
                console.ok("Key saved for %s." % label)
        except KeystoreError as exc:
            console.error(str(exc))


def key_url(name):
    """Return the page where a provider's or service's API key is created, or ''."""
    from .keystore import SERVICE_KEY_URLS

    cls = providers.BY_ID.get(name)
    return getattr(cls, "key_url", "") if cls else SERVICE_KEY_URLS.get(name, "")


def show_settings(settings):
    """Print every setting and its current value."""
    console.plain("\n--- Settings (%s) ---" % settings_mod.settings_path())
    for key in sorted(settings_mod.DEFAULTS):
        console.plain(" %-20s %s" % (key, settings.get(key)))
    return EXIT_OK


def apply_set_arguments(pairs):
    """Handle --set KEY=VALUE arguments and save. Return an exit code."""
    data = settings_mod.load()
    changed = []
    try:
        for pair in pairs:
            if "=" not in pair:
                raise ValueError("Use --set KEY=VALUE (got '%s')." % pair)
            key, value = pair.split("=", 1)
            key = key.strip()
            if key == "default_provider" and value.strip():
                resolved = providers.resolve(value)
                if resolved is None:
                    raise ValueError("Unknown provider '%s'." % value)
                value = resolved
            settings_mod.set_value(data, key, value)
            changed.append("%s = %s" % (key, data.get(key.split(".")[0])))
        settings_mod.save(data)
        for line in changed:
            console.ok(line)
    except (ValueError, TypeError, OSError) as exc:
        console.error(str(exc))
        return EXIT_ERROR
    return EXIT_OK


def edit_settings():
    """Interactive settings editor."""
    while True:
        data = settings_mod.load()
        show_settings(data)
        line = console.ask("\n Type KEY=VALUE to change a setting, or Enter to go back: ", "")
        if not line:
            return EXIT_OK
        apply_set_arguments([line])


# -- maintenance -----------------------------------------------------------------
def purge_reports(assume_yes):
    """Delete every saved report after confirmation."""
    folder = env.output_dir()
    files = []
    if os.path.isdir(folder):
        # Only UVT's own reports: the folder may hold other files (or be a shared folder).
        files = [name for name in os.listdir(folder)
                 if name.startswith("UVT_") and name.endswith(".md") and os.path.isfile(os.path.join(folder, name))]
    if not files:
        console.info("There are no saved reports to delete.")
        return EXIT_OK
    console.warn("%d saved report(s) in %s will be permanently deleted." % (len(files), folder))
    if not console.confirm("Delete them all?", assume_yes=assume_yes):
        console.info("Nothing was deleted.")
        return EXIT_OK
    for name in files:
        os.remove(os.path.join(folder, name))
    console.ok("All saved reports were deleted.")
    return EXIT_OK


def remove_config_files():
    """Delete only the files UVT itself keeps in the config folder, then the folder if empty."""
    folder = env.config_dir()
    for name in CONFIG_FILES:
        for path in (os.path.join(folder, name), os.path.join(folder, name + ".tmp")):
            if os.path.isfile(path):
                os.remove(path)
    try:
        os.rmdir(folder)
    except OSError:
        pass        # something else lives there; leave it alone


def reset_environment(assume_yes):
    """Erase keys, settings, shortcuts and temporary files after confirmation."""
    console.plain("\n" + "=" * 50 + "\n  FACTORY RESET\n" + "=" * 50)
    console.plain(" This erases: saved API keys and the encryption key, settings,\n the Android widget shortcuts and temporary files.")
    if not console.confirm("\n Are you sure you want to reset?", assume_yes=assume_yes):
        console.info("Reset canceled.")
        return EXIT_OK
    also_reports = console.confirm(" Also delete all saved reports?", assume_yes=False) if not assume_yes else False
    remove_config_files()
    shutil.rmtree(env.temp_root(), ignore_errors=True)
    for name in ("UVT_Quick_Check.sh", "UVT_Web_UI.sh", os.path.join("tasks", "UVT_Web_UI.sh")):
        path = os.path.join(env.shortcuts_dir(), name)
        if os.path.exists(path):
            os.remove(path)
    if also_reports:
        purge_reports(True)
    console.ok("UVT was reset. Run 'uvt --install' to recreate the shortcuts.")
    return EXIT_OK


# -- running a job ---------------------------------------------------------------
def process_source(source, args, settings, ask_options=False):
    """Run one job from the CLI and return its exit code."""
    from . import deps

    if not deps.ensure_ready(assume_yes=args.yes):
        return EXIT_DEPENDENCY
    keystore, problem = None, ""
    wanted = providers.resolve(args.provider or settings.get("default_provider"))
    if not args.no_ai and wanted != "none":
        # Transcript-only runs never touch the key store (no passphrase prompt, no key errors).
        keystore, problem = open_keystore(sys.stdin.isatty())
        if problem:
            console.error(problem)
    try:
        provider_id = choose_provider(args, settings, keystore)
    except ValueError as exc:
        console.error(str(exc))
        return EXIT_ERROR
    ensure_provider_key(provider_id, keystore)
    settings = apply_run_provider_overrides(settings, args, provider_id)
    auto_open = args.open or bool(settings.get("auto_open"))
    if ask_options:
        if console.confirm("\n Use low-power mode (tiny speech model: faster, less accurate)?", default=False):
            settings["whisper_model"] = "tiny"
        auto_open = console.confirm(" Open the report when it is finished?", default=auto_open)
    options = JobOptions(
        source=source,
        provider_id=provider_id,
        whisper_model=settings["whisper_model"],
        language=settings.get("language") or "",
        auto_open=auto_open,
        analysis_blocker=problem if (provider_id != "none" and keystore is None) else "",
    )
    return run_job(options, settings, keystore).exit_code


def start_gui(args):
    """Start the web interface and block until it is stopped."""
    from . import webui

    if args.stop:
        return webui.stop_running(standby=args.standby)
    if args.background:
        return webui.start_background(args.host, args.port, open_browser=not args.no_browser)
    keystore, problem = open_keystore(sys.stdin.isatty())
    if problem:
        console.error(problem)
    return webui.serve(args.host, args.port, keystore, open_browser=not args.no_browser)


def interactive_menu(args, settings):
    """Show the main menu until the user picks an action that ends the program."""
    console.banner(__version__)
    while True:
        console.plain("\n" + "=" * 42)
        console.plain("  %s  -  v%s" % (APP_NAME, __version__))
        console.plain("=" * 42)
        console.plain(" 1. Check a video (URL or local file)")
        console.plain(" 2. Open the web interface")
        console.plain(" 3. API keys")
        console.plain(" 4. Settings")
        console.plain(" 5. Health check (doctor)")
        console.plain(" 6. Delete saved reports")
        console.plain(" 7. Clear Whisper cache")
        console.plain(" 8. Factory reset")
        console.plain(" 0. Exit")
        choice = console.ask("\n Select an option: ", "0")
        if choice == "1":
            source = ""
            while not source:
                source = console.ask("\n Video URL or file path:\n   > ", "")
                if not source and not sys.stdin.isatty():
                    return EXIT_ERROR
            return process_source(source, args, settings, ask_options=True)
        if choice == "2":
            return start_gui(args)
        if choice == "3":
            manage_keys(open_keystore_for_editing())
        elif choice == "4":
            edit_settings()
            settings.update(apply_overrides(settings_mod.load(), args))
        elif choice == "5":
            from . import deps

            deps.doctor()
        elif choice == "6":
            purge_reports(args.yes)
        elif choice == "7":
            from . import deps

            deps.clear_cache(args.yes)
        elif choice == "8":
            return reset_environment(args.yes)
        elif choice == "0":
            return EXIT_OK
        else:
            console.error("That is not one of the options.")


def dispatch(args):
    """Run the action the arguments ask for and return an exit code."""
    if args.import_check:
        from . import deps

        problems = deps.import_check()
        for problem in problems:
            print("IMPORT-FAIL " + problem)
        return EXIT_DEPENDENCY if problems else EXIT_OK
    if args.set:
        code = apply_set_arguments(args.set)
        other_action = any((args.source, args.gui, args.show_settings, args.doctor, args.repair, args.update, args.clear_cache,
                            args.install, args.reset, args.purge, args.keys, args.list_providers))
        if code != EXIT_OK or not other_action:
            return code
    if args.uninstall:
        from . import uninstall

        return uninstall.run(assume_yes=args.yes, dry_run=args.dry_run)
    if args.clear_log:
        return clear_logs()
    if args.add_provider or args.remove_provider:
        return edit_custom_provider(args)
    if args.add_search:
        return save_search_url(args.add_search)
    settings = apply_overrides(settings_mod.load(), args)
    if args.list_providers:
        return list_providers()
    if args.show_settings:
        return show_settings(settings)
    if args.doctor or args.repair or args.update or args.clear_cache:
        from . import deps

        if args.doctor:
            return deps.doctor()
        if args.repair:
            return deps.repair(args.yes)
        if args.update:
            return deps.update(args.yes)
        return deps.clear_cache(args.yes)
    if args.install:
        from . import integrate

        return integrate.install(force=args.force)
    if args.reset:
        return reset_environment(args.yes)
    if args.purge:
        return purge_reports(args.yes)
    if args.keys:
        return manage_keys(open_keystore_for_editing())
    if args.gui:
        return start_gui(args)
    if args.source:
        return process_source(args.source, args, settings)
    return interactive_menu(args, settings)


def main(argv=None):
    """Program entry point: parse, dispatch, and translate failures to exit codes."""
    args = build_parser().parse_args(argv)
    if args.no_color:
        console.set_color(False)
    start_logging(args.debug)
    if not check_python():
        return EXIT_ERROR
    try:
        return dispatch(args)
    except KeyboardInterrupt:
        console.plain("")
        console.status("ABORT", "Cancelled.")
        return EXIT_INTERRUPTED
    except Exception as exc:
        console.debug_exception("main")
        console.error("Unexpected error: %s: %s" % (exc.__class__.__name__, exc))
        console.info("Details were written to %s (or re-run with --debug)." % env.log_file())
        return EXIT_ERROR
