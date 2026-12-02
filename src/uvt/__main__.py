# ==============================================================================
#  Script Name      : __main__.py
#  Author           : Rocky Cooper (id10tmau5)
#  Version          : 2.1.0
#  Description      : Entry point for 'python -m uvt', for running this file
#                     directly, and for the single-file build (uvt.pyz).
#                     Applies the Termux patches before anything else loads
#                     and starts the web standby listener without the CLI.
#  Requirements     : Python 3.10+
#  Associated Files : cli.py, standby.py, termux_patches.py
# ==============================================================================
"""Entry point."""

import os
import sys

if __package__ in (None, ""):
    # Started as a plain script path: make the 'uvt' package importable.
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from uvt import env, termux_patches  # noqa: E402


def main():
    """Apply platform patches, then hand over to the CLI."""
    termux_patches.apply(env.IS_TERMUX)
    if sys.argv[1:2] == ["--web-standby"]:
        # The web interface's standby listener: skips the CLI so it stays small.
        from uvt import standby

        return standby.main(sys.argv[2:])
    from uvt.cli import main as cli_main

    return cli_main()


if __name__ == "__main__":
    sys.exit(main())
