import unittest
from urllib.parse import parse_qs, urlsplit

from integrations import secondary_discovery
from integrations.net import public_resource_host
from integrations.providers import build_provider
from integrations.sdk import IntegrationError
from tests.test_integration_providers import _ProviderTransport


class SecondaryDiscoveryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.capability = build_provider("web", {"search_provider": "duckduckgo", "allowed_hosts": ["science.example"]}).capabilities["search"]

    def test_mixed_script_query_only_translates_complete_known_subjects(self):
        for original, expected in [
            ("מה זה פרוטוקול HTTP?", "HTTP protocol"),
            ("איך עובד קוד QR?", "QR code"),
            ("מהו פרוטוקול HTTP/2?", "HTTP/2 protocol"),
            ("מהי שפת התכנות C++?", "C++ programming language"),
            ("למה נקראת שפת התכנות Python בשם הזה?", None),
            ("איך עובד קוד QR ללא רשת?", None),
            ("מהו פרוטוקול HTTP בהשוואה לפרוטוקול HTTPS?", None),
            ("מה זה פרויקט גוטנברג?", None),
            ("What is HTTP?", None),
        ]:
            with self.subTest(original=original):
                self.assertEqual(secondary_discovery.search_query(original), expected or original)
        self.assertEqual(secondary_discovery.query_scope("HTTP protocol"), "Mwmbl search query: HTTP protocol")

    def test_latest_results_query_keeps_census_subject_for_publisher_screening(self):
        words = secondary_discovery.topic_words("מהן התוצאות העדכניות של מפקד הציפורים?")
        self.assertEqual(words, {"מפקד", "הציפורים"})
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
