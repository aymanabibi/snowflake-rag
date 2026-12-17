"""Fetcher tests: robots.txt rules, rate limiting, retries and the disk cache.
No network: a fake session returns queued responses."""

import urllib.robotparser
from pathlib import Path

import pytest

from snowrag.config import CrawlConfig
from snowrag.fetcher import (FetchError, FetchNotAllowed, PoliteFetcher, RateLimiter,
                             RobotsPolicy, parse_retry_after)

ROBOTS = (Path(__file__).parent / "fixtures" / "docs_snowflake_robots.txt").read_text(encoding="utf-8")
UA = "snowrag-test"
BLOCKED = "https://docs.snowflake.com/en/sql-reference/commands-example"
ALLOWED = "https://docs.snowflake.com/en/user-guide/example-page"


# ---------- robots.txt ----------

def test_protego_respects_the_wildcard_rule():
    robots = RobotsPolicy(ROBOTS, UA)
    assert not robots.allows(BLOCKED)
    assert robots.allows(ALLOWED)


def test_stdlib_parser_would_get_it_wrong():
    """Why we don't use urllib.robotparser: it reads '*' literally, so the
    blocked page looks allowed. If this test ever fails, Python fixed it."""
    rp = urllib.robotparser.RobotFileParser()
    rp.parse(ROBOTS.splitlines())
    assert rp.can_fetch(UA, BLOCKED)


# ---------- rate limiting & Retry-After ----------

class FakeClock:
    def __init__(self):
        self.now, self.slept = 0.0, []

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.slept.append(round(seconds, 3))
        self.now += seconds


def test_rate_limiter_spaces_out_calls():
    clock = FakeClock()
    limiter = RateLimiter(2.0, clock=clock.time, sleep=clock.sleep)
    limiter.wait()               # first call: no wait
    clock.now += 0.5             # 0.5 s of work
    limiter.wait()               # must wait the remaining 1.5 s
    clock.now += 3.0             # slow work, already past the interval
    limiter.wait()
    assert clock.slept == [1.5]


def test_parse_retry_after():
    assert parse_retry_after("120") == 120.0
    assert parse_retry_after(None) is None
    assert parse_retry_after("not a date") is None
    assert parse_retry_after("Wed, 21 Oct 2015 07:28:00 GMT") == 0.0   # in the past


# ---------- fetch flow with a fake session ----------

class FakeResponse:
    def __init__(self, status, text="", url=None, headers=None):
        self.status_code, self.text, self.url = status, text, url
        self.headers = headers or {"Content-Type": "text/html"}
        self.ok = 200 <= status < 400


class FakeSession:
    """Answers robots.txt from the fixture, everything else from a queue."""
    def __init__(self, queue):
        self.headers, self.queue, self.calls = {}, list(queue), []

    def get(self, url, timeout):
        self.calls.append(url)
        if url.endswith("/robots.txt"):
            return FakeResponse(200, ROBOTS, url, {"Content-Type": "text/plain"})
        resp = self.queue.pop(0)
        resp.url = resp.url or url
        return resp


def make_fetcher(tmp_path, queue, **overrides):
    cfg = CrawlConfig(allowed_hosts=["docs.snowflake.com"],
                      robots_url="https://docs.snowflake.com/robots.txt",
                      sitemap_url="https://docs.snowflake.com/en/sitemap.xml",
                      user_agent=UA, min_delay_seconds=0.0, timeout_seconds=1,
                      max_retries=2, backoff_seconds=1.0, **overrides)
    session = FakeSession(queue)
    slept = []
    return PoliteFetcher(cfg, tmp_path, session=session, sleep=slept.append), session, slept


def test_disallowed_url_never_hits_the_network(tmp_path):
    fetcher, session, _ = make_fetcher(tmp_path, [])
    with pytest.raises(FetchNotAllowed):
        fetcher.fetch(BLOCKED)
    with pytest.raises(FetchNotAllowed):
        fetcher.fetch("https://evil.example.com/page")
    assert all(c.endswith("robots.txt") for c in session.calls)


def test_retries_then_succeeds_and_honours_retry_after(tmp_path):
    queue = [FakeResponse(503), FakeResponse(429, headers={"Retry-After": "7"}),
             FakeResponse(200, "<html>ok</html>")]
    fetcher, _, slept = make_fetcher(tmp_path, queue)
    result = fetcher.fetch(ALLOWED)
    assert (result.status, result.text) == (200, "<html>ok</html>")
    assert slept == [1.0, 7.0]           # exponential backoff, then the server's Retry-After


def test_gives_up_after_max_retries(tmp_path):
    fetcher, _, _ = make_fetcher(tmp_path, [FakeResponse(500)] * 3)
    with pytest.raises(FetchError):
        fetcher.fetch(ALLOWED)


def test_second_fetch_comes_from_cache(tmp_path):
    fetcher, session, _ = make_fetcher(tmp_path, [FakeResponse(200, "<html>cached</html>")])
    first = fetcher.fetch(ALLOWED)
    again = PoliteFetcher(fetcher.cfg, tmp_path, session=session, sleep=lambda s: None)
    second = again.fetch(ALLOWED)
    assert not first.from_cache and second.from_cache
    assert second.text == "<html>cached</html>"
    assert session.calls.count(ALLOWED) == 1


def test_redirect_out_of_allowlist_is_refused(tmp_path):
    fetcher, _, _ = make_fetcher(tmp_path, [FakeResponse(200, "x", url="https://other.example.com/")])
    with pytest.raises(FetchNotAllowed):
        fetcher.fetch(ALLOWED)
