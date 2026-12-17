"""Stage `crawl`: url_map.json -> data/processed/*.md + data/manifest.jsonl

1. collect_targets  flattens url_map.json into one entry per URL (a page can be
                    listed under several objectives/domains), skipping include=false
2. fetch + convert  through PoliteFetcher (robots, rate limit, cache) and html_to_md
3. merge redirects  two URLs that end on the same page become one document
4. write            processed/ is rebuilt from scratch every run, so a page you
                    exclude in url_map.json disappears. Re-runs are fast because
                    the raw HTML comes from data/cache/.
"""

import json
import os
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from snowrag.config import PROJECT_ROOT, Config
from snowrag.fetcher import FetchError, FetchNotAllowed, PoliteFetcher
from snowrag.html_to_md import html_to_markdown, with_front_matter
from snowrag.urls import normalize_doc_url, page_slug


@dataclass
class Target:
    url: str
    domain_scores: dict[str, float] = field(default_factory=lambda: defaultdict(float))
    objective_ids: set[str] = field(default_factory=set)
    sources: set[str] = field(default_factory=set)

    def primary_domain(self) -> str:
        """Domain with the most evidence. A guide link counts 1.0 (Snowflake put
        it there); a sitemap match counts its score. Ties -> lowest domain id."""
        return min(self.domain_scores, key=lambda d: (-self.domain_scores[d], d))

    def merge(self, other: "Target") -> None:
        for d, s in other.domain_scores.items():
            self.domain_scores[d] += s
        self.objective_ids |= other.objective_ids
        self.sources |= other.sources


def collect_targets(url_map: dict) -> dict[str, Target]:
    targets: dict[str, Target] = {}

    def add(entry: dict, domain_id: str, objective_id: str | None, weight: float) -> None:
        if not entry.get("include", True) or not entry.get("url"):
            return
        url = normalize_doc_url(entry["url"])
        t = targets.setdefault(url, Target(url))
        t.domain_scores[domain_id] += weight
        t.sources.add(entry.get("source", "manual"))
        if objective_id:
            t.objective_ids.add(objective_id)

    for d in url_map["domains"]:
        for link in d["guide_links"]:
            add(link, d["id"], None, 1.0)
        for o in d["objectives"]:
            for c in o["candidates"]:
                add(c, d["id"], o["id"], c.get("score", 1.0))
    return targets


def fetch_documents(targets: dict[str, Target], fetcher: PoliteFetcher) -> tuple[dict, list]:
    """Fetch + convert every target. Returns ({final_url: doc}, [problems])."""
    docs: dict[str, dict] = {}
    problems: list[str] = []
    for i, (url, target) in enumerate(sorted(targets.items()), 1):
        try:
            result = fetcher.fetch(url)
        except (FetchNotAllowed, FetchError) as exc:
            problems.append(f"skipped: {exc}")
            continue
        origin = "cache" if result.from_cache else "network"
        print(f"[{i:>3}/{len(targets)}] {origin:<7} {result.status} {url.split('/en/')[-1]}")
        if result.status != 200 or not result.text:
            problems.append(f"HTTP {result.status}: {url}")
            continue
        final = normalize_doc_url(result.final_url)
        if final in docs:                                  # two URLs, same page
            docs[final]["target"].merge(target)
            continue
        converted = html_to_markdown(result.text)
        if converted is None:
            problems.append(f"no article found (layout changed?): {url}")
            continue
        title, body = converted
        docs[final] = {"target": target, "title": title, "body": body,
                       "fetched_at": result.fetched_at}
    return docs, problems


def write_documents(docs: dict, cfg: Config) -> list[dict]:
    out_dir = cfg.paths.processed_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.md"):                      # rebuild from scratch
        old.unlink()
    rows = []
    for url, doc in sorted(docs.items()):
        t = doc["target"]
        meta = {"title": doc["title"], "url": url, "domain": t.primary_domain(),
                "domains": sorted(t.domain_scores), "objective_ids": sorted(t.objective_ids),
                "sources": sorted(t.sources), "fetched_at": doc["fetched_at"]}
        path = out_dir / f"{page_slug(url)}.md"
        path.write_text(with_front_matter(meta, doc["body"]), encoding="utf-8")
        rows.append({**meta, "path": Path(os.path.relpath(path, PROJECT_ROOT)).as_posix(),
                     "n_chars": len(doc["body"])})
    return rows


def run(cfg: Config, args) -> int:
    url_map = json.loads(cfg.paths.url_map_json.read_text(encoding="utf-8"))
    targets = collect_targets(url_map)
    if getattr(args, "limit", None):
        targets = dict(sorted(targets.items())[: args.limit])
    fetcher = PoliteFetcher(cfg.crawl, cfg.paths.cache_dir, refresh=getattr(args, "refresh", False))

    docs, problems = fetch_documents(targets, fetcher)
    rows = write_documents(docs, cfg)
    with cfg.paths.manifest_jsonl.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")

    print(f"\n{len(targets)} URLs -> {len(rows)} documents "
          f"({len(targets) - len(rows) - len(problems)} merged as redirects/duplicates), "
          f"{len(problems)} problems, {fetcher.network_requests} network requests")
    for p in problems:
        print(f"  ! {p}")
    return 0
