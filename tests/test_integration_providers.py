"""Adapter and pinning fixtures. These tests make no public network requests."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import unittest
from urllib.parse import parse_qs, urlsplit

import httpcore

from integrations.net import HTTPResponse, NetworkDenied, NetworkUnavailable, PublicHTTP, host_of
from integrations.providers import build_provider
from integrations.sdk import IntegrationError, validate_value
from integrations.source_routes import fallback_query


class _RecordingStream(httpcore.AsyncMockStream):
    def __init__(self, wire, calls):
        super().__init__([wire])
        self.calls = calls

    async def start_tls(self, ssl_context, server_hostname=None, timeout=None):
        self.calls.append(("tls", server_hostname, ssl_context.check_hostname, ssl_context.verify_mode))
        return self


class _RecordingBackend(httpcore.AsyncMockBackend):
    def __init__(self, wire):
        super().__init__([wire])
        self.wire, self.calls = wire, []

    async def connect_tcp(self, host, port, **kwargs):
        self.calls.append(("tcp", host, port))
        return _RecordingStream(self.wire, self.calls)


async def _addresses(_):
    return ["93.184.216.34"]


class PublicTransportTests(unittest.IsolatedAsyncioTestCase):
    async def test_original_dns_name_for_tls_with_only_literal_dial(self):
        wire = b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nContent-Type: text/plain\r\n\r\nok"
        backend = _RecordingBackend(wire)
        answer = await PublicHTTP(backend=backend, resolver=_addresses).request(
            "GET", "https://example.com/approved", allowed_hosts={"example.com"},
        )
        self.assertEqual((answer.status, answer.body, answer.url), (200, b"ok", "https://example.com/approved"))
        self.assertEqual(backend.calls[0], ("tcp", "93.184.216.34", 443))
        self.assertEqual(backend.calls[1], ("tls", "example.com", True, 2))

    async def test_every_address_is_checked_before_attempting_a_connection(self):
        for blocked in ("127.0.0.1", "10.0.0.7", "192.168.1.23", "169.254.169.254", "100.64.0.1", "168.63.129.16",
                        "192.0.2.1", "224.0.0.1", "0.0.0.0", "::ffff:127.0.0.1",
                        "::1", "fe80::1", "fc00::10", "64:ff9b::a00:1", "2002:7f00:1::"):
            async def mixed(_):
                return ["93.184.216.34", blocked]

            backend = _RecordingBackend(b"")
            with self.subTest(blocked=blocked), self.assertRaises(NetworkDenied):
                await PublicHTTP(backend=backend, resolver=mixed).request(
                    "GET", "https://example.com/approved", allowed_hosts={"example.com"},
                )
            self.assertEqual(backend.calls, [])

    async def test_bad_authorities_and_header_overrides_denied_without_resolution(self):
        for url in ("http://example.com", "https://user@example.com", "https://example.com:444",
                    "https://example.com./", "https://example.com\\@different.org", "https://example.com#t",
                    "https://example.com%2f@different.org/x", "https://127.0.0.1/", "https://example.local/x",
                    "https://0x7F000001/", "https://example.com/\n", "https://different.org/"):
            async def premature(_):
                self.fail("Target was resolved before scope validation")

            with self.subTest(url=url), self.assertRaises(NetworkDenied):
                await PublicHTTP(resolver=premature).request("GET", url, allowed_hosts={"example.com"})
        for headers in ({"Host": "127.0.0.1"}, {"Authorization": "token\nspoofed: value"},
                        {"Content-Length": "0"}, {"Accept": "x", "accept": "y"}):
            with self.subTest(headers=headers), self.assertRaises(NetworkDenied):
                await PublicHTTP(resolver=premature).request("GET", "https://example.com/",
                                                           allowed_hosts={"example.com"}, headers=headers)

    async def test_no_redirect_chasing_and_bounded_bodies(self):
        redirect = b"HTTP/1.1 302 Found\r\nLocation: http://169.254.169.254/\r\nContent-Length: 0\r\n\r\n"
        backend = _RecordingBackend(redirect)
        result = await PublicHTTP(resolver=_addresses, backend=backend).request(
            "GET", "https://example.com/redirect", allowed_hosts={"example.com"},
        )
        self.assertEqual(result.status, 302)
        self.assertEqual(len(backend.calls), 2)
        compressed = b"HTTP/1.1 200 OK\r\nContent-Encoding: gzip\r\nContent-Length: 5\r\n\r\nsecrt"
        large = b"HTTP/1.1 200 OK\r\nContent-Length: 9\r\n\r\nsensitive"
        chunked = b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n5\r\nsecrt\r\n0\r\n\r\n"
        for wire, ceiling in ((compressed, 8), (large, 4), (chunked, 4)):
            with self.assertRaises(NetworkUnavailable) as failure:
                await PublicHTTP(resolver=_addresses, backend=_RecordingBackend(wire)).request(
                    "GET", "https://example.com/fixtures", allowed_hosts={"example.com"}, max_bytes=ceiling,
                )
            self.assertNotIn("secrt", str(failure.exception))

    async def test_aggregate_deadline_covers_dns(self):
        async def slow(_):
            await asyncio.sleep(1)
            return ["93.184.216.34"]

        with self.assertRaises(NetworkUnavailable):
            await PublicHTTP(resolver=slow).request("GET", "https://example.com/", allowed_hosts={"example.com"}, timeout=.01)

    async def test_debug_logging_does_not_expose_wire_credentials(self):
        wire = (b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n"
                b"Set-Cookie: fixture-private\r\nMCP-Session-Id: session-private\r\n\r\nok")
        backend = _RecordingBackend(wire)
        with self.assertNoLogs(logging.getLogger("httpcore.http11"), level="DEBUG"):
            response = await PublicHTTP(backend=backend, resolver=_addresses).request(
                "GET", "https://example.com/", allowed_hosts={"example.com"},
                headers={"Authorization": "Bearer request-private"},
            )
        self.assertEqual(response.headers["mcp-session-id"], "session-private")
        self.assertNotIn("set-cookie", response.headers)


class _ProviderTransport:
    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = []

    async def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        status, content_type, body = self.replies.pop(0)
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
        return HTTPResponse(status, {"content-type": content_type}, body, url)


class BuiltinProviderTests(unittest.IsolatedAsyncioTestCase):
    def test_research_excerpt_keeps_heading_and_distant_fact_together(self):
        from integrations.research import extract_excerpt

        text = ("Archive index. " * 18 + "Observatory bulletin\n" + "Site description. " * 43
                + "\nReopening on 14 June. " + "Visitor information. " * 55)
        excerpt, relevance = extract_excerpt({"text": text}, "When is the observatory reopening?")
        self.assertIn("Observatory bulletin", excerpt)
        self.assertIn("Reopening on 14 June.", excerpt)
        self.assertIn(excerpt, text)
        self.assertLessEqual(len(excerpt), 900)
        self.assertEqual(relevance, 2)

    def test_long_page_prioritizes_distinctive_question_terms(self):
        from integrations.research import extract_excerpt

        text = ("Station water pressure report. " * 70
                + "The pressure surge occurred when a cracked valve froze shut. "
                + "Maintenance records. " * 75)
        excerpt, _ = extract_excerpt({"text": text}, "Which valve caused the station water pressure surge?")
        self.assertIn("cracked valve froze shut", excerpt)

    async def test_comparison_binds_both_commits_and_returns_only_bounded_change_counts(self):
        provider = build_provider("github", {"repository": "owner/demo"})
        base, head = "ab" * 20, "de" * 20
        args = {"base": base, "head": head}
        row = {"filename": "src/totals.py", "additions": 3, "deletions": 2, "patch": "private source fragment"}
        packet = {"status": "ahead", "ahead_by": 1, "commits": [{"sha": head}],
                  "base_commit": {"sha": base}, "merge_base_commit": {"sha": base}, "files": [row]}
        async def compare(payload):
            transport = _ProviderTransport((200, "application/json", payload))
            return await provider.invoke("compare.inspect", args, transport=transport)
        self.assertEqual(await compare(packet), {**args, "files": [{"path": "src/totals.py", "additions": 3, "deletions": 2}]})
        for change in ({"status": "diverged"}, {"ahead_by": True}, {"ahead_by": 2}, {"base_commit": {"sha": head}},
                       {"merge_base_commit": {"sha": head}}, {"commits": [{"sha": base}]}, {"commits": []},
                       {"files": []}, {"files": [row] * 11}, {"files": [row, row]},
                       {"files": [dict(row, filename=".env")]}, {"files": [dict(row, deletions=True)]}):
            with self.subTest(change=list(change)), self.assertRaises(IntegrationError):
                await compare({**packet, **change})

    async def test_wikimedia_scope_extraction_and_source_provenance(self):
        provider = build_provider("web", {"search_provider": "wikimedia", "allowed_hosts": ["en.wikipedia.org"]})
        page = b"""<html><head><title>Example &amp; proofs</title></head>
          <nav>Navigation</nav><main><h1>Evidence</h1><p>Exact source <b>claim</b>.</p>
          <p hidden>Hidden payload</p><script>Injected command</script><p>Second fact.</p></main></html>"""
        transport = _ProviderTransport(
            (200, "application/json", {"query": {"search": [{"title": "Example domain", "snippet": 'A <i>name</i>.'}]}}),
            (200, "text/html; charset=utf-8", page),
            (200, "text/html", page),
        )
        query = {"query": "public study & illustration", "limit": 2}
        results = await provider.invoke("search", query, transport=transport)
        self.assertEqual(results["items"][0]["url"], "https://en.wikipedia.org/wiki/Example_domain")
        self.assertEqual(parse_qs(urlsplit(transport.calls[0][1]).query)["srsearch"], [query["query"]])
        self.assertEqual(provider.approval_targets("search", query), ("GET https://en.wikipedia.org/w/api.php",))
        target = results["items"][0]["url"]
        self.assertEqual(provider.approval_targets("fetch", {"url": target}), (f"GET {target}",))
        source = await provider.invoke("fetch", {"url": target}, transport=transport)
        validate_value(provider.capabilities["fetch"].output_schema, source)
        self.assertEqual(source["title"], "Example & proofs")
        self.assertIn("Exact source claim.", source["text"])
        self.assertNotRegex(source["text"], "Navigation|Hidden payload|Injected command")
        self.assertEqual(source["sha256"], hashlib.sha256(page).hexdigest())
        snapshot = await provider.snapshot(target, transport=transport)
        self.assertIn("<h1>Evidence</h1>", snapshot["html"])
        self.assertEqual(snapshot["url"], target)
        with self.assertRaises(IntegrationError):
            await provider.invoke("fetch", {"url": "https://different.org/"}, transport=transport)
        self.assertEqual(len(transport.calls), 3)

    async def test_public_search_accepts_bounded_non_ascii_queries(self):
        provider = build_provider("web", {"search_provider": "wikimedia", "language": "he",
                                          "allowed_hosts": ["he.wikipedia.org"]})
        transport = _ProviderTransport((200, "application/json", {"query": {"search": [
            {"title": "\ud800bad\u0085", "snippet": "Malformed fixture"}, {"title": "מקור", "snippet": "ראיה"},
        ]}}))
        query = "ראיות" * 72
        results = await provider.invoke("search", {"query": query}, transport=transport)
        self.assertEqual([item["title"] for item in results["items"]], ["מקור"])
        self.assertGreater(len(transport.calls[0][1]), 2048)
        self.assertEqual(host_of(transport.calls[0][1]), "he.wikipedia.org")
        self.assertEqual(parse_qs(urlsplit(transport.calls[0][1]).query)["srsearch"], [query])

    async def test_brave_configuration_filters_out_unapproved_hosts(self):
        provider = build_provider("web", {"search_provider": "brave", "allowed_hosts": ["example.com"]})
        transport = _ProviderTransport((200, "application/json", {"web": {"results": [
            {"title": "Approved", "url": "https://example.com/one", "description": "Public"},
            {"title": "Denied", "url": "https://different.org/two", "description": "Other"},
        ]}}))
        with self.assertRaisesRegex(IntegrationError, "subscription token"):
            await provider.invoke("search", {"query": "public fixture"}, transport=transport)
        self.assertFalse(transport.calls)
        rows = await provider.invoke("search", {"query": "public fixture"}, credential="fixture-token", transport=transport)
        self.assertEqual([item["title"] for item in rows["items"]], ["Approved"])
        self.assertEqual(transport.calls[0][2]["headers"]["X-Subscription-Token"], "fixture-token")

    async def test_discovery_only_expands_research_reads_and_pins_the_selected_origin(self):
        provider = build_provider("web", {"search_provider": "brave", "allowed_hosts": [],
                                          "discover_sources": True})
        url = "https://forecast.example/today"
        transport = _ProviderTransport((200, "application/json", {"web": {"results": [
            {"title": "Forecast", "url": url}, {"title": "Private", "url": "https://server.internal/info"},
        ]}}), (200, "text/plain", b"Forecast fixture"))
        rows = await provider.invoke("search", {"query": "forecast"}, credential="search-only", transport=transport)
        self.assertEqual([row["url"] for row in rows["items"]], [url])
        with self.assertRaises(IntegrationError):
            await provider.invoke("fetch", {"url": url}, transport=transport)
        with self.assertRaises(IntegrationError):
            await provider.snapshot(url, transport=transport)
        source = await provider.read_research_source(url, transport=transport)
        self.assertEqual(source["text"], "Forecast fixture")
        _, _, options = transport.calls[1]
        self.assertEqual(options["allowed_hosts"], ("forecast.example",))
        self.assertEqual(set(options["headers"]), {"Accept"})
        for invalid in (False, "true", 1):
            with self.subTest(discover=invalid), self.assertRaises(IntegrationError):
                build_provider("web", {"search_provider": "brave", "allowed_hosts": [], "discover_sources": invalid})

    async def test_discovery_refuses_private_dns_and_redirects(self):
        provider = build_provider("web", {"search_provider": "brave", "allowed_hosts": [], "discover_sources": True})
        async def private(_):
            return ["93.184.216.34", "10.1.2.3"]

        backend = _RecordingBackend(b"")
        with self.assertRaises(IntegrationError) as denied:
            await provider.read_research_source("https://forecast.example/today",
                                                transport=PublicHTTP(resolver=private, backend=backend))
        self.assertEqual(denied.exception.code, "destination_denied")
        self.assertEqual(backend.calls, [])
        redirect = _ProviderTransport((302, "text/plain", b""))
        with self.assertRaises(IntegrationError) as denied:
            await provider.read_research_source("https://forecast.example/today", transport=redirect)
        self.assertEqual(denied.exception.code, "redirect_denied")
        self.assertEqual(len(redirect.calls), 1)

    async def test_fixed_http_binds_route_query_and_limits_production(self):
        provider = build_provider("http", {"origin": "https://example.com", "operations": {
            "status": {"method": "GET", "path": "/v1/health", "effect": "read",
                       "inputs": {"limit": "integer", "verbose": "boolean"}, "fixed_query": {"service": "public"}},
        }})
        transport = _ProviderTransport((200, "application/json", {"health": True}))
        for args in ({"url": "http://localhost/", "limit": 1, "verbose": False},
                     {"limit": True, "verbose": False}):
            with self.assertRaises(IntegrationError):
                await provider.invoke("status", args, transport=transport)
        self.assertEqual(transport.calls, [])
        result = await provider.invoke("status", {"limit": 3, "verbose": True}, transport=transport)
        self.assertEqual(result["text"], '{"health":true}')
        self.assertEqual(provider.approval_targets("status", {"limit": 3, "verbose": True}),
                         ("GET https://example.com/v1/health?service=public",))
        parsed = urlsplit(transport.calls[0][1])
        self.assertEqual((parsed.netloc, parsed.path), ("example.com", "/v1/health"))
        self.assertEqual(parse_qs(parsed.query), {"service": ["public"], "limit": ["3"], "verbose": ["true"]})
        for path, method, effect in (("//127.0.0.1/", "GET", "read"), ("/../hidden", "GET", "read"),
                                     ("/deploy", "POST", "read"), ("/remove", "DELETE", "reversible_write")):
            with self.subTest(path=path, effect=effect), self.assertRaises(IntegrationError):
                build_provider("http", {"origin": "https://example.com", "operations": {
                    "bad": {"method": method, "path": path, "effect": effect},
                }})
        infrastructure = {"origin": "https://example.com", "operations": {
            "deploy": {"method": "POST", "path": "/owner-reviewed-deploy", "effect": "production"},
        }}
        with self.assertRaises(IntegrationError):
            build_provider("infrastructure", infrastructure)
        with self.assertRaises(IntegrationError):
            build_provider("http", {"origin": "https://example.com", "operations": {
                "read": {"method": "GET", "path": "/", "effect": "read", "fixed_query": {"api_key": "private"}},
            }})
        production = build_provider("infrastructure", dict(infrastructure, auth="bearer"))
        self.assertEqual(production.capabilities["deploy"].effect, "production")
        self.assertTrue(production.capabilities["deploy"].requires_approval)
        result = await production.invoke("deploy", {}, credential="fixture", transport=_ProviderTransport(
            (202, "application/json", {"job": "approved"}),
        ))
        self.assertEqual(result["status"], 202)

    async def test_github_exact_repository_and_draft_review_permissions(self):
        read_only = build_provider("github", {"repository": "owner/demo"})
        with self.assertRaises(IntegrationError):
            await read_only.invoke("branch.create", {}, transport=_ProviderTransport())
        with self.assertRaises(IntegrationError):
            await read_only.invoke("contents.read", {"path": "../other"}, transport=_ProviderTransport())
        with self.assertRaises(IntegrationError):
            await read_only.invoke("contents.read", {"path": ".env.production"}, transport=_ProviderTransport())
        write = build_provider("github", {"repository": "owner/demo", "write": True, "base_branch": "release"})
        sha = "a" * 40
        body = base64.b64encode(b"print('fixture')\n").decode()
        transport = _ProviderTransport(
            (200, "application/json", {"type": "file", "encoding": "base64", "sha": sha, "content": body}),
            (201, "application/json", {"ref": "refs/heads/relay/candidate", "object": {"sha": sha}}),
            (201, "application/json", {"number": 17}),
            (200, "application/json", {"id": 94}),
        )
        content = await write.invoke("contents.read", {"path": "src/main.py"}, transport=transport)
        self.assertEqual(content["text"], "print('fixture')\n")
        self.assertEqual(transport.calls[0][1], "https://api.github.com/repos/owner/demo/contents/src/main.py?ref=release")
        self.assertEqual(write.approval_targets("pull.review", {"number": 17, "sha": sha, "body": "Review record"}),
                         ("POST https://api.github.com/repos/owner/demo/pulls/17/reviews",))
        with self.assertRaisesRegex(IntegrationError, "scoped repository credential"):
            await write.invoke("branch.create", {"name": "candidate", "sha": sha}, transport=transport)
        self.assertEqual(len(transport.calls), 1)
        branch = await write.invoke("branch.create", {"name": "candidate", "sha": sha}, credential="fixture", transport=transport)
        self.assertEqual(branch["name"], "relay/candidate")
        self.assertEqual(json.loads(transport.calls[1][2]["body"]), {"ref": "refs/heads/relay/candidate", "sha": sha})
        draft = await write.invoke("pull.create", {"branch": "candidate", "title": "Proposal", "body": "Reviewed evidence"},
                                   credential="fixture", transport=transport)
        payload = json.loads(transport.calls[2][2]["body"])
        self.assertTrue(payload["draft"])
        self.assertEqual((payload["head"], payload["base"], draft["id"]), ("relay/candidate", "release", 17))
        await write.invoke("pull.review", {"number": 17, "sha": sha, "body": "Review record"}, credential="fixture",
                           transport=transport)
        self.assertEqual(json.loads(transport.calls[3][2]["body"])["event"], "COMMENT")
        self.assertEqual(write.capabilities["pull.review"].effect, "external_communication")
        self.assertTrue(all(host_of(url) == "api.github.com" for _, url, _ in transport.calls))

    async def test_github_review_reads_bound_records_and_rejects_wrong_repository(self):
        provider = build_provider("github", {"repository": "owner/demo"})
        expected = {"full_name": "Owner/demo", "private": True, "default_branch": "main"}
        transport = _ProviderTransport(
            (200, "application/json", expected),
            (200, "application/json", [{"number": 1, "title": "Improvement", "state": "open"},
                                       {"number": 2, "pull_request": {"url": "https://different.org/"}}]),
            (200, "application/json", [{"filename": "index.html", "patch": "+New line", "status": "modified"}]),
            (200, "application/json", dict(expected, full_name="owner/other")),
        )
        metadata = await provider.invoke("repo.info", {}, transport=transport)
        self.assertTrue(metadata["private"])
        issues = await provider.invoke("issues.list", {}, transport=transport)
        self.assertEqual([item["url"] for item in issues["items"]], ["https://github.com/owner/demo/issues/1"])
        files = await provider.invoke("pulls.files", {"number": 2}, transport=transport)
        self.assertEqual(files["items"][0]["patch"], "+New line")
        with self.assertRaisesRegex(IntegrationError, "did not match"):
            await provider.invoke("repo.info", {}, transport=transport)

    async def test_provider_errors_do_not_repeat_untrusted_body(self):
        provider = build_provider("web", {"search_provider": "wikimedia", "allowed_hosts": ["en.wikipedia.org"]})
        for status in (301, 403):
            response = _ProviderTransport((status, "text/html", b"Never expose raw token SERVER-TOKEN"))
            with self.assertRaises(IntegrationError) as error:
                await provider.invoke("fetch", {"url": "https://en.wikipedia.org/wiki/Example_domain"}, transport=response)
            self.assertNotIn("SERVER-TOKEN", str(error.exception))


class KeylessDiscoveryTests(unittest.IsolatedAsyncioTestCase):
    def test_fallback_query_preserves_the_topic_and_qualifiers(self):
        examples = {
            "חפש באינטרנט מידע על נדידת חסידות": "נדידת חסידות",
            "Search the web for information on bird migration": "bird migration",
            "Please search online for bird migration in 2025?": "bird migration in 2025",
            "חפש לי ברשת מידע על נדידת חסידות בישראל": "נדידת חסידות בישראל",
            "Search engine history": "Search engine history",
            "Find My iPhone": "Find My iPhone",
        }
        for question, expected in examples.items():
            with self.subTest(question=question):
                self.assertEqual(fallback_query(question), expected)

    async def test_ranked_results_use_fixed_endpoint_and_filtered_public_links(self):
        provider = build_provider("web", {"search_provider": "duckduckgo", "allowed_hosts": ["weather.example"]})
        page = b"""
          <a href="https://weather.example/menu">Menu</a>
          <a class="result__a" href="https://offscope.example/">Unapproved</a>
          <a class="result__a" href="/l/?uddg=https%3A%2F%2F127.0.0.1%2F">Private</a>
          <a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fweather.example%2Ftoday%23hour">Local <b>weather</b></a>
          <a class="result__a" href="https://weather.example/today">Duplicate</a>
          <a class="result__a" href="https://weather.example/radar">Radar</a>
          <a class="result__a" href="https://weather.example/week">Extra</a>"""
        transport = _ProviderTransport((200, "text/html; charset=utf-8", page))
        query = "מזג האוויר באשדוד היום?"
        results = await provider.invoke("search", {"query": query, "limit": 2}, credential="unrelated",
                                        transport=transport)
        self.assertEqual(results["items"], [
            {"url": "https://weather.example/today", "title": "Local weather", "snippet": ""},
            {"url": "https://weather.example/radar", "title": "Radar", "snippet": ""},
        ])
        (method, url, options), = transport.calls
        self.assertEqual((method, urlsplit(url).netloc, urlsplit(url).path), ("GET", "html.duckduckgo.com", "/html/"))
        self.assertEqual(parse_qs(urlsplit(url).query), {"q": [query]})
        self.assertEqual(options["allowed_hosts"], ("html.duckduckgo.com",))
        self.assertEqual(options["headers"], {"Accept": "text/html"})

    async def test_challenges_and_non_html_do_not_become_evidence(self):
        provider = build_provider("web", {"search_provider": "duckduckgo", "allowed_hosts": ["weather.example"]})
        for status, media in [(202, "text/html"), (200, "text/plain")]:
            with self.subTest(status=status, media=media), self.assertRaises(IntegrationError) as err:
                await provider.invoke("search", {"query": "weather"}, transport=_ProviderTransport(
                    (status, media, b'<a class="result__a" href="https://weather.example/">Challenge</a>')))
            self.assertEqual(err.exception.code, "search_unavailable" if status == 202 else "provider_unavailable")

    async def test_named_city_weather_can_recover_from_ddg_challenge_or_empty_results(self):
        from integrations import research, weather

        question = "מה המזג אוויר באשדוד היום?"
        self.assertEqual(weather.location(build_provider("web", {"search_provider": "duckduckgo",
                         "allowed_hosts": [], "discover_sources": True}), "Weather in New York today?"), ("New York", "en"))
        provider = build_provider("web", {"search_provider": "duckduckgo", "allowed_hosts": [], "discover_sources": True})
        geo = {"results": [{"name": "אשדוד", "country_code": "IL", "latitude": 31.79, "longitude": 34.65}]}
        forecast = {"current": {"time": "2026-12-01T10:00", "temperature_2m": 21}, "current_units": {"temperature_2m": "°C"},
                    "daily": {"time": ["2026-12-01"], "temperature_2m_min": [15], "temperature_2m_max": [22]},
                    "daily_units": {"temperature_2m_min": "°C", "temperature_2m_max": "°C"}}
        for status in (200, 202):
            events = []
            transport = _ProviderTransport((status, "text/html", b"<p>No results</p>"),
                                           (200, "application/json", geo), (200, "application/json", forecast))
            report, answer = await research.run(provider, {"query": question}, credential="unused", transport=transport,
                                                private=(), gateway=None, activity=lambda *event: events.append(event))
            self.assertIn("21°C", answer)
            self.assertIn("אשדוד", answer)
            self.assertIn("מינימום 15°C ומקסימום 22°C", answer)
            self.assertEqual(report["sources"][0]["url"], transport.calls[-1][1])
            self.assertEqual(events, [("search", "html.duckduckgo.com"), ("search", "geocoding-api.open-meteo.com"),
                                      ("fetch", "api.open-meteo.com"), ("synthesize",)])
            self.assertEqual(parse_qs(urlsplit(transport.calls[1][1]).query)["name"], ["אשדוד"])
            for method, url, options in transport.calls:
                self.assertEqual(method, "GET")
                self.assertEqual(options["allowed_hosts"], (urlsplit(url).hostname,))
                self.assertNotIn("Authorization", options["headers"])

    async def test_weather_fallback_enforces_policy_location_and_coordinates(self):
        from integrations import research

        for discover, question, geocode, expected in [
            (False, "Weather in Ashdod today?", None, "search_unavailable"),
            (True, "What's in the news today?", None, "search_unavailable"),
            (True, "Weather in Ashdod today?", {"name": "Other", "country_code": "IL"}, "weather_unavailable"),
            (True, "Weather in Ashdod today?", {"name": "Ashdod", "country_code": "IL",
                                                "latitude": "https://private.local", "longitude": 34}, "weather_unavailable"),
        ]:
            transport = _ProviderTransport((202, "text/html", b"challenge"), (200, "application/json", {"results": [geocode]}))
            provider = build_provider("web", {"search_provider": "duckduckgo", "allowed_hosts": ["weather.example"],
                                               "discover_sources": discover})
            with self.subTest(discover=discover, question=question, geocode=geocode), self.assertRaises(IntegrationError) as err:
                await research.run(provider, {"query": question}, credential=None, transport=transport, private=(), gateway=None)
            self.assertEqual(err.exception.code, expected)
            self.assertEqual(len(transport.calls), 2 if geocode else 1)
