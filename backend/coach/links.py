"""Checks that a product link found by web search still opens a real product page.

Search indexes keep pages long after a retailer removes the product. Amazon, for example,
answers a removed ASIN with HTTP 404 and its "dogs of Amazon" page. Before a link reaches a
gift card, the app fetches it once and drops links that are clearly gone.

Safety: the checker only fetches URLs that already passed the retailer domain and product-path
checks in agents.py. It still refuses any host that resolves to a private, loopback or link-local
address, never sends credentials or cookies, reads at most a small part of the body, and follows
redirects only within the same retailer domains. A redirect anywhere else counts as unknown.

The check fails open: a timeout, rate limit or bot page (often 403 or 503 from cloud addresses)
is "unknown", and the link is kept. Only a clear 404/410, or a redirect away from a product page,
removes it.
"""

from __future__ import annotations

import ipaddress
import socket
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Literal
from urllib.parse import urljoin, urlsplit

Verdict = Literal["live", "dead", "unknown"]

TIMEOUT_SECS = 6
MAX_REDIRECTS = 3
MAX_BODY_BYTES = 64 * 1024
CACHE_TTL_SECS = 3600
DEAD_STATUSES = {404, 410}
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)

# Pages some retailers serve with HTTP 200 when the product is gone.
SOFT_404_MARKERS = (b"dogsofamazon",)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def host_is_public(host: str) -> bool:
    """True only when every address the host resolves to is a public internet address."""
    try:
        infos = socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
    except OSError:
        return False
    addresses = {info[4][0] for info in infos}
    return bool(addresses) and all(ipaddress.ip_address(a).is_global for a in addresses)


Fetch = Callable[[str], tuple[int, str | None, bytes]]


def _fetch(url: str) -> tuple[int, str | None, bytes]:
    """One GET without redirects: (status, Location header, start of body)."""
    opener = urllib.request.build_opener(_NoRedirect())
    request = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml",
        "Accept-Language": "en-US,en;q=0.9",
    })
    try:
        with opener.open(request, timeout=TIMEOUT_SECS) as response:
            return response.status, response.headers.get("Location"), response.read(MAX_BODY_BYTES)
    except urllib.error.HTTPError as exc:
        body = exc.read(MAX_BODY_BYTES) if exc.fp else b""
        return exc.code, exc.headers.get("Location") if exc.headers else None, body


class LinkChecker:
    def __init__(
        self,
        fetch: Fetch = _fetch,
        is_public: Callable[[str], bool] = host_is_public,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._fetch = fetch
        self._is_public = is_public
        self._clock = clock
        self._cache: dict[str, tuple[float, Verdict]] = {}
        self._lock = threading.Lock()

    def check(self, url: str, allowed: Callable[[str], bool]) -> Verdict:
        """Fetch `url` and say whether the product page still exists.

        `allowed(url)` is the caller's own domain-and-product-path rule. A redirect target that
        fails it means the retailer sent us somewhere that is not this product.
        """
        now = self._clock()
        with self._lock:
            hit = self._cache.get(url)
            if hit and now - hit[0] < CACHE_TTL_SECS:
                return hit[1]
        verdict = self._check(url, allowed)
        with self._lock:
            self._cache[url] = (now, verdict)
        return verdict

    def _check(self, url: str, allowed: Callable[[str], bool]) -> Verdict:
        current = url
        for _ in range(MAX_REDIRECTS + 1):
            parts = urlsplit(current)
            if parts.scheme != "https" or not parts.hostname or not self._is_public(parts.hostname):
                return "unknown"
            try:
                status, location, body = self._fetch(current)
            except Exception:  # noqa: BLE001 - timeouts, resets and TLS errors are all "unknown"
                return "unknown"
            if status in DEAD_STATUSES:
                return "dead"
            if 300 <= status < 400 and location:
                target = urljoin(current, location)
                if allowed(target):
                    current = target  # another product URL on the same retailer
                    continue
                if urlsplit(target).hostname == parts.hostname:
                    return "dead"  # same retailer, but its home, search or error page
                return "unknown"  # sent off-site; we do not follow it

            if status == 200:
                lowered = body.lower()
                return "dead" if any(m in lowered for m in SOFT_404_MARKERS) else "live"
            return "unknown"
        return "unknown"

    def filter_live(self, urls: list[str], allowed: Callable[[str], bool]) -> dict[str, Verdict]:
        """Check several links at once."""
        if not urls:
            return {}
        with ThreadPoolExecutor(max_workers=min(6, len(urls))) as pool:
            verdicts = list(pool.map(lambda u: self.check(u, allowed), urls))
        return dict(zip(urls, verdicts, strict=True))