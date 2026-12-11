#!/usr/bin/env bash
# ==============================================================================
#  Script Name      : install.sh
#  Author           : Rocky Cooper (id10tmau5)
#  Version          : 2.1.1
#  Description      : Installs UVT Fact Checker on Android/Termux or Linux.
#                     Termux: installs the native packages UVT relies on.
#                     Linux: creates a private virtual environment (the system
#                     Python is never modified and sudo is never used).
#                     Then copies the single-file app and runs 'uvt --install'
#                     to create the command, widget shortcuts and share hook.
#  Requirements     : bash, Python 3.10+; Termux (pkg) or Linux with python3-venv
#  Associated Files : dist/uvt.pyz (built on demand by scripts/build.py),
#                     ~/.local/share/uvt/ (install location), README.md
# ==============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
INSTALL_DIR="${UVT_INSTALL_DIR:-$HOME/.local/share/uvt}"
ASSUME_YES=0
DRY_RUN=0
SKIP_DEPS=0
FORCE_HOOKS=0
UNINSTALL=0
PLATFORM=""
PYTHON=""
TERMUX_PACKAGES=(python-cryptography ffmpeg termux-api which python-numpy python-torch rust binutils cmake ninja)

# Print a tagged status line.
say() { printf '[%s] %s\n' "$1" "$2"; }

# Print an error and stop with exit code 1.
die() { say "ERROR" "$1" >&2; exit 1; }

# Show usage.
usage() {
    cat <<EOF
Usage: ./install.sh [options]

  -y, --yes        Do not ask before installing packages.
  -n, --dry-run    Show what would be done; change nothing.
      --skip-deps  Install UVT itself but no dependencies (for re-installs).
      --force      Replace an existing Android share hook that UVT did not create.
      --uninstall  Remove UVT and everything it created (asks first; with --dry-run
                   only lists it). Saved reports are kept unless you say otherwise.
  -h, --help       Show this help.

Installs to: $INSTALL_DIR  (override with UVT_INSTALL_DIR)
After installing, run:  uvt --doctor
Exit codes: 0 success, 1 error, 2 cancelled by the user.
EOF
}

# Read command-line options into the global flags.
parse_args() {
    while [[ $# -gt 0 ]]; do
        case "$1" in
            -y|--yes) ASSUME_YES=1 ;;
            -n|--dry-run) DRY_RUN=1 ;;
            --skip-deps) SKIP_DEPS=1 ;;
            --force) FORCE_HOOKS=1 ;;
            --uninstall) UNINSTALL=1 ;;
            -h|--help) usage; exit 0 ;;
            *) usage >&2; die "Unknown option: $1" ;;
        esac
        shift
    done
}

# Run a command, or only print it in dry-run mode.
run() {
    if [[ "$DRY_RUN" -eq 1 ]]; then
        say "DRY-RUN" "$*"
    else
        "$@"
    fi
}

# Ask a yes/no question; --yes answers yes. Returns 0 for yes.
confirm() {
    local answer=""
    if [[ "$ASSUME_YES" -eq 1 || "$DRY_RUN" -eq 1 ]]; then
        return 0
    fi
    if ! read -r -p "$1 [Y/n]: " answer; then
        say "INFO" "No answer could be read (not a terminal). Re-run with --yes to install without asking."
        return 1
    fi
    [[ -z "$answer" || "$answer" =~ ^[Yy] ]]
}

# Decide whether this is Termux or a regular Linux system.
detect_platform() {
    if [[ "${PREFIX:-}" == *com.termux* ]]; then
        PLATFORM="termux"
    elif [[ "$(uname -s)" == "Linux" ]]; then
        PLATFORM="linux"
    else
        PLATFORM="other"
        say "WARNING" "$(uname -s) is not an officially supported platform; continuing with the Linux steps."
    fi
    say "INFO" "Platform: $PLATFORM"
}

# Find a Python interpreter that is new enough (3.10+).
find_python() {
    local candidate=""
    for candidate in python3 python; do
        if command -v "$candidate" >/dev/null 2>&1 &&
            "$candidate" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
            PYTHON="$(command -v "$candidate")"
            say "INFO" "Python: $PYTHON ($("$PYTHON" -c 'import platform; print(platform.python_version())'))"
            return 0
        fi
    done
    if [[ "$PLATFORM" == "termux" ]]; then
        die "Python 3.10+ was not found. Install it with:  pkg install python"
    fi
    die "Python 3.10+ was not found. Install it with your package manager, e.g.:  sudo apt-get install -y python3 python3-venv"
}

# Build dist/uvt.pyz from the sources. In a source checkout it is always rebuilt,
# so a 'git pull' followed by a re-install can never install a stale build.
ensure_archive() {
    if [[ -f "$SCRIPT_DIR/scripts/build.py" && -d "$SCRIPT_DIR/src/uvt" ]]; then
        say "INFO" "Building the single-file app..."
        run "$PYTHON" "$SCRIPT_DIR/scripts/build.py" build
    elif [[ ! -f "$SCRIPT_DIR/dist/uvt.pyz" ]]; then
        die "dist/uvt.pyz is missing and scripts/build.py is not available to build it."
    fi
}

# Print the names of the given Termux packages that are not installed, one per line.
termux_missing_packages() {
    local name=""
    for name in "$@"; do
        dpkg -s "$name" >/dev/null 2>&1 || printf '%s\n' "$name"
    done
}

# Termux: native packages first (NumPy/PyTorch come from pkg, never from pip),
# then the pure-Python pieces. Numba is deliberately not installed.
install_termux_deps() {
    local missing=()
    local name=""
    while IFS= read -r name; do
        [[ -n "$name" ]] && missing+=("$name")
    done < <(termux_missing_packages "${TERMUX_PACKAGES[@]}")

    if [[ ${#missing[@]} -eq 0 ]]; then
        # Packages that already work are left exactly as they are.
        say "INFO" "All required Termux packages are already installed; leaving them untouched."
    else
        say "INFO" "Missing Termux packages: ${missing[*]}"
        say "INFO" "Termux is a rolling release: installing one new package against old libraries breaks programs"
        say "INFO" "(for example ffmpeg), so ALL installed packages are upgraded first with 'pkg upgrade'."
        confirm "Upgrade all Termux packages and install the missing ones now?" || { say "INFO" "Cancelled."; exit 2; }
        run pkg upgrade -y
        if [[ " ${missing[*]} " == *" python-numpy "* || " ${missing[*]} " == *" python-torch "* ]]; then
            run pkg install -y tur-repo
        fi
        run pkg install -y "${missing[@]}"
    fi
    say "INFO" "Python packages: yt-dlp (upgraded), more-itertools, tiktoken, tqdm, regex, openai-whisper"
    run "$PYTHON" -m pip install setuptools-rust
    run "$PYTHON" -m pip install --upgrade "yt-dlp>=2025.10.22"
    run "$PYTHON" -m pip install more-itertools tiktoken tqdm regex
    run "$PYTHON" -m pip install --no-deps "openai-whisper>=20240930"
}

# Return 0 when the virtual environment exists and its pip works.
venv_is_healthy() {
    [[ -x "$1/bin/python" ]] && "$1/bin/python" -m pip --version >/dev/null 2>&1
}

# Linux: a private virtual environment, so the system Python stays untouched.
install_linux_deps() {
    local venv="$INSTALL_DIR/venv"
    say "INFO" "A private Python environment will be created at $venv"
    say "INFO" "Packages: yt-dlp, openai-whisper (pulls in PyTorch, a download of 1-3 GB), cryptography"
    confirm "Create the environment and install these packages now?" || { say "INFO" "Cancelled."; exit 2; }
    if ! venv_is_healthy "$venv"; then
        # A half-created environment (python but no pip) would fail on every re-run; start clean.
        if [[ -d "$venv" && "$venv" == "$INSTALL_DIR/venv" ]]; then
            run rm -rf "$venv"
        fi
        if ! run "$PYTHON" -m venv "$venv"; then
            [[ "$DRY_RUN" -eq 1 ]] || rm -rf "$venv"
            die "Could not create a virtual environment. On Debian/Ubuntu run:  sudo apt-get install -y python3-venv"
        fi
    fi
    run "$venv/bin/python" -m pip install --upgrade pip
    run "$venv/bin/python" -m pip install --upgrade "yt-dlp>=2025.10.22" "openai-whisper>=20240930" "cryptography>=42.0"
}

# Install dependencies for the detected platform and choose the runtime Python.
install_deps() {
    if [[ "$SKIP_DEPS" -eq 1 ]]; then
        say "INFO" "Skipping dependency installation (--skip-deps)."
    elif [[ "$PLATFORM" == "termux" ]]; then
        install_termux_deps
    else
        install_linux_deps
    fi
    if [[ "$PLATFORM" != "termux" && -x "$INSTALL_DIR/venv/bin/python" ]]; then
        PYTHON="$INSTALL_DIR/venv/bin/python"
    fi
}

# Copy the app into place.
install_app() {
    run mkdir -p "$INSTALL_DIR"
    # Copy then rename: a running copy of UVT (the web interface) keeps reading its old file safely.
    run cp "$SCRIPT_DIR/dist/uvt.pyz" "$INSTALL_DIR/uvt.pyz.new"
    run mv -f "$INSTALL_DIR/uvt.pyz.new" "$INSTALL_DIR/uvt.pyz"
    if [[ "$DRY_RUN" -eq 0 ]]; then
        say "OK" "App installed: $INSTALL_DIR/uvt.pyz"
    fi
}

# Create the 'uvt' command, the compatibility launcher and (on Android) the shortcuts.
install_hooks() {
    if [[ "$FORCE_HOOKS" -eq 1 ]]; then
        UVT_SOURCE_DIR="$SCRIPT_DIR" run "$PYTHON" "$INSTALL_DIR/uvt.pyz" --install --force
    else
        UVT_SOURCE_DIR="$SCRIPT_DIR" run "$PYTHON" "$INSTALL_DIR/uvt.pyz" --install
    fi
}

# Warn about anything the user still has to do by hand.
report_result() {
    if ! command -v ffmpeg >/dev/null 2>&1; then
        say "WARNING" "ffmpeg is not installed. Install it with your package manager, e.g.:  sudo apt-get install -y ffmpeg"
    elif [[ "$DRY_RUN" -eq 0 ]] && ! ffmpeg -version >/dev/null 2>&1; then
        if [[ "$PLATFORM" == "termux" ]]; then
            say "WARNING" "ffmpeg is installed but cannot start (its libraries are out of step). Fix it with:  pkg upgrade -y"
        else
            say "WARNING" "ffmpeg is installed but cannot start. Reinstall it with your package manager."
        fi
    fi
    if [[ "$DRY_RUN" -eq 1 ]]; then
        say "OK" "Dry run finished. Nothing was changed."
    else
        say "OK" "Finished. Check the installation with:  uvt --doctor"
    fi
}

# Remove UVT: the installed app does the work ('uvt --uninstall'), so the
# installer and the app always agree on what UVT created.
uninstall_uvt() {
    local app="$INSTALL_DIR/uvt.pyz" runtime="$PYTHON"
    [[ -x "$INSTALL_DIR/venv/bin/python" ]] && runtime="$INSTALL_DIR/venv/bin/python"
    if [[ ! -f "$app" ]]; then
        say "INFO" "No installed app at $app; nothing to uninstall there."
        say "INFO" "If UVT lives elsewhere, run:  UVT_INSTALL_DIR=/that/folder ./install.sh --uninstall"
        return 0
    fi
    local flags=(--uninstall)
    [[ "$ASSUME_YES" -eq 1 ]] && flags+=(--yes)
    [[ "$DRY_RUN" -eq 1 ]] && flags+=(--dry-run)
    "$runtime" "$app" "${flags[@]}"
}

main() {
    parse_args "$@"
    detect_platform
    find_python
    if [[ "$UNINSTALL" -eq 1 ]]; then
        uninstall_uvt
        return
    fi
    ensure_archive
    install_deps
    install_app
    install_hooks
    report_result
}

main "$@"
