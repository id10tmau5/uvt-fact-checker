#!/usr/bin/env python3
# ==============================================================================
#  Script Name      : test_extras.py
#  Author           : Rocky Cooper (id10tmau5)
#  Version          : 2.1.0
#  Description      : Tests for user-added providers, per-run endpoint and model
#                     overrides, where-to-get-a-key links, the uninstaller,
#                     log clearing, the terminal banner and colour rules, the
#                     report disclaimer and safe upload file names.
#  Requirements     : Python 3.10+ (standard library only)
#  Associated Files : src/uvt/providers/custom.py, src/uvt/uninstall.py,
#                     src/uvt/cli.py, src/uvt/console.py, helpers.py,
#                     mock_services.py
# ==============================================================================
"""Custom providers, uninstall, log clearing, banner and colour."""

import io
import json
import os
import sys
import unittest
from unittest import mock

import helpers
import mock_services
from uvt import cli, console, env, integrate, providers, report, settings as settings_mod, uninstall, webui
from uvt.providers.custom import CustomError, make_spec, validate

SYSTEM = "You extract checkable factual claims from part of a video transcript."


class CustomProviderTests(helpers.IsolatedCase):
    @classmethod
    def setUpClass(cls):
        cls.server, cls.state = mock_services.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        providers.sync({})

    def tearDown(self):
        providers.sync({})                      # never leak a custom provider into other tests
        super().tearDown()

    def test_names_and_addresses_are_validated(self):
        reserved = providers.BUILTIN_IDS + ("none",)
        for bad in ("", "x", "Has Space", "9lives", "openai", "none", "a" * 30):
            with self.assertRaises(CustomError, msg=bad):
                validate(bad, "https://example.com/v1", reserved)
        for bad_url in ("ftp://x/v1", "example.com/v1", "http://example.com/v1"):     # plain http only on LAN/local
            with self.assertRaises(CustomError, msg=bad_url):
                validate("lab", bad_url, reserved)
        self.assertEqual(validate("lab", "http://192.168.1.20:8000/v1/", reserved), ("lab", "http://192.168.1.20:8000/v1"))
        self.assertEqual(validate("Lab", "http://127.0.0.1:1234/v1", reserved)[0], "lab")

    def test_presets_fill_everything_and_local_servers_need_no_key(self):
        name, spec = make_spec("groq")
        self.assertEqual((name, spec["url"], spec["needs_key"]), ("groq", "https://api.groq.com/openai/v1", True))
        self.assertTrue(spec["key_url"].startswith("https://"))
        self.assertFalse(make_spec("lmstudio")[1]["needs_key"])
        self.assertFalse(make_spec("mine", url="http://localhost:9000/v1")[1]["needs_key"])
        self.assertTrue(make_spec("mine", url="https://llm.example.org/v1")[1]["needs_key"])

    def test_cli_add_list_use_and_remove(self):
        url = self.state.url("local")
        self.assertEqual(cli.main(["--add-provider", "lab", "--url", url, "--model", "llama3", "--label", "Lab box", "--no-key"]), 0)
        stored = settings_mod.load()
        self.assertEqual(stored["custom_providers"]["lab"]["url"], url)
        self.assertEqual(providers.resolve("lab"), "lab")
        self.assertEqual(providers.menu()[-2], ("8", "lab", "Lab box"))           # built-ins keep 1-7
        out = io.StringIO()
        with mock.patch.object(sys, "stdout", out):
            self.assertEqual(cli.main(["--list-providers"]), 0)
        self.assertIn("[custom: %s]" % url, out.getvalue())
        adapter = providers.build("lab", helpers.DictKeystore(), stored)
        self.assertEqual(adapter.candidates()[0], "llama3")                         # saved model wins
        result = adapter.generate(SYSTEM, "text")
        self.assertTrue(result.text)
        self.assertNotIn("Authorization", self.state.calls("/local/chat/completions")[-1][2])
        self.assertEqual(cli.main(["--remove-provider", "lab"]), 0)
        self.assertNotIn("lab", settings_mod.load()["custom_providers"])
        self.assertIsNone(providers.resolve("lab"))
        self.assertEqual(cli.main(["--remove-provider", "lab"]), 1)

    def test_cli_rejects_a_builtin_name(self):
        self.assertEqual(cli.main(["--add-provider", "openai", "--url", "https://x.example/v1"]), 1)

    def test_run_overrides_point_the_provider_elsewhere(self):
        args = cli.build_parser().parse_args(["x", "-P", "local", "--base-url", "http://127.0.0.1:9/v1/", "--model", "qwen3:8b"])
        settings = cli.apply_run_provider_overrides(cli.apply_overrides(settings_mod.load(), args), args, "local")
        self.assertEqual(settings["base_urls"]["local"], "http://127.0.0.1:9/v1")
        self.assertEqual(settings["models"]["local"], "qwen3:8b")
        self.assertNotIn("local", settings_mod.load()["base_urls"])                # never saved
        args = cli.build_parser().parse_args(["x", "--search-url", "https://search.example.org/"])
        settings = cli.apply_overrides(settings_mod.load(), args)
        self.assertEqual((settings["searxng_url"], settings["research_mode"]), ("https://search.example.org", "searxng"))
        with self.assertRaises(SystemExit):
            cli.apply_overrides(settings_mod.load(), cli.build_parser().parse_args(["x", "--base-url", "ftp://nope"]))

    def test_add_search_saves_searxng(self):
        self.assertEqual(cli.main(["--add-search", "https://search.example.org/"]), 0)
        self.assertEqual(settings_mod.load()["searxng_url"], "https://search.example.org")

    def test_web_endpoint_adds_and_removes_and_state_lists_key_links(self):
        status, body = webui.edit_custom_provider({"action": "presets"})
        self.assertIn("openrouter", [p["name"] for p in body["presets"]])
        status, body = webui.edit_custom_provider({"action": "add", "name": "openrouter"})
        self.assertEqual((status, body["provider"]["url"]), (200, "https://openrouter.ai/api/v1"))
        self.assertEqual(webui.edit_custom_provider({"action": "add", "name": "bad name", "url": "x"})[0], 400)
        state = webui.public_state(mock.Mock(keystore=helpers.DictKeystore(), job=None, host="127.0.0.1"))
        rows = {p["id"]: p for p in state["providers"]}
        self.assertTrue(rows["openrouter"]["custom"] and rows["openrouter"]["needs_key"])
        for pid in ("openai", "anthropic", "gemini", "perplexity", "xai", "deepseek"):
            self.assertTrue(rows[pid]["key_url"].startswith("https://"), pid)
        self.assertTrue(all(s["key_url"].startswith("https://") for s in state["services"]))
        self.assertNotIn("custom_providers", state["settings"])
        self.assertEqual(webui.edit_custom_provider({"action": "remove", "name": "openrouter"})[0], 200)
        self.assertEqual(webui.edit_custom_provider({"action": "remove", "name": "openrouter"})[0], 404)


class UninstallTests(helpers.IsolatedCase):
    def setUp(self):
        super().setUp()
        os.environ["UVT_BIN_DIR"] = os.path.join(self.home, "bin")
        self.addCleanup(os.environ.pop, "UVT_BIN_DIR", None)
        integrate.write_launcher()
        settings_mod.save(settings_mod.load())
        with open(env.log_file(), "w", encoding="utf-8") as handle:
            handle.write("log\n")
        os.makedirs(env.output_dir(), exist_ok=True)
        with open(os.path.join(env.output_dir(), "UVT_2026-01-01_000000_x.md"), "w", encoding="utf-8") as handle:
            handle.write("# report\n")

    def test_dry_run_removes_nothing(self):
        self.assertEqual(uninstall.run(assume_yes=True, dry_run=True), 0)
        self.assertTrue(os.path.isdir(env.config_dir()))

    def test_removes_ours_keeps_reports_and_foreign_files(self):
        foreign = os.path.join(os.environ["UVT_BIN_DIR"], "uvt-other")
        with open(foreign, "w", encoding="utf-8") as handle:
            handle.write("not ours\n")
        launcher = [i.path for i in uninstall.plan() if i.what == "'uvt' command"]
        self.assertEqual(len(launcher), 1)
        self.assertEqual(uninstall.run(assume_yes=True), 0)
        self.assertFalse(os.path.exists(launcher[0]))
        self.assertFalse(os.path.exists(env.config_dir()))
        self.assertTrue(os.path.isfile(foreign))
        self.assertTrue(os.listdir(env.output_dir()))                            # reports kept unless asked

    def test_reports_go_only_when_asked(self):
        self.assertEqual(uninstall.run(assume_yes=True, include_reports=True), 0)
        self.assertFalse(os.path.exists(env.output_dir()))

    def test_never_treats_a_home_folder_as_an_install(self):
        self.assertFalse(uninstall._looks_like_install(self.home))
        self.assertFalse(uninstall._looks_like_install(os.sep))
        folder = os.path.join(self.home, "elsewhere")
        os.makedirs(os.path.join(folder, "venv"))
        self.assertFalse(uninstall._looks_like_install(folder))                   # a venv alone is not enough
        with open(os.path.join(folder, "uvt.pyz"), "wb") as handle:
            handle.write(b"PK")
        self.assertTrue(uninstall._looks_like_install(folder))

    def test_clear_log(self):
        self.assertEqual(cli.main(["--clear-log"]), 0)
        self.assertFalse(os.path.exists(env.log_file()))


class BannerAndColorTests(unittest.TestCase):
    def tearDown(self):
        console.set_color(None)

    def test_banner_always_fits(self):
        for unicode in (True, False):
            for width in (20, 28, 40, 60, 79, 120):
                lines = console.banner_lines("2.0.0", width=width, unicode=unicode)
                self.assertTrue(lines)
                self.assertTrue(all(len(line) <= width for line in lines), (unicode, width, lines))
        self.assertEqual(len(console.banner_lines("2.0.0", width=120, unicode=True)), 6)       # side by side
        self.assertTrue(all(ord(c) < 128 for line in console.banner_lines("2.0.0", 120, unicode=False) for c in line))

    def test_banner_is_skipped_when_not_a_terminal(self):
        out = io.StringIO()
        with mock.patch.object(sys, "stdout", out):
            console.banner("2.0.0")
        self.assertEqual(out.getvalue(), "")

    def test_colour_only_on_a_terminal_and_never_with_no_color(self):
        console.set_color(None)
        with mock.patch.object(sys, "stdout", io.StringIO()):
            self.assertFalse(console.color_enabled())                        # a pipe
        console.set_color(None)
        tty = mock.Mock(isatty=lambda: True, write=lambda s: None, flush=lambda: None, encoding="utf-8")
        with mock.patch.object(sys, "stdout", tty), mock.patch.dict(os.environ, {"NO_COLOR": "1"}):
            self.assertFalse(console.color_enabled())
        console.set_color(True)
        painted = console._paint_tag(console.format_status("OK", "done", 60), "OK")
        self.assertIn("\033[", painted)
        self.assertIn("[OK]", painted)                                        # the tag text stays: colour is never the only signal

    def test_cli_flag_turns_colour_off(self):
        console.set_color(True)
        with mock.patch.object(cli, "dispatch", lambda args: 0):
            self.assertEqual(cli.main(["--no-color", "--show-settings"]), 0)
        self.assertFalse(console.color_enabled())


class DisclaimerTests(unittest.TestCase):
    def test_full_report_warns_that_ai_can_be_wrong(self):
        text = report.disclaimer(analysed=True)
        self.assertIn("AI model and can be wrong", text)
        self.assertIn("third-party video", text)

    def test_transcript_only_report_skips_the_ai_line(self):
        text = report.disclaimer(analysed=False)
        self.assertNotIn("AI model", text)
        self.assertIn("may mishear words", text)

    def test_report_ends_with_the_disclaimer(self):
        built = report.build_report({"title": "T", "url": "https://x.test/v"}, None, "hello there", [], failure_note="skipped")
        self.assertTrue(built.rstrip().endswith(report.disclaimer(analysed=False)))


class UploadFileTests(helpers.IsolatedCase):
    def test_same_name_in_the_same_second_gets_a_suffix(self):
        folder = env.ensure_dir(os.path.join(self.home, "up"))
        with mock.patch.object(webui.time, "strftime", return_value="20260101_000000"):
            first, fd1 = webui.create_upload_file(folder, "clip.mp4")
            second, fd2 = webui.create_upload_file(folder, "clip.mp4")
        os.close(fd1)
        os.close(fd2)
        self.assertNotEqual(first, second)
        self.assertTrue(second.endswith("20260101_000000_clip-2.mp4"))

    def test_free_space_check(self):
        usage = mock.Mock(free=webui.UPLOAD_SPARE_BYTES + 10)
        with mock.patch.object(webui.shutil, "disk_usage", return_value=usage):
            self.assertTrue(webui.has_room_for(self.home, 10))
            self.assertFalse(webui.has_room_for(self.home, 11))
        with mock.patch.object(webui.shutil, "disk_usage", side_effect=OSError):
            self.assertTrue(webui.has_room_for(self.home, 10 ** 15))


if __name__ == "__main__":
    unittest.main()
