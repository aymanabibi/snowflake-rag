"""Polite HTTP fetching: robots.txt, one request every N seconds, retries, disk cache.

Order of operations in PoliteFetcher.fetch(url):
  1. host allowlist      -> FetchNotAllowed
  2. robots.txt          -> FetchNotAllowed
  3. disk cache hit      -> return it (no network) unless refresh=True
  4. rate limit, download, retry on 429/5xx/network errors
  5. re-check host + robots on the final URL (after redirects), then cache it

Why protego and not urllib.robotparser: docs.snowflake.com's robots.txt uses
wildcards ("Disallow: /en/sql-reference/commands-*"). The standard library
treats "*" as a literal character, so it would ALLOW those pages.
tests/test_fetcher.py demonstrates both behaviours.
"""

import json
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

import requests
from protego import Protego

from snowrag.config import CrawlConfig
from snowrag.urls import cache_name, is_allowed_host

RETRY_STATUSES = {429, 500, 502, 503, 504}


class FetchNotAllowed(Exception):
    """The URL is off the allowlist or disallowed by robots.txt."""


class FetchError(Exception):
    """Still failing after all retries."""


@dataclass
class FetchResult:
    url: str              # what we asked for
    final_url: str        # where redirects ended
    status: int
    text: str | None
    content_type: str
    fetched_at: str       # ISO 8601, UTC
    from_cache: bool = False


# ---------- small, testable pieces ----------

class RateLimiter:
    """Guarantees at least `min_interval` seconds between two calls to wait()."""

    def __init__(self, min_interval: float, clock=time.monotonic, sleep=time.sleep):
        self.min_interval = min_interval
        self._clock, self._sleep = clock, sleep
        self._last: float | None = None

    def wait(self) -> None:
        if self._last is not None:
            remaining = self._last + self.min_interval - self._clock()
            if remaining > 0:
                self._sleep(remaining)
        self._last = self._clock()


def parse_retry_after(value: str | None) -> float | None:
    """Retry-After is either seconds ("120") or an HTTP date."""
    if not value:
        return None
    if value.strip().isdigit():
        return float(value)
    try:
        delta = parsedate_to_datetime(value) - datetime.now(timezone.utc)
        return max(delta.total_seconds(), 0.0)
    except (TypeError, ValueError):
        return None


class RobotsPolicy:
    def __init__(self, robots_txt: str, user_agent: str):
        self._rules = Protego.parse(robots_txt)
        self.user_agent = user_agent

    def allows(self, url: str) -> bool:
        return self._rules.can_fetch(url, self.user_agent)

    def crawl_delay(self) -> float | None:
        return self._rules.crawl_delay(self.user_agent)


class DiskCache:
    """One body file + one JSON metadata file per URL, with readable names."""

    def __init__(self, directory: Path):
        self.directory = directory

    def _paths(self, url: str) -> tuple[Path, Path]:
        stem = cache_name(url)
        return self.directory / f"{stem}.json", self.directory / f"{stem}.body"

    def get(self, url: str) -> FetchResult | None:
        meta_path, body_path = self._paths(url)
        if not meta_path.exists():
            return None
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        text = body_path.read_text(encoding="utf-8") if body_path.exists() else None
        return FetchResult(**{**meta, "text": text, "from_cache": True})

    def put(self, result: FetchResult) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        meta_path, body_path = self._paths(result.url)
        meta = {k: v for k, v in asdict(result).items() if k not in ("text", "from_cache")}
        meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")
        if result.text is not None:
            body_path.write_text(result.text, encoding="utf-8")


# ---------- the fetcher ----------

class PoliteFetcher:
    def __init__(self, cfg: CrawlConfig, cache_dir: Path, refresh: bool = False,
                 session: requests.Session | None = None, sleep=time.sleep):
        self.cfg = cfg
        self.cache = DiskCache(cache_dir)
        self.refresh = refresh
        self.session = session or requests.Session()
        self.session.headers.update({"User-Agent": cfg.user_agent, "Accept-Language": "en"})
        self._sleep = sleep
        self.limiter = RateLimiter(cfg.min_delay_seconds, sleep=sleep)
        self._robots: RobotsPolicy | None = None
        self.network_requests = 0          # how many real HTTP requests this run made

    @property
    def robots(self) -> RobotsPolicy:
        """robots.txt, fetched once (and cached like any other page)."""
        if self._robots is None:
            result = self._cached_or_download(self.cfg.robots_url)
            self._robots = RobotsPolicy(result.text or "", self.cfg.user_agent)
            delay = self._robots.crawl_delay()
            if delay and delay > self.limiter.min_interval:   # the site's wish wins
                self.limiter.min_interval = delay
        return self._robots

    def check_allowed(self, url: str) -> None:
        if not is_allowed_host(url, self.cfg.allowed_hosts):
            raise FetchNotAllowed(f"host not in allowlist: {url}")
        if not self.robots.allows(url):
            raise FetchNotAllowed(f"disallowed by robots.txt: {url}")

    def fetch(self, url: str) -> FetchResult:
        self.check_allowed(url)
        result = self._cached_or_download(url)
        if result.final_url != url:
            self.check_allowed(result.final_url)   # a redirect may leave the allowed area
        return result

    def _cached_or_download(self, url: str) -> FetchResult:
        if not self.refresh and (cached := self.cache.get(url)):
            return cached
        result = self._download(url)
        self.cache.put(result)
        return result

    def _download(self, url: str) -> FetchResult:
        """GET with rate limiting and retries. 404s are returned, not raised."""
        last_error = ""
        for attempt in range(self.cfg.max_retries + 1):
            self.limiter.wait()
            self.network_requests += 1
            try:
                resp = self.session.get(url, timeout=self.cfg.timeout_seconds)
            except requests.RequestException as exc:
                last_error, wait = str(exc), None
            else:
                if resp.status_code not in RETRY_STATUSES:
                    return FetchResult(
                        url=url, final_url=resp.url, status=resp.status_code,
                        text=resp.text if resp.ok else None,
                        content_type=resp.headers.get("Content-Type", ""),
                        fetched_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
                last_error = f"HTTP {resp.status_code}"
                wait = parse_retry_after(resp.headers.get("Retry-After"))
            if attempt < self.cfg.max_retries:
                self._sleep(wait if wait is not None else self.cfg.backoff_seconds * 2 ** attempt)
        raise FetchError(f"{url}: {last_error} after {self.cfg.max_retries + 1} attempts")
