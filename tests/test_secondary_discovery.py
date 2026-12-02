import unittest
from urllib.parse import parse_qs, urlsplit

from integrations import secondary_discovery
from integrations.net import public_resource_host
from integrations.providers import build_provider
from integrations.sdk import IntegrationError
from tests.test_integration_providers import _ProviderTransport


class SecondaryDiscoveryTests(unittest.IsolatedAsyncioTestCase):
    def test_cross_reference_is_not_an_explanation(self):
        self.assertTrue(secondary_discovery.points_to_explainer(
            "For an overview of GPS, see: How does GPS work?"))
        self.assertFalse(secondary_discovery.points_to_explainer(
            "GPS receivers use signals from several satellites to calculate their location."))

    def setUp(self):
        self.capability = build_provider("web", {"search_provider": "duckduckgo", "allowed_hosts": ["science.example"]}).capabilities["search"]

    def test_mixed_script_query_only_translates_complete_known_subjects(self):
        for original, expected in [
            ("מה זה פרוטוקול HTTP?", "HTTP protocol"),
            ("איך עובד קוד QR?", "how does QR code work"),
            ("מהו פרוטוקול HTTP/2?", "HTTP/2 protocol"),
            ("מהי שפת התכנות C++?", "C++ programming language"),
            ("למה נקראת שפת התכנות Python בשם הזה?", None),
            ("איך עובד קוד QR ללא רשת?", None),
            ("מהו פרוטוקול HTTP בהשוואה לפרוטוקול HTTPS?", None),
            ("מה זה פרויקט גוטנברג?", "פרויקט גוטנברג"),
            ("כיצד פועל GPS?", "how does GPS work"),
            ("אֵיךְ פּוֹעֵל DNS?", "how does DNS work"),
            ("מה זה SQLite?", "SQLite"),
            ("מהו פורמט JPEG?", "JPEG format"),
            ("מהי הצפנה?", "הצפנה"),
            ("מהו אחסון?", "storage"),
            ("מהו אימות?", "אימות"),
            ("איך פועל DNS ללא אינטרנט?", None),
            ("What is HTTP?", None),
        ]:
            with self.subTest(original=original):
                self.assertEqual(secondary_discovery.search_query(original), expected or original)
        self.assertEqual(secondary_discovery.query_scope("HTTP protocol"), "Mwmbl search query: HTTP protocol")

    def test_mechanism_words_are_not_subject_matches(self):
        words = secondary_discovery.topic_words("how does DNS work")
        self.assertEqual(words, {"dns"})
        self.assertFalse(secondary_discovery.matches_subject(words, "", "How does this work?"))
        self.assertTrue(secondary_discovery.matches_subject(words, "", "DNS resolves names."))

    def test_definition_and_mechanism_excerpts_keep_explanations_and_qualifiers(self):
        subject = "Sample Engine"
        explanation = ("Sample Engine works by measuring reflected pulses. "
                       "However, readings are unreliable when the surface is wet.")
        guide = "Open the Sample Engine app and select the Sample Engine button to start a reading."
        text = "\n".join(["Sample Engine", guide, explanation, guide])
        for question, lookup in [("איך פועל Sample Engine?", "how does Sample Engine work"),
                                 ("מה זה Sample Engine?", subject)]:
            passage = secondary_discovery.explanatory_excerpt(text, question, lookup)
            self.assertEqual(passage, explanation)
            self.assertIn(passage, text)
        self.assertIsNone(secondary_discovery.explanatory_excerpt(guide, "מה זה Sample Engine?", subject))
        self.assertIsNone(secondary_discovery.explanatory_excerpt(text, "מתי הושק Sample Engine?", subject))
        self.assertIsNone(secondary_discovery.explanatory_excerpt(text, "מה זה Another Engine?", "Another Engine"))

    def test_hard_wrapped_explanation_is_preferred_over_an_annotated_reference(self):
        subject = "Velorum"
        question = "כיצד פועל Velorum?"
        citation = ("Discover Velorum by Alice Smith. Science Monthly, 12 May 2012. "
                    "Discusses everyday Velorum use.")
        body = ("Velorum emits short pulses and measures the time\n"
                "between an outgoing pulse and its echo.")
        text = "\n".join(["Overview", "How does Velorum work?", body, "Further reading", citation])
        self.assertEqual(secondary_discovery.explanatory_excerpt(text, question, subject), body)
        self.assertIsNone(secondary_discovery.explanatory_excerpt(citation, question, subject))
        noun_use = "The survey examines everyday Velorum use. More detail is available in the original paper."
        self.assertIsNone(secondary_discovery.explanatory_excerpt(noun_use, question, subject))

    def test_oversized_explanatory_paragraph_returns_bounded_original_sentences(self):
        sentence = "The telescope works by collecting light with its primary mirror."
        paragraph = "A long introductory sentence with background on optics. " * 3 + sentence
        passage = secondary_discovery.explanatory_excerpt(paragraph, "איך פועל טלסקופ?", "telescope", len(sentence) + 3)
        self.assertEqual(passage, sentence)
        self.assertIn(passage, paragraph)
        self.assertIsNone(secondary_discovery.explanatory_excerpt("X" * 1000, "מהו X?", "X", 80))

    def test_symbols_and_hebrew_prefixes_preserve_subject_identity(self):
        words = secondary_discovery.topic_words("C++ programming language")
        self.assertFalse(secondary_discovery.matches_subject(words, "", "C# programming language"))
        self.assertTrue(secondary_discovery.matches_subject(words, "", "The C++ programming language"))
        words = secondary_discovery.topic_words("מגוון הציפורים")
        self.assertTrue(secondary_discovery.matches_subject(words, "", "למגוון ציפורים"))

    def test_latest_results_query_keeps_census_subject_for_publisher_screening(self):
        words = secondary_discovery.topic_words("מהן התוצאות העדכניות של מפקד הציפורים?")
        self.assertEqual(words, {"מפקד", "הציפורים"})
        self.assertEqual(secondary_discovery.search_query("מהן התוצאות העדכניות של מפקד הציפורים?"),
                         "מהן התוצאות העדכניות של מפקד הציפורים?")
        self.assertTrue(secondary_discovery.matches_subject(words, "", "במפקד הציפורים נרשמו 17 מינים"))
        self.assertFalse(secondary_discovery.matches_subject(words, "", "במפקד האוכלוסין נרשמו תושבים"))
        self.assertIn("העדכניות", secondary_discovery.topic_words("מתי נכנסו התקנות העדכניות לתוקף?"))

    async def test_fixed_credential_free_query_and_valid_publisher_links(self):
        def result(url):
            return {"url": url, "title": [{"value": "Ocean "}, {"value": "tides"}], "extract": [{"value": "Text"}]}

        transport = _ProviderTransport((200, "application/json; charset=utf-8", [
            result("https://127.0.0.1/local"), result("https://paper.example/source?token=private"),
            result("https://duckduckgo.com/?q=ocean+tides"), result("https://other.example/search?q=tides"),
            result("http://paper.example/insecure"), result("https://paper.example/article#section"),
            result("https://paper.example/article"), result("https://science.example/tides"),
            result("https://ignored.example/extra"),
        ]))
        query = "מהי גאות?"
        results = await secondary_discovery.search(transport, self.capability, query, 2, public_resource_host)
        self.assertEqual(results["items"], [{"url": url, "title": "Ocean tides", "snippet": "Text"} for url in
                                            ["https://paper.example/article", "https://science.example/tides"]])
        (method, url, options), = transport.calls
        self.assertEqual(url.partition("?")[0], secondary_discovery.SEARCH_ENDPOINT)
        self.assertEqual(parse_qs(urlsplit(url).query), {"s": [query]})
        self.assertEqual((method, options["headers"], options["body"]), ("GET", {"Accept": "application/json"}, None))
        self.assertEqual(options["allowed_hosts"], ("mwmbl.org",))

    async def test_malformed_or_oversize_responses_are_rejected(self):
        for media, body in [("text/html", b"challenge"), ("application/json", {"url": "not a list"}),
                            ("application/json", b"[" + b" " * 140_000 + b"]")]:
            with self.subTest(media=media, size=len(body)), self.assertRaises(IntegrationError):
                await secondary_discovery.search(_ProviderTransport((200, media, body)), self.capability,
                                                 "public question", 3, public_resource_host)
