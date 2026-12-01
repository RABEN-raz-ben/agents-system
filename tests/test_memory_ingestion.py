"""Memory intake, reviewed broker jobs and revision-bound repository reads."""

import asyncio
import base64
from pathlib import Path
import hashlib
import io
import json
import os
import secrets
import shutil
import stat
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch
import zipfile

import httpx

from execution.broker import Broker, UnixBroker
from execution.document_parser import (
    DRIVER_NAME, INPUT_NAME, MAX_DOCUMENT_BYTES, MAX_TEXT_BYTES, OUTPUT_NAME, InvalidDocument,
    parse_docx, parse_pdf,
)
from execution.protocol import ExecutionError, FRAME_LIMIT, encode
from execution.sandbox import ContainerSandbox
from memory.ingestion import parse_document

_WORD = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def docx_bytes(text="מערכת בדיקה · Deployment contract", *, declaration="", extra=None):
    package = io.BytesIO()
    with zipfile.ZipFile(package, "w", compression=zipfile.ZIP_DEFLATED) as docx:
        docx.writestr("[Content_Types].xml", (
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Override PartName="/word/document.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
            '</Types>'
        ))
        docx.writestr("_rels/.rels", (
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
            'relationships/officeDocument" Target="word/document.xml"/></Relationships>'
        ))
        docx.writestr("word/document.xml", (
            f'{declaration}<w:document xmlns:w="{_WORD}"><w:body><w:p><w:r>'
            f'<w:t>{text}</w:t></w:r></w:p></w:body></w:document>'
        ).encode())
        if extra:
            docx.writestr(*extra)
    return package.getvalue()


def pdf_bytes():
    stream = b"BT /F1 14 Tf 72 650 Td (Retain verified project decisions) Tj ET"
    objects = (
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    )
    pdf = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, value in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf.extend(f"{number} 0 obj\n".encode() + value + b"\nendobj\n")
    xref = len(pdf)
    pdf.extend(f"xref\n0 {len(offsets) + 1}\n0000000000 65535 f \n".encode())
    for position in offsets:
        pdf.extend(f"{position:010} 00000 n \n".encode())
    pdf.extend(f"trailer\n<< /Size {len(offsets) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return bytes(pdf)


def encoded(kind, payload):
    return {"format": kind, "input_b64": base64.b64encode(payload).decode("ascii")}


class IntakeTests(unittest.IsolatedAsyncioTestCase):
    async def test_utf8_markdown_and_project_files_preserve_exact_source(self):
        content = "# החלטה\n\nUse Python and keep PostgreSQL out of the prototype.\n".encode()
        artifact = await parse_document("החלטה.md", content, None, "alpha")
        self.assertEqual(artifact["format"], "markdown")
        self.assertEqual(artifact["title"], "החלטה.md")
        self.assertEqual(artifact["sha256"], hashlib.sha256(content).hexdigest())
        self.assertIn("החלטה\n\nUse Python", artifact["sections"][0]["text"])
        self.assertFalse(artifact["truncated"])
        script = await parse_document("Makefile", b"build:\n\tmake tools\n", None, "alpha")
        self.assertEqual(script["format"], "source")
        self.assertIn("\tmake tools", script["sections"][0]["text"])

    async def test_csv_records_and_formula_text_stay_inert(self):
        result = await parse_document("inventory.csv", b'item,value\r\n"two\nlines","=2+2"\r\n', None, "alpha")
        self.assertIn('Rows 1–2', result["sections"][0]["label"])
        self.assertIn('"two\\nlines" | "=2+2"', result["sections"][0]["text"])
        with self.assertRaisesRegex(ExecutionError, "Invalid CSV"):
            await parse_document("bad.csv", b'"unterminated', None, "alpha")

    async def test_admission_denies_outside_filenames_non_utf8_and_oversize(self):
        for name in ("../notes.md", "/etc/hosts", "C:\\note.txt", ".env.example", "private-key.json", "shell.exe",
                     "\ud800.txt"):
            with self.subTest(name=name), self.assertRaises(ExecutionError):
                await parse_document(name, b"content", None, "alpha")
        with self.assertRaisesRegex(ExecutionError, "UTF-8"):
            await parse_document("bad.txt", b"text\x00", None, "alpha")
        with self.assertRaisesRegex(ExecutionError, "192 KiB"):
            await parse_document("large.txt", b"x" * (MAX_DOCUMENT_BYTES + 1), None, "alpha")
        proposal = await parse_document("long.txt", ("אבג " * 22_000).encode(), None, "alpha")
        self.assertTrue(proposal["truncated"])
        self.assertLessEqual(sum(len(section["text"].encode()) for section in proposal["sections"]), MAX_TEXT_BYTES)

    async def test_binary_intake_requires_typed_isolated_broker_and_validates_response(self):
        binary = docx_bytes()
        with self.assertRaisesRegex(ExecutionError, "isolated execution broker"):
            await parse_document("report.docx", binary, None, "alpha")
        broker = SimpleNamespace(call=AsyncMock(return_value={
            "sections": [{"label": "Paragraph 1", "text": "Reviewed API boundary"}], "truncated": False,
        }))
        record = await parse_document("report.docx", binary, broker, "alpha")
        self.assertEqual(record["format"], "docx")
        broker.call.assert_awaited_once_with("alpha", "knowledge.parse", encoded("docx", binary))
        broker.call.return_value = {"sections": [{"label": "", "text": "leaked"}], "truncated": False}
        with self.assertRaises(ExecutionError):
            await parse_document("report.docx", binary, broker, "alpha")


class DriverTests(unittest.TestCase):
    def test_docx_extracts_text_and_blocks_unapproved_archive_structure(self):
        self.assertIn("מערכת בדיקה", parse_docx(docx_bytes())["sections"][0]["text"])
        attacks = [
            docx_bytes(extra=("../stay-out.txt", b"outside")),
            docx_bytes(declaration='<!DOCTYPE w:document [<!ENTITY rule "amplification">]>', text="&rule;"),
            docx_bytes(extra=("word/excess.xml", b"x" * (2 * 1024 * 1024))),
        ]
        link = zipfile.ZipInfo("word/link.txt")
        link.create_system = 3
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        attacks.append(docx_bytes(extra=(link, b"/owner/outside")))
        for payload in attacks:
            with self.subTest(size=len(payload)), self.assertRaises(InvalidDocument):
                parse_docx(payload)

    @unittest.skipUnless(shutil.which("pdftotext"), "Local Poppler is optional for the authored fixture")
    def test_local_poppler_extracts_authored_pdf_fixture(self):
        with TemporaryDirectory() as directory, patch("execution.document_parser._PDFTOTEXT", shutil.which("pdftotext")):
            source = Path(directory) / "fixture.pdf"
            source.write_bytes(pdf_bytes())
            result = parse_pdf(source, source.parent / "extracted.txt")
        self.assertIn("Retain verified project decisions", result["sections"][0]["text"])
        self.assertEqual(result["sections"][0]["label"], "Pages 1")

    def test_parser_only_runs_trusted_fixed_arguments_after_validation(self):
        class SandboxFixture:
            def run(self, snapshot, argv, *, artifacts, timeout, cancel):
                if argv != ("document-parser", "docx") or artifacts != (OUTPUT_NAME,) or timeout != 22:
                    raise AssertionError("Unexpected document parser profile")
                if set(snapshot) != {INPUT_NAME, DRIVER_NAME}:
                    raise AssertionError("Unexpected document input files")
                return SimpleNamespace(exit_code=0, artifacts={
                    OUTPUT_NAME: json.dumps(parse_docx(snapshot[INPUT_NAME])).encode(),
                })

        with TemporaryDirectory() as directory:
            service = Broker(directory, SandboxFixture(), None)
            parsed = service.dispatch("alpha", "knowledge.parse", encoded("docx", docx_bytes()))
            self.assertIn("Deployment contract", parsed["sections"][0]["text"])
            with self.assertRaisesRegex(ExecutionError, "dedicated typed"):
                service.dispatch("alpha", "terminal.run", {"argv": ["document-parser", "docx"]})
            with self.assertRaisesRegex(ExecutionError, "selected format"):
                service.dispatch("alpha", "knowledge.parse", encoded("pdf", docx_bytes()))


class RepositoryTests(unittest.TestCase):
    def test_project_isolation_filters_and_stale_manifest_denial(self):
        with TemporaryDirectory() as directory:
            service = Broker(directory, None, None)
            service.dispatch("alpha", "files.import", {"files": {
                "README.md": "Alpha requirements\n", ".env.example": "example-key=value",
                "src/config.toml": "max_pages=12\n", "src/deploy-token.json": "token fixture",
                "dist/build.js": "machine generated", "src/__init__.py": "  \n",
            }})
            service.dispatch("beta", "files.import", {"files": {"README.md": "Beta project only"}})
            manifest = service.dispatch("alpha", "knowledge.scan", {})
            revision = manifest["revision"]
            self.assertEqual([row["path"] for row in manifest["files"]], ["README.md", "src/config.toml"])
            read = {"revision": revision, "paths": ["README.md", "src/config.toml"]}
            snippets = service.dispatch("alpha", "knowledge.scan", read)["files"]
            self.assertEqual(snippets[0]["content"], "Alpha requirements\n")
            self.assertFalse(snippets[0]["truncated"])
            with self.assertRaisesRegex(ExecutionError, "changed"):
                service.dispatch("beta", "knowledge.scan", read)
            with self.assertRaisesRegex(ExecutionError, "outside"):
                service.dispatch("alpha", "knowledge.scan", {"revision": revision, "paths": [".env.example"]})
            service.dispatch("alpha", "files.write", {
                "path": "README.md", "expected_sha256": snippets[0]["sha256"], "content": "New requirements",
            })
            with self.assertRaisesRegex(ExecutionError, "changed"):
                service.dispatch("alpha", "knowledge.scan", read)

    def test_long_multibyte_file_previews_stay_valid_and_fit_broker_frame(self):
        with TemporaryDirectory() as directory:
            service = Broker(directory, None, None)
            paths = [f"src/file{index}.txt" for index in range(6)]
            text = "\x01" + ("א" * 8192)
            service.dispatch("alpha", "files.import", {"files": dict.fromkeys(paths, text)})
            manifest = service.dispatch("alpha", "knowledge.scan", {})
            page = service.dispatch("alpha", "knowledge.scan", {"revision": manifest["revision"], "paths": paths})
            self.assertTrue(all(row["truncated"] and text.startswith(row["content"]) for row in page["files"]))
            self.assertTrue(encode({"version": 1, "result": page}).endswith(b"\n"))


@unittest.skipUnless(os.environ.get("RELAY_TEST_PARSER_IMAGE"), "Opt in to a preinstalled immutable OCI parser image")
class OCIParserAcceptance(unittest.IsolatedAsyncioTestCase):
    async def _extract(self, filename, data):
        from backend.app import create_app

        image = os.environ["RELAY_TEST_PARSER_IMAGE"]
        engine = os.getenv("RELAY_TEST_PARSER_ENGINE", "docker")
        with TemporaryDirectory(prefix="relay-parser-", dir="/tmp") as directory:
            root = Path(directory)
            socket = root / "relay.sock"
            sandbox = ContainerSandbox(image=image, engine=engine, socket_path=os.getenv("RELAY_TEST_DOCKER_SOCKET"))
            service = UnixBroker(Broker(root / "runtime", sandbox, None))
            listener = await asyncio.start_unix_server(service.handle, str(socket), limit=FRAME_LIMIT)
            keys = {role + "_TOKEN": secrets.token_urlsafe(32) for role in ("ADMIN", "OPERATOR", "VIEWER")}
            app = create_app({**keys, "DATA_DIR": str(root / "state"), "MODEL_PROVIDER": "mock",
                              "RELAY_EXECUTION_SOCKET": str(socket)})
            base = "/api/projects/default/memory"
            try:
                async with listener, app.router.lifespan_context(app):
                    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://relay.test",
                                                 headers={"Authorization": "Bearer " + keys["OPERATOR_TOKEN"]}) as client:
                        reply = await client.post(base + "/ingest", json={
                            "filename": filename, "content_base64": base64.b64encode(data).decode("ascii"),
                        })
                        self.assertEqual(reply.status_code, 201, reply.text)
                        creation = reply.json()
                        self.assertEqual(creation["trust"], "untrusted")
                        self.assertEqual(creation["source"]["sha256"], hashlib.sha256(data).hexdigest())
                        detail = await client.get(base + "/" + creation["id"])
                        self.assertEqual(detail.status_code, 200, detail.text)
                        return detail.json()
            finally:
                await service.shutdown()

    async def test_docx_in_real_broker_sandbox(self):
        receipt = await self._extract("design.docx", docx_bytes())
        self.assertIn("מערכת בדיקה", receipt["content"])

    async def test_pdf_in_real_broker_sandbox(self):
        receipt = await self._extract("decisions.pdf", pdf_bytes())
        self.assertIn("Retain verified project decisions", receipt["content"])
