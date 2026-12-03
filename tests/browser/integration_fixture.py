"""Transport fixture for Chrome tests. It never performs external I/O."""

import asyncio
import json
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

from integrations.net import HTTPResponse
from integrations.secondary_discovery import entity_query, search_query


FERRY_QUESTION = "Check online for current ferry prices and travel times between Northport and Harbor Point."
FERRY_STOPS = ("West", "East", "North", "South", "Island", "River")
FERRY_PAGES = {f"https://ferry-{stop.lower()}.example/archive": stop for stop in FERRY_STOPS}


class IntegrationTransport:
    def __init__(self, ledger, rotated_secret):
        self.ledger = ledger
        self.rotated_secret = rotated_secret

    async def request(self, method, url, *, allowed_hosts, headers=None, **limits):
        parts = urlsplit(url)
        if method != "GET" or parts.hostname not in allowed_hosts:
            raise AssertionError("Fixture request escaped method or host scope")
        query = parse_qs(parts.query)
        with self.ledger.open("a") as output:
            output.write(json.dumps([parts.hostname, parts.path, query]) + "\n")
        if parts.hostname == "example.com" and parts.path == "/health":
            if query != {"region": ["north"]} or headers.get("Authorization") != f"Bearer {self.rotated_secret}":
                raise AssertionError("Fixture HTTP call lost its approved arguments or scoped credential")
            # Simulate an upstream reflecting a credential and containing inert markup.
            body = "Fixture response <b>plain text</b> " + headers["Authorization"]
            media = "text/plain"
        elif parts.hostname == "html.duckduckgo.com" and parts.path == "/html/":
            await asyncio.sleep(1.5)
            if query.get("q") in (["Search the web for stork migration"], ["תספר לי חדשות מהיום"]):
                return HTTPResponse(202, {"content-type": "text/html"}, b"", url)
            if query.get("q") == ["מהן התוצאות העדכניות של מפקד הציפורים?"]:
                body = ('<a class="result__a" href="https://atlas.example.org/census">מפקד הציפורים</a>'
                        '<a class="result__a" href="https://field.example.org/observations">יומן תצפיות</a>')
            elif query.get("q") == ["כמה גולים ברצלונה קיבלה במשחק האחרון?"]:
                body = '<a class="result__a" href="https://sport.example.org/match">תוצאת המשחק האחרון</a>'
            elif query.get("q") == [FERRY_QUESTION]:
                body = "".join(f'<a class="result__a" href="{href}">{stop} ferry archive</a>'
                               for href, stop in FERRY_PAGES.items())
            elif query.get("q") in (
                ["official online ferry prices travel times between Northport Harbor Point"],
                ["מקור רשמי מהן התוצאות העדכניות מפקד הציפורים"],
                ["מקור רשמי כמה גולים ברצלונה קיבלה במשחק האחרון"],
                ["תמצא מתחרים לאפליקציה קודקס"],
                ["official application applications app apps תמצא מתחרים לאפליקציה קודקס"],
            ):
                body = "<p>No additional results.</p>"
            else:
                raise AssertionError("Unexpected search query")
            media = "text/html; charset=utf-8"
        elif (parts.hostname, parts.path) == ("mwmbl.org", "/api/v1/search/"):
            if query.get("s") not in (["מהן התוצאות העדכניות של מפקד הציפורים?"], ["כמה גולים ברצלונה קיבלה במשחק האחרון?"],
                                       ["תמצא מתחרים לאפליקציה קודקס"], ["תספר לי חדשות מהיום"], [search_query(FERRY_QUESTION)]):
                raise AssertionError("Unexpected secondary discovery query")
            body, media = "[]", "application/json"
        elif url in FERRY_PAGES:
            stop = FERRY_PAGES[url]
            body = (f"<title>{stop} ferry archive</title><p>The {stop} ferry terminal "
                    "retains historical Northport and Harbor Point timetables. The current fare has yet to be published.</p>")
            media = "text/html"
        elif parts.hostname == "raw.githubusercontent.com":
            names = {
                "/anthropics/claude-code/main/README.md": "Claude Code",
                "/github/copilot-cli/main/README.md": "GitHub Copilot CLI",
                "/google-gemini/gemini-cli/main/README.md": "Gemini CLI",
            }
            body = names[parts.path] + " is a coding assistant."
            media = "text/plain"
        elif (parts.hostname, parts.path) == ("site.api.espn.com", "/apis/site/v2/sports/soccer/all/teams/83/schedule"):
            if headers and (headers.get("Authorization") or headers.get("X-Subscription-Token")):
                raise AssertionError("Search credential reached the schedule host")
            now = datetime.now(timezone.utc)
            fixture_game = {
                "date": (now - timedelta(days=1)).isoformat(),
                "status": {"type": {"completed": True, "state": "post", "name": "STATUS_FULL_TIME"}},
                "competitors": [
                    {"team": {"id": "83", "displayName": "Barcelona"}, "score": {"value": 3}},
                    {"team": {"id": "86", "displayName": "Real Madrid"}, "score": {"value": 2}},
                ],
            }
            body = json.dumps({"team": {"id": "83"}, "timestamp": now.isoformat(),
                               "events": [{"competitions": [fixture_game]}]})
            media = "application/json"
        elif (parts.hostname, parts.path) == ("sport.example.org", "/match"):
            body = ('<title>תצוגה מקדימה</title>'
                    '<p>לקראת המשחק של ברצלונה מול סביליה, סיכום הנתונים וההרכבים הצפויים.</p>')
            media = "text/html; charset=utf-8"
        elif parts.hostname == "api.search.brave.com" and parts.path == "/res/v1/web/search":
            if not headers.get("X-Subscription-Token"):
                raise AssertionError("Missing synthetic Brave credential")
            # Give the browser's SSE consumer time to display each in-flight request.
            await asyncio.sleep(1.5)
            body = json.dumps({"web": {"results": [
                {"url": "https://atlas.example.org/census", "title": "מפקד הציפורים", "description": "תוצאות הסקר"},
                {"url": "https://field.example.org/observations", "title": "תצפיות בשטח", "description": "יומן התצפיות"},
            ]}})
            media = "application/json"
        elif (parts.hostname, parts.path) in {
            ("atlas.example.org", "/census"), ("field.example.org", "/observations"),
        }:
            if headers and headers.get("X-Subscription-Token"):
                raise AssertionError("Search credential reached a source host")
            await asyncio.sleep(1.5)
            if parts.hostname == "atlas.example.org":
                title, passage = "מפקד הציפורים הארצי", "במפקד הציפורים נרשמו 17 מינים לאורך מסלול הסקר."
            else:
                title, passage = "יומן התצפיות בשמורה", "צוותי השטח של מפקד הציפורים תיעדו 17 מינים בשעות הבוקר בשלוש נקודות תצפית."
            body = f"<html><head><title>{title}</title></head><body><p>{passage}</p></body></html>"
            media = "text/html; charset=utf-8"
        elif parts.hostname == "he.wikipedia.org" and parts.path == "/w/api.php":
            if query.get("list") != ["search"] or query.get("srsearch") not in (
                ["מהן התוצאות העדכניות של מפקד הציפורים"], ["כמה גולים ברצלונה קיבלה במשחק האחרון"],
            ):
                raise AssertionError("Unexpected Wikipedia discovery query")
            body = json.dumps({"query": {"search": []}})
            media = "application/json"
        elif (parts.hostname, parts.path) == ("en.wikipedia.org", "/w/api.php") and query.get("srsearch") in ([FERRY_QUESTION], [entity_query(FERRY_QUESTION)]):
            body = json.dumps({"query": {"search": []}})
            media = "application/json"
        elif parts.hostname == "en.wikipedia.org" and parts.path == "/w/api.php":
            body = json.dumps({"query": {"search": [{"title": "Relay fixture", "snippet": "A source for the brown bird census."}]}})
            media = "application/json"
        elif parts.hostname == "en.wikipedia.org" and parts.path == "/wiki/Relay_fixture":
            body = (
                "<html><head><title>Relay fixture source</title></head><body>"
                "<main><p>The brown bird census counted exactly 17 brown birds. "
                "The brown bird census was conducted in June.</p></main>"
                "<script>window.untrustedResearch = true;</script></body></html>"
            )
            media = "text/html"
        elif parts.hostname == "api.github.com":
            if headers.get("Authorization") != f"Bearer {self.rotated_secret}":
                raise AssertionError("GitHub fixture received an unexpected credential")
            base, head = "1a" * 20, "2b" * 20
            prefix = "/repos/relay-fixture/samples"
            docs = {
                prefix + "/issues/8": {"number": 8, "title": "Retain sample totals", "state": "open", "body": "Example report."},
                prefix + "/branches/main": {"name": "main", "commit": {"sha": base}},
                prefix + "/branches/relay%2Fsample": {"name": "relay/sample", "commit": {"sha": head}},
                prefix + f"/compare/{base}...{head}": {
                    "status": "ahead", "ahead_by": 1, "base_commit": {"sha": base}, "merge_base_commit": {"sha": base},
                    "commits": [{"sha": head}], "files": [{"filename": "src/totals.py", "additions": 4, "deletions": 1}],
                },
            }
            body = json.dumps(docs[parts.path])
            media = "application/json"
        else:
            raise AssertionError("Unexpected fixture URL")
        return HTTPResponse(200, {"content-type": media}, body.encode(), url)
