"""Stage `stats`: what did we collect? Pages and tokens per domain, coverage gaps.

Tokens are counted with the chat model's own tokenizer (Qwen2.5), because the
budget that matters is the chat model's 4,096-token context window.
Note: nomic-embed-text uses a different tokenizer (BERT WordPiece), so the same
text has a somewhat different token count there; Step 2 deals with that.
"""

import json
from collections import defaultdict
from typing import Callable

from snowrag.config import PROJECT_ROOT, Config
from snowrag.html_to_md import split_front_matter

TokenCounter = Callable[[str], int]


def fallback_counter(chars_per_token: float) -> TokenCounter:
    """Rough estimate when the real tokenizer is unavailable (~4 chars per token in English)."""
    return lambda text: round(len(text) / chars_per_token)


def load_token_counter(hf_repo: str, chars_per_token: float) -> tuple[TokenCounter, str]:
    """Real tokenizer from Hugging Face (one-time ~7 MB download), else the estimate."""
    try:
        from tokenizers import Tokenizer
        tok = Tokenizer.from_pretrained(hf_repo)
        return (lambda text: len(tok.encode(text, add_special_tokens=False).ids)), hf_repo
    except Exception as exc:  # offline, repo renamed, ... -> don't block the stage
        print(f"(tokenizer unavailable: {exc}; estimating {chars_per_token} chars/token)")
        return fallback_counter(chars_per_token), f"estimate ({chars_per_token} chars/token)"


def summarize(rows: list[dict], domains: list[dict]) -> dict:
    """Pure aggregation over manifest rows that already carry n_tokens."""
    per_domain = defaultdict(lambda: {"pages": 0, "tokens": 0})
    per_objective = defaultdict(int)
    for r in rows:
        per_domain[r["domain"]]["pages"] += 1
        per_domain[r["domain"]]["tokens"] += r["n_tokens"]
        for oid in r.get("objective_ids", []):
            per_objective[oid] += 1
    all_objectives = [o["id"] for d in domains for o in d["objectives"]]
    return {
        "pages": len(rows),
        "tokens": sum(r["n_tokens"] for r in rows),
        "per_domain": dict(sorted(per_domain.items())),
        "pages_per_objective": {oid: per_objective.get(oid, 0) for oid in all_objectives},
        "largest_pages": sorted(rows, key=lambda r: -r["n_tokens"])[:5],
    }


def run(cfg: Config, args) -> int:
    rows = [json.loads(line) for line in
            cfg.paths.manifest_jsonl.read_text(encoding="utf-8").splitlines() if line.strip()]
    guide = json.loads(cfg.paths.domains_json.read_text(encoding="utf-8"))
    count, tokenizer_name = load_token_counter(cfg.tokenizer.hf_repo,
                                               cfg.tokenizer.fallback_chars_per_token)
    for r in rows:   # manifest paths are relative to the project root
        _, body = split_front_matter((PROJECT_ROOT / r["path"]).read_text(encoding="utf-8"))
        r["n_tokens"] = count(body)

    s = summarize(rows, guide["domains"])
    names = {d["id"]: d["name"] for d in guide["domains"]}
    print(f"Tokenizer: {tokenizer_name}\n")
    print(f"{'domain':<34}{'pages':>6}{'tokens':>10}{'avg/page':>10}")
    for did, v in s["per_domain"].items():
        print(f"{did + ' ' + names.get(did, '?'):<34}{v['pages']:>6}{v['tokens']:>10,}"
              f"{v['tokens'] // max(v['pages'], 1):>10,}")
    print(f"{'TOTAL':<34}{s['pages']:>6}{s['tokens']:>10,}")
    print(f"\n~{s['tokens'] // 400:,} chunks at 400 tokens (before overlap)")

    print("\nLargest pages:")
    for r in s["largest_pages"]:
        print(f"  {r['n_tokens']:>7,}  {r['url'].split('/en/')[-1]}")
    thin = {k: v for k, v in s["pages_per_objective"].items() if v == 0}
    print(f"\nObjectives with no page tagged to them: {', '.join(thin) or 'none'}"
          "  (they may still be covered by their domain's guide links)")

    out = cfg.paths.interim_dir / "stats.json"
    out.write_text(json.dumps({**s, "tokenizer": tokenizer_name,
                               "largest_pages": [{"url": r["url"], "n_tokens": r["n_tokens"]}
                                                 for r in s["largest_pages"]]}, indent=2),
                   encoding="utf-8")
    print(f"Saved {out.name}")
    return 0
