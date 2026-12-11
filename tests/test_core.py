# ==============================================================================
#  Script Name      : test_core.py
#  Author           : Rocky Cooper (id10tmau5)
#  Version          : 2.1.1
#  Description      : Tests for the small core modules: console.py (wrapping),
#                     settings.py, keystore.py (encryption, permissions, v1
#                     migration, passphrase mode), media.py (input parsing,
#                     URL provenance, job folders, ffmpeg extraction),
#                     report.py, deps.py and termux_patches.py.
#  Requirements     : Python 3.10+, ffmpeg, cryptography
#  Associated Files : src/uvt/console.py, settings.py, keystore.py, media.py,
#                     report.py, deps.py, termux_patches.py
# ==============================================================================
"""Tests for console, settings, keystore, media, report, deps and Termux patches."""

import json
import os
import pathlib
import stat
import subprocess
import sys
import time
import unittest

import helpers
from uvt import console, deps, env, keystore, media, report, settings as settings_mod


class ConsoleTests(unittest.TestCase):
    def test_wrapped_lines_keep_a_hanging_indent(self):
        text = console.format_status("WARNING", "models/example returned HTTP 503. The service is currently overloaded. Retrying in 15 seconds...", width=60)
        lines = text.split("\n")
        self.assertGreater(len(lines), 1)
        self.assertTrue(lines[0].startswith("[WARNING]  models/example"))
        for line in lines[1:]:
            self.assertTrue(line.startswith(" " * console.TAG_WIDTH) and not line.startswith(" " * (console.TAG_WIDTH + 1)), repr(line))
            self.assertLessEqual(len(line), 60)

    def test_timer_comes_first_so_narrow_screens_still_show_it(self):
        ticker = console.Ticker("AI", "Claim extraction: waiting for models/gemini-3.8-flash", limit=120)
        self.assertEqual(ticker.timer_text(45), "0:45 elapsed, times out in 1:15")
        self.assertEqual(ticker.timer_text(500), "8:20 elapsed, times out in 0:00")
        self.assertEqual(console.Ticker("WHISPER", "Transcribing").timer_text(61), "1:01 elapsed")
        line = ("[AI]".ljust(console.TAG_WIDTH) + ticker.timer_text(45) + " | " + ticker.label)[:59]     # a 60-column phone
        self.assertIn("times out in 1:15", line)

    def test_countdown_waits_and_returns(self):
        started = time.time()
        console.countdown("WAIT", "Retrying", 1)
        self.assertGreaterEqual(time.time() - started, 0.9)
        console.countdown("WAIT", "Retrying", 0)

    def test_long_tags_still_get_a_space(self):
        self.assertTrue(console.format_status("RESEARCH", "x").startswith("[RESEARCH] x"))

    def test_elapsed_format(self):
        self.assertEqual(console.format_elapsed(65), "1:05")
        self.assertEqual(console.format_elapsed(3725), "1:02:05")


class SettingsTests(helpers.IsolatedCase):
    def test_defaults_roundtrip_and_validation(self):
        data = settings_mod.load()
        self.assertEqual(data["whisper_model"], "base")
        settings_mod.set_value(data, "quality", "best")
        settings_mod.set_value(data, "fetch_pages", "no")
        settings_mod.set_value(data, "models.local", "qwen3")
        settings_mod.set_value(data, "searxng_url", "https://s.example/")
        settings_mod.save(data)
        loaded = settings_mod.load()
        self.assertEqual((loaded["quality"], loaded["fetch_pages"], loaded["models"], loaded["searxng_url"]),
                         ("best", False, {"local": "qwen3"}, "https://s.example"))
        for key, value in (("quality", "ultra"), ("max_claims", 0), ("max_claims", "x"), ("nope", 1), ("searxng_url", "ftp://x"), ("nope.sub", 1)):
            with self.assertRaises((ValueError, TypeError)):
                settings_mod.set_value(data, key, value)

    def test_corrupt_file_falls_back_to_defaults(self):
        env.ensure_private_dir(env.config_dir())
        with open(settings_mod.settings_path(), "w") as handle:
            handle.write("{not json")
        self.assertEqual(settings_mod.load()["quality"], "balanced")
        with open(settings_mod.settings_path(), "w") as handle:
            json.dump({"quality": "nonsense", "max_claims": 5, "unknown": 1}, handle)
        loaded = settings_mod.load()
        self.assertEqual((loaded["quality"], loaded["max_claims"]), ("balanced", 5))

    def test_export_dir_resolution(self):
        self.assertEqual(settings_mod.resolve_export_dir({"export_dir": ""}), "")
        self.assertEqual(settings_mod.resolve_export_dir({"export_dir": "/tmp/x"}), "/tmp/x")
        self.assertEqual(settings_mod.resolve_export_dir({"export_dir": "auto"}), "")      # not Termux here


class KeystoreTests(helpers.IsolatedCase):
    def test_roundtrip_is_encrypted_and_private(self):
        store = keystore.Keystore()
        store.set("openai", "sk-secret-value")
        raw = helpers.read_text(keystore.secrets_path())
        self.assertNotIn("sk-secret-value", raw)
        self.assertEqual(keystore.Keystore().get("openai"), "sk-secret-value")
        for path in (keystore.secrets_path(), keystore.key_file_path()):
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600, path)
        self.assertEqual(stat.S_IMODE(os.stat(env.config_dir()).st_mode), 0o700)
        self.assertTrue(store.delete("openai"))
        self.assertFalse(keystore.Keystore().has("openai"))
        with self.assertRaises(keystore.KeystoreError):
            store.set("openai", "   ")

    def test_env_override(self):
        os.environ["UVT_KEY_OPENAI"] = "from-env"
        self.assertEqual(keystore.Keystore().get("openai"), "from-env")

    def test_v1_config_is_migrated(self):
        from cryptography.fernet import Fernet

        env.ensure_private_dir(env.config_dir())
        key = Fernet.generate_key()
        with open(keystore.key_file_path(), "wb") as handle:
            handle.write(key)
        cipher = Fernet(key)
        legacy = {"Google / Gemini": "AIza-old", "Google_FactCheck_Key": "fc-old", "Custom / Local": "none", "OpenAI / ChatGPT": ""}
        with open(keystore.legacy_config_path(), "w") as handle:
            json.dump({name: cipher.encrypt(value.encode()).decode() for name, value in legacy.items()}, handle)
        store = keystore.Keystore()
        self.assertTrue(store.migrated)
        self.assertEqual(store.names(), ["gemini", "google_factcheck"])       # 'none' and blank entries are dropped
        self.assertEqual(store.get("gemini"), "AIza-old")
        self.assertTrue(os.path.exists(keystore.legacy_config_path()))        # the v1 file is left untouched
        self.assertFalse(keystore.Keystore().migrated)                         # second start reads secrets.json

    def test_mismatched_key_file_is_reported_not_hidden(self):
        from cryptography.fernet import Fernet

        keystore.Keystore().set("gemini", "value")
        with open(keystore.key_file_path(), "wb") as handle:
            handle.write(Fernet.generate_key())
        with self.assertRaises(keystore.KeystoreError) as caught:
            keystore.Keystore()
        self.assertIn("could not be decrypted", str(caught.exception))

    def test_passphrase_mode(self):
        store = keystore.Keystore()
        store.set("gemini", "value")
        with self.assertRaises(keystore.KeystoreError):
            store.enable_passphrase("short")
        store.enable_passphrase("correct horse battery")
        self.assertFalse(os.path.exists(keystore.key_file_path()))
        with self.assertRaises(keystore.PassphraseRequired):
            keystore.Keystore()
        with self.assertRaises(keystore.KeystoreError):
            keystore.Keystore(passphrase="wrong passphrase")
        reopened = keystore.Keystore(passphrase="correct horse battery")
        self.assertEqual(reopened.get("gemini"), "value")
        reopened.disable_passphrase()
        self.assertEqual(keystore.Keystore().get("gemini"), "value")


class MediaTests(helpers.IsolatedCase):
    def test_extract_source(self):
        self.assertEqual(media.extract_source("  https://youtu.be/abc \n"), ("url", "https://youtu.be/abc"))
        self.assertEqual(media.extract_source("Check this out! https://www.facebook.com/share/r/Ex4mpleR33l/ wow"),
                         ("url", "https://www.facebook.com/share/r/Ex4mpleR33l/"))
        self.assertEqual(media.extract_source('"https://example.org/v?id=1&t=2".'), ("url", "https://example.org/v?id=1&t=2"))
        path = os.path.join(self.home, "my video.mp4")
        open(path, "w").close()
        self.assertEqual(media.extract_source(path), ("file", path))
        self.assertEqual(media.extract_source(pathlib.Path(path).as_uri()), ("file", path))   # file:///... on POSIX, file:///C:/... on Windows
        for bad in ("", "   ", "not a url", "/no/such/file.mp4"):
            with self.assertRaises(media.SourceError):
                media.extract_source(bad)

    def test_provenance_keeps_input_and_hides_cdn_links(self):
        info = {"webpage_url": "https://www.facebook.com/reel/123", "original_url": "https://www.facebook.com/share/r/Ex4mpleR33l/",
                "url": "https://video.fbcdn.net/v/secret.mp4?token=1", "title": "T"}
        prov = media.build_provenance("https://www.facebook.com/share/r/Ex4mpleR33l/", info)
        self.assertEqual(prov["input"], "https://www.facebook.com/share/r/Ex4mpleR33l/")
        self.assertEqual(prov["canonical"], "https://www.facebook.com/reel/123")
        self.assertEqual(prov["alternates"], [])                                # the same URL is never listed twice
        prov = media.build_provenance("https://fb.watch/x", info)
        self.assertEqual(prov["alternates"], ["https://www.facebook.com/share/r/Ex4mpleR33l/"])
        prov = media.build_provenance("https://a.example/v", {"webpage_url": "https://video.fbcdn.net/v/x.mp4"})
        self.assertEqual((prov["canonical"], prov["alternates"]), ("", []))
        self.assertFalse(media.is_human_url("https://rr1.googlevideo.com/videoplayback?x=1"))

    def test_titles_are_cleaned(self):
        raw = ("63K views \u00b7 28K reactions | Moderna, IG Farben and the Maxwell Publishing Links! \u2b07\ufe0fWATCH THE WHOLE SHOW\u2b07\ufe0f\n"
               "https://www.youtube.com/live/BPjKDzOSfWs\n@drphil @foxnews #share | Peter Giouzelis")
        title = media.clean_title(raw, "Peter Giouzelis")
        self.assertTrue(title.startswith("Moderna, IG Farben and the Maxwell Publishing Links!"), title)
        self.assertNotIn("views", title)
        self.assertNotIn("http", title)
        self.assertNotIn("Peter Giouzelis", title)
        self.assertEqual(report.report_filename(title)[22:], "Moderna-IG-Farben-and-the-Maxwell-Publis.md")
        self.assertEqual(media.clean_title("A normal YouTube title", "Channel"), "A normal YouTube title")
        self.assertEqual(media.clean_title(None), "")
        self.assertLessEqual(len(media.clean_title("word " * 100)), 120)

    def test_job_dirs_are_isolated_and_stale_ones_cleaned(self):
        first, second = media.new_job_dir(), media.new_job_dir()
        self.assertNotEqual(first, second)
        open(os.path.join(first, "audio.mp3"), "w").close()
        old = time.time() - 2 * 24 * 3600
        os.utime(second, (old, old))
        self.assertEqual(media.clean_stale_jobs(), 1)
        self.assertTrue(os.path.exists(os.path.join(first, "audio.mp3")))       # a running job's audio survives
        media.remove_job_dir(first)
        self.assertFalse(os.path.exists(first))

    def test_local_audio_extraction(self):
        source = helpers.make_tone(os.path.join(self.home, "clip.mp4"))
        job = media.new_job_dir()
        audio, prov = media.get_audio(source, job)
        self.assertTrue(audio.endswith(".wav") and os.path.getsize(audio) > 1024)
        probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=sample_rate,channels", "-of", "csv=p=0", audio],
                               capture_output=True, text=True).stdout.strip()
        self.assertEqual(probe, "16000,1")
        self.assertEqual((prov["kind"], prov["title"]), ("file", "clip"))

    def test_file_without_audio_gives_a_clear_error(self):
        bad = os.path.join(self.home, "notes.txt")
        with open(bad, "w") as handle:
            handle.write("not media")
        with self.assertRaises(media.SourceError) as caught:
            media.get_audio(bad, media.new_job_dir())
        self.assertIn("ffmpeg could not extract audio", str(caught.exception))


class UrlTidyTests(unittest.TestCase):
    def test_redirect_markers_and_mobile_hosts_are_removed(self):
        self.assertEqual(media.tidy_url("https://m.facebook.com/watch/?v=132&_rdr"), "https://www.facebook.com/watch/?v=132")
        self.assertEqual(media.tidy_url("https://youtu.be/abc?t=3"), "https://youtu.be/abc?t=3")
        self.assertEqual(media.tidy_url(None), "")
        self.assertEqual(media.build_provenance("https://fb.watch/x", {"webpage_url": "https://m.facebook.com/watch/?v=1&_rdr"})["canonical"],
                         "https://www.facebook.com/watch/?v=1")


class ReportTests(unittest.TestCase):
    META = {"date": "2026-11-13 12:00:00", "whisper_model": "base", "language": "en", "status": "complete",
            "source": {"kind": "url", "input": "https://fb.com/share/1", "canonical": "https://fb.com/reel/9", "alternates": [], "title": "A [title]"},
            "audit": {"provider": "Google / Gemini", "models_used": ["models/gemini-3.6-flash"],
                      "attempts": [{"model": "models/gemini-3.7-flash", "outcome": "HTTP 503", "count": 3},
                                   {"model": "models/gemini-3.6-flash", "outcome": "success", "count": 1}]},
            "research_mode": "Provider web search"}

    def test_metadata_block(self):
        text = report.build_report(self.META, None, "Hello world.", [], "**AI fact-check failed.** boom")
        self.assertIn("- **Input URL:** https://fb.com/share/1\n- **Resolved/Canonical URL:** https://fb.com/reel/9", text)
        self.assertIn("- **Model:** gemini-3.6-flash\n", text)                   # only the model that answered
        self.assertIn("- **Attempted Models:** gemini-3.7-flash (HTTP 503 x3), gemini-3.6-flash (success)", text)
        self.assertIn("- **Title:** A \\[title\\]", text)
        self.assertIn("## Analysis Status", text)
        self.assertIn("## Full Video Transcript\n\nHello world.", text)
        self.assertNotIn("## 4.", text)                                           # no orphaned section number

    def test_local_file_and_skipped_ai(self):
        meta = {"date": "d", "source": {"kind": "file", "input": "/sdcard/v.mp4"}, "audit": {}, "status": "transcript-only", "whisper_model": "tiny"}
        text = report.build_report(meta, None, "Hi.", [])
        self.assertIn("- **Source File:** `/sdcard/v.mp4`", text)
        self.assertIn("- **Provider:** none (AI analysis skipped)", text)
        self.assertNotIn("Input URL", text)

    def test_filename_and_timestamps(self):
        name = report.report_filename("Crazy: Moderna / Fauci?!", time.struct_time((2026, 11, 13, 16, 44, 0, 4, 317, 0)))
        self.assertEqual(name, "UVT_2026-11-13_164400_Crazy-Moderna-Fauci.md")
        self.assertEqual(report.report_filename("", time.struct_time((2026, 1, 2, 3, 4, 5, 4, 2, 0))), "UVT_2026-01-02_030405.md")
        segments = [{"start": 0, "end": 30, "text": "a"}, {"start": 30, "end": 50, "text": "b"}, {"start": 3700, "end": 3710, "text": "c"}]
        self.assertEqual(report.transcript_paragraphs(segments, "abc"), ["**[0:00]** a b", "**[1:01:40]** c"])


class DepsTests(unittest.TestCase):
    def test_check_reports_commands_and_modules(self):
        results = {item["name"]: item for item in deps.check(deep=True)}
        self.assertTrue(results["ffmpeg"]["ok"])
        self.assertTrue(results["cryptography"]["ok"])
        self.assertIn("imports OK", results["cryptography"]["detail"])

    def test_repair_plans_per_platform(self):
        saved = (env.IS_TERMUX, env.IS_WINDOWS, env.in_virtualenv)
        try:
            env.IS_TERMUX, env.IS_WINDOWS, env.in_virtualenv = True, False, lambda: False
            commands, notes = deps.repair_plan()
            flat = [" ".join(c) for c in commands]
            self.assertTrue(any("python-numpy python-torch" in c for c in flat))             # native Termux packages kept
            self.assertEqual(flat[0], "pkg upgrade -y")                                      # never a partial upgrade
            self.assertTrue(any(c.endswith("--no-deps openai-whisper>=20240930") for c in flat))
            self.assertFalse(any("numba" in c for c in flat))                                # Numba is never installed
            env.IS_TERMUX, env.in_virtualenv = False, lambda: False
            commands, notes = deps.repair_plan()
            self.assertEqual(commands, [])                                                    # never touches system Python
            self.assertTrue(any("install.sh" in note for note in notes))
            self.assertFalse(any("sudo" in " ".join(c) for c in commands))
            env.in_virtualenv = lambda: True
            commands, _ = deps.repair_plan()
            self.assertIn("openai-whisper>=20240930", commands[0])
        finally:
            env.IS_TERMUX, env.IS_WINDOWS, env.in_virtualenv = saved


class TermuxPatchTests(unittest.TestCase):
    def test_patches_apply_in_a_clean_interpreter(self):
        code = (
            "import sys, os; sys.path.insert(0, %r)\n"
            "from uvt import termux_patches\n"
            "assert termux_patches.apply(False) is False and 'OMP_NUM_THREADS' not in os.environ\n"
            "assert termux_patches.apply(True) is True\n"
            "assert os.environ['OMP_NUM_THREADS'] == '1' and os.environ['JOBLIB_MULTIPROCESSING'] == '0'\n"
            "import _multiprocessing, multiprocessing.spawn, multiprocessing.resource_tracker as rt\n"
            "lock = _multiprocessing.SemLock(1, 1, 1, 'x', False)\n"
            "assert lock.acquire() is True and lock._is_mine() and _multiprocessing.SemLock.SEM_VALUE_MAX == 2147483647\n"
            "assert multiprocessing.spawn.get_command_line() == ['true'] and rt.register('a', 'b') is None\n"
            "import numba\n"
            "f = numba.jit(nopython=True)(lambda x: x + 1); g = numba.njit(lambda x: x * 2)\n"
            "assert f(1) == 2 and g(2) == 4 and list(numba.prange(3)) == [0, 1, 2]\n"
            "assert termux_patches.apply(True) is False\n"
            "print('patched')\n"
        ) % helpers.SRC
        blocker = "import sys\nclass B:\n    def find_spec(self, name, path=None, target=None):\n        if name == 'numba': raise ImportError('blocked')\nsys.meta_path.insert(0, B())\n"
        result = subprocess.run([sys.executable, "-c", blocker + code], capture_output=True, text=True)
        self.assertEqual(result.stdout.strip(), "patched", result.stderr)


if __name__ == "__main__":
    unittest.main()
