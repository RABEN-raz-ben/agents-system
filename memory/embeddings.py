"""Bounded batched embeddings from an administrator-owned, loopback Ollama."""

from __future__ import annotations

import asyncio
import json
import math
import re
import struct
from dataclasses import dataclass
from hashlib import sha256

import httpx

MAX_DIMENSIONS = 8192
BATCH_SIZE = 8
MAX_INPUT_BYTES = 3600
_URL = re.compile(r"http://(?:127\.0\.0\.1|\[::1\])(?::([1-9][0-9]{0,4}))?/api/embed")
_NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,99}(?::[a-zA-Z0-9][a-zA-Z0-9_.-]{0,99})?")
_DIGEST = re.compile(r"(?:sha256:)?([0-9a-f]{64})")
_CLOUD = re.compile(r"(?:^|[-._:])cloud(?:$|[-._:])", re.IGNORECASE)


class EmbeddingUnavailable(RuntimeError):
    """The local embedding provider cannot complete a valid request."""


@dataclass(frozen=True)
class EmbeddingSettings:
    url: str
    model: str
    timeout: float = 4.0

    def __post_init__(self):
        match = _URL.fullmatch(self.url)
        if not match or match[1] and int(match[1]) > 65535:
            raise ValueError("MEMORY_EMBED_URL requires a literal loopback Ollama /api/embed endpoint")
        if not _NAME.fullmatch(self.model) or _CLOUD.search(self.model):
            raise ValueError("MEMORY_EMBED_MODEL requires an installed local Ollama model name")
        if not math.isfinite(self.timeout) or not 1 <= self.timeout <= 30:
            raise ValueError("MEMORY_EMBED_TIMEOUT_SECONDS must be between 1 and 30")
        if ":" not in self.model:
            object.__setattr__(self, "model", self.model + ":latest")

    @classmethod
    def from_env(cls, env):
        url = env.get("MEMORY_EMBED_URL", "")
        model = env.get("MEMORY_EMBED_MODEL", "")
        if not url and not model:
            return None
        if not url or not model:
            raise ValueError("Configure both MEMORY_EMBED_URL and MEMORY_EMBED_MODEL")
        return cls(url, model, float(env.get("MEMORY_EMBED_TIMEOUT_SECONDS", "") or 4))


def encode_vector(vector):
    return struct.pack(f"<{len(vector)}f", *vector)


def decode_vector(blob, dimensions):
    if not isinstance(blob, bytes) or len(blob) != dimensions * 4:
        return None
    vector = struct.unpack(f"<{dimensions}f", blob)
    if not 0.98 <= math.fsum(n * n for n in vector) <= 1.02:
        return None
    return vector


def _normalized_vector(row):
    if (not isinstance(row, list) or not 2 <= len(row) <= MAX_DIMENSIONS
            or any(type(n) not in {int, float} or not -1_000_000 <= n <= 1_000_000 for n in row)):
        raise EmbeddingUnavailable("The local provider returned invalid embedding values")
    magnitude = math.sqrt(math.fsum(n * n for n in row))
    if not 1e-15 <= magnitude <= 1e9:
        raise EmbeddingUnavailable("The local provider returned an empty or invalid embedding")
    return tuple(n / magnitude for n in row)


class OllamaEmbeddings:
    def __init__(self, settings, *, transport=None):
        self.settings = settings
        self._transport = transport

    def client(self):
        return httpx.AsyncClient(
            timeout=httpx.Timeout(self.settings.timeout, connect=min(self.settings.timeout, .75)),
            trust_env=False, follow_redirects=False, transport=self._transport,
            headers={"Accept": "application/json", "Accept-Encoding": "identity"},
        )

    @staticmethod
    async def _json(client, method, url, *, max_bytes, payload=None):
        try:
            async with client.stream(method, url, json=payload) as response:
                if (response.status_code != 200
                        or response.headers.get("content-encoding", "identity").lower() != "identity"):
                    raise EmbeddingUnavailable("Local embedding endpoint rejected the request")
                length = response.headers.get("content-length")
                if length and (not length.isdigit() or len(length) > 10 or int(length) > max_bytes):
                    raise EmbeddingUnavailable("Local embedding response exceeded its size limit")
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(body) + len(chunk) > max_bytes:
                        raise EmbeddingUnavailable("Local embedding response exceeded its size limit")
                    body.extend(chunk)
            return json.loads(body)
        except (httpx.HTTPError, ValueError, RecursionError):
            raise EmbeddingUnavailable("Local embedding endpoint unavailable") from None

    async def model_key(self, client):
        tags = self.settings.url.removesuffix("/embed") + "/tags"
        async with asyncio.timeout(min(self.settings.timeout, 1.5)):
            data = await self._json(client, "GET", tags, max_bytes=128 * 1024)
        models = data.get("models") if isinstance(data, dict) else None
        if not isinstance(models, list) or len(models) > 512:
            raise EmbeddingUnavailable("Local embedding model inventory is invalid")
        matches = [entry for entry in models if isinstance(entry, dict)
                   and self.settings.model in (entry.get("name"), entry.get("model"))]
        if len(matches) != 1 or matches[0].get("remote_host") or matches[0].get("remote_model"):
            raise EmbeddingUnavailable("The configured embedding model is unavailable locally")
        digest = matches[0].get("digest")
        match = _DIGEST.fullmatch(digest) if isinstance(digest, str) else None
        if not match:
            raise EmbeddingUnavailable("A local embedding model digest is required")
        key = f"relay-ollama-v1\0{self.settings.url}\0{self.settings.model}\0{match[1]}"
        return sha256(key.encode()).hexdigest()

    async def embed(self, client, texts):
        if (not 1 <= len(texts) <= BATCH_SIZE
                or any(not isinstance(text, str) or not 1 <= len(text.encode()) <= MAX_INPUT_BYTES for text in texts)):
            raise ValueError("Invalid embedding batch")
        payload = {"model": self.settings.model, "input": texts, "truncate": False}
        data = await self._json(client, "POST", self.settings.url, max_bytes=2 * 1024 * 1024, payload=payload)
        if not isinstance(data, dict) or data.get("model") not in (
                self.settings.model, self.settings.model.removesuffix(":latest")):
            raise EmbeddingUnavailable("The embedding provider returned an unexpected model")
        rows = data.get("embeddings")
        if not isinstance(rows, list) or len(rows) != len(texts):
            raise EmbeddingUnavailable("Local embedding batch is incomplete")
        vectors = [_normalized_vector(row) for row in rows]
        if len({len(vector) for vector in vectors}) != 1:
            raise EmbeddingUnavailable("Local embedding dimensions were inconsistent")
        return vectors
