import os
import errno
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from memory.store import Store
from tools.registry import ToolRegistry


class ToolTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.store = Store(":memory:")
        self.addCleanup(self.store.close)
        self.registry = ToolRegistry(self.store, self.directory / "workspace")
        self.path = "notes/hello.txt"
        self.create(self.path, "file data")

    def create(self, path, text, project="a"):
        return self.registry.invoke("user", project, "files.create", {"path": path, "content": text}, {"files.create"})

    def read(self, path, project="a"):
        return self.registry.invoke("user", project, "files.read", {"path": path}, {"files.read"})

    def test_deny_by_default_and_argument_injection(self):
        for tool, args, allowed, error in (
            ("files.read", {"path": self.path}, set(), PermissionError),
            ("terminal.run", {}, {"terminal.run"}, PermissionError),
            ("files.delete", {"path": self.path}, {"files.delete"}, PermissionError),
            ("memory.search", {"query": "x", "actor": "user"}, {"memory.search"}, ValueError),
        ):
            with self.subTest(tool=tool), self.assertRaises(error):
                self.registry.invoke("research", "a", tool, args, allowed)
        self.assertEqual(sum(r["action"] == "tool.denied" for r in self.store.audits()), 4)

    def test_model_receipt_contains_bounded_shared_evidence_and_audit_link(self):
        for project, scope, body in (("a", "shared", "quartz " + "x" * 700),
                                     ("a", "private", "quartz private"),
                                     ("b", "shared", "quartz other project")):
            self.store.create_note(project, scope, "user", "Quartz", body)
        offered = self.registry.model_tools({"memory.search", "files.read"})
        self.assertEqual([item["name"] for item in offered], ["memory.search"])
        self.assertFalse(offered[0]["arguments"]["additionalProperties"])
        call = {"version": 1, "id": "lookup-1", "name": "memory.search", "arguments": {"query": "quartz"}}
        receipt = self.registry.dispatch_model("research", "a", call, allowed_tools={"memory.search"})
        self.assertEqual((receipt["status"], receipt["call_id"], receipt["error"]), ("ok", "lookup-1", None))
        item, = receipt["result"]["items"]
        self.assertEqual(item["content"], ("quartz " + "x" * 700)[:640])
        self.assertTrue(item["truncated"])
        self.assertEqual(self.store.audits()[0]["detail"]["receipt_id"], receipt["id"])
        self.assertNotIn("quartz", str(self.store.audits()[0]))

    def test_model_denials_fail_closed_before_tool_execution(self):
        call = {"version": 1, "id": "call-1", "name": "memory.search", "arguments": {"query": "test"}}
        for payload, grants, code in (
            (dict(call, version=2), {"memory.search"}, "invalid_call"),
            (dict(call, version=True), {"memory.search"}, "invalid_call"),
            (dict(call, project="other"), {"memory.search"}, "invalid_call"),
            (dict(call, arguments={"query": 123}), {"memory.search"}, "invalid_arguments"),
            (dict(call, arguments={"query": "test", "scope": "private"}), {"memory.search"}, "invalid_arguments"),
            (dict(call, arguments={"query": "x" * 321}), {"memory.search"}, "invalid_arguments"),
            (call, (), "capability_denied"),
            (dict(call, name="files.read", arguments={"path": self.path}), {"files.read"}, "capability_denied"),
            (dict(call, name="files.create", arguments={"path": "denied.txt", "content": "x"}),
             {"files.create"}, "capability_denied"),
        ):
            with self.subTest(code=code, payload=payload):
                receipt = self.registry.dispatch_model("research", "a", payload, allowed_tools=grants)
                self.assertEqual((receipt["status"], receipt["result"], receipt["error"]["code"]), ("error", None, code))
                self.assertEqual(self.store.audits()[0]["detail"]["receipt_id"], receipt["id"])
        with self.assertRaises(KeyError):
            self.read("denied.txt")

    def test_scope_and_paths(self):
        self.assertEqual(self.read(self.path)["content"], "file data")
        with self.assertRaises(KeyError):
            self.read(self.path, "b")
        for path in ["/tmp/data.txt", "../else.txt", "nested/../c", "n//c", "a\\b", ".env",
                     "a/.hidden/x", "d:", "rep\u202eort", "line\u2028break", "invisible\x7f"]:
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.read(path)
        with self.assertRaises(ValueError):
            self.read("file", "../outside")
        with self.assertRaises(ValueError):
            self.create(self.path, "overwrite")
        with self.assertRaises(ValueError):
            self.create("too-big", "x" * 65537)
        self.assertEqual(self.read(self.path)["content"], "file data")

    def test_symlinks_hardlinks_special_files_denied(self):
        root = self.directory / "workspace" / "a"
        outside = self.directory / "outside.txt"
        outside.write_text("unavailable")
        (root / "link").symlink_to(outside)
        (root / "dir-link").symlink_to(self.directory, target_is_directory=True)
        os.link(outside, root / "hard")
        os.mkfifo(root / "fifo")
        for path in ["link", "dir-link/outside.txt", "hard", "fifo"]:
            with self.subTest(path=path), self.assertRaises(PermissionError):
                self.read(path)
            with self.subTest(delete=path), self.assertRaises(PermissionError):
                self.registry.request_delete("user", "a", path)
        with self.assertRaises(PermissionError):
            self.create("dir-link/new", "no")
        self.assertFalse((self.directory / "new").exists())

    def test_case_distinct_projects_keep_independent_files_and_approvals(self):
        self.create("plan.txt", "first plan", "Lab")
        with self.assertRaises(KeyError):
            self.read("plan.txt", "lab")
        self.create("plan.txt", "second plan", "lab")
        approval = self.registry.request_delete("operator", "Lab", "plan.txt")
        self.registry.decide(approval["id"], "admin", "admin", True)
        self.assertEqual(self.read("plan.txt", "lab")["content"], "second plan")

    def test_rejected_directory_read_releases_descriptor(self):
        fd = os.open(self.directory, os.O_DIRECTORY | os.O_RDONLY)
        with patch("tools.workspace.os.open", return_value=fd), self.assertRaises(PermissionError):
            self.registry.workspace._read(None, "notes")
        with self.assertRaises(OSError) as closed:
            os.fstat(fd)
        self.assertEqual(closed.exception.errno, errno.EBADF)

    def test_file_approval_one_shot_and_bound_to_identity(self):
        r = self.registry
        approval = r.request_delete("operator", "a", self.path)
        with self.assertRaises(PermissionError):
            r.decide(approval["id"], "operator", "operator", True)
        original = self.directory / "workspace/a" / self.path
        original.write_text("changed")
        with self.assertRaises(ValueError):
            r.decide(approval["id"], "admin", "admin", True)
        self.assertEqual(original.read_text(), "changed")
        self.assertEqual(self.store.approval(approval["id"])["status"], "failed")
        new = r.request_delete("operator", "a", self.path)
        self.assertEqual(r.decide(new["id"], "admin", "admin", True)["status"], "executed")
        with self.assertRaises(KeyError):
            self.read(self.path)
        self.create(self.path, "replacement")
        with self.assertRaises(ValueError):
            r.decide(new["id"], "admin", "admin", True)
        self.assertEqual(self.read(self.path)["content"], "replacement")
        self.assertNotIn("file data", str(self.store.audits()))

    def test_approval_rejection_expiry_and_concurrent_decisions(self):
        r = self.registry
        approval = r.request_delete("operator", "a", self.path)
        self.assertEqual(r.decide(approval["id"], "admin", "admin", False)["status"], "rejected")
        expired = r.request_delete("operator", "a", self.path)
        with patch("memory.store.now", return_value="9999-01-01T00:00:00+00:00"):
            with self.assertRaisesRegex(ValueError, "expired"):
                r.decide(expired["id"], "admin", "admin", True)
        self.assertEqual(self.read(self.path)["content"], "file data")
        pending = r.request_delete("operator", "a", self.path)
        def decide(_):
            try:
                return r.decide(pending["id"], "admin", "admin", True)["status"]
            except ValueError:
                return "already-decided"
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(pool.map(decide, range(2)), ["executed", "already-decided"])

    def test_recovery_does_not_replay_interrupted_approval(self):
        approval = self.registry.request_delete("operator", "a", self.path)
        self.store.claim_delete(approval["id"], "admin", True)
        self.store.recover()
        self.assertEqual(self.store.approval(approval["id"])["status"], "interrupted")
        self.assertEqual(self.read(self.path)["content"], "file data")

    def test_approval_inbox_filters_project_and_prioritizes_pending(self):
        r = self.registry
        pending = r.request_delete("operator", "a", self.path)
        newest = r.request_delete("operator", "a", self.path)
        r.decide(newest["id"], "admin", "admin", False)
        self.create(self.path, "unrelated", "b")
        r.request_delete("operator", "b", self.path)
        inbox = r.approvals(limit=1, project="a")
        self.assertEqual([row["id"] for row in inbox], [pending["id"]])

    def test_real_search_tool_filters_shared_context(self):
        self.store.create_note("a", "agent", "research", "exclusive", "report evidence")
        shared = self.store.create_note("a", "shared", "user", "shared", "report evidence")
        result = self.registry.invoke("research", "a", "memory.search", {"query": "report", "scope": "shared"},
                                      {"memory.search"})
        self.assertEqual([n["id"] for n in result["items"]], [shared["id"]])
        implicit = self.registry.invoke("research", "a", "memory.search", {"query": "report"},
                                        {"memory.search"})
        self.assertEqual(implicit, result)
        for scope in (None, "agent", "private"):
            with self.subTest(scope=scope), self.assertRaises(PermissionError):
                self.registry.invoke("research", "a", "memory.search", {"query": "report", "scope": scope},
                                     {"memory.search"})
