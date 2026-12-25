"""HTTP hardening: security headers, request size limit, rate limiting,
client IP resolution and admin authentication."""

from __future__ import annotations

import hmac
import re
import time
from collections import OrderedDict

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.config import Settings

CSP = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self'; "
    "img-src 'self' data:; "
    "connect-src 'self'; "  # same-origin ws/wss is covered by 'self' in modern browsers
    "font-src 'self'; "
    "object-src 'none'; "
    "base-uri 'none'; "
    "form-action 'self'; "
    "frame-ancestors 'none'"
)

SECURITY_HEADERS = {
    "Content-Security-Policy": CSP,
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=()",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
}


def client_ip(scope_or_request, settings: Settings) -> str:
    headers = dict(scope_or_request.headers) if hasattr(scope_or_request, "headers") else {}
    if settings.trust_proxy_headers:
        xff = headers.get("x-forwarded-for", "")
        if xff:
            # The right-most entry is the one appended by *our* proxy; the
            # left-most can be forged by the client.
            return xff.split(",")[-1].strip()[:64]
    client = scope_or_request.client
    return client.host if client else "unknown"


class RateLimiter:
    """In-memory token bucket per key. Fine for one process; use Redis when
    you scale horizontally."""

    def __init__(self, max_keys: int = 50_000):
        self._buckets: OrderedDict[str, tuple[float, float]] = OrderedDict()
        self.max_keys = max_keys

    def allow(self, key: str, rate_per_min: float, burst: float | None = None) -> bool:
        burst = burst if burst is not None else max(1.0, rate_per_min / 4)
        now = time.monotonic()
        tokens, last = self._buckets.get(key, (burst, now))
        tokens = min(burst, tokens + (now - last) * rate_per_min / 60)
        allowed = tokens >= 1
        if allowed:
            tokens -= 1
        self._buckets[key] = (tokens, now)
        self._buckets.move_to_end(key)
        while len(self._buckets) > self.max_keys:
            self._buckets.popitem(last=False)
        return allowed


limiter = RateLimiter()


def get_app_settings(request: Request) -> Settings:
    return request.app.state.settings


def rate_limit(bucket: str, per_minute: float | None = None, burst: float | None = None):
    """FastAPI dependency factory: `Depends(rate_limit("checkout", 6))`."""

    def dep(request: Request, settings: Settings = Depends(get_app_settings)) -> None:
        rate = per_minute or settings.rate_limit_per_minute
        if not limiter.allow(f"{bucket}:{client_ip(request, settings)}", rate, burst):
            raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Slow down.", headers={"Retry-After": "10"})

    return dep


_bearer = HTTPBearer(auto_error=False)



def require_admin(
    request: Request,
    creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
    settings: Settings = Depends(get_app_settings),
) -> None:
    # Rate limit admin attempts too, so the token can't be brute forced.
    if not limiter.allow(f"admin:{client_ip(request, settings)}", 30, 10):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Slow down.")
    token = creds.credentials if creds else ""
    if not token or not hmac.compare_digest(token.encode(), settings.admin_token.encode()):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Unauthorized", headers={"WWW-Authenticate": "Bearer"})


class BodySizeLimitMiddleware:
    """Pure ASGI middleware: rejects bodies over max_bytes, including chunked
    uploads with no Content-Length."""

    def __init__(self, app, max_bytes: int):
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        for k, v in scope.get("headers", []):
            if k == b"content-length":
                try:
                    if int(v) > self.max_bytes:
                        return await _send_413(send)
                except ValueError:
                    return await _send_413(send)
        received = 0

        async def limited_receive():
            nonlocal received
            msg = await receive()
            if msg["type"] == "http.request":
                received += len(msg.get("body", b""))
                if received > self.max_bytes:
                    raise _TooLarge()
            return msg

        try:
            await self.app(scope, limited_receive, send)
        except _TooLarge:
            await _send_413(send)


class _TooLarge(Exception):
    pass


async def _send_413(send):
    await send({"type": "http.response.start", "status": 413, "headers": [(b"content-type", b"application/json")]})
    await send({"type": "http.response.body", "body": b'{"detail":"Request too large"}'})


_NAME_RE = re.compile(r"^[A-Za-z0-9 _.\-]{1,24}$")
_BAD_NAMES = re.compile(r"(admin|moderator|anthropic|claude|official|http|www\.)", re.I)


def clean_display_name(name: str | None) -> str | None:
    """Donor names are shown publicly. Strict allowlist; never sent to the LLM."""
    if not name:
        return None
    name = " ".join(name.split())
    if not _NAME_RE.match(name) or _BAD_NAMES.search(name):
        return None
    return name
