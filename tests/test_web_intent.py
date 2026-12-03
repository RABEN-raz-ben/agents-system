from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock

from backend.chat_research import select_research_query
from orchestration.capacity import JobCapacity

from orchestration.web_intent import (
    followup_query, needs_topic_context, needs_web_research, public_search_text, public_source_urls,
)


class ChatWebIntentTests(unittest.TestCase):
    def test_literal_correction_requires_a_unique_previous_term(self):
        prompt = "ומה לגבי שבת במקום ראשון?"
        self.assertEqual(followup_query("מהן שעות הפתיחה ביום ראשון?", prompt), "מהן שעות הפתיחה ביום שבת?")
        self.assertIsNone(followup_query("מהן שעות הפתיחה ביום שני?", prompt))
        self.assertIsNone(followup_query("האם יום ראשון נקרא ראשון?", prompt))
        self.assertIsNone(followup_query("מהן שעות הפתיחה ביום ראשון?", "ומה לגבי שם במקום ראשון?"))

    def test_long_question_and_dated_constraints_keep_a_public_route(self):
        query = ("Which Atlas night trains can a passenger book as of 2031-06-10 in Northport? "
                 "Include only seats sold individually with a refundable ticket. "
                 "Compare the date of the published operating timetable with the disruption notice, "
                 "specify whether the quoted fare includes the reservation, identify the class of travel, "
                 "and distinguish a scheduled train from a departure that can be booked for July.")
        self.assertGreater(len(query), 360)
        self.assertTrue(needs_web_research(query))
        compact = public_search_text(query)
        self.assertLessEqual(len(compact), 360)
        for term in ("Atlas", "2031-06-10", "July"):
            self.assertIn(term, compact.split())
        self.assertEqual(public_search_text("Is the Northern Line running today?"), "Is the Northern Line running today?")
        self.assertTrue(needs_web_research("נכון ל־2031-06-10, מה תעריף הנסיעה במעבורת לנמל ובאיזה תאריך נכנס לתוקף?"))
        self.assertTrue(needs_web_research("נכון למועד 2031-06-10T12:00:00Z, ברר מה תנאי הסף לגמלת סיעוד."))
        self.assertFalse(needs_web_research("As of April 2031, write a short story about the next train."))
        self.assertFalse(needs_web_research("As of 2031-04-06, calculate 7 times 20."))
        self.assertTrue(needs_web_research("Calculate the bill using the current tariff for the Northport ferry."))
        self.assertTrue(needs_web_research("What is the published tariff for vehicles on the Northport ferry?"))
        self.assertTrue(needs_web_research("Reconcile the published tide tables with the harbour authority's correction."))
        for suffix in (" Do not browse.", " The account password is hidden.", " See our internal memo.",
                       "\nPasted code", " " + "a" * 80):
            with self.subTest(suffix=suffix):
                self.assertFalse(needs_web_research(query + suffix))

    def test_public_questions_and_requests_in_both_languages(self):
        for question in (
            "מהן התוצאות העדכניות של מפקד הציפורים?", "מה הגרסה האחרונה של פייתון?",
            "מה מזג האוויר בחיפה?", "מי ראש הממשלה בישראל?", "חפש באינטרנט מידע על נשרים",
            "כמה עולה אייפון בישראל?", "שער הדולר היום", "Please check online for bird census figures",
            "What's the latest Python release?", "Who is the current president of Brazil?",
            "תמצא לי מקורות על תנועת היבשות", "חקור איך נקבע השם של שפת פייתון", "תחפש לי על נדידת ציפורים",
            "Find sources on continental drift", "Research why the tides change",
            "What is the exchange rate between the euro and shekel?", "Weather in Berlin",
            "תמצא מתחרים לאפליקציה קודקס", "Find alternatives to Codex",
            "תספר לי חדשות מהיום", "Today's headlines", "ירד היום גשם בגן יבנה?",
            "Could you look up the history of binary trees?", "Explain today's news",
            "Explain the current weather conditions in Paris",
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
            "Search online for " + "a" * 350, "תמצא מתחרים לאפליקציה שלי",
            "Find alternatives to Codex without browsing", "חקור את הפרויקט שלי",
            "Find sources on our project", "Research why the tides change without browsing",
        ):
            with self.subTest(question=question):
                self.assertFalse(needs_web_research(question))

    def test_missing_subjects_are_distinct_from_greetings_and_named_topics(self):
        for prompt in ("What's new?", "Please search online", "Can you explain this?", "Please look it up",
                       "Could you search online?", "Do you know what is the latest release?",
                       "תבדוק לי", "מי?", "תסביר לי את זה", "יש עדכונים?"):
            self.assertTrue(needs_topic_context(prompt), prompt)
        for prompt in ("מה קורה?", "למד אותי עץ בינארי", "What's new in Python?", "תספר לי חדשות מהיום"):
            self.assertFalse(needs_topic_context(prompt), prompt)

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

    def test_relative_events_across_topics(self):
        for prompt in (
            "כמה גולים ברצלונה קיבלה במשחק האחרון?", "How many goals did Barcelona concede in their last match?",
            "מי ניצח בבחירות האחרונות?", "מתי הרכבת הבאה לאשדוד?",
            "Does the vaccine guidance still apply?", "Which phones are in stock?",
            "Who won the last election in Brazil?", "מתי ההשקה הקרובה?",
        ):
            with self.subTest(prompt=prompt):
                self.assertTrue(needs_web_research(prompt))


class LocalClassificationTests(unittest.IsolatedAsyncioTestCase):
    async def test_ordinary_chat_cannot_be_promoted_even_with_an_overeager_classifier_and_public_history(self):
        gateway = SimpleNamespace(settings=SimpleNamespace(routes={}, provider="local"), generate=AsyncMock())
        gateway.generate.return_value = SimpleNamespace(text='{"intent":"current"}', simulated=False)
        store = Mock()
        store.previous_public_search.return_value = "Who won the last election in Brazil?"
        capacity = JobCapacity(SimpleNamespace(max_active=1, max_queued=0))
        for prompt in ("מה קורה?", "Hi, how are you today?", "למד אותי עץ בינארי", "מה זה פוטוסינתזה?",
                       "What is a binary tree?", "Tell me about gravity", "Could you tell me a story about today's news?",
                       "תספר לי סיפור על חדשות היום?", "Tell me more", "Any updates?", "חפש באינטרנט",
                       "Please look it up", "Could you search online?", "יש עדכונים?", "איך עובר עליך היום?",
                       "How does GPS work today?", "Explain recursion today", "Hey there, how are you doing today?",
                       "Could you teach me how to search online?", "אפשר לספר לי בדיחה על החדשות היום?"):
            with self.subTest(prompt=prompt):
                self.assertIsNone(await select_research_query(store, gateway, capacity, "default", "chat", prompt))
        gateway.generate.assert_not_awaited()
        store.previous_public_search.assert_not_called()

    async def test_model_can_classify_but_cannot_supply_the_search_terms_or_bypass_privacy(self):
        store = Mock()
        capacity = JobCapacity(SimpleNamespace(max_active=1, max_queued=0))
        gateway = SimpleNamespace(settings=SimpleNamespace(routes={}, provider="local"), generate=AsyncMock())
        prompt = "Would the Louvre admit visitors on a Tuesday?"
        async def classify(text, output):
            gateway.generate.return_value = SimpleNamespace(text=output, simulated=False)
            return await select_research_query(store, gateway, capacity, "default", "chat", text)

        self.assertEqual(await classify(prompt, '{"intent":"current"}'), prompt)
        args = gateway.generate.call_args.kwargs
        self.assertEqual(args["prompt"], prompt)
        self.assertFalse(args["allow_external"])
        self.assertEqual(args["budget"].max_cost_usd, 0)
        self.assertIsNone(await classify(prompt, '{"intent":"current","query":"different destination"}'))
        self.assertIsNone(await classify("What is photosynthesis?", '{"intent":"local"}'))
        gateway.generate.reset_mock()
        for private in ("Are our salaries competitive?", "מי זכה היום? קוראים לי רז.", "What is the rate? Don't browse.",
                        "What about 050-1234567?", "What about https://localhost/secret?"):
            self.assertIsNone(await classify(private, '{"intent":"current"}'), private)
        gateway.generate.assert_not_awaited()
        store.previous_public_search.assert_not_called()
        gateway.settings.provider = "external"
        self.assertIsNone(await classify(prompt, '{"intent":"current"}'))
        gateway.generate.assert_not_awaited()
        capacity.require_space()
