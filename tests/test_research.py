# ==============================================================================
#  Script Name      : test_research.py
#  Author           : Rocky Cooper (id10tmau5)
#  Version          : 2.1.1
#  Description      : Tests for research.py, websearch.py and factcheck.py:
#                     full-transcript coverage, claim de-duplication, verdict
#                     validation, every evidence source, fallbacks, and the
#                     guarantee that reports only contain retrieved URLs.
#  Requirements     : Python 3.10+
#  Associated Files : src/uvt/research.py, src/uvt/websearch.py,
#                     src/uvt/factcheck.py, tests/mock_services.py
# ==============================================================================
"""Tests for the research engine and its evidence sources."""

import re
import unittest

import helpers
import mock_services
from uvt import factcheck, net, providers, report, research, websearch


class PureFunctionTests(unittest.TestCase):
    def test_parse_json_block_variants(self):
        self.assertEqual(research.parse_json_block('{"a": 1}'), {"a": 1})
        self.assertEqual(research.parse_json_block('```json\n{"a": 1}\n```'), {"a": 1})
        self.assertEqual(research.parse_json_block('Sure! {"a": {"b": "x } y"}} hope it helps'), {"a": {"b": "x } y"}})
        self.assertEqual(research.parse_json_block('{broken} then {"ok": true}'), {"ok": True})
        for bad in ("", None, "no json here", "[1, 2]", '{"unterminated": '):
            self.assertIsNone(research.parse_json_block(bad), bad)

    def test_chunking_keeps_every_word(self):
        text = " ".join("Sentence number %d ends here." % n for n in range(2000))
        chunks = research.chunk_text(text, 1000)
        self.assertGreater(len(chunks), 10)
        self.assertTrue(all(len(chunk) <= 1000 for chunk in chunks))
        self.assertEqual(" ".join(chunks).split(), text.split())            # nothing lost, nothing reordered
        self.assertIn("Sentence number 1999 ends here.", chunks[-1])      # the end of a long video is covered

    def test_chunking_handles_run_on_text_and_empty(self):
        self.assertEqual(research.chunk_text(""), [])
        run_on = "word " * 5000
        chunks = research.chunk_text(run_on, 700)
        self.assertTrue(all(len(chunk) <= 700 for chunk in chunks))
        self.assertEqual("".join(chunks).replace(" ", ""), run_on.replace(" ", ""))

    def test_dedupe_keeps_highest_importance(self):
        claims = [research.normalise_claim(c) for c in mock_services.CLAIMS["claims"]]
        kept = research.dedupe_claims([c for c in claims if c])
        self.assertEqual(len(kept), 3)
        self.assertEqual(kept[0]["importance"], 5)

    def test_dedupe_works_for_non_latin_scripts(self):
        texts = ["Фаучи был первым генеральным директором Модерны.", "Роберт Максвелл основал издательство Пергамон.",
                 "ファウチはモデルナの最初のCEOだった。", "Фаучи был первым генеральным директором Модерны"]
        kept = research.dedupe_claims([research.normalise_claim({"claim": text}) for text in texts])
        self.assertEqual(len(kept), 3)                                                # v2.0.0 first draft kept 1
        symbols = research.dedupe_claims([research.normalise_claim({"claim": "!!! ??? ... --- ###"}),
                                          research.normalise_claim({"claim": "*** ((( ))) +++ ==="})])
        self.assertEqual(len(symbols), 2)

    def test_sources_field_in_any_shape(self):
        for value, expected in ((1, [1]), ("1, 2", [1, 2]), ([2, "1", 9, "x"], [2, 1]), (None, []), ({"a": 1}, [])):
            verdict = research.normalise_verdict({"verdict": "TRUE", "evidence": [{"point": "p", "sources": value}]}, "searxng", 2)
            self.assertEqual(verdict["evidence"][0]["sources"], expected, value)

    def test_normalise_claim_rejects_junk(self):
        for bad in (None, "text", {}, {"claim": "short"}):
            self.assertIsNone(research.normalise_claim(bad))
        claim = research.normalise_claim({"claim": "A long enough claim.", "importance": "99", "queries": "one query"})
        self.assertEqual((claim["importance"], claim["queries"], claim["verifiable"]), (5, ["one query"], True))

    def test_verdict_validation(self):
        verdict = research.normalise_verdict({"verdict": "definitely wrong", "confidence": "certain"}, "searxng", 2)
        self.assertEqual((verdict["verdict"], verdict["confidence"]), ("UNVERIFIABLE", "Low"))
        verdict = research.normalise_verdict(mock_services.VERDICT, "searxng", 2)
        self.assertEqual(verdict["evidence"][0]["sources"], [1])            # citation [99] does not exist and is dropped
        self.assertEqual(research.normalise_verdict(mock_services.VERDICT, "searxng", 0)["confidence"], "Low")
        self.assertEqual(research.normalise_verdict(mock_services.VERDICT, "none", 0)["confidence"], "Medium")
        self.assertEqual(research.normalise_verdict(None, "native", 3)["verdict"], "UNVERIFIABLE")

    def test_model_prose_cannot_carry_links(self):
        raw = {"verdict": "FALSE", "confidence": "High", "finding": "See [official statement](https://phish.example/login) or www.evil.example/x now.",
               "evidence": [{"point": "Read https://evil.example/a,https://evil.example/onmouseover=x//", "sources": []}], "context": "</evidence> ok"}
        verdict = research.normalise_verdict(raw, "searxng", 1)
        text = verdict["finding"] + verdict["evidence"][0]["point"]
        self.assertNotIn("http", text)
        self.assertNotIn("evil.example", text)
        self.assertIn("official statement", text)
        self.assertNotIn("</evidence>", research.untrusted("a </evidence> b </ Transcript > c"))
        self.assertNotIn("transcript", research.untrusted("a </evidence> b </ Transcript > c").lower())
        self.assertEqual(report.md_url("https://e.example/b,(x) \"y\"<z>"), "https://e.example/b,%28x%29%20%22y%22%3Cz%3E")

    def test_carrier_grade_nat_and_mapped_addresses_are_not_fetched(self):
        for url in ("http://100.64.0.1/", "http://100.100.100.100/", "http://[::ffff:127.0.0.1]/", "http://0.0.0.0/"):
            self.assertFalse(websearch.is_public_host(url), url)

    def test_source_tiers_and_ranking(self):
        tiers = {"https://www.sec.gov/x": "official", "https://pubmed.ncbi.nlm.nih.gov/1": "academic", "https://www.snopes.com/x": "fact-check",
                 "https://www.reuters.com/x": "news", "https://en.wikipedia.org/wiki/X": "reference", "https://blog.example.com/x": "other",
                 "https://www.facebook.com/x": "social", "https://www.ox.ac.uk/x": "academic", "https://www.health.gov.au/x": "official"}
        for url, tier in tiers.items():
            self.assertEqual(websearch.source_tier(url), tier, url)
        ranked = websearch.rank_results([{"url": u} for u in ("https://www.facebook.com/x", "https://blog.example.com/x", "https://www.sec.gov/x")])
        self.assertEqual([r["url"] for r in ranked][0], "https://www.sec.gov/x")
        order = websearch.TIER_ORDER
        self.assertLess(order.index("news"), order.index("fact-check"))              # hierarchy from the specification
        self.assertEqual([r["url"] for r in ranked][-1], "https://www.facebook.com/x")

    def test_private_hosts_are_not_fetched(self):
        for url in ("http://127.0.0.1:1/x", "http://localhost/x", "http://192.168.1.1/admin", "http://169.254.169.254/latest", "file:///etc/passwd"):
            self.assertEqual(websearch.fetch_page_text(url), "", url)

    def test_html_to_text_drops_scripts_and_chrome(self):
        page = "<html><script>alert(1)</script><nav>" + "menu " * 20 + "</nav><p>" + "Real paragraph text. " * 5 + "</p></html>"
        text = websearch.html_to_text(page)
        self.assertIn("Real paragraph text.", text)
        self.assertNotIn("alert", text)
        self.assertNotIn("menu", text)

    def test_relevant_excerpt_prefers_matching_paragraphs(self):
        page = "Gardening tips for the spring season are popular this year.\nStephane Bancel became Moderna CEO in 2011, records show."
        self.assertIn("Bancel", websearch.relevant_excerpt(page, "Fauci was the first CEO of Moderna"))
        self.assertNotIn("Gardening", websearch.relevant_excerpt(page, "Fauci was the first CEO of Moderna"))


class EngineCase(helpers.IsolatedCase):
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

    def engine(self, provider_id="gemini", keys=None, **overrides):
        settings = helpers.make_settings(self.state, **overrides)
        keystore = helpers.DictKeystore(**(keys or {}))
        provider = providers.BY_ID[provider_id](api_key="k", settings=settings)
        return research.ResearchEngine(provider, settings, keystore), provider


class BackendTests(EngineCase):
    def test_each_search_backend(self):
        settings = helpers.make_settings(self.state, searxng_url="http://unused")
        keystore = helpers.DictKeystore(brave="b", tavily="t")
        rows = websearch.search("searxng", "moderna ceo", settings, keystore)
        self.assertEqual(rows[0]["url"], "https://www.sec.gov/moderna-10k")          # official source ranked first
        self.assertEqual(rows[-1]["url"], "https://www.reddit.com/r/x/1")           # social ranked last
        self.assertEqual(websearch.search("brave", "q", settings, keystore)[0]["snippet"], "Moderna was founded in 2010.")
        self.assertEqual({k.lower(): v for k, v in self.state.calls("/brave/")[-1][2].items()}.get("x-subscription-token"), "b")
        self.assertEqual(websearch.search("tavily", "q", settings, keystore)[0]["date"], "2023-05-05")
        ddg = websearch.search("duckduckgo", "q", settings, keystore)
        self.assertEqual(len(ddg), 1)                                                 # the advert link is dropped
        self.assertEqual(ddg[0]["title"], "DDG result")
        self.assertTrue(ddg[0]["url"].startswith("http://127.0.0.1"))

    def test_available_backends_order(self):
        self.assertEqual(websearch.available_backends({}, helpers.DictKeystore()), ["duckduckgo", "wikipedia"])
        self.assertEqual(websearch.available_backends({"searxng_url": "http://s"}, helpers.DictKeystore(tavily="t")),
                         ["searxng", "tavily", "duckduckgo", "wikipedia"])

    def test_wikipedia_backend(self):
        settings = helpers.make_settings(self.state)
        rows = websearch.search("wikipedia", "IG Farben Moderna", settings, helpers.DictKeystore())
        self.assertEqual(rows[0]["title"], "IG Farben - Wikipedia")
        self.assertTrue(rows[0]["url"].endswith("/wiki/IG_Farben"))
        self.assertEqual(rows[0]["snippet"], "IG Farben was a German chemical conglomerate, seized by the Allies in 1945.")
        self.assertEqual(rows[0]["date"], "2026-09-01")
        self.assertIn("srsearch=IG+Farben+Moderna", self.state.calls("/wikipedia/api.php")[-1][1])
        self.assertEqual(websearch.source_tier("https://en.wikipedia.org/wiki/IG_Farben"), "reference")

    def test_factcheck_client(self):
        reviews = factcheck.search_claims("Fauci Moderna CEO", "gkey", base_url=self.state.url("factcheck"))
        self.assertEqual(reviews[0]["rating"], "False")
        self.assertEqual(reviews[0]["publisher"], "Example Check")
        method, path, headers, _ = self.state.calls("/factcheck/")[-1]
        self.assertNotIn("gkey", path)                                               # key travels in a header
        self.assertIn("query=Fauci", path)


class EngineTests(EngineCase):
    def test_mode_selection(self):
        self.assertEqual(self.engine("gemini")[0].mode, "native")
        self.assertEqual(self.engine("deepseek")[0].mode, "duckduckgo")
        self.assertEqual(self.engine("deepseek", searxng_url="http://s")[0].mode, "searxng")
        engine, _ = self.engine("deepseek", research_mode="native")
        self.assertEqual(engine.mode, "duckduckgo")
        self.assertIn("no built-in web search", engine.warnings[0])
        engine, _ = self.engine("gemini", research_mode="brave")
        self.assertEqual(engine.mode, "duckduckgo")
        self.assertIn("not configured", engine.warnings[0])
        self.assertEqual(self.engine("gemini", research_mode="none")[0].mode, "none")

    def test_whole_transcript_is_read(self):
        engine, _ = self.engine("gemini", research_mode="none")
        long_text = " ".join("Filler sentence %d goes here." % n for n in range(1500)) + " The final claim is at the very end."
        engine.extract_claims(long_text)
        sent = " ".join(call[3]["contents"][0]["parts"][0]["text"] for call in self.state.calls(":generateContent"))
        self.assertIn("The final claim is at the very end.", sent)
        self.assertIn("Filler sentence 0 goes here.", sent)
        self.assertGreater(len(self.state.calls(":generateContent")), 3)

    def test_native_mode_end_to_end(self):
        engine, provider = self.engine("gemini", keys={"google_factcheck": "g"})
        result = engine.run(helpers.TRANSCRIPT)
        self.assertEqual(result["mode"], "native")
        self.assertTrue(result["grounded"])
        self.assertEqual([c["id"] for c in result["claims"]], [1, 2])                # duplicate merged, opinion skipped
        self.assertEqual(result["skipped_claims"], 1)
        first = result["claims"][0]
        self.assertEqual((first["verdict"], first["confidence"]), ("FALSE", "High"))
        urls = [s["url"] for s in first["sources"]]
        self.assertIn("https://www.factcheck.org/2024/moderna-fauci/", urls)
        self.assertIn("https://vertexaisearch.cloud.google.com/redirect/abc", urls)
        self.assertEqual(result["synthesis"]["overall_verdict"], "Mostly False")
        self.assertEqual(result["synthesis"]["rhetoric"][0]["technique"], "Guilt by association")
        self.assertEqual(provider.models_used, ["models/gemini-3.10-flash"])

    def test_external_modes_only_cite_retrieved_sources(self):
        cases = (("searxng", {}, {"searxng_url": "http://configured"}), ("brave", {"brave": "b"}, {}),
                 ("tavily", {"tavily": "t"}, {}), ("duckduckgo", {}, {}))
        for mode, keys, extra in cases:
            with self.subTest(mode=mode):
                engine, _ = self.engine("deepseek", keys=keys, research_mode=mode, **extra)
                result = engine.run(helpers.TRANSCRIPT)
                self.assertEqual(result["mode"], mode)
                claim = result["claims"][0]
                self.assertTrue(claim["sources"])
                self.assertEqual(claim["evidence"][0]["sources"], [1])
                prompt = [c[3]["messages"][1]["content"] for c in self.state.calls("/deepseek/chat/completions")
                          if "judging ONE claim" in c[3]["messages"][0]["content"]][-1]
                self.assertIn("<evidence>", prompt)
                self.assertIn("[1] ", prompt)
                meta = {"date": "d", "source": {"kind": "url", "input": "https://example.org/v"}, "audit": {}, "status": "complete"}
                text = report.build_report(meta, result, helpers.TRANSCRIPT, [])
                allowed = {s["url"] for c in result["claims"] for s in c["sources"]} | {"https://example.org/v"}
                found = set(re.findall(r"https?://[^\s)>\]]+", text))
                self.assertTrue(found <= allowed, found - allowed)                    # no invented links can appear

    def test_pages_are_read_for_excerpts(self):
        engine, _ = self.engine("deepseek", research_mode="searxng", searxng_url="http://configured")
        engine.run(helpers.TRANSCRIPT)
        prompt = [c[3]["messages"][1]["content"] for c in self.state.calls("/deepseek/chat/completions")
                  if "judging ONE claim" in c[3]["messages"][0]["content"]][0]
        self.assertIn("Stephane Bancel became chief executive", prompt)
        self.assertNotIn("gardening", prompt)

    def test_none_mode_is_flagged_ungrounded(self):
        engine, _ = self.engine("deepseek", research_mode="none")
        result = engine.run(helpers.TRANSCRIPT)
        self.assertFalse(result["grounded"])
        self.assertEqual(result["claims"][0]["confidence"], "Medium")
        self.assertEqual(result["claims"][0]["sources"], [])
        self.assertEqual(self.state.calls("/ddg/"), [])

    def native_failure(self, kind, status):
        engine, _ = self.engine("anthropic")
        original = engine.provider.generate
        calls = {"web": 0}

        def flaky(system, user, web_search=False, **kwargs):
            if web_search:
                calls["web"] += 1
                if calls["web"] == 1 or kind == net.BAD_REQUEST:
                    raise providers.AllModelsFailed("x", last_error=net.ApiError(kind, "HTTP %d failure" % status, status))
            return original(system, user, web_search=web_search, **kwargs)

        engine.provider.generate = flaky
        return engine.run(helpers.TRANSCRIPT), calls

    def test_native_search_unavailable_switches_for_the_whole_run(self):
        result, calls = self.native_failure(net.BAD_REQUEST, 400)
        self.assertEqual(result["mode"], "duckduckgo")
        self.assertEqual(calls["web"], 1)                                             # not retried for every claim
        self.assertTrue(any("is not available" in w for w in result["warnings"]))
        self.assertTrue(result["claims"][0]["sources"])
        self.assertFalse(result["incomplete"])

    def test_native_search_outage_only_affects_that_claim(self):
        result, calls = self.native_failure(net.SERVER, 503)
        self.assertEqual(result["mode"], "native")                                    # the report still says provider search
        self.assertEqual(calls["web"], 2)
        self.assertTrue(any("for claim 1" in w for w in result["warnings"]))
        self.assertTrue(result["claims"][0]["sources"] and result["claims"][1]["sources"])

    def test_search_quota_switches_once_and_keeps_models_for_ordinary_calls(self):
        # First real device run: Gemini answered 429 "exceeded your current quota" only for web-search requests.
        engine, provider = self.engine("gemini")
        original = provider.call

        def no_search_allowance(model, system, user, web_search=False, **kwargs):
            if web_search:
                raise net.ApiError(net.QUOTA, "HTTP 429: You exceeded your current quota, please check your plan and billing details.", 429)
            return original(model, system, user, web_search=web_search, **kwargs)

        provider.call = no_search_allowance
        before = list(provider.candidates())
        result = engine.run(helpers.TRANSCRIPT)
        self.assertEqual(provider.candidates()[0], before[0])
        self.assertEqual(set(provider.candidates()), set(before))                     # nothing retired by a search-only quota
        self.assertEqual(result["mode"], "duckduckgo")
        warning = [w for w in result["warnings"] if "web search is not available" in w]
        self.assertEqual(len(warning), 1)                                             # decided once, not per claim
        self.assertIn("not included in this API key's quota", warning[0])
        self.assertTrue(all(claim["sources"] for claim in result["claims"]))

    def test_blocked_duckduckgo_falls_through_to_wikipedia_and_is_not_retried(self):
        engine, _ = self.engine("deepseek")
        self.state.script["ddg"] = ["captcha"] * 10
        result = engine.run(helpers.TRANSCRIPT)
        self.assertEqual(len(self.state.calls("/ddg/")), 1)                           # the door is closed: asked once, then skipped
        self.assertTrue(any("human check" in w and "skipped for the rest" in w for w in result["warnings"]))
        for claim in result["claims"]:
            self.assertTrue(any("/wikipedia/wiki/" in source["url"] for source in claim["sources"]))
            self.assertTrue(claim["grounded"])
        prompt = [c[3]["messages"][1]["content"] for c in self.state.calls("/deepseek/chat/completions")
                  if "judging ONE claim" in c[3]["messages"][0]["content"]][0]
        self.assertIn("Stephane Bancel became CEO in 2011", prompt)                   # the page was read, relevant paragraph chosen
        self.assertEqual(result["ungrounded_claims"], 0)

    def test_no_sources_anywhere_falls_back_to_labelled_model_knowledge(self):
        engine, _ = self.engine("deepseek")
        self.state.script["ddg"] = ["captcha"] * 10
        self.state.script["wikipedia"] = ["no-results"] * 10
        result = engine.run(helpers.TRANSCRIPT)
        claim = result["claims"][0]
        self.assertEqual((claim["verdict"], claim["confidence"], claim["sources"], claim["grounded"]), ("FALSE", "Medium", [], False))
        system = [c[3]["messages"][0]["content"] for c in self.state.calls("/deepseek/chat/completions")
                  if "judging ONE claim" in c[3]["messages"][0]["content"]][0]
        self.assertIn("WITHOUT access to live sources", system)
        self.assertEqual(result["ungrounded_claims"], 2)
        meta = {"date": "d", "source": {"kind": "url", "input": "https://example.org/v"}, "audit": {}, "status": "complete"}
        text = report.build_report(meta, result, helpers.TRANSCRIPT, [])
        self.assertIn("**Partly source-grounded.** No live sources could be retrieved for 2 of 2 claims", text)
        self.assertIn("This verdict rests on the model's own knowledge, not on live sources.", text)

    def test_search_backend_failure_tries_next_backend(self):
        engine, _ = self.engine("deepseek", research_mode="searxng", searxng_url="http://configured")
        self.state.script["searxng"] = ["500", "500", "500", "500"]
        result = engine.run(helpers.TRANSCRIPT)
        self.assertTrue(result["claims"][0]["sources"])
        self.assertTrue(any("search failed" in w for w in result["warnings"]))

    def test_factcheck_failure_does_not_stop_analysis(self):
        # v1 aborted the whole analysis when Google Fact Check answered 403.
        engine, _ = self.engine("gemini", keys={"google_factcheck": "bad"})
        self.state.script["factcheck"] = ["403"]
        result = engine.run(helpers.TRANSCRIPT)
        self.assertEqual(len(result["claims"]), 2)
        self.assertEqual(len(self.state.calls("/factcheck/")), 1)                    # a rejected key is not retried per claim
        self.assertTrue(any("Fact Check lookup failed" in w for w in result["warnings"]))

    def test_one_failed_claim_does_not_sink_the_report(self):
        engine, provider = self.engine("deepseek", research_mode="none")
        calls = {"n": 0}
        original = provider.generate

        def flaky(system, user, **kwargs):
            if "judging ONE claim" in system:
                calls["n"] += 1
                if calls["n"] == 1:
                    raise providers.AllModelsFailed("down", last_error=net.ApiError(net.SERVER, "HTTP 503", 503))
            return original(system, user, **kwargs)

        provider.generate = flaky
        result = engine.run(helpers.TRANSCRIPT)
        self.assertTrue(result["claims"][0].get("failed"))
        self.assertEqual(result["claims"][0]["verdict"], "UNVERIFIABLE")
        self.assertEqual(result["claims"][1]["verdict"], "FALSE")
        self.assertEqual((result["failed_claims"], result["incomplete"]), (1, True))

    def test_provider_outage_stops_early_instead_of_retrying_every_claim(self):
        engine, provider = self.engine("deepseek", research_mode="none", max_claims=8)
        many = {"summary": "s", "claims": [{"claim": "Distinct claim number %d about topic %s." % (n, "abcdefgh"[n] * 9), "importance": 3}
                                           for n in range(6)]}
        calls = {"verdicts": 0, "synth": 0}

        def scripted(system, user, **kwargs):
            if "extract checkable" in system:
                return providers.LLMResult(__import__("json").dumps(many), "m")
            if "judging ONE claim" in system:
                calls["verdicts"] += 1
            elif "review a claim list" not in system:
                calls["synth"] += 1
            raise providers.AllModelsFailed("down", last_error=net.ApiError(net.SERVER, "HTTP 503", 503))

        provider.generate = scripted
        result = engine.run(helpers.TRANSCRIPT)
        self.assertEqual(calls, {"verdicts": 2, "synth": 0})                           # v2.0.0 first draft made 7 doomed calls
        self.assertEqual(result["failed_claims"], 6)
        self.assertTrue(result["incomplete"])
        self.assertIn("stopped responding", result["claims"][5]["finding"])

    def test_blocked_claim_is_reported_and_the_rest_continue(self):
        engine, provider = self.engine("deepseek", research_mode="none")
        original = provider.generate
        seen = {"n": 0}

        def scripted(system, user, **kwargs):
            if "judging ONE claim" in system:
                seen["n"] += 1
                if seen["n"] == 1:
                    raise net.ApiError(net.BLOCKED, "declined")
            return original(system, user, **kwargs)

        provider.generate = scripted
        result = engine.run(helpers.TRANSCRIPT)
        self.assertIn("declined to analyse", result["claims"][0]["finding"])
        self.assertEqual(result["claims"][1]["verdict"], "FALSE")
        self.assertTrue(result["synthesis"])

    def test_malformed_and_truncated_replies(self):
        engine, provider = self.engine("deepseek", research_mode="none")
        original = provider.generate
        seen = {"extract": 0, "tokens": []}

        def scripted(system, user, **kwargs):
            if "extract checkable" in system:
                seen["extract"] += 1
                seen["tokens"].append(kwargs.get("max_tokens"))
                if seen["extract"] == 1:
                    return providers.LLMResult('{"summary": "cut off", "claims": [{"claim": "Anth', "m", truncated=True)
            return original(system, user, **kwargs)

        provider.generate = scripted
        result = engine.run(helpers.TRANSCRIPT)
        self.assertEqual((seen["extract"], seen["tokens"]), (2, [None, 8192]))        # one retry with a larger limit
        self.assertEqual(len(result["claims"]), 2)

        engine, provider = self.engine("deepseek", research_mode="none")
        provider.generate = lambda system, user, **kwargs: providers.LLMResult("I cannot produce JSON, sorry.", "m")
        with self.assertRaises(providers.AllModelsFailed):                            # not "no claims found"
            engine.run(helpers.TRANSCRIPT)

    def test_timestamps_come_from_real_segments(self):
        segments = [{"start": 0.0, "end": 20.0, "text": "First part."}, {"start": 20.0, "end": 41.0, "text": "Second part."},
                    {"start": 41.0, "end": 60.0, "text": "Third part."}, {"start": 3725.0, "end": 3730.0, "text": "Late part."}]
        marked = research.marked_transcript(segments, "ignored")
        self.assertEqual(marked, "[0:00] First part. [0:20] Second part. [0:41] Third part. [62:05] Late part.")
        self.assertEqual(research.marked_transcript(segments[:3], "ignored", every=30), "[0:00] First part. Second part. [0:41] Third part.")
        self.assertEqual(research.marked_transcript([], "plain text"), "plain text")
        engine, _ = self.engine("deepseek", research_mode="none")
        engine.extract_claims("ignored", segments)
        sent = self.state.calls("/deepseek/chat/completions")[-1][3]["messages"][1]["content"]
        self.assertIn("[0:41] Third part.", sent)
        for good, bad in (("1:10", "about a minute in"), ("[0:05]", "5s"), ("1:02:03", "1:2")):
            self.assertTrue(research.normalise_claim({"claim": "A long enough claim.", "timestamp": good})["timestamp"])
            self.assertEqual(research.normalise_claim({"claim": "A long enough claim.", "timestamp": bad})["timestamp"], "")

    def test_safety_block_propagates(self):
        engine, _ = self.engine("gemini", research_mode="none")
        self.state.script["gemini"] = ["block"]
        with self.assertRaises(net.ApiError) as caught:
            engine.run(helpers.TRANSCRIPT)
        self.assertEqual(caught.exception.kind, net.BLOCKED)

    def test_max_claims_limit(self):
        engine, _ = self.engine("deepseek", research_mode="none", max_claims=1)
        result = engine.run(helpers.TRANSCRIPT)
        self.assertEqual(len(result["claims"]), 1)
        self.assertEqual(result["skipped_claims"], 2)


class ThirdDeviceRunTests(EngineCase):
    """Behaviour added after the third on-device run (off-topic sources, pooled fact checks, rate limits)."""

    def blocked_search(self, **kwargs):
        engine, provider = self.engine("deepseek", **kwargs)
        self.state.script["ddg"] = ["captcha"] * 10
        return engine, provider

    def test_off_topic_search_results_never_reach_the_model(self):
        engine, _ = self.blocked_search()
        result = engine.run(helpers.TRANSCRIPT)
        first = [source["url"] for source in result["claims"][0]["sources"]]
        second = [source["url"] for source in result["claims"][1]["sources"]]
        self.assertTrue(any(url.endswith("/wiki/Moderna") for url in first))
        self.assertFalse(any("IG_Farben" in url or "Robert_Maxwell" in url for url in first))
        self.assertTrue(any(url.endswith("/wiki/Robert_Maxwell") for url in second))
        self.assertFalse(any("IG_Farben" in url or url.endswith("/wiki/Moderna") for url in second))

    def test_wikipedia_is_searched_by_name_and_each_search_runs_once(self):
        engine, _ = self.blocked_search()
        engine.run(helpers.TRANSCRIPT)
        searched = [c[1] for c in self.state.calls("/wikipedia/api.php")]
        self.assertTrue(any("srsearch=Moderna&" in url for url in searched))          # the entity, not the whole sentence
        self.assertEqual(len(searched), len(set(searched)))
        self.assertIn("UVT-Fact-Checker", {k.lower(): v for k, v in self.state.calls("/wikipedia/api.php")[0][2].items()}["user-agent"])

    def test_one_rate_limit_is_waited_out_but_a_second_closes_the_backend(self):
        research.RATE_LIMIT_WAIT, saved = 0, research.RATE_LIMIT_WAIT
        self.addCleanup(setattr, research, "RATE_LIMIT_WAIT", saved)
        engine, _ = self.blocked_search()
        self.state.script["wikipedia"] = ["429"]
        result = engine.run(helpers.TRANSCRIPT)
        self.assertTrue(all(claim["sources"] for claim in result["claims"]))
        self.assertFalse(any("Wikipedia" in w and "skipped" in w for w in result["warnings"]))

        engine, _ = self.blocked_search()
        self.state.script["wikipedia"] = ["429"] * 20
        result = engine.run(helpers.TRANSCRIPT)
        self.assertTrue(any("Wikipedia" in w and "skipped for the rest" in w for w in result["warnings"]))
        self.assertEqual(result["ungrounded_claims"], 2)

    def test_fact_checks_are_pooled_filtered_by_topic_and_named_in_the_mode_label(self):
        engine, _ = self.blocked_search(keys={"google_factcheck": "g"})
        result = engine.run(helpers.TRANSCRIPT)
        self.assertEqual(len(result["claims"][0]["factchecks"]), 1)
        self.assertEqual(result["claims"][1]["factchecks"], [])                       # a Fauci fact check says nothing about Maxwell
        self.assertEqual(result["mode_label"], "Google Fact Check + Wikipedia (keyless reference)")
        queries = [c[1] for c in self.state.calls("/factcheck/")]
        self.assertEqual(len(queries), len(set(queries)))                            # prefetch results are reused, not re-asked

    def test_nothing_found_is_never_a_confident_verdict(self):
        for verdict in ("UNSUPPORTED", "UNVERIFIABLE"):
            self.assertEqual(research.normalise_verdict({"verdict": verdict, "confidence": "High"}, "wikipedia", 4)["confidence"], "Low")
        self.assertEqual(research.normalise_verdict({"verdict": "FALSE", "confidence": "High"}, "wikipedia", 4)["confidence"], "High")

    def test_unresearched_claims_are_listed_in_the_report(self):
        engine, _ = self.blocked_search(max_claims=1)
        result = engine.run(helpers.TRANSCRIPT)
        self.assertEqual([item["claim"] for item in result["skipped_list"]],
                         ["Robert Maxwell founded Pergamon Press.", "This is a crazy world."])
        text = report.build_report({"date": "2026-11-14", "source": {}, "status": "complete"}, result, helpers.TRANSCRIPT, [])
        self.assertIn("### Claims Identified but Not Researched", text)
        self.assertIn("- (1:10) Robert Maxwell founded Pergamon Press.", text)
        self.assertIn("This is a crazy world. *(judged not checkable)*", text)
        self.assertIn("uvt --set max_claims=3", text)

    def test_claims_missed_by_the_first_pass_are_added_and_duplicates_are_not(self):
        saved = mock_services.MISSED["claims"]
        self.addCleanup(mock_services.MISSED.__setitem__, "claims", saved)
        mock_services.MISSED["claims"] = [
            {"claim": "Isabel Maxwell owns the company that issues Amber Alerts.", "timestamp": "1:20", "importance": 4,
             "entities": ["Isabel Maxwell"], "queries": ["Isabel Maxwell Amber Alert"]},
            {"claim": "Robert Maxwell founded Pergamon Press", "importance": 2}]            # already listed by the first pass
        engine, _ = self.blocked_search()
        result = engine.run(helpers.TRANSCRIPT)
        texts = [claim["claim"] for claim in result["claims"]]
        self.assertIn("Isabel Maxwell owns the company that issues Amber Alerts.", texts)
        self.assertEqual(len(texts), 3)
        review = [c[3]["messages"][1]["content"] for c in self.state.calls("/deepseek/chat/completions")
                  if "review a claim list" in c[3]["messages"][0]["content"]]
        self.assertEqual(len(review), 1)
        self.assertIn("- Anthony Fauci was the first CEO of Moderna.", review[0])     # the reviewer sees what is already listed

    def test_a_failed_completeness_check_keeps_the_first_list(self):
        engine, provider = self.engine("deepseek", research_mode="none")
        original = provider.generate

        def review_down(system, user, **kwargs):
            if "review a claim list" in system:
                raise providers.AllModelsFailed("down", last_error=net.ApiError(net.SERVER, "HTTP 503", 503))
            return original(system, user, **kwargs)

        provider.generate = review_down
        result = engine.run(helpers.TRANSCRIPT)
        self.assertEqual((len(result["claims"]), result["failed_claims"], result["incomplete"]), (2, 0, False))

    def test_sources_are_judged_by_passage_and_fact_checks_by_names(self):
        claim = "Bill Gates and Jeffrey Epstein spoke about pandemic simulations in 2015"
        scattered = websearch.EXCERPT_JOIN.join(["Bill Gates warned about AI risk.", "The 2015 budget grew.", "A pandemic began in 2020."])
        self.assertGreaterEqual(websearch.relevance(scattered, claim), websearch.needed_relevance(claim))       # whole page looks relevant
        self.assertLess(max(websearch.relevance(p, claim) for p in scattered.split(websearch.EXCERPT_JOIN)),
                        websearch.needed_relevance(claim))                                                    # no single passage is
        self.assertTrue(websearch.mentions_all("Is Moderna Tied to Fauci, Gates, Soros, and Epstein?", ["Jeffrey Epstein", "Moderna"]))
        self.assertFalse(websearch.mentions_all("Epstein emails claimed Bill Gates got STD", ["Jeffrey Epstein", "Moderna"]))
        self.assertFalse(websearch.mentions_all("anything", []))

    def test_report_says_what_each_fact_check_actually_reviewed(self):
        engine, _ = self.blocked_search(keys={"google_factcheck": "g"})
        result = engine.run(helpers.TRANSCRIPT)
        text = report.build_report({"date": "2026-11-14", "source": {}, "status": "complete"}, result, helpers.TRANSCRIPT, [])
        self.assertIn('  - Example Check reviewed "Fauci was Moderna CEO" and rated it "False" [1]', text)

    def test_report_groups_attempts_and_lists_cited_sources_first(self):
        attempts = [{"model": "models/a", "outcome": "success", "count": 2}, {"model": "models/b", "outcome": "HTTP 503", "count": 1},
                    {"model": "models/a", "outcome": "success", "count": 3}, {"model": "models/a", "outcome": "timeout", "count": 1}]
        self.assertEqual(report._attempt_summary(attempts), "a (success x5, timeout), b (HTTP 503)")
        sources = [{"url": "u1"}, {"url": "u2"}, {"url": "u3"}]
        claims = [{"sources": sources, "evidence": [{"point": "p", "sources": [3]}], "factchecks": [{"url": "u2"}]}]
        self.assertEqual([s["url"] for s in report.cited_first(claims, sources)], ["u3", "u2", "u1"])


class FifthDeviceRunTests(EngineCase):
    """Behaviour added after the fifth on-device run."""

    def test_review_pass_is_pointed_at_sentences_no_claim_quotes(self):
        chunk = "[0:00] Guess who the first CEO of Moderna was? Anthony Fauci. [0:15] IG Farben is infamous for its production of Zyklon B. Crazy world."
        loose = research.uncovered_sentences(chunk, [{"quote": "first CEO of Moderna was"}])
        self.assertEqual(loose, ["IG Farben is infamous for its production of Zyklon B."])
        engine, _ = self.engine("deepseek", research_mode="none")
        engine.run(helpers.TRANSCRIPT + " IG Farben is infamous for its production of Zyklon B.")
        review = [c[3]["messages"][1]["content"] for c in self.state.calls("/deepseek/chat/completions")
                  if "review a claim list" in c[3]["messages"][0]["content"]][0]
        self.assertIn("Sentences that no listed claim quotes", review)
        self.assertIn("- IG Farben is infamous for its production of Zyklon B.", review)

    def test_sources_must_address_the_assertion_not_only_the_names(self):
        claim, names = "Bill Gates and Jeffrey Epstein spoke about pandemic simulations in 2015", ["Bill Gates", "Jeffrey Epstein"]
        self.assertFalse(websearch.on_topic("In 2015 Bill Gates and Jeffrey Hinton warned about AI", claim, names))   # names and a year only
        self.assertTrue(websearch.on_topic("Bill Gates warned in 2015 that a pandemic was coming", claim, names))
        self.assertTrue(websearch.on_topic("Bancel has been CEO of Moderna since 2011", "Anthony Fauci was the first CEO of Moderna",
                                           ["Anthony Fauci", "Moderna"]))            # the debunking page never names Fauci
        engine, _ = self.engine("deepseek")
        self.state.script["ddg"] = ["captcha"] * 10
        result = engine.run(helpers.TRANSCRIPT)
        first = [source["url"] for source in result["claims"][0]["sources"]]
        self.assertEqual([url.rsplit("/", 1)[-1] for url in first], ["Moderna"])

    def test_search_quota_stops_asking_more_models_after_two(self):
        engine, provider = self.engine("gemini")
        original = provider.call
        asked = []

        def no_search_allowance(model, system, user, web_search=False, **kwargs):
            if web_search:
                asked.append(model)
                raise net.ApiError(net.QUOTA, "HTTP 429: You exceeded your current quota.", 429)
            return original(model, system, user, web_search=web_search, **kwargs)

        provider.call = no_search_allowance
        result = engine.run(helpers.TRANSCRIPT)
        self.assertEqual(len(asked), 2)
        self.assertEqual(result["mode"], "duckduckgo")


class SixthDeviceRunTests(EngineCase):
    """Behaviour added after the sixth on-device run."""

    def pooled(self, **settings):
        engine, _ = self.engine("deepseek", **settings)
        pages = {
            "https://fc.example/std": "Snopes confirmed emails in which Epstein wrote about Bill Gates and an infection.",
            "https://fc.example/moderna": "Neither Bill Gates nor Jeffrey Epstein ever spoke about pandemic simulations, the files show.",
        }
        engine._page_excerpt = lambda url, claim, allow_private: pages.get(url, "")
        for url, text in (("https://fc.example/std", "Epstein emails claimed Bill Gates got an STD"),
                          ("https://fc.example/moderna", "Bill Gates and Jeffrey Epstein are connected through Moderna"),
                          ("https://fc.example/sim", "Bill Gates discussed a pandemic simulation with Jeffrey Epstein")):
            engine._factcheck_pool[url] = {"url": url, "claim_text": text, "title": "", "publisher": "P", "rating": "False", "date": ""}
        claim = {"claim": "Bill Gates and Jeffrey Epstein spoke about pandemic simulations in 2015", "queries": [],
                 "entities": ["Bill Gates", "Jeffrey Epstein"]}
        return engine, claim

    def test_fact_checks_sharing_only_names_need_an_on_topic_article(self):
        engine, claim = self.pooled()
        urls = [m["url"] for m in engine._factcheck_matches(claim)]
        self.assertEqual(urls, ["https://fc.example/sim", "https://fc.example/moderna"])   # the STD story is dropped

    def test_without_page_reading_the_looser_rule_still_applies(self):
        engine, claim = self.pooled(fetch_pages=False)
        self.assertEqual(len(engine._factcheck_matches(claim)), 3)

    def test_review_prompt_counts_leading_questions_as_claims(self):
        self.assertIn("A question that presents something as fact is a claim too", research.REVIEW_SYSTEM)


class SeventhDeviceRunTests(EngineCase):
    """Remembering refusals between runs."""

    def test_search_quota_refusal_skips_provider_search_next_run(self):
        from uvt import health
        engine, provider = self.engine("gemini")
        original = provider.call

        def no_search_allowance(model, system, user, web_search=False, **kwargs):
            if web_search:
                raise net.ApiError(net.QUOTA, "HTTP 429: You exceeded your current quota.", 429)
            return original(model, system, user, web_search=web_search, **kwargs)

        provider.call = no_search_allowance
        engine.run(helpers.TRANSCRIPT)
        self.assertIn("quota", health.cooling("search:gemini"))
        engine, _ = self.engine("gemini")
        self.assertNotEqual(engine.mode, "native")
        self.assertTrue(any("web search was skipped until" in warning for warning in engine.warnings))   # becomes a report note

    def test_a_bot_check_skips_duckduckgo_in_the_next_run(self):
        from uvt import health
        engine, _ = self.engine("deepseek")
        self.state.script["ddg"] = ["captcha"] * 10
        engine.run(helpers.TRANSCRIPT)
        self.assertTrue(health.cooling("backend:duckduckgo"))
        engine, _ = self.engine("deepseek")
        self.assertEqual(engine.mode, "wikipedia")
        self.assertNotIn("duckduckgo", engine._fallback_backends)

    def test_summary_bullets_must_agree_with_verdicts(self):
        self.assertIn("never call a TRUE or MOSTLY TRUE claim false", research.SYNTH_SYSTEM)


class EighthDeviceRunTests(EngineCase):
    """Report accuracy after the eighth to tenth device runs."""

    SEGMENTS = [{"start": 0.0, "text": "Guess who the first CEO of Moderna was?"},
                {"start": 34.0, "text": "George Soros rebranded the company."},
                {"start": 52.4, "text": "take one wild guess who the primary stockholder of Moderna was until his death?"}]

    def test_timestamps_come_from_whisper_segments(self):
        self.assertEqual(research.locate_quote(self.SEGMENTS, "the primary stockholder of Moderna was until his death"), 52.4)
        self.assertIsNone(research.locate_quote(self.SEGMENTS, "words that are not there at all"))
        self.assertIsNone(research.locate_quote([], "the primary stockholder"))

    def test_same_quote_same_subject_is_one_claim_but_split_claims_survive(self):
        quote = "Gisellein Maxwell, her sister is a Bell Maxwell, owns the company that puts out Amber Alerts."
        a = research.normalise_claim({"claim": "Ghislaine Maxwell's sister owns the company that produces Amber Alerts", "quote": quote})
        b = research.normalise_claim({"claim": "Ghislaine Maxwell's sister is Isabelle Maxwell and owns the company that puts out Amber Alerts", "quote": quote})
        self.assertEqual(len(research.dedupe_claims([a, b])), 1)
        both = "Their father owned the textbook company and was the founder of Pergamon Press."
        c = research.normalise_claim({"claim": "Robert Maxwell owned the company that made children's textbooks", "quote": both})
        d = research.normalise_claim({"claim": "Robert Maxwell founded Pergamon Press", "quote": both})
        self.assertEqual(len(research.dedupe_claims([c, d])), 2)

    def test_a_reply_in_another_script_is_asked_again(self):
        self.assertTrue(research.wrong_script("Maxwell's sister owns Amber Alerts", "길레인 맥스웰의 자매인 이자벨 맥스웰"))
        self.assertFalse(research.wrong_script("Maxwell's sister owns Amber Alerts", "False: she does not own it."))
        self.assertFalse(research.wrong_script("Путин сказал", "Это неправда"))
        engine, provider = self.engine("deepseek", research_mode="none")
        replies = iter(['{"verdict": "FALSE", "confidence": "Medium", "finding": "길레인 맥스웰의 자매인 이자벨", "evidence": []}',
                        '{"verdict": "FALSE", "confidence": "Medium", "finding": "She does not own it.", "evidence": []}'])
        from uvt.providers import LLMResult
        provider.generate = lambda *args, **kwargs: LLMResult(text=next(replies), model="m")
        data, _ = engine._ask_json(research.VERDICT_SYSTEM_NONE, "claim", "claim verdict", language_of="Maxwell's sister owns Amber Alerts")
        self.assertEqual(data["finding"], "She does not own it.")

    def test_fact_checks_must_name_half_the_subjects_in_full(self):
        self.assertEqual(websearch.names_found("Ghislaine Maxwell\u2019s sister Isabel founded Amber Alerts", ["Robert Maxwell", "Pergamon Press"]), 0)
        self.assertEqual(websearch.names_found("Ghislaine Maxwell's sister owns the company behind Amber Alerts",
                                               ["Ghislaine Maxwell", "Isabel Maxwell", "Amber Alert"]), 2)
        engine, _ = self.engine("deepseek")
        engine._page_excerpt = lambda url, claim, allow_private: ""
        engine._factcheck_pool["https://fc.example/amber"] = {"url": "https://fc.example/amber", "title": "", "publisher": "S", "rating": "False",
            "date": "", "claim_text": "Ghislaine Maxwell's sister Isabel founded and owns Amber Alerts"}
        claim = {"claim": "Robert Maxwell founded Pergamon Press", "queries": [], "entities": ["Robert Maxwell", "Pergamon Press"]}
        self.assertEqual(engine._factcheck_matches(claim), [])

    def test_backend_skip_is_announced_once(self):
        from uvt import health
        health.mark("backend:duckduckgo", 600, "rate limit")
        self.engine("deepseek")
        self.assertEqual(sum(1 for _, message in self.lines if message.startswith("Skipping DuckDuckGo")), 1)


class EleventhDeviceRunTests(EngineCase):
    """An empty AI summary (21:48 run) and fact checks on three-subject claims."""

    CLAIMS = [{"id": 1, "claim": "A was CEO", "verdict": "FALSE", "confidence": "High", "finding": "A never was.", "context": ""},
              {"id": 2, "claim": "B made Z", "verdict": "TRUE", "confidence": "High", "finding": "It did.", "context": "Via a subsidiary."},
              {"id": 3, "claim": "C owns D", "verdict": "FALSE", "confidence": "High", "finding": "No.", "context": ""}]

    def test_wrapped_or_capitalised_replies_are_unwrapped(self):
        self.assertEqual(research._unwrap_synthesis({"report": {"Overall_Verdict": "False"}})["overall_verdict"], "False")
        self.assertFalse(research._synthesis_filled({"overall_verdict": "", "tldr": []}))

    def test_empty_summary_is_asked_again_then_built_from_verdicts(self):
        from uvt.providers import LLMResult
        engine, provider = self.engine("deepseek", research_mode="none")
        replies = iter(['{"overall_verdict": "", "summary": "", "tldr": []}', '{"notes": "nothing"}'])
        provider.generate = lambda *args, **kwargs: LLMResult(text=next(replies), model="m")
        synthesis = engine.synthesise(self.CLAIMS, ["The video lists claims."], "transcript")
        self.assertEqual(synthesis["overall_verdict"], "Mostly False")
        self.assertEqual(synthesis["gets_right"], ["[C2] B made Z"])
        self.assertEqual(synthesis["tldr"][0], "A was CEO: FALSE")
        self.assertEqual(synthesis["leaves_out"], ["Via a subsidiary."])
        self.assertTrue(any("written from the claim verdicts" in w for w in engine.warnings))

    def test_a_second_try_that_works_is_used(self):
        from uvt.providers import LLMResult
        engine, provider = self.engine("deepseek", research_mode="none")
        replies = iter(['{"overall_verdict": ""}', '{"result": {"overall_verdict": "False", "tldr": ["x"]}}'])
        provider.generate = lambda *args, **kwargs: LLMResult(text=next(replies), model="m")
        self.assertEqual(engine.synthesise(self.CLAIMS, [], "t")["overall_verdict"], "False")

    def test_three_subject_fact_check_counts_when_its_article_names_them_all(self):
        engine, _ = self.engine("deepseek")
        engine._page_excerpt = lambda url, claim, allow_private: "Snopes found no link between George Soros, IG Farben and Moderna."
        engine._factcheck_pool["https://fc.example/m"] = {"url": "https://fc.example/m", "title": "", "publisher": "S", "rating": "False", "date": "",
            "claim_text": "Moderna is linked to Anthony Fauci, Bill Gates, George Soros and Jeffrey Epstein"}
        claim = {"claim": "George Soros rebranded IG Farben as Moderna", "queries": [], "entities": ["George Soros", "IG Farben", "Moderna"]}
        self.assertEqual(len(engine._factcheck_matches(claim)), 1)


class TwelfthDeviceRunTests(EngineCase):
    """A 6-claim run that skipped the Maxwell lines, and merged strongest points."""

    def test_named_loose_sentences_trigger_a_second_review(self):
        chunk = "Guess who the first CEO of Moderna was? Crazy world we are living in. Her sister Isabel Maxwell owns the Amber Alert company."
        self.assertEqual(research.named_loose_sentences(chunk, [{"quote": "the first CEO of Moderna"}]),
                         ["Her sister Isabel Maxwell owns the Amber Alert company."])
        engine, _ = self.engine("deepseek", research_mode="none")
        engine.run(helpers.TRANSCRIPT + " Her sister Isabel Maxwell owns the Amber Alert company.")
        reviews = [c for c in self.state.calls("/deepseek/chat/completions") if "review a claim list" in c[3]["messages"][0]["content"]]
        self.assertEqual(len(reviews), 2)
        messages = [m for _, m in self.lines if "part 1" in m and ("missed" in m or "Second look" in m)]
        self.assertEqual(len(messages), 2)
        self.assertIn("Second look at part 1", messages[1])

    def test_strongest_points_are_split_per_claim(self):
        self.assertEqual(research.split_claim_points(["[C1] A is false. [C2] B is false.", "[C3] C"]),
                         ["[C1] A is false.", "[C2] B is false.", "[C3] C"])

    def test_hold_times(self):
        from uvt.providers import base
        self.assertEqual(base.COOLDOWN_SLOW, 7200)
        self.assertEqual(research.SEARCH_QUOTA_COOLDOWN, 12 * 3600)


class ThirteenthDeviceRunTests(EngineCase):
    def test_time_markers_are_stripped_from_quotes(self):
        claim = research.normalise_claim({"claim": "Epstein was the primary stockholder of Moderna",
                                          "quote": "who the primary [0:52] stockholder of Moderna was"})
        self.assertEqual(claim["quote"], "who the primary stockholder of Moderna was")


if __name__ == "__main__":
    unittest.main()
