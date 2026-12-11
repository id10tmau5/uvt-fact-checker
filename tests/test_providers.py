# ==============================================================================
#  Script Name      : test_providers.py
#  Author           : Rocky Cooper (id10tmau5)
#  Version          : 2.1.1
#  Description      : Tests for every provider adapter against synthetic
#                     fixtures: model ranking, normal and empty responses,
#                     400/401/403/404/429/5xx/timeout handling, safety blocks,
#                     fallback order, citations and the audit trail.
#  Requirements     : Python 3.10+
#  Associated Files : src/uvt/providers/*.py, tests/mock_services.py
# ==============================================================================
"""Tests for provider adapters and the shared retry/fallback logic."""

import unittest

import helpers
import mock_services
from uvt import net, providers
from uvt.providers import AllModelsFailed
from uvt.providers.gemini import extract_text

ALL = ("openai", "anthropic", "gemini", "perplexity", "xai", "deepseek", "local")
SYSTEM = "You extract checkable factual claims from part of a video transcript."


class ProviderCase(helpers.IsolatedCase):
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

    def make(self, provider_id, **overrides):
        settings = helpers.make_settings(self.state, **overrides)
        return providers.BY_ID[provider_id](api_key="test-key", settings=settings)


class RankingTests(ProviderCase):
    def test_openai_never_picks_image_audio_or_dated_models(self):
        ranked = self.make("openai").candidates()
        self.assertEqual(ranked[0], "gpt-5.5-mini")           # balanced tier, newest
        self.assertEqual(ranked, ["gpt-5.5-mini", "gpt-5-mini", "gpt-5-nano", "gpt-5.5"])
        self.assertEqual(self.make("openai", quality="best").candidates()[0], "gpt-5.5")
        self.assertEqual(self.make("openai", quality="fast").candidates()[0], "gpt-5-nano")

    def test_gemini_numeric_version_sort_and_stable_only(self):
        ranked = self.make("gemini").candidates()
        self.assertEqual(ranked, ["models/gemini-3.10-flash", "models/gemini-3.7-flash", "models/gemini-3.5-flash-lite",
                                  "models/gemini-3.5-pro", "models/gemini-3.6-flash"])     # other tiers before older siblings
        self.assertNotIn("models/gemini-3.7-flash-preview", ranked)
        self.assertNotIn("models/gemini-3.1-flash-image", ranked)

    def test_anthropic_tiers_and_recency(self):
        self.assertEqual(self.make("anthropic").candidates()[:2], ["claude-sonnet-5-5", "claude-sonnet-4-5-20250929"])
        self.assertEqual(self.make("anthropic", quality="fast").candidates()[0], "claude-haiku-5-5")

    def test_xai_skips_image_models_and_prefers_flagship(self):
        ranked = self.make("xai").candidates()
        self.assertEqual(ranked[0], "grok-4.7")
        self.assertNotIn("grok-imagine-2", ranked)

    def test_local_skips_embedding_models_and_honours_pin(self):
        self.assertEqual(self.make("local").candidates(), ["qwen3:8b", "llama3"])
        self.assertEqual(self.make("local", models={"local": "llama3"}).candidates()[0], "llama3")

    def test_fallback_list_used_when_discovery_fails(self):
        self.state.script["gemini:models"] = ["500"]
        ranked = self.make("gemini").candidates()
        self.assertEqual(ranked[0], "models/gemini-3.7-flash")
        self.assertIn("built-in fallback list", self.log_text())

    def test_bad_key_on_discovery_stops_immediately(self):
        self.state.script["openai:models"] = ["401"]
        with self.assertRaises(net.ApiError) as caught:
            self.make("openai").candidates()
        self.assertEqual(caught.exception.kind, net.AUTH)

    def test_registry_resolution(self):
        self.assertEqual(providers.resolve("3"), "gemini")
        self.assertEqual(providers.resolve("Claude"), "anthropic")
        self.assertEqual(providers.resolve("0"), "none")
        self.assertIsNone(providers.resolve("9"))
        self.assertIsNone(providers.resolve(""))
        self.assertEqual([row[0] for row in providers.menu()], ["1", "2", "3", "4", "5", "6", "7", "0"])


class BehaviourTests(ProviderCase):
    def first_model(self, provider_id):
        return self.make(provider_id).candidates()[0]

    def key(self, provider_id, model):
        return "%s:%s" % (provider_id, model)

    def test_normal_response_every_provider(self):
        for provider_id in ALL:
            with self.subTest(provider=provider_id):
                provider = self.make(provider_id)
                result = provider.generate(SYSTEM, "text")
                self.assertIn("Anthony Fauci", result.text)
                self.assertEqual(provider.models_used, [result.model])
                self.assertEqual(provider.attempts[-1]["outcome"], "success")

    def test_auth_header_not_url(self):
        self.make("gemini").generate(SYSTEM, "text")
        method, path, headers, body = self.state.calls(":generateContent")[-1]
        self.assertNotIn("key=", path)
        self.assertEqual({k.lower(): v for k, v in headers.items()}.get("x-goog-api-key"), "test-key")
        self.assertEqual(body["systemInstruction"]["parts"][0]["text"], SYSTEM)
        self.assertNotIn("SYSTEM:", body["contents"][0]["parts"][0]["text"])     # instructions are sent once

    def test_anthropic_token_budget_and_system_field(self):
        self.make("anthropic").generate(SYSTEM, "text")
        body = self.state.calls("/anthropic/messages")[-1][3]
        self.assertGreaterEqual(body["max_tokens"], 4096)       # v1 sent 1024 and truncated reports
        self.assertEqual(body["system"], SYSTEM)

    def test_transient_errors_are_retried_on_same_model(self):
        for provider_id in ALL:
            for action in ("429", "500", "502", "503", "empty"):
                with self.subTest(provider=provider_id, action=action):
                    provider = self.make(provider_id)
                    model = provider.candidates()[0]
                    self.state.script[self.key(provider_id, model)] = [action]
                    result = provider.generate(SYSTEM, "text")
                    self.assertEqual(result.model, model)
                    self.assertEqual([a["outcome"] for a in provider.attempts][-1], "success")
                    self.assertEqual(len(provider.attempts), 2)

    def test_timeouts_move_to_the_next_model_instead_of_waiting_again(self):
        for action in ("timeout", "504"):
            with self.subTest(action=action):
                provider = self.make("gemini", http_timeout=1)
                first, second = provider.candidates()[:2]
                self.state.script[self.key("gemini", first)] = [action, action, action]
                result = provider.generate(SYSTEM, "text")
                self.assertEqual(result.model, second)
                self.assertEqual(provider.attempts[0]["count"], 1)                    # v2.0.0 first build waited 3 x 120 s per model

    def test_one_request_cannot_hold_the_job_past_its_time_budget(self):
        from uvt.providers import base as provider_base

        saved = provider_base.MAX_CALL_SECONDS
        provider_base.MAX_CALL_SECONDS = -1
        self.addCleanup(lambda: setattr(provider_base, "MAX_CALL_SECONDS", saved))
        provider = self.make("gemini")
        provider.candidates()
        before = len(self.state.calls(":generateContent"))
        with self.assertRaises(AllModelsFailed):
            provider.generate(SYSTEM, "text")
        self.assertEqual(len(self.state.calls(":generateContent")), before)
        self.assertIn("Giving up on this request", self.log_text())

    def test_retries_exhausted_falls_back_to_next_model(self):
        for provider_id in ("openai", "anthropic", "gemini", "xai", "deepseek", "local", "perplexity"):
            with self.subTest(provider=provider_id):
                provider = self.make(provider_id)
                first, second = provider.candidates()[:2]
                self.state.script[self.key(provider_id, first)] = ["503", "503", "503"]
                result = provider.generate(SYSTEM, "text")
                self.assertEqual(result.model, second)
                self.assertEqual(provider.models_used, [second])            # the failed model is not credited
                self.assertEqual(provider.attempts[0], {"model": first, "outcome": "HTTP 503", "count": 3})
                self.assertEqual(provider.candidates()[0], second)          # the working model is promoted

    def test_missing_model_and_hard_quota_skip_without_retry(self):
        for action in ("404", "429-hard", "400"):
            with self.subTest(action=action):
                provider = self.make("gemini")
                first, second = provider.candidates()[:2]
                self.state.script[self.key("gemini", first)] = [action]
                result = provider.generate(SYSTEM, "text")
                self.assertEqual(result.model, second)
                self.assertEqual(provider.attempts[0]["count"], 1)

    def test_dead_models_are_not_offered_again(self):
        provider = self.make("gemini")
        first, second = provider.candidates()[:2]
        self.state.script[self.key("gemini", first)] = ["429-hard"]
        provider.generate(SYSTEM, "text")
        self.assertNotIn(first, provider.candidates())                                # out of quota for the rest of the run
        before = len(self.state.calls(first.split("/")[1] + ":generateContent"))
        provider.generate(SYSTEM, "text")
        self.assertEqual(len(self.state.calls(first.split("/")[1] + ":generateContent")), before)

    def test_unreadable_reply_is_retried_and_audited(self):
        provider = self.make("deepseek")
        original = provider.call
        seen = {"n": 0}

        def odd(model, system, user, **kwargs):
            seen["n"] += 1
            if seen["n"] == 1:
                raise AttributeError("'list' object has no attribute 'get'")
            return original(model, system, user, **kwargs)

        provider.call = odd
        result = provider.generate(SYSTEM, "text")
        self.assertEqual(result.model, "deepseek-chat")
        self.assertEqual(provider.attempts[0]["outcome"], "server")

    def test_auth_errors_stop_without_fallback(self):
        for provider_id in ALL:
            for action in ("401", "403"):
                with self.subTest(provider=provider_id, action=action):
                    provider = self.make(provider_id)
                    self.state.script[provider_id] = [action]
                    with self.assertRaises(net.ApiError) as caught:
                        provider.generate(SYSTEM, "text")
                    self.assertEqual(caught.exception.kind, net.AUTH)
                    self.assertEqual(len(provider.attempts), 1)

    def test_safety_block_is_not_bypassed_by_model_hopping(self):
        for provider_id in ALL:
            with self.subTest(provider=provider_id):
                provider = self.make(provider_id)
                self.state.script[provider_id] = ["block"]
                with self.assertRaises(net.ApiError) as caught:
                    provider.generate(SYSTEM, "text")
                self.assertEqual(caught.exception.kind, net.BLOCKED)
                self.assertEqual(len(provider.attempts), 1)
                self.assertEqual(provider.models_used, [])

    def test_all_models_failing_raises_with_last_error(self):
        provider = self.make("deepseek")
        self.state.script["deepseek"] = ["503"] * 12
        with self.assertRaises(AllModelsFailed) as caught:
            provider.generate(SYSTEM, "text")
        self.assertEqual(caught.exception.last_error.status, 503)
        self.assertEqual(provider.models_used, [])

    def test_native_search_citations(self):
        expected = {"openai": "https://www.sec.gov/c", "xai": "https://x.ai/source", "anthropic": "https://www.reuters.com/b",
                    "gemini": "https://vertexaisearch.cloud.google.com/redirect/abc", "perplexity": "https://www.nih.gov/p"}
        for provider_id, url in expected.items():
            with self.subTest(provider=provider_id):
                provider = self.make(provider_id)
                self.assertTrue(provider.native_search)
                result = provider.generate(SYSTEM, "text", web_search=True)
                self.assertIn(url, [c["url"] for c in result.citations])
                self.assertEqual(len({c["url"] for c in result.citations}), len(result.citations))
        self.assertFalse(self.make("deepseek").native_search)
        self.assertFalse(self.make("local").native_search)

    def test_web_search_tool_is_only_sent_when_requested(self):
        provider = self.make("openai")
        provider.generate(SYSTEM, "text")
        self.assertNotIn("tools", self.state.calls("/openai/responses")[-1][3])
        provider.generate(SYSTEM, "text", web_search=True)
        self.assertEqual(self.state.calls("/openai/responses")[-1][3]["tools"], [{"type": "web_search"}])

    def test_local_needs_no_key_and_sends_no_auth_header(self):
        settings = helpers.make_settings(self.state)
        provider = providers.BY_ID["local"](api_key="", settings=settings)
        self.assertFalse(provider.needs_key)
        provider.generate(SYSTEM, "text")
        self.assertNotIn("Authorization", self.state.calls("/local/chat/completions")[-1][2])


class HealthMemoryTests(ProviderCase):
    """A failure in one run makes the next run try that model last (seventh device run: 3 minutes of timeouts)."""

    def test_failed_models_are_tried_last_in_the_next_run(self):
        from uvt import health
        provider = self.make("gemini")
        first = provider.candidates()[0]
        self.state.script["gemini:%s" % first] = ["503", "503", "503"]
        result = provider.generate(SYSTEM, "text")
        self.assertNotEqual(result.model, first)
        self.assertIn("overloaded", health.cooling("model:gemini:%s" % first))
        again = self.make("gemini").candidates()
        self.assertEqual(again[-1], first)                         # demoted, never dropped
        self.assertTrue(any("tried last" in message for _, message in self.lines))

    def test_daily_quota_is_remembered_but_search_quota_is_not(self):
        from uvt import health
        provider = self.make("gemini")
        first = provider.candidates()[0]
        self.state.script["gemini:%s" % first] = ["429-hard"]
        provider.generate(SYSTEM, "text", web_search=True)
        self.assertEqual(health.cooling("model:gemini:%s" % first), "")   # a search refusal says nothing about the model
        self.state.script["gemini:%s" % first] = ["429-hard"]
        self.make("gemini").generate(SYSTEM, "text")
        self.assertEqual(health.cooling("model:gemini:%s" % first), "request quota used up")

    def test_a_recovered_model_is_forgotten_and_a_pinned_model_is_never_demoted(self):
        from uvt import health
        provider = self.make("gemini")
        models = provider.candidates()
        for model in models[1:]:
            health.mark("model:gemini:%s" % model, 600, "timed out")
        health.mark("model:gemini:%s" % models[0], 600, "timed out")
        fresh = self.make("gemini")
        self.assertEqual(fresh.candidates(), models)               # everything cooled: order unchanged
        fresh.generate(SYSTEM, "text")
        self.assertEqual(health.cooling("model:gemini:%s" % models[0]), "")
        pinned = self.make("gemini", models={"gemini": models[1]})
        self.assertEqual(pinned.candidates()[0], models[1])
        self.assertTrue(health.clear())
        self.assertEqual(health.cooling("model:gemini:%s" % models[1]), "")


class GeminiParsingTests(unittest.TestCase):
    def test_thought_parts_are_excluded(self):
        payload = {"candidates": [{"finishReason": "STOP", "content": {"parts": [{"thought": True, "text": "secret"}, {"text": "answer"}]}}]}
        self.assertEqual(extract_text(payload, "m"), ("answer", "STOP"))

    def test_missing_parts_reports_finish_reason(self):
        with self.assertRaises(net.ApiError) as caught:
            extract_text({"candidates": [{"finishReason": "MAX_TOKENS", "content": {}}], "usageMetadata": {"thoughtsTokenCount": 9}}, "m")
        self.assertEqual(caught.exception.kind, net.EMPTY)
        self.assertIn("finishReason=MAX_TOKENS", str(caught.exception))
        self.assertIn("thoughtTokens=9", str(caught.exception))

    def test_safety_finish_is_blocked_not_retried(self):
        for payload in ({"promptFeedback": {"blockReason": "SAFETY"}}, {"candidates": [{"finishReason": "PROHIBITED_CONTENT"}]}):
            with self.assertRaises(net.ApiError) as caught:
                extract_text(payload, "m")
            self.assertEqual(caught.exception.kind, net.BLOCKED)

    def test_no_candidates_is_retryable(self):
        with self.assertRaises(net.ApiError) as caught:
            extract_text({}, "m")
        self.assertEqual(caught.exception.kind, net.EMPTY)


if __name__ == "__main__":
    unittest.main()
