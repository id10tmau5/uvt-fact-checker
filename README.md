<!--
  ==============================================================================
   Script Name      : README.md
   Author           : Rocky Cooper (id10tmau5)
   Version          : 2.0.0
   Description      : What UVT Fact Checker is, how to install or run it
                      without installing, every command and setting, privacy,
                      exit codes, troubleshooting and the project layout.
   Requirements     : none (documentation)
   Associated Files : CHANGELOG.md, docs/architecture.md, install.sh, install.ps1,
                      PRIVACY.md, SECURITY.md, CONTRIBUTING.md, assets/
  ==============================================================================
-->
<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/brand/uvt-banner-dark.png">
  <img src="assets/brand/uvt-banner-light.png" alt="UVT Fact Checker: transcribe any video, check every claim" width="760">
</picture>

<br><br>

[![CI](https://github.com/id10tmau5/uvt-fact-checker/actions/workflows/ci.yml/badge.svg)](https://github.com/id10tmau5/uvt-fact-checker/actions/workflows/ci.yml)
[![CodeQL](https://github.com/id10tmau5/uvt-fact-checker/actions/workflows/codeql.yml/badge.svg)](https://github.com/id10tmau5/uvt-fact-checker/actions/workflows/codeql.yml)
[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-2546C8)](LICENSE)
[![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-0B6BA8)](https://www.python.org/)
[![No telemetry](https://img.shields.io/badge/telemetry-none-0B7A6E)](PRIVACY.md)

**Paste a video link. Get a sourced fact-check.**<br>
Transcribed on your device · every claim researched · citations you can click

[Quick start](#quick-start) · [Run without installing](#run-without-installing) · [Get an API key](#get-an-api-key) · [Commands](#commands) · [Privacy](#privacy)

<br>

[![Open in Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/id10tmau5/uvt-fact-checker/blob/main/notebooks/UVT_Colab.ipynb)
[![Open in GitHub Codespaces](https://github.com/codespaces/badge.svg)](https://codespaces.new/id10tmau5/uvt-fact-checker)

</div>

<br>

UVT (Universal Video Transcriber) takes a video link or a local file, transcribes the audio **on your own device** with
Whisper, pulls out the factual claims, researches each one against live sources, and writes a Markdown report with
verdicts, clickable citations, a short shareable debunk and the full transcript.

It is built for Android/Termux first (one tap from the home screen or the share sheet) and also runs on Linux,
Windows, Docker, GitHub Codespaces and Google Colab. There is a command line, an interactive menu and a local web
interface.

<div align="center">
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/screenshots/report-dark.png">
  <img src="assets/screenshots/report-light.png" alt="A finished report in the web interface: verdict, section menu and the shareable debunk" width="820">
</picture>
</div>

<br>

| | |
| --- | --- |
| 🎙️ **Private transcription** | Whisper runs locally; audio never leaves your device. |
| 🔎 **Claim-by-claim research** | Each claim is checked against live web sources and published fact checks. |
| 🔗 **Citations that cannot be invented** | Links come only from what was actually retrieved. |
| 🤖 **Any AI provider** | OpenAI, Claude, Gemini, Perplexity, Grok, DeepSeek, or your own (OpenRouter, Groq, Ollama, LM Studio ...). |
| 📱 **One tap on Android** | Home-screen widget and share-sheet hook. |
| 🖥️ **Web interface** | Live run dashboard, searchable report library, key manager; light and dark themes. |
| 🛡️ **No telemetry** | No accounts, no analytics. See [Privacy](#privacy). |

> [!IMPORTANT]
> AI can be wrong. UVT shows its sources so you can check them, and every report says so. Treat a verdict as a
> starting point, not the final word.

## Contents

- [Quick start](#quick-start)
- [Get an API key](#get-an-api-key)
- [Install](#install) · [Run without installing](#run-without-installing) · [Uninstall](#uninstall)
- [Everyday use](#everyday-use) · [Commands](#commands)
- [Providers](#providers) · [Custom providers and search engines](#custom-providers-and-search-engines) · [Research modes](#research-modes)
- [Web interface](#web-interface) · [Settings](#settings)
- [Privacy](#privacy) · [API keys and security](#api-keys-and-security)
- [Exit codes](#exit-codes) · [Troubleshooting](#troubleshooting)
- [Project layout](#project-layout) · [Development](#development) · [License and credits](#license-and-credits)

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

> [!TIP]
> Not ready to install anything? Try UVT in [Colab, Codespaces, Docker or the portable Windows ZIP](#run-without-installing).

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

<div align="center">
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/screenshots/keys-dark.png">
  <img src="assets/screenshots/keys-light.png" alt="The Keys tab with a Get a key link next to every service" width="720">
</picture>
</div>

Plans and free allowances change; check each provider's pricing page before relying on them. Keyless research
(DuckDuckGo, Wikipedia) and [SearXNG](https://docs.searxng.org/) (your own instance) need no key at all.

## Install

The commands below clone the repository with plain `git`, which works whenever the repository is public. While it is
private, do the one-time sign-in at the end of this section first; after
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
`~/.local/bin` is on your `PATH`. Prefer a container? See [Docker](#docker).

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

<details>
<summary><b>If the repository is private</b> (one-time sign-in)</summary>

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

</details>

## Run without installing

Four ways to use UVT without installing it on your device. All of them keep their data in one place (`UVT_HOME`).

| Option | Best for | What you need |
| --- | --- | --- |
| [Google Colab](#google-colab) | Trying UVT in a minute, from any browser | A Google account |
| [GitHub Codespaces](#github-codespaces) | The full web interface in the cloud | A GitHub account (free monthly hours) |
| [Docker](#docker) | Servers, NAS boxes, keeping your system clean | Docker |
| [Windows portable ZIP](#windows-portable-zip) | Windows without Python or admin rights; USB sticks | Windows 10/11 |

### Google Colab

Click **Open in Colab** at the top, then run the steps in order. Your API key is typed into a hidden prompt and kept
in memory for that session only. Colab runs on Google's servers, so the audio and transcript are processed there.

### GitHub Codespaces

Click **Open in GitHub Codespaces** at the top. Setup takes a few minutes the first time; the web interface then
starts on its own and the terminal prints a `Codespaces:` link to open it. The forwarded port is private to your
GitHub account. Stop the codespace when you are done so it does not use your free hours.

### Docker

```bash
docker run -d --name uvt -p 127.0.0.1:8787:8787 -v uvt-data:/data ghcr.io/id10tmau5/uvt-fact-checker:latest
docker logs uvt          # shows the "Open:" link with the session token
```

Or from a clone: `docker compose up -d --build`, then `docker compose logs uvt`. Reports, keys, settings and speech
models live in the `uvt-data` volume. Pass keys with `-e UVT_KEY_GEMINI=...` or add them in the Keys tab. The image
runs as a non-root user and uses CPU-only PyTorch. Inside a container, start and stop UVT with `docker start uvt` /
`docker stop uvt` rather than the page's Stop button. Run one-off checks with
`docker exec uvt python /opt/uvt/uvt.pyz "https://video-link"`.

> [!WARNING]
> Keep the `127.0.0.1:` in the port mapping. Publishing port 8787 to your whole network lets anyone with the link use
> your API keys.

### Windows portable ZIP

Download `UVT-Portable-<version>-win64.zip` from the [latest release](https://github.com/id10tmau5/uvt-fact-checker/releases/latest),
unzip it anywhere and double-click **UVT Web Interface.cmd** (or run `UVT.cmd "https://video-link"` in a terminal in
that folder). Python, ffmpeg and everything else are inside; settings, keys and reports stay in its `data` folder.
To remove it, shut UVT down and delete the folder. The download is large (several hundred MB) because it contains PyTorch.

## Uninstall

```bash
uvt --uninstall --dry-run     # list what would be removed
uvt --uninstall               # remove it (asks first)
```

This removes the `uvt` command, the install folder, shortcuts and widget icons, the share hook, settings, saved keys
and logs, and on Windows the PATH entry. It asks separately before deleting your **reports** and the downloaded
**speech models**. The installers can do the same: `bash install.sh --uninstall` or
`powershell -ExecutionPolicy Bypass -File install.ps1 -Uninstall`. Termux packages and system tools (Python, ffmpeg,
git) are left alone, since other programs may use them. Finally, delete your clone of the repository if you like.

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
| `--model NAME`, `--base-url URL`, `--search-url URL` | Model, provider endpoint or SearXNG instance for this run only. |
| `--add-provider NAME [--url URL] [--model M] [--label T] [--no-key]`, `--remove-provider NAME`, `--list-providers` | Manage your own providers (see [Custom providers](#custom-providers-and-search-engines)). |
| `--add-search URL` | Save a SearXNG instance as a research source. |
| `--uninstall [--dry-run]` | Remove UVT and everything it created (see [Uninstall](#uninstall)). |
| `--clear-log` | Delete the log files. |
| `--no-color` | Plain output (also `NO_COLOR=1`); `UVT_NO_BANNER=1` hides the banner. |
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
| 8+ | Your own | no | Added with `--add-provider` (see below) |
| 0 | Skip fact-check | - | Transcript only |

For every provider UVT lists the available models, keeps only general text models, ranks them by tier and version
(never alphabetically), retries temporary failures (429, 5xx, timeouts, empty answers) with backoff, honours
`Retry-After`, and falls back to the next model. It never switches models to get around a safety block, and it never
switches providers on its own. The report's `Model` line names only models that actually produced content;
`Attempted Models` lists everything that was tried. Pin a model with `uvt --set models.<provider>=<model>`.

## Custom providers and search engines

Any service that speaks the OpenAI Chat Completions API can be added under a short name and then used like a
built-in provider (`-P name`, the menus, the web interface).

```bash
uvt --add-provider openrouter                          # presets: openrouter, groq, mistral, together, lmstudio, ollama
uvt --add-provider ollama --model qwen3:8b             # local, no key needed
uvt --add-provider myhost --url https://llm.example.com/v1 --model my-model --label "My server"
uvt --list-providers
uvt -P openrouter "https://video-link"
uvt --remove-provider myhost
```

Add the key with `uvt --keys` or `UVT_KEY_<NAME>`. Plain `http://` is accepted only for this device or a private
network address; anything else must use HTTPS. The web interface has the same controls under **Settings -> Custom AI
providers**.

For a single run without saving anything: `--model NAME`, `--base-url URL` (another endpoint for the chosen provider)
and `--search-url URL` (a SearXNG instance). `uvt --add-search https://searx.example.org` saves a SearXNG instance as
a research source.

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
| **Keys** | Save, remove and **Test** each API key (Test makes one small real request); **Get a key** links to each service's key page. |
| **Settings** | Defaults, search and local-model addresses, **Custom AI providers**, report copying, browser notification when a check finishes. |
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
grants full control and the connection is not encrypted, so only do this on a network you trust. Behind a forwarded
port or proxy with its own host name, list that name in `UVT_ALLOWED_HOSTS` (comma-separated; `*.example.com`
allowed); Codespaces is recognised automatically.

The page is built to be usable by everyone: a skip link, tabs operable with the arrow keys, visible focus rings,
announcements for screen readers, labelled fields, reduced motion when your system asks for it, and colours that
meet WCAG AA contrast in both themes.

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
| `custom_providers` | | Providers added with `--add-provider` (edit with the commands, not by hand) |

Environment variables: `UVT_HOME` (put all data in one folder), `UVT_KEY_<NAME>` (a key for this run),
`UVT_PASSPHRASE`, `UVT_INSTALL_DIR` (Windows install folder), `UVT_ALLOWED_HOSTS`, `NO_COLOR`, `UVT_NO_BANNER`.

## Privacy

**UVT collects nothing about you.** No account, no analytics, no telemetry, no server run by this project.

- The audio is transcribed on your device and never uploaded (in Colab and Codespaces, "your device" is that cloud
  machine).
- Transcript excerpts go to the AI provider you chose; search queries go to the research service you chose.
- Keys, settings, logs and reports stay in local files; keys are encrypted.
- `uvt --clear-log`, `--purge`, `--reset` and `--uninstall` remove them.

[PRIVACY.md](PRIVACY.md) lists exactly what goes where and where each file lives.

## API keys and security

Keys live in `secrets.json`, encrypted with a key file stored next to it (both readable only by you). That protects
against casual reads and accidental commits; it does not protect against someone who can read your whole account. For
stronger protection turn on a passphrase in `uvt --keys`: the key is then derived from the passphrase, which is never
stored, and every run asks for it (or reads `UVT_PASSPHRASE`). `UVT_KEY_<NAME>` environment variables override stored
keys. Keys are sent in request headers, never in URLs. See [SECURITY.md](SECURITY.md) for the full design and how to report a problem.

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
├── README.md, CHANGELOG.md, LICENSE, NOTICE, THIRD-PARTY-NOTICES.md
├── PRIVACY.md, SECURITY.md, CONTRIBUTING.md
├── install.sh            installer for Termux and Linux (also --uninstall)
├── install.ps1           installer for Windows (also -Uninstall)
├── requirements.txt      Python packages with minimum versions
├── Dockerfile, compose.yaml, .dockerignore
├── .devcontainer/        GitHub Codespaces setup
├── .github/              CI, CodeQL, OSV-Scanner, release workflows; issue and PR templates
├── notebooks/            UVT_Colab.ipynb
├── src/uvt/              the application (see docs/architecture.md)
│   ├── providers/        one adapter per AI provider, plus user-added ones
│   └── brand/            logo and icons shipped inside uvt.pyz
├── tests/                unit, end-to-end and browser tests with mock services
├── scripts/              build.py, build_brand.py, build_portable.ps1, Test-Windows.ps1, uvt_env_probe.sh
├── assets/               brand/ (logo, banners, palette.json), screenshots/
├── docs/                 architecture.md
├── samples/              an example report
└── dist/                 build output (git-ignored)
```

## Development

```bash
python3 -W ignore -m unittest discover -s tests -b   # full test suite, no network needed
python3 scripts/build.py check                       # every file header agrees with the version
python3 scripts/build.py build                       # creates dist/uvt.pyz
python3 scripts/build.py set-version 2.0.1           # version constant and every file header in one step
python3 scripts/build_brand.py                       # regenerate logos, icons and banners
```

The version lives in `src/uvt/__init__.py`. Git tag `v1.15.7` is the last single-file release. See
[CONTRIBUTING.md](CONTRIBUTING.md) before sending a change.

## License and credits

UVT Fact Checker is licensed under the [Apache License 2.0](LICENSE). Copyright Rocky Cooper (id10tmau5).

It builds on OpenAI Whisper, PyTorch, yt-dlp, FFmpeg, cryptography and the Inter typeface; see
[THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md) for their licences and for how to credit UVT if you build on it.
Reports quote third-party videos; the videos and their words belong to their creators.
