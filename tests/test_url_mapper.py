"""Scoring tests on made-up URLs ('widget', 'gadget'), not real docs paths."""

import math

from snowrag.url_mapper import (build_idf, parse_sitemap, score, specificity, tokenize,
                                top_matches, url_tokens)

STOP = {"the", "and", "of", "outline", "use"}
BASE = "https://docs.example.org/en/"
URLS = [BASE + p for p in [
    "user-guide/widget-loading-intro",
    "user-guide/widget-loading-considerations",
    "user-guide/gadget-intro",
    "user-guide/data-overview",
    "user-guide/data-more",
    "reference/sql/create-widget",
    "addons/acme9/widget",
]]
DOCS = {u: url_tokens(u, STOP) for u in URLS}
IDF = build_idf(DOCS)
UNSEEN = math.log(len(DOCS))


def test_tokenize_drops_stopwords_and_stems():
    assert tokenize("Outline the Loading of Widgets", STOP) == ["load", "widget"]


def test_url_tokens_skip_host_and_language():
    assert url_tokens(BASE + "user-guide/widget-loading-intro", STOP) == \
        ["user", "guid", "widget", "load", "intro"]


def test_parse_sitemap():
    xml = "<urlset><url><loc>https://x.org/en/a</loc></url><url><loc>https://x.org/en/b&amp;c</loc></url></urlset>"
    assert parse_sitemap(xml) == ["https://x.org/en/a", "https://x.org/en/b&c"]


def test_rare_words_weigh_more_than_common_words():
    assert IDF["gadget"] > IDF["widget"] > IDF["user"]


def test_score_is_share_of_query_information():
    query = tokenize("widget loading considerations", STOP)
    assert score(query, DOCS[BASE + "user-guide/widget-loading-considerations"], IDF, UNSEEN) == 1.0
    partial = score(query, DOCS[BASE + "user-guide/widget-loading-intro"], IDF, UNSEEN)
    assert 0.0 < partial < 1.0


def test_unknown_word_lowers_the_score():
    """A typo can't be matched by any URL, so it caps the best possible score."""
    clean = tokenize("gadget", STOP)
    typo = tokenize("gadget gaddget", STOP)
    doc = DOCS[BASE + "user-guide/gadget-intro"]
    assert score(clean, doc, IDF, UNSEEN) == 1.0
    assert score(typo, doc, IDF, UNSEEN) < 0.6


def test_ties_prefer_the_general_page():
    """Every widget URL scores 1.0 for 'widget'; the page with the most common
    extra words wins over the page with a rare extra word ('acme9')."""
    q = tokenize("widget", STOP)
    assert specificity(q, DOCS[BASE + "addons/acme9/widget"], IDF) > \
        specificity(q, DOCS[BASE + "user-guide/widget-loading-intro"], IDF)
    urls = [u for u, _ in top_matches(q, DOCS, IDF, k=10, min_score=0.5)]
    assert urls.index(BASE + "addons/acme9/widget") > urls.index(BASE + "user-guide/widget-loading-intro")


def test_min_score_and_k():
    hits = top_matches(tokenize("widget loading", STOP), DOCS, IDF, k=2, min_score=0.9)
    assert len(hits) == 2 and all(s >= 0.9 for _, s in hits)
    assert top_matches(tokenize("nothing matches this", STOP), DOCS, IDF, k=3, min_score=0.5) == []


# ---------- merge_review: re-running `map` keeps the human review ----------

from snowrag.url_mapper import merge_review  # noqa: E402


def _fresh_map() -> list[dict]:
    """What a fresh mapper run produces: no notes, everything included."""
    return [{"id": "1.0", "guide_links": [
                {"url": BASE + "guide/a", "note": "in sitemap", "source": "guide_link", "include": True}],
             "objectives": [{"id": "1.1", "candidates": [
                {"url": BASE + "w1", "score": 0.9, "source": "sitemap", "include": True},
                {"url": BASE + "w2", "score": 0.6, "source": "sitemap", "include": True}]}]}]


def _reviewed_map() -> dict:
    return {"domains": [{"id": "1.0", "guide_links": [
                {"url": BASE + "guide/a", "note": "not relevant", "source": "guide_link", "include": False}],
             "objectives": [{"id": "1.1", "candidates": [
                {"url": BASE + "w1", "score": 0.8, "source": "sitemap", "include": True},   # untouched
                {"url": BASE + "w2", "score": 0.6, "source": "sitemap", "include": False, "note": "off-topic"},
                {"url": BASE + "gone", "score": 0.5, "source": "sitemap", "include": False, "note": "x"},
                {"url": BASE + "hand", "source": "manual", "include": True, "note": "added"}]},
                {"id": "9.9", "candidates": [{"url": BASE + "orphan", "source": "manual", "include": True}]}]}]}


def test_merge_keeps_rejections_notes_and_manual_entries():
    new = _fresh_map()
    kept, warnings = merge_review(new, _reviewed_map())
    cands = {c["url"]: c for c in new[0]["objectives"][0]["candidates"]}
    assert cands[BASE + "w1"]["score"] == 0.9 and "note" not in cands[BASE + "w1"]   # fresh, untouched
    assert cands[BASE + "w2"]["include"] is False and cands[BASE + "w2"]["note"] == "off-topic"
    assert cands[BASE + "hand"]["source"] == "manual"                               # re-added
    assert BASE + "gone" not in cands       # rejected match no longer generated: nothing to reject
    assert new[0]["guide_links"][0]["include"] is False
    assert kept == 3                        # guide link + w2 + hand
    assert warnings == [f"objective 9.9 no longer exists: dropped {BASE}orphan"]


def test_merge_on_first_run_is_a_no_op():
    new = _fresh_map()
    assert merge_review(new, None) == (0, [])
    assert new == _fresh_map()
