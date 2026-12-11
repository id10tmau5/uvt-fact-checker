# ==============================================================================
#  Script Name      : test_browser.py
#  Author           : Rocky Cooper (id10tmau5)
#  Version          : 2.1.1
#  Description      : Drives the web interface in a real headless browser:
#                     page load under the Content-Security-Policy, starting a
#                     job, live progress, opening a report, saving settings
#                     a hostile report that tries to inject script, and Stop /
#                     Start / Shut down with the standby listener and offline copy.
#                     Skipped automatically when Playwright or Chrome is not
#                     installed.
#  Requirements     : Python 3.10+, playwright (optional), Chrome/Chromium (optional)
#  Associated Files : src/uvt/webui.py, src/uvt/webui.html, tests/mock_services.py
# ==============================================================================
"""Browser-level tests for the web interface (optional dependencies)."""

import os
import shutil
import threading
import unittest

import helpers
import mock_services
from uvt import console, deps, env, settings as settings_mod, webui

try:
    from playwright.sync_api import sync_playwright
except ImportError:      # the suite must still run without Playwright
    sync_playwright = None

CHROME = shutil.which("google-chrome") or shutil.which("chromium") or shutil.which("chromium-browser")

HOSTILE_REPORT = """# UVT GENERATED REPORT

- **Title:** <img src=x onerror="window.pwned=1">

## 8. Research Sources

1. [evil](https://evil.example/b,https://evil.example/onmouseover=window.pwned=1//) - other
2. [js](javascript:window.pwned=1)

<script>window.pwned = 1</script>
See https://evil.example/a,https://evil.example/"onmouseover=window.pwned=1//
"""


@unittest.skipUnless(sync_playwright and CHROME, "Playwright and Chrome are needed for browser tests")
class BrowserTests(helpers.IsolatedCase):
    @classmethod
    def setUpClass(cls):
        cls.mock_server, cls.mock = mock_services.start()

    @classmethod
    def tearDownClass(cls):
        cls.mock_server.shutdown()
        cls.mock_server.server_close()

    def setUp(self):
        super().setUp()
        self.addCleanup(helpers.install_fake_media_modules())
        original = deps.check
        deps.check = lambda deep=False: [{"name": "all", "kind": "python", "ok": True, "detail": "ok"}]
        self.addCleanup(lambda: setattr(deps, "check", original))
        settings_mod.save(helpers.make_settings(self.mock, research_mode="none"))
        self.keystore = helpers.DictKeystore(deepseek="k")
        self.web, self.state = webui.make_server("127.0.0.1", 0, self.keystore, token="browser-token")
        threading.Thread(target=self.web.serve_forever, daemon=True).start()
        console.add_sink(self.state.log_sink)
        self.addCleanup(lambda: console.remove_sink(self.state.log_sink))
        self.addCleanup(self.web.server_close)
        self.addCleanup(self.web.shutdown)
        self.base = "http://127.0.0.1:%d/" % self.web.server_address[1]
        self.play = sync_playwright().start()
        self.addCleanup(self.play.stop)
        self.browser = self.play.chromium.launch(executable_path=CHROME, headless=True, args=["--no-sandbox"])
        self.addCleanup(self.browser.close)
        self.page = self.browser.new_page()
        self.errors = []
        self.page.on("console", lambda message: self.errors.append(message.text) if message.type == "error" else None)
        self.page.on("pageerror", lambda error: self.errors.append(str(error)))

    def open(self, token="browser-token"):
        self.page.goto(self.base + ("#t=" + token if token else ""))

    def wait_ready(self):
        self.page.locator("#ver", has_text="v2.").wait_for()

    def shot(self, name):
        folder = os.environ.get("UVT_SCREENSHOTS")
        if folder:
            os.makedirs(folder, exist_ok=True)
            self.page.screenshot(path=os.path.join(folder, name + ".png"), full_page=True)

    def test_full_flow_in_the_browser(self):
        self.page.set_viewport_size({"width": 412, "height": 900})
        self.open()
        self.wait_ready()
        self.assertNotIn("#t=", self.page.url)                                    # the token is removed from the address bar
        self.assertEqual(self.page.locator("#provider option").count(), 8)
        self.page.fill("#source", "https://youtu.be/abc")
        self.page.select_option("#provider", "deepseek")
        self.page.click("#start")
        self.page.locator("#runstatus", has_text="Complete").wait_for(timeout=60000)
        self.shot("1-dashboard")
        self.assertEqual(self.page.locator("#phases .led.done").count() + self.page.locator("#phases .led.warn").count()
                         + self.page.locator("#phases .led.skipped").count(), 8)
        self.assertGreater(self.page.locator("#claims .verdict").count(), 0)
        self.assertIn("Models used", self.page.inner_text("#engines"))
        self.assertTrue(self.page.locator("#consolebox").is_hidden())             # the console is a secondary view
        self.page.click("#consoletoggle")
        log = self.page.inner_text("#console")
        for expected in ("--- Source ---", "--- Transcription ---", "--- Fact-check research ---", "[DONE]"):
            self.assertIn(expected, log)
        self.shot("2-console")
        self.page.click("#consoletoggle")
        self.page.click("#openreport")
        self.page.wait_for_selector("#reportbody h2")
        self.assertIn("Shareable Debunk", self.page.inner_text("#reportbody"))
        # sections: pick one claim and copy only that
        self.page.click("#secnav button:has-text('Claim-by-Claim Findings')")
        self.page.locator("#claimpick button").nth(1).click()
        self.assertIn("Claim 1", self.page.inner_text("#reportbody"))
        self.assertNotIn("Shareable Debunk", self.page.inner_text("#reportbody"))
        self.shot("3-viewer-claim")
        # notes and tags
        self.page.fill("#vnotes", "Checked for Alex")
        self.page.fill("#vtaginput", "#family work")
        self.page.click("#vsave")
        self.page.locator("#vsavemsg", has_text="Saved.").wait_for()
        self.page.click("#vlock")
        self.page.locator("#vdelete[disabled]").wait_for()
        self.page.click("#back")
        self.page.locator("#rlist .ritem").first.wait_for()
        self.assertIn("#family", self.page.inner_text("#rlist"))
        self.assertIn("Checked for Alex", self.page.inner_text("#rlist"))
        self.shot("4-library")
        self.page.fill("#q", "#work")
        self.page.wait_for_timeout(600)
        self.assertEqual(self.page.locator("#rlist .ritem").count(), 1)
        self.page.fill("#q", "nothing-matches-this")
        self.page.wait_for_timeout(600)
        self.assertIn("No reports match", self.page.inner_text("#rlist"))
        self.page.fill("#q", "")
        self.page.wait_for_timeout(600)
        # delete all keeps the locked report
        self.page.click("#selectmode")
        self.page.once("dialog", lambda dialog: dialog.accept())
        self.page.click("#delall")
        self.page.locator("#toast", has_text="locked report").wait_for()
        self.assertEqual(self.page.locator("#rlist .ritem").count(), 1)
        self.assertEqual(self.errors, [])                                          # no script errors, no CSP violations

    def test_settings_keys_and_system_tabs(self):
        self.page.set_viewport_size({"width": 412, "height": 900})
        self.open()
        self.wait_ready()
        self.page.click(".tabs button[data-tab=settings]")
        self.page.select_option("#s-quality", "best")
        self.page.fill("#s-max_claims", "3")
        self.page.click("#savesettings")
        self.page.locator("#setmsg.ok, #setmsg.bad").wait_for()
        self.assertEqual(self.page.inner_text("#setmsg"), "Settings saved.")
        saved = settings_mod.load()
        self.assertEqual((saved["quality"], saved["max_claims"]), ("best", 3))
        self.page.click(".tabs button[data-tab=keys]")
        row = self.page.locator("#keys .keyrow", has_text="Brave Search")
        row.locator("input").fill("brave-key-123")
        row.locator(".btn.primary").click()
        self.page.locator("#keys .keyrow", has_text="Brave Search").locator(".chip.ok").wait_for()
        self.assertEqual(self.keystore.get("brave"), "brave-key-123")
        self.assertNotIn("brave-key-123", self.page.content())                    # the key is never echoed back
        self.page.locator("#keys .keyrow", has_text="DeepSeek").locator("[data-a=test]").click()
        self.page.locator("#keys .keyrow", has_text="DeepSeek").locator(".msg.ok").wait_for()
        self.shot("5-keys")
        from uvt import health

        health.mark("model:gemini:models/gemini-3.7-flash", 3600, "timed out")
        self.page.click(".tabs button[data-tab=system]")
        self.page.locator("#holds td", has_text="gemini-3.7-flash").wait_for()
        self.page.locator("#doctor .led.done").first.wait_for()
        self.assertIn("unknown", self.page.inner_text("#updinfo"))
        self.shot("6-system")
        self.page.click("#holds button:has-text('Clear')")
        self.page.locator("#holds", has_text="Nothing is held").wait_for()
        self.assertEqual(self.errors, [])

    def test_reload_after_stop_shows_uvt_screen_and_reconnects(self):
        self.open()
        self.wait_ready()
        self.page.evaluate("() => navigator.serviceWorker.ready")
        self.page.reload()                                                        # this load goes through the worker and is kept
        self.wait_ready()
        self.page.wait_for_function("() => caches.keys().then(k => k.length > 0)")
        port = self.web.server_address[1]
        self.page.click(".tabs button[data-tab=system]")
        self.page.once("dialog", lambda dialog: dialog.accept())
        self.page.click("#stop")
        self.page.locator("#fatal:not(.hidden)").wait_for()
        self.web.close_connections()                                              # as the real server does after Stop
        self.page.reload()
        self.page.locator("#fatalmsg", has_text="not running").wait_for(timeout=15000)
        self.shot("8-stopped")
        # starting it again (widget / uvt --gui) brings the page back without touching it
        again, state = webui.make_server("127.0.0.1", port, self.keystore, token="browser-token")
        threading.Thread(target=again.serve_forever, daemon=True).start()
        self.addCleanup(again.server_close)
        self.addCleanup(again.shutdown)
        self.wait_ready()
        self.assertTrue(self.page.locator("#fatal").is_hidden())

    def test_stop_keeps_a_start_button_and_offline_copy_buttons(self):
        import socket
        import time

        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        self.assertEqual(webui.start_background("127.0.0.1", port, open_browser=False), 0)
        self.addCleanup(webui.stop_running)
        token = webui.running_session()["token"]
        self.page.goto("http://127.0.0.1:%d/#t=%s" % (port, token))
        self.wait_ready()
        self.page.evaluate("() => navigator.serviceWorker.ready")
        self.page.click(".tabs button[data-tab=system]")
        self.page.locator("#offinfo", has_text="Registered").wait_for()
        self.assertTrue(self.page.locator("#shutdown").is_visible())              # background mode: both buttons
        # offline copy: rebuild, then clear
        self.page.click("#offrebuild")
        self.page.locator("#offmsg", has_text="rebuilt").wait_for()
        self.page.locator("#offinfo", has_text="Saved").wait_for()
        self.page.click("#offclear")
        self.page.locator("#offmsg", has_text="removed").wait_for()
        self.page.locator("#offinfo", has_text="Not registered").wait_for()
        self.assertEqual(self.page.evaluate("() => caches.keys().then(k => k.length)"), 0)
        self.page.click("#offrebuild")
        self.page.locator("#offmsg", has_text="rebuilt").wait_for()
        # Stop: the page turns into the stopped screen with Start
        self.page.once("dialog", lambda dialog: dialog.accept())
        self.page.click("#stop")
        self.page.locator("#fstart:visible").wait_for(timeout=20000)
        self.assertEqual(self.page.inner_text("#fataltitle"), "UVT is stopped")
        self.page.reload()                                                        # served by the standby listener itself
        self.page.locator("#fstart:visible").wait_for(timeout=20000)
        self.shot("9-standby")
        self.assertTrue(webui.running_session()["standby"])
        self.page.click("#fstart")
        self.wait_ready()
        self.page.locator("#fatal").wait_for(state="hidden", timeout=20000)
        self.assertFalse(webui.running_session()["standby"])
        # Stop from outside (the notification's Stop button) is noticed by the open page
        self.assertEqual(webui.stop_running(standby=True), 0)
        self.page.locator("#fstart:visible").wait_for(timeout=40000)
        # Shut down completely from the stopped screen; a reload then shows the offline copy
        self.page.once("dialog", lambda dialog: dialog.accept())
        self.page.click("#fshutdown")
        self.page.locator("#fatalmsg", has_text="shut down").wait_for()
        deadline = time.time() + 15
        while time.time() < deadline and webui.running_session():
            time.sleep(0.2)
        self.assertIsNone(webui.running_session())
        self.page.reload()
        self.page.locator("#fatalmsg", has_text="not running").wait_for(timeout=15000)
        self.assertTrue(self.page.locator("#fataloffline").is_visible())
        self.assertIn("in a terminal", self.page.inner_text("#fatalmsg"))       # desktop wording, not the widget
        self.shot("10-off")
        # the widget (or Start in the "off" notification) brings the open tab back
        self.assertEqual(webui.start_background("127.0.0.1", port, open_browser=False), 0)
        self.wait_ready()
        self.page.locator("#fatal").wait_for(state="hidden", timeout=20000)
        self.assertEqual([e for e in self.errors if "ERR_CONNECTION_REFUSED" not in e and "503" not in e
                          and "Failed to fetch" not in e and "ERR_FAILED" not in e], [])

    def test_console_card_opens_and_closes_without_a_check(self):
        self.open()
        self.wait_ready()
        self.page.click("#consoletoggle0")
        self.page.locator("#consolebox").wait_for(state="visible")
        self.assertTrue(self.page.locator("#run").is_visible())                  # the card view, shown idle
        self.assertEqual(self.page.inner_text("#runstatus").strip().lower(), "idle")
        self.assertFalse(self.page.locator("#consoletoggle").is_visible())       # one Show console button only
        self.assertFalse(self.page.locator("#cancel").is_visible())
        self.assertEqual(self.page.inner_text("#consoletoggle0"), "Hide console")
        self.shot("11-idle-console")
        self.page.click("#consoletoggle0")
        self.page.locator("#run").wait_for(state="hidden")                       # closes the card again
        self.assertEqual(self.page.inner_text("#consoletoggle0"), "Show console")
        self.assertEqual(self.errors, [])

    def test_lost_tab_reconnects_without_a_restart(self):
        self.open()
        self.wait_ready()
        self.page.goto(self.base)                                                 # bare address, as after closing the tab
        self.wait_ready()                                                         # the browser kept the session token
        self.state.token = "rotated-token"                                        # e.g. "New session link" from another device
        self.page.goto(self.base)
        self.page.wait_for_selector("#fatal:not(.hidden)")
        self.assertIn("no longer valid", self.page.inner_text("#fatalmsg"))
        self.page.fill("#relink", "http://127.0.0.1/#t=rotated-token")
        self.page.click("#relinkgo")
        self.wait_ready()
        self.page.click(".tabs button[data-tab=system]")
        self.page.locator("#sessinfo", has_text="Foreground").wait_for()
        self.page.click("#sessshow")
        self.assertIn("#t=rotated-token", self.page.input_value("#sesslink"))
        self.shot("7-session")
        self.assertEqual([e for e in self.errors if "401" not in e], [])

    def test_wrong_token_shows_a_clear_message(self):
        self.open(token="wrong")
        self.page.wait_for_selector("#fatal:not(.hidden)")
        self.assertIn("no longer valid", self.page.inner_text("#fatal"))

    def test_hostile_report_cannot_run_script(self):
        folder = env.ensure_dir(env.output_dir())
        with open(os.path.join(folder, "UVT_hostile.md"), "w", encoding="utf-8") as handle:
            handle.write(HOSTILE_REPORT)
        self.open()
        self.page.locator("#ver", has_text="v2.").wait_for()
        self.page.click(".tabs button[data-tab=reports]")
        self.page.click("#rlist .ritem .main")
        self.page.click("#secnav button:has-text('Full report')")
        self.page.wait_for_selector("#reportbody h1")
        for link in self.page.locator("#reportbody a").all():
            link.hover()
        self.page.wait_for_timeout(300)
        self.assertIsNone(self.page.evaluate("window.pwned || null"))
        self.assertEqual(self.page.locator("#reportbody img, #reportbody script").count(), 0)
        handlers = self.page.evaluate(
            "Array.from(document.querySelectorAll('#reportbody *')).filter(function (e) {"
            " return Array.from(e.attributes).some(function (a) { return a.name.indexOf('on') === 0; }); }).length")
        self.assertEqual(handlers, 0)
        hrefs = self.page.evaluate("Array.from(document.querySelectorAll('#reportbody a')).map(function (a) { return a.getAttribute('href'); })")
        self.assertTrue(hrefs and all(href.startswith("https://") for href in hrefs), hrefs)


if __name__ == "__main__":
    unittest.main()
