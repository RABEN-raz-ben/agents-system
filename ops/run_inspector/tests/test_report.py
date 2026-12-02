"""Report rendering at the public analysis/renderer boundary."""

from base64 import b64encode
from hashlib import sha256
from html.parser import HTMLParser
from unittest import TestCase
from unittest.mock import patch

from ops.run_inspector.analysis import analyze
from ops.run_inspector.common import InspectorError
from ops.run_inspector.report import guidance_text, render_html


class Document(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.elements = []
        self.text = []
        self.in_style = False
        self.css = ""
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        self.elements.append((tag, dict(attrs)))
        self.in_style = tag == "style"

    def handle_endtag(self, tag):
        if tag == "style":
            self.in_style = False

    def handle_data(self, data):
        self.text.append(data)
        if self.in_style:
            self.css += data


def sample(count=2):
    code = "unresolved_dispatch"
    rec = {name: code + "." + name for name in ("hypothesis", "alternative", "experiment", "success_metric", "risk")}
    evidence = [f"event:{count}", "run:status"]
    return {
        "version": 1, "snapshot": True, "status": "completed",
        "outcome": {"classification": "completed", "evidence": ["run:status"]},
        "verification": {"status": "unverified", "method": "unknown", "evidence": []},
        "metrics": {"total_tokens": {"value": None, "unit": "tokens", "coverage": "missing",
                                     "source": "unknown", "evidence": ["run:usage.total_tokens"]}},
        "findings": [{"code": code, "evidence": evidence, "alternative": rec["alternative"],
                      "next_check": code + ".next_check"}],
        "recommendation": {**rec, "code": code, "evidence": evidence}, "unknowns": ["unknown"],
        "timeline": [{"id": e, "kind": "node.started", "phase": "execution", "created_at": None,
                      "node_id": "answer"} for e in range(1, count+1)],
        "provenance": {"project": "פרויקט-demo", "run_id": "abc123", "run_code_sha": None},
    }


class ReportTests(TestCase):
    def check_links(self, doc):
        anchors = [attrs["id"] for _, attrs in doc.elements if "id" in attrs]
        self.assertEqual(len(anchors), len(set(anchors)))
        for _, attrs in doc.elements:
            if "href" in attrs:
                self.assertTrue(attrs["href"].startswith("#"))
                self.assertIn(attrs["href"][1:], anchors)
        self.assertIn("e-2", anchors)

    def test_accessible_bilingual_summary_first_with_resolvable_evidence(self):
        for language, heading, next_check, measured, recommendation in (
            ("en", "Run summary", "What to check next", "Measurements", "Dispatch outcome is unresolved"),
            ("he", "סיכום הריצה", "מה כדאי לבדוק עכשיו", "מדידות", "תוצאת הפעולה שנשלחה אינה ודאית"),
        ):
            with self.subTest(language=language):
                html = render_html(sample(), language)
                doc = Document(html)
                self.assertIn(("html", {"lang": language, "dir": "rtl" if language == "he" else "ltr"}), doc.elements)
                self.assertIn(("bdi", {"dir": "ltr"}), doc.elements)
                self.assertTrue(any(tag == "th" and attrs.get("scope") == "col" for tag, attrs in doc.elements))
                self.assertIn(recommendation, doc.text)
                self.assertNotIn("unresolved_dispatch.hypothesis", doc.text)
                self.assertLess(html.index(heading), html.index(next_check))
                self.assertLess(html.index(next_check), html.index(measured))
                self.check_links(doc)

    def test_untrusted_values_cannot_activate_markup_urls_styles_or_direction_controls(self):
        report = sample()
        attack = '<img src="https://example.invalid" onerror="bad()">\u202e'
        report["provenance"]["project"] = attack
        report["timeline"][0].update(model=attack, prompt="private prompt", detail={"raw": "private payload"})
        report["metrics"]["total_tokens"]["evidence"].append('run:"><script src="//bad">')
        doc = Document(render_html(report, "he"))
        allowed = {"html", "head", "meta", "title", "style", "body", "main", "header", "h1", "h2", "h3",
                   "p", "strong", "section", "dl", "dt", "dd", "div", "table", "thead", "tbody", "tr",
                   "th", "td", "li", "ol", "ul", "bdi", "code", "a"}
        self.assertTrue(all(tag in allowed for tag, _ in doc.elements))
        for _, attrs in doc.elements:
            self.assertFalse(any(name.startswith("on") or name in {"src", "style"} for name in attrs))
        policy, = [attrs["content"] for tag, attrs in doc.elements if tag == "meta"
                   and attrs.get("http-equiv") == "Content-Security-Policy"]
        digest = b64encode(sha256(doc.css.encode("utf-8")).digest()).decode()
        self.assertIn("default-src 'none'", policy)
        self.assertIn("style-src 'sha256-" + digest + "'", policy)
        self.assertNotIn("unsafe-inline", policy)
        self.assertIn("U+202E", "".join(doc.text))
        self.assertNotIn("\u202e", "".join(doc.text))
        self.assertNotIn("private", "".join(doc.text))
        self.check_links(doc)

    def test_budget_retains_late_cited_events_and_discloses_missing_display_rows(self):
        report = sample(200)
        with patch("ops.run_inspector.report.OUTPUT_LIMIT", 14_000):
            html = render_html(report, "en")
        doc = Document(html)
        self.assertLessEqual(len(html.encode("utf-8")), 14_000)
        self.assertIn("Additional events in the JSON report", "".join(doc.text))
        self.assertIn('id="e-200"', html)
        self.check_links(doc)
        with patch("ops.run_inspector.report.OUTPUT_LIMIT", 200):
            with self.assertRaises(InspectorError):
                render_html(report, "en")

    def test_json_and_html_guidance_share_language_and_trace_to_evidence(self):
        for lang in ("he", "en"):
            report = sample()
            guidance = guidance_text(report, lang)
            report["guidance"] = guidance
            html = render_html(report, lang)
            self.assertEqual(guidance["language"], lang)
            rec = guidance["recommendation"]
            for field in ("hypothesis", "alternative", "experiment", "success_metric", "risk"):
                self.assertIn(rec[field], html)
                self.assertNotEqual(rec[field], report["recommendation"][field])
            self.assertEqual(rec["evidence_pointer"], "/recommendation/evidence")
            self.assertEqual(guidance["findings"][0]["evidence_pointer"], "/findings/0/evidence")
        self.assertIsNone(guidance_text({**sample(), "recommendation": None}, "he")["recommendation"])

    def test_present_real_analysis_shape_for_parallel_nodes_and_accounting(self):
        run = {"status": "completed", "mode": "direct", "max_tokens": 100,
               "plan": {"timeout_seconds": 30, "limits": {"tokens": 90}}, "usage": {"calls": 1}}
        entries = [
            ("run.status", {"status": "queued"}), ("run.status", {"status": "running"}),
            ("node.started", {"node_id": "one", "attempt": 1}), ("node.started", {"node_id": "two", "attempt": 1}),
            ("model.call", {"node_id": "one", "provider": "mock", "cost_usd": 0, "latency_ms": 3}),
            ("node.completed", {"node_id": "one"}), ("node.completed", {"node_id": "two"}),
            ("run.status", {"status": "completed"}),
        ]
        events = [{"id": i, "created_at": f"2026-01-01T00:00:0{i}Z", "kind": kind, "detail": info}
                  for i, (kind, info) in enumerate(entries, start=1)]
        report = {"version": 1, "snapshot": True, **analyze(run, events)}
        html = render_html(report, "en")
        for text in ("Total observed queue time", "Elapsed wall time", "Recorded node intervals overlap.",
                     "out of ", "response events", "Recorded run configuration", "Time allowance (s)"):
            self.assertIn(text, html)
        self.check_links(Document(html))

    def test_checked_source_does_not_override_unknown_run_verification(self):
        report = sample()
        report["verification"] = {"status": "unknown", "last_repository_check": {
            "status": "checked", "reported_status": "passed", "source_sha256": "a" * 64,
            "exit_code": 0, "tests": {"run": 2, "failures": 0}, "evidence": ["event:1", "event:2"],
        }}
        report["run_context"] = {"strategy": "engineering", "evidence": ["engineering_conversation_runs:run_id"]}
        html = render_html(report, "en")
        for observation in ("Scope of the last repository check", "Last repository check", "Unknown",
                            "a" * 64, "Scoped check passed", "Engineering marker row for the selected run"):
            self.assertIn(observation, html)
        self.check_links(Document(html))

    def test_rejects_unsupported_format_or_language(self):
        with self.assertRaises(InspectorError):
            render_html(sample(), "xy")
        with self.assertRaises(InspectorError):
            render_html({**sample(), "version": 2}, "en")
