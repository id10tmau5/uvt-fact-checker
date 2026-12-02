# ==============================================================================
#  Script Name      : test_net.py
#  Author           : Rocky Cooper (id10tmau5)
#  Version          : 2.1.0
#  Description      : Tests for net.py: HTTP status classification, the
#                     quota-versus-rate-limit decision, Retry-After parsing,
#                     timeouts and network errors.
#  Requirements     : Python 3.10+
#  Associated Files : src/uvt/net.py, tests/mock_services.py
# ==============================================================================
"""Tests for the HTTP layer."""

import unittest

import helpers  # noqa: F401  (sets up the import path)
import mock_services
from uvt import net


class ClassifyTests(unittest.TestCase):
    def test_status_table(self):
        expected = {400: net.BAD_REQUEST, 401: net.AUTH, 403: net.AUTH, 404: net.NOT_FOUND, 408: net.TIMEOUT,
                    409: net.SERVER, 500: net.SERVER, 502: net.SERVER, 503: net.SERVER, 504: net.TIMEOUT, 402: net.QUOTA}
        for status, kind in expected.items():
            self.assertEqual(net.classify_http(status, ""), kind, status)

    def test_retryable_and_fallback_sets(self):
        for kind in (net.RATE_LIMIT, net.SERVER, net.TIMEOUT, net.NETWORK, net.EMPTY):
            self.assertIn(kind, net.RETRYABLE)
        for kind in (net.AUTH, net.BLOCKED):
            self.assertNotIn(kind, net.RETRYABLE)

    def test_gemini_daily_quota_is_hard_even_though_it_contains_generate(self):
        # v1 looked for the substring "rate", which is inside "generate", so this was never detected.
        text = ("RESOURCE_EXHAUSTED | You exceeded your current quota, please check your plan and billing details. "
                "Quota exceeded for metric: generativelanguage.googleapis.com/generate_content_free_tier_requests | "
                "GenerateRequestsPerDayPerProjectPerModel-FreeTier")
        self.assertEqual(net.classify_http(429, text), net.QUOTA)

    def test_gemini_per_minute_limit_is_retryable(self):
        text = ("RESOURCE_EXHAUSTED | You exceeded your current quota, please check your plan and billing details. "
                "Please retry in 37s. | GenerateRequestsPerMinutePerProjectPerModel-FreeTier")
        self.assertEqual(net.classify_http(429, text, retry_after=37.0), net.RATE_LIMIT)

    def test_openai_insufficient_quota_is_hard(self):
        self.assertEqual(net.classify_http(429, "insufficient_quota | You exceeded your current quota"), net.QUOTA)

    def test_400s_that_are_really_key_or_credit_problems(self):
        self.assertEqual(net.classify_http(400, "INVALID_ARGUMENT | API key not valid. Please pass a valid API key."), net.AUTH)
        self.assertEqual(net.classify_http(400, "invalid_request_error | Your credit balance is too low to access the API."), net.QUOTA)
        self.assertEqual(net.classify_http(400, "Unsupported parameter: tools"), net.BAD_REQUEST)

    def test_plain_rate_limit_is_retryable(self):
        self.assertEqual(net.classify_http(429, "rate_limit_error | Rate limit reached for requests"), net.RATE_LIMIT)
        self.assertEqual(net.classify_http(429, ""), net.RATE_LIMIT)

    def test_url_helpers(self):
        self.assertEqual(net.join_url("http://a/b/", "/c"), "http://a/b/c")
        self.assertEqual(net.with_query("http://a/s", {"q": "x y", "skip": ""}), "http://a/s?q=x+y")
        self.assertTrue(net.is_http_url("https://example.org/x"))
        for bad in ("javascript:alert(1)", "ftp://x", "example.org", "", None):
            self.assertFalse(net.is_http_url(bad), bad)


class RequestTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server, cls.state = mock_services.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def test_success_and_header_auth(self):
        payload = net.request_json(self.state.url("openai/models"), headers={"Authorization": "Bearer sk-test"})
        self.assertIn("data", payload)
        self.assertEqual(self.state.calls("/openai/models")[-1][2].get("Authorization"), "Bearer sk-test")

    def test_http_error_carries_kind_status_and_message(self):
        self.state.script["openai:models"] = ["503"]
        with self.assertRaises(net.ApiError) as caught:
            net.request_json(self.state.url("openai/models"))
        self.assertEqual((caught.exception.kind, caught.exception.status), (net.SERVER, 503))
        self.assertEqual(str(caught.exception), "HTTP 503: scripted failure 503")     # one short sentence, no repeated codes
        self.assertEqual(caught.exception.short(), "HTTP 503")

    def test_retry_after_header_is_parsed(self):
        self.state.script["openai:models"] = ["429"]
        with self.assertRaises(net.ApiError) as caught:
            net.request_json(self.state.url("openai/models"))
        self.assertEqual(caught.exception.kind, net.RATE_LIMIT)
        self.assertEqual(caught.exception.retry_after, 1.0)

    def test_timeout(self):
        self.state.script["openai:models"] = ["timeout"]
        with self.assertRaises(net.ApiError) as caught:
            net.request_json(self.state.url("openai/models"), timeout=1)
        self.assertEqual(caught.exception.kind, net.TIMEOUT)

    def test_api_keys_do_not_follow_redirects_to_another_host(self):
        import http.server
        import threading

        target = self.state.url("openai/models").replace("127.0.0.1", "localhost")

        class Redirector(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(302)
                self.send_header("Location", target)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *args):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Redirector)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        before = len(self.state.calls("/openai/models"))
        try:
            with self.assertRaises(net.ApiError):
                net.request_json("http://127.0.0.1:%d/x" % server.server_address[1], headers={"Authorization": "Bearer SECRET"})
        finally:
            server.shutdown()
            server.server_close()
        self.assertEqual(len(self.state.calls("/openai/models")), before)

    def test_connection_refused_is_network_error(self):
        with self.assertRaises(net.ApiError) as caught:
            net.request_json("http://127.0.0.1:9/nothing", timeout=3)
        self.assertEqual(caught.exception.kind, net.NETWORK)


if __name__ == "__main__":
    unittest.main()
