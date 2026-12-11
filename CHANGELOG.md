<!--
  ==============================================================================
   Script Name      : CHANGELOG.md
   Author           : Rocky Cooper (id10tmau5)
   Version          : 2.1.1
   Description      : Release history in Keep a Changelog format, newest first.
   Requirements     : none (documentation)
   Associated Files : README.md, src/uvt/__init__.py (version constant)
  ==============================================================================
-->
# Changelog

All notable changes to UVT Fact Checker are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and versions follow semantic versioning.

## [2.1.1] - 2026-12-11

### Changed
- **Generic examples for public use:** the README's everyday-use example now points at a public sample video
  instead of a personal Facebook share link, and the tests use a made-up share link and a neutral name in their
  report notes.
- **Author check:** the header test no longer lists a name to ban. It now checks that every `Author :` line carries
  the standard attribution, which catches any older author string without spelling one out.
- **`scripts/uvt_env_probe.sh`:** the shebang is now `#!/usr/bin/env bash` instead of a Termux-only path.
- **Security floors:** `requirements.txt` sets minimum versions for `certifi`, `idna`, `tqdm` and `torch`,
  which openai-whisper and yt-dlp pull in, so the OSV-Scanner check no longer resolves them to versions with
  known, fixed advisories. The `torch>=2.13.0` floor also upgrades an older PyTorch on Colab.

### Fixed
- **CI:** the test jobs now install ffmpeg (apt on Linux, Chocolatey on Windows). Four media and dependency
  tests had failed on every run because the runners no longer ship it.
- **Tests on Python 3.10-3.12:** the help-text test accepts both argparse layouts (`-P, --provider NAME` on
  3.13+, `-P NAME, --provider NAME` before).
- **Tests on Windows:** the `file://` source test builds its link with `Path.as_uri()` (a Windows path glued
  after `file://` is not a valid link), and the launcher test runs `uvt.cmd`, which is what the installer
  creates on Windows.
- **Tests on Windows (the rest):** the bash-script tests (installer, Quick Check widget, Termux hooks) run
  under Git for Windows' bash instead of `System32\bash.exe`, the WSL launcher that fails with no Linux
  distribution installed, and write their helper scripts with LF line endings. Permission-bit checks
  (`0o600`/`0o700`) run only on Linux and Android, since Windows has no such bits. The unrelated-launcher
  test uses `uvt.cmd` and the broken-ffmpeg test uses `.cmd` stand-ins on Windows.
- **CI:** Windows test jobs now block like the Linux ones (they were allowed to fail while unconfirmed).

## [2.1.0] - 2026-12-01

### Changed
- **Python 3.10 is now the minimum** (was 3.9, which reached end of life in October 2025 and is no longer
  available on GitHub's current Ubuntu runners). The installers (`install.sh`, `install.ps1`), the runtime
  check, `scripts/build_portable.ps1`, `scripts/Test-Windows.ps1` and every file header say 3.10+.
- **Code scanning:** CodeQL now runs through GitHub's default setup (extended query suite) instead of
  `.github/workflows/codeql.yml`, which is removed; the two cannot run side by side. The README's CodeQL
  badge, which pointed at the removed workflow, is gone with it.

### Fixed
- **CI:** the test jobs never installed `cryptography`, so every test run since 2.0.0 failed with
  `ModuleNotFoundError`. CI now installs it at the floor pinned in `requirements.txt` (Whisper, torch and
  yt-dlp are faked by `tests/helpers.py`, so the multi-gigabyte installs are skipped). The "oldest supported"
  test job moved from Python 3.9 to 3.10.

## [2.0.0] - 2026-11-16

A ground-up rebuild as a modular package. The Termux multiprocessing and Numba workarounds and the Gemini
retry/fallback behaviour were carried over unchanged in behaviour from v1.15.7.

### Added
- **Licence:** Apache-2.0 (`LICENSE`, `NOTICE`), with `THIRD-PARTY-NOTICES.md` covering bundled software and how to
  credit UVT.
- **Run without installing:** Docker image and `compose.yaml`, GitHub Codespaces (`.devcontainer`), a Google Colab
  notebook and a portable Windows ZIP (`scripts/build_portable.ps1`). `UVT_HOME` keeps everything in one folder;
  `UVT_ALLOWED_HOSTS` lets the web interface answer on a forwarded host name.
- **Custom providers and engines:** `--add-provider` (presets: OpenRouter, Groq, Mistral, Together, LM Studio,
  Ollama, or any OpenAI-compatible URL), `--remove-provider`, `--list-providers`, per-run `--model`, `--base-url` and
  `--search-url`, `--add-search` for a SearXNG instance; the same in the web interface (Settings -> Custom AI providers).
- **Get a key links** for every provider and research service, in the Keys tab and the key manager.
- **Uninstall:** `uvt --uninstall` (`--dry-run` to preview), `install.sh --uninstall`, `install.ps1 -Uninstall`.
- **Brand:** logo, favicons, widget icons, banners and social preview (`assets/brand/`, `scripts/build_brand.py`),
  a colour palette that passes WCAG AA, and a colour terminal banner that fits any width (`NO_COLOR`,
  `--no-color`, `UVT_NO_BANNER`).
- `uvt --clear-log`. Reports end with a note that AI can be wrong and the transcript is machine-made.
- **Accessibility:** skip link, keyboard-operable tabs with ARIA roles, visible focus rings, live regions for
  messages, labelled inputs and reduced-motion support.
- `PRIVACY.md`, `SECURITY.md`, `CONTRIBUTING.md`, issue forms and a pull-request template; CI on Linux and Windows,
  CodeQL and OSV-Scanner; a release workflow that publishes `uvt.pyz`, the portable ZIP and the Docker image.
- Minimum versions for yt-dlp, Whisper and cryptography (`requirements.txt`).
- `scripts/Test-Windows.ps1`: unattended Windows acceptance test (questions first, then dry run, install, `uvt`
  command, background web interface, one real check and a second install; PASS/FAIL summary on the Desktop). Reopens
  itself as a normal user when started elevated; asks for the repository folder, clone URL (SSH by default) and
  install folder.
- `scripts/Test-Windows.ps1` defaults to the `main` branch and to the clone it runs from (and that clone's
  origin, so forks test themselves); otherwise `source\repos` or the profile folder.
- README: a **Quick start** (install, get a key, first check) at the top and a **Get an API key** table linking
  each provider's and research service's key page, with the key's name in UVT.
- `install.ps1` remembers a custom `UVT_INSTALL_DIR` as a user variable, so later installs and **Update UVT**
  reinstall to the same folder.
- **Research engine.** Claims are extracted from the whole transcript (chunked), de-duplicated and ranked; each
  important claim is researched on its own; verdicts use a nine-level vocabulary with a confidence level.
- **Live evidence sources:** provider web search (OpenAI, Anthropic, Gemini, Perplexity, xAI), SearXNG, Brave, Tavily
  and a keyless DuckDuckGo fallback. Google Fact Check is queried per claim and is optional.
- **Citations that cannot be invented:** source links come only from retrieval; results are ranked by source quality.
- **New report:** URL provenance (input, canonical, alternates), `Provider`, `Model`, `Attempted Models`,
  `Research Mode`, shareable debunk, claim-by-claim findings, rhetoric flags, numbered sources, timestamped transcript.
- **Provider parity:** model discovery, tier ranking, retries with backoff and `Retry-After`, model fallback and an
  audit trail for all seven providers.
- **Evidence quality (from device testing):** search results that do not match a claim are dropped before the model
  sees them; Wikipedia is searched by the names in a claim, identifies itself, reads pages one at a time and waits out
  one HTTP 429 before being skipped; published fact checks are looked up once for all claims, shared between the claims
  they cover, and their articles are read; "nothing found" verdicts are always Low confidence.
- **Repeatable claim lists:** after the first extraction a completeness check asks for claims that were left out, so
  a smaller fallback model no longer returns half the claims of the previous run.
- **Tighter matching:** a source must be on topic in a single passage, not across a whole page; a fact check is
  attached when it names everyone in the claim; the report quotes the statement each fact check actually reviewed.
- **Report detail:** `Research Mode` names the sources that actually contributed; claims that were found but not
  researched are listed; `Attempted Models` is grouped per model; the shareable source list shows cited sources first;
  transcript markers every 15 seconds; redirect markers are removed from the canonical URL.
- **Fifth device run:** the completeness check is shown the transcript sentences that no claim quotes; a source must
  share a topic word with the claim, not only names and years; provider web search is abandoned after two models report
  that it is outside the key's quota.
- **Sixth device run:** a fact check that matches a claim only by the names in it is kept only when its article
  addresses what the claim asserts; the completeness check treats leading questions ("who was a roommate of X?") as
  claims.
- **Seventh device run:** recent failures are remembered between runs (`health.json`): models that timed out or were
  overloaded are tried last for 2 hours, ones out of daily quota for 6 hours; a key without web-search quota skips
  provider search for 12 hours; a search backend that asked for a human check is skipped for 6 hours. `--clear-cache`
  forgets them. Summary bullets may no longer contradict a TRUE or MOSTLY TRUE verdict.
- **Eighth to tenth device runs:** claim timestamps come from Whisper's segment times instead of the model's guess;
  two claims that quote the same words and say mostly the same thing are merged; a verdict written in another script
  than the claim is asked for again; a fact check must name at least half of a claim's subjects in full; Wikipedia
  pages whose title names none of the subjects need two subject words; a skipped provider search is noted in the
  report; backend skip notices are printed once.
- **Eleventh device run:** an empty or wrapped AI summary is unwrapped or asked for again, and if it is still empty
  the summary sections are written from the claim verdicts (the report never shows "No summary was produced" while
  verdicts exist); a fact check on a claim about three or more subjects counts when its article names them all.
- **Twelfth device run:** when sentences naming people or organisations are still unquoted after the completeness
  check, it runs once more (shown as "Second look at part N"); several "[C2] ... [C3] ..." points in one bullet are split.
- **Thirteenth device run:** UVT's own [m:ss] markers are removed from quotes in the report.
- **Local web interface** (`uvt --gui`), redesigned: run dashboard with phase lights, live timers and countdowns,
  counts, verdict bar, engines and live claim verdicts (the console is a toggle); Cancel; report library with search,
  `#tags`, notes, pin, lock, multi-select zip (optionally a diagnostics bundle) and delete, Delete all, 30-day Trash
  with Undo/Restore, section and per-claim view/copy, Re-run; separate Keys tab with key tests; System tab with
  Update UVT (check, commit list, install, automatic restart, last checked/updated), clearable model/search holds,
  health check and diagnostics; light/dark theme and browser notifications.
- **Web sessions:** the session link survives restarts and is remembered by the browser, so a closed tab reopens at
  the bare address; starting `uvt --gui` (or the widget) while it is already running just reopens the page; a
  reconnect screen accepts a pasted link. `uvt --gui --background` runs it detached (wake lock and an Android
  notification with Open/Stop buttons) and `uvt --gui --stop` stops it. The UVT_Web_UI widget is a background task in `~/.shortcuts/tasks/`,
  so no Termux session opens. System tab: Restart web interface, New session link,
  Copy link.
- Structured progress events (`progress.py`), report library (`library.py`) and updater (`updater.py`); the installers
  record the source checkout and replace `uvt.pyz` atomically.
- **Android:** share-sheet hook, clipboard-aware widget, second widget for the web interface, tappable notification
  with a Share button, failure notifications, reports copied to `Documents/UVT`.
- `-v/--version`, `-P/--provider`, `--no-ai`, `--whisper-model`, `--language`, `--research`, `--quality`,
  `--max-claims`, `--keys`, `--set`, `--show-settings`, `--install`, `--doctor`, `--update`, `--debug`, `-y/--yes`.
- Saved default provider, per-key management, optional passphrase protection, automatic import of v1 keys.
- Windows support, `install.sh`, `install.ps1`, single-file build (`uvt.pyz`), test suite with mock services.

### Changed

- Custom / Local now talks to any OpenAI-compatible endpoint and discovers its models (was hard-wired to `llama3`).
- `--repair` reinstalls dependencies only and no longer deletes saved keys; `-c` asks before deleting.
- Dependency checks before a job no longer import Whisper and PyTorch; `--doctor` does the deep check.
- Nothing is installed, copied or edited at start-up any more; integration happens only through `uvt --install`.
- Linux installs use a private virtual environment; `sudo` is never invoked.
- Whisper uses all CPU threads outside Termux; half precision follows GPU availability.
- Report filenames include the year and the video title.

### Fixed
- Windows: `uvt --gui --background` reported "did not start" although the server was running (a venv's `python.exe`
  is a launcher, so the server's pid never matched). Detached starts are now matched by a launch id.
- Windows: the background web interface opened a blank console window, and closing it stopped the server. Detached
  starts now use `CREATE_NO_WINDOW` (a hidden console shared with every child) instead of `DETACHED_PROCESS`.
- The web interface's Stop now leaves the Start button on every platform and for terminal-started servers too: the
  standby listener runs as its own detached process instead of replacing the server in place.
- Web interface: **Show console** with no check running opened the run card with a second console button and did
  not close it again; the card now opens as *Idle* with one button and closes again. The "not running" texts name the
  widget and notification only on Android (elsewhere `uvt --gui`). Shut down completely is always shown, and a
  stopping server no longer produces "Failed to fetch" messages.

- OpenAI model selection could pick an image model (reverse-alphabetical sort).
- Retired hard-coded model names for xAI and the Anthropic fallback.
- Anthropic answers were cut off at 1,024 tokens.
- Requests to providers other than Gemini had no timeout.
- A Google Fact Check 403 aborted the whole analysis; the key was effectively mandatory.
- Download and transcription failures exited with code 0 and sent no notification.
- Only the first 3,000 characters of a transcript were analysed.
- Running the script from another folder overwrote `~/universal_video_transcriber.py`.
- Every start wiped the shared temporary folder, breaking a job already running.
- Key-store errors and mistyped menu numbers were reported as "skipped by user".
- Hard-quota detection never matched Gemini's messages ("rate" matched inside "generate").
- 500/502/504 responses and timeouts were not retried.
- API keys were sent in URL query strings; the key file was briefly world-readable when created.
- Report metadata lines ran together when rendered; "## 4." appeared without sections 1-3.

### Fixed during pre-release review

- A report was marked complete (exit 0) when claims or the summary had failed; it is now `partial` (exit 2).
- Claims in non-Latin scripts were all merged into one by duplicate detection.
- Usage errors exited with 2 (the partial-success code); they now exit with 1.
- A reply cut off at the length limit was read as "no claims found"; it is retried once and then reported.
- One malformed verdict (`"sources": 1`) or one declined claim discarded every other verdict.
- Stopping the web interface during a job skipped cleanup and could leave the Android wake lock held.
- The page log froze after 2,000 lines; an unrelated `uvt` command could be overwritten by `--install`.
- `--repair` reported success on an OS-managed Python where it had done nothing.
- The advice for an unreadable key store could not be followed; `uvt --keys` now offers a fresh store.
- A provider outage was retried in full for every remaining claim; research now stops after two in a row.
- Claim timestamps are taken from real Whisper segments; source ranking follows the specified hierarchy.
- A package that is installed but broken is caught before the download (real import check, cached).

### Fixed during the first on-device test

- The Termux installer upgraded ffmpeg on its own, which left it unable to start on a device with other packages
  out of date. Working packages are now left alone; when something is missing the whole system is upgraded first.
- `uvt --doctor` and the pre-job check now run ffmpeg instead of only looking for it, so a broken one is reported.
- Install instructions keep the public-repository commands and add a section for a private repository.
- Waiting lines put the timer first (it was cut off on a phone-width screen), count down to the request timeout,
  and count down each retry delay.
- A Gemini outage held a job for 11 minutes: a timed-out request now moves to the next model instead of retrying,
  one request is capped at five minutes, and fallback tries another model tier before older siblings.
- Provider error lines show the provider's sentence once instead of repeating status codes around it.
- Gemini's free tier refused web-search requests with a quota error: UVT now recognises this, switches to its own
  retrieval once, and no longer drops those models for ordinary requests.
- DuckDuckGo blocked the device with a "human check" and was asked again for every claim: a failed backend is now
  skipped for the rest of the run, Wikipedia was added as an always-available keyless source, and a claim with no
  retrievable sources gets a clearly labelled verdict from model knowledge instead of "unverifiable".
- The in-place timer line is kept short so rotating a phone does not leave wrapped fragments behind.
- Default request timeout lowered from 120 to 90 seconds.
- Facebook titles ("63K views · 28K reactions | ... | page name") are cleaned for the report and the filename.
- Reloading the web page after Stop (from the notification or the page) showed the browser's "can't be reached"
  error. The page shell is now cached by a service worker, so a reload shows UVT's "not running" screen, and an open
  tab reconnects by itself as soon as the web interface starts again. Open connections are closed on stop.
- Starting the web interface again after Stop needed the widget. A background web interface now stops to a small
  standby listener: the page shows **Start UVT** and **Shut down completely**, and the notification changes to
  *stopped* with **Start** and **Shut down**. The running notification gained **Shut down**; after a full shut down a
  dismissable *off* notification keeps a **Start** button. New `uvt --gui --stop --standby`; `--stop` alone shuts down
  completely. System tab: **Shut down completely** and **Rebuild / Clear offline copy** (Clear also on the
  "not running" screen).

### Security

- The web page's Markdown renderer emits each token once (a crafted source URL could previously inject an event
  handler); scripts run only with a per-response nonce; model-written prose can no longer carry links.
- Page fetching refuses every non-public address, including carrier-grade NAT/tailnet ranges; API keys are not sent
  across redirects to another host; shared text is passed after `--` so it can never be read as an option.
- `--purge` removes only `UVT_*.md` reports and `--reset` only UVT's own config files.
- Web uploads cannot overwrite each other (same name in the same second) and are refused when the device lacks
  space; custom providers must use HTTPS unless they are local or on a private network; the uninstaller deletes a
  folder only when it looks like a UVT install.

### Removed

- The v1 sample reports (replaced by one neutral v2 sample) and the original v2 handoff specification.
- The `uvt` alias written to `~/.bashrc` (replaced by a launcher on the PATH).
- Automatic `sudo apt-get` during bootstrap.

## [1.15.7] - 2026-08-25

Last single-file release (git tag `v1.15.7`). Safe Gemini response parsing, finish-reason diagnostics, Flash-Lite
fallbacks, thinking disabled on Gemini 2.5 Flash.

## [1.15.6] - 2026-08-25

Gemini multi-model fallback and retries for HTTP 429/503.

## [1.15.5] - 2026-08-25

Real import checks for dependencies, capability-filtered Gemini model selection, partial-success reports.
