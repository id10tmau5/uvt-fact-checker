# ==============================================================================
#  Script Name      : __main__.py
#  Author           : Rocky Cooper (id10tmau5)
#  Version          : 2.0.0
#  Description      : Entry point for 'python -m uvt', for running this file
#                     directly, and for the single-file build (uvt.pyz).
#                     Applies the Termux patches before anything else loads.
#  Requirements     : Python 3.9+
#  Associated Files : cli.py, termux_patches.py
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
    from uvt.cli import main as cli_main

    return cli_main()


if __name__ == "__main__":
    sys.exit(main())
