"""Synthetic tests with explicit evidence oracles; no Relay process is involved."""

import unittest

from ops.run_inspector.analysis import analyze
from ops.run_inspector.common import InspectorError


ARGUMENTS, SOURCE, BASE, CANDIDATE = (c * 64 for c in "abcd")
CHECK = ["python", "-m", "unittest", "discover"]
COUNTS = dict(run=5, failures=0, errors=0, skipped=0, expected_failures=0, unexpected_successes=0)


def event(identity, event_kind, *, at=None, **detail):
    return {"id": identity, "kind": event_kind, "detail": detail, "created_at": at}


def pair(identity, sequence, **fields):
    binding = dict(sequence=sequence, tool="repository.verify", kind="verify", arguments_sha256=ARGUMENTS)
    reply = dict(check_status="failed", outcome="returned", source_sha256=SOURCE, argv=CHECK)
    reply.update(fields)
    return [event(identity, "repository.dispatch", **binding),
            event(identity + 1, "repository.receipt", **{**binding, **reply})]


class AnalysisTests(unittest.TestCase):
    def test_terminal_lifecycle_has_no_implied_verification(self):
        report = analyze({"status": "completed"}, [])
        self.assertEqual(report["outcome"]["classification"], "completed")
        self.assertEqual(report["verification"]["status"], "unknown")
        self.assertIsNone(report["metrics"]["cost_usd"]["value"])
        self.assertIsNone(report["recommendation"])

    def test_event_order_deduplication_concurrent_durations_and_attempt_scopes(self):
        def stamp(s):
            return f"2026-01-01T00:00:{s:02}+00:00"

        rows = [event(2, "run.status", at=stamp(0), status="queued"),
                event(5, "node.started", at=stamp(1), node_id="a", attempt=1),
                event(12, "node.started", at=stamp(1), node_id="b", attempt=1),
                event(14, "node.retry", at=stamp(1), node_id="a", attempt=2, retry_scope="answer_correction"),
                event(15, "model.call", at=stamp(3), latency_ms=2000, cost_usd=0),
                event(20, "model.call", at=stamp(3), latency_ms=2000, cost_usd=0),
                event(33, "run.status", at=stamp(3), status="completed")]
        run = {"status": "completed", "usage": {"elapsed_ms": 2500, "calls": 2, "total_tokens": 42, "cost_usd": 0}}
        report = analyze(run, [*reversed(rows), rows[4]])
        self.assertEqual([r["id"] for r in report["timeline"]], [2, 5, 12, 14, 15, 20, 33])
        self.assertEqual(report["timeline"][1]["attempt_scope"], "node_lifetime")
        self.assertEqual(report["timeline"][3]["attempt_scope"], "answer_correction")
        self.assertEqual(report["metrics"]["wall_ms"]["value"], 3000)
        self.assertEqual(report["metrics"]["elapsed_ms"]["value"], 2500)
        self.assertEqual(report["metrics"]["observed_model_calls"]["value"], 2)
        self.assertIn("critical_path", report["unknowns"])
        self.assertFalse(report["findings"])
        with self.assertRaises(InspectorError):
            analyze(run, [rows[0], event(2, "node.started")])

    def test_missing_and_contradictory_times_are_never_estimates(self):
        early = "2026-01-01T00:00:00Z"
        late = "2026-01-01T00:00:10Z"
        for starts, ends, coverage in ((early, None, "missing"), (late, early, "conflicting")):
            with self.subTest(coverage=coverage):
                rows = [event(11, "run.status", status="queued", at=starts),
                        event(12, "run.status", status="completed", at=ends)]
                report = analyze({"status": "completed"}, rows)
                self.assertIsNone(report["metrics"]["wall_ms"]["value"])
                self.assertEqual(report["metrics"]["wall_ms"]["coverage"], coverage)
        resumed = event(44, "run.status", at=early, status="queued", resumed=True)
        report = analyze({"status": "completed"}, [resumed, event(46, "run.status", at=late, status="completed")])
        self.assertIsNone(report["metrics"]["wall_ms"]["value"])

    def test_cumulative_repository_and_budget_values_are_not_added(self):
        rows = [event(2, "repository.stage", actions=2, repairs=1, model_calls=3),
                event(5, "repository.observation", actions=2, repairs=1, model_calls=3),
                event(7, "repository.stage", actions=3, repairs=2, model_calls=3)]
        run = {"status": "failed", "error": {"code": "budget_exhausted"},
               "usage": {"input_tokens": 10, "output_tokens": 20, "total_tokens": 30, "cost_usd": 0,
                         "calls": 3, "uncertain_calls": 2}}
        report = analyze(run, rows)
        metrics = report["metrics"]
        self.assertEqual(metrics["repository_actions"]["value"], 3)
        self.assertEqual(metrics["repository_repairs"]["value"], 2)
        self.assertEqual(metrics["total_tokens"]["value"], 30)
        self.assertEqual(metrics["total_tokens"]["coverage"], "includes_reservations")
        self.assertEqual(metrics["cost_usd"]["value"], 0)
        self.assertEqual(metrics["observed_model_calls"]["denominator"], 3)
        self.assertEqual(report["outcome"]["classification"], "budget_exhausted")
        self.assertIn("model_outcome", report["unknowns"])
        run["usage"]["total_tokens"] = 17
        broken = analyze(run, [*rows, event(9, "repository.stage", actions=1)])
        self.assertEqual(broken["metrics"]["total_tokens"]["coverage"], "conflicting")
        self.assertIsNone(broken["metrics"]["repository_actions"]["value"])

    def test_missing_cost_unknown_and_estimated_usage_coverage(self):
        rows = [event(9, "model.call", estimated=True, latency_ms=0)]
        run = {"status": "completed", "usage": {"calls": 1, "total_tokens": 4}}
        report = analyze(run, rows)
        self.assertEqual(report["metrics"]["calls_with_cost_usd"]["value"], 0)
        self.assertEqual(report["metrics"]["calls_with_cost_usd"]["denominator"], 1)
        self.assertEqual(report["metrics"]["total_tokens"]["coverage"], "includes_estimates")
        self.assertEqual(report["metrics"]["cost_usd"]["unit"], "USD")
        self.assertIsNone(report["metrics"]["cost_usd"]["value"])
        self.assertEqual(report["recommendation"]["code"], "missing_usage")
        self.assertIn("event:9", report["recommendation"]["evidence"])

    def test_expected_pending_approval_or_policy_denial_is_not_an_anomaly(self):
        for status, error, expected in (("failed", "research_denied", "approval_declined"),
                                        ("failed", "dependency_approval_required", "awaiting_approval"),
                                        ("interrupted", None, "interrupted"),
                                        ("cancelled", None, "cancelled")):
            with self.subTest(status=status, error=error):
                result = analyze({"status": status, "error": {"code": error}}, [])
                self.assertEqual(result["outcome"]["classification"], expected)
                self.assertIsNone(result["recommendation"])
        live = analyze({"status": "running", "usage": {"calls": 1, "pending_calls": 1}},
                       [event(2, "research.review", status="pending")])
        self.assertEqual(live["outcome"]["classification"], "awaiting_approval")
        self.assertIsNone(live["recommendation"])
        events = pair(4, 1, outcome="denied", error="scope_denied")
        result = analyze({"status": "failed", "error": {"code": "scope_denied"}}, events)
        self.assertEqual(result["timeline"][-1]["phase"], "permission_denied")
        self.assertFalse(result["findings"])

    def test_unpaired_dispatch_changes_interpretation_at_terminal(self):
        dispatch, receipt = pair(2, 1)
        run = {"status": "running"}
        partial = analyze(run, [dispatch])
        self.assertIn("dispatch_in_flight", partial["unknowns"])
        self.assertFalse(partial["findings"])
        run["status"] = "interrupted"
        report = analyze(run, [dispatch])
        self.assertEqual(report["recommendation"]["code"], "unresolved_dispatch")
        self.assertIn("event:2", report["recommendation"]["evidence"])
        receipt["detail"]["arguments_sha256"] = SOURCE
        mismatch = analyze(run, [dispatch, receipt])
        self.assertEqual(mismatch["findings"][0]["count"], 1)
        self.assertIn("event:3", mismatch["recommendation"]["evidence"])

    def test_failed_verifications_require_two_distinct_bindings_to_same_check(self):
        one, two = pair(2, 1), pair(4, 2)
        rows = [*one, *two]
        run = {"status": "completed", "usage": {"calls": 2}}
        report = analyze(run, rows)
        self.assertEqual([f["code"] for f in report["findings"]], ["repeated_verification_failure", "missing_usage"])
        self.assertEqual(report["recommendation"]["code"], "repeated_verification_failure")
        self.assertEqual(report["recommendation"]["evidence"], ["event:2", "event:3", "event:4", "event:5"])
        for k in ("hypothesis", "alternative", "experiment", "success_metric", "risk"):
            self.assertTrue(report["recommendation"][k])
        self.assertEqual(analyze(run, [*rows, pair(10, 3)[0]])["recommendation"]["code"], "unresolved_dispatch")
        for amend in ({"source_sha256": BASE}, {"argv": CHECK + ["-s", "test"]}, {"argv": None},
                      {"outcome": "denied"}, {"check_status": "passed"}):
            with self.subTest(amend=amend):
                different = analyze({"status": "failed"}, [*one, *pair(4, 2, **amend)])
                self.assertFalse(different["findings"])
        self.assertFalse(analyze({"status": "failed"}, [*one, *one])["findings"])

    def test_broker_success_must_match_candidate_and_test_receipt(self):
        fields = dict(check_status="passed", exit_code=0, base=BASE, candidate_revision=CANDIDATE, tests=COUNTS)
        run = {"status": "completed", "result": {"verification": {"status": "passed", "method": "broker", "tests": COUNTS},
               "repository": {"adoption": {"base_revision": BASE, "candidate_revision": CANDIDATE}}}}
        bound = analyze(run, pair(2, 1, **fields))["verification"]
        self.assertEqual(bound["status"], "checked")
        self.assertEqual(bound["source_sha256"], SOURCE)
        self.assertIn("event:3", bound["evidence"])
        for changes in ({"candidate_revision": ARGUMENTS}, {"exit_code": 1}, {"tests": dict(COUNTS, skipped=2)},
                        {"base": ARGUMENTS}, {"outcome": "error"}):
            with self.subTest(changes=changes):
                result = analyze(run, pair(2, 1, **{**fields, **changes}))
                self.assertNotEqual(result["verification"]["status"], "checked")

    def test_exact_criterion_simulated_method_and_fallback_are_distinct(self):
        criteria = [{"id": "literal-1", "status": "passed", "method": "exact_text"}]
        review = {"status": "passed", "fallback": False, "criteria": criteria}
        run = {"status": "completed", "result": {"simulated": False, "verification": review}}
        self.assertEqual(analyze(run, [])["verification"]["status"], "checked")
        review["fallback"] = True
        self.assertEqual(analyze(run, [])["verification"]["status"], "reported_pass")
        criteria[0]["method"] = "model"
        self.assertEqual(analyze(run, [])["verification"]["method"], "model")
        criteria[0]["status"] = "failed"
        self.assertEqual(analyze(run, [])["verification"]["status"], "conflicting")
        run["result"]["simulated"] = True
        self.assertEqual(analyze(run, [])["verification"]["status"], "simulated")

    def test_per_dispatch_queue_and_overlapping_nodes_with_resume(self):
        def mark(identity, event_kind, **detail):
            return event(identity, event_kind, at=f"2026-01-01T00:00:{identity:02}Z", **detail)

        rows = [mark(1, "run.status", status="queued"), mark(3, "run.status", status="running"),
                mark(4, "node.started", node_id="a", attempt=1), mark(5, "node.started", node_id="b", attempt=1),
                mark(6, "node.completed", node_id="a"), mark(7, "node.cancelled", node_id="b"),
                mark(8, "run.status", status="interrupted"), mark(20, "run.status", status="queued", resumed=True),
                mark(23, "run.status", status="running"), mark(24, "run.status", status="completed")]
        run = {"status": "completed", "dispatches": 2, "max_tokens": 8000, "mode": "workflow", "strength": "deep",
               "plan": {"timeout_seconds": 50, "limits": {"actions": 9}}}
        report = analyze(run, rows)
        self.assertEqual(report["metrics"]["queue_ms"]["value"], 5000)
        self.assertEqual(report["metrics"]["wall_ms"]["value"], 23000)
        self.assertEqual(report["overlap"], {"observed": True, "evidence": ["event:4", "event:6", "event:5", "event:7"]})
        self.assertEqual([s["duration_ms"] for s in report["node_recorded_spans"]], [2000, 2000])
        self.assertEqual(report["run_context"]["max_tokens"], 8000)
        self.assertIn("run:plan.limits", report["run_context"]["evidence"])
        active = analyze({"status": "queued", "dispatches": 2}, rows[:-2])
        self.assertIsNone(active["metrics"]["queue_ms"]["value"])
        self.assertIsNone(active["metrics"]["wall_ms"]["value"])
        # Incomplete or ambiguous node markers must not fabricate a closed duration.
        ambiguous = analyze({"status": "running"}, [mark(1, "node.started", node_id="a", attempt=1),
                            mark(2, "node.started", node_id="a", attempt=2), mark(3, "node.completed", node_id="a")])
        self.assertFalse(ambiguous["node_recorded_spans"])

    def test_clock_conflict_locates_the_offending_inner_events(self):
        rows = [event(i, kind, at=f"2026-01-01T00:00:{sec:02}Z", **detail)
                for i, kind, sec, detail in [(1, "run.status", 1, {"status": "queued"}),
                                             (2, "model.call", 5, {}), (3, "node.completed", 4, {}),
                                             (4, "run.status", 8, {"status": "failed"})]]
        outcome = analyze({"status": "completed"}, rows)
        self.assertEqual(outcome["outcome"]["classification"], "conflicting")
        self.assertIn("event:4", outcome["outcome"]["evidence"])
        self.assertIsNone(outcome["metrics"]["wall_ms"]["value"])
        self.assertTrue({"event:2", "event:3"} <= set(outcome["metrics"]["wall_ms"]["evidence"]))

    def test_newer_failure_supersedes_check_for_same_candidate(self):
        fields = dict(check_status="passed", exit_code=0, base=BASE, candidate_revision=CANDIDATE, tests=COUNTS)
        run = {"status": "completed", "result": {"simulated": True,
               "verification": {"status": "passed", "method": "broker", "tests": COUNTS},
               "repository": {"adoption": {"base_revision": BASE, "candidate_revision": CANDIDATE}}}}
        first = pair(2, 1, **fields)
        verification = analyze(run, first)["verification"]
        self.assertTrue(verification["simulated"])
        self.assertEqual(verification["status"], "checked")
        later = pair(5, 2, **dict(fields, check_status="failed", exit_code=1))
        superseded = analyze(run, [*first, *later])["verification"]
        self.assertEqual(superseded["status"], "conflicting")
        self.assertIn("event:6", superseded["evidence"])

    def test_application_and_engineering_claims_are_scoped(self):
        app = {"status": "completed", "result": {"simulated": True, "application": {"candidate_revision": CANDIDATE,
               "tests": {"total": 1, "passed": 1, "failed": 0}}}}
        result = analyze(app, [event(1, "application.stage", stage="review", candidate_revision=CANDIDATE, tests_passed=1)])
        self.assertEqual(result["verification"]["status"], "reported_pass")
        self.assertEqual(result["verification"]["method"], "declared_cases")
        self.assertTrue(result["verification"]["simulated"])
        eng = {"status": "completed", "strategy": "engineering", "result": {"delivery": {"source_sha256": SOURCE},
               "verification": {"status": "passed", "criteria": [{"method": "broker", "id": "delivery", "status": "passed"}]}}}
        delivery = analyze(eng, [event(2, "engineering.checked", ok=True), event(3, "engineering.delivered", source_sha256=SOURCE)])
        self.assertEqual(delivery["verification"]["delivered_source_sha256"], SOURCE)
        self.assertEqual(delivery["verification"]["status"], "reported_pass")
        self.assertIn("engineering_conversation_runs:run_id", delivery["run_context"]["evidence"])

    def test_interrupted_run_retains_scoped_check_and_its_evidence(self):
        fields = dict(check_status="passed", exit_code=0, base=BASE, candidate_revision=CANDIDATE, tests=COUNTS)
        run = {"status": "interrupted", "strategy": "repository", "plan": {"strategy": "repository"}}
        for changes, status in (({}, "checked"), ({"tests": {}}, "reported_pass"), ({"exit_code": 2}, "conflicting"),
                                ({"check_status": "failed", "exit_code": 2}, "failed"),
                                ({"check_status": "failed"}, "reported_failure")):
            with self.subTest(changes=changes):
                report = analyze(run, pair(3, 1, **dict(fields, **changes)))
                self.assertEqual(report["verification"]["status"], "unknown")
                check = report["verification"]["last_repository_check"]
                self.assertEqual(check["status"], status)
                self.assertEqual(check["evidence"], ["event:3", "event:4"])
                self.assertEqual(check["source_sha256"], SOURCE)
                self.assertIn("run:plan.strategy", report["run_context"]["evidence"])

    def test_estimate_flag_coverage_is_per_call(self):
        run = {"status": "completed"}
        events = [event(1, "model.call", estimated=True),
                  event(2, "model.call", usage_estimated=False),
                  event(3, "model.call", estimated=False, usage_estimated=True),
                  event(4, "model.call", latency_ms=50)]
        metrics = analyze(run, events)["metrics"]
        self.assertEqual((metrics["calls_with_estimate_flag"]["value"], metrics["calls_with_estimate_flag"]["denominator"]),
                         (2, 4))
        self.assertEqual((metrics["calls_estimated"]["value"], metrics["calls_estimated"]["denominator"]), (1, 2))
        self.assertEqual(metrics["calls_estimated"]["evidence"], ["event:1"])
