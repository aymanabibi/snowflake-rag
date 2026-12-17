"""Command line: python -m snowrag <stage> [options]

Stages run in this order; each one writes a file you can open and check:
  check  environment check (Python, Ollama, models, settings, PDF)
  guide  study guide PDF        -> data/domains.json, data/sample_questions.json
  map    domains + sitemap      -> data/url_map.json   (review it before crawling)
  crawl  url_map.json           -> data/processed/*.md + data/manifest.jsonl
  stats  manifest + markdown    -> pages per domain, total tokens
"""

import argparse
import importlib
import sys
from pathlib import Path

from snowrag.config import DEFAULT_CONFIG, load_config

# stage name -> module that implements run(cfg, args)
STAGES = {"check": "env_check", "guide": "study_guide", "map": "url_mapper",
          "crawl": "crawl", "stats": "stats"}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m snowrag", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    sub = parser.add_subparsers(dest="stage", required=True)
    sub.add_parser("check", help="environment check")
    sub.add_parser("guide", help="parse the study guide PDF")
    p = sub.add_parser("map", help="map objectives to doc URLs")
    p.add_argument("--refresh", action="store_true", help="re-download sitemap/robots.txt")
    p = sub.add_parser("crawl", help="download pages and convert them to markdown")
    p.add_argument("--refresh", action="store_true", help="ignore the cache, re-download")
    p.add_argument("--limit", type=int, help="only the first N pages (for a quick try)")
    sub.add_parser("stats", help="pages per domain and token counts")
    return parser


def main(argv: list[str] | None = None) -> int:
    # The Windows console defaults to cp1252, which can't print "●" or "™".
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    args = build_parser().parse_args(argv)
    cfg = load_config(args.config)
    module = importlib.import_module(f"snowrag.{STAGES[args.stage]}")
    return module.run(cfg, args) or 0


if __name__ == "__main__":
    sys.exit(main())
