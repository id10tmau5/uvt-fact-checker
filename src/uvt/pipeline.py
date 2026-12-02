# ==============================================================================
#  Script Name      : pipeline.py
#  Author           : Rocky Cooper (id10tmau5)
#  Version          : 2.1.0
#  Description      : Runs one complete job (source -> audio -> transcript ->
#                     research -> report -> notification) for both the CLI and
#                     the web UI, and owns the exit-code contract. A failed
#                     analysis never loses the transcript: the report is still
#                     written and flagged as a partial success.
#  Requirements     : Python 3.10+
#  Associated Files : media.py, transcribe.py, research.py, report.py, notify.py
# ==============================================================================
"""End-to-end job orchestration."""

import os
import shutil
import time

from . import console, env, media, net, notify, progress, providers, report, settings as settings_mod, transcribe
from .exitcodes import EXIT_INTERRUPTED, EXIT_OK, EXIT_PARTIAL, EXIT_SOURCE, EXIT_TRANSCRIBE
from .research import MODE_LABELS, ResearchEngine



class JobOptions:
    """Everything one job needs to know."""

    def __init__(self, source, provider_id="none", whisper_model="base", language="", auto_open=False,
                 analysis_blocker=""):
        self.source = source
        self.provider_id = provider_id or "none"
        self.whisper_model = whisper_model
        self.language = language
        self.auto_open = auto_open
        self.analysis_blocker = analysis_blocker    # set when keys are unreadable


class JobResult:
    """The outcome of one job."""

    def __init__(self, exit_code, status, message, report_path="", export_path=""):
        self.exit_code = exit_code
        self.status = status
        self.message = message
        self.report_path = report_path
        self.export_path = export_path


def _fail(code, title, message):
    """Report a fatal job failure on the console and as a notification."""
    console.error(message)
    notify.notify(title, message[:200])
    return JobResult(code, "failed", message)


def save_report(text, title):
    """Write the report to the output folder and return its path."""
    folder = env.ensure_dir(env.output_dir())
    name = report.report_filename(title)
    path = os.path.join(folder, name)
    counter = 2
    while os.path.exists(path):
        path = os.path.join(folder, name[:-3] + "_%d.md" % counter)
        counter += 1
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    return path


def export_report(path, settings):
    """Copy the report to shared storage (if configured); return the copy's path."""
    folder = settings_mod.resolve_export_dir(settings)
    if not folder:
        return ""
    try:
        os.makedirs(folder, exist_ok=True)
        target = os.path.join(folder, os.path.basename(path))
        shutil.copy2(path, target)
        return target
    except OSError as exc:
        console.warn("The report could not be copied to %s (%s)." % (folder, exc))
        return ""


def run_analysis(options, settings, keystore, transcript, segments=None):
    """Run the research engine. Return (research, audit, mode_label, failure_note)."""
    if options.analysis_blocker:
        return None, {}, "", "**AI analysis did not run.** %s The transcript was still generated." % options.analysis_blocker
    provider = providers.build(options.provider_id, keystore, settings)
    if provider.needs_key and not provider.api_key:
        note = "No API key is saved for %s. Add one with `uvt --keys`." % provider.label
        console.error(note)
        return None, provider.audit(), "", "**AI analysis did not run.** %s The transcript was still generated." % note
    engine = None
    try:
        engine = ResearchEngine(provider, settings, keystore)
        research = engine.run(transcript, segments)
        return research, provider.audit(), research["mode_label"], ""
    except providers.AllModelsFailed as exc:
        reason = str(exc.last_error or exc)
        kind = getattr(exc.last_error, "kind", "")
    except net.ApiError as exc:
        reason = str(exc)
        kind = exc.kind
    except Exception as exc:    # the transcript must survive any analysis bug
        console.debug_exception("research")
        reason = "%s: %s" % (exc.__class__.__name__, exc)
        kind = ""
    hints = {
        net.AUTH: " Check the API key and that the API is enabled for it (`uvt --keys`).",
        net.BLOCKED: " The provider declined this content; UVT does not switch models to get around a safety block.",
        net.QUOTA: " The account's quota or credit is exhausted.",
    }
    console.error("AI analysis failed: %s" % reason)
    note = "**AI fact-check failed.** %s%s The transcript was still generated." % (reason, hints.get(kind, ""))
    mode_label = MODE_LABELS.get(engine.mode, "") if engine else ""
    return None, provider.audit(), mode_label, note


def run_job(options, settings, keystore):
    """Run one job from start to finish and return a JobResult."""
    started = time.time()
    job_dir = None
    locked = notify.wake_lock(True)
    if locked:
        console.info("Wake lock engaged so Android keeps working with the screen off.")
    try:
        media.clean_stale_jobs()
        console.section("Source")
        progress.phase("source", progress.RUNNING)
        try:
            job_dir = media.new_job_dir()
            audio_path, provenance = media.get_audio(options.source, job_dir)
        except media.SourceError as exc:
            progress.phase("source", progress.FAILED, str(exc)[:200])
            return _fail(EXIT_SOURCE, "UVT Failed", str(exc))
        progress.stat(title=provenance.get("title") or "", duration=provenance.get("duration") or "")
        progress.phase("source", progress.DONE, provenance.get("uploader") or "")

        console.section("Transcription")
        progress.phase("transcribe", progress.RUNNING, "Whisper %s" % options.whisper_model)
        try:
            spoken = transcribe.transcribe(audio_path, options.whisper_model, options.language, int(settings.get("threads") or 0))
        except transcribe.TranscriptionError as exc:
            progress.phase("transcribe", progress.FAILED, str(exc)[:200])
            return _fail(EXIT_TRANSCRIBE, "UVT Failed", str(exc))
        words = len(spoken["text"].split())
        progress.stat(words=words)
        progress.phase("transcribe", progress.DONE, "%d words, language %s" % (words, spoken.get("language") or "?"))

        research, audit, mode_label, failure_note = None, {}, "", ""
        if options.provider_id == "none":
            for name in ("claims", "review", "factchecks", "research", "summary"):
                progress.phase(name, progress.SKIPPED, "no AI provider")
        else:
            console.section("Fact-check research")
            research, audit, mode_label, failure_note = run_analysis(options, settings, keystore, spoken["text"], spoken["segments"])
            if research is None:
                for name in ("claims", "review", "factchecks", "research", "summary"):
                    progress.phase(name, progress.FAILED, "analysis did not run")
        analysis_failed = options.provider_id != "none" and research is None
        # Some claims or the summary failed: the report is useful but must not be called complete.
        analysis_incomplete = research is not None and bool(research.get("incomplete"))

        console.section("Report")
        if research is not None and not analysis_incomplete:
            status = report.STATUS_COMPLETE
        elif analysis_failed or analysis_incomplete:
            status = report.STATUS_PARTIAL
        else:
            status = report.STATUS_TRANSCRIPT_ONLY
        meta = {
            "date": time.strftime("%Y-%m-%d %H:%M:%S"),
            "source": provenance,
            "audit": audit,
            "research_mode": mode_label,
            "whisper_model": spoken["model"],
            "language": spoken["language"],
            "status": status,
        }
        progress.phase("report", progress.RUNNING)
        console.status("REPORT", "Assembling the report...")
        text = report.build_report(meta, research, spoken["text"], spoken["segments"], failure_note)
        path = save_report(text, provenance.get("title"))
        console.ok("Report saved: %s" % path)
        exported = export_report(path, settings)
        if exported:
            console.ok("Copy for other apps: %s" % exported)

        name = os.path.basename(path)
        if analysis_failed:
            title, body, code = "UVT Partial Success", "Transcript saved, but AI analysis failed: %s" % name, EXIT_PARTIAL
        elif analysis_incomplete:
            title, body, code = "UVT Partial Success", "Report saved, but parts of the analysis failed: %s" % name, EXIT_PARTIAL
        else:
            title, body, code = "UVT Complete", "Report saved: %s" % name, EXIT_OK
        progress.phase("report", progress.DONE if code == EXIT_OK else progress.WARN, name)
        notify.notify(title, body, exported or path)
        console.status("DONE", "%s in %s." % (title, console.format_elapsed(time.time() - started)))
        if options.auto_open:
            notify.open_report(exported or path, share=env.IS_TERMUX)
        return JobResult(code, status, body, path, exported)
    except progress.Cancelled:
        progress.disarm()          # the clean-up below prints status lines; they must not raise again
        console.warn("The check was cancelled.")
        return JobResult(EXIT_INTERRUPTED, "cancelled", "The check was cancelled.")
    finally:
        media.remove_job_dir(job_dir)
        if locked:
            notify.wake_lock(False)
            console.info("Wake lock released.")
