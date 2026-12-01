from datetime import UTC, datetime, timedelta
import unittest

from automation.triggers import describe, instant, interpret, latest_occurrence, next_occurrence, stamp, validate_trigger


class TriggerTests(unittest.TestCase):
    now = datetime(2026, 12, 1, 8, 30, tzinfo=UTC)

    def test_english_and_hebrew_review_leaves_the_task_uninterpreted(self):
        cases = (
            ("Every morning, inspect approved servers", "08:00", list(range(7)), "inspect approved servers"),
            ("Every evening, summarize my projects", "18:00", list(range(7)), "summarize my projects"),
            ("Every Monday, review issues", "09:00", [0], "review issues"),
            ("Every week at 8:20 p.m., check models", "20:20", [0], "check models"),
            ("Every weekday at 8 am check status", "08:00", list(range(5)), "check status"),
            ("Every Monday and Wednesday at 8:10 report", "08:10", [0, 2], "report"),
            ("בכל יום ראשון בשעה 18:00, בדוק תקלות", "18:00", [6], "בדוק תקלות"),
            ("בכל יום שני וחמישי בשעה 7:45 בדוק", "07:45", [0, 3], "בדוק"),
            ("כל בוקר בדוק סטטוס", "08:00", list(range(7)), "בדוק סטטוס"),
            ("פעם בשבוע סכם שינויים", "09:00", [0], "סכם שינויים"),
        )
        for text, hour, weekdays, prompt in cases:
            with self.subTest(text=text):
                result = interpret(text, "Asia/Jerusalem", self.now)
                self.assertEqual(result["trigger"], {
                    "kind": "calendar", "timezone": "Asia/Jerusalem", "time": hour, "weekdays": weekdays, "day": None,
                })
                self.assertEqual(result["prompt"], prompt)
                self.assertIn(f"{hour} in Asia/Jerusalem", result["interpretation"])
                self.assertIn("first occurrence of repeated times", result["interpretation"])

    def test_interval_and_once_review_use_an_explicit_anchor(self):
        result = interpret("מדי 15 דקות, בדוק מצב", "Asia/Jerusalem", self.now)
        self.assertEqual(result["prompt"], "בדוק מצב")
        self.assertEqual(result["trigger"], {
            "kind": "interval", "seconds": 900, "anchor": "2026-12-01T08:45:00.000000Z",
        })
        self.assertEqual(interpret("בעוד 2 דקות כנס ללוח", "Asia/Jerusalem", self.now)["trigger"]["at"],
                         "2026-12-01T08:32:00.000000Z")
        self.assertEqual(interpret("מחר בשעה 12:30 סכם", "Asia/Jerusalem", self.now)["trigger"]["at"],
                         "2026-12-02T10:30:00.000000Z")
        self.assertEqual(interpret("on 2026-12-03 at 7:15am, prepare report", "Asia/Jerusalem", self.now)["prompt"],
                         "prepare report")
        self.assertEqual(interpret("once at 2026-12-03T09:00+02:00 summarize", "Asia/Jerusalem", self.now)["trigger"]["at"],
                         "2026-12-03T07:00:00.000000Z")

    def test_event_review_has_no_clock_and_no_capability_grants(self):
        for text in ("When a monitored service fails, investigate logs", "כשהשרת נפל, בדוק יומנים"):
            result = interpret(text, "Asia/Jerusalem", self.now)
            self.assertEqual(result["trigger"], {"kind": "event", "event": "service.failed"})
            self.assertEqual(set(result), {"trigger", "prompt", "interpretation"})
            self.assertIsNone(next_occurrence(result["trigger"], self.now))
            self.assertIsNone(latest_occurrence(result["trigger"], self.now, self.now + timedelta(days=1)))
        result = interpret("when event artifact.ready. Show its inventory", "UTC", self.now)
        self.assertEqual(result["trigger"]["event"], "artifact.ready")
        self.assertEqual(result["prompt"], "Show its inventory")

    def test_unsupported_and_ambiguous_schedules_fail_validation(self):
        for text in ("every day at unknown time", "Every day at 17:901 report", "every Monday at 25:00 do it",
                     "Every 2 seconds report", "on 2026-11-30 at 16:00 report", "whenever you feel like it"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                interpret(text, "UTC", self.now)
        base = {"kind": "calendar", "timezone": "UTC", "time": "09:00"}
        for variant in (dict(base, day=29, weekdays=[5]), dict(base, day=True), dict(base, weekdays=[True]),
                        dict(base, weekdays=[0, 0]), dict(base, timezone="/etc/localtime"),
                        dict(base, timezone="localtime"), dict(base, timezone="Mars/Olympus"),
                        dict(base, timezone="Asia/../UTC"), dict(base, minutes=3), dict(base, time="24:00")):
            with self.subTest(variant=variant), self.assertRaises(ValueError):
                validate_trigger(variant)
        with self.assertRaises(ValueError):
            validate_trigger({"kind": "once", "at": "2026-12-01T08:45:00"})
        with self.assertRaises(ValueError):
            validate_trigger({"kind": "once", "at": "2026-12-01T08:45:00+00:61"})
        with self.assertRaises(ValueError):
            validate_trigger({"kind": "interval", "seconds": True, "anchor": stamp(self.now)})

    def test_anchored_intervals_preserve_elapsed_time_and_bound_backlog_selection(self):
        trigger = {"kind": "interval", "seconds": 5, "anchor": "2020-01-01T00:00:00Z"}
        through = instant("2026-12-01T15:45:18.072306Z")
        latest = latest_occurrence(trigger, instant("2020-01-01T00:00:00Z"), through)
        self.assertEqual(latest, instant("2026-12-01T15:45:15Z"))
        self.assertEqual(next_occurrence(trigger, latest), instant("2026-12-01T15:45:20Z"))
        self.assertIsNone(latest_occurrence(trigger, latest, instant("2026-12-01T15:44:50Z")))
        self.assertIsNone(latest_occurrence(trigger, latest, latest))
        self.assertEqual(next_occurrence(trigger, instant("2019-12-31T23:59:59Z")), instant(trigger["anchor"]))

    def test_gap_and_overlap_materialize_zero_or_one_calendar_occurrence(self):
        trigger = {"kind": "calendar", "timezone": "America/New_York", "time": "02:30"}
        self.assertEqual(next_occurrence(trigger, instant("2026-03-08T00:00:00Z")),
                         instant("2026-03-09T06:30:00Z"))
        self.assertIsNone(latest_occurrence(trigger, instant("2026-03-08T00:00:00Z"), instant("2026-03-08T23:59:00Z")))
        with self.assertRaisesRegex(ValueError, "does not exist"):
            interpret("on 2026-03-08 at 02:30 report", "America/New_York", instant("2026-03-01T12:00:00Z"))
        trigger["time"] = "01:30"
        first = instant("2026-11-01T05:30:00Z")
        self.assertEqual(next_occurrence(trigger, instant("2026-11-01T00:00:00Z")), first)
        self.assertEqual(next_occurrence(trigger, first), instant("2026-11-02T06:30:00Z"))
        self.assertEqual(latest_occurrence(trigger, instant("2026-11-01T04:00:00Z"), instant("2026-11-01T08:00:00Z")),
                         first)
        self.assertIsNone(latest_occurrence(trigger, first, instant("2026-11-01T08:00:00Z")))

    def test_calendar_keeps_the_local_appointment_across_offset_changes(self):
        value = {"kind": "calendar", "timezone": "Asia/Jerusalem", "time": "12:00", "weekdays": [0]}
        self.assertEqual(next_occurrence(value, instant("2026-01-05T00:00:00Z")), instant("2026-01-05T10:00:00Z"))
        self.assertEqual(next_occurrence(value, instant("2026-06-01T00:00:00Z")), instant("2026-06-01T09:00:00Z"))
        last = latest_occurrence(value, instant("2017-01-01T00:00:00Z"), instant("2026-06-05T23:00:00Z"))
        self.assertEqual(last, instant("2026-06-01T09:00:00Z"))

    def test_monthly_short_month_and_once_exclusive_cursor(self):
        result = interpret("Every month on the 31st at 07:50, summarize", "UTC", self.now)
        value = result["trigger"]
        self.assertEqual(value["day"], 31)
        self.assertIn("day 31 of each month that has that date", describe(value))
        self.assertEqual(next_occurrence(value, instant("2026-02-01T08:30:00Z")), instant("2026-03-31T07:50:00Z"))
        self.assertIsNone(latest_occurrence(value, instant("2026-02-01T00:00:00Z"), instant("2026-02-28T23:59:59Z")))
        once = validate_trigger({"kind": "once", "at": "2026-12-02T00:00:00+02:00"})
        target = instant("2026-12-01T22:00:00Z")
        self.assertEqual(next_occurrence(once, self.now), target)
        self.assertEqual(latest_occurrence(once, self.now, target), target)
        self.assertIsNone(next_occurrence(once, target))
        self.assertIsNone(latest_occurrence(once, target, target + timedelta(days=1)))
