"""Run linked-source research through chat, real approval storage and an in-memory HTTPS fixture."""

import hashlib
from html import escape
import json
import secrets
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
from unittest import TestCase
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient

from backend.app import create_app
from integrations.net import HTTPResponse
from integrations.research_plan import refinement
from integrations.wiki_articles import WIKIMEDIA_HEADERS


QUESTION = "Search online for the harvest count in the Ambergrove census"
INDEX = "https://archive.example.com/collections"
GUIDE = "https://archive.example.com/census-guide"
PAPER = "https://journal.example.org/harvest-record"
ANNEX = "https://journal.example.org/annex"
SECONDARY = "https://mwmbl.org/api/v1/search/?s=Ambergrove+census"
TOPIC = "Ambergrove harvest census"
ANSWER = "The Ambergrove census recorded a harvest count of 137 crates."


def link(url, label):
    return f'<a href="{escape(url, quote=True)}">{escape(label)}</a>'


class Archive:
    def __init__(self):
        self.requests = []
        self.seed = INDEX
        self.pages = {
            INDEX: f'<p>See our index.</p>{link("/census-guide", TOPIC)}',
            GUIDE: '<p>Consult the original publication.</p>'
                   + link(INDEX + "#top", TOPIC)
                   + link(PAPER, TOPIC + " publication"),
            PAPER: f'<title>Census findings</title><p>{ANSWER}</p>{link(ANNEX, TOPIC + " annex")}',
        }

    @property
    def page_requests(self):
        return [url for url in self.requests if urlsplit(url).hostname != "html.duckduckgo.com" and url != SECONDARY]

    async def request(self, method, url, *, allowed_hosts, headers, body, **limits):
        self.requests.append(url)
        host = urlsplit(url).hostname
        if tuple(allowed_hosts) != (host,) or method != "GET" or body is not None or set(headers) != {"Accept"}:
            raise AssertionError("Expected an exact-host credential-free GET")
        if host == "html.duckduckgo.com":
            if parse_qs(urlsplit(url).query).get("q") not in ([QUESTION], [refinement(QUESTION, adaptive=True)]):
                raise AssertionError("Unexpected public search query")
            html = f'<a class="result__a" href="{self.seed}">Archive index</a>'
            status = 200
        elif url == SECONDARY:
            return HTTPResponse(200, {"content-type": "application/json"}, b"[]", url)
        elif url in self.pages:
            html = self.pages[url]
            status = 200
        else:
            html, status = "", 404
        return HTTPResponse(status, {"content-type": "text/html"}, html.encode(), url)


class ResearchTraversalTests(TestCase):
    def setUp(self):
        self.transport = Archive()
        token = secrets.token_urlsafe(32)
        settings = {"DATA_DIR": self.enterContext(TemporaryDirectory()), "MODEL_PROVIDER": "mock",
                    "ADMIN_TOKEN": token, "OPERATOR_TOKEN": secrets.token_urlsafe(32),
                    "VIEWER_TOKEN": secrets.token_urlsafe(32)}
        self.app = create_app(settings, integration_transport=self.transport)
        self.api = self.enterContext(TestClient(self.app, headers={"Authorization": "Bearer " + token}))
        conversation = self.call("POST", "/conversations", {"title": "Archive research"}, status=201)
        self.chat = "/conversations/" + conversation["id"]

    def call(self, method, route, body=None, *, status=200):
        response = self.api.request(method, "/api/projects/default" + route, json=body)
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def send(self, query):
        run = self.call("POST", self.chat + "/messages", {"prompt": query}, status=202)
        return self.chat + "/runs/" + run["id"]

    def approve(self, query=QUESTION):
        route = self.send(query)
        review = self.call("GET", route)["plan"]["approval"]
        self.assertEqual(review["status"], "pending")
        self.assertEqual(self.transport.requests, [])
        receipt = self.call("POST", "/integrations/approvals/" + review["id"] + "/decision", {"approve": True})
        self.assertEqual(receipt["status"], "completed", receipt.get("error"))
        return receipt["result"], self.call("GET", route)["result"]

    def test_two_hops_cite_original_with_parent_and_body_hash(self):
        self.transport.pages[INDEX] += (
            link("https://127.0.0.1/private", TOPIC) + link("http://public.example.com/insecure", TOPIC)
            + link("https://person@public.example.com/private", TOPIC)
            + '<div hidden>' + link("https://metrics.example.com/hidden", TOPIC) + "</div>"
        )
        report, chat = self.approve()
        self.assertEqual(self.transport.page_requests, [INDEX, GUIDE, PAPER])
        sources = {row["url"]: row for row in report["sources"]}
        self.assertEqual((sources[PAPER]["discovered_from"], sources[PAPER]["depth"]), (GUIDE, 2))
        self.assertEqual((sources[GUIDE]["discovered_from"], sources[GUIDE]["depth"]), (INDEX, 1))
        self.assertEqual(sources[PAPER]["sha256"], hashlib.sha256(self.transport.pages[PAPER].encode()).hexdigest())
        self.assertIn(ANSWER, sources[PAPER]["excerpt"])
        self.assertIn(ANSWER, chat["answer"])
        self.assertIn(f"[{sources[PAPER]['id']}]", chat["answer"])
        self.assertIn(PAPER, chat["answer"])
        self.assertNotIn(ANNEX, chat["answer"])
        latest = self.call("GET", self.chat)["runs"][-1]
        self.assertIn(PAPER, [source["url"] for source in latest["web_sources"]])

    def test_failed_followups_count_toward_global_page_budget(self):
        targets = [f"https://archive.example.com/harvest-{n}" for n in range(20)]
        self.transport.pages[INDEX] = "<p>Catalog references only.</p>" + "".join(
            link(target, TOPIC + " bulletin") for target in targets
        )
        report, chat = self.approve()
        attempts = self.transport.page_requests[1:]
        self.assertEqual(len(attempts), 4)
        self.assertEqual(len(set(attempts)), 4)
        self.assertTrue(set(attempts).issubset(targets))
        self.assertEqual(report["unavailable"], 4)
        self.assertEqual([row["url"] for row in report["sources"]], [INDEX])
        self.assertIn("could not verify", chat["answer"])
        self.assertNotIn(ANSWER, chat["answer"])

    def test_high_relevance_link_after_directory_entries_is_included(self):
        directory = "".join(link(f"/archive-{n}", f"Archive {n}") for n in range(12))
        self.transport.pages[INDEX] = "<p>Publication directory.</p>" + directory + link(PAPER, TOPIC + " count")
        report, chat = self.approve()
        self.assertIn(PAPER, self.transport.page_requests[1:])
        self.assertLessEqual(len(self.transport.page_requests[1:]), 4)
        self.assertIn(PAPER, {row["url"] for row in report["sources"]})
        self.assertIn(ANSWER, chat["answer"])

    def test_existing_expanded_standing_consent_keeps_links_unvisited(self):
        self.call("POST", "/integrations/chat-search/policy", {"enabled": True, "expanded_discovery": True})
        route = self.send(QUESTION)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            run = self.call("GET", route)
            if run["status"] in {"completed", "failed"}:
                break
            time.sleep(.02)
        self.assertEqual(run["status"], "completed", run)
        self.assertEqual(self.transport.page_requests, [INDEX])
        self.assertEqual([row["url"] for row in run["result"]["sources"]], [INDEX])

    def test_supplied_source_approval_reads_exact_url(self):
        report, _ = self.approve("Check " + INDEX)
        self.assertEqual(self.transport.requests, [INDEX])
        self.assertEqual([row["url"] for row in report["sources"]], [INDEX])

    def model_for(self, passage, *, misleading=None, malformed=None):
        verdicts = []

        async def generate(**args):
            if args["prompt"] == QUESTION:
                self.assertFalse(args["allow_external"])
                self.assertIn("sources", args["system"])
                return SimpleNamespace(text='{"sources":3}', simulated=False)
            prompt = json.loads(args["prompt"])
            if "claims" in prompt:
                self.assertEqual(prompt["question"], QUESTION)
                self.assertFalse(args["allow_external"])
                claims = prompt["claims"]
                verdicts.append([row["text"] for row in claims])
                supported = bool(claims) and all(row["text"] == passage and row["quote"] == passage for row in claims)
                reply = malformed if malformed is not None else {"supported": supported}
                if supported and malformed is None and "peer_0" in args["system"]:
                    peer_text = "Ambergrove harvest census returns list 137 crates of fruit."
                    for i, claim in enumerate(claims):
                        reply[f"peer_{i}"] = next((item["candidate"] for item in claim["other_publisher_passages"]
                                                    if item["quote"] == peer_text), -1)
            else:
                result = []
                candidates = [(passage, passage)]
                if misleading:
                    candidates.append(misleading)
                for claim, quote in candidates:
                    source = next((row for row in prompt["evidence"] if quote in row["excerpt"]), None)
                    if source:
                        result = [{"text": claim, "source": source["id"], "quote": quote}]
                        break
                reply = {"claims": result}
            return SimpleNamespace(text=json.dumps(reply), simulated=False)

        self.app.state.integrations.gateway = SimpleNamespace(
            settings=SimpleNamespace(routes={}, provider="local"), generate=generate,
        )
        return verdicts

    def test_unrelated_verbatim_number_cannot_stop_the_search(self):
        claim = "The harvest count was 52 crates."
        unrelated = "Volunteers surveyed 52 orchards in the Ambergrove census."
        self.transport.pages[INDEX] = f"<p>{unrelated}</p>" + link(PAPER, TOPIC + " publication")
        self.transport.pages[PAPER] = f"<p>{ANSWER}</p>"
        verdicts = self.model_for(ANSWER, misleading=(claim, unrelated))
        report, chat = self.approve()
        self.assertEqual(self.transport.page_requests, [INDEX, PAPER])
        self.assertEqual(verdicts, [[claim], [ANSWER]])
        self.assertEqual(report["method"], "local_model")
        self.assertIn(ANSWER, chat["answer"])
        self.assertNotIn(claim, chat["answer"])

    def test_malformed_support_verdict_keeps_excerpts_and_marks_answer_unverified(self):
        self.transport.pages[INDEX] = f"<p>{ANSWER}</p>"
        for verdict in ({"supported": "true"}, {"supported": 1}, {"supported": True, "extra": "ignore"}):
            with self.subTest(verdict=verdict):
                self.transport.requests.clear()
                calls = self.model_for(ANSWER, malformed=verdict)
                report, chat = self.approve()
                self.assertEqual(calls, [[ANSWER]])
                self.assertEqual(report["method"], "extractive")
                self.assertIn("could not verify", chat["answer"])
                self.assertIn(ANSWER, chat["answer"])
                self.assertIn(INDEX, chat["answer"])

    def test_anchored_model_answer_stops_before_a_deeper_link(self):
        self.transport.pages[INDEX] = "<p>Ambergrove harvest census returns list 137 crates of fruit.</p>" + link(
            "https://records.independent.org/census-guide", TOPIC)
        guide = "https://records.independent.org/census-guide"
        self.transport.pages[guide] = f"<p>{ANSWER}</p>" + link(PAPER, TOPIC + " annex")
        self.model_for(ANSWER)
        report, chat = self.approve()
        self.assertEqual(self.transport.page_requests, [INDEX, guide])
        self.assertEqual(report["method"], "local_model")
        self.assertIn(ANSWER, chat["answer"])
        self.assertNotIn(PAPER, chat["answer"])

    def test_single_citation_can_select_a_linked_publication_using_different_words(self):
        # The index matches the question word for word. Only the original publication answers it.
        passage = "Surveyors recorded 137 crates."
        self.transport.pages[INDEX] = f"<p>{QUESTION}</p>" + link(PAPER, TOPIC + " publication")
        self.transport.pages[PAPER] = f"<p>{passage}</p>"
        self.model_for(passage)
        profile = {"search_provider": "duckduckgo", "discover_sources": True, "allowed_hosts": []}
        self.call("POST", "/integrations", {"id": "archive", "kind": "web", "config": profile}, status=201)
        self.call("POST", "/integrations/archive/state", {"enabled": True})
        review = self.call("POST", "/integrations/research",
                           {"integration": "archive", "query": QUESTION, "limit": 1}, status=202)
        receipt = self.call("POST", "/integrations/approvals/" + review["id"] + "/decision", {"approve": True})
        self.assertEqual(receipt["status"], "completed", receipt.get("error"))
        self.assertEqual(self.transport.page_requests, [INDEX, PAPER])
        report = receipt["result"]
        self.assertEqual(report["method"], "local_model")
        self.assertEqual([(row["id"], row["url"]) for row in report["sources"]], [("S1", PAPER)])
        self.assertIn(passage + " [S1]", report["report"])

    def test_large_valid_sources_keep_complete_provenance_in_chat_and_report(self):
        seed = "https://archive.example.com/" + "a" * 1900
        papers = ["https://journal.example.org/harvest-" + str(n) + "b" * 1850 for n in range(3)]
        self.transport.seed = seed
        self.transport.pages[seed] = "<p>Directory</p>" + "".join(link(url, TOPIC + " count") for url in papers)
        for url in papers:
            self.transport.pages[url] = ("<title>" + "א" * 215 + "</title><p>" + "נתון חשוב " * 115
                                         + "Ambergrove harvest census count search online</p>")
        report, chat = self.approve()
        self.assertEqual({row["url"] for row in report["sources"]}, {seed, *papers})
        self.assertTrue(all(row["discovered_from"] == seed for row in report["sources"] if row["url"] in papers))
        self.assertEqual({row["url"] for row in chat["sources"]}, {seed, *papers})

    def wikipedia_fixture(self, *, full_text_available):
        titles = {"Citrus trees": 14, "Ambergrove census": 27}
        related = "Ambergrove census"
        page = "https://en.wikipedia.org/wiki/Ambergrove_census"
        stages = []
        references = [f"https://journal.example.org/harvest-{n}" for n in range(2)] + [PAPER, ANNEX]

        async def read(method, url, *, allowed_hosts, headers, body, max_bytes, **options):
            self.transport.requests.append(url)
            parts = urlsplit(url)
            query = parse_qs(parts.query)
            self.assertEqual((method, tuple(allowed_hosts), body), ("GET", (parts.hostname,), None))
            if parts.hostname == "en.wikipedia.org":
                self.assertEqual(headers, WIKIMEDIA_HEADERS)
            else:
                self.assertEqual(set(headers), {"Accept"})
            if parts.hostname == "html.duckduckgo.com":
                self.assertEqual(query["q"], [QUESTION])
                stages.append("duckduckgo")
                return HTTPResponse(202, {"content-type": "text/html"}, b"", url)
            if url == SECONDARY:
                stages.append("secondary search")
                return HTTPResponse(200, {"content-type": "application/json"}, b"[]", url)
            if url in references:
                stages.append(url)
                if full_text_available and url == references[0]:
                    corroboration = b"<p>Ambergrove harvest census returns list 137 crates of fruit.</p>"
                    return HTTPResponse(200, {"content-type": "text/html"}, corroboration, url)
                if url == PAPER:
                    return HTTPResponse(200, {"content-type": "text/html"}, f"<p>{ANSWER}</p>".encode(), url)
                return HTTPResponse(404, {}, b"", url)
            self.assertEqual((parts.hostname, parts.path), ("en.wikipedia.org", "/w/api.php"))
            if query.get("list") == ["search"]:
                stages.append("wiki search")
                payload = {"search": [{"title": title, "snippet": "Unverified preview"} for title in titles]}
            else:
                title, = query["titles"]
                record = {"title": title, "pageid": titles[title], "ns": 0}
                if query.get("exintro") == ["1"]:
                    stages.append("intro " + title)
                    self.assertIn("extlinks", query["prop"][0].split("|"))
                    record["extract"] = "Published surveys are listed below."
                    record["extlinks"] = [{"url": item} for item in references] if title == related else []
                else:
                    stages.append("full " + title)
                    self.assertEqual(title, related)
                    self.assertEqual(query["prop"], ["extracts"])
                    self.assertNotIn("exchars", query)
                    self.assertLessEqual(max_bytes, 192_000)
                    if not full_text_available:
                        return HTTPResponse(503, {}, b"", url)
                    record["extract"] = "Historical records. " * 700 + ANSWER
                payload = {"pages": [record]}
            return HTTPResponse(200, {"content-type": "application/json"}, json.dumps({"query": payload}).encode(), url)

        self.transport.request = read
        return page, stages, references

    def test_verified_wikipedia_full_text_precedes_external_references(self):
        page, stages, references = self.wikipedia_fixture(full_text_available=True)
        verdicts = self.model_for(ANSWER)
        report, chat = self.approve()
        self.assertEqual(stages, ["duckduckgo", "secondary search", "wiki search", "intro Ambergrove census",
                                  "intro Citrus trees", "full Ambergrove census", references[0]])
        self.assertEqual(verdicts, [[ANSWER], [ANSWER]])
        self.assertEqual(report["method"], "local_model")
        cited = next(row for row in report["sources"] if row["url"] == page)
        self.assertIn(ANSWER, cited["excerpt"])
        self.assertIn(f"{ANSWER} [{cited['id']}]", chat["answer"])
        self.assertNotIn(PAPER, chat["answer"])

    def test_failed_wikipedia_full_text_leaves_three_attempts_for_references(self):
        page, stages, references = self.wikipedia_fixture(full_text_available=False)
        self.model_for(ANSWER)
        report, chat = self.approve()
        self.assertEqual(stages, ["duckduckgo", "secondary search", "wiki search", "intro Ambergrove census",
                                  "intro Citrus trees", "full Ambergrove census", *references[:3]])
        self.assertEqual(report["unavailable"], 3)
        cited = next(row for row in report["sources"] if row["url"] == PAPER)
        self.assertEqual((cited["discovered_from"], cited["depth"]), (page, 1))
        self.assertEqual(report["method"], "local_model")
        self.assertIn(f"{ANSWER} [{cited['id']}]", chat["answer"])
