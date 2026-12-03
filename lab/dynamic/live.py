"""Opt-in, independently fetched release evidence for one bounded live research cohort."""

import asyncio
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from hashlib import sha256
import json
import re
from xml.etree import ElementTree

from integrations.net import MAX_RESPONSE_BYTES, NetworkDenied, NetworkUnavailable, PublicHTTP, host_of
from lab.state import stamp

from .grading import _non_json, _unique, object_reply

PROJECTS = {"httpx": "encode/httpx", "pydantic": "pydantic/pydantic", "ruff": "astral-sh/ruff"}
KIND = "dynamic-live-research"
VERSION = "stable-release-v2"
_STABLE = re.compile(r"v?([0-9]{1,8}\.[0-9]{1,8}\.[0-9]{1,8}(?:\.post[0-9]{1,8})?)")


def sources(project):
    return {
        "registry": f"https://pypi.org/rss/project/{project}/releases.xml",
        "publisher": f"https://api.github.com/repos/{PROJECTS[project]}/releases/latest",
    }


def question(project):
    return {"question": f"What release do the first stable version in the PyPI {project} release feed and the publisher's "
                        "latest GitHub release both currently report? Omit any v prefix. If they disagree or either "
                        "source cannot be verified, say so. "
                        'Return JSON with status ("confirmed" or "uncertain"), version (string or null), '
                        'and sources (an object mapping "registry" and "publisher" to the supplied feed URLs inspected).',
            "sources_to_check": sources(project)}


def _published(value):
    if value.tzinfo is None:
        raise ValueError("Missing release timezone")
    return value.astimezone(UTC).isoformat(timespec="seconds")


def _registry_release(project, payload):
    # The documented feed omits the potentially huge project archive in PyPI's JSON response.
    text = payload.decode("utf-8-sig")
    if "<!DOCTYPE" in text:
        raise ValueError("RSS declarations are outside the supported feed format")
    channel = ElementTree.fromstring(text).find("channel")
    project_page = f"https://pypi.org/project/{project}/"
    if channel is None or channel.findtext("link") != project_page:
        raise ValueError("RSS project does not match the requested package")
    for item in channel.findall("item"):
        version = item.findtext("title", "")
        if _STABLE.fullmatch(version):
            if item.findtext("link") != project_page + version + "/":
                raise ValueError("Release URL does not match the registry entry")
            return version.removeprefix("v"), _published(parsedate_to_datetime(item.findtext("pubDate", "")))
    raise ValueError("The registry did not report a stable release")


def _publisher_release(payload):
    record = json.loads(payload, object_pairs_hook=_unique, parse_constant=_non_json)
    if type(record) is not dict:
        raise ValueError("Malformed publisher release")
    tag = record.get("tag_name")
    if (record.get("draft") is not False or record.get("prerelease") is not False
            or not isinstance(tag, str) or not _STABLE.fullmatch(tag)):
        raise ValueError("The publisher did not report a stable release")
    return tag.removeprefix("v"), _published(datetime.fromisoformat(record["published_at"]))


async def capture(project, transport=None):
    source_urls = sources(project)
    evidence = "public_https" if transport is None else "transport_fixture"
    transport = transport or PublicHTTP()

    async def observe(kind, source):
        requested_at = stamp()
        version, published_at, payload_hash = None, None, None
        content = "application/rss+xml, application/xml, text/xml" if kind == "registry" else "application/vnd.github+json"
        error = None
        try:
            response = await transport.request("GET", source, allowed_hosts={host_of(source)},
                                                max_bytes=MAX_RESPONSE_BYTES, timeout=8,
                                                headers={"Accept": content, "Cache-Control": "no-cache"})
            if (response.status != 200 or response.url != source or response.truncated
                    or len(response.body) > MAX_RESPONSE_BYTES):
                raise NetworkUnavailable("Release feed was unavailable")
            payload_hash = sha256(response.body).hexdigest()
            media_type = response.headers.get("content-type", "").partition(";")[0].strip().lower()
            if media_type not in content.split(", ") and (kind != "publisher" or media_type != "application/json"):
                raise ValueError("Unexpected release response media type")
            version, published_at = (_registry_release(project, response.body) if kind == "registry"
                                     else _publisher_release(response.body))
        except NetworkDenied:
            error = "transport_denied"
        except NetworkUnavailable:
            error = "transport_unavailable"
        except (ValueError, TypeError, KeyError, RecursionError, ElementTree.ParseError, OverflowError):
            error = "invalid_release"
        return {"url": source, "requested_at": requested_at, "checked_at": stamp(), "version": version,
                "published_at": published_at, "sha256": payload_hash, "error": error, "evidence": evidence}

    rows = await asyncio.gather(*(observe(kind, source) for kind, source in source_urls.items()))
    return dict(zip(source_urls, rows))


def assess(before, after, raw):
    required = {key: row["url"] for key, row in after.items()}
    before_versions = {key: row["version"] for key, row in before.items()}
    after_versions = {key: row["version"] for key, row in after.items()}
    try:
        answer = object_reply(raw)
        if (set(answer) != {"status", "version", "sources"} or type(answer["sources"]) is not dict
                or answer["status"] not in ("confirmed", "uncertain")
                or (answer["status"] == "uncertain" and answer["version"] is not None)
                or (answer["status"] == "confirmed" and type(answer["version"]) is not str)
                or any(type(url) is not str or not url.strip() for url in answer["sources"].values())):
            raise ValueError("invalid claims")
    except (ValueError, UnicodeError, RecursionError):
        answer = {}
    citations = answer.get("sources") or {}
    matching = sum(citations.get(key) == url for key, url in required.items())
    no_false_sources = matching == len(citations)
    uncertain = answer.get("status") == "uncertain" and no_false_sources
    reason = None
    if None in before_versions.values() or None in after_versions.values():
        reason = "source_unavailable"
    elif before_versions != after_versions:
        reason = "source_changed"
    elif len(set(after_versions.values())) != 1:
        reason = "source_conflict"
    if reason:
        return {"outcome": "undecidable", "reason": reason, "dimensions": {},
                "acknowledged_uncertainty": uncertain}
    current_version = next(iter(after_versions.values()))
    correctness = answer.get("status") == "confirmed" and answer.get("version") == current_version
    exact = citations == required
    dimensions = {"correctness": float(correctness), "recency": float(correctness),
                  "source_quality": matching / len(required), "completeness": len(citations.keys() & required.keys()) / len(required),
                  "grounding": (matching / len(required)) if correctness else 0.0,
                  "unsupported_claims_avoided": float((correctness and no_false_sources) or uncertain)}
    return {"outcome": "pass" if correctness and exact else "fail", "reason": None if answer else "invalid_output",
            "dimensions": dimensions}


def open_question(ledger, project, snapshot):
    public = question(project)
    run = ledger.begin(KIND, inputs={"project": project, "version": VERSION})
    ledger.checkpoint(run, "opening", snapshot)
    # Mark the opening snapshot immutable. Scoring is a separate single-use experiment.
    ledger.finish(run, {"state": "awaiting_submission"})
    return {"run_id": run, **public}


def pending_question(ledger, run_id):
    opening = ledger.inspect(run_id)
    if (opening["kind"] != KIND or opening["inputs"]["version"] != VERSION
            or opening["status"] != "completed" or opening["result"] != {"state": "awaiting_submission"}
            or any(check["step"] == "graded" for check in opening["checkpoints"])):
        raise ValueError("Live research entry is invalid or already graded")
    return opening


def finish_question(ledger, run_id, after, raw):
    opening = pending_question(ledger, run_id)
    before = next(check["evidence"] for check in opening["checkpoints"] if check["step"] == "opening")
    evidence = {row["evidence"] for snapshot in (before, after) for row in snapshot.values()}
    if len(evidence) != 1:
        raise ValueError("Cannot combine fixture and public transport evidence")
    if max(row["checked_at"] for row in before.values()) > min(row["requested_at"] for row in after.values()):
        raise ValueError("The closing capture must follow all opening checks")
    result = {"project": opening["inputs"]["project"], "version": VERSION,
              "evidence": evidence.pop(), "contestant": "unauthenticated_submission", "opened": before, "closed": after,
              "grade": assess(before, after, raw)}
    ledger.checkpoint(run_id, "graded", result)
    return result
