<!--
  ==============================================================================
   Script Name      : CONTRIBUTING.md
   Author           : Rocky Cooper (id10tmau5)
   Version          : 2.1.1
   Description      : How to report problems, set up a development copy, run
                      the tests and send a change.
   Requirements     : none (documentation)
   Associated Files : README.md, docs/architecture.md, scripts/build.py,
                      .github/PULL_REQUEST_TEMPLATE.md, .github/ISSUE_TEMPLATE/
  ==============================================================================
-->
# Contributing

Thanks for helping. Bug reports, fixes, new providers and documentation are all
welcome.

## Reporting a problem

Open an issue with the **Bug report** form. The most useful attachment is the
diagnostics bundle (web interface -> **System** -> **Download diagnostics bundle**): API keys
are already removed, but read it before posting. Security problems go through
[SECURITY.md](SECURITY.md), not an issue.

## Development setup

UVT is plain Python 3.10+ with only the standard library at its core, so you can
work on it without installing Whisper or PyTorch:

```bash
git clone https://github.com/id10tmau5/uvt-fact-checker.git
cd uvt-fact-checker
python3 -W ignore -m unittest discover -s tests -b     # about 250 tests, no network
python3 scripts/build.py check                        # file headers and versions agree
python3 scripts/build.py build                        # writes dist/uvt.pyz
python3 dist/uvt.pyz --help
```

Browser tests are optional and need Playwright
(`pip install playwright && python -m playwright install chromium`); they are
skipped when it is missing. `docs/architecture.md` maps every module.

## Conventions

- Every source and documentation file starts with the standard header
  (`Script Name`, `Author`, `Version`, `Description`, `Requirements`,
  `Associated Files`). Keep the author line and add yours for your changes.
- The version lives in `src/uvt/__init__.py`; `python3 scripts/build.py set-version X.Y.Z`
  updates every header.
- Each function gets a docstring or comment saying what it does and why.
- No new runtime dependencies without discussion: the standard library first.
- Never log, print or store an API key; keys come from the key store or
  `UVT_KEY_<NAME>` only.
- Web interface changes must keep working with the strict Content Security
  Policy (no inline handlers; inline scripts carry the nonce) and must pass the
  colour-contrast tests in `tests/test_brand.py`.
- Add or update tests with each change, and an entry under "Unreleased" in
  `CHANGELOG.md`.

## Sending a change

1. Fork, then branch from `main`.
2. Make the change with tests; run the commands above.
3. Open a pull request and fill in the template. CI runs the tests on Linux and
   Windows, checks the shell and PowerShell scripts, and builds the Docker image.

By contributing you agree your work is licensed under the
[Apache License 2.0](LICENSE).
