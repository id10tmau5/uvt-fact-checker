# ==============================================================================
#  Script Name      : test_browser.py
#  Author           : Rocky Cooper (id10tmau5)
#  Version          : 2.0.0
#  Description      : Drives the web interface in a real headless browser:
#                     page load under the Content-Security-Policy, starting a
#                     job, live progress, opening a report, saving settings
#                     and a hostile report that tries to inject script.
#                     Skipped automatically when Playwright or Chrome is not
#                     installed.
#  Requirements     : Python 3.9+, playwright (optional), Chrome/Chromium (optional)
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

    def test_full_flow_in_the_browser(self):
        self.open()
        self.page.locator("#ver", has_text="v2.").wait_for()
        self.assertNotIn("#t=", self.page.url)                                    # the token is removed from the address bar
        self.assertEqual(self.page.locator("#provider option").count(), 8)
        self.page.fill("#source", "https://youtu.be/abc")
        self.page.select_option("#provider", "deepseek")
        self.page.click("#start")
        self.page.wait_for_selector("#result button", timeout=60000)
        log = self.page.inner_text("#log")
        for expected in ("--- Source ---", "--- Transcription ---", "--- Fact-check research ---", "[DONE]"):
            self.assertIn(expected, log)
        self.assertIn("Report saved", self.page.inner_text("#checkmsg"))
        self.page.click("#result button")
        self.page.wait_for_selector("#reportbody h2")
        body = self.page.inner_html("#reportbody")
        self.assertIn("<h2>1. Shareable Debunk</h2>", body)
        self.assertIn("<strong>Verdict:</strong> FALSE", body)
        self.assertGreater(self.page.locator("#reportbody li").count(), 10)
        self.page.click("#back")
        self.assertEqual(self.page.locator("#reports tr").count(), 1)
        self.assertEqual(self.errors, [])                                          # no script errors, no CSP violations

    def test_settings_and_keys_from_the_page(self):
        self.open()
        self.page.locator("#ver", has_text="v2.").wait_for()
        self.page.click("nav button[data-tab=settings]")
        self.page.select_option("#s-quality", "best")
        self.page.fill("#s-max_claims", "3")
        self.page.click("#savesettings")
        self.page.locator("#setmsg.ok, #setmsg.bad").wait_for()
        self.assertEqual(self.page.inner_text("#setmsg"), "Settings saved.")
        saved = settings_mod.load()
        self.assertEqual((saved["quality"], saved["max_claims"]), ("best", 3))
        self.page.wait_for_load_state("networkidle")
        row = self.page.locator("#keys tr", has_text="Brave Search")
        row.locator("input").fill("brave-key-123")
        row.locator("button").click()
        self.page.locator("#keymsg", has_text="Saved.").wait_for()
        self.assertEqual(self.keystore.get("brave"), "brave-key-123")
        self.assertNotIn("brave-key-123", self.page.content())                    # the key is never echoed back
        self.assertEqual(self.errors, [])

    def test_wrong_token_shows_a_clear_message(self):
        self.open(token="wrong")
        self.page.wait_for_selector("#fatal:not(.hidden)")
        self.assertIn("session token", self.page.inner_text("#fatal"))

    def test_hostile_report_cannot_run_script(self):
        folder = env.ensure_dir(env.output_dir())
        with open(os.path.join(folder, "UVT_hostile.md"), "w", encoding="utf-8") as handle:
            handle.write(HOSTILE_REPORT)
        self.open()
        self.page.locator("#ver", has_text="v2.").wait_for()
        self.page.click("nav button[data-tab=reports]")
        self.page.click("#reports a")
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
