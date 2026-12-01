import unittest

from orchestration.web_intent import needs_web_research, public_source_urls


class ChatWebIntentTests(unittest.TestCase):
    def test_public_questions_and_requests_in_both_languages(self):
        for question in (
            "מהן התוצאות העדכניות של מפקד הציפורים?", "מה הגרסה האחרונה של פייתון?",
            "מה מזג האוויר בחיפה?", "מי ראש הממשלה בישראל?", "חפש באינטרנט מידע על נשרים",
            "כמה עולה אייפון בישראל?", "שער הדולר היום", "Please check online for bird census figures",
            "What's the latest Python release?", "Who is the current president of Brazil?",
            "What is the exchange rate between the euro and shekel?", "Weather in Berlin",
        ):
            with self.subTest(question=question):
                self.assertTrue(needs_web_research(question))

    def test_ordinary_local_private_and_opted_out_questions(self):
        for question in (
            "Explain recursion", "What is electric current?", "איך מכינים חביתה?",
            "Write a story about today's weather", "How do I search the web?",
            "What are the latest changes to our code?", "מה הגרסה הנוכחית של הפרויקט שלי?",
            "Search online for fake@example.org", "Search online for API_KEY=fixture",
            "What is the latest release? Don’t use the internet.", "בלי לבדוק באינטרנט, מה חדש בשוק?",
            "מה מזג האוויר כרגע? אל תחפש ברשת", "Search online for this:\nprivate pasted content",
            "Search online for " + "a" * 350,
        ):
            with self.subTest(question=question):
                self.assertFalse(needs_web_research(question))

    def test_source_requests_preserve_the_reviewed_url(self):
        urls = ["https://docs.python.org/3/", "https://en.wikipedia.org/wiki/Bird_(species)"]
        for question, expected in (
            (urls[0], [urls[0]]), ("סכם את " + urls[0], [urls[0]]),
            (f"Compare {urls[0]} and ({urls[1]}).", urls),
            (f"Read {urls[0]} and {urls[0]}", [urls[0]]),
            ("Check https://example.org/results?page=2", ["https://example.org/results?page=2"]),
        ):
            with self.subTest(question=question):
                self.assertTrue(needs_web_research(question))
                self.assertEqual(public_source_urls(question), expected)

    def test_unsafe_links_never_fall_back_to_search(self):
        for url in (
            "http://example.org/path", "https://localhost/", "https://127.0.0.1/", "file:///private/file",
            "https://foo.internal/path", "https://name:password@example.org/", "https://example.org:8080/",
            "https://example.org/?%74oken=secret_value", "https://example.org/path#private",
            "https://example.org/?to=x%40example.org", "https://example.org/ https://local.lan/",
            " ".join(f"https://example.org/{n}" for n in range(5)),
        ):
            with self.subTest(url=url):
                question = "Check online for news at " + url
                self.assertFalse(needs_web_research(question))
                self.assertEqual(public_source_urls(question), [])
        self.assertFalse(needs_web_research("Without browsing, explain https://docs.python.org/3/"))
