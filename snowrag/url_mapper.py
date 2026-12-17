"""Stage `map`: study guide objectives -> candidate doc URLs -> data/url_map.json

Two sources of URLs:
  1. guide links:   the docs links the study guide itself lists per domain.
                    Cleaned (no '.html'), checked against today's sitemap, and
                    followed through redirects when the 2022 URL has moved.
  2. sitemap match: for each objective, its text and each bullet become a query.
                    Every sitemap URL is scored by how much of the query's
                    vocabulary appears in its path ("slug").

Scoring = IDF-weighted overlap. IDF ("inverse document frequency") makes rare
words count more: "snowpipe" appears in few URLs, so matching it means a lot;
"data" appears in thousands, so matching it means little.

    score(query, url) = sum(idf of query words found in the url)
                        / sum(idf of all query words)              -> 0.0 .. 1.0

This is lexical matching, so it fails when the docs use different words
(a vocabulary mismatch). That's what your review of url_map.json is for, and
it's the same weakness that dense embeddings address in Step 2.

Re-running `map` keeps your review: see merge_review().
"""

import html
import json
import math
import re
import shutil
from collections import Counter
from datetime import datetime, timezone

import snowballstemmer

from snowrag.config import Config
from snowrag.fetcher import FetchError, FetchNotAllowed, PoliteFetcher
from snowrag.urls import is_allowed_host, normalize_doc_url

_stemmer = snowballstemmer.stemmer("english")


# ---------- text -> tokens ----------

def tokenize(text: str, stopwords: set[str]) -> list[str]:
    """Lowercase, split on anything that isn't a letter/digit, drop stopwords, stem."""
    words = re.findall(r"[a-z0-9]+", text.lower())
    kept = [w for w in words if len(w) > 1 and w not in stopwords]
    return _stemmer.stemWords(kept)


def url_tokens(url: str, stopwords: set[str]) -> list[str]:
    """Tokens of the URL path after /en/: '/en/user-guide/data-load-snowpipe-intro'
    -> ['user', 'guid', 'data', 'load', 'snowpip', 'intro']."""
    path = re.sub(r"^https?://[^/]+/(en/)?", "", url)
    return tokenize(path, stopwords)


def parse_sitemap(xml_text: str) -> list[str]:
    """All <loc> URLs. A regex is enough for a sitemap and avoids XML-parser attacks."""
    return [html.unescape(u).strip() for u in re.findall(r"<loc>([^<]+)</loc>", xml_text)]


# ---------- scoring ----------

def build_idf(docs: dict[str, list[str]]) -> dict[str, float]:
    """idf(word) = log(N / number of URLs containing the word)."""
    n = len(docs)
    df = Counter(tok for toks in docs.values() for tok in set(toks))
    return {tok: math.log(n / count) for tok, count in df.items()}


def score(query: list[str], doc: list[str], idf: dict[str, float], unseen_idf: float) -> float:
    """Share of the query's information found in the URL (see module docstring).

    A query word that appears in NO url (e.g. the typo 'slq') still counts in
    the denominator with the highest possible idf, so it lowers the score.
    """
    words = set(query)
    total = sum(idf.get(w, unseen_idf) for w in words)
    if total == 0:
        return 0.0
    matched = sum(idf.get(w, unseen_idf) for w in words & set(doc))
    return matched / total


def specificity(query: list[str], doc: list[str], idf: dict[str, float]) -> float:
    """How specialised a URL is beyond the query: idf of its OTHER words.

    For the query "tasks", 'user-guide/tasks-intro' adds only common words
    (user, guide, intro) -> low; 'connectors/mysql6/tasks' adds the rare
    'mysql6' -> high. Used to break ties in favour of the general page.
    """
    return sum(idf.get(w, 0.0) for w in set(doc) - set(query))


def top_matches(query: list[str], docs: dict[str, list[str]], idf: dict[str, float],
                k: int, min_score: float) -> list[tuple[str, float]]:
    """Best k URLs with score >= min_score; ties go to the least specialised page."""
    unseen = math.log(len(docs)) if docs else 0.0
    scored = [(url, score(query, toks, idf, unseen)) for url, toks in docs.items()]
    scored = [(u, s) for u, s in scored if s >= min_score]
    scored.sort(key=lambda us: (-round(us[1], 3), specificity(query, docs[us[0]], idf), us[0]))
    return [(u, round(s, 3)) for u, s in scored[:k]]


# ---------- the two URL sources ----------

def resolve_guide_link(url: str, sitemap: set[str], fetcher: PoliteFetcher) -> tuple[str | None, str]:
    """Turn a 2022 guide link into today's URL. Returns (url or None, note)."""
    clean = normalize_doc_url(url)
    if clean in sitemap:
        return clean, "in sitemap"
    try:
        result = fetcher.fetch(clean)
    except FetchNotAllowed as exc:
        return None, str(exc)
    except FetchError as exc:
        return None, f"fetch failed: {exc}"
    if result.status != 200:
        return None, f"HTTP {result.status}"
    final = normalize_doc_url(result.final_url)
    note = "redirected" if final != clean else "not in sitemap but reachable"
    return final, note


def objective_queries(objective: dict) -> list[str]:
    """The objective sentence plus each bullet, each searched separately."""
    return [objective["text"], *objective["bullets"]]


def match_objective(objective: dict, docs, idf, cfg: Config) -> dict:
    stop = set(cfg.mapping.stopwords)
    best: dict[str, dict] = {}
    unmatched = []
    for query in objective_queries(objective):
        hits = top_matches(tokenize(query, stop), docs, idf,
                           cfg.mapping.candidates_per_query, cfg.mapping.min_score)
        if not hits:
            unmatched.append(query)
        for url, s in hits:
            if url not in best or s > best[url]["score"]:
                best[url] = {"url": url, "score": s, "matched_query": query,
                             "source": "sitemap", "include": True}
    candidates = sorted(best.values(), key=lambda c: (-c["score"], c["url"]))
    return {"id": objective["id"], "text": objective["text"],
            "candidates": candidates, "unmatched_queries": unmatched}


def map_guide_links(domain: dict, sitemap: set[str], fetcher: PoliteFetcher,
                    allowed_hosts: list[str]) -> tuple[list[dict], list[dict]]:
    """Returns (docs links to crawl, other links skipped)."""
    kept, skipped, seen = [], [], set()
    for res in domain["resources"]:
        if not is_allowed_host(res["url"], allowed_hosts):
            skipped.append({"title": res["title"], "url": res["url"], "reason": "not a docs page"})
            continue
        url, note = resolve_guide_link(res["url"], sitemap, fetcher)
        if url is not None and url in seen:       # same page listed twice in a domain
            continue
        if url is not None:
            seen.add(url)
        kept.append({"url": url, "title": res["title"], "original_url": res["url"],
                     "note": note, "source": "guide_link", "include": url is not None})
    return kept, skipped


# ---------- keeping your review across re-runs ----------

def is_review_decision(candidate: dict) -> bool:
    """A candidate a human touched: added by hand, rejected, or annotated.
    (The mapper itself never writes "note" on a candidate, or include=false.)"""
    return (candidate.get("source") == "manual" or candidate.get("include") is False
            or "note" in candidate)


def apply_decision(objective: dict, old: dict) -> bool:
    """Apply one previous decision to a freshly generated objective.

    URL generated again   -> keep the fresh score, restore include + note.
    URL not generated     -> a manual entry is re-added as it was; a rejected
                             sitemap match the mapper no longer finds needs no
                             rejection, so it is dropped.
    Returns True if something was kept.
    """
    for c in objective["candidates"]:
        if c["url"] == old["url"]:
            c["include"] = old.get("include", True)
            if "note" in old:
                c["note"] = old["note"]
            return True
    if old.get("source") == "manual":
        objective["candidates"].append(dict(old))
        return True
    return False


def merge_review(new_domains: list[dict], old_map: dict | None) -> tuple[int, list[str]]:
    """Carry the review in the previous url_map.json into the new one (in place).

    Like a MERGE in SQL: the fresh mapper output is the target, your previous
    decisions are the source, matched on (domain id, objective id, url).
    Guide links: an include=false you set on a resolved link is kept too.
    Returns (decisions kept, warnings about decisions that had nowhere to go).
    """
    if not old_map:
        return 0, []
    objectives = {(d["id"], o["id"]): o for d in new_domains for o in d["objectives"]}
    links = {(d["id"], g["url"]): g for d in new_domains for g in d["guide_links"] if g["url"]}
    kept, warnings = 0, []
    for d in old_map.get("domains", []):
        for g in d.get("guide_links", []):
            new = links.get((d["id"], g.get("url")))
            if new is not None and g.get("include") is False:
                new["include"], new["note"] = False, g.get("note", new["note"])
                kept += 1
        for o in d.get("objectives", []):
            for c in filter(is_review_decision, o.get("candidates", [])):
                target = objectives.get((d["id"], o["id"]))
                if target is None:
                    warnings.append(f"objective {o['id']} no longer exists: dropped {c['url']}")
                elif apply_decision(target, c):
                    kept += 1
    return kept, warnings


def _load_previous(path) -> dict | None:
    """The url_map.json about to be replaced, or None on the first run."""
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


# ---------- stage entry point ----------

def load_sitemap_docs(cfg: Config, fetcher: PoliteFetcher) -> tuple[dict[str, list[str]], int]:
    """Sitemap URLs (minus excluded sections) -> their tokens. Also returns the raw count."""
    sitemap = fetcher.fetch(cfg.crawl.sitemap_url)
    urls = [normalize_doc_url(u) for u in parse_sitemap(sitemap.text or "")]
    stop = set(cfg.mapping.stopwords)
    excluded = tuple(cfg.mapping.exclude_path_prefixes)
    docs = {u: url_tokens(u, stop) for u in urls
            if not re.sub(r"^https?://[^/]+", "", u).startswith(excluded)
            and fetcher.robots.allows(u)}
    return docs, len(urls)


def run(cfg: Config, args) -> int:
    guide = json.loads(cfg.paths.domains_json.read_text(encoding="utf-8"))
    fetcher = PoliteFetcher(cfg.crawl, cfg.paths.cache_dir, refresh=getattr(args, "refresh", False))
    docs, sitemap_total = load_sitemap_docs(cfg, fetcher)
    idf = build_idf(docs)
    print(f"Sitemap: {sitemap_total} URLs, {len(docs)} after excluding "
          f"{', '.join(cfg.mapping.exclude_path_prefixes)} and robots.txt")

    out_domains = []
    for d in guide["domains"]:
        links, skipped = map_guide_links(d, set(docs), fetcher, cfg.crawl.allowed_hosts)
        objectives = [match_objective(o, docs, idf, cfg) for o in d["objectives"]]
        out_domains.append({"id": d["id"], "name": d["name"], "guide_links": links,
                            "objectives": objectives, "skipped_links": skipped})

    previous = _load_previous(cfg.paths.url_map_json)
    kept, warnings = merge_review(out_domains, previous)
    for d in out_domains:
        _print_domain_summary(d)

    url_map = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "how_to_review": ("Set \"include\": false on any page that doesn't belong. To add a page, "
                          "append {\"url\": ..., \"source\": \"manual\", \"include\": true} to an "
                          "objective's candidates. Then run: python -m snowrag crawl. "
                          "Re-running map keeps these decisions."),
        "sitemap_urls": sitemap_total, "searchable_urls": len(docs),
        "domains": out_domains,
    }
    if previous is not None:      # safety net: the file you reviewed, as it was
        backup = cfg.paths.interim_dir / "url_map.previous.json"
        backup.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(cfg.paths.url_map_json, backup)
        print(f"\nKept {kept} review decisions from the previous file (backup: {backup.name}).")
    for w in warnings:
        print(f"   ! {w}")
    cfg.paths.url_map_json.write_text(json.dumps(url_map, indent=2, ensure_ascii=False), encoding="utf-8")
    unique = {c["url"] for d in out_domains for c in _all_entries(d) if c["include"]}
    print(f"\n{len(unique)} unique pages to crawl. Network requests this run: "
          f"{fetcher.network_requests}. Review {cfg.paths.url_map_json.name} before crawling.")
    return 0


def _all_entries(domain: dict) -> list[dict]:
    return domain["guide_links"] + [c for o in domain["objectives"] for c in o["candidates"]]


def _print_domain_summary(d: dict) -> None:
    moved = [g for g in d["guide_links"] if g["note"] == "redirected"]
    broken = [g for g in d["guide_links"] if not g["include"]]
    print(f"\n{d['id']} {d['name']}: {len(d['guide_links'])} guide links "
          f"({len(moved)} redirected, {len(broken)} unusable), "
          f"{len(d['skipped_links'])} non-docs links skipped")
    for g in broken:
        print(f"   ! {g['title']}: {g['note']}")
    for o in d["objectives"]:
        scored = [c for c in o["candidates"] if "score" in c]
        manual = len(o["candidates"]) - len(scored)
        best = f"{scored[0]['score']:.2f} {scored[0]['url'].split('/en/')[-1]}" if scored else "-"
        print(f"   {o['id']:<4} {len(scored):>2} matched + {manual} manual   best: {best}")
        for q in o["unmatched_queries"]:
            print(f"        no match: {q}")
