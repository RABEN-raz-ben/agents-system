"""Research discovery extracts candidates from the single approved page read."""

import hashlib
import json
import unittest
from urllib.parse import parse_qs, quote, urlsplit

from integrations.net import public_resource_host
from integrations.research import extract_excerpt
from integrations.research_links import publisher_url
from integrations.research_plan import ResearchLimits, ResearchTrace
from integrations.public_sources import WebProvider
from integrations.research_relevance import discovery_match, explanatory_excerpt
from integrations.research_traversal import discovery_terms
from integrations.sdk import IntegrationError, validate_value
from integrations import secondary_discovery, wiki_articles
from tests.test_integration_providers import _ProviderTransport


class ResearchLinkTests(unittest.IsolatedAsyncioTestCase):
    url = "https://archive.example/guide/start"

    def provider(self, *, discover=False):
        return WebProvider({"search_provider": "duckduckgo", "allowed_hosts": ["archive.example"],
                            "discover_sources": discover})

    async def read(self, page, *, discover=False, media="text/html"):
        transport = _ProviderTransport((200, media, page.encode()))
        result = await self.provider(discover=discover).read_research_source(
            self.url, transport=transport, include_links=True,
        )
        self.assertEqual([(call[0], call[1]) for call in transport.calls], [("GET", self.url)])
        return result["links"]

    async def test_replacement_budget_requires_observed_failures_and_explicit_recovery_mode(self):
        self.assertEqual(ResearchLimits.from_env({}).recovery_reads, 4)
        self.assertEqual(ResearchLimits.from_env({"RELAY_RESEARCH_PAGES": "3"}).recovery_reads, 0)
        self.assertEqual(ResearchLimits.from_env({"RELAY_RESEARCH_PAGES": "3",
                                                "RELAY_RESEARCH_RECOVERY_READS": "2"}).recovery_reads, 2)
        with self.assertRaises(ValueError):
            ResearchLimits.from_env({"RELAY_RESEARCH_RECOVERY_READS": "5"})
        trace = ResearchTrace(ResearchLimits(pages=1), None, None)
        trace.activity("fetch")
        trace.recovery_limit = 2
        trace.recovering = True
        with self.assertRaises(IntegrationError):
            trace.activity("fetch")
        trace.failed_publisher_reads = 1
        trace.recovering = False
        with self.assertRaises(IntegrationError):
            trace.activity("fetch")
        trace.recovering = True
        trace.activity("fetch")
        with self.assertRaises(IntegrationError):
            trace.activity("fetch")
        self.assertEqual(trace.snapshot("page_budget")["recovery_reads"], 1)

    async def test_visible_relative_citations_keep_labels_deduplicate_and_respect_scope(self):
        page = """<head><base href="https://override.example/"></head>
        <a href="../papers/מקור#abstract">דוח <strong>שנתי</strong><span hidden>unrelated</span></a>
        <a href="/papers/מקור#details">Same publication</a>
        <nav><a href="/navigation">Navigation</a></nav>
        <footer><a href="/footer">Footer</a></footer>
        <div aria-hidden="true"><a href="/invisible">Invisible</a></div>
        <a href="/image"><img src="/photo" alt="Image only"/></a>
        <a href="//journal.example/report">Journal report</a>"""
        expected = [{"url": "https://archive.example/papers/" + quote("מקור"), "title": "דוח שנתי"}]
        self.assertEqual(await self.read(page), expected)
        self.assertEqual(await self.read(page, discover=True),
                         expected + [{"url": "https://journal.example/report", "title": "Journal report"}])

    async def test_untrusted_targets_excluded_even_with_open_discovery(self):
        page = "Public article " + "".join(f'<a href="{target}">bad</a>' for target in (
            "#abstract", "./start", "/report?token=synthetic", "https://user@journal.example/r",
            "https://127.0.0.1/r", "https://server.internal/r", "http://journal.example/r",
            "https://journal.example:8443/r", "javascript:void(0)", "https://[", "/with\nnewline",
            "/article" + "a" * 2048,
        )) + '<a href="/first" href="/second">ambiguous</a>'
        self.assertEqual(await self.read(page, discover=True), [])

    async def test_capped_candidates_plain_text_and_public_fetch_contract(self):
        page = "".join(f'<a href="/{index}">{"x" * 260}</a>' for index in range(100))
        links = await self.read(page)
        self.assertEqual(len(links), 32)
        self.assertEqual(links[-1], {"url": "https://archive.example/31", "title": "x" * 200})
        self.assertEqual(await self.read(page, media="text/plain"), [])
        provider = self.provider()
        transport = _ProviderTransport((200, "text/html", page.encode()))
        source = await provider.invoke("fetch", {"url": self.url}, transport=transport)
        validate_value(provider.capabilities["fetch"].output_schema, source)
        self.assertNotIn("links", source)

    async def test_descriptive_duplicate_after_candidate_cap_replaces_breadcrumb(self):
        page = '<a href="general.html">next</a>' + "".join(
            f'<a href="/{index}">other</a>' for index in range(50)
        ) + """<a href="general.html#start">General Python FAQ</a>
               <a href="general.html">Go back to the previous page</a>"""
        links = await self.read(page)
        self.assertEqual(len(links), 32)
        self.assertEqual(links[0], {"url": "https://archive.example/guide/general.html", "title": "General Python FAQ"})
        links = await self.read('<a href="large">' + "ש" * 200 + '</a>')
        self.assertEqual(len(links[0]["title"].encode()), 200)

    async def test_long_page_selector_can_return_deep_literal_evidence_without_affecting_fetch(self):
        fact = "The observatory opens on June 14."
        page = ('<aside>Private navigation</aside><p>' + "Introductory material. " * 1400
                + '</p><h2>Opening date</h2><p>' + fact + '</p>').encode()
        transport = _ProviderTransport(*[(200, "text/html", page)] * 3)
        provider = self.provider()

        def choose(text):
            self.assertGreater(text.index(fact), 14_000)
            self.assertNotIn("Private navigation", text)
            return text[text.index("Opening date"):]

        selected = await provider.read_research_source(self.url, transport=transport, select_text=choose)
        self.assertIn(fact, selected["text"])
        self.assertTrue(selected["truncated"])
        self.assertEqual(selected["sha256"], hashlib.sha256(page).hexdigest())
        validate_value(provider.capabilities["fetch"].output_schema, selected)
        default = await provider.invoke("fetch", {"url": self.url}, transport=transport)
        self.assertNotIn(fact, default["text"])
        invalid = await provider.read_research_source(self.url, transport=transport, select_text=lambda _: "made up")
        self.assertEqual(invalid["text"], default["text"])

    async def wiki_read(self, fields, *, include_links=False, citation_question=None):
        page = {"pageid": 42, "ns": 0, "title": "Storks", "extract": "Storks migrate.", **fields}
        packet = json.dumps({"query": {"pages": [page]}}).encode()
        transport = _ProviderTransport((200, "application/json", packet))
        url = "https://en.wikipedia.org/wiki/Storks"
        source = await wiki_articles.read("en", {"title": "Storks", "url": url},
                                          self.provider().capabilities["fetch"], transport, None,
                                          include_links=include_links, citation_question=citation_question)
        self.assertEqual(len(transport.calls), 1)
        method, target, options = transport.calls[0]
        self.assertEqual((method, target.partition("?")[0], options["allowed_hosts"]),
                         ("GET", "https://en.wikipedia.org/w/api.php", ("en.wikipedia.org",)))
        self.assertEqual(options["headers"], wiki_articles.WIKIMEDIA_HEADERS)
        self.assertEqual((source["url"], source["text"], source["sha256"]),
                         (url, page["extract"], hashlib.sha256(packet).hexdigest()))
        return source, parse_qs(urlsplit(target).query)

    def test_publisher_ranking_ignores_query_scaffolding_and_matches_action_inflections(self):
        plain = "Which country won the summer event and whom did it beat?"
        self.assertEqual(discovery_terms("Search the web: " + plain), discovery_terms(plain))
        article = discovery_terms("Final report: Hilltown wins event and defeats Coastville")
        self.assertTrue({"win", "defeat"} <= article & discovery_terms(plain))
        self.assertIn("launch", discovery_terms("mission launched") & discovery_terms("mission launch"))

    def test_general_subject_precedes_unrequested_special_editions(self):
        candidates = [{"title": "2014 Spring Youth Games"}, {"title": "1996 Spring Games"}]
        ranked = wiki_articles.rank_articles(candidates, "When did Mira host the Spring Games?", "Mira Spring Games")
        self.assertEqual(ranked[0], candidates[1])
        ranked = wiki_articles.rank_articles(candidates, "When did Mira host the Spring Youth Games?", "Spring Youth Games")
        self.assertEqual(ranked[0], candidates[0])

    def test_hebrew_discovery_only_rewrites_bounded_definition_subjects(self):
        for question, expected in (
            ("אֵיךְ פּוֹעֵל DNS?", "how does DNS work"),
            ("איך עובד קוד QR?", "how does QR code work"),
            ("מהו פרוטוקול HTTP/2?", "HTTP/2 protocol"),
            ("מהי שפת התכנות C++?", "C++ programming language"),
            ("מהו פורמט JPEG?", "JPEG format"),
            ("מה זה SQLite?", "SQLite"),
            ("מה זה .NET?", ".NET"),
            ("מהו אחסון?", "storage"),
            ("מה זה פרויקט גוטנברג?", "פרויקט גוטנברג"),
        ):
            with self.subTest(question=question):
                self.assertEqual(secondary_discovery.search_query(question), expected)
        for question in ("איך עובד קוד QR ללא רשת?", "מה זה HTTP without TLS?",
                         "מהן התוצאות העדכניות של מפקד הציפורים?",
                         "מהו פרוטוקול HTTP בהשוואה לפרוטוקול HTTPS?", "What is HTTP?"):
            with self.subTest(question=question):
                self.assertEqual(secondary_discovery.search_query(question), question)

    def test_punctuation_distinguishes_programming_names_in_articles_and_sources(self):
        question = "מהי שפת התכנות C++?"
        csharp = {"title": "C# programming language", "excerpt": "C# is a programming language."}
        cplusplus = {"title": "C++", "excerpt": "C++ is a language with support for multiple paradigms."}
        self.assertFalse(discovery_match(question, csharp, allow_translation=True))
        self.assertTrue(discovery_match(question, cplusplus, allow_translation=True))
        self.assertEqual(wiki_articles.rank_articles([csharp, cplusplus], question, "C++")[0], cplusplus)

    def test_explanation_excerpt_keeps_original_text_and_its_qualifications(self):
        subject = "כיצד פועל Velorum?"
        explanation = ("Velorum works by measuring reflected pulses over a long distance.\n"
                       "However, readings are unreliable when the surface is wet.")
        command = "Open the Velorum application and select the Velorum button to start a reading."
        cross_reference = "For an overview of Velorum, see: How does Velorum work?"
        text = "\n".join((command, explanation, cross_reference))
        excerpt = explanatory_excerpt(text, subject)
        self.assertEqual(excerpt, explanation)
        self.assertIn(excerpt, text)
        actual, relevance = extract_excerpt({"text": text}, subject)
        self.assertEqual(actual, explanation)
        self.assertGreater(relevance, 0)
        self.assertIsNone(explanatory_excerpt(command, subject))
        self.assertIsNone(explanatory_excerpt(cross_reference, subject))
        self.assertIsNone(explanatory_excerpt(text, "מתי הושק Velorum?"))
        self.assertIsNone(explanatory_excerpt(text, "כיצד פועל Velorum ללא חשמל?"))
        self.assertIsNone(explanatory_excerpt(text, subject, limit=75))

    def test_explanation_excerpt_keeps_a_hard_wrapped_continuation(self):
        body = ("Velorum emits short pulses and measures the time\n"
                "between an outgoing pulse and its echo.")
        reference = "Discover Velorum by Alice Smith. Science Monthly, 12 May 2012. Discusses Velorum."
        text = "\n".join(("Overview", "How does Velorum work?", body, "Further reading", reference))
        self.assertEqual(explanatory_excerpt(text, "כיצד פועל Velorum?"), body)
        self.assertIsNone(explanatory_excerpt(reference, "כיצד פועל Velorum?"))

    def test_http_citation_upgrade_is_opt_in_and_validates_the_entire_destination(self):
        base = "http://journal.example/report"
        self.assertIsNone(publisher_url(base, public_resource_host))
        self.assertEqual(publisher_url(base, public_resource_host, upgrade_http=True), "https://journal.example/report")
        for url in (base + "?signed=x", "http://reader@journal.example/report", "http://journal.example:80/r",
                    "http://127.0.0.1/secret", "http://node.internal/x", "http://[", "ftp://journal.example/x"):
            self.assertIsNone(publisher_url(url, public_resource_host, upgrade_http=True))

    async def test_ranked_article_citations_are_navigation_only_and_respect_source_policy(self):
        fields = {"revisions": [{"slots": {"main": {"content": """
The migration count was measured independently.<ref name="study"/>
<ref name="study">{{cite journal|url=https://field.example/birds|title=Migration census}}</ref>
{{cite news|url=https://shore.example/report?signed=denied|title=Migration}}
{{cite web|url=http://news.example/report|title=Migration}}
"""}}}]}
        article, params = await self.wiki_read(fields, include_links=True, citation_question="Migration census")
        self.assertEqual(params["rvprop"], ["content"])
        self.assertEqual(article["text"], "Storks migrate.")
        self.assertEqual(article["links"], [{"url": "https://field.example/birds", "title": "Migration census"}])
        plain, params = await self.wiki_read(fields, include_links=True)
        self.assertNotIn("rvprop", params)
        self.assertEqual(plain["links"], [])

    def test_compact_queries_preserve_work_titles_events_and_multiple_locations(self):
        self.assertEqual(secondary_discovery.entity_query("Who wrote The River of Night?"), "The River of Night")
        for question, required in (
            ("In what year was the first harvest ceremony held in Meadow Point?", ("harvest", "ceremony", "Meadow Point")),
            ("Compare ferry times between Northport and Harbor Point.", ("ferry", "Northport", "Harbor Point")),
        ):
            for build in (secondary_discovery.search_query, secondary_discovery.entity_query):
                result = build(question)
                for term in required:
                    self.assertIn(term, result)
                self.assertFalse(result.endswith("."))

    async def test_secondary_discovery_validates_publisher_urls_and_exact_search_scope(self):
        def item(url):
            return {"url": url, "title": [{"value": "Ocean tides"}], "extract": [{"value": "Water levels"}]}
        data = [item(url) for url in (
            "https://intranet.internal/private", "https://paper.example/report?key=secret",
            "https://mwmbl.org/?s=report", "https://paper.example/tides", "http://journal.example/old",
            "http://127.0.0.1/secret", "http://journal.example:80/old", "http://journal.example/old?key=secret")]
        transport = _ProviderTransport((200, "application/json", data), (200, "application/json", data))
        provider = self.provider(discover=True)
        for upgrade, expected in ((False, ["https://paper.example/tides"]),
                                  (True, ["https://paper.example/tides", "https://journal.example/old"])):
            results = await secondary_discovery.search(transport, provider.capabilities["search"], "ocean tides", 4,
                                                        lambda url: provider._source_host(url, research=True),
                                                        upgrade_http=upgrade)
            self.assertEqual([row["url"] for row in results["items"]], expected)
        method, url, args = transport.calls[0]
        self.assertEqual((method, args["allowed_hosts"], parse_qs(urlsplit(url).query)),
                         ("GET", ("mwmbl.org",), {"s": ["ocean tides"]}))

    async def test_wiki_links_require_opt_in_and_are_bounded_separately_from_evidence(self):
        fields = {"extlinks": [
            {"url": "https://archive.example/storks#fig1"}, {"url": "https://archive.example/storks#fig2"},
            {"url": "https://archive.example/download?sig=synthetic"}, {"url": "https://server.internal/"},
            {"url": "/relative"}, {"url": "https://en.wikipedia.org/wiki/Storks"}, 26, {"url": []},
            {"url": "https://archive.example/beyond-bound"},
        ]}
        source, params = await self.wiki_read(fields)
        self.assertNotIn("links", source)
        self.assertEqual(params["prop"], ["extracts"])
        self.assertEqual(params["exchars"], ["1200"])
        self.assertNotIn("ellimit", params)
        self.assertNotIn("elprotocol", params)
        source, params = await self.wiki_read(fields, include_links=True)
        self.assertEqual(params["exintro"], ["1"])
        self.assertNotIn("exchars", params)
        self.assertEqual((params["prop"], params["ellimit"], params["elprotocol"]),
                         (["extracts|extlinks"], ["8"], ["https"]))
        self.assertEqual(source["links"], [{"url": "https://archive.example/storks", "title": "External reference"}])

    async def test_wiki_extract_remains_usable_without_well_formed_optional_links(self):
        for fields in ({}, {"extlinks": None}, {"extlinks": {"url": "https://archive.example/"}}):
            with self.subTest(fields=fields):
                source, _ = await self.wiki_read(fields, include_links=True)
                self.assertEqual(source["links"], [])

    async def test_wiki_longer_read_uses_same_article_and_caps_body_and_text(self):
        intro, _ = await self.wiki_read({}, include_links=True)
        self.assertEqual(intro["pageid"], 42)
        extract = "x" * 7000 + " Storks were counted in 1992."
        for size in (len(extract), 96_000, 96_001, 192_000):
            with self.subTest(size=size):
                page = {"pageid": 42, "ns": 0, "title": "Storks", "extract": extract.ljust(size, "z")}
                packet = json.dumps({"query": {"pages": [page]}}).encode()
                transport = _ProviderTransport((200, "application/json", packet))
                operation = wiki_articles.read("en", intro, self.provider().capabilities["fetch"],
                                               transport, None, full_text=True)
                if len(packet) > 192_000:
                    with self.assertRaises(IntegrationError):
                        await operation
                else:
                    source = await operation
                    self.assertEqual(source["text"], page["extract"][:96_000])
                    self.assertEqual(source["truncated"], size > 96_000)
                    self.assertEqual((source["url"], source["sha256"]),
                                     (intro["url"], hashlib.sha256(packet).hexdigest()))
                [(method, target, options)] = transport.calls
                self.assertEqual((method, target.partition("?")[0], options["allowed_hosts"],
                                  options["max_bytes"], options["headers"]),
                                 ("GET", "https://en.wikipedia.org/w/api.php", ("en.wikipedia.org",),
                                  192_000, wiki_articles.WIKIMEDIA_HEADERS))
                self.assertEqual(parse_qs(urlsplit(target).query), {
                    "action": ["query"], "format": ["json"], "formatversion": ["2"], "prop": ["extracts"],
                    "explaintext": ["1"], "titles": ["Storks"],
                })

    async def test_wiki_longer_read_requires_matching_title_and_page_id(self):
        intro, _ = await self.wiki_read({}, include_links=True)
        for changed in ({"pageid": 21}, {"pageid": True}, {"title": "Cranes"}):
            with self.subTest(changed=changed):
                page = {"pageid": 42, "ns": 0, "title": "Storks", "extract": "Evidence.", **changed}
                transport = _ProviderTransport((200, "application/json", {"query": {"pages": [page]}}))
                with self.assertRaises(IntegrationError):
                    await wiki_articles.read("en", intro, self.provider().capabilities["fetch"], transport, None,
                                            full_text=True)
        transport = _ProviderTransport()
        with self.assertRaises(IntegrationError):
            await wiki_articles.read("en", {"title": intro["title"], "url": intro["url"]},
                                    self.provider().capabilities["fetch"], transport, None, full_text=True)
        self.assertEqual(transport.calls, [])
