"""Recognizable private key and access token formats in candidate content."""

import re

_CREDENTIAL = re.compile(rb"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----|(?:ghp_|github_pat_|sk-)[A-Za-z0-9_-]{16,}")


def contains_credential_material(content: bytes) -> bool:
    return _CREDENTIAL.search(content) is not None
