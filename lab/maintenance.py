"""Public, opt-in release and dependency evidence for the separate Relay lab."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
import re
from types import MappingProxyType
from urllib.parse import urlencode

from integrations.net import NetworkDenied, NetworkUnavailable, PublicHTTP


@dataclass(frozen=True)
class Feed:
    kind: str
    url: str
    host: str
    author: str | None = None


_MODEL_LIMIT = 8
_ADVISORY_LIMIT = 8
_RESPONSE_LIMIT = 196_608
_MODEL_HOST = "huggingface.co"
_ADVISORY_HOST = "api.github.com"
_MODELS = ("cardData", "createdAt", "disabled", "evalResults", "gated", "gguf", "lastModified", "library_name",
           "model-index", "pipeline_tag", "private", "safetensors", "sha", "tags")
_PACKAGES = ("fastapi", "httpcore", "httpx", "pydantic", "starlette", "uvicorn")
_PACKAGE_SET = frozenset(_PACKAGES)
_MODEL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,95}/[A-Za-z0-9][A-Za-z0-9._-]{0,95}\Z")
_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.+-]{0,63}\Z")
_SHA = re.compile(r"[A-Fa-f0-9]{40,64}\Z")
_ADVISORY_ID = re.compile(r"GHSA-(?:[a-z0-9]{4}-){2}[a-z0-9]{4}\Z")
_CVE = re.compile(r"CVE-[0-9]{4}-[0-9]{4,10}\Z")
_DTYPES = {"I8": 1, "U8": 1, "BOOL": 1, "F8_E4M3": 1, "F8_E5M2": 1, "F16": 2, "BF16": 2,
           "I16": 2, "U16": 2, "F32": 4, "I32": 4, "U32": 4, "F64": 8, "I64": 8, "U64": 8}
_SEVERITIES = frozenset({"low", "medium", "moderate", "high", "critical", "unknown"})
_API_VERSION = "2022-11-28"


def _model_feed(author, query):
    params = [("author", author), ("search", query), ("sort", "createdAt"), ("direction", "-1"),
              ("limit", str(_MODEL_LIMIT)), *(("expand[]", key) for key in _MODELS)]
    return Feed("model", "https://huggingface.co/api/models?" + urlencode(params), _MODEL_HOST, author)


def _advisory_feed():
    params = {"type": "reviewed", "ecosystem": "pip", "affects": ",".join(_PACKAGES),
              "sort": "updated", "direction": "desc", "per_page": str(_ADVISORY_LIMIT)}
    return Feed("advisory", "https://api.github.com/advisories?" + urlencode(params), _ADVISORY_HOST)


MAINTENANCE_SOURCES = MappingProxyType({
    "hf-qwen-embeddings": _model_feed("Qwen", "Embedding"),
    "hf-baai-embeddings": _model_feed("BAAI", "bge"),
    "github-relay-dependencies": _advisory_feed(),
    "github-ruff-project": Feed("tool", "https://api.github.com/repos/astral-sh/ruff", _ADVISORY_HOST),
    "github-ruff-release": Feed("tool", "https://api.github.com/repos/astral-sh/ruff/releases/latest", _ADVISORY_HOST),
})


def source_catalog():
    return [{"id": key, "kind": feed.kind, "url": feed.url} for key, feed in MAINTENANCE_SOURCES.items()]


def _text(value, limit):
    if type(value) is not str:
        return None
    clean = "".join(char for char in value if ord(char) >= 32 and ord(char) != 127)
    # Encoding can still fail when a source emits a JSON-escaped unpaired surrogate.
    return clean.encode("utf-8", "replace")[:limit].decode("utf-8", "ignore").strip() or None


def _token(value, pattern=_TOKEN):
    return value if type(value) is str and pattern.fullmatch(value) else None


def _timestamp(value):
    if type(value) is not str or len(value) > 48:
        return None
    try:
        result = datetime.fromisoformat(value)
        return result.astimezone(timezone.utc).isoformat(timespec="seconds") if result.tzinfo else None
    except (ValueError, OverflowError):
        return None


def _number(value, low, high):
    if type(value) in {int, float} and low <= value <= high:
        return value
    return None


def _card(row):
    return row["cardData"] if type(row.get("cardData")) is dict else {}


def _license(metadata, tags):
    license = metadata.get("license")
    choices = license if type(license) is list else [license]
    licenses = list(dict.fromkeys(item for item in choices[:8] if _token(item)))
    if not licenses:
        licenses = list(dict.fromkeys(item[8:] for item in tags if item.startswith("license:") and _token(item[8:])))
    return licenses[:8]


def _hardware(metadata, row):
    tensors = row.get("safetensors")
    total = None
    weight_bytes = None
    if type(tensors) is dict:
        total = _number(tensors.get("total"), 1, 2_000_000_000_000)
        values = tensors.get("parameters")
        if (type(values) is dict and values and len(values) <= len(_DTYPES)
                and all(key in _DTYPES and type(count) is int and 1 <= count <= 2_000_000_000_000
                        for key, count in values.items())):
            parameter_count = sum(values.values())
            if (total is None or total == parameter_count) and parameter_count <= 2_000_000_000_000:
                total = parameter_count
                weight_bytes = sum(_DTYPES[key] * count for key, count in values.items())
    # Report explicit publisher fields when available and leave empty requirements unknown.
    hardware = metadata.get("hardware")
    hardware = hardware if type(hardware) is dict else {}
    ram = _number(hardware.get("min_ram_gb"), 0.1, 8192)
    vram = _number(hardware.get("min_vram_gb"), 0, 8192)
    return {
        "parameter_count": total, "tensor_bytes_from_reported_dtypes": weight_bytes,
        "publisher_min_ram_gb": ram, "publisher_min_vram_gb": vram,
        "requirements": "publisher_reported" if ram is not None or vram is not None else "unreported",
        "relay_capacity": "requires_local_measurement",
    }


def _benchmark_value(value):
    if type(value) in {int, float} and -1_000_000 <= value <= 1_000_000:
        return value
    return _text(value, 96)


def _evaluations(metadata, row):
    result = []
    expanded = row.get("evalResults")
    if type(expanded) is list:
        for entry in expanded[:12]:
            if type(entry) is not dict:
                continue
            metric = _text(entry.get("metric_name") or entry.get("metric_type") or entry.get("metric"), 100)
            value = _benchmark_value(entry.get("metric_value", entry.get("value")))
            if metric is not None and value is not None:
                result.append({"metric": metric, "value": value, "reported_by": "hub_api",
                               "dataset": _text(entry.get("dataset_name") or entry.get("dataset_type"), 120)})
    indices = metadata.get("model-index", row.get("model-index"))
    if type(indices) is list:
        for index in indices[:3]:
            items = index.get("results") if type(index) is dict else None
            if type(items) is not list:
                continue
            for item in items[:6]:
                if type(item) is not dict or type(item.get("metrics")) is not list:
                    continue
                dataset = item.get("dataset")
                dataset_name = _text(dataset.get("name") or dataset.get("type"), 120) if type(dataset) is dict else None
                for entry in item["metrics"][:4]:
                    if type(entry) is not dict:
                        continue
                    metric = _text(entry.get("type") or entry.get("name"), 100)
                    value = _benchmark_value(entry.get("value"))
                    if metric is not None and value is not None:
                        result.append({"metric": metric, "value": value, "reported_by": "model_card",
                                       "dataset": dataset_name})
    return result[:8]


def _model_rows(payload, author):
    rows = []
    seen = set()
    for row in payload[:_MODEL_LIMIT]:
        if type(row) is not dict or row.get("private") is True or row.get("disabled") is True:
            continue
        name = _token(row.get("id") or row.get("modelId"), _MODEL_NAME)
        if name is None or name.split("/", 1)[0].casefold() != author.casefold() or name in seen:
            continue
        seen.add(name)
        metadata = _card(row)
        tags = row.get("tags", [])
        tags = [tag for tag in tags[:100] if type(tag) is str and len(tag) <= 80] if type(tags) is list else []
        variants = []
        if type(row.get("safetensors")) is dict or "safetensors" in tags:
            variants.append("safetensors")
        if type(row.get("gguf")) is dict or "gguf" in tags:
            variants.append("gguf")
        rows.append({
            "id": name, "url": "https://huggingface.co/" + name, "revision": _token(row.get("sha"), _SHA),
            "created_at": _timestamp(row.get("createdAt")), "updated_at": _timestamp(row.get("lastModified")),
            "licenses": _license(metadata, tags), "hardware": _hardware(metadata, row),
            "compatibility": {"formats": variants, "library": _token(row.get("library_name") or metadata.get("library_name")),
                              "task": _token(row.get("pipeline_tag") or metadata.get("pipeline_tag")),
                              "gated": row.get("gated") in (True, "auto", "manual"), "relay_verified": False},
            "reported_evaluations": _evaluations(metadata, row),
        })
    return rows


def _advisory_rows(payload):
    rows = []
    seen = set()
    for row in payload[:_ADVISORY_LIMIT]:
        if type(row) is not dict or row.get("type") not in (None, "reviewed"):
            continue
        advisory = _token(row.get("ghsa_id"), _ADVISORY_ID)
        entries = row.get("vulnerabilities")
        if advisory is None or advisory in seen or type(entries) is not list:
            continue
        affected = []
        for item in entries[:24]:
            if type(item) is not dict or type(item.get("package")) is not dict:
                continue
            package = item["package"]
            name = package.get("name")
            if package.get("ecosystem") == "pip" and type(name) is str and name.casefold() in _PACKAGE_SET:
                affected.append({"package": name.casefold(), "affected_range": _text(item.get("vulnerable_version_range"), 160),
                                 "first_patched_version": _text(item.get("first_patched_version"), 100)})
        if not affected:
            continue
        seen.add(advisory)
        severity = row.get("severity")
        rows.append({"id": advisory, "url": "https://github.com/advisories/" + advisory,
                     "cve": _token(row.get("cve_id"), _CVE), "summary": _text(row.get("summary"), 200),
                     "severity": severity if type(severity) is str and severity in _SEVERITIES else "unknown",
                     "published_at": _timestamp(row.get("published_at")), "updated_at": _timestamp(row.get("updated_at")),
                     "withdrawn_at": _timestamp(row.get("withdrawn_at")), "affected": affected[:10],
                     "relay_applicability": "requires_installed_version_review"})
    return rows


def _tool_rows(payload, feed):
    """Project fixed metadata and bounded release asset sizes. Never follow publisher links."""
    repo = "astral-sh/ruff"
    homepage = "https://github.com/" + repo
    if type(payload) is not dict:
        raise ValueError("Unexpected repository metadata")
    assessment = {"purpose": "evaluate Python linting on a disposable authorized checkout",
                  "license_review": "operator_review_required",
                  "runtime_compatibility": "requires_local_measurement",
                  "runtime_ram_bytes": None, "runtime_cpu_seconds": None, "relay_verified": False}
    if not feed.url.endswith("/releases/latest"):
        if (payload.get("full_name") != repo or payload.get("html_url") != homepage
                or payload.get("private") is not False or type(payload.get("archived")) is not bool):
            raise ValueError("Tool project identity mismatch")
        license_meta = payload.get("license")
        license_id = _token(license_meta.get("spdx_id")) if type(license_meta) is dict else None
        return [{"id": repo, "url": homepage, "updated_at": _timestamp(payload.get("updated_at")),
                 "license_spdx": license_id if license_id != "NOASSERTION" else None,
                 "language": _token(payload.get("language")), "archived": payload["archived"],
                 "assessment": assessment}]
    tag = _token(payload.get("tag_name"))
    page = homepage + "/releases/tag/" + tag if tag else None
    assets = payload.get("assets")
    if (not tag or payload.get("html_url") != page or payload.get("draft") is not False
            or payload.get("prerelease") is not False or type(assets) is not list or len(assets) > 128):
        raise ValueError("Invalid tool release identity or scope")
    linux_artifacts = []
    for item in assets:
        if type(item) is not dict or item.get("state") != "uploaded":
            continue
        name, size = item.get("name"), item.get("size")
        if (name in ("ruff-x86_64-unknown-linux-gnu.tar.gz", "ruff-aarch64-unknown-linux-gnu.tar.gz")
                and type(size) is int and 0 < size <= 2**32):
            linux_artifacts.append({"name": name, "download_bytes": size})
    return [{"id": repo, "url": page, "tag": tag, "published_at": _timestamp(payload.get("published_at")),
             "linux_artifacts": linux_artifacts, "assessment": assessment}]


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON field")
        result[key] = value
    return result


def _invalid_number(_):
    raise ValueError("Invalid JSON number")


def _records_by_id(rows):
    return {row["id"]: row for row in rows if type(row) is dict and type(row.get("id")) is str}


def _changes(current, previous):
    if not isinstance(previous, list):
        return {"compared": False, "new": [], "updated": [], "outside_feed_window": []}
    latest, earlier = _records_by_id(current), _records_by_id(previous[:16])
    return {
        "compared": True, "new": sorted(latest.keys() - earlier.keys()),
        "updated": sorted(key for key in latest.keys() & earlier.keys() if latest[key] != earlier[key]),
        # A bounded newest-first window cannot prove that a record was deleted.
        "outside_feed_window": sorted(earlier.keys() - latest.keys()),
    }


async def _capture(source_id, feed, transport, previous):
    result = {"id": source_id, "kind": feed.kind, "url": feed.url,
              "retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    headers = {"Accept": "application/json"}
    if feed.host == _ADVISORY_HOST:
        headers.update({"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": _API_VERSION})
    try:
        async with asyncio.timeout(10):
            response = await transport.request("GET", feed.url, allowed_hosts=(feed.host,), headers=headers,
                                               max_bytes=_RESPONSE_LIMIT, timeout=8)
        if (response.status != 200 or response.url != feed.url or not isinstance(response.body, bytes)
                or len(response.body) > _RESPONSE_LIMIT):
            raise ValueError("Response out of scope")
        content_type = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if content_type not in {"application/json", "application/vnd.github+json"}:
            raise ValueError("Unexpected response type")
        payload = json.loads(response.body, object_pairs_hook=_unique, parse_constant=_invalid_number)
        if feed.kind == "tool":
            rows = _tool_rows(payload, feed)
        else:
            if type(payload) is not list or len(payload) > 16:
                raise ValueError("Unexpected feed format")
            rows = _model_rows(payload, feed.author) if feed.kind == "model" else _advisory_rows(payload)
        return dict(result, status="collected", response_sha256=sha256(response.body).hexdigest(),
                    records=rows, changes=_changes(rows, previous))
    except (NetworkDenied, NetworkUnavailable, OSError, TimeoutError, ValueError, AttributeError, TypeError, RecursionError):
        return dict(result, status="unavailable", response_sha256=None, records=[], changes=None)


async def run_maintenance(sources=(), *, transport=None, previous=None):
    """Read named feeds only when the separate lab has explicitly selected them."""
    if (not isinstance(sources, (tuple, list)) or len(sources) > len(MAINTENANCE_SOURCES)
            or any(type(key) is not str or key not in MAINTENANCE_SOURCES for key in sources)
            or len(set(sources)) != len(sources)):
        raise ValueError("Select named lab maintenance feeds")
    if not sources:
        return {"mode": "offline", "version": 1, "feeds": []}
    older = {}
    if type(previous) is dict and type(previous.get("feeds")) is list:
        older = {row["id"]: row["records"] for row in previous["feeds"][:8]
                 if type(row) is dict and type(row.get("id")) is str and row.get("status") == "collected"
                 and type(row.get("records")) is list}
    transport = transport if transport is not None else PublicHTTP()
    snapshots = [await _capture(key, MAINTENANCE_SOURCES[key], transport, older.get(key)) for key in sources]
    return {"mode": "reviewed_public_metadata", "version": 1, "feeds": snapshots}
