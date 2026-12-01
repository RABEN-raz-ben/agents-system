"""Transport fixture for Chrome tests. It never performs external I/O."""

import json
from urllib.parse import parse_qs, urlsplit

from integrations.net import HTTPResponse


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
