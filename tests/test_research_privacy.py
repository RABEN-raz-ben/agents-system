"""Exercise private and mixed chat turns with standing web approval enabled."""

from urllib.parse import parse_qs, urlsplit
from unittest import TestCase

from integrations.net import HTTPResponse
from tests import test_research_traversal as fixture


class ChatResearchPrivacyTests(TestCase):
    call = fixture.ResearchTraversalTests.call
    send = fixture.ResearchTraversalTests.send

    def setUp(self):
        fixture.ResearchTraversalTests.setUp(self)
        self.call("POST", "/integrations/chat-search/policy",
                  {"enabled": True, "expanded_discovery": True, "follow_links": True})
        self.reads = []
        self.source = "https://museum.example.org/opening-hours"

        async def read(method, url, *, allowed_hosts, headers, body, **options):
            self.reads.append(url)
            host = urlsplit(url).hostname
            self.assertEqual((method, tuple(allowed_hosts), set(headers), body), ("GET", (host,), {"Accept"}, None))
            if host == "html.duckduckgo.com":
                response = f'<a class="result__a" href="{self.source}">Published opening hours</a>'
            else:
                self.assertEqual(url, self.source)
                response = "<p>The museum opens at 10:00 on Tuesday.</p>"
            return HTTPResponse(200, {"content-type": "text/html"}, response.encode(), url)

        self.transport.request = read

    def fresh_run(self, prompt):
        conversation = self.call("POST", "/conversations", {"title": "Scoped public inquiry"}, status=201)
        self.chat = "/conversations/" + conversation["id"]
        return self.call("GET", self.send(prompt))

    def test_personal_narrative_requires_one_use_approval_of_just_the_public_question(self):
        examples = (
            ("אני בעל חשבון בנק בסניף ארגמן.", "מהן שעות הפתיחה העדכניות של מוזיאון תל אביב לאמנות?"),
            ("I booked a trip to Copperwick last week.", "What are the current opening hours of Cedar Observatory?"),
        )
        for narrative, question in examples:
            with self.subTest(narrative=narrative):
                self.reads.clear()
                run = self.fresh_run(narrative + " " + question)
                approval = (run.get("plan") or {}).get("approval") or {}
                self.assertEqual(approval.get("status"), "pending")
                self.assertEqual(approval["arguments"]["query"], question)
                self.assertNotIn(narrative, str(approval))
                self.assertEqual(self.reads, [])
                decision = "/integrations/approvals/" + approval["id"] + "/decision"
                self.call("POST", decision, {"approve": True})
                self.assertEqual(len(self.reads), 2, self.reads)
                first = urlsplit(self.reads[0])
                self.assertEqual(first.hostname, "html.duckduckgo.com")
                self.assertEqual(parse_qs(first.query), {"q": [question]})
                self.assertEqual(self.reads[1], self.source)
                self.call("POST", decision, {"approve": True}, status=409)
                finished = self.call("GET", self.chat + "/runs/" + run["id"])
                self.assertEqual(finished["result"]["research"]["request_coverage"], "partial")
                follow = self.call("GET", self.send("What about Sundays?"))
                self.assertNotEqual((follow.get("plan") or {}).get("strategy"), "research")
                self.assertEqual(len(self.reads), 2)

    def test_private_unresolved_opted_out_and_secret_prompts_never_enter_research(self):
        for text in (
            "I booked a trip to Copperwick. What are the current prices there?",
            "הזמנתי טיסה עם עצירה בארגמן. מה המחיר הנוכחי שם?",
            "מה התעריף העדכני של כרטיס הטיסה שהזמנתי?",
            "מה המחיר העדכני להחלפת כרטיס שאיבדתי בסניף ארגמן?",
            "מה המחיר העדכני של הכרטיס בחשבוני בסניף ארגמן?",
            "What is the current rate for the flight I reserved yesterday?",
            "Please do not search the web. What are the current opening hours of Cedar Observatory?",
            "בלי חיפוש באינטרנט. מהן שעות הפתיחה העדכניות של מוזיאון תל אביב לאמנות?",
            "API_KEY=synthetic-placeholder. What are the current opening hours of Cedar Observatory?",
            "Contact fixture@example.org. What are the current opening hours of Cedar Observatory?",
            "Read https://localhost/protected. What are the current opening hours of Cedar Observatory?",
        ):
            with self.subTest(prompt=text):
                self.reads.clear()
                run = self.fresh_run(text)
                self.assertNotEqual((run.get("plan") or {}).get("strategy"), "research")
                self.assertEqual(self.reads, [])
                approvals = self.call("GET", "/integrations")["approvals"]
                self.assertNotIn(run["id"], {item["id"] for item in approvals})
