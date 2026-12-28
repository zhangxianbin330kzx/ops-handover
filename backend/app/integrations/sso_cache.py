"""Thread-safe single-flight SSO TGC cache with safe invalidation.

Prevents concurrent collectors (duty / alerts / alert_events) from triggering
simultaneous SSO logins that invalidate each other's session tickets, while
never logging tokens or credentials.
"""
from threading import Condition, Lock
from time import monotonic


class SingleFlightTgcCache:
    """In-process single-flight TGC ticket cache with short TTL."""

    def __init__(self, ttl_seconds=180):
        self.ttl_seconds = max(5, int(ttl_seconds))
        self._lock = Lock()
        self._condition = Condition(self._lock)
        self._token = None
        self._expires_at = 0.0
        self._fetched_at = 0.0
        self._in_flight = False
        self._hits = 0
        self._misses = 0
        self._invalidations = 0

    def get(self, fetch_fn, *, force_refresh=False):
        while True:
            with self._lock:
                now = monotonic()
                if not force_refresh and self._token is not None and now < self._expires_at:
                    self._hits += 1
                    return self._token
                if not self._in_flight:
                    self._in_flight = True
                    self._misses += 1
                    break
                # Wait for the single in-flight SSO login to complete.
                self._condition.wait(timeout=15)
                force_refresh = False

        try:
            token = fetch_fn()
            if not isinstance(token, str) or not token.strip():
                raise ValueError("SSO provider returned an empty TGC")
            now = monotonic()
            with self._lock:
                self._token = token
                self._fetched_at = now
                self._expires_at = now + self.ttl_seconds
                self._in_flight = False
                self._condition.notify_all()
            return token
        except Exception:
            with self._lock:
                self._in_flight = False
                self._condition.notify_all()
            raise

    def invalidate(self, failed_token=None):
        """Clear cached token only if it still matches failed_token (or unconditionally if None)."""
        with self._lock:
            if failed_token is None or self._token == failed_token:
                if self._token is not None:
                    self._invalidations += 1
                self._token = None
                self._expires_at = 0.0

    def stats(self):
        """Metadata-only diagnostics; never exposes the token itself."""
        with self._lock:
            now = monotonic()
            cached = self._token is not None and now < self._expires_at
            age = round(now - self._fetched_at, 1) if cached else None
            return {
                "cached": cached,
                "ttl_seconds": self.ttl_seconds,
                "age_seconds": age,
                "hits": self._hits,
                "misses": self._misses,
                "invalidations": self._invalidations,
            }


GLOBAL_TGC_CACHE = SingleFlightTgcCache(ttl_seconds=180)
