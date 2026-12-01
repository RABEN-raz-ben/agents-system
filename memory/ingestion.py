"""Source admission and inert, project-scoped document extraction."""

from __future__ import annotations

import base64
from pathlib import PurePath
import re
import unicodedata

from execution.document_parser import (
    MAX_DOCUMENT_BYTES, MAX_LABEL, MAX_SECTION_BYTES, MAX_SECTIONS, MAX_TEXT_BYTES, InvalidDocument, parse_text,
)
from execution.protocol import ExecutionError, digest

_TEXT = {".txt": "text", ".md": "markdown", ".markdown": "markdown", ".csv": "csv"}
_BINARY = {".pdf": "pdf", ".docx": "docx"}
_SOURCE_SUFFIXES = frozenset((
    ".c", ".cc", ".cpp", ".css", ".go", ".h", ".hpp", ".html", ".java", ".js", ".json", ".jsx",
    ".kt", ".mjs", ".php", ".ps1", ".py", ".rb", ".rs", ".sh", ".sql", ".swift", ".toml", ".ts",
    ".tsx", ".vue", ".xml", ".yaml", ".yml",
))
_SOURCE_NAMES = {"dockerfile", "makefile", "procfile", "readme", "license", "copying", "authors", "changelog"}
_FRAME_SAFE = re.compile(r"[\x00-\x1f\x7f-\x9f/\\]")
_SENSITIVE = re.compile(r"(?:^|[._-])(?:secrets?|credentials?|passwords?|tokens?|private[_-]?key)(?:[._-]|$)")


def document_format(filename):
    if not isinstance(filename, str) or _FRAME_SAFE.search(filename):
        return None
    name = filename.casefold()
    suffix = PurePath(name).suffix
    if name.startswith(".") or _SENSITIVE.search(name):
        return None
    if name in _SOURCE_NAMES or suffix in _SOURCE_SUFFIXES:
        return "source"
    return _TEXT.get(suffix) or _BINARY.get(suffix)


def validate_extraction(value):
    if (type(value) is not dict or set(value) != {"sections", "truncated"}
            or type(value["truncated"]) is not bool or type(value["sections"]) is not list
            or not 1 <= len(value["sections"]) <= MAX_SECTIONS):
        raise ExecutionError("invalid_document", "Document extraction returned invalid evidence")
    size = 0
    for item in value["sections"]:
        if (type(item) is not dict or set(item) != {"label", "text"}
                or type(item["label"]) is not str or not 1 <= len(item["label"]) <= MAX_LABEL
                or _FRAME_SAFE.search(item["label"])
                or type(item["text"]) is not str):
            raise ExecutionError("invalid_document", "Document extraction returned invalid evidence")
        if len(item["text"]) > MAX_SECTION_BYTES:
            raise ExecutionError("limit", "Document extraction exceeds its text limit")
        if not item["text"].strip() or "\x00" in item["text"]:
            raise ExecutionError("invalid_document", "Document extraction returned invalid evidence")
        try:
            item["label"].encode("utf-8")
            length = len(item["text"].encode("utf-8"))
        except UnicodeError:
            raise ExecutionError("invalid_document", "Document extraction returned invalid Unicode") from None
        size += length
        if length > MAX_SECTION_BYTES or size > MAX_TEXT_BYTES:
            raise ExecutionError("limit", "Document extraction exceeds its text limit")
    return value


async def parse_document(filename, payload, broker, project):
    if not isinstance(filename, str) or len(filename) > 160:
        raise ExecutionError("invalid_document", "Use a supported document filename")
    title = unicodedata.normalize("NFC", filename)
    kind = document_format(title)
    try:
        name_bytes = len(title.encode("utf-8"))
    except UnicodeError:
        raise ExecutionError("invalid_document", "Use a supported document filename") from None
    if not kind or title != title.strip() or name_bytes > 160:
        raise ExecutionError("invalid_document", "Use a supported document filename without a path")
    if not isinstance(payload, bytes) or not 1 <= len(payload) <= MAX_DOCUMENT_BYTES:
        raise ExecutionError("limit", "Use a nonempty document up to 192 KiB")
    if kind in _BINARY.values():
        if broker is None:
            raise ExecutionError("parser_unavailable", "PDF and DOCX require the isolated execution broker")
        value = await broker.call(project, "knowledge.parse", {
            "format": kind, "input_b64": base64.b64encode(payload).decode("ascii"),
        })
    else:
        try:
            value = parse_text(payload, kind)
        except InvalidDocument as error:
            raise ExecutionError("invalid_document", str(error)) from error
    return {"title": title, "format": kind, "sha256": digest(payload), **validate_extraction(value)}
