# ==============================================================================
#  Script Name      : test_app.py
#  Author           : Rocky Cooper (id10tmau5)
#  Version          : 2.1.1
#  Description      : End-to-end tests: the full pipeline and its exit codes
#                     (pipeline.py), the command line (cli.py), the web
#                     interface and its security checks (webui.py), system
#                     integration (integrate.py) and project-wide conventions
#                     (file headers, single version number).
#  Requirements     : Python 3.10+, ffmpeg, bash
#  Associated Files : src/uvt/pipeline.py, cli.py, webui.py, integrate.py
# ==============================================================================
"""End-to-end tests for the pipeline, CLI, web UI and installer integration."""

import glob
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import unittest
import urllib.error
import urllib.request

import helpers
import mock_services
from uvt import __version__, cli, deps, env, exitcodes, integrate, pipeline, settings as settings_mod, webui


def run_cli(args, home, stdin="", extra_env=None):
    """Run 'python -m uvt' in a subprocess with an isolated home."""
    environment = dict(os.environ, UVT_HOME=home, PYTHONPATH=helpers.SRC)
    for key in ("UVT_CONFIG_DIR", "UVT_OUTPUT_DIR", "UVT_BIN_DIR"):
        environment.pop(key, None)
    environment.update(extra_env or {})
    return subprocess.run([sys.executable, "-m", "uvt"] + args, input=stdin, capture_output=True, text=True, env=environment, timeout=120)


class MockedCase(helpers.IsolatedCase):
    @classmethod
    def setUpClass(cls):
        cls.server, cls.state = mock_services.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        super().setUp()
        self.state.script.clear()
        del self.state.requests[:]
        self.cleanup_modules = helpers.install_fake_media_modules()
        self.addCleanup(self.cleanup_modules)


class PipelineTests(MockedCase):
    def job(self, source="https://www.facebook.com/share/r/Ex4mpleR33l/", provider="gemini", keys=None, **overrides):
        settings = helpers.make_settings(self.state, **overrides)
        keystore = helpers.DictKeystore(**(keys if keys is not None else {provider: "k"}))
        options = pipeline.JobOptions(source=source, provider_id=provider, whisper_model=settings["whisper_model"])
        return pipeline.run_job(options, settings, keystore)

    def test_full_success(self):
        result = self.job()
        self.assertEqual((result.exit_code, result.status), (exitcodes.EXIT_OK, "complete"))
        name = os.path.basename(result.report_path)
        self.assertRegex(name, r"^UVT_\d{4}-\d\d-\d\d_\d{6}_Crazy-conspiracy-Moderna-Fauci\.md$")
        text = helpers.read_text(result.report_path)
        for expected in ("- **Input URL:** https://www.facebook.com/share/r/Ex4mpleR33l/", "- **Resolved/Canonical URL:** https://www.facebook.com/reel/1234567890",
                         "- **Provider:** Google / Gemini", "- **Model:** gemini-3.10-flash", "- **Research Mode:** Provider web search",
                         "- **Transcript Model:** Whisper base (language: en)", "## 1. Shareable Debunk", "**OVERALL VERDICT: Mostly False**",
                         "## 3. Claim-by-Claim Findings", "- **Verdict:** FALSE", "## 6. Manipulation & Rhetoric Flags", "Guilt by association",
                         "## 8. Research Sources", "## 9. Full Video Transcript", "**[0:00]** Guess who the first CEO of Moderna was?",
                         "founder of Pergamon Press. Crazy world."):
            self.assertIn(expected, text)
        self.assertNotIn("fbcdn", text)                                             # no CDN links in the report
        self.assertEqual(os.listdir(env.temp_root()), [])                           # the job's audio is cleaned up
        self.assertIn("[DONE] UVT Complete", self.log_text())
        for phase in ("Source", "Transcription", "Fact-check research", "Report"):
            self.assertIn("[PHASE] " + phase, self.log_text())

    def test_ai_failure_keeps_transcript_as_partial_success(self):
        self.state.script["gemini"] = ["503"] * 40
        result = self.job()
        self.assertEqual((result.exit_code, result.status), (exitcodes.EXIT_PARTIAL, "partial"))
        text = helpers.read_text(result.report_path)
        self.assertIn("**AI fact-check failed.**", text)
        self.assertIn("- **Model:** none (no model produced content)", text)
        self.assertIn("gemini-3.10-flash (HTTP 503 x3)", text)
        self.assertIn("Crazy world.", text)
        self.assertIn("UVT Partial Success", self.log_text())

    def test_failed_claims_make_the_report_partial_not_complete(self):
        # Claim extraction works, then the provider goes down: v2.0.0's first draft called this "complete", exit 0.
        self.state.script["deepseek"] = [""] + ["500"] * 200
        self.state.script["deepseek:deepseek-chat"] = []
        calls = {"n": 0}
        from uvt.providers import base as provider_base

        original = provider_base.Provider.generate

        def after_first(provider, system, user, **kwargs):
            calls["n"] += 1
            if calls["n"] > 1:
                raise provider_base.AllModelsFailed("down", last_error=pipeline.net.ApiError(pipeline.net.SERVER, "HTTP 500", 500))
            return original(provider, system, user, **kwargs)

        provider_base.Provider.generate = after_first
        self.addCleanup(lambda: setattr(provider_base.Provider, "generate", original))
        result = self.job(provider="deepseek", research_mode="none")
        self.assertEqual((result.exit_code, result.status), (exitcodes.EXIT_PARTIAL, "partial"))
        text = helpers.read_text(result.report_path)
        self.assertIn("- **Report Status:** partial", text)
        self.assertIn("**Incomplete analysis.**", text)
        self.assertIn("UVT Partial Success", self.log_text())
        self.assertEqual(calls["n"], 4)                                             # extraction, completeness check, two failed claims, then it stops

    def test_missing_key_is_partial_not_skipped_by_user(self):
        result = self.job(keys={})
        self.assertEqual(result.exit_code, exitcodes.EXIT_PARTIAL)
        text = helpers.read_text(result.report_path)
        self.assertIn("No API key is saved for Google / Gemini", text)
        self.assertNotIn("skipped", text.lower().split("## full video transcript")[0].replace("ai analysis skipped)", ""))

    def test_bad_key_explains_itself(self):
        self.state.script["gemini:models"] = ["401"]
        result = self.job()
        self.assertEqual(result.exit_code, exitcodes.EXIT_PARTIAL)
        self.assertIn("Check the API key", helpers.read_text(result.report_path))

    def test_safety_block_is_reported_plainly(self):
        self.state.script["gemini"] = ["block"]
        result = self.job()
        self.assertEqual(result.exit_code, exitcodes.EXIT_PARTIAL)
        text = helpers.read_text(result.report_path)
        self.assertIn("does not switch models to get around a safety block", text)
        self.assertEqual(len(self.state.calls(":generateContent")), 1)

    def test_no_ai_is_transcript_only(self):
        result = self.job(provider="none", keys={})
        self.assertEqual((result.exit_code, result.status), (exitcodes.EXIT_OK, "transcript-only"))
        self.assertIn("AI analysis was skipped", helpers.read_text(result.report_path))
        self.assertEqual(self.state.requests, [])

    def test_source_failure_exit_code(self):
        result = self.job(source="https://broken.example/video")
        self.assertEqual(result.exit_code, exitcodes.EXIT_SOURCE)
        self.assertIn("uvt --update", result.message)
        self.assertEqual(self.job(source="definitely not a source").exit_code, exitcodes.EXIT_SOURCE)
        self.assertEqual(os.listdir(env.temp_root()), [])

    def test_transcription_failure_exit_code(self):
        import whisper

        def broken(size, device="cpu", download_root=None):
            raise RuntimeError("checksum mismatch")

        whisper.load_model = broken
        result = self.job()
        self.assertEqual(result.exit_code, exitcodes.EXIT_TRANSCRIBE)
        self.assertIn("uvt --clear-cache", result.message)

    def test_local_file_and_whisper_options(self):
        import torch
        import whisper

        clip = helpers.make_tone(os.path.join(self.home, "clip.mp4"))
        result = self.job(source=clip, provider="none", keys={}, threads=3, whisper_model="small")
        self.assertEqual(result.exit_code, exitcodes.EXIT_OK)
        self.assertIn("- **Source File:** `%s`" % clip, helpers.read_text(result.report_path))
        self.assertEqual(whisper.last_model, ("small", "cpu"))
        self.assertEqual(whisper.last_options["fp16"], False)                       # keyed to GPU presence, not CPU type
        self.assertEqual(torch.threads, 3)                                          # not forced to 1 outside Termux

    def test_export_copy_and_filename_collisions(self):
        export = os.path.join(self.home, "Documents", "UVT")
        first = self.job(provider="none", keys={}, export_dir=export)
        second = self.job(provider="none", keys={}, export_dir=export)
        self.assertNotEqual(first.report_path, second.report_path)
        self.assertTrue(os.path.isfile(first.export_path) and first.export_path.startswith(export))


class CliTests(MockedCase):
    def test_version_and_help(self):
        for flag in ("-v", "--version"):
            result = run_cli([flag], self.home)
            self.assertEqual((result.returncode, result.stdout.strip()), (0, "UVT Fact Checker " + __version__))
        result = run_cli(["--help"], self.home)
        self.assertEqual(result.returncode, 0)
        for flag in ("-l, --low-power", "-o, --open", "-r, --reset", "-p, --purge", "-c, --clear-cache", "--repair", "-v, --version",
                     "--doctor", "--gui", "Exit codes:"):
            self.assertIn(flag, result.stdout)
        # Python 3.13+ prints "-P, --provider NAME"; older versions print "-P NAME, --provider NAME".
        self.assertRegex(result.stdout, r"-P( NAME)?, --provider")
        self.assertFalse(os.path.exists(os.path.join(self.home, "universal_video_transcriber.py")))   # no side effects
        self.assertFalse(os.path.exists(os.path.join(self.home, ".bashrc")))

    def test_set_show_and_bad_values(self):
        self.assertEqual(run_cli(["--set", "default_provider=Gemini", "--set", "max_claims=5"], self.home).returncode, 0)
        shown = run_cli(["--show-settings"], self.home).stdout
        self.assertRegex(shown, r"default_provider\s+gemini")
        self.assertRegex(shown, r"max_claims\s+5")
        self.assertEqual(run_cli(["--set", "default_provider=nope"], self.home).returncode, 1)
        self.assertEqual(run_cli(["--set", "novalue"], self.home).returncode, 1)
        self.assertEqual(run_cli(["-P", "nope", "https://x.example/v", "--no-ai"], self.home).returncode in (0, 3, 5), True)

    def test_usage_errors_exit_1_not_2(self):
        for args in (["--nope"], ["--whisper-model", "bogus", "x"], ["--max-claims", "99", "x"], ["--max-claims", "0", "x"]):
            result = run_cli(args, self.home)
            self.assertEqual(result.returncode, exitcodes.EXIT_ERROR, args)        # 2 would mean "partial success"
            self.assertIn("error:", result.stderr)
            self.assertNotIn("Unexpected error", result.stdout)

    def test_set_combines_with_other_actions_and_reports_only_what_was_saved(self):
        result = run_cli(["--set", "quality=fast", "--show-settings"], self.home)
        self.assertRegex(result.stdout, r"quality\s+fast")
        result = run_cli(["--set", "quality=best", "--set", "bogus=1"], self.home)
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("[OK]", result.stdout)
        self.assertRegex(run_cli(["--show-settings"], self.home).stdout, r"quality\s+fast")

    def test_transcript_only_runs_never_touch_the_key_store(self):
        from uvt import keystore as keystore_mod

        store = keystore_mod.Keystore()
        store.set("gemini", "k")
        store.enable_passphrase("correct horse battery")
        deps_check, import_check = deps.check, deps._import_check_problems
        deps.check = lambda deep=False: []
        deps._import_check_problems = lambda: []
        self.addCleanup(lambda: (setattr(deps, "check", deps_check), setattr(deps, "_import_check_problems", import_check)))
        self.assertEqual(cli.main(["https://youtu.be/abc", "--no-ai"]), exitcodes.EXIT_OK)
        self.assertNotIn("passphrase", self.log_text().lower())

    def test_unreadable_key_store_can_be_replaced_without_reset(self):
        from cryptography.fernet import Fernet
        from uvt import keystore as keystore_mod

        keystore_mod.Keystore().set("gemini", "old")
        settings_mod.save(settings_mod.set_value(settings_mod.load(), "quality", "best"))
        with open(keystore_mod.key_file_path(), "wb") as handle:
            handle.write(Fernet.generate_key())
        answers = iter(["y"])
        original = cli.console.ask
        cli.console.ask = lambda prompt, default="": next(answers, default)
        self.addCleanup(lambda: setattr(cli.console, "ask", original))
        store = cli.open_keystore_for_editing()
        self.assertIsNotNone(store)
        self.assertEqual(store.names(), [])
        store.set("gemini", "new")
        self.assertEqual(keystore_mod.Keystore().get("gemini"), "new")
        self.assertEqual(len(glob.glob(keystore_mod.secrets_path() + ".unreadable-*.bak")), 1)   # nothing was deleted
        self.assertEqual(settings_mod.load()["quality"], "best")                                  # settings survive

    def test_passphrase_is_verified_even_with_no_keys_and_bad_files_are_reported(self):
        from uvt import keystore as keystore_mod

        store = keystore_mod.Keystore()
        store.enable_passphrase("correct horse battery")
        with self.assertRaises(keystore_mod.KeystoreError):
            keystore_mod.Keystore(passphrase="wrong passphrase")
        self.assertEqual(keystore_mod.Keystore(passphrase="correct horse battery").names(), [])
        with open(keystore_mod.secrets_path(), "w") as handle:
            handle.write("[]")
        with self.assertRaises(keystore_mod.KeystoreError):
            keystore_mod.Keystore()

    def test_repair_on_os_managed_python_does_not_claim_success(self):
        saved = (env.IS_TERMUX, env.IS_WINDOWS, env.in_virtualenv)
        env.IS_TERMUX, env.IS_WINDOWS, env.in_virtualenv = False, False, lambda: False
        self.addCleanup(lambda: (setattr(env, "IS_TERMUX", saved[0]), setattr(env, "IS_WINDOWS", saved[1]), setattr(env, "in_virtualenv", saved[2])))
        self.assertEqual(deps.repair(assume_yes=True), exitcodes.EXIT_DEPENDENCY)
        self.assertIn("Nothing was repaired", self.log_text())
        self.assertNotIn("Repair finished", self.log_text())

    def test_import_check_is_cached_until_the_environment_changes(self):
        runs = {"n": 0}
        original_run = deps.subprocess.run

        def fake_run(command, **kwargs):
            runs["n"] += 1
            self.assertEqual(command[-1], "--import-check")
            return deps.subprocess.CompletedProcess(command, 5 if runs["n"] == 1 else 0, stdout="IMPORT-FAIL torch: ImportError: boom\n" if runs["n"] == 1 else "", stderr="")

        deps.subprocess.run = fake_run
        self.addCleanup(lambda: setattr(deps.subprocess, "run", original_run))
        self.assertEqual(deps._import_check_problems(), ["torch: ImportError: boom"])        # broken package is caught before the job
        self.assertEqual(deps._import_check_problems(), [])                                   # a failure is never cached
        self.assertEqual(deps._import_check_problems(), [])
        self.assertEqual(runs["n"], 2)                                                         # success is remembered
        self.assertEqual(cli.main(["--import-check"]) in (exitcodes.EXIT_OK, exitcodes.EXIT_DEPENDENCY), True)

    def test_purge_asks_first(self):
        folder = env.ensure_dir(env.output_dir())
        open(os.path.join(folder, "UVT_a.md"), "w").close()
        self.assertEqual(run_cli(["--purge"], self.home, stdin="n\n").returncode, 0)
        self.assertEqual(os.listdir(folder), ["UVT_a.md"])
        self.assertEqual(run_cli(["--purge", "-y"], self.home).returncode, 0)
        self.assertEqual(os.listdir(folder), [])

    def test_repair_plan_never_deletes_keys(self):
        from uvt import keystore

        keystore.Keystore().set("gemini", "keep-me")
        result = run_cli(["--repair"], self.home, stdin="n\n")
        self.assertIn("NOT touched", result.stdout)
        self.assertEqual(keystore.Keystore().get("gemini"), "keep-me")

    def test_provider_choice_rules(self):
        parser = cli.build_parser()
        keystore = helpers.DictKeystore()
        self.assertEqual(cli.choose_provider(parser.parse_args(["x", "--no-ai"]), {"default_provider": "gemini"}, keystore), "none")
        self.assertEqual(cli.choose_provider(parser.parse_args(["x", "-P", "claude"]), {}, keystore), "anthropic")
        self.assertEqual(cli.choose_provider(parser.parse_args(["x"]), {"default_provider": "deepseek"}, keystore), "deepseek")
        with self.assertRaises(ValueError):
            cli.choose_provider(parser.parse_args(["x", "-P", "nope"]), {}, keystore)

    def test_shared_text_cannot_act_as_options(self):
        args = cli.build_parser().parse_args(["--", "-ry"])
        self.assertEqual((args.source, args.reset, args.yes), ("-ry", False, False))

    def test_purge_only_removes_reports(self):
        folder = env.ensure_dir(env.output_dir())
        for name in ("UVT_a.md", "family_photo.jpg", "notes.md"):
            open(os.path.join(folder, name), "w").close()
        self.assertEqual(cli.purge_reports(True), 0)
        self.assertEqual(sorted(os.listdir(folder)), ["family_photo.jpg", "notes.md"])

    def test_reset_only_removes_uvt_files(self):
        folder = env.ensure_private_dir(env.config_dir())
        for name in ("settings.json", "secrets.json", "someone_elses.txt"):
            open(os.path.join(folder, name), "w").close()
        cli.remove_config_files()
        self.assertEqual(os.listdir(folder), ["someone_elses.txt"])

    def test_overrides(self):
        parser = cli.build_parser()
        settings = cli.apply_overrides(settings_mod.load(), parser.parse_args(["x", "-l", "--research", "none", "--quality", "best", "--max-claims", "3"]))
        self.assertEqual((settings["whisper_model"], settings["research_mode"], settings["quality"], settings["max_claims"]), ("tiny", "none", "best", 3))

    def test_direct_url_run_through_main(self):
        deps_check = deps.check
        deps.check = lambda deep=False: [{"name": "all", "kind": "python", "ok": True, "detail": "ok"}]
        self.addCleanup(lambda: setattr(deps, "check", deps_check))
        import_check = deps._import_check_problems
        deps._import_check_problems = lambda: []
        self.addCleanup(lambda: setattr(deps, "_import_check_problems", import_check))
        os.environ["UVT_KEY_DEEPSEEK"] = "k"
        self.addCleanup(lambda: os.environ.pop("UVT_KEY_DEEPSEEK", None))
        settings_mod.save(helpers.make_settings(self.state, default_provider="deepseek", research_mode="none"))
        self.assertEqual(cli.main(["https://www.youtube.com/watch?v=abc"]), exitcodes.EXIT_OK)
        self.assertEqual(len(glob.glob(os.path.join(env.output_dir(), "UVT_*.md"))), 1)

    def test_unexpected_error_is_exit_code_1_with_log(self):
        original = cli.dispatch
        cli.dispatch = lambda args: (_ for _ in ()).throw(RuntimeError("boom"))
        self.addCleanup(lambda: setattr(cli, "dispatch", original))
        self.assertEqual(cli.main(["--show-settings"]), exitcodes.EXIT_ERROR)
        self.assertIn("RuntimeError: boom", helpers.read_text(env.log_file()))


class WebUiTests(MockedCase):
    def setUp(self):
        super().setUp()
        self.keystore = helpers.DictKeystore(deepseek="k")
        self.web, self.web_state = webui.make_server("127.0.0.1", 0, self.keystore, token="test-token")
        self.port = self.web.server_address[1]
        threading.Thread(target=self.web.serve_forever, daemon=True).start()
        from uvt import console

        console.add_sink(self.web_state.log_sink)
        self.addCleanup(lambda: console.remove_sink(self.web_state.log_sink))
        self.addCleanup(self.web.server_close)
        self.addCleanup(self.web.shutdown)
        original = deps.check
        deps.check = lambda deep=False: [{"name": "all", "kind": "python", "ok": True, "detail": "ok"}]
        self.addCleanup(lambda: setattr(deps, "check", original))

    def call(self, path, method="GET", body=None, token="test-token", headers=None, raw=None):
        request_headers = {"X-UVT-Token": token} if token else {}
        request_headers.update(headers or {})
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        request = urllib.request.Request("http://127.0.0.1:%d%s" % (self.port, path), data=data, headers=request_headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                payload = response.read()
                return response.status, (json.loads(payload) if "json" in response.headers.get("Content-Type", "") else payload), response.headers
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read() or b"{}"), exc.headers

    def test_page_and_security_headers(self):
        status, page, headers = self.call("/", token="")
        self.assertEqual(status, 200)
        self.assertIn(b"UVT Fact Checker", page)
        self.assertIn("frame-ancestors 'none'", headers.get("Content-Security-Policy"))
        self.assertEqual(headers.get("X-Frame-Options"), "DENY")

    def test_scripts_need_the_response_nonce(self):
        status, page, headers = self.call("/", token="")
        policy = headers.get("Content-Security-Policy")
        nonce = re.search(r"script-src 'nonce-([\w-]+)'", policy).group(1)
        self.assertIn(('<script nonce="%s">' % nonce).encode(), page)
        self.assertNotIn("unsafe-inline'; img", policy.split("script-src")[1])   # inline handlers cannot run
        self.assertIn("script-src 'none'", self.call("/api/state")[2].get("Content-Security-Policy"))

    def test_api_requires_token_host_and_same_origin(self):
        self.assertEqual(self.call("/api/state", token="")[0], 401)
        self.assertEqual(self.call("/api/state", token="wrong")[0], 401)
        self.assertEqual(self.call("/api/state", headers={"Host": "evil.example:%d" % self.port})[0], 403)
        self.assertEqual(self.call("/api/settings", "POST", {"quality": "best"}, headers={"Origin": "http://evil.example"})[0], 403)
        self.assertEqual(self.call("/api/state")[0], 200)
        self.assertTrue(webui.host_allowed("192.168.1.20:8787", "0.0.0.0"))
        self.assertTrue(webui.host_allowed("[::1]:8787", "127.0.0.1"))
        self.assertFalse(webui.host_allowed("attacker.example", "0.0.0.0"))
        # Proxies (Codespaces, Colab, a reverse proxy) are allowed only when listed, never by default.
        from unittest import mock

        with mock.patch.dict(os.environ, {"UVT_ALLOWED_HOSTS": "*.app.github.dev, uvt.example.org"}):
            self.assertTrue(webui.host_allowed("me-8787.app.github.dev", "127.0.0.1"))
            self.assertTrue(webui.host_allowed("uvt.example.org:443", "127.0.0.1"))
            self.assertFalse(webui.host_allowed("app.github.dev.attacker.example", "127.0.0.1"))
            self.assertFalse(webui.host_allowed("attacker.example", "127.0.0.1"))
        with mock.patch.dict(os.environ, {"CODESPACES": "true", "CODESPACE_NAME": "cs", "GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN": "app.github.dev"}):
            self.assertTrue(webui.host_allowed("cs-8787.app.github.dev", "127.0.0.1"))
            self.assertEqual(webui.standby_mod.codespaces_link(8787, "tok"), "https://cs-8787.app.github.dev/#t=tok")

    def test_state_never_contains_key_values(self):
        self.keystore.set("gemini", "AIza-very-secret")
        status, state, _ = self.call("/api/state")
        self.assertNotIn("AIza-very-secret", json.dumps(state))
        gemini = [p for p in state["providers"] if p["id"] == "gemini"][0]
        self.assertTrue(gemini["has_key"] and gemini["web_search"])

    def test_settings_and_keys(self):
        self.assertEqual(self.call("/api/settings", "POST", {"quality": "best", "max_claims": "4", "models.local": "qwen3", "default_provider": "Gemini"})[0], 200)
        saved = settings_mod.load()
        self.assertEqual((saved["quality"], saved["max_claims"], saved["models"], saved["default_provider"]), ("best", 4, {"local": "qwen3"}, "gemini"))
        self.assertEqual(self.call("/api/settings", "POST", {"quality": "ultra"})[0], 400)
        self.assertEqual(self.call("/api/settings", "POST", {"base_urls": {"openai": "http://evil"}})[0], 400)     # not editable from the page
        self.assertEqual(self.call("/api/settings", "POST", {"http_timeout": 5})[0], 400)
        self.assertEqual(self.call("/api/keys", "POST", {"name": "brave", "value": " bkey "})[0], 200)
        self.assertEqual(self.keystore.get("brave"), "bkey")
        self.assertEqual(self.call("/api/keys", "POST", {"name": "brave", "value": ""})[0], 200)
        self.assertFalse(self.keystore.has("brave"))
        self.assertEqual(self.call("/api/keys", "POST", {"name": "../../etc", "value": "x"})[0], 400)

    def test_bad_requests(self):
        self.assertEqual(self.call("/api/jobs", "POST", raw=b"not json")[0], 400)
        self.assertEqual(self.call("/api/jobs", "POST", raw=b"[1]")[0], 400)
        self.assertEqual(self.call("/api/jobs", "POST", {"source": ""})[0], 400)
        self.assertEqual(self.call("/api/jobs", "POST", {"source": "x", "provider": "nope"})[0], 400)
        self.assertEqual(self.call("/api/nothing")[0], 404)
        self.assertEqual(self.call("/etc/passwd", token="")[0], 404)

    def test_report_names_cannot_escape_the_folder(self):
        folder = env.ensure_dir(env.output_dir())
        with open(os.path.join(folder, "UVT_ok.md"), "w") as handle:
            handle.write("# hi")
        secret = os.path.join(self.home, "secret.md")
        open(secret, "w").close()
        self.assertEqual(self.call("/api/report?name=UVT_ok.md")[1]["markdown"], "# hi")
        for name in ("../secret.md", "..%2Fsecret.md", "/etc/passwd", "UVT_ok.md/../../secret.md", "nope.md", "x.txt"):
            self.assertEqual(self.call("/api/report?name=" + name)[0], 404, name)
        result = self.call("/api/reports/delete", "POST", {"names": ["../secret.md", "/etc/passwd"]})[1]
        self.assertEqual(result["deleted"], [])
        self.assertTrue(os.path.exists(secret))
        self.assertEqual(self.call("/api/reports/delete", "POST", {"names": ["UVT_ok.md"]})[1]["deleted"], ["UVT_ok.md"])
        self.assertEqual(self.call("/api/reports")[1]["reports"], [])
        self.assertEqual(self.call("/api/report/meta", "POST", {"name": "../secret.md", "notes": "x"})[0], 400)
        self.assertEqual(self.call("/api/reports/zip", "POST", {"names": ["../secret.md"]})[0], 400)

    def test_upload_sanitises_the_filename(self):
        status, body, _ = self.call("/api/upload", "POST", raw=b"video-bytes", headers={"X-Filename": "..%2F..%2Fevil%20name.mp4"})
        self.assertEqual(status, 200)
        self.assertTrue(body["path"].startswith(os.path.join(env.temp_root(), "uploads")))
        self.assertTrue(body["path"].endswith("evil name.mp4"))
        self.assertEqual(helpers.read_text(body["path"], "rb"), b"video-bytes")
        self.assertEqual(self.call("/api/upload", "POST", raw=b"")[0], 413)

    def test_job_runs_end_to_end_and_streams_progress(self):
        settings_mod.save(helpers.make_settings(self.state, research_mode="none"))
        status, body, _ = self.call("/api/jobs", "POST", {"source": "https://youtu.be/abc", "provider": "deepseek"})
        self.assertEqual(status, 200)
        self.assertEqual(self.call("/api/jobs", "POST", {"source": "https://youtu.be/abc", "provider": "deepseek"})[0] in (200, 409), True)
        deadline = time.time() + 60
        job = {}
        while time.time() < deadline:
            job = self.call("/api/job?since=0")[1]
            if job["status"] == "done":
                break
            time.sleep(0.2)
        self.assertEqual(job["status"], "done", job)
        self.assertEqual(job["result"]["exit_code"], 0)
        tags = [entry[0] for entry in job["log"]]
        self.assertIn("PHASE", tags)
        self.assertIn("DONE", tags)
        self.assertEqual(self.call("/api/job?since=%d" % job["next"])[1]["log"], [])
        markdown = self.call("/api/report?name=" + job["result"]["report"])[1]["markdown"]
        self.assertIn("## 1. Shareable Debunk", markdown)
        dash = job["dash"]
        self.assertEqual(dash["status"], "complete")
        states = {phase["id"]: phase["state"] for phase in dash["phases"]}
        self.assertEqual(states["source"], "done")
        self.assertEqual(states["transcribe"], "done")
        self.assertEqual(states["report"], "done")
        self.assertIn(states["research"], ("done", "warn"))
        self.assertGreater(dash["stats"]["claims_found"], 0)
        self.assertEqual(len(dash["claims"]), dash["stats"]["claims_total"])
        self.assertTrue(dash["engines"]["models"])
        self.assertEqual(dash["timers"], [])
        self.assertIsNotNone(dash["ended"])

    def test_long_job_logs_keep_streaming(self):
        with self.web_state.lock:
            self.web_state.job.update({"status": "running", "id": 7})
        for number in range(webui.MAX_LOG_LINES + 50):
            self.web_state.log_sink("INFO", "line %d" % number)
        self.web_state.log_sink("DEBUG", "web: access log noise")
        job = self.call("/api/job?since=0")[1]
        self.assertEqual((len(job["log"]), job["next"]), (webui.MAX_LOG_LINES, webui.MAX_LOG_LINES + 50))
        self.web_state.log_sink("INFO", "after trim")
        later = self.call("/api/job?since=%d" % job["next"])[1]
        self.assertEqual(later["log"], [["INFO", "after trim"]])                    # the page log froze here before the fix
        self.assertEqual(self.call("/api/shutdown", "POST", {})[0], 409)            # no stopping in the middle of a job
        with self.web_state.lock:
            self.web_state.job["status"] = "done"

    def test_job_thread_outlives_the_server_so_cleanup_runs(self):
        settings_mod.save(helpers.make_settings(self.state, research_mode="none"))
        self.call("/api/jobs", "POST", {"source": "https://youtu.be/abc", "provider": "none"})
        worker = self.web_state.worker
        self.assertFalse(worker.daemon)
        worker.join(60)
        self.assertFalse(worker.is_alive())
        self.assertEqual([name for name in os.listdir(env.temp_root()) if name.startswith("job_")], [])

    def test_cancel_stops_a_running_check(self):
        from uvt import progress

        settings_mod.save(helpers.make_settings(self.state, research_mode="none"))
        gate = threading.Event()
        original = pipeline.media.get_audio

        def slow_audio(source, job_dir):
            gate.wait(10)
            return original(source, job_dir)

        pipeline.media.get_audio = slow_audio
        self.addCleanup(lambda: setattr(pipeline.media, "get_audio", original))
        self.assertEqual(self.call("/api/job/cancel", "POST", {})[0], 409)          # nothing running yet
        self.call("/api/jobs", "POST", {"source": "https://youtu.be/abc", "provider": "deepseek"})
        self.assertEqual(self.call("/api/job/cancel", "POST", {})[0], 200)
        self.assertTrue(self.call("/api/job")[1]["dash"]["cancel_requested"])
        gate.set()
        self.web_state.worker.join(60)
        job = self.call("/api/job")[1]
        self.assertEqual((job["result"]["status"], job["result"]["exit_code"]), ("cancelled", 130))
        self.assertEqual(job["dash"]["status"], "cancelled")
        self.assertFalse(progress.cancel_requested())                                # disarmed for the next job

    def _reports(self, count=3):
        folder = env.ensure_dir(env.output_dir())
        names = []
        words = ["alpha", "bravo", "charlie", "delta"]
        for number in range(count):
            name = "UVT_2026-11-1%d_000000_Video-%d.md" % (number, number)
            with open(os.path.join(folder, name), "w", encoding="utf-8") as handle:
                handle.write("# UVT GENERATED REPORT\n\n- **Title:** Video %d about Moderna\n- **Input URL:** https://x.test/%d\n"
                             "\n---\n\n## 1. Shareable Debunk\n\n**OVERALL VERDICT: False**\n\nShare me %d.\n\n"
                             "## 3. Claim-by-Claim Findings\n\n### Claim 1 (0:00)\n\n- **Verdict:** FALSE\n- **Claim:** Pigs fly %s\n\n"
                             "### Claim 2 (0:10)\n\n- **Verdict:** TRUE\n- **Claim:** Water is wet\n\n## 9. Full Video Transcript\n\nwords\n"
                             % (number, number, number, words[number]))
            os.utime(os.path.join(folder, name), (1000 + number, 1000 + number))
            names.append(name)
        return names

    def test_library_notes_tags_pin_lock_and_search(self):
        names = self._reports()
        meta = self.call("/api/report/meta", "POST", {"name": names[0], "notes": "Ran it for Alex", "tags": "#Work, client-A #work"})[1]["meta"]
        self.assertEqual(meta["tags"], ["work", "client-a"])
        self.call("/api/report/meta", "POST", {"name": names[0], "pinned": True})
        listing = self.call("/api/reports")[1]
        self.assertEqual([row["name"] for row in listing["reports"]][0], names[0])          # pinned first despite being oldest
        self.assertEqual(listing["reports"][0]["verdict"], "False")
        self.assertEqual(listing["reports"][0]["claims"], 2)
        self.assertEqual(listing["tags"][0], {"tag": "client-a", "count": 1})
        self.assertEqual([r["name"] for r in self.call("/api/reports?q=%23work")[1]["reports"]], [names[0]])
        self.assertEqual([r["name"] for r in self.call("/api/reports?q=alex")[1]["reports"]], [names[0]])
        self.assertEqual([r["name"] for r in self.call("/api/reports?q=pigs+charlie")[1]["reports"]], [names[2]])   # claim text
        self.assertEqual(self.call("/api/reports?q=%22share+me+1.%22")[1]["reports"], [])
        self.assertEqual([r["name"] for r in self.call("/api/reports?q=%22share+me+1.%22&full=1")[1]["reports"]], [names[1]])
        self.assertEqual(len(self.call("/api/reports?pinned=1")[1]["reports"]), 1)
        report = self.call("/api/report?name=" + names[0])[1]
        kinds = {section["id"]: section for section in report["sections"]}
        self.assertEqual(kinds["claim-2"]["verdict"], "TRUE")
        self.assertIn("Share me 0.", kinds["s1"]["text"])
        self.assertNotIn("**", kinds["s1"]["text"])
        self.assertEqual(report["meta"]["notes"], "Ran it for Alex")

    def test_locked_reports_survive_delete_all_and_trash_restores(self):
        names = self._reports()
        self.call("/api/report/meta", "POST", {"name": names[1], "locked": True})
        result = self.call("/api/reports/delete", "POST", {"all": True})[1]
        self.assertEqual(sorted(result["deleted"]), sorted([names[0], names[2]]))
        self.assertEqual(result["locked"], [names[1]])
        self.assertEqual([r["name"] for r in self.call("/api/reports")[1]["reports"]], [names[1]])
        trash = self.call("/api/trash")[1]["items"]
        self.assertEqual(len(trash), 2)
        self.assertEqual(trash[0]["days_left"], 30)
        restored = self.call("/api/reports/restore", "POST", {"batch": result["batch"]})[1]["restored"]
        self.assertEqual(sorted(restored), sorted([names[0], names[2]]))
        self.assertEqual(self.call("/api/trash")[1]["items"], [])
        self.call("/api/report/meta", "POST", {"name": names[1], "locked": False})
        self.call("/api/reports/delete", "POST", {"names": [names[1]]})
        from uvt import library

        self.assertEqual(library.purge_trash(now=time.time() + 31 * 86400), 1)               # 30-day expiry
        self.assertEqual(self.call("/api/trash")[1]["items"], [])

    def test_zip_reports_and_diagnostics_never_contain_keys(self):
        import io
        import zipfile

        names = self._reports(2)
        env.ensure_dir(os.path.dirname(env.log_file()))
        with open(env.log_file(), "a", encoding="utf-8") as handle:
            handle.write("GET https://api.test/x?key=AIzaSyA1234567890abcdefghijk&q=1\n")
        status, data, headers = self.call("/api/reports/zip", "POST", {"names": names})
        self.assertEqual(status, 200)
        self.assertIn("UVT_reports_", headers.get("Content-Disposition"))
        files = zipfile.ZipFile(io.BytesIO(data)).namelist()
        self.assertEqual(sorted(files), sorted(["reports/" + name for name in names] + ["reports/notes-and-tags.json"]))
        data = self.call("/api/reports/zip", "POST", {"names": names[:1], "diagnostics": True})[1]
        archive = zipfile.ZipFile(io.BytesIO(data))
        self.assertIn("diagnostics/uvt.log", archive.namelist())
        everything = b"".join(archive.read(name) for name in archive.namelist())
        self.assertNotIn(b"AIzaSyA1234567890", everything)
        self.assertIn(b"[redacted]", everything)
        self.assertNotIn(b"keys", b" ".join(name.encode() for name in archive.namelist()))
        self.assertEqual(self.call("/api/reports/zip", "POST", {"names": []})[0], 400)

    def test_holds_can_be_listed_and_cleared_one_by_one(self):
        from uvt import health

        health.mark("model:gemini:models/gemini-3.7-flash", 600, "timed out")
        health.mark("backend:duckduckgo", 600, "rate limit")
        holds = self.call("/api/holds")[1]["holds"]
        self.assertEqual({(h["kind"], h["name"]) for h in holds}, {("Model", "gemini-3.7-flash"), ("Search backend", "duckduckgo")})
        self.assertEqual(self.call("/api/holds/clear", "POST", {"keys": ["backend:duckduckgo"]})[1]["cleared"], 1)
        self.assertEqual(len(self.call("/api/holds")[1]["holds"]), 1)
        self.assertEqual(self.call("/api/holds/clear", "POST", {"all": True})[1]["cleared"], 1)

    def test_key_test_reports_success_without_revealing_the_key(self):
        settings_mod.save(helpers.make_settings(self.state))
        status, body, _ = self.call("/api/keys/test", "POST", {"name": "deepseek"})
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"], body)
        self.assertNotIn("k", body["message"].split())
        self.assertEqual(self.call("/api/keys/test", "POST", {"name": "brave"})[0], 400)       # nothing saved

    def test_update_without_a_recorded_checkout_explains_itself(self):
        info = self.call("/api/update")[1]
        self.assertEqual(info["source_dir"], "")
        self.assertEqual(info["version"], __version__)
        status, body, _ = self.call("/api/update/check", "POST", {})
        self.assertEqual(status, 400)
        self.assertIn("install.sh", body["error"])

    def test_locked_keystore_is_reported(self):
        self.web_state.keystore = None
        self.assertTrue(self.call("/api/state")[1]["keys_locked"])
        self.assertEqual(self.call("/api/keys", "POST", {"name": "brave", "value": "x"})[0], 409)


class UpdaterTests(helpers.IsolatedCase):
    """'Update UVT' against two real local git repositories (no network)."""

    def git(self, folder, *args):
        subprocess.run(["git", "-C", folder] + list(args), check=True, capture_output=True,
                       env=dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t"))

    @unittest.skipUnless(shutil.which("git"), "git is needed")
    def test_check_counts_new_commits_and_records_times(self):
        from uvt import updater

        origin = os.path.join(self.home, "origin")
        clone = os.path.join(self.home, "clone")
        os.makedirs(origin)
        self.git(origin, "init", "-q", "-b", "main")
        self.git(origin, "commit", "-q", "--allow-empty", "-m", "first")
        subprocess.run(["git", "clone", "-q", origin, clone], check=True, capture_output=True)
        os.environ[updater.SOURCE_ENV] = clone
        self.addCleanup(os.environ.pop, updater.SOURCE_ENV, None)
        updater.record_install()
        self.assertEqual(updater.status()["source_dir"], clone)
        self.assertGreater(updater.status()["installed_at"], 0)
        self.assertEqual(updater.check()["behind"], 0)
        self.git(origin, "commit", "-q", "--allow-empty", "-m", "Second change")
        info = updater.check()
        self.assertEqual(info["behind"], 1)
        self.assertTrue(info["commits"][0].endswith("Second change"))
        self.assertGreater(info["last_checked"], 0)
        self.assertEqual(info["branch"], "main")


class WebSessionTests(helpers.IsolatedCase):
    """Background start, "already running" reuse, stop, new link and the session file."""

    def free_port(self):
        import socket

        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            return probe.getsockname()[1]

    def test_background_start_reuse_and_stop(self):
        port = self.free_port()
        opened = []
        original = webui.notify.open_url
        webui.notify.open_url = opened.append
        self.addCleanup(lambda: setattr(webui.notify, "open_url", original))
        self.assertEqual(webui.start_background("127.0.0.1", port, open_browser=True), 0)
        self.addCleanup(webui.stop_running)
        session = webui.running_session()
        self.assertEqual(session["port"], port)
        self.assertTrue(session["background"])
        self.assert_mode(webui._session_path(), 0o600)
        self.assertEqual(opened, [webui.link_for("127.0.0.1", port, session["token"])])
        # a second start (the widget tapped again, 'uvt --gui') reopens the same server and token
        self.assertEqual(webui.serve("127.0.0.1", port, None, open_browser=True), 0)
        self.assertEqual(webui.start_background("127.0.0.1", port, open_browser=False), 0)
        self.assertEqual(webui.running_session()["pid"], session["pid"])
        status, body = webui._local_call(session, "/api/session/rotate", "POST")
        self.assertEqual(status, 200)
        self.assertNotEqual(body["token"], session["token"])
        self.assertEqual(webui._local_call(session, "/api/ping")[0], 401)               # the old link stops working
        self.assertEqual(webui.stop_running(), 0)
        deadline = time.time() + 15
        while time.time() < deadline and webui.running_session():
            time.sleep(0.2)
        self.assertIsNone(webui.running_session())
        self.assertEqual(webui.load_session(), {"token": body["token"]})                 # token kept for the next start
        self.assertEqual(webui.stop_running(), 0)                                        # nothing running: still fine

    def test_stop_to_standby_then_start_and_shut_down(self):
        port = self.free_port()
        self.assertEqual(webui.start_background("127.0.0.1", port, open_browser=False), 0)
        self.addCleanup(webui.stop_running)
        first = webui.running_session()
        self.assertFalse(first["standby"])
        self.assertEqual(webui.stop_running(standby=True), 0)
        deadline = time.time() + 15
        session = None
        while time.time() < deadline:
            session = webui.running_session()
            if session and session["standby"]:
                break
            time.sleep(0.2)
        self.assertTrue(session and session["standby"], "the standby listener did not answer")
        self.assertNotEqual(session["pid"], first["pid"])                                # a separate, small process
        self.assert_mode(webui._session_path(), 0o600)
        # the standby serves the page (so a reload works even without the offline copy) and says "stopped" for the rest
        status, body = webui._local_call(session, "/api/state")
        self.assertEqual((status, body.get("standby")), (503, True))
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open("http://127.0.0.1:%d/" % port, timeout=5) as page:
            html = page.read().decode("utf-8")
        self.assertIn("UVT Fact Checker", html)
        self.assertNotIn("__UVT_NONCE__", html)
        self.assertEqual(webui._local_call(dict(session, token="wrong"), "/api/standby/start", "POST")[0], 401)
        self.assertEqual(webui.stop_running(standby=True), 0)                            # already standing by: harmless
        # Start (the page button, the notification, the widget) brings the full interface back with the same token
        self.assertEqual(webui.start_background("127.0.0.1", port, open_browser=False), 0)
        woken = webui.running_session()
        self.assertFalse(woken["standby"])
        self.assertEqual(woken["token"], first["token"])
        self.assertEqual(webui._local_call(woken, "/api/state")[0], 200)
        # Shut down completely, from the full interface and from standby
        for to_standby_first in (False, True):
            if to_standby_first:
                self.assertEqual(webui.start_background("127.0.0.1", port, open_browser=False), 0)
                webui.stop_running(standby=True)
                deadline = time.time() + 15
                while time.time() < deadline and not (webui.running_session() or {}).get("standby"):
                    time.sleep(0.2)
            self.assertEqual(webui.stop_running(), 0)
            deadline = time.time() + 15
            while time.time() < deadline and webui.running_session():
                time.sleep(0.2)
            self.assertIsNone(webui.running_session())
            self.assertEqual(webui.load_session(), {"token": first["token"]})

    def wait_for(self, predicate, seconds=20):
        deadline = time.time() + seconds
        while time.time() < deadline:
            value = predicate()
            if value:
                return value
            time.sleep(0.2)
        return predicate()

    def test_background_start_through_a_launcher_process(self):
        # Windows: a virtual environment's python.exe starts the real interpreter as a child with another
        # pid. Simulate that launcher; the start must still be recognised (by its launch id).
        original = webui.standby_mod.uvt_command
        launcher = [sys.executable, "-c", "import subprocess, sys; sys.exit(subprocess.call(sys.argv[1:]))"]
        webui.standby_mod.uvt_command = lambda *extra: launcher + original(*extra)
        self.addCleanup(lambda: setattr(webui.standby_mod, "uvt_command", original))
        port = self.free_port()
        self.assertEqual(webui.start_background("127.0.0.1", port, open_browser=False, wait=40), 0)
        self.addCleanup(webui.stop_running)
        self.assertFalse(webui.running_session()["standby"])

    def test_foreground_server_stops_to_standby_too(self):
        # A server started in a terminal ('uvt --gui', no --background) also leaves a Start button behind.
        port = self.free_port()
        python, args = integrate.app_target()
        command = [python] + args + ["--gui", "--host", "127.0.0.1", "--port", str(port), "--no-browser"]
        child_env = dict(os.environ)
        child_env.pop(webui.BACKGROUND_ENV, None)
        process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   env=child_env, text=True)
        self.addCleanup(lambda: process.poll() is None and process.kill())
        self.addCleanup(webui.stop_running)
        first = self.wait_for(lambda: (webui.running_session() or {}).get("port") == port and webui.running_session())
        self.assertTrue(first and not first["standby"])
        self.assertFalse(webui.load_session().get("background"))
        self.assertEqual(webui.stop_running(standby=True), 0)
        output, _ = process.communicate(timeout=30)
        self.assertEqual(process.returncode, 0)
        self.assertIn("keeps a Start button", output)
        self.assertTrue(self.wait_for(lambda: (webui.running_session() or {}).get("standby")))
        self.assertEqual(webui.start_background("127.0.0.1", port, open_browser=False), 0)
        woken = webui.running_session()
        self.assertEqual((woken["standby"], woken["token"]), (False, first["token"]))

    def test_detached_start_never_shows_a_window_on_windows(self):
        from uvt import standby

        windows = standby.detach_options(True)
        flags = windows["creationflags"]
        self.assertTrue(flags & 0x08000000, "CREATE_NO_WINDOW keeps the server's console hidden")
        self.assertFalse(flags & 0x00000008, "DETACHED_PROCESS would make the venv launcher open a visible console")
        self.assertNotIn("start_new_session", windows)
        self.assertEqual(standby.detach_options(False), {"start_new_session": True})

    def test_cli_flags(self):
        calls = []
        original_stop, original_bg = webui.stop_running, webui.start_background
        webui.stop_running = lambda standby=False: calls.append(("stop", standby)) or 0
        webui.start_background = lambda host, port, open_browser=True: calls.append(("bg", host, port, open_browser)) or 0
        self.addCleanup(lambda: (setattr(webui, "stop_running", original_stop), setattr(webui, "start_background", original_bg)))
        self.assertEqual(cli.main(["--gui", "--stop", "--standby"]), 0)
        self.assertEqual(cli.main(["--gui", "--stop"]), 0)
        self.assertEqual(cli.main(["--gui", "--background", "--port", "9000", "--no-browser"]), 0)
        self.assertEqual(calls, [("stop", True), ("stop", False), ("bg", "127.0.0.1", 9000, False)])


class IntegrateTests(helpers.IsolatedCase):
    def setUp(self):
        super().setUp()
        self.bin = os.path.join(self.home, "bin-test")
        os.environ["UVT_BIN_DIR"] = self.bin
        self._argv = sys.argv
        sys.argv = [os.path.join(helpers.SRC, "uvt", "__main__.py")]

    def tearDown(self):
        sys.argv = self._argv
        super().tearDown()

    def test_launcher_and_stub_work_and_v1_script_is_backed_up(self):
        old = os.path.join(self.home, "universal_video_transcriber.py")
        with open(old, "w") as handle:
            handle.write('#!/usr/bin/env python3\nVERSION = "1.15.7"\nprint("old")\n')
        self.assertEqual(integrate.install(), 0)
        self.assertEqual(helpers.read_text(old + ".v1.15.7.bak").count("old"), 1)
        launcher = os.path.join(self.bin, "uvt.cmd" if os.name == "nt" else "uvt")      # Windows gets a .cmd launcher
        for command in ([launcher, "--version"], [sys.executable, old, "--version"]):
            result = subprocess.run(command, capture_output=True, text=True, env=dict(os.environ, UVT_HOME=self.home))
            self.assertEqual((result.returncode, result.stdout.strip()), (0, "UVT Fact Checker " + __version__), result.stderr)
        self.assertEqual(integrate.install(), 0)                                     # running it again is harmless
        self.assertEqual(len(glob.glob(old + "*.bak")), 1)
        self.assertFalse(os.path.exists(os.path.join(self.home, ".bashrc")))         # shell profiles are never edited

    def test_unrelated_uvt_command_is_backed_up_not_overwritten(self):
        os.makedirs(self.bin)
        name = "uvt.cmd" if os.name == "nt" else "uvt"                              # the launcher each platform gets
        with open(os.path.join(self.bin, name), "w") as handle:
            handle.write("@echo someone elses tool\n" if os.name == "nt" else "#!/bin/sh\necho someone elses tool\n")
        integrate.write_launcher()
        backups = glob.glob(os.path.join(self.bin, name + ".*.bak"))
        self.assertEqual(len(backups), 1)
        self.assertIn("someone elses tool", helpers.read_text(backups[0]))
        integrate.write_launcher()
        self.assertEqual(len(glob.glob(os.path.join(self.bin, name + ".*.bak"))), 1)

    @unittest.skipUnless(helpers.BASH, helpers.NEEDS_BASH)
    def test_installer_without_a_terminal_does_not_assume_yes(self):
        fake_home = os.path.join(self.home, "inst")
        os.makedirs(fake_home)
        result = subprocess.run([helpers.BASH, os.path.join(helpers.ROOT, "install.sh")], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                env=dict(os.environ, HOME=fake_home, UVT_HOME=fake_home, UVT_INSTALL_DIR=os.path.join(fake_home, "app"), PREFIX=""))
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("Re-run with --yes", result.stdout)
        self.assertFalse(os.path.exists(os.path.join(fake_home, "app")))

    def run_termux_installer(self, installed):
        """Dry-run install.sh as Termux with fake pkg/dpkg; return its output."""
        fake_home = os.path.join(self.home, "termux-home")
        fake_bin = os.path.join(self.home, "termux-bin")
        os.makedirs(fake_home, exist_ok=True)
        os.makedirs(fake_bin, exist_ok=True)
        helpers.write_script(os.path.join(fake_bin, "dpkg"),
                             "#!/bin/bash\ncase \" %s \" in *\" $2 \"*) exit 0;; esac\nexit 1\n" % " ".join(installed))
        environment = dict(os.environ, HOME=fake_home, UVT_HOME=fake_home, PREFIX="/data/data/com.termux/files/usr",
                           UVT_INSTALL_DIR=os.path.join(fake_home, "app"), PATH=fake_bin + os.pathsep + os.environ["PATH"])
        result = subprocess.run([helpers.BASH, os.path.join(helpers.ROOT, "install.sh"), "--dry-run"], capture_output=True, text=True, env=environment)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout

    @unittest.skipUnless(helpers.BASH, helpers.NEEDS_BASH)
    def test_termux_installer_leaves_working_packages_alone(self):
        everything = "python-cryptography ffmpeg termux-api which python-numpy python-torch rust binutils cmake ninja".split()
        output = self.run_termux_installer(everything)
        self.assertIn("leaving them untouched", output)
        self.assertNotIn("DRY-RUN] pkg", output)                                     # ffmpeg is never upgraded on its own

    @unittest.skipUnless(helpers.BASH, helpers.NEEDS_BASH)
    def test_termux_installer_upgrades_everything_before_adding_a_package(self):
        output = self.run_termux_installer(["python-cryptography", "termux-api", "which", "python-numpy", "python-torch",
                                            "rust", "binutils", "cmake", "ninja"])
        self.assertIn("Missing Termux packages: ffmpeg", output)
        self.assertLess(output.index("DRY-RUN] pkg upgrade -y"), output.index("DRY-RUN] pkg install -y ffmpeg"))
        self.assertNotIn("tur-repo", output.split("DRY-RUN]", 1)[1])

    def test_broken_ffmpeg_is_reported_not_just_found(self):
        fake_bin = os.path.join(self.home, "broken-bin")
        os.makedirs(fake_bin)
        message = 'CANNOT LINK EXECUTABLE "ffmpeg": library "libplacebo.so.387" not found'
        for name in ("ffmpeg", "ffprobe"):
            if os.name == "nt":                                                      # Windows runs only PATHEXT files, e.g. .cmd
                with open(os.path.join(fake_bin, name + ".cmd"), "w") as handle:
                    handle.write("@echo %s 1>&2\n@exit /b 1\n" % message)
            else:
                helpers.write_script(os.path.join(fake_bin, name), "#!/bin/bash\necho '%s' >&2\nexit 1\n" % message)
        saved = os.environ["PATH"]
        os.environ["PATH"] = fake_bin + os.pathsep + saved
        self.addCleanup(lambda: os.environ.__setitem__("PATH", saved))
        results = {item["name"]: item for item in deps.check()}
        self.assertFalse(results["ffmpeg"]["ok"])
        self.assertIn("libplacebo.so.387", results["ffmpeg"]["detail"])
        self.assertIn("ffmpeg", deps.missing(deps.check()))

    @unittest.skipUnless(helpers.BASH, helpers.NEEDS_BASH)
    def test_termux_hooks(self):
        shortcuts = os.path.join(self.home, ".shortcuts")
        os.makedirs(shortcuts)
        with open(os.path.join(shortcuts, "UVT_Quick_Check.sh"), "w") as handle:
            handle.write("#!/bin/bash\necho v1\n")
        foreign = os.path.join(self.home, "bin", "termux-url-opener")
        os.makedirs(os.path.dirname(foreign))
        with open(foreign, "w") as handle:
            handle.write("#!/bin/sh\necho mine\n")
        launcher = integrate.write_launcher()
        notes = " ".join(integrate.write_termux_hooks(launcher))
        self.assertIn("Share hook NOT installed", notes)
        self.assertEqual(helpers.read_text(foreign), "#!/bin/sh\necho mine\n")              # someone else's hook is left alone
        self.assertTrue(os.path.exists(os.path.join(shortcuts, "UVT_Quick_Check.sh.v1.bak")))
        integrate.write_termux_hooks(launcher, force=True)
        self.assertIn(integrate.MARKER, helpers.read_text(foreign))
        self.assertEqual(len(glob.glob(foreign + ".*.bak")), 1)
        self.assertFalse(os.path.exists(os.path.join(shortcuts, "UVT_Web_UI.sh")))          # only the tasks/ copy (no terminal)
        self.assertIn("--gui --background", helpers.read_text(os.path.join(shortcuts, "tasks", "UVT_Web_UI.sh")))
        for name in ("UVT_Quick_Check.sh", os.path.join("tasks", "UVT_Web_UI.sh")):
            path = os.path.join(shortcuts, name)
            self.assert_mode(path, 0o700)
            self.assertEqual(subprocess.run([helpers.BASH, "-n", path]).returncode, 0)
        self.assertEqual(subprocess.run([helpers.BASH, "-n", foreign]).returncode, 0)

    def run_quick_check(self, tools):
        """Run the generated widget script with fake Termux tools on PATH."""
        fake_bin = os.path.join(self.home, "fake-termux")
        os.makedirs(fake_bin, exist_ok=True)
        for name, body in tools.items():
            helpers.write_script(os.path.join(fake_bin, name), "#!/bin/bash\n" + body + "\n")
        launcher = os.path.join(fake_bin, "uvt")
        helpers.write_script(launcher, "#!/bin/bash\necho \"UVT-CALLED:$1:$2\"\nexit 2\n")
        integrate.write_termux_hooks(launcher)
        script = os.path.join(self.home, ".shortcuts", "UVT_Quick_Check.sh")
        python_dir = os.path.dirname(sys.executable)
        environment = dict(os.environ, PATH=os.pathsep.join([fake_bin, python_dir, "/usr/bin", "/bin"]))
        if not any(os.path.exists(os.path.join(python_dir, name)) for name in ("python", "python.exe")):
            os.symlink(sys.executable, os.path.join(fake_bin, "python"))
        return subprocess.run([helpers.BASH, script], input="\n", capture_output=True, text=True, env=environment, timeout=60)

    @unittest.skipUnless(helpers.BASH, helpers.NEEDS_BASH)
    def test_quick_check_uses_clipboard_link_when_confirmed(self):
        result = self.run_quick_check({
            "termux-clipboard-get": "echo 'https://youtu.be/clip'",
            "termux-dialog": "if [ \"$1\" = confirm ]; then echo '{\"code\":0,\"text\":\"yes\"}'; else echo '{\"code\":-1,\"text\":\"typed\"}'; fi",
            "termux-toast": "exit 0"})
        self.assertIn("UVT-CALLED:--:https://youtu.be/clip", result.stdout)      # '--' stops shared text acting as options
        self.assertEqual(result.returncode, 2)                                        # UVT's exit code is passed through

    @unittest.skipUnless(helpers.BASH, helpers.NEEDS_BASH)
    def test_quick_check_falls_back_to_typed_url_and_handles_cancel(self):
        result = self.run_quick_check({
            "termux-clipboard-get": "echo 'just some text'",
            "termux-dialog": "echo '{\"code\":-1,\"text\":\" https://fb.com/share/r/1 \"}'", "termux-toast": "exit 0"})
        self.assertIn("UVT-CALLED:--:https://fb.com/share/r/1", result.stdout)
        result = self.run_quick_check({"termux-dialog": "echo '{\"code\":-2,\"text\":\"\"}'", "termux-toast": "echo TOAST:$1"})
        self.assertNotIn("UVT-CALLED", result.stdout)
        self.assertIn("TOAST:UVT canceled", result.stdout)
        self.assertEqual(result.returncode, 0)
        result = self.run_quick_check({"termux-dialog": "echo 'garbage not json'", "termux-toast": "exit 0"})
        self.assertNotIn("UVT-CALLED", result.stdout)


class ConventionTests(unittest.TestCase):
    def project_files(self):
        patterns = ("src/uvt/*.py", "src/uvt/providers/*.py", "src/uvt/*.html", "tests/*.py", "scripts/*", "*.sh", "*.ps1", "*.md",
                    "docs/*.md", ".github/*.md", ".github/workflows/*.yml", ".github/ISSUE_TEMPLATE/*.yml",
                    "Dockerfile", "compose.yaml", "requirements.txt", ".devcontainer/devcontainer.json")
        files = []
        for pattern in patterns:
            files.extend(glob.glob(os.path.join(helpers.ROOT, pattern)))
        return [path for path in files if os.path.isfile(path)]

    def test_every_file_has_the_standard_header(self):
        files = self.project_files()
        self.assertGreater(len(files), 30)
        for path in files:
            head = helpers.read_text(path)[:3000]
            name = os.path.basename(path)
            self.assertRegex(head, r"Script Name\s+: %s" % re.escape(name), path)
            self.assertRegex(head, r"Author\s+: Rocky Cooper \(id10tmau5\)", path)
            self.assertRegex(head, r"Version\s+: %s\b" % re.escape(__version__), path)
            for field in ("Description", "Requirements", "Associated Files"):
                self.assertRegex(head, r"%s\s+:" % field, path)

    def test_no_placeholders_or_legacy_author_strings(self):
        """Fail on placeholder markers, and on any Author line that is not the standard attribution."""
        standard = "Rocky Cooper (id10tmau5)"
        for path in self.project_files():
            text = helpers.read_text(path)
            if os.path.basename(path) in ("test_app.py", "CHANGELOG.md"):
                continue
            for banned in ("TODO", "FIXME", "<your"):
                self.assertNotIn(banned, text, "%s contains %s" % (path, banned))
            # Every "Author :" field must carry the standard attribution, so an older author string cannot slip back in.
            for line in re.findall(r"^.*\bAuthor\s*:.*$", text, re.MULTILINE):
                self.assertIn(standard, line, "%s has a non-standard author line: %s" % (path, line.strip()))


if __name__ == "__main__":
    unittest.main()
