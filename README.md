# snowrag: SnowPro Advanced Data Engineer study assistant

A local RAG (retrieval-augmented generation) system over the official exam study
guide and the public Snowflake docs. Everything runs on this machine with Ollama;
no paid APIs. It's a learning project, built in 5 steps (see `LEARNING_LOG.md`).

| Step | What | Status |
|---|---|---|
| 1 | Setup and ingestion: study guide → doc pages → clean markdown | done |
| 2 | Chunking, indexing, first end-to-end RAG | |
| 3 | Better retrieval (BM25, hybrid, rerank), measured | |
| 4 | Streamlit app (Ask / Quiz / Eval) | |
| 5 | RAPTOR | |

## Setup (Windows, PowerShell)

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"

ollama pull qwen2.5:3b
ollama pull nomic-embed-text
ollama pull llama3.2:3b                 # fallback chat model
setx OLLAMA_MAX_LOADED_MODELS 2         # chat + embedding both fit in 8 GB of GPU memory
setx OLLAMA_NUM_PARALLEL 1              # one context-memory slot; we're a single user
# then quit Ollama from the tray and start it again: it reads these only at startup
```

Put the study guide PDF in `data/raw/` and point `paths.study_guide_pdf` in
`config.yaml` at it.

## Step 1 pipeline

Each stage writes a file you can open and check before running the next one.

```powershell
.\.venv\Scripts\python.exe -m snowrag check   # environment: Python, Ollama, models, settings, PDF
.\.venv\Scripts\python.exe -m snowrag guide   # PDF -> data/domains.json, data/sample_questions.json
.\.venv\Scripts\python.exe -m snowrag map     # -> data/url_map.json   <- review this by hand
.\.venv\Scripts\python.exe -m snowrag crawl   # -> data/processed/*.md + data/manifest.jsonl
.\.venv\Scripts\python.exe -m snowrag stats   # pages and tokens per domain
.\.venv\Scripts\python.exe -m pytest          # tests (no network needed)
```

`map` and `crawl` accept `--refresh` to ignore the download cache; `crawl`
accepts `--limit N` for a quick try.

```
study guide PDF ──guide──► domains.json ──map──► url_map.json ──crawl──► processed/*.md
                           (24 objectives)        (you review)            + manifest.jsonl
                                ▲                      ▲
                     docs sitemap + robots.txt ────────┘   (PoliteFetcher, cached)
```

## Layout

```
config.yaml            every tunable (models, paths, crawl politeness, mapping)
snowrag/
  __main__.py          CLI: python -m snowrag <stage>
  config.py            loads + validates config.yaml (unknown keys are errors)
  env_check.py         stage `check`
  study_guide.py       stage `guide`: PDF lines -> domains, objectives, links, sample questions
  url_mapper.py        stage `map`: guide links + IDF-weighted sitemap matching
  fetcher.py           robots.txt (protego), rate limit, retries, disk cache
  html_to_md.py        docs article -> markdown with front matter
  crawl.py             stage `crawl`
  stats.py             stage `stats` (Qwen2.5 tokenizer)
  urls.py              URL normalisation and file names
tests/                 46 tests on synthetic data (+ a copy of the real robots.txt)
data/
  raw/                 the study guide PDF (not in git)
  domains.json         domains, weights, objectives, bullets, the guide's own links
  sample_questions.json  official sample questions + printed key (not in git)
  url_map.json         candidate pages per objective, with include flags
  cache/               raw HTTP responses (not in git)
  processed/           one markdown file per doc page (not in git)
  manifest.jsonl       one line per page: url, title, domain, objective_ids, fetched_at, ...
```

## Data and ethics

- **Sources:** the official study guide (DEA-C01, September 2022) and docs.snowflake.com.
- **Polite crawling:** robots.txt is honoured (including its `*` wildcards); one
  request every 2 seconds; every response is cached so re-runs don't hit the site;
  only pages mapped to exam objectives are downloaded.
- **No exam dumps.** Practice questions are generated from the docs and reviewed by hand (Step 3).
- **The study guide says its content may not be shared with third parties**, so the
  PDF and the verbatim sample questions are git-ignored. `domains.json` and
  `url_map.json` contain the guide's objective wording: keep the repo private if you push it.
