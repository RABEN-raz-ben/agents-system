"""Typed broker handlers for document isolation and revision-bound repo indexing."""

from __future__ import annotations

import base64
import json
from pathlib import Path, PurePosixPath
from typing import Annotated, Literal

from pydantic import Field

from memory.ingestion import document_format, validate_extraction

from .document_parser import DRIVER_NAME, INPUT_NAME, MAX_DOCUMENT_BYTES, OUTPUT_NAME, PARSER_UNAVAILABLE
from .protocol import ExecutionError, Strict, digest, fingerprint, source_path

REPOSITORY_BATCH_SIZE = 6
REPOSITORY_PREVIEW_BYTES = 12 * 1024
_INDEX_EXCLUDED = {"build", "dist", "coverage", "migrations-cache", "target"}


class DocumentRequest(Strict):
    format: Literal["pdf", "docx"]
    input_b64: Annotated[str, Field(min_length=4, max_length=4 * ((MAX_DOCUMENT_BYTES + 2) // 3))]


class RepositoryScan(Strict):
    worktree: str | None = None
    revision: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")] | None = None
    paths: Annotated[list[str], Field(min_length=1, max_length=REPOSITORY_BATCH_SIZE)] | None = None


def parse_isolated(sandbox, arguments, cancel):
    value = DocumentRequest.model_validate(arguments)
    try:
        payload = base64.b64decode(value.input_b64, validate=True)
    except ValueError:
        raise ExecutionError("invalid_document", "Invalid document encoding") from None
    signature = b"%PDF-" if value.format == "pdf" else b"PK\x03\x04"
    if not payload.startswith(signature) or len(payload) > MAX_DOCUMENT_BYTES:
        raise ExecutionError("invalid_document", "The document does not match the selected format or size")
    driver = Path(__file__).with_name("document_parser.py").read_bytes()
    result = sandbox.run({INPUT_NAME: payload, DRIVER_NAME: driver}, ("document-parser", value.format),
                         artifacts=(OUTPUT_NAME,), timeout=22, cancel=cancel)
    if result.exit_code == PARSER_UNAVAILABLE:
        raise ExecutionError("parser_unavailable", "Use an execution image with Poppler for PDF extraction")
    if result.exit_code:
        raise ExecutionError("invalid_document", "The isolated parser could not extract supported text")
    try:
        output = result.artifacts[OUTPUT_NAME]
        if len(output) > 128 * 1024:
            raise ValueError("Too much parser output")
        return validate_extraction(json.loads(output))
    except (KeyError, ValueError, TypeError, RecursionError):
        raise ExecutionError("invalid_document", "Invalid isolated parser response") from None


def _preview(data):
    return data[:REPOSITORY_PREVIEW_BYTES].decode("utf-8", errors="ignore")


def _indexable(path, data):
    parts = PurePosixPath(path).parts
    return (all(part.casefold() not in _INDEX_EXCLUDED and not part.startswith(".") for part in parts)
            and document_format(parts[-1]) in {"text", "markdown", "source", "csv"}
            and bool(_preview(data).strip()))


def scan_repository(workspace, arguments):
    scan = RepositoryScan.model_validate(arguments)
    if (scan.paths is None) != (scan.revision is None):
        raise ExecutionError("invalid_arguments", "Repository batches require the manifest revision and paths")
    snapshot = {path: data for path, data in workspace.snapshot(worktree=scan.worktree).items() if _indexable(path, data)}
    revision = fingerprint(snapshot)
    if scan.paths is None:
        files = [{"path": path, "sha256": digest(data), "size": len(data)} for path, data in sorted(snapshot.items())]
    else:
        if revision != scan.revision:
            raise ExecutionError("conflict", "The repository changed during indexing")
        paths = [source_path(path) for path in scan.paths]
        if len(set(paths)) != len(paths) or any(path not in snapshot for path in paths):
            raise ExecutionError("invalid_path", "The requested path is outside the reviewed repository manifest")
        files = []
        for path in paths:
            data = snapshot[path]
            files.append({"path": path, "sha256": digest(data), "size": len(data),
                          "content": _preview(data),
                          "truncated": len(data) > REPOSITORY_PREVIEW_BYTES})
    return {"revision": revision, "files": files}
