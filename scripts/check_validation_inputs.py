"""Reject private validation inputs in Git's index without opening or printing them."""

from collections import Counter
import os
from pathlib import PurePosixPath
import subprocess


def private_kind(filename):
    path = PurePosixPath(filename)
    if path.name.startswith(".env.") or path.name == ".env":
        return None if filename == ".env.example" else "environment files"
    if "private-evaluations" in path.parts:
        return "private evaluation data"
    if {".data", "backups", "output"}.intersection(path.parts) or ".sqlite" in path.name:
        return "local state or raw evidence"
    if path.suffix.lower() in {".gguf", ".safetensors"}:
        return "model weights"
    if path.suffix.lower() in {".key", ".p12", ".pfx"}:
        return "credential files"
    return None


def main():
    files = subprocess.check_output(["git", "ls-files", "--cached", "--full-name", "-z", "--", ":/"]).split(b"\0")
    counts = Counter(kind for raw in files if raw and (kind := private_kind(os.fsdecode(raw))))
    for kind, count in sorted(counts.items()):
        print(f"Protected {kind} tracked: {count}")
    if not counts:
        print("Tracked validation inputs passed the private-path check.")
    return int(bool(counts))


if __name__ == "__main__":
    raise SystemExit(main())
