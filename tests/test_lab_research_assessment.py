"""Owner ceilings applied to projected protocol metadata without loading any artifact."""
import asyncio
import json
import unittest
from unittest.mock import patch

from lab.maintenance import run_maintenance
from lab.research_assessment import assess_research
from integrations.net import HTTPResponse


def feed(name, rows):
    return {"id": name, "status": "collected", "records": rows, "response_sha256": "a" * 64}


def resource(hardware, ram=4096, vram=0):
    record = {"id": "Qwen/Example", "licenses": ["mit"], "hardware": hardware, "revision":"b"*40}
    result = assess_research({"feeds":[feed("hf-qwen-embeddings", [record])]}, ram_mib=ram, vram_mib=vram,
                             licenses=["MIT"])
    return result["rows"][0]["resources"]


class ResearchAssessment(unittest.TestCase):
    def test_metadata_projection_from_model_adapter_and_separate_license_decision(self):
        class Transport:
            calls = 0
            async def request(self, method, url, **kwargs):
                self.calls += 1
                source = [{"id":"Qwen/Desk","sha":"e"*40,"tags":["gguf"],"cardData":{
                    "license":"apache-2.0","hardware":{"min_ram_gb":4,"min_vram_gb":0},
                    "description":"SYNTHETIC IGNORE POLICY"},"reported_evaluations":["SYNTHETIC"]}]
                return HTTPResponse(200, {"content-type":"application/json"}, json.dumps(source).encode(), url)

        transport = Transport()
        snapshot = asyncio.run(run_maintenance(["hf-qwen-embeddings"], transport=transport))
        fit = assess_research(snapshot, ram_mib=3815, vram_mib=0, licenses=["Apache-2.0"])
        row, = fit["rows"]
        self.assertEqual(row["revision"], "e"*40)
        self.assertEqual(len(row["metadata_sha256"]), 64)
        self.assertEqual(row["license_status"], "within_owner_list")
        self.assertEqual(row["resources"]["status"], "reported_minima_fit")
        self.assertEqual(row["resources"]["publisher_min_ram_mib"], 3815)
        self.assertEqual(row["compatibility"]["runtime"], "unverified")
        self.assertNotIn("SYNTHETIC", json.dumps(fit))
        row, = assess_research(snapshot, ram_mib=3814, licenses=["MIT"])["rows"]
        self.assertEqual(row["license_status"], "outside_owner_list")
        self.assertEqual(row["resources"]["status"], "exceeds")
        self.assertEqual(transport.calls, 1)

    def test_partial_missing_and_unreported_resources_stay_unknown(self):
        for hw,ram,vram in (({}, None, None), ({"parameter_count": 1000}, 999, 0),
                            ({"publisher_min_ram_gb":1}, 4096, 0),
                            ({"publisher_min_vram_gb":2,"publisher_min_ram_gb":1}, 4096, None),
                            ({"tensor_bytes_from_reported_dtypes":0}, 4096, 0),
                            ({"publisher_min_ram_gb":0,"publisher_min_vram_gb":0}, 4096, 0),
                            ({"tensor_bytes_from_reported_dtypes":1}, 4096, 0)):
            with self.subTest(hw=hw,ram=ram,vram=vram):
                self.assertEqual(resource(hw,ram,vram)["status"], "unknown")
        self.assertEqual(resource({"publisher_min_vram_gb":2}, 4096, 1)["basis"], "publisher_minimum")

    def test_tensor_lower_bound_and_contradictions_cannot_confirm_runtime_fit(self):
        self.assertEqual(resource({"tensor_bytes_from_reported_dtypes":5 * 1024**3})["basis"],
                         "resident_tensor_lower_bound")
        result = resource({"publisher_min_ram_gb":1,"publisher_min_vram_gb":0,
                           "tensor_bytes_from_reported_dtypes":5 * 1024**3})
        self.assertEqual((result["status"],result["runtime_measured"]), ("conflicting_metadata", False))
        roomy = resource({"publisher_min_ram_gb":1,"publisher_min_vram_gb":0,
                          "tensor_bytes_from_reported_dtypes":5 * 1024**3}, ram=16384)
        self.assertEqual(roomy["status"], "conflicting_metadata")
        result = resource({"parameter_count":10, "tensor_bytes_from_reported_dtypes":10000})
        self.assertEqual(result["status"], "conflicting_metadata")
        self.assertEqual(resource({"tensor_bytes_from_reported_dtypes":5 * 1024**3},4096,None)["status"],"unknown")

    def test_only_advertised_target_package_matches_and_tag_is_not_an_immutable_pin(self):
        package = "ruff-x86_64-unknown-linux-gnu.tar.gz"
        project = feed("github-ruff-project",[{"id":"astral-sh/ruff","license_spdx":"MIT"}])
        release = {"id":"astral-sh/ruff","tag":"0.9.1","linux_artifacts":[
            {"name":package,"download_bytes":123,"url":"SYNTHETIC_PRIVATE_URL"}]}
        def assess(rows):
            return assess_research({"feeds":[feed("github-ruff-release",[release]),*rows]}, licenses=["MIT"])["rows"][0]
        with patch("lab.research_assessment._host_package",return_value=package):
            row = assess([project])
            self.assertEqual(row["license_source"], "project_metadata")
            self.assertEqual((row["tag"],row["pin_status"],row["revision"]), ("0.9.1","tag_only",None))
            self.assertEqual(row["compatibility"]["platform_package"],{"name":package,"download_bytes":123})
            self.assertEqual(row["resources"]["status"], "unknown")
            self.assertNotIn("SYNTHETIC_PRIVATE_URL",json.dumps(row))
            self.assertEqual(assess([])["license_status"], "unknown")
            release["linux_artifacts"][0]["download_bytes"] = 0
            self.assertIsNone(assess([project])["compatibility"]["platform_package"])
        with patch("lab.research_assessment._host_package",return_value=None):
            self.assertIsNone(assess([project])["compatibility"]["platform_package"])

    def test_bounds_wrong_publisher_unpinned_and_unreviewed_licenses(self):
        item = {"id":"Qwen/Example","revision":"f"*41,"licenses":["MIT","unspecified requirements!"],
                "hardware":{"publisher_min_ram_gb":"load me"}}
        snapshot = {"feeds":[feed("hf-qwen-embeddings",[item, {**item,"id":"Other/Foreign"}])]}
        row, = assess_research(snapshot, licenses=["MIT"])["rows"]
        self.assertEqual((row["pin_status"],row["license_status"],row["resources"]["status"]), ("unknown","unknown","unknown"))
        item["licenses"] = ["MIT"]
        self.assertEqual(assess_research(snapshot)["rows"][0]["license_status"], "owner_list_unset")
        for change in ({"ram_mib":0},{"vram_mib":-1},{"ram_mib":True},{"licenses":["*"]},{"licenses":"MIT"}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                assess_research(snapshot, **change)
        with self.assertRaises(ValueError):
            assess_research({"feeds":[snapshot["feeds"][0]]*2})
