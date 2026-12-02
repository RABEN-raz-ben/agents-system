"""Bounded public HTTPS with a validated, pinned DNS result for each request."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import ipaddress
import logging
import re
import socket
import ssl
from urllib.parse import parse_qsl, unquote, urlsplit

import certifi
import httpcore


MAX_REQUEST_BYTES = 65_536
MAX_RESPONSE_BYTES = 524_288
MAX_SECONDS = 20
MAX_URL_LENGTH = 6144
_METHODS = {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"}
_DOMAIN = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*\.[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?")
_TOKEN = re.compile(r"[A-Za-z0-9!#$%&'*+.^_`|~-]{1,80}")
_FORBIDDEN_SUFFIXES = (".localhost", ".local", ".internal", ".lan", ".home.arpa", ".in-addr.arpa", ".ip6.arpa")
_NO_OVERRIDE = {
    "host", "connection", "content-length", "transfer-encoding", "accept-encoding",
    "expect", "upgrade", "te", "trailer", "cookie", "proxy-authorization",
}
_RESPONSE_HEADERS = {"content-type", "content-length", "location", "retry-after", "mcp-session-id"}
_SPECIAL_ADDRESSES = tuple(map(ipaddress.ip_network, (
    "168.63.129.16/32", "192.0.0.0/24", "::ffff:0:0/96", "64:ff9b::/96", "64:ff9b:1::/48",
    "2001::/32", "2002::/16",
)))


def _transport_metadata_only(record):
    # httpcore's HTTP/1.1 debug events include raw response headers and parse errors.
    return record.levelno > logging.DEBUG


logging.getLogger("httpcore.http11").addFilter(_transport_metadata_only)


class NetworkDenied(RuntimeError):
    """A target or transport argument was outside the public egress policy."""


class NetworkUnavailable(RuntimeError):
    """Public HTTPS could not complete within the reviewed limits."""


@dataclass(frozen=True)
class HTTPResponse:
    status: int
    headers: dict[str, str]
    body: bytes
    url: str
    truncated: bool = False


def domain(value: str) -> str:
    if (not isinstance(value, str) or len(value) > 253 or not _DOMAIN.fullmatch(value)
            or value.endswith(_FORBIDDEN_SUFFIXES) or value == "home.arpa"):
        raise NetworkDenied("A public DNS hostname is required")
    return value


def host_of(url: str) -> str:
    """Parse one canonical HTTPS endpoint; model text cannot add an authority."""
    if (not isinstance(url, str) or not 1 <= len(url) <= MAX_URL_LENGTH
            or not url.isascii() or any(ord(char) < 33 or ord(char) == 127 for char in url)
            or "\\" in url or "#" in url):
        raise NetworkDenied("Only canonical public HTTPS URLs are supported")
    try:
        parts = urlsplit(url)
        host = domain(parts.hostname or "")
        if (parts.scheme != "https" or not url.startswith("https://")
                or parts.netloc not in {host, f"{host}:443"}):
            raise NetworkDenied("Only canonical public HTTPS URLs are supported")
    except ValueError:
        raise NetworkDenied("Only canonical public HTTPS URLs are supported") from None
    return host


_PRIVATE_PARAMETER = re.compile(r"auth|token|secret|passw(?:or)?d|signature|credential|session|"
                               r"(?:^|[-_])(?:key|sig|code|sid|email|phone|mobile)(?:$|[-_])|apikey", re.I)
_EMAIL_ADDRESS = re.compile(r"[\w.+-]+@[\w.-]+\.[a-z]{2,}", re.I)
_KEY_VALUE = re.compile(r"(?:^|[^\w])(?:sk-[A-Za-z0-9_-]{12,}|ghp_[A-Za-z0-9]{12,}|"
                        r"github_pat_[A-Za-z0-9_]{12,}|eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)")
_OPAQUE_PARAMETER = re.compile(r"[a-fA-F0-9]{32,}|[A-Za-z0-9_+/=-]{48,}")


def public_resource_host(url):
    """Validate a document URL before forwarding it to a public source or storing a citation."""
    host = host_of(url)
    parts = urlsplit(url)
    path, query = parts.path, parts.query
    # Inspect escaped parameter names/values as well as literal text. Keep the
    # approved wire URL intact. Treat deeply nested encoding as ambiguous.
    for _ in range(3):
        decoded = unquote(path), unquote(query)
        if decoded == (path, query):
            break
        path, query = decoded
    if (unquote(path) != path or unquote(query) != query or not (path + query or "/").isprintable()
            or _EMAIL_ADDRESS.search(path + " " + query) or _KEY_VALUE.search(path + " " + query)):
        raise NetworkDenied("Source URLs must not carry private data")
    try:
        parameters = parse_qsl(query.replace(";", "&"), keep_blank_values=True, max_num_fields=32)
    except ValueError:
        raise NetworkDenied("Source URL parameters exceed the reviewed limits") from None
    if any(_PRIVATE_PARAMETER.search(name) or _OPAQUE_PARAMETER.search(value)
           for name, value in parameters):
        raise NetworkDenied("Source URLs must not carry private data")
    return host


def _public_addresses(answers):
    if not isinstance(answers, (list, tuple)) or not 1 <= len(answers) <= 32:
        raise NetworkDenied("DNS did not return a usable public address")
    addresses = []
    for value in answers:
        try:
            if not isinstance(value, str) or "%" in value:
                raise ValueError
            address = ipaddress.ip_address(value)
        except ValueError:
            raise NetworkDenied("DNS did not return a usable public address") from None
        # is_global by itself may still admit multicast in some Python builds.
        if (not address.is_global or address.is_multicast or address.is_reserved
                or address.is_link_local or address.is_loopback or address.is_unspecified
                or any(address in net for net in _SPECIAL_ADDRESSES)):
            raise NetworkDenied("DNS returned an address outside the public egress policy")
        if str(address) not in addresses:
            addresses.append(str(address))
    return tuple(addresses)


async def _resolve(host):
    answers = await asyncio.get_running_loop().getaddrinfo(
        host, 443, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP,
    )
    return [entry[4][0] for entry in answers]


class _PinnedBackend(httpcore.AsyncNetworkBackend):
    """Keep the hostname for Host, SNI and certificate checks, and dial a literal address."""

    def __init__(self, *, host, addresses, backend):
        self.host, self.addresses, self.backend = host, addresses, backend

    async def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        if (host, port) != (self.host, 443) or local_address is not None:
            raise NetworkDenied("Connection origin differs from the validated destination")
        last_failure = None
        for address in self.addresses[:4]:
            try:
                return await self.backend.connect_tcp(
                    address, port, timeout=timeout, socket_options=socket_options,
                )
            except (httpcore.ConnectError, httpcore.ConnectTimeout) as error:
                last_failure = error
        raise httpcore.ConnectError("Unable to connect to any validated public address") from last_failure

    async def connect_unix_socket(self, path, timeout=None, socket_options=None):
        raise NetworkDenied("Public HTTPS cannot connect to Unix sockets")

    async def sleep(self, seconds):
        await self.backend.sleep(seconds)


def _headers(headers):
    if headers is None:
        headers = {}
    if type(headers) is not dict or len(headers) > 16:
        raise NetworkDenied("Invalid HTTP headers")
    result = [("Accept-Encoding", "identity"), ("Connection", "close")]
    names = set()
    for name, value in headers.items():
        if (not isinstance(name, str) or not _TOKEN.fullmatch(name)
                or name.casefold() in _NO_OVERRIDE | names
                or not isinstance(value, str) or not value.isascii() or len(value) > 4096
                or any(ord(char) < 32 or ord(char) >= 127 for char in value)):
            raise NetworkDenied("Invalid HTTP headers")
        names.add(name.casefold())
        result.append((name, value))
    if "user-agent" not in names:
        result.append(("User-Agent", "RelayWorkbench/1.0"))
    return result


class PublicHTTP:
    """The public HTTPS transport shared by integration adapters."""

    def __init__(self, *, resolver=None, backend=None):
        self._resolver = resolver or _resolve
        self._backend = backend
        self._slots = asyncio.Semaphore(4)
        self._ssl = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        self._ssl.load_verify_locations(certifi.where())
        self._ssl.minimum_version = ssl.TLSVersion.TLSv1_2

    async def request(self, method, url, *, allowed_hosts, headers=None, body=None,
                      max_bytes=256 * 1024, timeout=8, html_prefix=False, html_prefix_bytes=None) -> HTTPResponse:
        host = host_of(url)
        if (not isinstance(allowed_hosts, (set, frozenset, tuple, list)) or host not in allowed_hosts
                or not isinstance(method, str) or method not in _METHODS
                or (body is not None and (type(body) is not bytes or len(body) > MAX_REQUEST_BYTES))
                or type(max_bytes) is not int or not 1 <= max_bytes <= MAX_RESPONSE_BYTES
                or (html_prefix_bytes is not None and (not html_prefix or type(html_prefix_bytes) is not int
                    or not max_bytes <= html_prefix_bytes <= MAX_RESPONSE_BYTES))
                or type(timeout) not in {int, float} or not 0 < timeout <= MAX_SECONDS):
            raise NetworkDenied("The HTTP request is outside the approved limits")
        request_headers = _headers(headers)
        try:
            async with asyncio.timeout(timeout), self._slots:
                addresses = _public_addresses(await self._resolver(host))
                network = _PinnedBackend(host=host, addresses=addresses, backend=self._backend or httpcore.AnyIOBackend())
                async with httpcore.AsyncConnectionPool(
                    ssl_context=self._ssl, network_backend=network, max_connections=1, max_keepalive_connections=0,
                ) as pool:
                    async with pool.stream(method, url, headers=request_headers, content=body) as response:
                        return await self._collect(response, method, url, max_bytes, html_prefix, html_prefix_bytes)
        except (TimeoutError, OSError, httpcore.NetworkError, httpcore.TimeoutException,
                httpcore.ProtocolError, httpcore.ConnectionNotAvailable):
            raise NetworkUnavailable("The approved HTTPS request did not complete") from None

    @staticmethod
    async def _collect(response, method, url, max_bytes, html_prefix=False, html_prefix_bytes=None):
        headers = {}
        cacheable = True
        policy_headers = {"age", "cache-control", "date", "expires", "vary", "pragma"}
        for name, value in response.headers:
            name = name.decode("ascii").lower()
            if name == "set-cookie":
                cacheable = False
            if name in policy_headers:
                # Duplicate or oversized policy headers disable storage; a readable page
                # can still be used for this request. Never retain a cookie or its value.
                if name in headers or len(value) > 1024:
                    cacheable = False
                else:
                    headers[name] = value.decode("latin-1")
            if name == "content-encoding" and value.strip().lower() != b"identity":
                raise NetworkUnavailable("Encoded HTTP responses are outside the reviewed budget")
            if name in _RESPONSE_HEADERS:
                if name in headers or len(value) > 4096:
                    raise NetworkUnavailable("The HTTP response contained an ambiguous header")
                headers[name] = value.decode("latin-1")
        if not cacheable:
            headers["cache-control"] = "no-store"
        prefix = (html_prefix and method == "GET" and response.status == 200 and
                  headers.get("content-type", "").lower().partition(";")[0].strip() in {"text/html", "application/xhtml+xml"})
        if prefix and html_prefix_bytes is not None:
            max_bytes = html_prefix_bytes
        length = headers.get("content-length")
        if method != "HEAD" and length is not None and (not length.isdecimal() or (not prefix and int(length) > max_bytes)):
            raise NetworkUnavailable("The HTTP response exceeded the approved byte budget")
        data = bytearray()
        async for chunk in response.aiter_stream():
            if len(data) + len(chunk) > max_bytes:
                if prefix:
                    data.extend(chunk[:max_bytes - len(data)])
                    return HTTPResponse(response.status, headers, bytes(data), url, truncated=True)
                raise NetworkUnavailable("The HTTP response exceeded the approved byte budget")
            data.extend(chunk)
        return HTTPResponse(response.status, headers, bytes(data), url)
