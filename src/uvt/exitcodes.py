# ==============================================================================
#  Script Name      : exitcodes.py
#  Author           : Rocky Cooper (id10tmau5)
#  Version          : 2.1.0
#  Description      : The process exit codes, defined once so the pipeline, the
#                     maintenance commands and the documentation agree.
#  Requirements     : Python 3.10+
#  Associated Files : pipeline.py, deps.py, cli.py, README.md (Exit codes)
# ==============================================================================
"""Exit codes shared by every command."""

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_PARTIAL = 2
EXIT_SOURCE = 3
EXIT_TRANSCRIBE = 4
EXIT_DEPENDENCY = 5
EXIT_INTERRUPTED = 130

EXIT_MEANINGS = {
    EXIT_OK: "complete report",
    EXIT_ERROR: "usage or unexpected error",
    EXIT_PARTIAL: "transcript saved, AI analysis failed or was incomplete",
    EXIT_SOURCE: "the video or file could not be read",
    EXIT_TRANSCRIBE: "transcription failed",
    EXIT_DEPENDENCY: "a required dependency is missing",
    EXIT_INTERRUPTED: "cancelled by the user",
}
