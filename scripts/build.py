#!/usr/bin/env python3
# ==============================================================================
#  Script Name      : build.py
#  Author           : Rocky Cooper (id10tmau5)
#  Version          : 2.1.0
#  Description      : Developer tool. 'build' packs src/uvt into the single
#                     file dist/uvt.pyz; 'check' verifies that every file
#                     header carries the version in src/uvt/__init__.py;
#                     'set-version X.Y.Z' rewrites that constant and every
#                     header in one step.
#  Requirements     : Python 3.10+ (standard library only)
#  Associated Files : src/uvt/ (input), dist/uvt.pyz (output, git-ignored)
# ==============================================================================
"""Build, version-check and version-bump helper for UVT Fact Checker."""

import argparse
import os
import re
import shutil
import sys
import tempfile
import zipapp

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src")
INIT = os.path.join(SRC, "uvt", "__init__.py")
HEADER_DIRS = ("", "src/uvt", "src/uvt/providers", "tests", "scripts", "docs",
               ".github", ".github/workflows", ".github/ISSUE_TEMPLATE")
HEADER_SUFFIXES = (".py", ".sh", ".ps1", ".md", ".html", ".yml", ".yaml")
# Files without one of those suffixes that still carry the header.
HEADER_EXTRA = ("Dockerfile", "requirements.txt", ".devcontainer/devcontainer.json")
_VERSION_RE = re.compile(r'^__version__ = "(\d+\.\d+\.\d+)"', re.M)
_HEADER_RE = re.compile(r"(Version\s+: )(\d+\.\d+\.\d+)")
ARCHIVE_MAIN = "import sys\n\nfrom uvt.__main__ import main\n\nsys.exit(main())\n"


def read_version():
    """Return the version declared in src/uvt/__init__.py."""
    with open(INIT, "r", encoding="utf-8") as handle:
        match = _VERSION_RE.search(handle.read())
    if not match:
        raise SystemExit("Could not find __version__ in %s" % INIT)
    return match.group(1)


def header_files():
    """Return every project file that carries the standard header."""
    found = []
    for folder in HEADER_DIRS:
        base = os.path.join(ROOT, folder)
        if not os.path.isdir(base):
            continue
        for name in sorted(os.listdir(base)):
            path = os.path.join(base, name)
            if os.path.isfile(path) and name.endswith(HEADER_SUFFIXES):
                found.append(path)
    found.extend(os.path.join(ROOT, rel) for rel in HEADER_EXTRA if os.path.isfile(os.path.join(ROOT, rel)))
    return found


def check_versions():
    """Return a list of files whose header version differs from the package version."""
    version = read_version()
    wrong = []
    for path in header_files():
        with open(path, "r", encoding="utf-8-sig") as handle:
            match = _HEADER_RE.search(handle.read(3000))
        if not match or match.group(2) != version:
            wrong.append(os.path.relpath(path, ROOT))
    return wrong


def set_version(new_version):
    """Write new_version to the package constant and to every file header."""
    if not re.fullmatch(r"\d+\.\d+\.\d+", new_version):
        raise SystemExit("Version must look like 2.1.0")
    with open(INIT, "r", encoding="utf-8") as handle:
        text = handle.read()
    with open(INIT, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(_VERSION_RE.sub('__version__ = "%s"' % new_version, text, count=1))
    for path in header_files():
        with open(path, "rb") as handle:
            raw = handle.read()
        bom = raw.startswith(b"\xef\xbb\xbf")
        text = raw.decode("utf-8-sig")
        updated = _HEADER_RE.sub(lambda m: m.group(1) + new_version, text, count=1)
        with open(path, "wb") as handle:
            handle.write((b"\xef\xbb\xbf" if bom else b"") + updated.encode("utf-8"))
    return len(header_files())


def build(output):
    """Create the single-file application archive and return its path."""
    stage = tempfile.mkdtemp(prefix="uvt_build_")
    try:
        shutil.copytree(os.path.join(SRC, "uvt"), os.path.join(stage, "uvt"),
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        with open(os.path.join(stage, "__main__.py"), "w", encoding="utf-8") as handle:
            handle.write(ARCHIVE_MAIN)
        os.makedirs(os.path.dirname(output), exist_ok=True)
        zipapp.create_archive(stage, output, interpreter="/usr/bin/env python3", compressed=True)
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    return output


def parse_args(argv):
    """Parse the command line."""
    parser = argparse.ArgumentParser(description="Build and version helper for UVT Fact Checker.")
    sub = parser.add_subparsers(dest="command")
    build_cmd = sub.add_parser("build", help="Create dist/uvt.pyz")
    build_cmd.add_argument("--output", default=os.path.join(ROOT, "dist", "uvt.pyz"))
    sub.add_parser("check", help="Verify header versions match the package version")
    bump = sub.add_parser("set-version", help="Change the version everywhere")
    bump.add_argument("version")
    return parser.parse_args(argv)


def main(argv=None):
    """Run the requested developer command and return an exit code."""
    args = parse_args(argv)
    if args.command == "check":
        wrong = check_versions()
        for path in wrong:
            print("version mismatch or missing header: %s" % path)
        print("version %s: %d file(s) checked, %d problem(s)" % (read_version(), len(header_files()), len(wrong)))
        return 1 if wrong else 0
    if args.command == "set-version":
        print("updated %d header(s) to %s" % (set_version(args.version), args.version))
        return 0
    wrong = check_versions()
    if wrong:
        print("refusing to build: header versions differ in %s" % ", ".join(wrong))
        return 1
    path = build(getattr(args, "output", os.path.join(ROOT, "dist", "uvt.pyz")))
    print("built %s (%d bytes, version %s)" % (path, os.path.getsize(path), read_version()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
