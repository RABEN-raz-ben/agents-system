"""Research discovery extracts candidates from the single approved page read."""

import hashlib
import json
import unittest
from urllib.parse import parse_qs, quote, urlsplit

from integrations.public_sources import WebProvider
from integrations.sdk import IntegrationError, validate_value
from integrations import wiki_articles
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

    async def wiki_read(self, fields, *, include_links=False, language="en"):
        page = {"pageid": 42, "ns": 0, "title": "Storks", "extract": "Storks migrate.", **fields}
        packet = json.dumps({"query": {"pages": [page]}}).encode()
        transport = _ProviderTransport((200, "application/json", packet))
        url = f"https://{language}.wikipedia.org/wiki/Storks"
        source = await wiki_articles.read(language, {"title": "Storks", "url": url},
                                          self.provider().capabilities["fetch"], transport, None,
                                          include_links=include_links)
        self.assertEqual(len(transport.calls), 1)
        method, target, options = transport.calls[0]
        self.assertEqual((method, target.partition("?")[0], options["allowed_hosts"]),
                         ("GET", f"https://{language}.wikipedia.org/w/api.php", (f"{language}.wikipedia.org",)))
        self.assertEqual(options["headers"], {"Accept": "application/json", "User-Agent": wiki_articles.WIKIMEDIA_USER_AGENT})
        self.assertEqual((source["url"], source["text"], source["sha256"]),
                         (url, page["extract"], hashlib.sha256(packet).hexdigest()))
        return source, parse_qs(urlsplit(target).query)

    async def test_wiki_links_require_opt_in_and_are_bounded_separately_from_evidence(self):
        fields = {"extlinks": [
            {"url": "https://archive.example/storks#fig1"}, {"url": "https://archive.example/storks#fig2"},
            {"url": "https://archive.example/download?sig=synthetic"}, {"url": "https://server.internal/"},
            {"url": "/relative"}, {"url": "https://en.wikipedia.org/wiki/Storks"}, 26, {"url": []},
            {"url": "https://ornithology.example/migration"},
            *([None] * 23), {"url": "https://archive.example/beyond-bound"},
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
                         (["extracts|extlinks"], ["32"], ["https"]))
        self.assertEqual(source["links"], [
            {"url": "https://archive.example/storks", "title": "External reference · archive.example · Storks"},
            {"url": "https://ornithology.example/migration",
             "title": "External reference · ornithology.example · Storks"},
        ])

    def test_public_topic_keeps_identifiers_and_qualifiers_in_the_outbound_query(self):
        for question, expected in (
            ("כיצד פועלות תחנות רוח ימיות?", "תחנות רוח ימיות"),
            ("אפשר להסביר לי מדוע מתרחשות רעידות אדמה בישראל?", "רעידות אדמה בישראל"),
            ("איפה נמצאת מערת הנטיפים?", "מערת הנטיפים"),
            ("היכן התקיימו הירידים הראשונים בימי הביניים?", "הירידים הראשונים בימי הביניים"),
            ("מה גורם לנדידת ציפורים בסתיו?", "נדידת ציפורים בסתיו"),
            ("למה מי ים לא קופאים באותה טמפרטורה?", "מי ים לא קופאים באותה טמפרטורה"),
            ("איך עובד קוד QR?", "קוד QR"),
            ("מהי שפת C++?", "שפת C++"),
            ("מי המציא את הדפוס בסין?", "מי המציא את הדפוס בסין"),
        ):
            self.assertEqual(wiki_articles.search_topic(question), expected)

    def test_compound_title_with_one_shared_word_does_not_displace_top_hebrew_result(self):
        items = [{"title": "ענן"}, {"title": "עננים מעל העיר"}]
        self.assertIs(wiki_articles.longer_read(items, {"עננים", "אפורים"}, "he"), items[0])

    def test_hebrew_why_question_keeps_the_causal_passage(self):
        question = "מה גורם לערפל?"
        heading = "ערפל וסוגי ערפל במדינות שונות"
        cause = "ערפל נגרם כאשר האוויר הלח מתקרר ואדי המים מתעבים לטיפות זעירות."
        self.assertEqual(wiki_articles.causal_excerpt(heading + "\n" + cause, question), cause)
        self.assertIsNone(wiki_articles.causal_excerpt(heading, question))

    def test_definition_references_prefer_a_catalogue_to_an_entity_social_profile(self):
        from integrations.research_traversal import LinkFrontier

        frontier = LinkFrontier("מה זה ארכיון המוזיקה?")
        parent = "https://he.wikipedia.org/wiki/Reference"
        catalogue = "https://catalogue.example.org/entity/123"
        label = "External reference · ארכיון המוזיקה"
        frontier.offer(parent, 0, [{"url": "https://www.facebook.com/music", "title": label},
                                   {"url": catalogue, "title": label}], topic_references=True)
        self.assertEqual(frontier.pop(set()).url, catalogue)

    def test_exact_topic_precedes_namesakes_without_narrowing_open_questions(self):
        unrelated = {"title": "קוד QR (סרט)"}
        match = {"title": "קוד QR"}
        items = [unrelated, match]
        self.assertEqual(wiki_articles.select_results(items, "איך עובד קוד QR?"), [match])
        self.assertEqual(wiki_articles.select_results(items, "מהם סוגי הברקודים?"), items)
        self.assertFalse(wiki_articles.exact_topic("C++", "C#"))
        self.assertFalse(wiki_articles.exact_topic("מהו ים המלח", "היכן נמצא ים המלח?"))
        self.assertFalse(wiki_articles.exact_topic("ים המלח (סרט)", "היכן נמצא ים המלח?"))
        self.assertTrue(wiki_articles.exact_topic("ים המלח", "היכן נמצא ים המלח?"))

    async def test_english_alias_is_bounded_local_navigation_metadata(self):
        rows = [{"lang": "en", "title": "White stork"}]
        links = [{"url": "https://archive.example/records"}, {"url": "https://birds.example/white-stork/"}]
        source, params = await self.wiki_read({"langlinks": rows, "extlinks": links}, language="he", include_links=True)
        self.assertEqual(source["links"][0]["url"], links[1]["url"])
        self.assertEqual(source["english_title"], "White stork")
        self.assertEqual((params["prop"], params["lllang"], params["lllimit"]),
                         (["extracts|extlinks|langlinks"], ["en"], ["1"]))
        self.assertNotIn("White stork", str(params))
        self.assertNotIn("White stork", source["text"])
        for malformed in ([{"lang": "de", "title": "Storch"}], [{"lang": "en", "title": "x" * 241}],
                          [{"lang": "en", "title": "Bad\nAlias"}], rows * 2, None):
            with self.subTest(rows=malformed):
                source, _ = await self.wiki_read({"langlinks": malformed}, language="he", include_links=True)
                self.assertNotIn("english_title", source)
        for language, follow in (("en", True), ("he", False)):
            source, params = await self.wiki_read({"langlinks": rows}, language=language, include_links=follow)
            self.assertNotIn("lllang", params)
            self.assertNotIn("english_title", source)

    def test_publisher_score_uses_readable_material_and_prefers_title_match(self):
        score = lambda source: wiki_articles.publisher_score("פרויקט גוטנברג", "Project Gutenberg", source)
        focused = {"title": "Project Gutenberg", "excerpt": "Project Gutenberg publishes free books."}
        incidental = {"title": "Early web history", "text": "It mentions Project Gutenberg."}
        self.assertGreater(score(focused), score(incidental))
        self.assertGreater(score(incidental), 0)
        self.assertEqual(score({"title": "Project Gutenberg", "excerpt": "Please enable Javascript."}), 0)
        self.assertEqual(score({"title": "Books", "text": "Gutenberg was a printer."}), 0)

    def test_publisher_recognizes_attached_prepositions_only_on_the_complete_hebrew_phrase(self):
        def score(excerpt):
            return wiki_articles.publisher_score("ים המלח", "", {"excerpt": excerpt})

        self.assertGreater(score("במדידות שנערכו בים המלח נאספו דגימות מים."), 0)
        self.assertGreater(score("מפלס המים מים המלח ועד לכנרת."), 0)
        self.assertEqual(score("שילוב של מלח ים ומים."), 0)
        self.assertEqual(score("על כימיקלים המלחמה ניטשת."), 0)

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
                                  192_000, {"Accept": "application/json", "User-Agent": wiki_articles.WIKIMEDIA_USER_AGENT}))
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
