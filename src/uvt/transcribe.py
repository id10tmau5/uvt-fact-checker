# ==============================================================================
#  Script Name      : transcribe.py
#  Author           : Rocky Cooper (id10tmau5)
#  Version          : 2.1.0
#  Description      : Local speech-to-text with OpenAI Whisper. Keeps the
#                     Termux single-thread safeguard, but only on Termux; other
#                     platforms use all cores (and a GPU when PyTorch sees one).
#  Requirements     : Python 3.10+, openai-whisper, torch, ffmpeg
#  Associated Files : ~/.cache/whisper (model cache)
# ==============================================================================
"""Whisper transcription."""

from . import console, env


class TranscriptionError(Exception):
    """Raised when Whisper cannot produce a transcript; message is user-facing."""


def transcribe(audio_path, model_size="base", language="", threads=0):
    """Transcribe audio and return {'text', 'segments', 'language', 'model'}.

    segments is a list of {'start', 'end', 'text'} used for timestamps.
    """
    console.status("WHISPER", "Loading the speech model '%s' (first use downloads it)..." % model_size)
    try:
        import torch
        import whisper
    except Exception as exc:
        raise TranscriptionError("Whisper/PyTorch could not be loaded (%s). Run 'uvt --doctor'." % exc)
    try:
        if env.IS_TERMUX:
            # Unchanged from v1: more than one thread deadlocks native code on Android.
            torch.set_num_threads(1)
        elif threads and threads > 0:
            torch.set_num_threads(int(threads))
        use_gpu = bool(torch.cuda.is_available()) and not env.IS_TERMUX
        model = whisper.load_model(model_size, device="cuda" if use_gpu else "cpu", download_root=env.whisper_cache_dir())
    except Exception as exc:
        raise TranscriptionError(
            "The Whisper model '%s' could not be loaded (%s). If the download was interrupted, "
            "run 'uvt --clear-cache' and try again." % (model_size, exc)
        )
    options = {"fp16": use_gpu, "verbose": None}
    if language:
        options["language"] = language
    try:
        with console.Ticker("WHISPER", "Transcribing audio on this device"):
            result = model.transcribe(audio_path, **options)
    except Exception as exc:
        raise TranscriptionError("Transcription failed: %s" % exc)
    text = str(result.get("text") or "").strip()
    if not text:
        raise TranscriptionError("Whisper found no speech in this video.")
    segments = []
    for segment in result.get("segments") or []:
        try:
            segments.append({"start": float(segment["start"]), "end": float(segment["end"]), "text": str(segment["text"]).strip()})
        except (KeyError, TypeError, ValueError):
            continue
    console.ok("Transcription complete (%d words)." % len(text.split()))
    return {"text": text, "segments": segments, "language": str(result.get("language") or language or ""), "model": model_size}
