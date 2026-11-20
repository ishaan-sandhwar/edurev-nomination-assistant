"""What every request passes through before any route sees it.

Four controls, each a plain ASGI middleware so it runs for every response the
process sends - API routes, the built frontend, and the error pages alike:

1. **Host check.** A request naming a host this server is not is refused. That is
   the defence against DNS rebinding: a page on the internet whose name is made to
   resolve to this laptop's address would otherwise be treated as this server's own
   origin by the browser, and could read everything the portal serves to it.
2. **Body limits.** An upload route takes a file; nothing takes a gigabyte. The
   limit is checked from ``Content-Length`` before the route reads anything, and
   counted as the body arrives when there is no length.
3. **Rate limits.** Per network address, per kind of request, as token buckets. A
   script trying codes, or asking the local model for rewrites in a loop, is
   answered 429 long before it costs anyone else anything.
4. **Response headers.** No sniffing, no framing, no referrer, a strict Content
   Security Policy on the pages, and no caching of API answers - these carry names
   and decisions, and a shared machine's cache is not the place for them.

Each refusal is written to the security log (``src/workflow/security_log.py``).

Where "the network address" comes from matters, because it is what every limit is
counted against. It is the address that opened the connection, never a header the
client sent - unless ``PORTAL_FORWARDED_HEADER`` names one *and* the connection
came from this machine, which is what a tunnel or reverse proxy running beside the
server looks like. A header from anywhere else is ignored, so it cannot be used to
pretend to be a different address on every request.
"""

from __future__ import annotations

import ipaddress
import json
import logging
import math
import os
import re
import threading
import time
from collections.abc import Awaitable, Callable, MutableMapping
from dataclasses import dataclass
from typing import Any

from starlette.exceptions import HTTPException as StarletteHTTPException

from src.workflow import security_log

logger = logging.getLogger(__name__)

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]

TRUTHY = {"1", "true", "yes", "on"}
FALSY = {"0", "false", "no", "off"}

FORWARDED_ENV = "PORTAL_FORWARDED_HEADER"
ALLOWED_HOSTS_ENV = "PORTAL_ALLOWED_HOSTS"
RATE_LIMIT_ENV = "PORTAL_RATE_LIMIT"
RATE_SCALE_ENV = "PORTAL_RATE_LIMIT_SCALE"


def _flag(name: str, default: bool) -> bool:
    """A yes/no setting from the environment."""
    raw = os.environ.get(name, "").strip().lower()
    if raw in TRUTHY:
        return True
    if raw in FALSY:
        return False
    return default


def _headers(scope: Scope) -> dict[str, str]:
    """The request's headers, lower-cased. A repeated header keeps its last value."""
    return {
        key.decode("latin-1").lower(): value.decode("latin-1")
        for key, value in scope.get("headers") or []
    }


def _is_loopback(address: str) -> bool:
    """True for this machine's own addresses."""
    try:
        return ipaddress.ip_address(address).is_loopback
    except ValueError:
        return address == "localhost"


def client_address(scope: Scope) -> str:
    """The network address a request is counted against. See the module docstring."""
    peer = (scope.get("client") or ("", 0))[0] or ""
    header = os.environ.get(FORWARDED_ENV, "").strip().lower()
    if header and _is_loopback(peer):
        forwarded = _headers(scope).get(header, "")
        # X-Forwarded-For grows by one address per proxy; the last is the one the
        # proxy beside this server saw. Anything before it the client wrote itself.
        candidate = forwarded.split(",")[-1].strip()
        try:
            return str(ipaddress.ip_address(candidate))
        except ValueError:
            pass
    return peer or "unknown"


async def _send_json(
    send: Send, status: int, detail: str, headers: dict[str, str] | None = None
) -> None:
    """A refusal in the shape FastAPI itself uses: {"detail": "..."}."""
    body = json.dumps({"detail": detail}).encode()
    raw = [
        (b"content-type", b"application/json"),
        (b"content-length", str(len(body)).encode()),
        (b"cache-control", b"no-store"),
        (b"x-content-type-options", b"nosniff"),
    ]
    raw.extend((key.encode(), value.encode()) for key, value in (headers or {}).items())
    await send({"type": "http.response.start", "status": status, "headers": raw})
    await send({"type": "http.response.body", "body": body})


# ---------------------------------------------------------------------------
# 1. Host check
# ---------------------------------------------------------------------------

# Names this server answers to without being told: itself, and addresses on a
# private network (a phone on the same wifi asks for http://192.168.x.x:8000).
# Anything public has to be named in PORTAL_ALLOWED_HOSTS - a tunnel's hostname,
# say - because a public name is exactly what a rebinding attack arrives with.
_LOCAL_NAMES = frozenset({"localhost"})


def _host_of(value: str) -> str:
    """The host part of a Host header, without port or brackets, lower-cased."""
    value = value.strip().lower()
    if value.startswith("["):  # [::1]:8000
        return value[1:].split("]", 1)[0]
    if value.count(":") == 1:
        return value.split(":", 1)[0]
    return value


def _host_entry(entry: str) -> str:
    """One PORTAL_ALLOWED_HOSTS entry as a bare host name, lower-cased."""
    # cloudflared prints its address as a link. Pasted as it is
    # (https://name.trycloudflare.com/), the entry never equals the bare name a
    # request carries, and every request through the tunnel was refused - so the
    # scheme, the path and the port are dropped here.
    entry = entry.strip()
    if "://" in entry:
        entry = entry.split("://", 1)[1]
    return _host_of(entry.split("/", 1)[0])


def _configured_hosts() -> tuple[str, ...]:
    """PORTAL_ALLOWED_HOSTS as a tuple of bare lower-cased names; '*.x' matches subdomains."""
    raw = os.environ.get(ALLOWED_HOSTS_ENV, "")
    names = (_host_entry(item) for item in raw.split(","))
    return tuple(name for name in names if name)


def host_allowed(host: str) -> bool:
    """Whether this server answers to ``host``."""
    if not host:
        return False
    configured = _configured_hosts()
    if "*" in configured:
        return True
    for entry in configured:
        if entry.startswith("*.") and (host.endswith(entry[1:]) or host == entry[2:]):
            return True
        if host == entry:
            return True
    if host in _LOCAL_NAMES:
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return address.is_loopback or address.is_private or address.is_link_local


class TrustedHostMiddleware:
    """Refuse any request whose Host header names a host this server is not."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in {"http", "websocket"}:
            await self.app(scope, receive, send)
            return
        host = _host_of(_headers(scope).get("host", ""))
        if host_allowed(host):
            await self.app(scope, receive, send)
            return
        security_log.record(
            "host_refused",
            client=client_address(scope),
            detail=f"a request for host {security_log.clean(host, 80) or '(none)'}",
        )
        if scope["type"] == "http":
            await _send_json(send, 400, "This server does not answer to that host name.")


# ---------------------------------------------------------------------------
# 2. Body limits
# ---------------------------------------------------------------------------

MB = 1024 * 1024
# A page upload: the 12 MB evidence limit plus the multipart envelope around it.
UPLOAD_LIMIT = 13 * MB
# Saving a draft carries every page's reading, pictures of the crops included.
DRAFT_LIMIT = 6 * MB
# Everything else is a small JSON body.
DEFAULT_LIMIT = 1 * MB

_UPLOAD_PATHS = re.compile(r"^/api/(extract|photo|nominations/[^/]+/evidence)$")
_DRAFT_PATHS = re.compile(r"^/api/nominations(/[^/]+)?$")


def body_limit(path: str) -> int:
    """How many bytes a request to ``path`` may carry."""
    if _UPLOAD_PATHS.match(path):
        return UPLOAD_LIMIT
    if _DRAFT_PATHS.match(path):
        return DRAFT_LIMIT
    return DEFAULT_LIMIT


def _too_large(limit: int) -> str:
    """What an oversized request is told."""
    return f"That request is larger than {max(1, limit // MB)} MB, the most this route takes."


class BodyTooLarge(StarletteHTTPException):
    """Raised inside the receive wrapper when a body without a length runs over.

    An HTTP exception on purpose: FastAPI turns any other error raised while it
    reads a body into a 400, and this is a 413 wherever it surfaces.
    """

    def __init__(self, limit: int) -> None:
        super().__init__(status_code=413, detail=_too_large(limit))


class BodyLimitMiddleware:
    """Refuse a request body larger than its route could need, before the route reads it."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        limit = body_limit(scope.get("path", ""))
        declared = _headers(scope).get("content-length")
        if declared is not None:
            try:
                size = int(declared)
            except ValueError:
                await _send_json(send, 400, "The request's Content-Length is not a number.")
                return
            if size > limit:
                self._refused(scope, size, limit)
                await _send_json(send, 413, _too_large(limit))
                return

        received = 0
        started = False

        async def counted_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    self._refused(scope, received, limit)
                    raise BodyTooLarge(limit)
            return message

        async def tracking_send(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, counted_receive, tracking_send)
        except BodyTooLarge:
            # Reached only where no FastAPI route turned it into its own 413 first.
            if not started:
                await _send_json(send, 413, _too_large(limit))

    @staticmethod
    def _refused(scope: Scope, size: int, limit: int) -> None:
        """Note an oversized body in the security log."""
        security_log.record(
            "body_too_large",
            client=client_address(scope),
            detail=(
                f"{size} bytes to {security_log.clean(scope.get('path', ''), 80)}; "
                f"limit {limit}"
            ),
        )


# ---------------------------------------------------------------------------
# 3. Rate limits
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Bucket:
    """One kind of request and how many of it one address may make."""

    name: str
    capacity: int  # the burst
    per_seconds: float  # the time a full bucket takes to refill


# Ordered: the first rule whose method and path match decides the bucket.
BUCKETS: tuple[tuple[frozenset[str], re.Pattern[str], Bucket], ...] = (
    # Signing in, creating an account and using a setup code all check a password
    # or a code, each a third of a second of scrypt, so they share one small bucket.
    (
        frozenset({"POST"}),
        re.compile(r"^/api/(login|session|accounts/register|accounts/activate)$"),
        Bucket("sign-in", 10, 60),
    ),
    # Checking a page already held reads it again and opens the issuer's site in a
    # browser, so it costs what an upload costs and shares its bucket.
    (
        frozenset({"POST"}),
        re.compile(r"^/api/(extract|photo|nominations/[^/]+/evidence(/[^/]+/check)?)$"),
        Bucket("upload", 30, 60),
    ),
    (
        frozenset({"POST"}),
        re.compile(
            r"^/api/(note/polish|claim/draft|admin/discovery/run"
            r"|hod/profile/statements(/preview)?|admin/hods/[^/]+/statements(/preview)?"
            r"|analytics/ask|analytics/reasons/summary|review/note)$"
        ),
        Bucket("model", 20, 60),
    ),
    # Asked again as the student changes their standing, so it shares the bucket of
    # the other pure evaluation rather than the write bucket its method would pick.
    (
        frozenset({"POST"}),
        re.compile(r"^/api/(prepare|categories/open)$"),
        Bucket("prepare", 120, 60),
    ),
    (frozenset({"GET"}), re.compile(r"^/api/research/"), Bucket("research", 120, 60)),
    # A report is built in memory from every nomination in reach; a few a minute is
    # a person downloading, hundreds is somebody copying the database out.
    (
        frozenset({"GET"}),
        re.compile(r"^/api/analytics/(report|files/[^/]+)$"),
        Bucket("report", 30, 60),
    ),
    (
        frozenset({"POST", "PUT", "PATCH", "DELETE"}),
        re.compile(r"^/api/"),
        Bucket("write", 60, 60),
    ),
    (frozenset({"GET", "HEAD"}), re.compile(r"^/api/"), Bucket("read", 600, 60)),
    (frozenset({"GET", "HEAD", "OPTIONS"}), re.compile(r".*"), Bucket("page", 1200, 60)),
)
FALLBACK = Bucket("other", 120, 60)
MAX_TRACKED = 50_000


def bucket_for(method: str, path: str) -> Bucket:
    """Which bucket a request draws from."""
    for methods, pattern, bucket in BUCKETS:
        if method in methods and pattern.match(path):
            return bucket
    return FALLBACK


def rate_limits_enabled() -> bool:
    """On unless PORTAL_RATE_LIMIT is set to 0."""
    return _flag(RATE_LIMIT_ENV, True)


def rate_scale() -> float:
    """PORTAL_RATE_LIMIT_SCALE: raise every capacity for a room behind one address."""
    try:
        value = float(os.environ.get(RATE_SCALE_ENV, "") or 1.0)
    except ValueError:
        return 1.0
    return min(max(value, 0.1), 100.0)


class RateLimiter:
    """Token buckets per (bucket, address), in memory."""

    def __init__(self) -> None:
        self._state: dict[tuple[str, str], tuple[float, float]] = {}
        self._lock = threading.Lock()

    def take(self, bucket: Bucket, client: str, now: float | None = None) -> float:
        """0 when a request may go ahead, else the seconds until one token is back."""
        moment = time.monotonic() if now is None else now
        capacity = max(1.0, bucket.capacity * rate_scale())
        rate = capacity / bucket.per_seconds
        key = (bucket.name, client)
        with self._lock:
            tokens, then = self._state.get(key, (capacity, moment))
            tokens = min(capacity, tokens + (moment - then) * rate)
            if tokens >= 1.0:
                self._state[key] = (tokens - 1.0, moment)
                self._prune(moment)
                return 0.0
            self._state[key] = (tokens, moment)
            return (1.0 - tokens) / rate

    def _prune(self, moment: float) -> None:
        """Forget addresses whose buckets would be full again anyway."""
        if len(self._state) <= MAX_TRACKED:
            return
        stale = moment - 600
        self._state = {key: value for key, value in self._state.items() if value[1] > stale}
        if len(self._state) > MAX_TRACKED:  # still too many: drop the oldest half
            ordered = sorted(self._state.items(), key=lambda item: item[1][1])
            self._state = dict(ordered[len(ordered) // 2 :])

    def reset(self) -> None:
        """Forget every bucket. For tests."""
        with self._lock:
            self._state.clear()


LIMITER = RateLimiter()


class RateLimitMiddleware:
    """Answer 429 to an address that has used up its bucket for this kind of request."""

    def __init__(self, app: ASGIApp, limiter: RateLimiter | None = None) -> None:
        self.app = app
        self.limiter = limiter or LIMITER

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not rate_limits_enabled():
            await self.app(scope, receive, send)
            return
        bucket = bucket_for(scope.get("method", "GET"), scope.get("path", ""))
        client = client_address(scope)
        wait = self.limiter.take(bucket, client)
        if wait <= 0:
            await self.app(scope, receive, send)
            return
        seconds = max(1, math.ceil(wait))
        security_log.record(
            "rate_limited",
            client=client,
            detail=f"{bucket.name} requests past {bucket.capacity} a minute",
        )
        await _send_json(
            send,
            429,
            f"Too many requests from this device. Wait {seconds} second"
            f"{'s' if seconds != 1 else ''} and try again.",
            {"retry-after": str(seconds)},
        )


# ---------------------------------------------------------------------------
# 4. Response headers
# ---------------------------------------------------------------------------

# The built frontend's policy. Scripts only from this origin, never inline; the one
# outside origin is Google Fonts, for the stylesheet and the font files. PDFs and
# pictures are shown from blob: URLs the page makes from authorised fetches, which
# is why blob: appears for frames, objects and images and nowhere else.
PAGE_CSP = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
    "font-src 'self' https://fonts.gstatic.com data:; "
    "img-src 'self' data: blob:; "
    "frame-src 'self' blob:; "
    "object-src 'self' blob:; "
    "connect-src 'self'; "
    "worker-src 'self' blob:; "
    "manifest-src 'self'; "
    "base-uri 'none'; "
    "form-action 'self'; "
    "frame-ancestors 'none'"
)

COMMON_HEADERS: tuple[tuple[bytes, bytes], ...] = (
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"no-referrer"),
    (b"cross-origin-opener-policy", b"same-origin"),
    (b"cross-origin-resource-policy", b"same-site"),
    (b"x-permitted-cross-domain-policies", b"none"),
    (
        b"permissions-policy",
        b"camera=(self), microphone=(), geolocation=(), payment=(), usb=(), "
        b"bluetooth=(), serial=(), hid=(), interest-cohort=()",
    ),
)
HSTS = (b"strict-transport-security", b"max-age=31536000")
DOCS_PATHS = frozenset({"/docs", "/redoc", "/docs/oauth2-redirect"})


class SecurityHeadersMiddleware:
    """Add the headers above to every response that does not already set them."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "")
        is_api = path.startswith("/api/")
        secure = scope.get("scheme") == "https"

        async def with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers") or [])
                present = {key.lower() for key, _ in headers}

                def add(key: bytes, value: bytes) -> None:
                    if key not in present:
                        headers.append((key, value))
                        present.add(key)

                for key, value in COMMON_HEADERS:
                    add(key, value)
                add(b"x-frame-options", b"DENY")
                if is_api:
                    add(b"cache-control", b"no-store")
                elif path in DOCS_PATHS:
                    # The API explorer, served only when PORTAL_API_DOCS is on, loads
                    # its script from a CDN; the page policy would blank it.
                    pass
                else:
                    content_type = next(
                        (value for key, value in headers if key.lower() == b"content-type"), b""
                    )
                    if content_type.startswith(b"text/html"):
                        add(b"content-security-policy", PAGE_CSP.encode())
                        add(b"cache-control", b"no-cache")
                if secure:
                    add(*HSTS)
                message["headers"] = headers
            await send(message)

        await self.app(scope, receive, with_headers)


__all__ = [
    "BUCKETS",
    "LIMITER",
    "PAGE_CSP",
    "BodyLimitMiddleware",
    "RateLimitMiddleware",
    "SecurityHeadersMiddleware",
    "TrustedHostMiddleware",
    "body_limit",
    "bucket_for",
    "client_address",
    "host_allowed",
]
