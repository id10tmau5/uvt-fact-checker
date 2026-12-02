#!/data/data/com.termux/files/usr/bin/bash
# ==============================================================================
#  Script Name      : uvt_env_probe.sh
#  Author           : Rocky Cooper (id10tmau5)
#  Version          : 2.1.0
#  Description      : Read-only Termux/Python environment probe for diagnosing
#                     dependency problems. Makes no package or configuration
#                     changes. 'uvt --doctor' covers the same ground from inside
#                     UVT; this script still works when UVT itself cannot start.
#  Requirements     : Termux, bash, python
#  Associated Files : none (prints to the terminal only)
# ==============================================================================

set +e

section() {
  printf '\n=== %s ===\n' "$1"
}

section "SYSTEM"
printf 'Date: '; date
printf 'PREFIX: %s\n' "${PREFIX:-<unset>}"
printf 'HOME: %s\n' "$HOME"
printf 'PATH: %s\n' "$PATH"
printf 'Shell: %s\n' "${SHELL:-<unset>}"
command -v termux-info >/dev/null 2>&1 && termux-info

section "PYTHON / PIP"
command -v python || true
python --version 2>&1 || true
python -m pip --version 2>&1 || true

section "IMPORTANT EXECUTABLES"
for cmd in ffmpeg ffprobe yt-dlp node npm; do
  printf '%-10s : ' "$cmd"
  if command -v "$cmd" >/dev/null 2>&1; then
    command -v "$cmd"
    case "$cmd" in
      ffmpeg|ffprobe) "$cmd" -version 2>&1 | head -n 1 ;;
      yt-dlp) "$cmd" --version 2>&1 | head -n 1 ;;
      node) "$cmd" --version 2>&1 | head -n 1 ;;
      npm) "$cmd" --version 2>&1 | head -n 1 ;;
    esac
  else
    echo "NOT FOUND"
  fi
done

section "PYTHON PACKAGE IMPORT TESTS"
python - <<'PY'
import importlib
import importlib.metadata as md
import sys

checks = [
    ("whisper", "openai-whisper"),
    ("torch", "torch"),
    ("numpy", "numpy"),
    ("more_itertools", "more-itertools"),
    ("numba", "numba"),
    ("tiktoken", "tiktoken"),
    ("tqdm", "tqdm"),
    ("yt_dlp", "yt-dlp"),
    ("cryptography", "cryptography"),
]

# numba is expected to FAIL on Termux: UVT replaces it with a built-in shim.

print(f"Python executable: {sys.executable}")
print(f"Python version: {sys.version.splitlines()[0]}")

for module_name, dist_name in checks:
    try:
        version = md.version(dist_name)
    except Exception as exc:
        version = f"metadata unavailable ({exc.__class__.__name__})"

    try:
        module = importlib.import_module(module_name)
        location = getattr(module, "__file__", "<built-in/unknown>")
        print(f"OK   {module_name:<16} dist={dist_name:<18} version={version} file={location}")
    except Exception as exc:
        print(f"FAIL {module_name:<16} dist={dist_name:<18} version={version} error={exc.__class__.__name__}: {exc}")
PY

section "OPENAI-WHISPER DECLARED REQUIREMENTS"
python - <<'PY'
import importlib.metadata as md
try:
    reqs = md.requires("openai-whisper") or []
    for req in reqs:
        print(req)
except Exception as exc:
    print(f"Could not read openai-whisper metadata: {exc}")
PY

section "PIP CONSISTENCY CHECK"
python -m pip check 2>&1 || true

section "TERMUX PYTHON PACKAGES"
pkg list-installed 2>/dev/null | grep -E '^(python|python-(numpy|torch|cryptography|pip))/|^(ffmpeg)/' || true

section "PYTHON LIBRARY DIRECTORIES"
if [ -n "${PREFIX:-}" ] && [ -d "$PREFIX/lib" ]; then
  find "$PREFIX/lib" -maxdepth 1 -type d -name 'python3.*' -print | sort
fi

section "DONE"
echo "This probe is read-only; it did not install, remove, or modify anything."
