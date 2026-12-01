"""Compare already-collected metadata with operator limits. No fetch, model load or installation."""
from math import ceil
import os
import platform
import re

from .maintenance import MAINTENANCE_SOURCES

_MIB = 1 << 20
_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9.+_-]{0,63}")
_MODEL = re.compile(r"(?:Qwen|BAAI)/[A-Za-z0-9][A-Za-z0-9._-]{0,95}", re.I)
_PIN = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", re.I)
_HASH = re.compile(r"[0-9a-f]{64}", re.I)
_PACKAGE = {"x86_64": "ruff-x86_64-unknown-linux-gnu.tar.gz", "aarch64": "ruff-aarch64-unknown-linux-gnu.tar.gz"}
_MODEL_OWNERS = {"hf-qwen-embeddings": "qwen", "hf-baai-embeddings": "baai"}


def _match(value, pattern):
    return value if type(value) is str and pattern.fullmatch(value) else None


def _amount(value, low, high, *, integer=False):
    kinds = (int,) if integer else (int, float)
    return value if type(value) in kinds and low <= value <= high else None


def _owner_license_ids(values):
    if (not isinstance(values, (tuple, list, set, frozenset)) or len(values) > 32
            or any(not _match(v, _TOKEN) or v.lower() in {"unknown", "other", "noassertion", "none"}
                   for v in values)):
        raise ValueError("Provide up to 32 explicit owner license identifiers")
    return sorted({v.casefold() for v in values})


def _license_status(values, allowed):
    ids = []
    complete = isinstance(values, list) and 0 < len(values) <= 8
    if isinstance(values, list):
        for value in values[:8]:
            if not _match(value, _TOKEN) or value.lower() in {"unknown", "other", "noassertion", "none"}:
                complete = False
            elif value not in ids:
                ids.append(value)
    if not complete:
        status = "unknown"
    elif not allowed:
        status = "owner_list_unset"
    else:
        status = "within_owner_list" if all(value.casefold() in allowed for value in ids) else "outside_owner_list"
    return {"reported_licenses": ids, "license_status": status}


def _resources(hw, ram, vram):
    hw = hw if isinstance(hw, dict) else {}
    pub_ram = _amount(hw.get("publisher_min_ram_gb"), .1, 8192)
    pub_vram = _amount(hw.get("publisher_min_vram_gb"), 0, 8192)
    # The source declares decimal GB. Round requirements upward to whole MiB.
    need_ram = ceil(pub_ram * 1_000_000_000 / _MIB) if pub_ram is not None else None
    need_vram = ceil(pub_vram * 1_000_000_000 / _MIB) if pub_vram is not None else None
    weight = _amount(hw.get("tensor_bytes_from_reported_dtypes"), 1, 16_000_000_000_000, integer=True)
    count = _amount(hw.get("parameter_count"), 1, 2_000_000_000_000, integer=True)
    invalid_bytes = hw.get("tensor_bytes_from_reported_dtypes") is not None and weight is None
    invalid_ram = hw.get("publisher_min_ram_gb") is not None and need_ram is None
    invalid_vram = hw.get("publisher_min_vram_gb") is not None and need_vram is None
    invalid_count = hw.get("parameter_count") is not None and count is None
    inconsistent = count is not None and weight is not None and not count <= weight <= 8 * count
    floor = (weight + _MIB - 1) // _MIB if weight is not None else None
    over = ((need_ram is not None and ram is not None and need_ram > ram)
            or (need_vram is not None and vram is not None and need_vram > vram))
    fits = (need_ram is not None and ram is not None and need_ram <= ram and need_vram is not None
            and (need_vram == 0 or vram is not None and need_vram <= vram))
    # The lower bound applies only to resident tensors at the reported precision. It cannot
    # establish runtime fit; quantization, loading strategy and working memory are unmeasured.
    floor_over = floor is not None and ram is not None and vram is not None and floor > ram + vram
    minima_below_tensors = (floor is not None and need_ram is not None and need_vram is not None
                            and floor > need_ram + need_vram)
    if inconsistent or minima_below_tensors:
        status, basis = "conflicting_metadata", "inconsistent_evidence"
    elif over:
        status, basis = "exceeds", "publisher_minimum"
    elif invalid_bytes or invalid_ram or invalid_vram or invalid_count:
        status, basis = "unknown", "invalid_evidence"
    elif floor_over:
        status, basis = "exceeds", "resident_tensor_lower_bound"
    elif fits:
        status, basis = "reported_minima_fit", "publisher_minimum"
    else:
        status, basis = "unknown", "incomplete_evidence"
    return {"status": status, "basis": basis, "publisher_min_ram_mib": need_ram,
            "publisher_min_vram_mib": need_vram, "resident_tensor_lower_bound_mib": floor, "runtime_measured": False}


def _host_package():
    if platform.system() != "Linux":
        return None
    try:
        glibc = os.confstr("CS_GNU_LIBC_VERSION")
    except (OSError, ValueError, AttributeError):
        return None
    if not isinstance(glibc, str) or not glibc.startswith("glibc "):
        return None
    return _PACKAGE.get(platform.machine().casefold())


def _tool_package(record, expected):
    assets = record.get("linux_artifacts")
    if expected is None or not isinstance(assets, list) or len(assets) > 128:
        return None
    found = [asset.get("download_bytes") for asset in assets if isinstance(asset, dict) and asset.get("name") == expected]
    if len(found) != 1 or _amount(found[0], 1, 2**32, integer=True) is None:
        return None
    return {"name": expected, "download_bytes": found[0]}


def _model(source, row, ram, vram, allowed):
    name = _match(row.get("id"), _MODEL)
    if not name or name.split("/")[0].casefold() != _MODEL_OWNERS[source]:
        return None
    compat = row.get("compatibility")
    compat = compat if isinstance(compat, dict) else {}
    fmt = compat.get("formats")
    formats = sorted({f for f in fmt[:8] if f in ("gguf", "safetensors")}) if isinstance(fmt, list) else []
    pin = _match(row.get("revision"), _PIN)
    return {"kind": "model", "id": name, "revision": pin.lower() if pin else None,
            "pin_status": "revision_reported" if pin else "unknown", **_license_status(row.get("licenses"), allowed),
            "resources": _resources(row.get("hardware"), ram, vram),
            "compatibility": {"reported_formats": formats, "gated": compat.get("gated") if type(compat.get("gated")) is bool else None,
                              "runtime": "unverified"}}


def assess_research(snapshot, *, ram_mib=None, vram_mib=None, licenses=()):
    """Assess only records projected by the named metadata adapters in a maintenance snapshot."""
    for value, lower in ((ram_mib, 1), (vram_mib, 0)):
        if value is not None and _amount(value, lower, 16 * 1024**2, integer=True) is None:
            raise ValueError("Owner resource ceilings must be bounded whole MiB")
    allowed = _owner_license_ids(licenses)
    feeds = snapshot.get("feeds") if isinstance(snapshot, dict) else None
    if type(feeds) is not list or len(feeds) > len(MAINTENANCE_SOURCES):
        raise ValueError("Invalid collected metadata snapshot")
    accepted = {}
    for feed in feeds:
        if not isinstance(feed, dict) or type(feed.get("id")) is not str or feed["id"] not in MAINTENANCE_SOURCES:
            raise ValueError("Unknown metadata feed")
        source = feed["id"]
        if source in accepted:
            raise ValueError("Duplicate research feed")
        collected = feed.get("status") == "collected"
        records = feed.get("records", []) if collected else []
        if (not isinstance(records, list) or len(records) > 16 or any(type(r) is not dict for r in records)):
            raise ValueError("Invalid projected records")
        accepted[source] = (records, _match(feed.get("response_sha256"), _HASH))
    tool_project = accepted.get("github-ruff-project", ([], None))[0]
    license_id = tool_project[0].get("license_spdx") if len(tool_project) == 1 and tool_project[0].get("id") == "astral-sh/ruff" else None
    host_package = _host_package() if "github-ruff-release" in accepted else None
    rows = []
    for source, (records, fingerprint) in accepted.items():
        if source not in _MODEL_OWNERS and source not in {"github-ruff-project", "github-ruff-release"}:
            continue
        if len(records) > (8 if source in _MODEL_OWNERS else 1):
            raise ValueError("Research feed exceeded its review window")
        for row in records:
            if source in _MODEL_OWNERS:
                item = _model(source, row, ram_mib, vram_mib, allowed)
            elif row.get("id") == "astral-sh/ruff":
                release = source == "github-ruff-release"
                tag = _match(row.get("tag"), _TOKEN) if release else None
                item = {"kind": "tool_release" if release else "tool_project", "id": "astral-sh/ruff",
                        "revision": None, "tag": tag, "pin_status": "tag_only" if tag else "unknown",
                        **_license_status([license_id], allowed), "license_source": "project_metadata" if license_id else "unknown",
                        "resources": _resources({}, ram_mib, vram_mib),
                        "compatibility": {"platform_package": _tool_package(row, host_package) if release and tag else None,
                                          "runtime": "unverified"}}
            else:
                item = None
            if item:
                rows.append({"source": source, "metadata_sha256": fingerprint, **item})
    return {"version": 1, "budgets": {"ram_mib": ram_mib, "vram_mib": vram_mib},
            "allowed_licenses": allowed, "rows": rows}
