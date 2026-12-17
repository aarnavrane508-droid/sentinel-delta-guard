"""Webhook authentication, rate limiting and security headers."""
from __future__ import annotations

import hashlib
import hmac
import threading
import time
from collections import defaultdict, deque

MAX_WEBHOOK_BYTES = 8 * 1024
REPLAY_WINDOW_S = 300


def token_ok(given: str, expected: str) -> bool:
    return bool(expected) and hmac.compare_digest(given.encode(), expected.encode())


def hmac_ok(secret: str, body: bytes, signature: str | None, timestamp: str | None, now: float) -> tuple[bool, str]:
    """Optional second factor: X-Sentinel-Signature = hex HMAC-SHA256(secret, timestamp + '.' + body),
    X-Sentinel-Timestamp within +-5 minutes (replay window)."""
    if not secret:
        return True, ""
    if not signature or not timestamp:
        return False, "missing signature headers"
    try:
        ts = float(timestamp)
    except ValueError:
        return False, "bad timestamp"
    if abs(now - ts) > REPLAY_WINDOW_S:
        return False, "timestamp outside replay window"
    want = hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(want, signature), "signature mismatch"


class RateLimiter:
    """Sliding-window limiter per key (client IP)."""

    def __init__(self, per_minute: int) -> None:
        self.per_minute = per_minute
        self.hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        now = time.time()
        with self._lock:
            q = self.hits[key]
            while q and now - q[0] > 60:
                q.popleft()
            if len(q) >= self.per_minute:
                return False
            q.append(now)
            return True


SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src https://fonts.gstatic.com; img-src 'self' data:; connect-src 'self' wss://socket.india.delta.exchange; frame-ancestors 'none'; "
        "base-uri 'none'; form-action 'self'"
    ),
}
