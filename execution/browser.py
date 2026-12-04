"""Bounded browser requests for the host broker's networkless Chromium job."""

from __future__ import annotations

from pathlib import PurePosixPath
import re
from typing import Annotated, Literal
from urllib.parse import unquote, urlsplit

from pydantic import Field, ValidationError, field_validator, model_validator

from .delivery import MAX_SCREENSHOT_BYTES
from .protocol import ExecutionError, Strict, digest, source_path


_PNG = b"\x89PNG\r\n\x1a\n"
_ERRORS = Literal[
    "chromium_unavailable", "server_entry_missing", "server_unavailable", "browser_timeout",
    "browser_exited", "browser_output_limit", "browser_command_failed", "navigation_failed",
    "screenshot_limit", "browser_assertion_failed", "browser_runtime_error", "browser_isolation_required",
]


def _page_path(path):
    try:
        parts = urlsplit(path)
        decoded = unquote(parts.path, errors="strict")
        path.encode("utf-8")
    except (UnicodeError, ValueError):
        raise ValueError("Browser navigation requires a local URL path") from None
    if (parts.scheme or parts.netloc or parts.fragment or not path.startswith("/")
            or decoded.startswith("//") or "\\" in decoded
            or any(ord(char) < 32 or ord(char) == 127 for char in path + decoded)
            or any(part in {".", ".."} for part in decoded.split("/"))):
        raise ValueError("Browser navigation requires a local URL path")
    return path


class _SelectorAction(Strict):
    selector: Annotated[str, Field(min_length=1, max_length=160)]

    @field_validator("selector")
    @classmethod
    def valid_selector(cls, value):
        if not value.strip() or any(ord(char) < 32 or ord(char) == 127 for char in value):
            raise ValueError("Invalid browser selector")
        return value


class _Click(_SelectorAction):
    type: Literal["click"]


class _Text(_SelectorAction):
    type: Literal["fill", "expect_text", "expect_text_exact"]
    text: Annotated[str, Field(max_length=256)]

    @field_validator("text")
    @classmethod
    def valid_text(cls, value):
        if "\0" in value:
            raise ValueError("Invalid browser text")
        value.encode("utf-8")
        return value

    @model_validator(mode="after")
    def check_assertion(self):
        if self.type != "fill" and not self.text.strip():
            raise ValueError("A browser text assertion requires nonempty text")
        return self


class _Direction(Strict):
    type: Literal["expect_direction"]
    direction: Literal["rtl", "ltr"]


class _Label(_SelectorAction):
    type: Literal["expect_label"]
    text: Annotated[str, Field(min_length=1, max_length=256)]


class _Navigate(Strict):
    type: Literal["navigate"]
    path: Annotated[str, Field(min_length=1, max_length=240)]

    _local_path = field_validator("path")(_page_path)


Action = Annotated[_Click | _Text | _Navigate | _Direction | _Label, Field(discriminator="type")]


class BrowserCheck(Strict):
    server: Literal["static", "python", "node"] = "static"
    entry: Annotated[str, Field(min_length=1, max_length=120)] = "."
    path: Annotated[str, Field(min_length=1, max_length=240)] = "/"
    viewports: list[Annotated[int, Field(ge=320, le=1600)]] = Field(
        default_factory=lambda: [390, 1280], min_length=1, max_length=3)
    actions: list[Action] = Field(default_factory=list, max_length=8)
    require_responsive: bool = True

    _local_path = field_validator("path")(_page_path)

    @model_validator(mode="after")
    def valid_entry(self):
        if len(self.viewports) != len(set(self.viewports)):
            raise ValueError("Browser viewports must be distinct")
        if self.server == "static" and self.entry == ".":
            return self
        try:
            source_path(self.entry)
        except ExecutionError:
            raise ValueError("The browser entry must be inside the staged project") from None
        suffix = PurePosixPath(self.entry).suffix
        if ((self.server == "python" and suffix != ".py") or
                (self.server == "node" and suffix not in {".js", ".mjs", ".cjs"})):
            raise ValueError("The browser entry does not match its server profile")
        return self


class _BrowserAssertion(Strict):
    type: Literal["http_status", "click", "fill", "expect_text", "expect_text_exact", "navigate", "responsive",
                  "expect_direction", "expect_label"]
    passed: bool


class _Viewport(Strict):
    width: Annotated[int, Field(ge=320, le=1600)]
    height: Literal[800]
    document_width: Annotated[int, Field(ge=0)] | None
    status: Annotated[int, Field(ge=100, le=599)]
    checks: list[_BrowserAssertion] = Field(min_length=1, max_length=10)


class _Diagnostics(Strict):
    console_errors: Annotated[int, Field(ge=0)]
    uncaught_exceptions: Annotated[int, Field(ge=0)]
    network_failures: Annotated[int, Field(ge=0)]
    http_errors: Annotated[int, Field(ge=0)]


class _Report(Strict):
    diagnostics: _Diagnostics | None = None
    passed: bool
    viewports: list[_Viewport] = Field(max_length=3)
    error: _ERRORS | None
    screenshot: bool
    isolated_backend: bool


def check_browser(sandbox, snapshot, check, *, wheels=None, cancel=None, timeout=35):
    """Return actual observations and a PNG read from the isolated command scratch area."""
    if not isinstance(check, BrowserCheck):
        raise TypeError("Expected validated browser arguments")
    if wheels is not None and check.server != "python":
        raise ValueError("Approved wheels can only be attached to a Python browser scenario")
    options = {"wheels": wheels} if wheels is not None else {}
    result = sandbox.run(snapshot, ("browser", check.model_dump_json()), artifacts=("preview.png",),
                         timeout=timeout, cancel=cancel, **options)
    failure = {"passed": False, "viewports": [], "error": "invalid_browser_receipt",
               "duration_ms": result.duration_ms, "screenshot_sha256": None,
               "isolated_backend": False}
    if result.exit_code != 0:
        error = "browser_sandbox_failed"
        if getattr(result, "failure_stage", None) == "dependency_install":
            error = "dependency_install_failed"
        return {**failure, "error": error}, None
    try:
        report = _Report.model_validate_json(result.stdout)
    except ValidationError:
        return failure, None
    bitmap = result.artifacts.get("preview.png")
    if bitmap is not None and (not bitmap.startswith(_PNG) or len(bitmap) > MAX_SCREENSHOT_BYTES):
        return failure, None
    widths = [row.width for row in report.viewports]
    types = ["http_status", *(step.type for step in check.actions),
             *(["responsive"] if check.require_responsive else [])]
    if (widths != check.viewports[:len(widths)] or (bitmap is not None) != report.screenshot
            or (report.screenshot and report.isolated_backend != (check.server != "static"))
            or any([item.type for item in row.checks] != types
                   or row.checks[0].passed != (200 <= row.status < 400)
                   or (check.require_responsive and row.checks[-1].passed != (
                       row.document_width is not None and row.document_width <= row.width + 1))
                   for row in report.viewports)
            or report.passed and report.diagnostics and report.diagnostics.uncaught_exceptions > 0
            or report.passed and (report.error is not None or bitmap is None or widths != check.viewports
                                  or not all(item.passed for row in report.viewports for item in row.checks))
            or not report.passed and report.error is None):
        return failure, None
    receipt = {**report.model_dump(exclude={"screenshot"}), "duration_ms": result.duration_ms,
               "screenshot_sha256": digest(bitmap) if bitmap is not None else None}
    if not report.passed and check.server != "static" and result.stderr:
        receipt["backend_log_excerpt"] = result.stderr[-1500:]
    return receipt, bitmap
