# Learning log

One entry per step: what was built, what surprised us, and what to remember.

---

## Step 1: Setup and ingestion (2026-11-24)

**Built:** `python -m snowrag check | guide | map | crawl | stats`. The study guide
(DEA-C01, Sept 2022) is parsed into 5 domains / 24 objectives / 62 bullets / 52 docs
links. Objectives are mapped to doc pages, which are crawled politely and saved as
markdown plus a manifest.

**Corpus:** 145 pages, 537,768 tokens (Qwen2.5 tokenizer), about 1,344 chunks at
400 tokens. Data Movement has 57 pages / 237k tokens. Security has only 13 pages /
29k tokens, and objectives 4.1 and 4.2 have no sitemap match at all. The largest
page is `sql-reference/parameters` at 42k tokens, ten times the chat model's whole
context window. Crawl: 141 network requests at 1 every 2 s, 0 errors; re-runs hit
the cache.

### Lessons learned

1. **Two phases, not one.** Everything in Step 1 is *build time*: it decides what
   goes into the corpus. Nothing here runs when a question is asked. The study guide
   is a scoping tool, not part of the answer.
2. **Environment variables are read at process start.** `setx` saved the Ollama
   settings, but the server kept running with the old values until it was restarted.
   `check` now reads the running server's startup log instead of trusting the environment.
3. **The standard library's robots.txt parser ignores `*` wildcards.** It would have
   allowed `/en/sql-reference/commands-*`. We use `protego`, and a test documents
   the difference.
4. **YAML 1.1 turns the bare word `on` into `True`.** The stopword "on" broke config
   loading. Pydantic caught it at startup instead of letting it fail silently.
5. **Look at the data before writing the parser.** pdfplumber gives each text line
   and each link a vertical position. Matching links to lines by position is what
   lets us know which domain a "Study Resources" link belongs to.
6. **Old links rot.** 16 of the guide's 2022 docs links now redirect (e.g.
   `user-guide-data-load.html` → `guides-overview-loading-data`). Normalise, follow
   redirects, check against the current sitemap.
7. **Lexical matching fails on vocabulary mismatch.** IDF-weighted slug matching
   finds "Snowpipe" or "Time Travel" easily, but not "system defined roles" or
   "Dynamic Data Masking" (the URLs use other words). It also confuses word senses:
   "Rollback" matched the transaction `ROLLBACK` command. No single score threshold
   separates good from bad matches: same lesson as cosine similarity in the
   embedding demo. That's why `url_map.json` gets a human review.
8. **Ties need a principled tie-breaker.** For "Tasks", dozens of URLs score 1.0.
   Shorter paths picked a MySQL-connector page. Preferring URLs whose *other* words
   are common (low IDF) picks the general page instead.
9. **For Step 2:** markdown code blocks contain lines starting with `#` (Python and
   shell comments). A heading-aware chunker must ignore `#` inside ``` fences, or it
   will split pages in the middle of code examples.
10. **Don't escape identifiers.** markdownify escapes `_` by default
    (`COPY\_HISTORY`), which would break exact keyword search in Step 3. We turn
    escaping off.

### Exercise: reviewing url_map.json (2026-11-24)

- Added 15 pages by hand (`"source": "manual"`, with a `"note"` saying which
  bullet each one covers), rejected 1 candidate, excluded 1 junk match.
  Corpus: 145 → **159 pages**, 537,768 → **614,254 tokens**.
  Security: 13 → 25 pages, 28,549 → 84,789 tokens.
- **Verify before adding.** Each page's real title, H2s and key-term counts were
  checked first. Example: `security-column-intro` has an H2 "Choosing Dynamic Data
  Masking or External Tokenization", word for word what objective 4.3 asks.
- **"General" by IDF is not "general" to a human.** The tie-break prefers URLs
  whose extra words are common. For "Tasks" that's `sql/create-task` (extra: sql,
  reference), while `tasks-intro` ranked 11th of 59 because "intro" is rare in
  URLs. Result: the Tasks, Streams and Snowpipe intro pages were missing.
  Possible fix: treat page-type words (intro, overview) as stopwords.
- **Known limitation:** `map` rebuilds url_map.json from scratch, so re-running it
  erases manual entries. The mapper's original output is saved in
  `data/interim/url_map.before_review.json` for diffing.
- **Re-crawl cost: 0 network requests.** The verification step had already
  fetched the new pages through the same cache.
- **Still thin:** objective 2.1 now has no page tagged to it (its only candidate
  was junk); domain 2's guide links (QUERY_HISTORY, account usage, warehouses)
  partly cover it.
