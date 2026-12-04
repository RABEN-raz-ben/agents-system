"""Versioned release guidance. Packages cannot register tools, code, edges or grants."""

from hashlib import sha256
from pathlib import Path
import os
import re

ROOT = Path(__file__).resolve().parents[1] / "engineering_skills"
SLUG = re.compile(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*")


class PackageError(ValueError):
    """Package is incomplete, disabled or incompatible with the saved run."""


def _file(path, limit):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > limit:
        raise PackageError("Engineering package file unavailable")
    return path


def _package(slug, *, instructions=False, reference=None):
    if not isinstance(slug, str) or len(slug) > 64 or not SLUG.fullmatch(slug):
        raise PackageError("Invalid engineering skill identity")
    if slug in {x.strip() for x in os.getenv("RELAY_DISABLED_ENGINEERING_SKILLS", "").split(",")}:
        raise PackageError("Engineering skill disabled")
    directory = ROOT / slug
    if directory.is_symlink():
        raise PackageError("Invalid engineering package")
    path = _file(directory / "SKILL.md", 12_288)
    with path.open("rb") as stream:
        header = b"".join(stream.readline(512) for _ in range(4))
        match = re.fullmatch(r"# ([a-z0-9-]+)\nVersion: ([1-9][0-9]{0,5})\nDescription: ([^\n]{1,360})\n\n",
                             header.decode("utf-8"))
        if not match or match[1] != slug or not match[3].strip():
            raise PackageError("Malformed engineering skill metadata")
        digest = sha256(header)
        body = stream.read()
        if not body.strip() or b"\x00" in body:
            raise PackageError("Missing engineering instructions")
        digest.update(body)
    content = body.decode("utf-8").strip() if instructions else None
    refs = directory / "references"
    if refs.is_symlink():
        raise PackageError("Invalid engineering references")
    if refs.exists():
        names = sorted(refs.iterdir())
        if len(names) > 8:
            raise PackageError("Too many engineering references")
        for item in names:
            if not re.fullmatch(r"[a-z][a-z0-9-]{0,48}\.md", item.name):
                raise PackageError("Invalid reference name")
            data = _file(item, 8192).read_bytes()
            digest.update(b"\x00" + item.name.encode() + b"\x00" + sha256(data).digest())
            if item.name == reference:
                content = data.decode("utf-8").strip()
    if reference is not None and not content:
        raise PackageError("Unknown engineering reference")
    return {"slug": slug, "version": int(match[2]), "digest": digest.hexdigest()}, match[3], content


def skill_pin(slug):
    return _package(slug)[0]


def skill_catalog():
    rows = []
    for directory in sorted(ROOT.iterdir()):
        if directory.is_dir() and not directory.is_symlink():
            try:
                pin, description, _ = _package(directory.name)
            except (OSError, ValueError):
                continue
            rows.append(dict(pin, description=description))
    return rows


def _verified(pin, **options):
    actual, _, content = _package(pin.get("slug") if isinstance(pin, dict) else None, **options)
    if actual != pin or type(pin["version"]) is not int:
        raise PackageError("Engineering skill revision changed; start a new reviewed run")
    return content


def skill_instructions(pin):
    return _verified(pin, instructions=True)


def skill_reference(pin, name):
    if not isinstance(name, str):
        raise PackageError("Invalid engineering reference")
    return _verified(pin, reference=name)
