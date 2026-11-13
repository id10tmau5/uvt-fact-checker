# UVT v1.16.0 Development Handoff

**Project:** Universal Video Transcriber (UVT) / UVT Quick Fact Check  
**Current known-good production version:** v1.15.7  
**Target next feature release:** v1.16.0  
**Handoff date:** 2026-08-25  
**Primary environment:** Android / Termux  
**Current production script:** `~/universal_video_transcriber.py`  
**Android shortcut:** `~/.shortcuts/UVT_Quick_Check.sh`

---

## 0. START HERE IN A BRAND-NEW CHAT

The user wants to continue development of **Universal Video Transcriber (UVT)** from the known-good **v1.15.7** baseline and build **v1.16.0**.

Before changing code:

1. Read this entire handoff.
2. Inspect the uploaded `universal_video_transcriber_v1.15.7.py` source.
3. Inspect the uploaded `UVT_Quick_Check.sh` Termux:Widget launcher if provided.
4. Inspect the successful sample report `UVT_Report_0825_233406.md` if provided.
5. Do **not** overwrite the known-good v1.15.7 baseline.
6. Create a separate v1.16.0 development copy/branch.
7. If provider APIs, model names, endpoints, limits, or error behavior are relevant, verify them against **current official provider documentation** before implementing because these change frequently.
8. Preserve all currently working Android/Termux behavior unless a v1.16 requirement below explicitly changes it.

The highest-priority architectural change is to turn UVT's current LLM-only "fact check" into a **real, source-grounded research pipeline**.

---

# 1. PROJECT PURPOSE

UVT is designed primarily for use from an Android phone through Termux.

The user can paste or share a Facebook, Instagram, TikTok, YouTube, or similar video URL and have UVT:

1. Accept the URL from the CLI or Android home-screen shortcut.
2. Download/extract the source with `yt-dlp`.
3. Extract audio with FFmpeg.
4. Transcribe the audio locally using OpenAI Whisper / PyTorch.
5. Identify factual claims made in the video.
6. Research and fact-check those claims.
7. Produce a Markdown report suitable both for:
   - the user to investigate in depth, and
   - sharing a concise debunk/explanation with someone who sent or believes the video.
8. Preserve the full transcript in the report.
9. Notify the user through Termux:API when complete.

The user specifically uses this workflow to investigate social-media misinformation, conspiracy claims, political claims, historical claims, medical/scientific claims, corporate claims, and other fact-heavy viral content.

The system must therefore favor **traceable evidence, current sources, primary sources, citations, and transparent uncertainty** over an LLM answering from memory.

---

# 2. CURRENT KNOWN-GOOD BASELINE

## 2.1 Production version

Current stable script:

`universal_video_transcriber.py` — **v1.15.7**

Known-good SHA-256:

`a5fbe5f9f3a477830c2a3d3da5c16c7670780f58e7706c9182158a488a3fc8da`

The v1.15.7 file should be treated as the rollback baseline and should not be modified in place.

The user currently has a backup chain similar to:

- `universal_video_transcriber.py.v1.15.4.bak`
- `universal_video_transcriber.py.v1.15.5.bak`
- `universal_video_transcriber.py.v1.15.6.bak`
- `universal_video_transcriber.py` → v1.15.7

## 2.2 Successful end-to-end validation

v1.15.7 successfully processed a Facebook Reel through the Android/Termux shortcut.

The Gemini model sequence was:

1. `models/gemini-3.7-flash`
   - Returned HTTP 503.
   - UVT retried.
   - Still unavailable.
2. UVT automatically failed over to `models/gemini-3.6-flash`.
3. `models/gemini-3.6-flash` successfully returned the report.
4. UVT generated the Markdown report.
5. Termux:API displayed **UVT Complete**.

This verified that the following pipeline was working:

`Android shortcut → URL input → yt-dlp → FFmpeg → Whisper → provider selection → Gemini model discovery → retries → model fallback → AI response → report → Android notification`

---

# 3. CURRENT ANDROID / TERMUX ENVIRONMENT SNAPSHOT

Environment observed during the repair session:

- Device: Google Pixel 9 Pro XL
- Android: 17
- Architecture: `aarch64` / ARM64
- Termux: F-Droid build `0.118.3`
- Python: `3.14.6`
- pip: `26.2.1`
- Node.js: `24.18.0`
- npm: `11.19.0`
- FFmpeg: `8.1.2-5`
- NumPy: `2.4.4` via Termux package
- PyTorch: `2.11.0-2` via Termux package
- OpenAI Whisper: `20250625`
- `yt-dlp`: installed and working after UVT bootstrap
- Termux add-ons observed:
  - Termux:Widget
  - Termux:API
  - Termux:Tasker
  - Termux:GUI
  - Termux:Boot
  - Termux:Window
  - Termux:Styling

Relevant Termux repositories:

- Termux main
- root-repo
- tur-repo

Relevant Termux packages include:

- `python`
- `python-pip`
- `python-numpy`
- `python-torch`
- `python-cryptography`
- `ffmpeg`
- `rust`
- `binutils`
- `cmake`
- `ninja`
- `termux-api`
- `termux-services`

---

# 4. WHAT BROKE AND WHAT WAS FIXED

This history matters because v1.16 must not undo the Termux-specific workarounds.

## 4.1 Initial break

A Termux upgrade moved the environment to Python 3.14.6.

`python -m pip check` initially reported:

- `openai-whisper` required `more-itertools`, missing
- `openai-whisper` required `numba`, missing
- `openai-whisper` required `tiktoken`, missing
- `openai-whisper` required `tqdm`, missing
- NumPy reported "not supported on this platform"
- PyTorch reported "not supported on this platform"

The environment also contained old Python library directories for Python 3.12 and 3.13 in addition to 3.14.

## 4.2 Termux package repair

An `apt upgrade` completed successfully.

A package had previously been reported as:

`1 not fully installed or removed`

At the end of the upgrade, FFmpeg was successfully configured.

No special action was required for:

- the OpenSSH `ssh-agent` service suggestion
- the npm `foreground-scripts` migration notice

## 4.3 UVT bootstrap repair

Running UVT directly caused its bootstrap logic to restore required pure-Python dependencies.

It successfully installed/repaired items including:

- `yt-dlp`
- `more-itertools`
- `tiktoken`
- `tqdm`
- `regex`
- `requests` and related dependencies

`tiktoken` successfully built a native Android/Python 3.14 wheel.

## 4.4 IMPORTANT: NUMBA IS INTENTIONALLY SPECIAL ON TERMUX

Do **not** blindly install Numba just to make `pip check` clean.

The current UVT script contains a Termux-specific lightweight/mock `numba` shim because native Numba/llvmlite support is problematic in this environment.

Whisper works with the current workaround.

Therefore:

- a remaining `pip check` complaint about Numba is not by itself proof that UVT is broken;
- Termux-provided NumPy and PyTorch should not be replaced with arbitrary pip wheels;
- runtime import/functional tests are more authoritative than pip's platform metadata here.

Do not "fix" this architecture without reproducing and understanding the Termux constraints.

---

# 5. FIXES ADDED BETWEEN v1.15.4 AND v1.15.7

## v1.15.5

Added/fixed:

- Better dependency import detection.
- Gemini model discovery changed from unsafe alphabetical sorting to stable, capability-filtered model selection.
- Better HTTP 429 diagnostics/retry behavior.
- API error response body is surfaced.
- AI failure results in **UVT Partial Success** instead of falsely reporting full success.
- Transcript/report is preserved if AI analysis fails.

## v1.15.6

Added:

- Gemini multi-model fallback.
- HTTP 429/503 transient retry logic.
- Automatic movement to the next stable Gemini Flash model after retry exhaustion.

## v1.15.7

Added:

- Safe Gemini response parsing.
- No longer assumes `candidates[0].content.parts[0].text` always exists.
- Handles HTTP 200 responses with no usable text.
- Captures:
  - `finishReason`
  - `finishMessage`
  - prompt/candidate/thought token diagnostics when present.
- Retries an empty-but-retryable model response.
- Does not hop models to bypass an explicit safety/content block.
- Adds Flash-Lite candidates as emergency fallback models behind full Flash.
- Uses a model-family-specific generation configuration.
- Gemini 2.5 Flash fallback disables thinking with `thinkingBudget: 0` to prioritize a usable response.

---

# 6. CURRENT AI PROVIDER MENU

The current user-facing provider menu contains:

1. OpenAI / ChatGPT
2. Anthropic / Claude
3. Google / Gemini
4. Perplexity AI / Perplexity
5. xAI / Grok
6. DeepSeek / DeepSeek
7. Custom / Local
0. Skip Fact-Check (no AI analysis)

The current v1.15.7 resilience work is strongest for Google/Gemini.

Provider parity is a major v1.16.0 requirement.

---

# 7. CURRENT FACT-CHECKING ARCHITECTURE — IMPORTANT LIMITATION

The current fact-check engine is **not yet genuine deep research**.

Current behavior:

1. Transcript is generated.
2. Google Fact Check Tools API is queried.
3. The query is currently based on only approximately the first 200 characters of the transcript.
4. Only approximately the first 3,000 characters of the transcript are sent to the selected LLM for analysis.
5. Only approximately the first 1,000 characters of the Google Fact Check JSON are included in the LLM prompt.
6. If Google Fact Check returns no match, the prompt tells the LLM to fact-check using its own knowledge.
7. There is no provider-independent iterative web research loop.
8. There is no proper source retrieval/citation pipeline.
9. The report can therefore sound authoritative without showing the evidence that produced the conclusion.

This is unacceptable for the intended long-term use case and is the central v1.16.0 redesign item.

---

# 8. SAMPLE VIDEO USED FOR VALIDATION

Original user-provided Facebook share URL:

`https://www.facebook.com/share/r/198qXNKnn4/`

An alternate Facebook share URL observed during testing:

`https://www.facebook.com/share/r/1DXLfUtdE6/`

The user manually verified that both URLs resolve to the same Facebook video/post.

This revealed an important report-provenance requirement:

- UVT must **always retain the exact original URL pasted/provided by the user**.
- If the platform/redirect/extractor reveals additional equivalent/canonical URLs, UVT should include those too, clearly labeled.
- The original input URL must never silently be replaced.
- Do not include ephemeral/signed CDN media URLs as "alternate URLs"; report human-facing webpage/share/canonical URLs only.

---

# 9. TARGET v1.16.0 — REQUIRED FEATURES

Everything in this section should be considered part of the planned v1.16.0 feature release unless implementation research shows that a requirement needs a provider-specific adaptation.

---

## 9.1 REPORT METADATA: MODEL

Add a visible `**Model:**` line near the top of every generated report.

The purpose is to tell the user exactly which model generated/contributed to that report.

Rules:

- `Model:` must list models that actually contributed generated analysis.
- A model that only failed with 429/503 and produced no content should not be presented as a report-generating model.
- If multiple models genuinely contribute to different stages, list all contributing models and their role under the same `Model:` metadata field or an immediately adjacent structured field.
- Recommended separate diagnostic field:
  - `Attempted Models:` for models tried but not used.
- Also recommended:
  - `Provider:`
  - `Research Mode:`
  - `Transcript Model:` if useful.
- The mandatory request from the user is specifically that **Model** be shown.

Example concept:

```markdown
**Provider:** Google / Gemini
**Model:** gemini-3.6-flash
**Attempted Models:** gemini-3.7-flash (HTTP 503), gemini-3.6-flash (success)
```

Do not hardcode the example model names.

---

## 9.2 ADD `-v` / `--version`

Add both:

- `-v`
- `--version`

The command should return the current UVT version without requiring the user to run the full `--help` output.

Recommended behavior:

```text
UVT 1.16.0
```

or:

```text
Universal Video Transcriber (UVT) 1.16.0
```

It should exit successfully after printing the version.

The existing:

- `-h`, `--help`
- `-l`, `--low-power`
- `-o`, `--open`
- `-r`, `--reset`
- `-p`, `--purge`
- `-c`, `--clear-cache`
- `--repair`

must continue to work.

---

## 9.3 CLI READABILITY / SPACING

Improve CLI formatting throughout.

Requirements:

- Add sensible blank-line spacing between major phases/sections.
- Avoid wall-of-text status output.
- Keep related status lines grouped.
- Preserve indentation when a long status/error line wraps.
- Wrapped continuation lines should align with the text body, not restart at column 0.
- Respect current terminal width where practical.
- Avoid enormous amounts of output merely to show activity.

Recommended implementation concept:

- central `print_status()` / wrapping helper;
- use `shutil.get_terminal_size()` with a safe fallback;
- use Python `textwrap` with matching `initial_indent` / `subsequent_indent`.

Example desired behavior:

```text
[WARNING] models/example returned HTTP 503. The service is currently
          overloaded. Retrying in 15 seconds...
```

rather than:

```text
[WARNING] models/example returned HTTP 503. The service is currently
overloaded. Retrying in 15 seconds...
```

---

## 9.4 VISIBLE BACKGROUND PROGRESS

The user noticed that some background operations make the CLI look frozen.

Every potentially slow phase should give concise visible feedback.

Important phases include:

- validating source/input
- resolving/inspecting the video source
- downloading/extracting media
- FFmpeg audio extraction
- loading the Whisper model
- transcription start
- transcription completion
- Google Fact Check query
- selected-provider model inventory lookup
- model filtering/ranking
- preferred usable model located
- request submission
- waiting for the AI response
- retry wait/backoff
- fallback model selection
- response received
- claim extraction
- research
- source retrieval
- report assembly
- report save
- notification

Do not spam a new line every second.

Desired UX concept:

```text
[MODEL] Discovering available Google / Gemini models...
[MODEL] Found 7 compatible fallback candidates.
[MODEL] Preferred candidate: models/...
[AI]    Sending analysis request...
[AI]    Waiting for model response...
[OK]    Response received from models/...
```

The user specifically wants confirmation that a usable model was located instead of the program appearing to hang.

---

## 9.5 URL PROVENANCE

The report must distinguish URLs by purpose.

At minimum:

- `Input URL:` — exact string supplied by the user.
- `Resolved/Canonical URL:` — human-facing canonical/platform URL if available and different.
- `Alternate URL(s):` — other equivalent human-facing share URLs if discovered and trustworthy.

Rules:

- Never discard/replace the input URL.
- De-duplicate identical URLs.
- Do not expose transient direct media/CDN URLs.
- Local files should use an appropriate `Source File:` field instead.
- If a redirect chain is relevant, preserve only useful human-facing endpoints.
- Report URL provenance should work across Facebook, Instagram, TikTok, YouTube, etc.

---

# 10. PROVIDER PARITY / RESILIENT MODEL SELECTION

The resiliency system built for Gemini must be generalized to every provider as far as each provider's API permits.

This does **not** mean assuming all providers have identical endpoints or error semantics.

Implement a common provider abstraction with provider-specific adapters.

For each provider:

1. Discover current available models dynamically when the provider exposes a model-list endpoint.
2. Filter to models that support the needed text/research capability.
3. Rank preferred models intentionally.
4. Maintain a tested fallback candidate list if dynamic discovery fails or the provider does not support discovery.
5. Avoid naive alphabetical "latest model" selection.
6. Submit to the preferred model.
7. Parse provider-specific errors.
8. Retry transient failures.
9. Respect `Retry-After` where supplied.
10. Fall back to the next compatible model when appropriate.
11. Do not model-hop to bypass an explicit content/safety block.
12. Record the model that actually produced output.
13. Expose meaningful CLI progress.
14. Keep partial-success/report preservation behavior.

### Provider-specific implementation must be researched at development time

The next chat should verify current official documentation for:

- OpenAI
- Anthropic
- Google Gemini
- Perplexity
- xAI
- DeepSeek
- Ollama/local behavior where relevant

Do not assume model names or API capabilities in this handoff are still current.

### HTTP/network handling design

Build a provider-neutral error classification layer where possible.

General categories:

**Usually non-retryable:**
- 400 invalid request
- 401 invalid authentication
- 403 permissions/policy
- explicit content/safety block

**Model fallback candidate:**
- 404 model missing/deprecated/unavailable, when the endpoint/request itself is otherwise valid

**Retry/backoff candidates:**
- 408 timeout
- temporary 409/competition-style errors if provider documentation says so
- 429 temporary rate limiting
- 500
- 502
- 503
- 504
- network timeout / temporary connection failure

For HTTP 429:

- parse provider error body;
- distinguish short-term rate limiting from hard quota/billing/project exhaustion where possible;
- respect `Retry-After`;
- retry temporary throttling;
- do not waste time repeatedly retrying a clearly exhausted daily/project quota;
- when appropriate, try another compatible model within the same selected provider.

Do not automatically switch to a different provider unless that becomes an explicit opt-in feature later.

---

# 11. REAL RESEARCH ENGINE REDESIGN

This is the main v1.16.0 feature.

The final architecture should be closer to:

```text
FULL TRANSCRIPT
      |
      v
CLAIM EXTRACTION
      |
      v
CLAIM NORMALIZATION / DEDUPLICATION
      |
      v
IMPORTANCE + VERIFIABILITY RANKING
      |
      v
RESEARCH EACH MATERIAL CLAIM
      |
      +-- Google Fact Check database
      +-- primary/official sources
      +-- current web sources
      +-- reputable secondary sources
      +-- corporate / SEC filings when appropriate
      +-- scientific / academic sources when appropriate
      +-- historical archives when appropriate
      |
      v
CROSS-CHECK EVIDENCE
      |
      v
VERDICT + CONFIDENCE + CONTEXT
      |
      v
RHETORIC / MANIPULATION ANALYSIS
      |
      v
SHAREABLE DEBUNK
      |
      v
FULL EVIDENCE-HEAVY REPORT + CITATIONS + TRANSCRIPT
```

---

## 11.1 PROCESS THE FULL TRANSCRIPT

Do not rely on `text[:3000]`.

Long transcripts should be chunked intelligently.

Requirements:

- preserve the full transcript;
- extract claims across the entire transcript;
- merge duplicate/repeated claims;
- maintain timestamps if timestamped Whisper output is introduced;
- avoid losing claims because they occur late in a long video.

---

## 11.2 CLAIM EXTRACTION

Extract discrete claims before researching.

Examples:

- "Person X was the first CEO of Company Y."
- "Company Y used to be Company Z."
- "Person A owned most of Company Y."
- "Person B owns System C."

For each claim, store structured data such as:

- unique claim ID
- normalized claim text
- original quote/paraphrase
- transcript location/timestamp if available
- entities
- claim type
- importance
- verifiability
- research queries
- eventual verdict
- confidence
- sources

---

## 11.3 GOOGLE FACT CHECK API

Keep Google Fact Check as one evidence source, but stop querying only the first ~200 characters of the full transcript.

Instead:

- query individual normalized claims;
- use multiple query formulations where useful;
- de-duplicate returned fact-check entries;
- record the publisher, claim review, rating, URL, date, etc.;
- treat "no database match" as **no database match**, not evidence that the claim is true or false.

---

## 11.4 LIVE / CURRENT RESEARCH

The system must perform actual source-grounded research when a claim needs verification.

Research should be provider-independent at the architecture level.

Possible approaches may include:

- native provider web/search grounding;
- a dedicated web/search service;
- provider research APIs;
- a shared retrieval layer feeding evidence into whichever LLM the user selected.

Choose the design after comparing current APIs.

Do not make Google/Gemini the only provider capable of proper research if a provider-neutral evidence layer can be built.

---

## 11.5 SOURCE QUALITY HIERARCHY

Prefer evidence in approximately this order, adjusted by claim type:

1. Primary official records
2. Government sources
3. Regulatory filings
4. Company/institution primary records
5. Peer-reviewed/scientific sources
6. Universities / recognized research institutions
7. Established high-quality news/reporting
8. Specialist reference sources
9. Independent fact-check organizations
10. Community/social sources as leads, not final proof unless the claim is specifically about community reaction

For political/conspiracy claims, avoid relying on one partisan source.

For scientific/medical claims, prioritize primary scientific/health authorities and peer-reviewed evidence.

---

## 11.6 CITATIONS

Every substantive researched finding should be traceable.

Report citations should include, where available:

- source title
- publisher/organization
- publication/update date
- direct URL
- what claim/evidence it supports

Citations should be clickable in Markdown.

Do not fabricate URLs or citations.

If sufficient evidence cannot be found, say so.

---

## 11.7 VERDICTS

Use nuanced verdicts rather than forcing everything into true/false.

Suggested vocabulary:

- TRUE
- MOSTLY TRUE
- MIXED
- MISLEADING
- MISSING CONTEXT
- UNSUPPORTED
- UNVERIFIABLE
- MOSTLY FALSE
- FALSE

Also provide a confidence level such as:

- High
- Medium
- Low

The confidence should reflect evidence quality/consistency, not just model confidence.

---

## 11.8 MANIPULATION / RHETORIC ANALYSIS

Add a dedicated section that explains *how* misleading content is constructed.

Possible flags include:

- guilt by association
- true fact embedded among false claims
- chronology compression
- unsupported causal connection
- coincidence presented as evidence
- appeal to secret/hidden knowledge
- "just asking questions" framing
- cherry-picking
- quote/context manipulation
- false equivalence
- moving between fact and insinuation
- emotionally loaded language

Only flag techniques that are actually present.

This section is particularly important because it helps explain why a conspiracy narrative can feel persuasive even when the links do not survive verification.

---

# 12. REPORT REDESIGN

Recommended v1.16 report structure:

```markdown
# UVT GENERATED REPORT

**Date:**
**Input URL:**
**Resolved/Canonical URL:**
**Alternate URL(s):**
**Provider:**
**Model:**
**Attempted Models:**
**Research Mode:**
**Transcript Model:**

---

## 1. Shareable Debunk

## 2. Overall Fact-Check TL;DR

## 3. Claim-by-Claim Findings

### Claim 1
**Verdict:**
**Confidence:**
**Claim:**
**Finding:**
**Evidence:**
**Sources:**

### Claim 2
...

## 4. What the Video Gets Right

## 5. Missing Context / Misleading Framing

## 6. Manipulation & Rhetoric Flags

## 7. Video Content TL;DR

## 8. Research Sources

## 9. Full Video Transcript
```

The exact numbering can be adjusted during implementation.

---

# 13. SHAREABLE DEBUNK SECTION

Add a concise section near the top specifically designed to be copied/shared.

Desired concept:

```text
OVERALL VERDICT: Mostly / Overwhelmingly False

The video links several unrelated people, companies, and historical events
to imply a hidden connection. Most of its central claims do not survive
basic documentary verification.

Strongest evidence:
1. ...
2. ...
3. ...

What the video gets right:
- ...

What it leaves out:
- ...

Sources:
- ...
- ...
```

This should be concise enough to send to another person while the rest of the report remains detailed.

---

# 14. MODEL / PROVIDER AUDIT TRAIL

Internally track enough metadata to explain what happened.

Recommended structured state:

- selected provider
- model inventory timestamp
- eligible models discovered
- models attempted
- attempt count
- failure status/error reason
- model that actually generated each stage
- research mechanism used
- token/cost metadata when APIs provide it
- whether the final report is:
  - complete
  - partial
  - transcript-only

The report should expose useful metadata without dumping noisy internal logs.

---

# 15. GITHUB REPOSITORY / VERSION CONTROL

The project has grown enough that source control should begin before major v1.16 work.

## 15.1 IMPORTANT FIRST STEP

Create a repository from the **exact v1.15.7 known-good baseline first**.

Tag that commit:

`v1.15.7`

Only then begin v1.16 development.

This creates a clean rollback point.

## 15.2 REPOSITORY NAME

No final repository name has been selected yet.

Reasonable candidates:

- `universal-video-transcriber`
- `uvt-quick-fact-check`

Ask the user before finalizing a public repository name.

## 15.3 VERSIONING

Continue current numbering with:

`v1.16.0`

unless the user explicitly decides to adopt a different versioning scheme.

Use Git tags/releases going forward.

Maintain:

- `CHANGELOG.md`
- release notes
- version constant
- script header version
- CLI `--version`

These should be updated together.

Avoid manually editing version strings in multiple unrelated places if a single source of truth can be introduced safely.

## 15.4 RECOMMENDED INITIAL REPO STRUCTURE

Do not over-refactor at the same time as the research-engine rewrite unless necessary.

A safe initial structure could be:

```text
universal-video-transcriber/
├── universal_video_transcriber.py
├── scripts/
│   └── UVT_Quick_Check.sh
├── docs/
│   └── architecture.md
├── tests/
├── samples/
├── README.md
├── CHANGELOG.md
├── .gitignore
└── LICENSE   # only after user chooses a license
```

A later release can modularize the Python script into a package.

My recommendation is:

- **first commit exact v1.15.7;**
- **then implement v1.16 while keeping the runtime architecture as stable as practical;**
- modularize only where it clearly improves testing/provider adapters/research logic.

## 15.5 NEVER COMMIT SECRETS

Current UVT configuration uses encrypted keys under:

`~/.config/uvt`

Relevant files include:

- `config.json`
- `.uvt_key`

Never commit:

- API keys
- encryption key
- live config
- private transcripts unless deliberately selected
- `.bak` files
- caches
- downloaded media
- Whisper model cache
- generated temporary files

Add appropriate `.gitignore` rules.

Generated reports should normally be ignored unless a deliberately sanitized sample is added.

---

# 16. ANDROID SHORTCUT

Current shortcut name:

`UVT_Quick_Check.sh`

Current Termux:Widget location:

`~/.shortcuts/UVT_Quick_Check.sh`

The shortcut currently works and must remain compatible.

The v1.16 handoff/new chat should inspect the actual shortcut before changing CLI behavior.

If the user has not yet uploaded it, ask them to upload it before changing shortcut-related behavior.

Do not require the user to recreate their Android widget unnecessarily.

---

# 17. CURRENT SUCCESS / PARTIAL-SUCCESS BEHAVIOR TO PRESERVE

Preserve these behaviors:

### Full success

- transcript generated
- AI/research analysis generated
- report saved
- Android notification says **UVT Complete**

### Partial success

If transcription succeeds but AI/research fails:

- do **not** discard the transcript;
- write the report anyway;
- explicitly state analysis failure;
- Android notification says **UVT Partial Success**.

This was added during the v1.15 fixes and should not regress.

---

# 18. PROVIDER FAILOVER SAFETY RULES

Do not interpret "fallback" as permission to evade provider safeguards.

If a provider returns an explicit:

- safety block
- policy block
- prohibited-content response

surface that meaningfully.

Do not repeatedly switch models solely to bypass the block.

Capacity/rate/model-availability errors are different and may be retried/fallen back normally.

---

# 19. DEPENDENCY / BOOTSTRAP IMPROVEMENTS FOR v1.16

Keep the current self-repair concept but make health reporting clearer.

Suggested checks:

- command exists:
  - `ffmpeg`
  - `ffprobe`
  - `yt-dlp`
- Python imports:
  - `whisper`
  - `torch`
  - `numpy`
  - `tiktoken`
  - `tqdm`
  - `more_itertools`
- Termux-specific handling:
  - keep native Termux NumPy/PyTorch
  - keep existing Numba workaround unless a tested replacement is found

On startup:

- distinguish missing package from broken import;
- display what will be repaired before doing expensive work;
- avoid reinstalling healthy dependencies every run;
- provide concise success/failure status.

Potential future command:

`uvt --doctor`

This is **not yet a mandatory v1.16 requirement** but is a strong recommendation.

---

# 20. TESTING / ACCEPTANCE CRITERIA FOR v1.16.0

Do not call v1.16.0 complete until the following are tested.

## CLI

- `uvt -v` prints version and exits 0.
- `uvt --version` prints version and exits 0.
- `uvt --help` still works.
- interactive menu still works.
- direct URL argument still works.
- existing Android shortcut still works.
- wrapped CLI output preserves indentation.

## Source handling

Test at least:

- Facebook share URL
- YouTube URL
- one Instagram or TikTok source if accessible
- local video file

Verify:

- original input URL is preserved;
- canonical/resolved URL does not overwrite input URL;
- alternate equivalent URL handling is de-duplicated.

## Transcription

- FFmpeg extraction works.
- Whisper works on Termux/Python 3.14.
- transcript survives AI/research failure.
- long transcript is not silently truncated from fact-check coverage.

## Provider selection

For every available configured provider:

- model discovery/listing if supported
- capability filtering
- preferred model selection
- visible "usable model found" feedback
- transient retry
- fallback model
- model-used metadata
- useful error diagnostics
- partial success behavior

Test provider-specific parsers with synthetic fixtures for:

- 200 normal text
- 200 empty content
- 400
- 401
- 403
- 404 model unavailable
- 429 temporary rate limit
- 429 hard quota
- 500
- 502
- 503
- 504
- timeout
- safety/content block

## Research

Use a test video with:

- obvious true claims
- obvious false claims
- partly true/misleading claims
- a claim with little/no evidence
- claims near the end of the transcript

Verify:

- claims are extracted from the whole transcript;
- each important claim is researched independently;
- sources are real and clickable;
- no source is fabricated;
- "no evidence found" is not automatically converted into "false";
- primary sources are preferred when available;
- verdict and confidence are supported by evidence;
- rhetoric/manipulation flags are evidence-based.

## Report

Verify top metadata includes:

- date
- original/input source
- any canonical/alternate source
- provider
- `Model:`

Verify:

- Shareable Debunk exists
- full detailed findings exist
- citations exist
- full transcript exists
- model metadata is correct
- failed attempted models are not misrepresented as report-generating models

---

# 21. SAMPLE REPORT / TORTURE TEST

The successful test video is a good v1.16 research-engine regression sample because its transcript contains a chain of claims involving:

- Anthony Fauci
- Moderna
- Bill Gates
- IG Farben
- George Soros
- Jeffrey Epstein
- pandemic simulations
- Ghislaine/Isabel/Robert Maxwell
- AMBER Alerts
- textbook/scientific publishing

The rhetorical structure mixes:

- false factual claims
- some true historical details
- association chains
- insinuation
- coincidence-as-evidence framing

This makes it an excellent test for:

- claim extraction
- source grounding
- nuanced verdicts
- "what is actually true" section
- manipulation/rhetoric detection
- a concise shareable debunk

Successful v1.15.7 report filename:

`UVT_Report_0825_233406.md`

Known SHA-256 of that sample in the handoff session:

`76069a73dd8a4272538956c1214940f0041ace828b9333e272ab0ef1674ab637`

---

# 22. IMPORTANT DO-NOT-REGRESS LIST

Do not accidentally remove or break:

- Termux support
- Android home-screen shortcut
- interactive CLI menu
- direct URL CLI mode
- local file mode
- encrypted provider key storage
- Google Fact Check API support
- Whisper local transcription
- Termux-specific multiprocessing patches
- Termux Numba workaround
- Termux-native NumPy/PyTorch strategy
- FFmpeg extraction
- `yt-dlp`
- low-power mode
- open-report option
- reset option
- purge transcripts option
- clear-cache option
- repair option
- partial-success report preservation
- Termux wake lock handling
- Android completion notifications
- provider menu
- no-AI / Skip Fact-Check option

---

# 23. RECOMMENDED IMPLEMENTATION ORDER IN THE NEW CHAT

Do not attempt all changes in one giant untested edit.

Recommended sequence:

### Phase 0 — Repository baseline

1. Inspect v1.15.7.
2. Inspect shortcut.
3. Create Git repository.
4. Commit exact known-good baseline.
5. Tag `v1.15.7`.
6. Create v1.16 development branch.

### Phase 1 — Non-invasive UX/version improvements

1. Add single-source version handling.
2. Add `-v` / `--version`.
3. Add CLI wrapping/spacing helpers.
4. Add structured progress/status helper.
5. Add report `Provider:` / `Model:` metadata.
6. Add URL provenance fields.

Test before proceeding.

### Phase 2 — Provider abstraction

1. Define common provider adapter interface.
2. Move Gemini resilience into adapter-compatible logic.
3. Add equivalent current logic for OpenAI.
4. Anthropic.
5. Perplexity.
6. xAI.
7. DeepSeek.
8. Local/Ollama.
9. Unit-test error parsers and fallback selection.

Test before proceeding.

### Phase 3 — Research engine

1. Full-transcript claim extraction.
2. Claim normalization/deduplication.
3. Google Fact Check per-claim queries.
4. Source retrieval layer.
5. Evidence ranking.
6. Claim-level research.
7. Citation normalization.
8. Verdict/confidence generation.
9. rhetoric/manipulation analysis.

Test before proceeding.

### Phase 4 — Report redesign

1. Shareable Debunk.
2. claim-by-claim evidence.
3. citations.
4. URL provenance.
5. model/provider audit metadata.
6. complete transcript.

### Phase 5 — Regression testing and release

1. Run test matrix.
2. Validate Android shortcut.
3. Validate multiple platforms/providers.
4. Update README.
5. Update CHANGELOG.
6. Tag/release `v1.16.0`.

---

# 24. FILES THE USER SHOULD PROVIDE TO THE NEW CHAT

Strongly recommended attachments:

1. `UVT_v1.16.0_Development_Handoff.md` — this file.
2. `universal_video_transcriber_v1.15.7.py` — known-good baseline.
3. `UVT_Quick_Check.sh` — actual current Termux:Widget launcher.
4. `UVT_Report_0825_233406.md` — successful sample report.
5. Optionally the v1.15.4–v1.15.6 backups if historical diffing is useful.

The current shortcut can be copied from Termux for upload with something like:

```bash
cp ~/.shortcuts/UVT_Quick_Check.sh ~/storage/downloads/UVT_Quick_Check.sh
```

Do not include private API configuration files or encryption keys.

---

# 25. USER PREFERENCES FOR THIS DEVELOPMENT WORK

Keep the workflow practical for an Android/Termux power user.

When providing code:

- provide the code visibly in-chat;
- also provide a downloadable full script;
- do not use placeholders in complete scripts;
- keep CLI output readable;
- explain behavior clearly;
- preserve the one-tap Android experience.

Do not replace a working Termux-native solution with a theoretically cleaner desktop-Linux design that breaks Android usability.

---

# 26. NEXT-CHAT GOAL

The next chat should begin by reviewing this handoff and the v1.15.7 source, then producing a **v1.16.0 implementation plan/repository plan before editing code**.

The first code change should only begin after the baseline is safely preserved in version control.

The intended outcome of v1.16.0 is:

> UVT should remain a reliable one-tap Android video transcriber, but its fact-checking layer should evolve from "ask an LLM what it knows" into a resilient, multi-provider, source-grounded research system that explains exactly what it checked, what evidence it found, which model generated the report, and why each conclusion is justified.

