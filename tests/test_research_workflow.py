"""Offline workflow checks exercise the actual chat, approval and research receipt paths."""

import asyncio
from html import escape
from unittest import TestCase
from urllib.parse import parse_qs, urlsplit

from integrations.net import HTTPResponse
from integrations.research_cache import SourceCache
from integrations.research_plan import ResearchLimits, rank_results, refinement, refinement_scope
from tests import test_research_traversal as fixture


class ApprovedResearchTests(TestCase):
    setUp = fixture.ResearchTraversalTests.setUp
    send = fixture.ResearchTraversalTests.send
    call = fixture.ResearchTraversalTests.call
    question = "What is the current admission price and which entry times apply for a child visiting the Fen Hall museum today?"

    def setup_pages(self):
        original = "https://tour.example.org/hall"
        official = "https://museum.example.org/admission"
        observed = []
        def results(url, title):
            return f'<a class="result__a" href="{url}">{escape(title)}</a>'

        async def request(method, url, *, allowed_hosts, headers, body, **options):
            self.assertEqual((method, body, set(headers), tuple(allowed_hosts)),
                             ("GET", None, {"Accept"}, (urlsplit(url).hostname,)))
            observed.append(url)
            if urlsplit(url).hostname == "html.duckduckgo.com":
                question, = parse_qs(urlsplit(url).query)["q"]
                html = results(original, "Tour index") if question == self.question else results(official, "Museum admission")
            elif urlsplit(url).hostname == "mwmbl.org":
                self.assertEqual(parse_qs(urlsplit(url).query), {"s": ["Fen Hall museum today"]})
                return HTTPResponse(200, {"content-type": "application/json"}, b"[]", url)
            elif url == original:
                html = "<p>Travel listing. See the official venue.</p>"
            elif url == official:
                html = "<p>Fen Hall child admission is GBP 6. Entry times are 10:00 and 13:00.</p>"
            else:
                self.fail("A source introduced an unapproved destination")
            return HTTPResponse(200, {"content-type": "text/html"}, html.encode(), url)
        self.transport.request = request
        return observed, official

    def test_missing_conditions_trigger_the_exact_reviewed_query_and_cite_read_source(self):
        observed, official = self.setup_pages()
        run = self.send(self.question)
        review = self.call("GET", run)["plan"]["approval"]
        second = refinement(self.question)
        self.assertIsNotNone(second)
        self.assertIn(refinement_scope(second), review["destinations"])
        self.assertEqual(observed, [])
        self.call("POST", "/integrations/approvals/" + review["id"] + "/decision", {"approve": True})
        completed = self.call("GET", run)
        self.assertEqual(completed["status"], "completed", completed["error"])
        result = completed["result"]
        self.assertEqual([parse_qs(urlsplit(url).query)["q"][0] for url in observed
                          if urlsplit(url).hostname == "html.duckduckgo.com"], [self.question, second])
        self.assertIn(official, result["answer"])
        self.assertIn("GBP 6", result["answer"])
        trace = result["research"]["trace"]
        self.assertEqual((trace["searches"], trace["page_reads"], trace["refinements"]), (3, 2, 1))
        self.assertEqual(trace["model_usage"]["calls"], 0)

    def test_review_rejection_and_limited_standing_consent_cannot_send_a_variant(self):
        import time
        observed, _ = self.setup_pages()
        run = self.send(self.question)
        review = self.call("GET", run)["plan"]["approval"]
        self.call("POST", "/integrations/approvals/" + review["id"] + "/decision", {"approve": False})
        self.assertEqual(observed, [])
        self.call("POST", "/integrations/chat-search/policy", {"enabled": True})
        self.app.state.integrations.research_limits = ResearchLimits(pages=3)
        run = self.send(self.question)
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            record = self.call("GET", run)
            if record["status"] in {"completed", "failed"}:
                break
            time.sleep(.01)
        self.assertEqual(record["status"], "completed", record)
        self.assertFalse(any("Additional search query:" in target for target in record["plan"]["approval"]["destinations"]))
        self.assertEqual(record["result"]["research"]["trace"]["searches"], 1)

    def test_page_budget_includes_failures_and_preserves_partial_sources(self):
        observed, _ = self.setup_pages()
        self.app.state.integrations.research_limits = ResearchLimits(pages=1)
        run = self.send(self.question)
        review = self.call("GET", run)["plan"]["approval"]
        self.call("POST", "/integrations/approvals/" + review["id"] + "/decision", {"approve": True})
        record = self.call("GET", run)
        self.assertEqual(record["status"], "completed", record)
        trace = record["result"]["research"]["trace"]
        self.assertEqual((trace["page_reads"], trace["stop_reason"]), (1, "page_budget"))
        self.assertNotIn("https://museum.example.org/admission", observed)
        self.assertNotIn("GBP 6", record["result"]["answer"])

    def test_conflicting_linked_prices_cannot_disappear_under_one_source_cap(self):
        index = "https://museum.example.org/index"
        detail = "https://museum.example.org/admission"
        query = "Search for the Fen Hall child admission price"

        async def read(method, url, **options):
            if urlsplit(url).hostname == "html.duckduckgo.com":
                page = f'<a class="result__a" href="{index}">Fen Hall price</a>'
            elif url == index:
                page = f'<p>Fen Hall child admission costs GBP 6.</p><a href="{detail}">Official Fen Hall price</a>'
            elif url == detail:
                page = '<p>Fen Hall child admission costs GBP 7.</p>'
            else:
                self.fail("Unexpected destination")
            return HTTPResponse(200, {"content-type": "text/html"}, page.encode(), url)

        self.transport.request = read
        profile = {"search_provider": "duckduckgo", "allowed_hosts": ["museum.example.org"]}
        self.call("POST", "/integrations", {"id": "museum", "kind": "web", "config": profile}, status=201)
        self.call("POST", "/integrations/museum/state", {"enabled": True})
        review = self.call("POST", "/integrations/research",
                           {"query": query, "integration": "museum", "limit": 1}, status=202)
        receipt = self.call("POST", "/integrations/approvals/" + review["id"] + "/decision", {"approve": True})
        report = receipt["result"]
        self.assertEqual(len(report["sources"]), 1)
        self.assertEqual(report["assessment"]["status"], "partial")
        self.assertIn({"reason": "conflict_outside_citation_limit"}, report["assessment"]["gaps"])
        self.assertTrue(all(row["kind"] == "excerpt" for row in report["assessment"]["findings"]))

    def test_question_selects_deep_passage_from_named_url_without_link_permission(self):
        url = "https://records.example.org/annual"
        target = "Heron-island nesting survey counted 85 pairs at the east cliff."
        observed = []

        async def read(method, target_url, **options):
            observed.append(target_url)
            body = ("Appendix footnote. " * 1300 + "\n" + target).encode()
            return HTTPResponse(200, {"content-type": "text/plain"}, body, target_url)

        self.transport.request = read
        report, result = fixture.ResearchTraversalTests.approve(self, f"Check {url} for the Heron-island nesting survey")
        self.assertEqual(observed, [url])
        self.assertIn(target, result["answer"])
        self.assertTrue(report["sources"][0]["truncated"])
        self.assertEqual(report["trace"]["searches"], 0)

    def test_queue_delay_and_slow_second_source_return_first_source_before_outer_timeout(self):
        class DelayedSlot:
            async def __aenter__(self):
                await asyncio.sleep(.65)

            async def __aexit__(self, *_):
                pass

        first = "https://archive.example.org/records"
        second = "https://archive.example.org/addendum"
        observed = []

        async def read(method, url, **options):
            observed.append(url)
            if url == second:
                await asyncio.sleep(5)
            return HTTPResponse(200, {"content-type": "text/plain"}, b"Published annual findings.", url)

        self.transport.request = read
        service = self.app.state.integrations
        service.research_limits = ResearchLimits(timeout_seconds=2)
        service.research_slots = DelayedSlot()
        report, result = fixture.ResearchTraversalTests.approve(self, f"Compare {first} and {second}.")
        self.assertEqual(observed, [first, second])
        self.assertEqual(report["trace"]["stop_reason"], "time_budget")
        self.assertEqual([s["url"] for s in result["sources"]], [first])
        self.assertIn("Published annual findings", result["answer"])

    def test_duplicate_marketing_hits_do_not_hide_a_lower_ranked_manual(self):
        items = [{"url": f"https://reviews.example.org/deals/{index}", "title": "Atlas tariff"}
                 for index in range(7)]
        manual = {"url": "https://manual.example.org/docs/tariff", "title": "Atlas tariff"}
        self.assertEqual(rank_results([*items, manual], "What does the Atlas tariff cover?")[0], manual["url"])
        self.assertIsNone(refinement("Who won the last election?"))
        technical = "מה ידוע לפי תיעוד על Atlas SDK ועל מגבלות של גרסה 4.5 עבור משתמש חדש?"
        bilingual = refinement(technical)
        self.assertIn("documentation", bilingual)
        self.assertIn("Atlas", bilingual)
        self.assertIn("4.5", bilingual)
        for key, value in (("SEARCHES", 0), ("PAGES", 999), ("TIMEOUT_SECONDS", "0.0"),
                           ("RETRIES", -1), ("CONCURRENCY", 3), ("MODEL_TOKENS", "bad")):
            with self.assertRaises(ValueError):
                ResearchLimits.from_env({"RELAY_RESEARCH_" + key: value})


class CitedCostChatTests(TestCase):
    setUp = fixture.ResearchTraversalTests.setUp
    send = fixture.ResearchTraversalTests.send
    call = fixture.ResearchTraversalTests.call
    approve = fixture.ResearchTraversalTests.approve

    def test_approved_price_sheet_returns_only_a_conditional_calculated_component(self):
        self.transport.pages[fixture.INDEX] = "<p>As of 2024-09-02, Fen Studio costs EUR 3.27 per hour.</p>"
        question = (f"Check {fixture.INDEX}. As of 2024-09-02, what is the total cost "
                    'of 12 hours on the "Fen Studio" plan?')
        report, chat = self.approve(question)
        self.assertEqual(self.transport.requests, [fixture.INDEX])
        self.assertEqual(report["assessment"]["status"], "partial")
        calculation, = [row for row in report["assessment"]["findings"] if row["kind"] == "calculated"]
        self.assertEqual(calculation["amount"], "39.24")
        self.assertIn("12 × EUR 3.27 = EUR 39.24 [S1]", chat["answer"])
        self.assertEqual(report["trace"]["model_usage"]["calls"], 0)


class ResearchCacheWorkflowTests(TestCase):
    question = "What does the historical museum manual say about admission?"
    config = {"search_provider": "wikimedia", "allowed_hosts": ["archive.example.com"]}

    def setUp(self):
        fixture.ResearchTraversalTests.setUp(self)
        self.clock = 0
        self.app.state.integrations.source_cache = SourceCache(clock=lambda: self.clock)
        self.source_status = 200

        async def read(method, url, *, allowed_hosts, headers, body, **limits):
            self.assertEqual((url, method, tuple(allowed_hosts), set(headers), body),
                             (fixture.INDEX, "GET", ("archive.example.com",), {"Accept"}, None))
            self.transport.requests.append(url)
            version = len(self.transport.requests)
            return HTTPResponse(self.source_status, {"content-type": "text/plain", "cache-control": "max-age=30"},
                                f"Museum manual edition {version}: admission procedures.".encode(), url)

        self.transport.request = read
        self.install("default")

    call = fixture.ResearchTraversalTests.call

    def install(self, project):
        route = f"/api/projects/{project}/integrations"
        profile = {"id": "archive", "kind": "web", "config": self.config}
        installed = self.api.post(route, json=profile)
        self.assertEqual(installed.status_code, 201, installed.text)
        self.assertEqual(self.api.post(route + "/archive/state", json={"enabled": True}).status_code, 200)

    def review(self, query=None, *, project="default", approve=True):
        route = f"/api/projects/{project}/integrations"
        body = {"query": query or self.question, "sources": [fixture.INDEX], "integration": "archive"}
        requests_before = list(self.transport.requests)
        pending = self.api.post(route + "/research", json=body)
        self.assertEqual(pending.status_code, 202, pending.text)
        self.assertEqual(pending.json()["status"], "pending")
        self.assertEqual(self.transport.requests, requests_before)
        decision = self.api.post(route + "/approvals/" + pending.json()["id"] + "/decision", json={"approve": approve})
        self.assertEqual(decision.status_code, 200, decision.text)
        return decision.json()

    def read_source(self, query=None, *, project="default", cached=False):
        before = len(self.transport.requests)
        receipt = self.review(query, project=project)
        self.assertEqual(receipt["status"], "completed", receipt.get("error"))
        trace = receipt["result"]["trace"]
        self.assertEqual((trace["page_reads"], trace["cache_hits"]), (0, 1) if cached else (1, 0))
        self.assertEqual(len(self.transport.requests) - before, 0 if cached else 1)
        return receipt["result"]["sources"][0]

    def test_fresh_source_reuse_requires_approval_and_preserves_original_provenance(self):
        original = self.read_source()
        self.assertEqual(self.review(approve=False)["status"], "denied")
        self.assertEqual(self.transport.requests, [fixture.INDEX])
        self.clock = 29
        cached = self.read_source(cached=True)
        self.assertTrue(cached["cache_hit"])
        for field in ("sha256", "retrieved_at", "excerpt"):
            self.assertEqual(cached[field], original[field])

    def test_expired_source_failure_returns_no_old_evidence_and_next_approval_recovers(self):
        original = self.read_source()
        self.clock = 30
        self.source_status = 429
        failed = self.review()
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(failed["error"]["code"], "no_sources")
        self.assertEqual(failed["error"]["trace"]["errors"], {"rate_limited": 1})
        self.assertEqual(len(self.call("GET", "/knowledge")), 1)
        self.source_status = 200
        recovered = self.read_source()
        self.assertIn("edition 3", recovered["excerpt"])
        self.assertNotEqual(recovered["sha256"], original["sha256"])

    def test_project_reconfiguration_and_other_project_each_require_a_new_read(self):
        original = self.read_source()
        project = self.api.post("/api/projects", json={"id": "annex", "title": "Annex"})
        self.assertEqual(project.status_code, 201)
        self.install("annex")
        other = self.read_source(project="annex")
        self.assertIn("edition 2", other["excerpt"])
        self.assertEqual(self.read_source(cached=True)["sha256"], original["sha256"])

        self.call("PUT", "/integrations/archive", {"config": self.config})
        self.call("POST", "/integrations/archive/state", {"enabled": True})
        updated = self.read_source()
        self.assertIn("edition 3", updated["excerpt"])
        self.assertEqual(self.read_source(project="annex", cached=True)["sha256"], other["sha256"])

    def test_different_questions_do_not_reuse_a_passage_selected_for_another_topic(self):
        original = self.read_source()
        self.assertIn("edition 2", self.read_source("Check the historical museum manual for opening hours.")["excerpt"])
        self.assertEqual(self.read_source(cached=True)["excerpt"], original["excerpt"])

    def test_prices_in_a_manual_are_refetched_on_each_approved_read(self):
        question = "Check the museum manual for admission prices."
        first = self.read_source(question)
        latest = self.read_source(question)
        self.assertNotEqual(latest["sha256"], first["sha256"])
