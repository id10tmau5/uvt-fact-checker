<!--
  ==============================================================================
   Script Name      : PRIVACY.md
   Author           : Rocky Cooper (id10tmau5)
   Version          : 2.1.0
   Description      : What UVT stores, where it sends data, what it never
                      collects, and how to remove everything.
   Requirements     : none (documentation)
   Associated Files : README.md, SECURITY.md, src/uvt/env.py, src/uvt/keystore.py,
                      src/uvt/uninstall.py
  ==============================================================================
-->
# Privacy

**UVT collects nothing about you.** There is no account, no analytics, no
telemetry, no crash reporting and no server run by this project. Everything UVT
saves stays on your device, and it only talks to the services you choose.

## Where data goes

| What | Sent to | When |
|---|---|---|
| The video link | The video's own site (through yt-dlp) | Each check, to download the audio |
| The audio | **Nowhere.** Whisper transcribes it on your device | - |
| Transcript excerpts and claims | The AI provider you picked (OpenAI, Gemini, a local model ...) | Each check |
| Search queries built from the claims | Your research service (the AI provider's own web search, Brave, Tavily, Google Fact Check, Wikipedia or DuckDuckGo) | Each check, unless research is off |
| Your API key | Only the service it belongs to, over HTTPS | With each request to that service |
| Package and model downloads | PyPI, the PyTorch index, Whisper's model host, GitHub | Install, update and first use only |
| `git fetch` of this repository | GitHub | Only when you ask UVT to check for updates |

Each provider's own privacy policy covers what you send it. If you would rather
nothing leaves your device, use a local model (`uvt --add-provider ollama` or
`lmstudio`) and turn research off.

## What stays on your device

| Item | Location (default) |
|---|---|
| Settings | `~/.config/uvt/settings.json` (Windows: `%APPDATA%\UVT\`) |
| API keys, **encrypted** | `secrets.json` in the same folder, with a device-bound key file `.uvt_key` (or your passphrase) |
| Log (no keys; may include video links and errors) | `uvt.log` and `web.log` in the same folder |
| Reports | `~/UVT_transcripts/` |
| Speech models | `~/.cache/whisper/` |

Setting `UVT_HOME` moves all of it into one folder (the portable ZIP, Docker and
Codespaces do this). Key and settings files are created readable by you only.

The web interface listens on `127.0.0.1` unless you choose otherwise, needs a
random per-session token, and rejects requests from other web sites. A
diagnostics bundle (System tab) is only created when you ask for it, and keys
are replaced with `[redacted]`; read it before sharing, since settings may show
folder paths.

## Removing your data

| Command | Removes |
|---|---|
| `uvt --clear-log` | The log files |
| `uvt --purge` | All saved reports (asks first) |
| `uvt --reset` | Keys, settings and shortcuts (asks first) |
| `uvt --uninstall` | UVT itself and all of the above; add `--dry-run` to preview |

For the portable edition, delete its folder. For Docker, `docker compose down -v`.
