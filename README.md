<!--
  ==============================================================================
   Script Name      : README.md
   Author           : Rocky Cooper (id10tmau5)
   Version          : 2.0.0
   Description      : What UVT Fact Checker is, how to install it on each
                      platform, every command and setting, exit codes,
                      troubleshooting and the project layout.
   Requirements     : none (documentation)
   Associated Files : CHANGELOG.md, docs/architecture.md, install.sh, install.ps1
  ==============================================================================
-->
# UVT Fact Checker

UVT (Universal Video Transcriber) takes a video link or a local file, transcribes the audio **on your own device** with
Whisper, pulls out the factual claims, researches each one against live sources, and writes a Markdown report with
verdicts, clickable citations, a short shareable debunk and the full transcript.

It is built for Android/Termux first (one tap from the home screen or the share sheet) and also runs on Linux and
Windows. There is a command line, an interactive menu and a local web interface.

## Quick start

Three steps. The first install takes a while: it downloads the speech model's dependencies (PyTorch, 1–3 GB).

**1. Install** (details for each platform under [Install](#install))

Android — install [Termux](https://f-droid.org/packages/com.termux/),
[Termux:API](https://f-droid.org/packages/com.termux.api/) and
[Termux:Widget](https://f-droid.org/packages/com.termux.widget/) from F-Droid, then in Termux:

```bash
pkg install git python && git clone https://github.com/id10tmau5/uvt-fact-checker.git ~/uvt-fact-checker && bash ~/uvt-fact-checker/install.sh
```

Linux (needs git, Python 3.9+ and ffmpeg):

```bash
git clone https://github.com/id10tmau5/uvt-fact-checker.git ~/uvt-fact-checker && bash ~/uvt-fact-checker/install.sh
```

Windows, in PowerShell (needs git, Python 3.9+ and ffmpeg: `winget install --id Git.Git -e`,
`winget install --id Python.Python.3.13 -e`, `winget install --id Gyan.FFmpeg -e`):

```powershell
git clone https://github.com/id10tmau5/uvt-fact-checker.git "$env:USERPROFILE\uvt-fact-checker"; powershell -ExecutionPolicy Bypass -File "$env:USERPROFILE\uvt-fact-checker\install.ps1"
```

**2. Get an API key** for one AI provider from the [table below](#get-an-api-key). Google Gemini has a free tier, so
it is the quickest way to try UVT. No key at all? UVT still transcribes (`--no-ai`), or point it at a local model
(Ollama, LM Studio) with the *Custom / Local* provider.

**3. Open a new terminal and run your first check:**

```bash
uvt --gui                                        # web interface: paste the key in the Keys tab, then a link in Check
uvt "https://www.youtube.com/watch?v=jNQXAC9IVRw"  # or straight from the command line; it asks for the provider and key
```

On Android, add the **UVT_Quick_Check** widget to your home screen, or share a video link to Termux from any app.

## Get an API key

UVT needs one key, for the AI provider you choose. The research services are optional extras that improve the
evidence. Add keys with `uvt --keys`, in the web interface's **Keys** tab, or for one run with an environment
variable named `UVT_KEY_<NAME>` (for example `UVT_KEY_GEMINI`). Keys are stored encrypted; see
[API keys and security](#api-keys-and-security).

| Service | Used for | Where to get the key | Name in UVT | Notes |
| --- | --- | --- | --- | --- |
| Google Gemini | AI provider | [Google AI Studio → API keys](https://aistudio.google.com/app/apikey) | `gemini` | Free tier available; its built-in Google Search needs a paid tier, so free keys use UVT's own research |
| OpenAI (ChatGPT) | AI provider | [OpenAI Platform → API keys](https://platform.openai.com/api-keys) | `openai` | Prepaid API credits; separate from a ChatGPT subscription |
| Anthropic (Claude) | AI provider | [Claude Console → API keys](https://platform.claude.com/settings/keys) | `anthropic` | Prepaid API credits; separate from a Claude subscription |
| Perplexity | AI provider | [Perplexity API console](https://console.perplexity.ai) | `perplexity` | Create an API group first, then a key |
| xAI (Grok) | AI provider | [xAI Console → API keys](https://console.x.ai/team/default/api-keys) | `xai` | Prepaid API credits |
| DeepSeek | AI provider | [DeepSeek Platform → API keys](https://platform.deepseek.com/api_keys) | `deepseek` | Top up a balance first; no built-in web search, so UVT does the research |
| Custom / Local | AI provider | none (your own server) | `local` | Ollama, LM Studio, llama.cpp or any OpenAI-compatible server |
| Google Fact Check Tools | Published fact checks per claim (optional) | [Enable the API](https://console.cloud.google.com/apis/library/factchecktools.googleapis.com), then [create an API key](https://console.cloud.google.com/apis/credentials) | `google_factcheck` | Needs a Google Cloud project; restrict the key to this API |
| Brave Search | Web research (optional) | [Brave Search API → API keys](https://api-dashboard.search.brave.com/app/keys) | `brave` | Choose the Search plan; includes monthly free credit |
| Tavily | Web research (optional) | [Tavily → API keys](https://app.tavily.com/home) | `tavily` | Free plan with monthly credits, no card |

Plans and free allowances change; check each provider's pricing page before relying on them. Keyless research
(DuckDuckGo, Wikipedia) and [SearXNG](https://docs.searxng.org/) (your own instance) need no key at all.

## Install

The commands below clone the repository with plain `git`, which works whenever the repository is public. While it is
private, do the one-time sign-in under [If the repository is private](#if-the-repository-is-private) first; after
that the same commands work unchanged.

### Android (Termux)

Install Termux, Termux:API and Termux:Widget from F-Droid, then:

```bash
pkg install git python
git clone https://github.com/id10tmau5/uvt-fact-checker.git ~/uvt-fact-checker
bash ~/uvt-fact-checker/install.sh
uvt --doctor
```

Termux packages that already work are left untouched. If any are missing, the installer runs `pkg upgrade` for the
whole system first, because Termux does not support upgrading one package at a time (doing so breaks ffmpeg).

The installer uses Termux's own NumPy and PyTorch packages and creates:

| What | Where |
| --- | --- |
| `uvt` command | `$PREFIX/bin/uvt` |
| Home-screen widget: ask for a link and check it | `~/.shortcuts/UVT_Quick_Check.sh` |
| Home-screen widget: open the web interface (pick it from the `tasks` folder; runs with no terminal) | `~/.shortcuts/tasks/UVT_Web_UI.sh` |
| Share-sheet hook (Share -> Termux in any app) | `~/bin/termux-url-opener` |
| Compatibility launcher for an existing v1 widget | `~/universal_video_transcriber.py` |

An existing v1 script is kept as `~/universal_video_transcriber.py.v1.15.7.bak`. Saved v1 API keys are imported
automatically the first time v2 runs. Run `termux-setup-storage` once if you want reports copied to `Documents/UVT`.

### Linux

```bash
git clone https://github.com/id10tmau5/uvt-fact-checker.git ~/uvt-fact-checker
bash ~/uvt-fact-checker/install.sh
uvt --doctor
```

The installer creates a private virtual environment in `~/.local/share/uvt/venv`; it never changes the system Python
and never uses `sudo`. Install ffmpeg yourself if it is missing (`sudo apt-get install -y ffmpeg`). Make sure
`~/.local/bin` is on your `PATH`. No container is offered because UVT reads local video files and sends desktop
notifications, which is simpler directly on the host.

### Windows

```powershell
git clone https://github.com/id10tmau5/uvt-fact-checker.git "$env:USERPROFILE\uvt-fact-checker"
powershell -ExecutionPolicy Bypass -File "$env:USERPROFILE\uvt-fact-checker\install.ps1"
```

Open a new terminal afterwards and run `uvt --doctor`. Install ffmpeg with `winget install --id Gyan.FFmpeg -e`. To
install somewhere other than `%LOCALAPPDATA%\UVT` (for example a roomier drive), set `UVT_INSTALL_DIR` first; the
installer remembers it for later installs and **Update UVT**.

To test a Windows install end to end without babysitting it, run the acceptance test (from an Administrator window it
reopens itself as a normal user first). It asks everything at the start — missing tools, the repository folder and
clone URL (SSH by default, so your SSH agent handles sign-in), the install folder with its free space, an API key used
only for this run and a test video — then dry-runs and runs the installer, checks `uvt`, the background web
interface, one real check and a second install, and writes `summary.txt` and `log.txt` to a
`UVT-Windows-Test-<time>` folder on the Desktop:

```powershell
powershell -ExecutionPolicy Bypass -File "$env:USERPROFILE\uvt-fact-checker\scripts\Test-Windows.ps1"
```

### If the repository is private

A private repository cannot be cloned anonymously, and GitHub does not accept an account password for git. Sign in
once with the GitHub command-line tool; it also sets git up to use that sign-in, so the `git clone` commands above
then work as written.

Android (Termux):

```bash
pkg install gh
gh auth login -h github.com -p https -w
```

Linux (Debian/Ubuntu shown; use your distribution's package for `gh`):

```bash
sudo apt-get install -y gh
gh auth login -h github.com -p https -w
```

Windows:

```powershell
winget install --id GitHub.cli -e
gh auth login -h github.com -p https -w
```

`gh` prints a one-time code and a link; open the link in a browser, enter the code and approve. On Termux the note
"credentials saved in plain text" is expected: there is no system keyring, so the token is kept in Termux's private
app storage.

No sign-in at all: download the project ZIP, unpack it, and run the installer from the unpacked folder
(`bash install.sh`, or `install.ps1` on Windows).

## Everyday use

```bash
uvt                                   # interactive menu
uvt "https://www.facebook.com/share/r/Ex4mpleR33l/"
uvt /sdcard/Movies/video.mp4 -l       # local file, small speech model
uvt --gui                             # web interface in your browser
uvt --keys                            # add, replace or remove API keys
```

The first run asks which AI provider to use and offers to remember the answer, so later runs (including the widget)
start working immediately. Change it any time with `uvt --set default_provider=<name>` or pick per run with `-P`.

## Commands

| Command | What it does |
| --- | --- |
| `uvt <url or file>` | Transcribe and fact-check. Shared text containing a link works too. |
| `-P, --provider NAME` | Provider for this run (name, id or menu number). `-P ask` shows the menu. |
| `--no-ai` | Transcript only. |
| `-l, --low-power` | Use the `tiny` Whisper model. |
| `--whisper-model tiny\|base\|small\|medium` | Speech model size. Bigger is slower and better with names. |
| `--language CODE` | Spoken language (default: auto-detect). |
| `--research MODE` | Evidence source for this run (see below). |
| `--quality fast\|balanced\|best` | Which model tier to prefer. |
| `--max-claims N` | How many claims to research (1-25, default 8). |
| `--set KEY=VALUE` with another action | Settings are saved first, then the other action runs (for example `--set quality=best --show-settings`). |
| `-o, --open` | Open the report when finished. |
| `--gui [--host H] [--port N] [--no-browser]` | Start the web interface (or reopen it when it is already running). |
| `--gui --background` / `--gui --stop` | Run it detached so the terminal can close (Android: notification with Open / Stop / Shut down) / shut it down completely. |
| `--gui --stop --standby` | Stop a background web interface but leave a small standby listener, so the page or the notification can start it again. |
| `--keys` | Key manager (one key at a time; optional passphrase protection). |
| `--set KEY=VALUE`, `--show-settings` | Change or list settings. |
| `--install [--force]` | Create the command, shortcuts and share hook. |
| `--doctor` | Check every dependency with a real import. |
| `--update` | Upgrade yt-dlp. First thing to try when a site stops working. |
| `--repair` | Reinstall dependencies. Keys, settings and reports are kept. |
| `-c, --clear-cache` | Delete cached Whisper models (asks first) and forget recent model/search failures. |
| `-p, --purge` | Delete all saved reports (asks first). |
| `-r, --reset` | Erase keys, settings and shortcuts (asks first). |
| `-y, --yes` | Answer yes to confirmations. |
| `--debug` | Show tracebacks. A log is always kept in the config folder (`uvt.log`). |
| `-v, --version`, `-h, --help` | Version / help. |

## Providers

| # | Provider | Built-in web search | Notes |
| --- | --- | --- | --- |
| 1 | OpenAI / ChatGPT | yes | Responses API with the `web_search` tool |
| 2 | Anthropic / Claude | yes | Web search must be enabled for your organisation in the Claude Console |
| 3 | Google / Gemini | yes | Grounding with Google Search |
| 4 | Perplexity AI | yes (always on) | Sonar models |
| 5 | xAI / Grok | yes | Responses API with the `web_search` tool |
| 6 | DeepSeek | no | Uses one of the search backends below |
| 7 | Custom / Local | no | Any OpenAI-compatible server (Ollama, LM Studio, llama.cpp); no key needed |
| 0 | Skip fact-check | - | Transcript only |

For every provider UVT lists the available models, keeps only general text models, ranks them by tier and version
(never alphabetically), retries temporary failures (429, 5xx, timeouts, empty answers) with backoff, honours
`Retry-After`, and falls back to the next model. It never switches models to get around a safety block, and it never
switches providers on its own. The report's `Model` line names only models that actually produced content;
`Attempted Models` lists everything that was tried. Pin a model with `uvt --set models.<provider>=<model>`.

## Research modes

| Mode | Evidence comes from |
| --- | --- |
| `auto` (default) | The provider's own web search if it has one, otherwise the first configured backend below |
| `native` | The provider's own web search |
| `searxng` | Your SearXNG instance (`uvt --set searxng_url=https://...`; JSON output must be enabled in SearXNG) |
| `brave` | Brave Search API (add the key under `uvt --keys`) |
| `tavily` | Tavily Search API (add the key under `uvt --keys`) |
| `duckduckgo` | Keyless fallback that reads DuckDuckGo's HTML results; often blocked by a "human check" on phones |
| `wikipedia` | Keyless reference search through Wikipedia's public API; always available as the last resort |
| `none` | No live sources; the report is clearly marked as not source-grounded |

When the chosen source fails, UVT works down the list: other configured backends, DuckDuckGo, then Wikipedia. A
backend that fails once is skipped for the rest of the run. If nothing at all can be retrieved for a claim, the
verdict comes from the model's own knowledge and the report says so for that claim. If the provider answers that web
search is outside your API key's quota (Gemini's free tier does this), UVT switches to its own retrieval once and
keeps using the provider for everything else. For the best evidence, set up SearXNG or add a Brave or Tavily key.

Google Fact Check Tools is queried per claim whenever its key is saved; it is optional. Source links in a report
always come from what was retrieved, never from model prose, and results are ranked official > academic > news
> reference > fact-check > other > social.

## Web interface

`uvt --gui` serves a single page on `http://127.0.0.1:8787` and opens it with a one-time session token. Key values are
never sent back to the browser. Tabs:

| Tab | What it does |
| --- | --- |
| **Check** | Start a check (link, device path or uploaded file). The run dashboard shows a light per phase (grey pending, pulsing blue running, green done, amber warning, red failed), start/elapsed/end clocks, live countdowns for model waits and retries, counts (claims, sources, fact checks, words), a verdict bar, the engines used (models, fallbacks, evidence, skipped sources) and each claim's verdict as it finishes. **Show console** reveals the terminal output at any time; **Cancel** stops after the current step. |
| **Reports** | Search titles, URLs, notes, claims and `#tags` (`"quoted phrases"` stay together; tick *Search full report text* to search everything). Filter by Pinned or Locked or tap a tag. **Select** for multi-select: **Zip** (reports only, or tick *Diagnostics bundle*), **Delete**, **Delete all**. Deleted reports go to **Trash** for 30 days (Undo, Restore, Empty). 📌 pins a report to the top; 🔒 locks it so no delete (single, multi or all) touches it. Open a report to edit its **notes** and **#tags**, re-run its link, and view or copy one section, one claim or the whole report as plain text or Markdown. |
| **Keys** | Save, remove and **Test** each API key (Test makes one small real request). |
| **Settings** | Defaults, search and local-model addresses, report copying, browser notification when a check finishes. |
| **System** | **Update UVT** (check the repository, list new commits, install; the page reconnects after the automatic restart; shows last checked and last updated), model and search **holds** with countdowns (clear one or all), health check, diagnostics bundle download, **Stop** (keeps a Start button) or **Shut down completely**, and **Rebuild / Clear offline copy**. |

The session link is kept in `web_session.json` (owner-only) and in the browser, so a closed tab can be reopened at `http://127.0.0.1:8787`; if the browser lost it, tap the widget or run `uvt --gui` again: a running server is reused, not restarted. **New session link** (System) invalidates every old link.
**Stop and Start without the widget.** On every platform, **Stop** — in the page or (Android) the notification — leaves
a small standby listener (about 20–25 MB, no wake lock) that serves only the page, Start and Shut
down. The page then shows **Start UVT**, which brings everything back in place, and the notification changes to
*stopped* with **Start** and **Shut down** buttons (tapping it starts UVT and opens the page). **Shut down completely**
ends everything; the notification then says *off* and its **Start** button (or the widget) starts it again. A tab left
open reconnects by itself in every case. After Start the web interface runs in the background, even if it was first
started in a terminal (that terminal returns to its prompt at Stop). Ctrl+C in the terminal and `uvt --gui --stop`
shut down completely.

**Offline copy.** After the first visit the browser keeps a copy of the page (never reports or keys), so a reload while
UVT is fully off shows UVT's "not running" screen instead of an error page. **Rebuild** and **Clear** it in System (Clear
is also on the "not running" screen). Browsers allow this only on `127.0.0.1` / `localhost`, not on a LAN address.

Notes, tags, pins and locks are stored in `.uvt-library.json` in the reports folder; deleted reports in `.uvt-trash/`.
Update UVT needs the git checkout you installed from: running `install.sh` / `install.ps1` from your clone records it.
A diagnostics bundle contains the end of `uvt.log`, the health check, the holds and your settings, with anything that
looks like a key replaced by `[redacted]`; the key store is never included.

`uvt --gui --host 0.0.0.0` makes it reachable from other devices on your network using the printed link. That link
grants full control and the connection is not encrypted, so only do this on a network you trust.

## Settings

Stored in `settings.json` in the config folder (`~/.config/uvt`, or `%APPDATA%\UVT` on Windows).

| Key | Default | Meaning |
| --- | --- | --- |
| `default_provider` | (ask) | Provider id, or `none` |
| `quality` | `balanced` | Model tier: `fast`, `balanced`, `best` |
| `whisper_model` | `base` | `tiny`, `base`, `small`, `medium` |
| `language` | (detect) | Spoken language code |
| `research_mode` | `auto` | See Research modes |
| `max_claims` | `8` | Claims researched per video |
| `fetch_pages` | `true` | Read the top result pages, not only snippets |
| `searxng_url` | | Address of your SearXNG instance |
| `local_base_url` | `http://127.0.0.1:11434/v1` | OpenAI-compatible endpoint for Custom / Local |
| `models.<provider>` | | Pin a model, e.g. `models.local=qwen3:8b` |
| `export_dir` | `auto` | Copy reports here; `auto` = Android `Documents/UVT`, empty = off |
| `auto_open` | `false` | Open each report when finished |
| `threads` | `0` | CPU threads for Whisper (0 = automatic; Termux always uses 1) |
| `http_timeout` | `90` | Seconds before an API request is abandoned |
| `factcheck_language` | | Language filter for Google Fact Check |
| `base_urls.<service>` | | Endpoint override (proxies, testing) |

## API keys and security

Keys live in `secrets.json`, encrypted with a key file stored next to it (both readable only by you). That protects
against casual reads and accidental commits; it does not protect against someone who can read your whole account. For
stronger protection turn on a passphrase in `uvt --keys`: the key is then derived from the passphrase, which is never
stored, and every run asks for it (or reads `UVT_PASSPHRASE`). `UVT_KEY_<NAME>` environment variables override stored
keys. Keys are sent in request headers, never in URLs.

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | Complete report (or transcript-only when AI was skipped) |
| 1 | Usage or unexpected error |
| 2 | Partial success: the transcript is saved, but the AI analysis failed or was incomplete (some claims or the summary) |
| 3 | The video or file could not be read |
| 4 | Transcription failed |
| 5 | A required dependency is missing |
| 130 | Cancelled with Ctrl+C |

## Troubleshooting

| Symptom | Try |
| --- | --- |
| "The video could not be downloaded" | `uvt --update`, then try again |
| `CANNOT LINK EXECUTABLE "ffmpeg"` on Termux | `pkg upgrade -y` (a single package was upgraded against old libraries) |
| Anything about missing or broken modules | `uvt --doctor`, then `uvt --repair` |
| `pip check` complains about Numba on Termux | Expected. UVT ships a small Numba stand-in because native Numba does not build there |
| Whisper model fails to load | `uvt --clear-cache` to re-download it |
| "Skipping ... until HH:MM" / "tried last" | UVT remembers models that timed out (2 h), ran out of daily quota (6 h), a key without web-search quota (12 h) and search backends that asked for a human check (6 h). `uvt --clear-cache` forgets them at once, e.g. right after enabling billing |
| "Saved API keys could not be decrypted" | `uvt --keys` offers to start a new key store; the unreadable files are kept as `.bak` and settings are untouched |
| Names are misspelled in the transcript | `--whisper-model small`; the fact-check step already corrects obvious ones |
| Claude: research falls back to DuckDuckGo | Enable web search for your organisation in the Claude Console |
| Widget does nothing | Install the Termux:API app and run `pkg install termux-api`, then `uvt --install` |
| Need details about a failure | `uvt --debug ...`, or read `uvt.log` in the config folder |

## Project layout

```text
uvt-fact-checker/
├── README.md, CHANGELOG.md, .gitignore, .gitattributes
├── install.sh            installer for Termux and Linux
├── install.ps1           installer for Windows
├── src/uvt/              the application (see docs/architecture.md)
│   └── providers/        one adapter per AI provider
├── tests/                unit and end-to-end tests with mock services
├── scripts/              build.py (single-file build, version tools), uvt_env_probe.sh, Test-Windows.ps1
├── docs/                 architecture.md, v1.16.0-handoff.md (the original specification)
├── samples/              example v1.15.7 reports kept for regression comparison
└── dist/                 build output (git-ignored)
```

## Development

```bash
python3 -m unittest discover -s tests        # full test suite, no network needed
python3 scripts/build.py build               # creates dist/uvt.pyz
python3 scripts/build.py set-version 2.0.1   # version constant and every file header in one step
```

The version lives in `src/uvt/__init__.py`. Git tag `v1.15.7` is the last single-file release and the rollback point.

## License

No license has been chosen yet, so all rights are reserved by the author. Pick one before making the repository public.
