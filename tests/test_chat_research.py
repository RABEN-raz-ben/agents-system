"""Exercise automatic chat research through the production API and an offline web fixture."""

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from datetime import datetime, timezone
import secrets
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from threading import Event
import time
import unittest
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs, quote, urlsplit

from fastapi.testclient import TestClient

from backend.app import create_app
from backend.chat_research import research_source_limit
from integrations import sports
from integrations.net import HTTPResponse, NetworkDenied
from integrations.research import _model_claims, _supports_answer
from integrations.research_destinations import LINKED_SOURCE_SCOPE
from integrations.research_plan import ResearchLimits
from orchestration.capacity import JobCapacity
from tests.test_integrations import Fixture, WEB
from tests.test_sports_research import schedule


class ChatResearchTests(unittest.TestCase):
    question = "What is the latest count in the brown bird census?"
    named_source = "Check https://en.wikipedia.org/wiki/Bird_census"
    project = "/api/projects/default"

    def setUp(self):
        data = self.enterContext(TemporaryDirectory())
        self.roles = {role: secrets.token_urlsafe(32) for role in ("ADMIN", "OPERATOR", "VIEWER")}
        settings = {role + "_TOKEN": token for role, token in self.roles.items()}
        self.web = Fixture()
        self.settings = {**settings, "DATA_DIR": data, "MODEL_PROVIDER": "mock"}
        self.server = self.enterContext(ExitStack())
        self.start_server()
        conversation = self.call("POST", "/conversations", {"title": "Bird counts"}, status=201)
        self.chat = "/conversations/" + conversation["id"]

    def start_server(self):
        app = create_app(self.settings, integration_transport=self.web)
        self.api = self.server.enter_context(TestClient(app))

    def call(self, method, route, body=None, *, role="OPERATOR", status=200, project=None):
        response = self.api.request(method, (project or self.project) + route, json=body,
                                    headers={"Authorization": "Bearer " + self.roles[role]})
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def profile(self, enabled=True, *, project=None, config=WEB):
        self.call("POST", "/integrations", {"id": "public-web", "kind": "web", "config": config},
                  project=project, role="ADMIN", status=201)
        if enabled:
            self.call("POST", "/integrations/public-web/state", {"enabled": True}, project=project, role="ADMIN")

    def send(self, text, **fields):
        run = self.call("POST", self.chat + "/messages", {"prompt": text, **fields}, status=202)
        return self.chat + "/runs/" + run["id"]

    def wait_for(self, read, predicate):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            state = read()
            if predicate(state):
                return state
            time.sleep(.02)
        self.fail(f"Chat did not reach expected state. Last response: {state!r}")

    def approvals(self):
        return self.call("GET", "/integrations")["approvals"]

    def pending(self):
        approvals = self.wait_for(self.approvals, bool)
        self.assertEqual(len(approvals), 1)
        item = approvals[0]
        self.assertEqual((item["capability"], item["status"]), ("research.run", "pending"))
        self.assertEqual(item["arguments"]["query"], self.question)
        self.assertEqual(item["integration"], "public-web")
        self.assertEqual(self.web.calls, [])
        return "/integrations/approvals/" + item["id"] + "/decision"

    def activity(self, run):
        return [event["detail"] for event in self.call("GET", run + "/events")
                if event["kind"] == "research.activity"]

    def test_long_public_question_requires_fresh_review_and_keeps_late_conditions(self):
        from orchestration.web_intent import public_search_text
        self.call("POST", "/integrations/chat-search/policy", {"enabled": True}, role="ADMIN")
        question = ("Which public libraries offer Sunday access in Northport as of 2033-09-18? "
                    "Include requirements for visitors attending without a library card. "
                    "Check the building and the reading room separately, including whether an adult "
                    "can request a book on site. Give the dates of the schedule and of the latest "
                    "service notice. Check whether entry requires a prior reservation for Room 19B.")
        self.assertGreater(len(question), 360)
        path = self.send(question)
        review = self.call("GET", path)["plan"]["approval"]
        self.assertEqual(review["status"], "pending")
        self.assertEqual(self.web.calls, [])
        self.assertEqual(review["arguments"]["query"], question)
        self.assertIn(public_search_text(question), str(review["destinations"]))
        self.assertIn("19B", public_search_text(question))

    def test_complex_question_can_read_more_than_three_result_pages_after_review(self):
        question = ("Check online for current Cedar ferry prices, travel times and accessibility "
                    "for visitors traveling between Northport and Harbor Point.")
        urls = [f"https://publisher-{index}.example/ferries" for index in range(8)]
        fetched = []

        async def read(method, url, **kwargs):
            if urlsplit(url).hostname == "html.duckduckgo.com":
                body = "".join(f'<a class="result__a" href="{href}">Cedar ferry guide</a>' for href in urls)
            else:
                if urlsplit(url).hostname == "en.wikipedia.org":
                    return HTTPResponse(200, {"content-type": "application/json"}, b'{"query":{"search":[]}}', url)
                self.assertIn(url, urls)
                fetched.append(url)
                body = "<p>An unrelated archive of pottery exhibitions.</p>"
            return HTTPResponse(200, {"content-type": "text/html"}, body.encode(), url)

        path = self.send(question)
        review = self.call("GET", path)["plan"]["approval"]
        limit = review["arguments"]["limit"]
        self.assertGreater(limit, 3)
        self.assertEqual(review["status"], "pending")
        self.assertEqual(self.web.calls, [])
        self.assertIn("GET up to 8 public HTTPS URLs from search results", review["destinations"])
        with patch.object(self.web, "request", read):
            self.call("POST", "/integrations/approvals/" + review["id"] + "/decision",
                      {"approve": True}, role="ADMIN")
            result = self.finished(path)
        self.assertEqual(result["status"], "completed", result.get("error"))
        self.assertGreater(len(set(fetched)), 3)
        transcript = self.call("GET", self.chat)
        saved = next(run for run in transcript["runs"] if run["id"] == result["id"])
        self.assertEqual([row["url"] for row in saved["web_sources"]], fetched)
        self.assertGreater(len(fetched), limit)
        self.assertLessEqual(len(fetched), 8)

    def test_operator_can_grant_and_revoke_adaptive_discovery_for_compound_queries(self):
        policy = "/integrations/chat-search/policy"
        question = ("Check online for current Cedar ferry prices, travel times and accessibility "
                    "for visitors traveling between Northport and Harbor Point.")
        urls = [f"https://publisher-{n}.example/ferry" for n in range(8)]
        fetched = []

        async def read(method, url, **kwargs):
            if urlsplit(url).hostname == "html.duckduckgo.com":
                body = "".join(f'<a class="result__a" href="{href}">Ferry archive</a>' for href in urls)
            else:
                self.assertIn(url, urls)
                fetched.append(url)
                body = "Archived map of local pottery exhibitions."
            return HTTPResponse(200, {"content-type": "text/html"}, body.encode(), url)

        self.call("POST", policy, {"enabled": True, "adaptive_research": True}, status=403)
        self.call("POST", policy, {"enabled": True, "adaptive_research": True}, role="ADMIN")
        with patch.object(self.web, "request", read):
            result = self.finished(self.send(question))
            self.assertEqual(result["status"], "completed", result.get("error"))
            self.assertGreater(len(set(fetched)), 3)
            self.assertLessEqual(len(fetched), 8)
            count = len(fetched)
            self.call("POST", policy, {"enabled": True, "adaptive_research": False}, role="ADMIN")
            review = self.call("GET", self.send(question))["plan"]["approval"]
            self.assertEqual(review["status"], "pending")
            self.assertEqual(len(fetched), count)

    def test_reprints_and_topical_mentions_require_another_read_before_price_is_corroborated(self):
        question = 'What is the price of "Lake-81" today?'
        urls = [f"https://publisher-{index}.example/lake" for index in range(5)]
        fetched = []
        day = datetime.now(timezone.utc).date().isoformat()
        statement = f"As of {day}, Lake-81 costs USD 26."

        async def read(method, url, **kwargs):
            if urlsplit(url).hostname == "html.duckduckgo.com":
                body = "".join(f'<a class="result__a" href="{href}">Lake-81 price</a>' for href in urls)
            else:
                fetched.append(url)
                if url in urls[:2]:
                    body = statement
                elif url == urls[2]:
                    body = "Lake-81 opened a ticket office on Monday."
                else:
                    body = f"Ticket office records show Lake-81 costs USD 26 as of {day}."
            return HTTPResponse(200, {"content-type": "text/html"}, body.encode(), url)

        with patch("backend.chat_research.research_source_limit", AsyncMock(return_value=5)):
            path = self.send(question)
        review = self.call("GET", path)["plan"]["approval"]
        with patch.object(self.web, "request", read):
            self.call("POST", "/integrations/approvals/" + review["id"] + "/decision",
                      {"approve": True}, role="ADMIN")
            result = self.finished(path)
        self.assertEqual(fetched, urls[:4])
        ledger = result["result"]["research"]["assessment"]
        self.assertEqual(ledger["status"], "supported", ledger)
        self.assertTrue(ledger["duplicates"])

    def test_named_document_returns_two_literal_settings_and_their_locations_without_inference(self):
        url = "https://docs.example.org/defaults"
        question = "What are the values of INDEX_WIDTH and PAGE_LIMIT in " + url + "?"
        doc = b"Defaults\nINDEX_WIDTH = 64\nPAGE_LIMIT = 512\n"
        read = AsyncMock(return_value=HTTPResponse(200, {"content-type": "text/plain"}, doc, url))
        path = self.send(question)
        approval = self.call("GET", path)["plan"]["approval"]
        with patch.object(self.web, "request", read):
            self.call("POST", "/integrations/approvals/" + approval["id"] + "/decision",
                      {"approve": True}, role="ADMIN")
        answer = self.finished(path)["result"]
        self.assertEqual(read.await_count, 1)
        self.assertIn("PAGE\\_LIMIT = 512", answer["answer"])
        ledger = answer["research"]["assessment"]
        self.assertEqual(ledger["status"], "supported")
        for row in ledger["findings"]:
            self.assertEqual(row["kind"], "explicit")
            excerpt = answer["sources"][0]["excerpt"]
            self.assertEqual(excerpt[row["start"]:row["end"]], row["quote"])

    def finished(self, run):
        return self.wait_for(lambda: self.call("GET", run),
                             lambda item: item["status"] in {"completed", "failed", "cancelled"})

    def test_exact_approved_query_returns_source_to_same_chat(self):
        self.profile()
        # Previous conversation content must stay out of the search provider's request.
        self.finished(self.send("Remember my private nickname is Nightjar."))
        run = self.send(self.question)
        decision = self.pending()
        stored = self.call("GET", run)
        self.assertIn(stored["plan"]["approval"]["id"], decision)
        self.call("POST", decision, {"approve": True}, status=403)
        self.assertEqual(self.web.calls, [])
        approval = self.call("POST", decision, {"approve": True}, role="ADMIN")
        self.assertEqual(approval["status"], "completed")
        self.assertIn("SHA-256", approval["result"]["report"])
        self.assertEqual(self.finished(run)["status"], "completed")
        chat = self.call("GET", self.chat)
        history = chat["messages"]
        self.assertNotIn("web_sources", chat["runs"][0])
        cards = chat["runs"][-1]["web_sources"]
        self.assertEqual(cards, [{k: src[k] for k in ("id", "title", "url", "excerpt")}
                                 for src in approval["result"]["sources"]])
        self.assertEqual(self.activity(run), [{"stage": "search", "host": "en.wikipedia.org"},
                                              {"stage": "fetch", "host": "en.wikipedia.org"},
                                              {"stage": "search", "host": "en.wikipedia.org"}, {"stage": "synthesize"}])
        self.assertEqual(history[-1]["run_id"], run.rsplit("/", 1)[1])
        self.assertEqual(history[-1]["role"], "assistant")
        self.assertIn("Source excerpts", history[-1]["content"])
        self.assertNotIn("SHA-256", history[-1]["content"])
        self.assertIn("exactly 17 birds", history[-1]["content"])
        self.assertIn("https://en.wikipedia.org/wiki/Bird_census", history[-1]["content"])
        self.call("POST", decision, {"approve": True}, role="ADMIN", status=409)
        self.assertEqual(len(self.web.calls), 3)
        self.assertNotIn("Nightjar", repr(self.web.calls))

    def test_discovery_drops_private_links_before_read_receipt_and_chat(self):
        self.call("POST", "/integrations/chat-search/policy", {"enabled": True}, role="ADMIN")
        safe = "https://bulletin.example/tariff?region=west&id=42"
        private = (
            "https://bulletin.example/tariff?%74oken=fixture-private",
            "https://bulletin.example/tariff?name=person%2540example.com",
            "https://bulletin.example/tariff?claim=" + "v9" * 38,
        )
        calls = []
        async def sources(method, url, **kwargs):
            calls.append(url)
            if urlsplit(url).hostname == "html.duckduckgo.com":
                body = "".join(f'<a class="result__a" href="{href}">Tariff bulletin</a>' for href in (*private, safe))
                return HTTPResponse(200, {"content-type": "text/html"}, body.encode(), url)
            self.assertEqual(url, safe)
            return HTTPResponse(200, {"content-type": "text/csv"}, b"Region,Tariff\nWest,8 EUR\n", url)

        with patch.object(self.web, "request", sources):
            run = self.send("Check online for the published tariff for west zone ferries.")
            result = self.finished(run)
        self.assertEqual(result["status"], "completed", result)
        self.assertEqual(calls[1:], [safe])
        self.assertEqual([src["url"] for src in result["result"]["sources"]], [safe])
        chat = self.call("GET", self.chat)
        self.assertIn("West", chat["messages"][-1]["content"])
        for target in private:
            self.assertNotIn(target, repr(self.approvals()) + repr(chat))

    def test_new_project_discovers_a_source_for_the_hebrew_weather_question(self):
        self.call("POST", "/integrations/chat-search/policy", {"enabled": True}, role="ADMIN")
        question = "מה המזג אוויר באשדוד היום?"
        url = "https://forecast.example.com/ashdod"
        calls = []

        async def weather(method, target, *, allowed_hosts, headers, **options):
            calls.append(target)
            self.assertEqual(method, "GET")
            self.assertNotIn("Authorization", headers)
            if len(calls) == 1:
                self.assertEqual(tuple(allowed_hosts), ("html.duckduckgo.com",))
                body = f'<a class="result__a" href="{url}">Ashdod weather</a>'
            else:
                self.assertEqual(target, url)
                self.assertEqual(tuple(allowed_hosts), ("forecast.example.com",))
                body = "<title>תחזית אשדוד</title><p>באשדוד היום צפויות 20 מעלות.</p>"
            return HTTPResponse(200, {"content-type": "text/html"}, body.encode(), target)

        with patch.object(self.web, "request", weather):
            run = self.send(question)
            result = self.finished(run)
        self.assertEqual(result["status"], "completed", result)
        receipt = self.approvals()[0]
        self.assertEqual(receipt["arguments"], {"query": question, "sources": [], "limit": 3, "adaptive": True})
        self.assertEqual(receipt["integration"], "chat-web")
        self.assertEqual(receipt["status"], "completed")
        self.assertIn("GET up to 3 public HTTPS URLs from search results", receipt["destinations"])
        self.call("POST", "/integrations/approvals/" + receipt["id"] + "/decision",
                  {"approve": True}, role="ADMIN", status=409)
        self.assertEqual(len(calls), 2)
        self.assertIn("20 מעלות", result["result"]["answer"])
        self.assertEqual(self.activity(run), [{"stage": "search", "host": "html.duckduckgo.com"},
                                             {"stage": "fetch", "host": "forecast.example.com"},
                                             {"stage": "synthesize"}])

    def test_codex_competitors_read_official_pages_after_approval(self):
        question = "תמצא מתחרים לאפליקציה קודקס"
        run = self.send(question)
        receipt = self.call("GET", run)["plan"]["approval"]
        self.assertEqual(receipt["status"], "pending")
        self.assertEqual(self.web.calls, [])
        urls = [f"https://raw.githubusercontent.com/{repo}/main/README.md" for repo in
                ("anthropics/claude-code", "github/copilot-cli", "google-gemini/gemini-cli")]
        for url in urls:
            self.assertIn("GET " + url, receipt["destinations"])
        calls = []

        searches = []
        async def read(method, target, *, allowed_hosts, headers, **limits):
            self.assertEqual(method, "GET")
            if urlsplit(target).hostname == "html.duckduckgo.com":
                self.assertEqual(tuple(allowed_hosts), ("html.duckduckgo.com",))
                searches.append(parse_qs(urlsplit(target).query)["q"][0])
                return HTTPResponse(200, {"content-type": "text/html"}, b"<p>No additional results</p>", target)
            if urlsplit(target).hostname == "mwmbl.org":
                self.assertEqual(tuple(allowed_hosts), ("mwmbl.org",))
                self.assertEqual(parse_qs(urlsplit(target).query), {"s": [question]})
                return HTTPResponse(200, {"content-type": "application/json"}, b"[]", target)
            self.assertEqual(tuple(allowed_hosts), ("raw.githubusercontent.com",))
            self.assertIn(target, urls)
            self.assertNotIn("Authorization", headers)
            calls.append(target)
            # The first publisher is unavailable. The next published pages still provide evidence.
            status = 503 if target == urls[0] else 200
            return HTTPResponse(status, {"content-type": "text/plain"}, b"A coding assistant for the terminal.", target)

        with patch.object(self.web, "request", read):
            self.call("POST", "/integrations/approvals/" + receipt["id"] + "/decision", {"approve": True}, role="ADMIN")
            result = self.finished(run)
        self.assertEqual(result["status"], "completed", result)
        self.assertEqual(calls, urls)
        self.assertIn(question, searches)
        self.assertEqual({s["url"] for s in result["result"]["sources"]}, set(urls[1:]))
        self.assertNotIn(urls[0], result["result"]["answer"])

    def test_unknown_hebrew_topic_recovers_through_language_matched_search(self):
        self.call("POST", "/integrations/chat-search/policy",
                  {"enabled": True, "expanded_discovery": True}, role="ADMIN")
        question = "חפש באינטרנט מידע על נדידת חסידות"
        wiki_host = "he.wikipedia.org"
        article_title = "נדידת חסידות"
        page = f"https://{wiki_host}/wiki/" + quote("נדידת_חסידות")
        for status in (200, 202):
            calls = []

            async def read(method, target, *, allowed_hosts, headers, **limits):
                host = urlsplit(target).hostname
                self.assertEqual((method, tuple(allowed_hosts)), ("GET", (host,)))
                self.assertNotIn("Authorization", headers)
                calls.append(target)
                if host == "html.duckduckgo.com":
                    self.assertEqual(parse_qs(urlsplit(target).query)["q"], [question])
                    return HTTPResponse(status, {"content-type": "text/html"}, b"<p>No results</p>", target)
                self.assertEqual((host, urlsplit(target).path), (wiki_host, "/w/api.php"))
                params = parse_qs(urlsplit(target).query)
                if params.get("list") == ["search"]:
                    payload = {"query": {"search": [{"title": article_title, "snippet": "Unverified preview"}]}}
                else:
                    self.assertEqual(params["prop"], ["extracts"])
                    self.assertEqual(params["titles"], [article_title])
                    self.assertEqual(params["explaintext"], ["1"])
                    self.assertLessEqual(int(params["exchars"][0]), 1200)
                    payload = {"query": {"pages": [{"pageid": 42, "ns": 0, "title": article_title,
                                                    "extract": "חסידות נודדות בלהקות."}]}}
                return HTTPResponse(200, {"content-type": "application/json"}, json.dumps(payload).encode(), target)

            with self.subTest(status=status), patch.object(self.web, "request", read):
                run = self.send(question)
                result = self.finished(run)
                self.assertEqual(result["status"], "completed", result)
                self.assertEqual(len(calls), 3)
                self.assertEqual([s["url"] for s in result["result"]["sources"]], [page])
                self.assertIn("חסידות נודדות בלהקות", result["result"]["answer"])
                self.assertNotIn("Unverified preview", result["result"]["answer"])

    def test_wikipedia_requires_an_extract_for_the_selected_article(self):
        self.call("POST", "/integrations/chat-search/policy",
                  {"enabled": True, "expanded_discovery": True}, role="ADMIN")
        for page in ({"ns": 0, "title": "Storks", "missing": True},
                     {"pageid": 42, "ns": 0, "title": "Storks", "extract": ""},
                     {"pageid": 42, "ns": 0, "title": "Cranes", "extract": "A different bird."}):
            with self.subTest(page=page):
                read = AsyncMock(side_effect=[
                    HTTPResponse(202, {"content-type": "text/html"}, b"", ""),
                    HTTPResponse(200, {"content-type": "application/json"},
                                 b'{"query":{"search":[{"title":"Storks","snippet":"A preview."}]}}', ""),
                    HTTPResponse(200, {"content-type": "application/json"},
                                 json.dumps({"query": {"pages": [page]}}).encode(), ""),
                ])
                with patch.object(self.web, "request", read):
                    result = self.finished(self.send("Search for stork migration"))
                self.assertEqual(result["error"]["code"], "research_no_sources")
                self.assertIsNone(result["result"])
                self.assertEqual(read.await_count, 3)
                self.assertEqual(parse_qs(urlsplit(read.await_args.args[1]).query)["titles"], ["Storks"])

    def test_unreadable_primary_results_and_empty_fallback_finish_without_citations(self):
        self.call("POST", "/integrations/chat-search/policy",
                  {"enabled": True, "expanded_discovery": True}, role="ADMIN")
        read = AsyncMock(side_effect=[
            HTTPResponse(200, {"content-type": "text/html"},
                         b'<a class="result__a" href="https://archive.example.org/storks">Storks</a>', ""),
            HTTPResponse(503, {}, b"", ""),
            HTTPResponse(200, {"content-type": "application/json"}, b'{"query":{"search":[]}}', ""),
        ])
        with patch.object(self.web, "request", read):
            result = self.finished(self.send("Search for stork migration"))
        self.assertEqual(result["error"]["code"], "research_no_sources")
        self.assertIsNone(result["result"])
        self.assertEqual([urlsplit(call.args[1]).hostname for call in read.await_args_list],
                         ["html.duckduckgo.com", "archive.example.org", "en.wikipedia.org"])

    def test_search_egress_denial_does_not_trigger_secondary_search(self):
        self.call("POST", "/integrations/chat-search/policy",
                  {"enabled": True, "expanded_discovery": True}, role="ADMIN")
        with patch.object(self.web, "request", side_effect=NetworkDenied("policy rejected request")) as read:
            result = self.finished(self.send("Search for stork migration"))
        self.assertEqual(result["status"], "failed")
        self.assertEqual(self.approvals()[0]["error"]["code"], "destination_denied")
        self.assertEqual(read.await_count, 1)
        self.assertEqual(urlsplit(read.await_args.args[1]).hostname, "html.duckduckgo.com")

    def test_operator_installed_chat_web_with_default_settings_still_requires_review(self):
        config = {"search_provider": "duckduckgo", "allowed_hosts": [], "discover_sources": True}
        self.call("POST", "/integrations", {"id": "chat-web", "kind": "web", "config": config},
                  role="ADMIN", status=201)
        self.call("POST", "/integrations/chat-web/state", {"enabled": True}, role="ADMIN")
        run = self.send(self.question)
        self.assertEqual(self.call("GET", run)["plan"]["approval"]["status"], "pending")
        self.assertEqual(self.web.calls, [])

    def test_existing_consent_keeps_generic_search_scoped_and_reviews_official_sources(self):
        policy = "/integrations/chat-search/policy"
        self.call("POST", policy, {"enabled": True}, role="ADMIN")
        async def challenged(method, url, **options):
            self.assertTrue(url.startswith("https://html.duckduckgo.com/html/?"))
            self.web.calls.append(url)
            return HTTPResponse(202, {"content-type": "text/html"}, b"", url)

        with patch.object(self.web, "request", challenged):
            record = self.finished(self.send(self.question))
            self.assertEqual(record["status"], "failed")
        self.assertEqual(len(self.web.calls), 1)
        self.assertEqual(record["error"]["code"], "research_search_unavailable")
        retry = self.send(self.question)
        review = self.call("GET", retry)["plan"]["approval"]
        self.assertEqual(review["status"], "pending")
        self.assertIn("GET https://en.wikipedia.org/w/api.php", review["destinations"])
        self.assertEqual(len(self.web.calls), 1)
        self.call("POST", "/integrations/approvals/" + review["id"] + "/decision", {"approve": False}, role="ADMIN")
        self.assertEqual(self.finished(retry)["error"]["code"], "research_denied")
        run = self.send("תמצא מתחרים לאפליקציה קודקס")
        review = self.call("GET", run)["plan"]["approval"]
        self.assertEqual(review["status"], "pending")
        self.assertTrue(any("raw.githubusercontent.com/" in url for url in review["destinations"]))
        self.assertEqual(len(self.web.calls), 1)
        self.call("POST", "/integrations/approvals/" + review["id"] + "/decision", {"approve": False}, role="ADMIN")
        self.assertEqual(self.finished(run)["error"]["code"], "research_denied")
        self.assertEqual(len(self.web.calls), 1)
        self.call("POST", policy, {"enabled": True, "expanded_discovery": True}, role="ADMIN")
        self.assertTrue(self.call("GET", "/integrations")["features"]["expanded_discovery"])

    def test_public_search_requires_project_consent_and_can_be_revoked(self):
        policy = "/integrations/chat-search/policy"
        self.call("POST", policy, {"enabled": True}, status=403)
        self.assertFalse(self.call("GET", "/integrations")["features"]["automatic_chat_search"])
        run = self.send(self.question)
        self.assertEqual(self.approvals()[0]["status"], "pending")
        self.call("POST", run + "/cancel")
        self.call("POST", policy, {"enabled": True}, role="ADMIN")
        self.server.close()
        self.start_server()
        self.assertTrue(self.call("GET", "/integrations")["features"]["automatic_chat_search"])
        self.call("POST", "/projects", {"id": "other", "title": "Other"}, project="/api", status=201)
        other = self.call("GET", "/integrations", project="/api/projects/other")
        self.assertFalse(other["features"]["automatic_chat_search"])
        self.call("POST", policy, {"enabled": False}, role="ADMIN")
        latest = self.send(self.question)
        self.assertEqual(self.call("GET", latest)["plan"]["approval"]["status"], "pending")
        self.assertEqual(self.web.calls, [])

    def test_revoking_link_permission_before_claim_keeps_search_pending(self):
        policy = "/integrations/chat-search/policy"
        grant = {"enabled": True, "expanded_discovery": True, "follow_links": True}
        self.call("POST", policy, grant, role="ADMIN")
        state = self.api.app.state.integrations.state
        claim = state.claim

        def revoke_then_claim(project, *args, **kwargs):
            state.set_automatic_chat_search(project, True, "admin", expanded=True, follow_links=False)
            return claim(project, *args, **kwargs)

        with patch.object(state, "claim", side_effect=revoke_then_claim):
            record = self.call("GET", self.send(self.question))
        self.assertEqual(record["plan"]["approval"]["status"], "pending")
        self.assertIn(LINKED_SOURCE_SCOPE, record["plan"]["approval"]["destinations"])
        self.assertEqual(self.web.calls, [])
        features = self.call("GET", "/integrations")["features"]
        self.assertEqual([features[key] for key in ("automatic_chat_search", "expanded_discovery", "follow_links")],
                         [True, True, False])

    def test_concurrent_fresh_chats_share_a_profile_and_get_distinct_approvals(self):
        other = self.call("POST", "/conversations", {"title": "Another check"}, status=201)
        chats = [self.chat, "/conversations/" + other["id"]]
        with ThreadPoolExecutor(max_workers=2) as pool:
            runs = list(pool.map(lambda chat: self.call("POST", chat + "/messages", {"prompt": self.named_source},
                                                        status=202), chats))
        overview = self.call("GET", "/integrations")
        self.assertEqual([row["id"] for row in overview["integrations"]], ["chat-web"])
        self.assertTrue(all(row["status"] == "pending" for row in overview["approvals"]))
        self.assertEqual({row["id"] for row in overview["approvals"]}, {run["id"] for run in runs})
        self.assertEqual(self.web.calls, [])

    def test_installing_restricted_web_profile_invalidates_default(self):
        run = self.send(self.named_source)
        self.profile(enabled=False)
        self.assertEqual(self.finished(run)["error"]["code"], "research_invalidated")
        self.assertEqual(self.finished(self.send(self.question))["error"]["code"], "research_unavailable")
        self.assertEqual(self.web.calls, [])

    def test_removing_default_web_profile_keeps_it_off(self):
        run = self.send(self.named_source)
        response = self.api.request("DELETE", self.project + "/integrations/chat-web", json={"confirm": "chat-web"},
                                    headers={"Authorization": "Bearer " + self.roles["ADMIN"]})
        self.assertEqual(response.status_code, 204)
        self.assertEqual(self.finished(run)["error"]["code"], "research_invalidated")
        self.assertEqual(self.finished(self.send(self.question))["error"]["code"], "research_unavailable")
        self.assertEqual(self.web.calls, [])

    def test_annotated_questions_stay_in_chat(self):
        self.profile()
        pairs = [{"quote": "Private text at https://internal.invalid/.", "comment": "Explain the link."}]
        result = self.finished(self.send(self.question, replies=pairs))
        self.assertEqual(result["status"], "completed")
        self.assertEqual(self.approvals(), [])
        self.assertEqual(self.web.calls, [])
        self.assertEqual(self.call("GET", self.chat)["messages"][-2]["replies"], pairs)

    def test_administrator_denial_does_not_fetch_or_publish_a_source(self):
        self.profile()
        run = self.send(self.question)
        decision = self.pending()
        denied = self.call("POST", decision, {"approve": False}, role="ADMIN")
        self.assertEqual(denied["status"], "denied")
        result = self.finished(run)
        self.assertEqual(result["error"]["code"], "research_denied")
        self.assertEqual(self.activity(run), [])
        self.assertEqual(self.web.calls, [])
        self.assertNotIn("exactly 17 birds", str(self.call("GET", self.chat)["messages"]))

    def test_cancelling_pending_chat_invalidates_external_approval(self):
        self.profile()
        run = self.send(self.question)
        decision = self.pending()
        self.assertEqual(self.activity(run), [])
        stopped = self.call("POST", run + "/cancel")
        self.assertEqual(stopped["status"], "cancelled")
        self.call("POST", decision, {"approve": True}, role="ADMIN", status=409)
        self.assertEqual(self.web.calls, [])

    def test_cancelling_after_approval_preserves_receipt_without_reviving_chat(self):
        self.profile()
        run = self.send(self.question)
        decision = self.pending()
        started, release = Event(), Event()
        request = self.web.request

        async def wait_for_cancel(*args, **kwargs):
            started.set()
            if not await asyncio.to_thread(release.wait, 5):
                raise TimeoutError("The fixture request did not receive the cancellation signal")
            return await request(*args, **kwargs)

        with patch.object(self.web, "request", wait_for_cancel), ThreadPoolExecutor(max_workers=1) as pool:
            result = pool.submit(self.call, "POST", decision, {"approve": True}, role="ADMIN")
            try:
                self.assertTrue(started.wait(5))
                self.assertEqual(self.activity(run), [{"stage": "search", "host": "en.wikipedia.org"}])
                self.assertEqual(self.call("POST", run + "/cancel")["status"], "cancelled")
            finally:
                release.set()
            receipt = result.result(timeout=5)
        self.assertEqual(receipt["status"], "completed")
        self.assertTrue(receipt["result"]["note_id"])
        self.assertEqual(self.finished(run)["status"], "cancelled")
        self.assertEqual(self.activity(run), [{"stage": "search", "host": "en.wikipedia.org"}])
        self.assertEqual([msg["role"] for msg in self.call("GET", self.chat)["messages"]], ["user"])

    def test_checking_named_source_fetches_only_the_approved_url(self):
        url = "https://en.wikipedia.org/wiki/Bird_census"
        self.profile(config={**WEB, "search_provider": "brave"})
        run = self.send("בדוק כמה ציפורים נספרו לפי המקור " + url)
        approvals = self.wait_for(self.approvals, bool)
        self.assertEqual(len(approvals), 1)
        item = approvals[0]
        self.assertEqual(item["arguments"]["sources"], [url])
        self.assertEqual(item["destinations"], [url])
        self.assertEqual(self.web.calls, [])
        decision = "/integrations/approvals/" + item["id"] + "/decision"
        self.call("POST", decision, {"approve": True}, role="ADMIN")
        result = self.finished(run)
        self.assertEqual(result["status"], "completed", result)
        self.assertIn("קטעים מהמקורות", result["result"]["answer"])
        self.assertIn("**מקורות**", result["result"]["answer"])
        self.assertIn("exactly 17 birds", result["result"]["answer"])
        self.assertEqual([call[1] for call in self.web.calls], [url])
        self.assertEqual(self.activity(run), [{"stage": "fetch", "host": "en.wikipedia.org"},
                                              {"stage": "synthesize"}])

    def test_attempted_hosts_and_successful_sources_are_distinct(self):
        self.profile()
        first = "https://example.com/missing?page=3"
        second = "https://en.wikipedia.org/wiki/Bird_census"
        run = self.send(f"Compare {first} and {second}")
        review = self.approvals()[0]
        original = self.web.request

        async def unavailable(method, url, **kwargs):
            if url == first:
                return HTTPResponse(503, {}, b"", url)
            return await original(method, url, **kwargs)

        with patch.object(self.web, "request", unavailable):
            self.call("POST", "/integrations/approvals/" + review["id"] + "/decision", {"approve": True}, role="ADMIN")
        self.assertEqual(self.activity(run), [{"stage": "fetch", "host": "example.com"},
                                              {"stage": "fetch", "host": "en.wikipedia.org"}, {"stage": "synthesize"}])
        self.assertEqual([item["url"] for item in self.finished(run)["result"]["sources"]], [second])

    def test_restart_invalidates_pending_search_without_resending_it(self):
        self.profile()
        run = self.send(self.question)
        decision = self.pending()
        self.server.close()
        self.start_server()
        record = self.finished(run)
        self.assertEqual(record["error"]["code"], "research_invalidated")
        self.call("POST", decision, {"approve": True}, role="ADMIN", status=409)
        self.assertEqual(self.approvals()[0]["status"], "invalidated")
        self.assertEqual(self.web.calls, [])

    def test_expired_review_releases_chat_for_another_message(self):
        self.profile()
        run = self.send(self.question)
        decision = self.pending()
        with patch("memory.conversation_research.now", return_value="9999-01-01T00:00:00+00:00"):
            expired = self.call("GET", run)
        self.assertEqual(expired["error"]["code"], "research_expired")
        self.call("POST", decision, {"approve": True}, role="ADMIN", status=409)
        self.assertEqual(self.finished(self.send("Explain bird migration."))["status"], "completed")
        self.assertEqual(self.web.calls, [])

    def test_ordinary_chat_stays_local_with_search_enabled(self):
        self.profile()
        self.assertEqual(self.finished(self.send("Explain why birds have feathers."))["status"], "completed")
        self.assertEqual(self.approvals(), [])
        self.assertEqual(self.web.calls, [])

    def test_disabled_profile_never_uses_another_projects_enabled_search(self):
        other = self.call("POST", "/projects", {"id": "other", "title": "Other"}, project="/api", status=201)
        foreign_project = "/api/projects/" + other["id"]
        self.profile(project=foreign_project)
        self.profile(enabled=False)
        result = self.finished(self.send(self.question))
        self.assertEqual(result["error"]["code"], "research_unavailable")
        self.assertEqual(self.approvals(), [])
        self.assertEqual(self.call("GET", "/integrations", project=foreign_project)["approvals"], [])
        self.assertEqual(self.web.calls, [])

    def test_last_match_and_followup_reuse_only_the_immediately_preceding_public_search(self):
        self.profile()
        self.finished(self.send("שמי אלון."))
        question = "כמה גולים ברצלונה קיבלה במשחק האחרון?"
        run = self.send(question)
        decision = "/integrations/approvals/" + run.rsplit("/", 1)[1] + "/decision"
        receipt = self.call("POST", decision, {"approve": True}, role="ADMIN")
        self.assertEqual(receipt["arguments"]["query"], question)
        answer = self.finished(run)["result"]["answer"]
        self.assertIn("לא הצלחתי לאמת", answer)
        self.assertIn("המקורות נבדקו", answer)
        followup = "ומול מי?"
        run = self.send(followup)
        receipt = self.call("GET", run)["plan"]["approval"]
        self.assertEqual(receipt["arguments"], {"query": f"{question} {followup}", "limit": 3, "sources": [], "adaptive": True})
        self.assertEqual(self.call("GET", self.chat)["messages"][-1]["content"], followup)
        self.call("POST", "/integrations/approvals/" + receipt["id"] + "/decision", {"approve": False}, role="ADMIN")
        # The declined request breaks public context continuity.
        self.assertNotEqual(self.finished(self.send(followup)).get("strategy"), "research")
        self.assertNotIn("אלון", repr(self.web.calls))


    def test_changed_public_condition_is_pinned_to_this_conversation_and_reviewed(self):
        self.profile()
        question = "What are the current opening hours of Cedar Observatory on Sundays?"
        correction = "What about Saturdays instead of Sundays?"
        original = self.send(question)
        self.call("POST", "/integrations/approvals/" + original.rsplit("/", 1)[1] + "/decision",
                  {"approve": True}, role="ADMIN")
        self.assertEqual(self.finished(original)["status"], "completed")
        count = len(self.web.calls)

        # A different project starts with the same operator and an enabled web
        # profile, but never receives the first project's query or source name.
        other = self.call("POST", "/projects", {"id": "schedule", "title": "Schedule"}, project="/api", status=201)
        other_path = "/api/projects/" + other["id"]
        self.profile(project=other_path)
        foreign_chat = self.call("POST", "/conversations", {"title": "Times"}, project=other_path, status=201)
        foreign_run = self.call("POST", "/conversations/" + foreign_chat["id"] + "/messages",
                                {"prompt": correction}, project=other_path, status=202)
        self.assertNotEqual((foreign_run.get("plan") or {}).get("strategy"), "research")
        self.assertEqual(self.call("GET", "/integrations", project=other_path)["approvals"], [])
        self.assertEqual(len(self.web.calls), count)

        # Enable standing project approval. Replacing one condition still
        # requires the operator to review the new query.
        self.call("POST", "/integrations/chat-search/policy", {"enabled": True, "expanded_discovery": True},
                  role="ADMIN")
        updated = self.call("GET", self.send(correction))
        self.assertTrue(updated["plan"]["individual_query_review"])
        review = updated["plan"]["approval"]
        self.assertEqual(review["status"], "pending")
        self.assertEqual(review["arguments"]["query"], question.replace("Sundays", "Saturdays"))
        self.assertEqual(len(self.web.calls), count)

    def test_approved_schedule_is_cited_when_search_cannot_answer(self):
        question = "כמה גולים ברצלונה קיבלה במשחק האחרון?"
        self.call("POST", "/integrations/chat-search/policy", {"enabled": True}, role="ADMIN")
        url = sports.selection(question).url
        for search_status, page_status in ((202, None), (200, None), (200, 403), (200, 200)):
            calls = []

            async def request(method, target, *, headers, allowed_hosts, **opts):
                self.assertEqual(method, "GET")
                self.assertNotIn("Authorization", headers)
                calls.append(target)
                if len(calls) == 1:
                    body = (b'<a class="result__a" href="https://football.example.com/">Match preview</a>'
                            if page_status else b"<p>No results</p>")
                    return HTTPResponse(search_status, {"content-type": "text/html"}, body, target)
                if target == "https://football.example.com/":
                    return HTTPResponse(page_status, {"content-type": "text/html"}, b"<p>Preview only</p>", target)
                self.assertEqual((tuple(allowed_hosts), target), ((sports.HOST,), url))
                self.assertLessEqual(opts["max_bytes"], 524_288)
                payload = json.dumps(schedule(datetime.now(timezone.utc))).encode()
                return HTTPResponse(200, {"content-type": "application/json"}, payload, target)

            with patch.object(self.web, "request", request):
                run = self.send(question)
                result = self.finished(run)
            self.assertEqual(result["status"], "completed", result.get("error"))
            answer = result["result"]["answer"]
            self.assertIn("כבשה 3 שערים וספגה שני שערים", answer)
            self.assertIn("מול ריאל מדריד", answer)
            self.assertIn("[S1]", answer)
            self.assertIn(url, answer)
            self.assertIn({"reason": "independent_source_missing"}, result["result"]["research"]["assessment"]["gaps"])
            self.assertEqual(len(calls), 3 if page_status else 2)
            self.assertIn({"stage": "fetch", "host": sports.HOST}, self.activity(run))

    def test_unverified_schedule_keeps_the_pages_that_were_read(self):
        question = "כמה גולים ברצלונה קיבלה במשחק האחרון?"
        self.call("POST", "/integrations/chat-search/policy", {"enabled": True}, role="ADMIN")
        page = "https://football.example.com/preview"
        calls = []

        async def request(method, target, **options):
            calls.append(target)
            if len(calls) == 1:
                body = f'<a class="result__a" href="{page}">Match preview</a>'.encode()
            elif target == page:
                body = b"<p>The final score has yet to be confirmed.</p>"
            else:
                return HTTPResponse(503, {}, b"", target)
            return HTTPResponse(200, {"content-type": "text/html"}, body, target)

        with patch.object(self.web, "request", request):
            result = self.finished(self.send(question))
        self.assertEqual(calls[1:], [page, sports.selection(question).url])
        self.assertEqual(result["status"], "completed")
        answer = result["result"]["answer"]
        self.assertIn("לא הצלחתי לאמת", answer)
        self.assertIn(page, answer)
        self.assertNotIn(sports.HOST, answer)

    def test_custom_discovery_profile_gets_no_new_destination(self):
        question = "כמה גולים ברצלונה קיבלה במשחק האחרון?"
        self.profile(config={"search_provider": "duckduckgo", "allowed_hosts": [], "discover_sources": True})
        run = self.send(question)
        pending = self.call("GET", "/integrations")["approvals"][0]
        self.assertNotIn(sports.HOST, str(pending["destinations"]))
        with patch.object(self.web, "request", return_value=HTTPResponse(202, {"content-type": "text/html"}, b"", "")) as send:
            self.call("POST", "/integrations/approvals/" + pending["id"] + "/decision", {"approve": True}, role="ADMIN")
        self.assertEqual(self.finished(run)["status"], "failed")
        self.assertEqual(send.call_count, 1)


class ResearchSourceBudgetTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_bounded_local_integer_decisions_change_the_budget(self):
        gateway = SimpleNamespace(settings=SimpleNamespace(routes={}, provider="local"), generate=AsyncMock())
        capacity = JobCapacity(SimpleNamespace(max_active=1, max_queued=0))
        limits = ResearchLimits(pages=5)
        question = "What is the latest bird count?"
        for output, expected in (({"sources": 5}, 5), ({"sources": 2}, 2), ({"sources": False}, 3),
                                 ({"sources": 6}, 3), ({"sources": 1}, 3), ({"sources": 4, "url": "x"}, 3)):
            with self.subTest(output=output):
                gateway.generate.return_value = SimpleNamespace(text=json.dumps(output), simulated=False)
                self.assertEqual(await research_source_limit(question, gateway, capacity, limits), expected)
                self.assertFalse(gateway.generate.call_args.kwargs["allow_external"])
                capacity.require_space()

    async def test_operator_limit_applies_with_planning_disabled(self):
        gateway = SimpleNamespace(settings=SimpleNamespace(routes={}, provider="local"), generate=AsyncMock())
        capacity = JobCapacity(SimpleNamespace(max_active=1, max_queued=0))
        limits = ResearchLimits(pages=1, model_calls=0)
        question = "Compare current ferry prices and departure times in Northport and Southport for this weekend."
        self.assertEqual(await research_source_limit(question, gateway, capacity, limits), 1)
        gateway.generate.assert_not_awaited()


class GroundedAnswerTests(unittest.IsolatedAsyncioTestCase):
    async def test_which_question_requires_the_requested_kind_of_answer(self):
        gateway = SimpleNamespace(generate=AsyncMock())
        for returned, expected in (("person", False), ("building", True), (None, False)):
            answer = "City Hall won." if expected else "The architect was Maya."
            claim = {"text": answer, "quote": answer}
            verdict = {"supported": True, "requested_kind": "building", "answered_kind": returned}
            gateway.generate.return_value = SimpleNamespace(text=json.dumps(verdict), simulated=False)
            self.assertEqual(await _supports_answer(gateway, "Which building won?", [claim], None), expected)

    async def test_wrapped_source_restores_verbatim_quote_only_for_matching_words(self):
        gateway = SimpleNamespace(settings=SimpleNamespace(routes={}, provider="local"), generate=AsyncMock())
        source = {"id": "S1", "excerpt": "Published figures show\nseventeen arrivals.", "retrieved_at": "2026-12-01"}
        for quote, accepted in (("figures show seventeen arrivals", True), ("figures show eleven arrivals", False)):
            row = {"text": "Seventeen arrivals.", "source": "S1", "quote": quote}
            gateway.generate.return_value = SimpleNamespace(text=json.dumps({"claims": [row]}), simulated=False)
            result = await _model_claims(gateway, "How many arrivals?", [source])
            self.assertEqual(bool(result), accepted)
            if result:
                self.assertEqual(result[0]["quote"], "figures show\nseventeen arrivals")

    async def test_changed_score_requires_evidence_for_the_reported_number(self):
        quote = "Barcelona conceded 2 goals in their last match on December 1."
        gateway = SimpleNamespace(settings=SimpleNamespace(routes={}, provider="local"), generate=AsyncMock())
        source = {"id": "S1", "excerpt": quote, "retrieved_at": "2026-12-01T11:00:00+00:00"}
        for answer, expected in (("Barcelona conceded 2 goals.", True), ("Barcelona conceded 9 goals.", False)):
            row = {"text": answer, "source": "S1", "quote": quote}
            gateway.generate.return_value = SimpleNamespace(text=json.dumps({"claims": [row]}), simulated=False)
            result = await _model_claims(gateway, "How many goals did Barcelona concede?", [source])
            self.assertEqual(bool(result), expected)
            payload = json.loads(gateway.generate.call_args.kwargs["prompt"])
            self.assertIn("as_of_utc", payload)
            self.assertEqual(payload["evidence"][0]["retrieved_at"], source["retrieved_at"])
