"""Regression tests for the one-way, administrator-only lab review projection."""

import json
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
import unittest

from fastapi.testclient import TestClient

from backend.app import create_app
from lab.reviews import export_reviews
from lab.state import LabLedger


class LabReviewTests(unittest.TestCase):
    def test_export_excludes_private_content_and_the_api_fails_closed(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            snapshot = root / "review.json"
            with LabLedger(root / "lab") as ledger:
                run = ledger.begin("improvement", inputs={"private": "never export this"})
                ledger.checkpoint(run, "hypothesis", {"proposal": {
                    "recipe": "hebrew-niqqud-normalization", "content": "never export this",
                }})
                ledger.finish(run, {"verdict": "qualified_for_review", "baseline": {"correct": 4, "cases": 9},
                                    "candidate": {"correct": 9}, "comparison": {"regressions": []},
                                    "artifact_path": "/never-export-this"})
                self.assertEqual(export_reviews(ledger, snapshot), {"items": 1})
                self.assertEqual(export_reviews(ledger, snapshot), {"items": 1})
            self.assertNotIn("never", snapshot.read_text())
            keys = {role + "_TOKEN": secrets.token_urlsafe(32) for role in ("ADMIN", "OPERATOR", "VIEWER")}
            app = create_app({**keys, "DATA_DIR": str(root / "state"), "RELAY_LAB_REVIEW_FILE": str(snapshot)})
            headers = {role: {"Authorization": "Bearer " + key} for role, key in keys.items()}
            with TestClient(app) as client:
                url = "/api/lab/reviews"
                self.assertEqual(client.get(url).status_code, 401)
                for role in ("OPERATOR_TOKEN", "VIEWER_TOKEN"):
                    self.assertEqual(client.get(url, headers=headers[role]).status_code, 403)
                admin = headers["ADMIN_TOKEN"]
                response = client.get(url, headers=admin)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json(), {"configured": True, "items": json.loads(snapshot.read_text())["items"]})
                self.assertEqual(response.json()["items"][0]["experiment"], run)
                document = json.loads(snapshot.read_text())
                document["items"][0]["path"] = "/lab/private/"
                snapshot.write_text(json.dumps(document))
                self.assertEqual(client.get(url, headers=admin).status_code, 503)
                renamed = snapshot.rename(root / "other.json")
                snapshot.symlink_to(renamed)
                self.assertEqual(client.get(url, headers=admin).status_code, 503)
