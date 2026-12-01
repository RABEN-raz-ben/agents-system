"""Bounded document extraction. Binary inputs enter this driver only in the OCI broker."""

from __future__ import annotations

import csv
from io import BytesIO, StringIO
import json
from pathlib import Path, PurePosixPath
import re
import resource
import stat
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile

MAX_DOCUMENT_BYTES = 192 * 1024
MAX_TEXT_BYTES = 48 * 1024
MAX_SECTION_BYTES = 4800
MAX_SECTIONS = 32
MAX_LABEL = 120
INPUT_NAME = "document.bin"
OUTPUT_NAME = "parsed-document.json"
DRIVER_NAME = "relay_document_parser.py"
PARSER_UNAVAILABLE = 12
_MAX_PAGES = 24
_MAX_ARCHIVE_BYTES = 2 * 1024 * 1024
_MAX_XML_BYTES = 512 * 1024
_MAX_INTERMEDIATE = 1024 * 1024
_PDFTOTEXT = "/usr/bin/pdftotext"
_WORD_NS = {
    "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
    "http://purl.oclc.org/ooxml/wordprocessingml/main",
}
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


class InvalidDocument(ValueError):
    pass


class ParserUnavailable(RuntimeError):
    pass


def _clean(text):
    return _CONTROL.sub("", text.replace("\r\n", "\n").replace("\r", "\n"))


def _segments(text):
    remaining = text.encode("utf-8")
    while remaining:
        piece = remaining[:MAX_SECTION_BYTES].decode("utf-8", errors="ignore")
        size = len(piece.encode("utf-8"))
        yield piece, size
        remaining = remaining[size:]


def _numbered(units, label):
    sections = []
    parts = []
    first = last = size = total = 0

    def finish():
        if parts:
            sections.append({"label": label(first, last), "text": "\n".join(parts)})

    for line, value in units:
        for piece, length in _segments(_clean(value).strip("\n") or "\n"):
            if parts and size + 1 + length > MAX_SECTION_BYTES:
                finish()
                parts, size = [], 0
            separator = int(bool(parts))
            if len(sections) >= MAX_SECTIONS or total + separator + length > MAX_TEXT_BYTES:
                finish()
                return _result(sections, True)
            if not parts:
                first = line
            last = line
            parts.append("" if piece == "\n" else piece)
            size += separator + length
            total += separator + length
    finish()
    return _result(sections, False)


def _result(sections, truncated):
    sections = [section for section in sections if section["text"].strip()]
    if not sections:
        raise InvalidDocument("No extractable text was found")
    return {"sections": sections, "truncated": truncated}


def _range_label(name):
    return lambda first, last: f"{name} {first}" if first == last else f"{name} {first}–{last}"


def _strict_text(data):
    if not data or len(data) > MAX_DOCUMENT_BYTES:
        raise InvalidDocument("The document exceeds the input limit or is empty")
    try:
        if b"\x00" in data:
            raise UnicodeError
        return data.decode("utf-8-sig")
    except UnicodeError:
        raise InvalidDocument("Use a UTF-8 text file") from None


def _table_rows(reader, header_context):
    first = None
    for position, row in enumerate(reader, 1):
        line = " | ".join(json.dumps(cell, ensure_ascii=False) for cell in row)
        if position == 1 and header_context and 1 < len(row) <= 16 and len(line) <= 160 and all(row):
            first = (len(row), line)
        elif first is not None and len(row) == first[0]:
            # An undeclared CSV header is simply the first record. Relabeling it
            # as units or headings would turn a data row into invented metadata.
            line = f"[{header_context}: {first[1]}]\n{line}"
        yield position, line


def parse_text(data, kind, *, header_context=None):
    text = _strict_text(data)
    if kind in {"csv", "tsv"}:
        # Record fields as inert text. JSON escaping within a cell keeps row boundaries visible.
        try:
            reader = csv.reader(StringIO(text, newline=""), strict=True, delimiter="," if kind == "csv" else "\t")
            return _numbered(_table_rows(reader, header_context), _range_label("Rows"))
        except csv.Error:
            raise InvalidDocument("Invalid CSV records") from None
    if kind not in {"text", "markdown", "source"}:
        raise InvalidDocument("Unsupported text document type")
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    return _numbered(enumerate(lines, 1), _range_label("Lines"))


def _archive_xml(data):
    try:
        with zipfile.ZipFile(BytesIO(data)) as package:
            members = package.infolist()
            if not 1 <= len(members) <= 128:
                raise InvalidDocument("DOCX archive contains too many entries")
            names = set()
            expanded = 0
            for entry in members:
                name = entry.filename.removesuffix("/")
                path = PurePosixPath(name)
                kind = stat.S_IFMT(entry.external_attr >> 16)
                expanded += entry.file_size
                if (not name or path.is_absolute() or path.as_posix() != name or "\\" in name
                        or ":" in name or len(name) > 240 or any(part in {".", ".."} for part in path.parts)
                        or name.casefold() in names or entry.flag_bits & 1
                        or kind not in {0, stat.S_IFREG, stat.S_IFDIR} or expanded > _MAX_ARCHIVE_BYTES
                        or entry.compress_type not in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}
                        or entry.file_size > max(128 * 1024, entry.compress_size * 200)):
                    raise InvalidDocument("DOCX archive exceeds safety limits")
                names.add(name.casefold())
            with package.open("word/document.xml") as body:
                xml = body.read(_MAX_XML_BYTES + 1)
    except (KeyError, OSError, RuntimeError, NotImplementedError, zipfile.BadZipFile):
        raise InvalidDocument("Invalid DOCX archive") from None
    if len(xml) > _MAX_XML_BYTES:
        raise InvalidDocument("DOCX text XML exceeds the extraction limit")
    try:
        text = xml.decode("utf-8-sig")
    except UnicodeError:
        raise InvalidDocument("DOCX must contain UTF-8 document XML") from None
    if re.search(r"<!\s*(?:DOCTYPE|ENTITY)\b", text, re.IGNORECASE):
        raise InvalidDocument("DOCX declarations are outside the XML profile")
    try:
        return ET.fromstring(text)
    except ET.ParseError:
        raise InvalidDocument("Invalid DOCX text XML") from None


def parse_docx(data):
    if not data.startswith(b"PK\x03\x04"):
        raise InvalidDocument("Invalid DOCX signature")
    root = _archive_xml(data)
    namespace = root.tag.removeprefix("{").split("}", 1)[0]
    prefix = "{" + namespace + "}"
    if namespace not in _WORD_NS or root.tag != prefix + "document":
        raise InvalidDocument("Invalid Word document root")
    body = root.find(prefix + "body")
    if body is None:
        raise InvalidDocument("DOCX body is missing")
    text_tag = prefix + "t"
    separators = {prefix + "tab": "\t", prefix + "br": "\n"}
    paragraphs = ("".join((node.text or "") if node.tag == text_tag else separators.get(node.tag, "")
                          for node in paragraph.iter()) for paragraph in body.iter(prefix + "p"))
    return _numbered(enumerate(paragraphs, 1), _range_label("Paragraphs"))


def parse_pdf(path, intermediate):
    with path.open("rb") as source:
        if source.read(5) != b"%PDF-":
            raise InvalidDocument("Invalid PDF signature")
    command = (
        _PDFTOTEXT, "-q", "-enc", "UTF-8", "-f", "1", "-l", str(_MAX_PAGES + 1),
        str(path), str(intermediate),
    )
    try:
        result = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, timeout=10, check=False)
    except FileNotFoundError:
        raise ParserUnavailable("This execution image does not include Poppler") from None
    except subprocess.TimeoutExpired:
        raise InvalidDocument("PDF extraction exceeded its deadline") from None
    if result.returncode:
        raise InvalidDocument("PDF text could not be extracted")
    with intermediate.open("rb") as output:
        data = output.read(_MAX_INTERMEDIATE + 1)
    if len(data) > _MAX_INTERMEDIATE:
        raise InvalidDocument("PDF text exceeds the intermediate limit")
    pages = data.decode("utf-8").removesuffix("\f").split("\f")
    result = _numbered(enumerate(pages[:_MAX_PAGES], 1), _range_label("Pages"))
    result["truncated"] |= len(pages) > _MAX_PAGES
    return result


def main():
    if len(sys.argv) != 2 or sys.argv[1] not in {"docx", "pdf"}:
        return 2
    filename = Path(INPUT_NAME)
    if not 0 < filename.stat().st_size <= MAX_DOCUMENT_BYTES:
        return 2
    resource.setrlimit(resource.RLIMIT_FSIZE, (_MAX_INTERMEDIATE, _MAX_INTERMEDIATE))
    try:
        result = (parse_docx(filename.read_bytes()) if sys.argv[1] == "docx"
                  else parse_pdf(filename, Path("pdf-extraction.txt")))
        Path(OUTPUT_NAME).write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    except ParserUnavailable:
        return PARSER_UNAVAILABLE
    except (InvalidDocument, OSError, UnicodeError, RecursionError):
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
