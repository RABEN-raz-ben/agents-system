"""Bounded, opt-in scoreboard fallback through the public chat and integration boundaries."""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from unittest import TestCase

from integrations import sports


def game(when, goals=(2, 3), name="STATUS_FULL_TIME", *, completed=True):
    return {"competitions": [{"date": when.isoformat(), "status": {"type": {
        "name": name, "state": "post" if completed else "pre", "completed": completed}},
        "competitors": [{"team": {"id": key, "displayName": team}, "score": {"value": score}}
                        for key, team, score in zip(("86", "83"), ("Real Madrid", "Barcelona"), goals)]}]}


def schedule(now):
    return {"team": {"id": "83"}, "timestamp": now.isoformat(),
            "events": [game(now - timedelta(days=4), (0, 2)), game(now, completed=False),
                       game(now + timedelta(days=2), (8, 8)), game(now - timedelta(days=1))]}


class ScoreboardTests(TestCase):
    def test_hebrew_score_plural_and_clean_sheet(self):
        now = datetime.now(timezone.utc)
        selected = sports.selection("כמה גולים ברצלונה קיבלה במשחק האחרון?")
        data = schedule(now)
        data["events"] = [game(now, (0, 1))]
        self.assertIn("כבשה שער אחד ולא ספגה שערים", sports._summary(data, selected, now))

    def test_explicit_match_scope_and_penalties(self):
        self.assertEqual(sports.selection("כמה שערים ספגה ברצלונה במשחק האחרון?").club, "83")
        self.assertEqual(sports.selection("How many goals did Arsenal concede in their last match?").club, "359")
        self.assertEqual(sports.selection("What was the result of Liverpool’s last match?").club, "364")
        for query in ("Barcelona women's last game score?", "Barcelona vs Arsenal last match score",
                      "Who scored for Barcelona in their last match?", "Barcelona last league game score"):
            self.assertIsNone(sports.selection(query))
        selected = sports.selection("Barcelona last match score?")
        now = datetime.now(timezone.utc)
        data = schedule(now)
        final = game(now, (2, 2), "STATUS_FINAL_PEN")
        for side, pens in zip(final["competitions"][0]["competitors"], (5, 3)):
            side["score"]["shootoutScore"] = pens
        data["events"].append(final)
        summary = sports._summary(data, selected, now)
        self.assertIn("scored 2 and conceded 2 against Real Madrid", summary)
        self.assertIn("Barcelona converted 3 and Real Madrid converted 5", summary)
        for key, value in (("timestamp", (now - timedelta(days=7)).isoformat()), ("team", {"id": "359"})):
            with self.subTest(key=key), self.assertRaises(ValueError):
                sports._summary(dict(data, **{key: value}), selected, now)
        broken = deepcopy(data)
        broken["events"][-1]["competitions"][0]["competitors"][1]["score"]["value"] = "NaN"
        with self.assertRaises(ValueError):
            sports._summary(broken, selected, now)
