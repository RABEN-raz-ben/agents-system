"""Exercise real cache storage and concurrency with synthetic wheel transport only."""

from concurrent.futures import ThreadPoolExecutor
import json
import os
import ssl
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import httpx

from execution import development_cache
from execution.development_cache import DevelopmentCache
from execution.protocol import ExecutionError, digest


LOCK = digest(b"reviewed lock")


def package(name, data, version="1.0"):
    filename = f"{name}-{version}-py3-none-any.whl"
    return {"name": name, "version": version, "filename": filename, "url": "https://files.pythonhosted.org/packages/ab/" + filename,
            "size": len(data), "sha256": digest(data)}


class DevelopmentCacheTests(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enterContext(TemporaryDirectory())
        self.directory = Path(self.tmp) / "dev-wheels" / "project"
        self.a = package("alpha", b"first synthetic wheel")
        self.b = package("beta", b"second synthetic wheel")
        self.data = {self.a["filename"]: b"first synthetic wheel", self.b["filename"]: b"second synthetic wheel"}
        self.requests = []

        def respond(request):
            self.requests.append(request)
            return httpx.Response(200, stream=httpx.ByteStream(self.data[request.url.path.rsplit("/", 1)[1]]),
                                  headers={"Set-Cookie": "example=synthetic"})

        self.transport = httpx.MockTransport(respond)
        self.cache = DevelopmentCache(self.directory, transport=self.transport)

    def expect_code(self, expected, operation):
        with self.assertRaises(ExecutionError) as error:
            operation()
        self.assertEqual(error.exception.code, expected)

    def test_exact_project_approval_reuse_and_separate_versions(self):
        self.assertEqual(self.cache.bundle(LOCK, []), {})
        self.assertFalse(self.directory.exists())
        self.expect_code("approval_required", lambda: self.cache.bundle(LOCK, [self.a]))
        with patch.dict(os.environ, {"HTTPS_PROXY": "http://127.0.0.1:1", "MODEL_EXTERNAL_KEY": "synthetic"}):
            receipt = self.cache.acquire(LOCK, [self.b, self.a])
        for request in self.requests:
            self.assertEqual(request.method, "GET")
            self.assertNotIn("authorization", request.headers)
            self.assertNotIn("cookie", request.headers)
            self.assertNotIn("proxy-authorization", request.headers)
        self.assertFalse(any(row["cached"] for row in receipt["packages"]))
        reopened = DevelopmentCache(self.directory, transport=self.transport)
        self.assertEqual(reopened.bundle(LOCK, [self.a, self.b]), self.data)
        other = digest(b"second reviewed lock")
        self.expect_code("approval_required", lambda: reopened.bundle(other, [self.b]))
        self.expect_code("conflict", lambda: reopened.bundle(LOCK, [self.b]))
        self.expect_code("conflict", lambda: reopened.acquire(LOCK, [self.a]))
        self.assertTrue(reopened.acquire(other, [self.b])["packages"][0]["cached"])
        self.assertEqual(len(self.requests), 2)
        self.expect_code("approval_required", lambda: DevelopmentCache(self.directory.parent / "other").bundle(LOCK, [self.a]))
        self.assertTrue(all(not path.stat().st_mode & 0o077 for path in self.directory.iterdir()))
        updated = package("alpha", b"new separate version", "2.0")
        self.data[updated["filename"]] = b"new separate version"
        self.cache.acquire(digest(b"new version"), [updated])
        self.assertEqual(reopened.bundle(LOCK, [self.a, self.b])[self.a["filename"]], b"first synthetic wheel")

    def test_invalid_inputs_stop_before_fetch(self):
        for row in [dict(self.a, url="https://elsewhere.invalid/file.whl"), dict(self.a, size=True),
                    dict(self.a, name="beta"), dict(self.a, version="2.0"), dict(self.a, unexpected="field"),
                    dict(self.a, size=2**25), dict(self.a, sha256="missing")]:
            with self.subTest(row=row), self.assertRaises(ExecutionError):
                self.cache.acquire(LOCK, [row])
        for rows in [[self.a, self.a], [self.a, dict(self.b, sha256=self.a["sha256"])]]:
            with self.assertRaises(ExecutionError):
                self.cache.acquire(LOCK, rows)
        self.assertEqual(self.requests, [])
        self.assertFalse(self.directory.exists())

    def test_redirect_content_encoding_size_and_digest_fail_without_approval(self):
        cases = [(302, {"Location": "https://elsewhere.invalid"}, b"", "download_denied"),
                 (200, {"Content-Encoding": "gzip"}, b"", "download_denied"),
                 (200, {"Content-Length": "9999"}, b"", "size_mismatch"),
                 (200, {}, b"a", "size_mismatch"), (200, {}, b"x"*100, "size_mismatch"),
                 (200, {}, b"x"*self.b["size"], "digest_mismatch")]
        for status, headers, data, error in cases:
            calls = []
            def handler(request):
                calls.append(str(request.url))
                if str(request.url) == self.a["url"]:
                    return httpx.Response(200, stream=httpx.ByteStream(self.data[self.a["filename"]]))
                return httpx.Response(status, headers=headers, stream=httpx.ByteStream(data))
            cache = DevelopmentCache(self.directory, transport=httpx.MockTransport(handler))
            with self.subTest(error=error, status=status):
                self.expect_code(error, lambda: cache.acquire(LOCK, [self.a, self.b]))
                self.assertEqual(calls, [self.a["url"], self.b["url"]])
                self.expect_code("approval_required", lambda: cache.bundle(LOCK, [self.a, self.b]))
                self.assertEqual(list(self.directory.iterdir()), [])

    def test_registry_proxy_is_explicit_and_requires_verified_tls(self):
        invalid = (None, "", "proxy.example", "socks5://proxy.example:443", "http://a:b@proxy.example",
                   "http://proxy.example/", "http://proxy.example/?token=PRIVATE", "http://proxy.example#fragment",
                   "http://proxy.example:0", "https://proxy.example:65536", "https://.example",
                   "https://proxy%40example", "http://proxy.example\n", "https://[:::]")
        with patch("execution.development_cache.httpx.HTTPTransport") as transport:
            for endpoint in invalid:
                with self.subTest(endpoint=endpoint), self.assertRaisesRegex(ValueError, "Expected an HTTP"):
                    development_cache.registry_transport(endpoint)
            transport.assert_not_called()
            for endpoint in ("http://egress:8080", "https://proxy.example", "https://[::1]:8443"):
                selected = development_cache.registry_transport(endpoint)
                self.assertIs(selected, transport.return_value)
                settings = transport.call_args.kwargs
                self.assertTrue(settings["verify"].check_hostname)
                self.assertEqual(settings["verify"].verify_mode, ssl.CERT_REQUIRED)
                self.assertEqual(settings["trust_env"], False)
                self.assertEqual(settings["retries"], 0)
                self.assertIsNone(settings["proxy"].auth)
                if endpoint.startswith("https:"):
                    self.assertIs(settings["proxy"].ssl_context, settings["verify"])
        with self.assertRaises(ValueError):
            DevelopmentCache(self.directory, transport=self.transport, transport_factory=lambda: self.transport)

    def test_registry_proxy_never_enters_container_launch_configuration(self):
        from execution.sandbox import ContainerSandbox

        proxy = "https://private-proxy.example:443"
        with (patch.dict(os.environ, {"HTTPS_PROXY": proxy, "ALL_PROXY": proxy}),
              patch("execution.sandbox.shutil.which", return_value="/usr/bin/docker")):
            runner = ContainerSandbox(image="sha256:" + "1" * 64)
            with TemporaryDirectory() as home:
                env = runner._engine_env(home)
                config = json.loads((Path(home) / "config.json").read_text())
            args = runner._container_args("unit-test", 1)
        self.assertEqual(config["proxies"], {})
        self.assertFalse(any("proxy" in name.lower() for name in env))
        self.assertIn("--network=none", args)
        self.assertNotIn(proxy, str(args))

    def test_two_concurrent_approvers_fetch_each_digest_once(self):
        # Independent cache objects acquire distinct directory descriptors (also across broker processes).
        def acquire(_index):
            return DevelopmentCache(self.directory, transport=self.transport).acquire(LOCK, [self.a, self.b])
        with ThreadPoolExecutor(max_workers=3) as workers:
            results = list(workers.map(acquire, range(3)))
        self.assertEqual(len(self.requests), 2)
        self.assertEqual(sum(row["packages"][0]["cached"] for row in results), 2)
        self.assertEqual(self.cache.bundle(LOCK, [self.a, self.b]), self.data)

    def test_process_death_before_manifest_leaves_blobs_inactive_and_retryable(self):
        # Kill after one durable blob and before manifest publication. The OS releases the flock.
        code = """
import json, os, sys
from unittest.mock import patch
from execution import development_cache as cache
rows = json.loads(sys.argv[3])
data = dict(zip([r['name'] for r in rows], [b'first synthetic wheel', b'second synthetic wheel']))
publish = cache._publish
def interrupt(fd, name, body):
    publish(fd, name, body)
    os._exit(23)
with patch.object(cache.DevelopmentCache, '_download', lambda self, row, deadline: data[row['name']]), patch.object(cache, '_publish', interrupt):
    cache.DevelopmentCache(sys.argv[1]).acquire(sys.argv[2], rows)
"""
        worker = subprocess.run([sys.executable, "-c", code, str(self.directory), LOCK, json.dumps([self.a, self.b])],
                                check=False, capture_output=True, timeout=10)
        self.assertEqual(worker.returncode, 23, worker.stderr)
        self.expect_code("approval_required", lambda: self.cache.bundle(LOCK, [self.a, self.b]))
        self.cache.acquire(LOCK, [self.a, self.b])
        self.assertEqual([str(req.url) for req in self.requests], [self.b["url"]])
        self.assertEqual(self.cache.bundle(LOCK, [self.a, self.b]), self.data)

    def test_symlink_hardlink_and_tampering_fail_closed(self):
        self.cache.acquire(LOCK, [self.a])
        blob = self.directory / ("wheel-" + self.a["sha256"])
        blob.write_bytes(b"x"*self.a["size"])
        self.expect_code("digest_mismatch", lambda: self.cache.bundle(LOCK, [self.a]))
        blob.unlink()
        outside = Path(self.tmp) / "outside"
        outside.write_bytes(self.data[self.a["filename"]])
        outside.chmod(0o600)
        for link in (lambda: blob.symlink_to(outside), lambda: os.link(outside, blob)):
            link()
            self.expect_code("cache_unsafe", lambda: self.cache.bundle(LOCK, [self.a]))
            self.expect_code("cache_unsafe", lambda: self.cache.acquire(LOCK, [self.a]))
            blob.unlink()
        category_alias = Path(self.tmp) / "alias"
        category_alias.symlink_to(self.directory.parent)
        self.expect_code("cache_unsafe", lambda: DevelopmentCache(category_alias / "project").bundle(LOCK, [self.a]))
        self.assertEqual(outside.read_bytes(), self.data[self.a["filename"]])

    def test_cache_quotas_include_prior_versions_and_approvals(self):
        self.cache.acquire(LOCK, [self.a])
        with patch.object(development_cache, "MAX_CACHE", self.a["size"]):
            self.expect_code("limit", lambda: self.cache.acquire(digest(b"other"), [self.b]))
        with patch.object(development_cache, "MAX_APPROVALS", 1):
            self.expect_code("limit", lambda: self.cache.acquire(digest(b"other"), [self.a]))
        self.assertEqual(self.cache.bundle(LOCK, [self.a]), {self.a["filename"]: self.data[self.a["filename"]]})
        self.assertEqual(len(self.requests), 1)
