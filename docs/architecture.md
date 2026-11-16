<!--
  ==============================================================================
   Script Name      : architecture.md
   Author           : Rocky Cooper (id10tmau5)
   Version          : 2.0.0
   Description      : How UVT Fact Checker is put together: modules, the job
                      pipeline, the provider contract, the research engine and
                      the rules that must not regress.
   Requirements     : none (documentation)
   Associated Files : src/uvt/*, README.md, docs/v1.16.0-handoff.md
  ==============================================================================
-->
# Architecture

## Modules

| Module | Responsibility |
| --- | --- |
| `__main__.py` | Entry point. Applies Termux patches, then calls the CLI. |
| `termux_patches.py` | Single-thread math libraries, stand-in `SemLock`, silent resource tracker, Numba shim. |
| `env.py` | Platform flags and every path. No side effects on import. |
| `console.py` | Tagged, wrapped status lines; elapsed-time ticker; debug log; sinks for the web UI. |
| `settings.py` | Non-secret settings with validation. |
| `keystore.py` | Encrypted API keys, passphrase mode, v1 migration. |
| `net.py` | JSON over HTTP with timeouts; turns failures into `ApiError(kind)`. |
| `providers/base.py` | Adapter contract plus discovery, ranking, retry, fallback and audit trail. |
| `providers/*.py` | One adapter per API family (Responses, Chat Completions, Messages, generateContent). |
| `websearch.py` | SearXNG, Brave, Tavily, DuckDuckGo; page reader; source-quality tiers. |
| `factcheck.py` | Google Fact Check Tools client. |
| `health.py` | Cross-run memory of recent failures (`health.json`): slow or exhausted models are tried last, refused search is skipped for a while. |
| `research.py` | Claim extraction, per-claim research, verdict validation, synthesis. |
| `report.py` | Markdown report. |
| `media.py` | Input parsing, yt-dlp download, ffmpeg extraction, URL provenance, per-job folders. |
| `transcribe.py` | Whisper. |
| `notify.py` | Notifications, wake lock, opening reports. |
| `deps.py` | Dependency checks, doctor, repair, update, cache clearing. |
| `pipeline.py` | One job from start to finish; decides the report status. |
| `exitcodes.py` | The exit codes, defined once. |
| `integrate.py` | `uvt --install`: launcher, compatibility stub, Android shortcuts and share hook. |
| `webui.py`, `webui.html` | Local web interface: JSON API and the single page (dashboard, library, keys, settings, system). |
| `standby.py` | The web interface's standby listener after Stop (page, ping, Start, Shut down; started by `__main__.py` without the CLI) and the helpers it shares with `webui.py`: session file, Host/token checks, response headers, offline service worker. Stop starts it as a separate detached process and exits; Start starts a detached full server and the listener exits. The port and token stay the same; each detached start carries a launch id (`UVT_WEB_LAUNCH`) recorded in the session file, because on Windows a venv's `python.exe` is a launcher whose pid differs from the server's. |
| `progress.py` | Structured progress events, the dashboard reducer and cooperative job cancellation. |
| `library.py` | Report notes/tags/pin/lock, search, sections, 30-day trash, zip and diagnostics bundle. |
| `updater.py` | Records the install checkout; checks for and installs updates with git and the installer. |
| `cli.py` | Arguments, menu, key and settings managers. |

## Job pipeline

```text
input (URL / share text / file)
  -> media.get_audio          per-job folder, provenance
  -> transcribe.transcribe    text + timestamped segments
  -> research.ResearchEngine  (skipped with --no-ai)
  -> report.build_report
  -> save, export copy, notification, optional open
```

Failure handling: a source failure exits 3 and a transcription failure exits 4, both with a notification. Any failure
after the transcript exists still writes the report. The status is `partial` (exit 2) when the analysis did not run,
when any claim could not be researched, when part of the transcript could not be analysed, or when the summary is
missing; `complete` (exit 0) only when every stage succeeded.

## Provider contract

An adapter supplies `discover()`, `tier_of(model)`, `sort_key(model)` and `call(model, system, user, web_search)`.
`Provider.generate()` in `base.py` does the rest:

1. Discover models once per run. Order: the two newest models of the preferred tier, then the newest model of each
   other tier, then the rest (an overloaded model family usually takes its siblings down with it). A pinned model
   goes first. Built-in names are used only when discovery fails or finds nothing usable.
2. Try up to four models. Per model, up to three attempts for retryable kinds (`rate_limit`, `server`, `network`,
   `empty`) with 5/15/30 s backoff or the server's `Retry-After` (waits over 60 s move on instead). A timeout moves
   straight to the next model, and one `generate()` call gives up after five minutes in total. Every wait shows a
   live timer: elapsed time plus a countdown to the request timeout, and a countdown for each retry delay.
3. `not_found`, `quota` and `bad_request` move to the next model without retrying.
4. `auth` and `blocked` stop immediately. A safety block is never worked around.
5. Record every attempt; credit only models that returned content; promote a working model for later calls; stop
   offering a model that is out of quota or missing for the rest of the run. A reply in an unexpected shape is
   treated as a server fault, so it is retried and appears in the audit trail.

HTTP 429 is split into temporary throttling and a hard quota by `net.classify_rate_limit` using word-boundary
matching, Google quota ids and the presence of a retry delay.

## Research engine

1. **Extract.** Whisper segments are joined with `[m:ss]` markers, then split into chunks of about 7,000 characters
   on sentence boundaries; each chunk yields a one-line summary and up to twelve claims (normalised text, quote,
   timestamp copied from a marker, type, importance, queries). A reply that is cut off or is not JSON is retried once
   with a larger limit and then counted as a failure, never as "no claims".
2. **Reduce.** Near-duplicates are merged; verifiable claims are ordered by importance; the top `max_claims` go on.
3. **Research each claim.** Google Fact Check matches (if a key is saved) are always added as sources. Then either
   the provider searches the web itself (sources are taken from the API's citation metadata), or UVT searches a
   backend, reads the top pages and passes numbered excerpts to the model, which may cite only those numbers.
4. **Validate.** Verdicts outside the vocabulary become `UNVERIFIABLE`; citations to non-existent numbers are
   dropped; confidence is capped at Low without sources and at Medium without live research.
5. **Synthesise.** One call writes the overall verdict, shareable debunk, what is right, what is missing, rhetoric
   flags and the content summary. It may not change verdicts.

Transcript and evidence text are wrapped in tags and the prompts tell the model to treat them as data, since a video
or a web page can contain text that looks like instructions.

If provider web search is unavailable (HTTP 400/404, or a 429 saying it is outside the key's quota) the engine
switches to its own retrieval for the rest of the run, and the models stay available for ordinary requests. Its own
retrieval walks the configured backends, then DuckDuckGo, then Wikipedia; a backend that fails is skipped for the
rest of the run, and a claim with no retrievable sources gets a verdict from model knowledge that is labelled as
such. For a temporary outage of provider search only that one claim moves. Either way the report says
so. A claim that cannot be researched (including one the provider declines) is marked as such and the others
continue, but after two claims in a row fail because every model failed, the remaining claims and the summary are
skipped rather than retried for minutes. An authentication error stops the analysis at once.

## Rules that must not regress

- Termux patches run before any heavy import and stay behaviourally identical to v1.15.7.
- Termux uses native `python-numpy` and `python-torch`; Numba is never installed there.
- The exact input URL is always kept; CDN and media URLs never appear in a report.
- A transcript is never lost to an analysis failure.
- Start-up has no side effects; only `uvt --install` writes outside the config and output folders.
- Secrets never appear in URLs, logs or web UI responses.
- The version is defined once in `src/uvt/__init__.py`; `scripts/build.py check` verifies every header.
