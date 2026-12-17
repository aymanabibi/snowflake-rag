"""Small URL helpers shared by the mapper, the fetcher and the crawler."""

import hashlib
import re
from urllib.parse import urlsplit, urlunsplit


def normalize_doc_url(url: str) -> str:
    """Canonical form of a docs URL, so the same page always gets the same key.

    https, lowercase host, no query string, no #fragment, no trailing slash,
    and no legacy '.html' suffix (the 2022 study guide links still use it).
    """
    parts = urlsplit(url.strip())
    path = parts.path
    if path.endswith(".html"):
        path = path[: -len(".html")]
    path = path.rstrip("/") or "/"
    return urlunsplit(("https", parts.netloc.lower(), path, "", ""))


def host_of(url: str) -> str:
    return urlsplit(url).netloc.lower()


def is_allowed_host(url: str, allowed_hosts: list[str]) -> bool:
    return host_of(url) in {h.lower() for h in allowed_hosts}


def page_slug(url: str) -> str:
    """Readable file name for a page: '/en/user-guide/a-b' -> 'user-guide__a-b'."""
    path = urlsplit(url).path.strip("/")
    if path.startswith("en/"):
        path = path[len("en/"):]
    slug = re.sub(r"[^A-Za-z0-9._-]+", "__", path.replace("/", "__"))
    return slug or "index"


def cache_name(url: str) -> str:
    """Cache file stem: readable slug plus a short hash, so two URLs never collide."""
    digest = hashlib.sha1(url.encode("utf-8")).hexdigest()[:10]
    readable = re.sub(r"[^A-Za-z0-9-]+", "_", urlsplit(url).netloc + urlsplit(url).path)
    return f"{readable.strip('_')[:80]}__{digest}"
