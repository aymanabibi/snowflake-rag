"""Parser tests on synthetic lines laid out like the real guide (placeholder topics)."""

from snowrag.study_guide import (Line, parse_domains, parse_header_info,
                                 parse_sample_questions, parse_weights, question_issues)


def lines(*items) -> list[Line]:
    """Build Line objects; an item is either 'text' or ('text', ['uri', ...])."""
    out = []
    for i, item in enumerate(items):
        text, uris = (item, []) if isinstance(item, str) else item
        out.append(Line(page=i // 40, top=float(i % 40) * 14, text=text, uris=list(uris)))
    return out


GUIDE = lines(
    "EXAMPLE EXAM STUDY GUIDE", "ABC-C01", "Last Updated: January 1, 2000",
    "TABLE OF CONTENTS",
    "1.0 Domain: Alpha Topics 5",                     # TOC line: must be ignored
    "1.0 Alpha Topics 40-45%",                        # weight table row
    "2.0 Beta Topics 55-60%",
    "1.0 Domain: Alpha Topics",
    "1.1 Do the first alpha thing.",
    "● First bullet",
    "● A long bullet that wraps",
    "onto a second line",
    "1.2 Do the second alpha thing.",
    "Page 5",                                         # footer: must be ignored
    "Alpha Topics Study Resources :",
    "Lab Guides",
    ("A two-line lab guide title that", ["https://example.org/lab"]),
    ("continues here (lab guide)", ["https://example.org/lab"]),
    "Reading Assets",
    ("A blog title without its link on the next line", ["https://example.org/blog"]),
    "(blog)",
    "Product Documentation",
    ("Widget reference (Documentation)", ["https://docs.example.org/en/widget.html"]),
    "2.0 Domain: Beta Topics",
    "2.1 Do the beta thing.",
    "SAMPLE QUESTIONS",
)


def test_header_info():
    assert parse_header_info(GUIDE) == {"exam_code": "ABC-C01", "last_updated": "January 1, 2000"}


def test_weights():
    assert parse_weights(GUIDE) == {"1.0": (40, 45), "2.0": (55, 60)}


def test_toc_line_is_not_a_domain():
    domains = parse_domains(GUIDE)
    assert [d["name"] for d in domains] == ["Alpha Topics", "Beta Topics"]


def test_objectives_and_wrapped_bullets():
    alpha = parse_domains(GUIDE)[0]
    assert [o["id"] for o in alpha["objectives"]] == ["1.1", "1.2"]
    assert alpha["objectives"][0]["bullets"] == ["First bullet",
                                                 "A long bullet that wraps onto a second line"]
    assert alpha["objectives"][1]["bullets"] == []


def test_resources_categories_and_multiline_titles():
    res = parse_domains(GUIDE)[0]["resources"]
    assert [(r["category"], r["url"]) for r in res] == [
        ("Lab Guides", "https://example.org/lab"),
        ("Reading Assets", "https://example.org/blog"),
        ("Product Documentation", "https://docs.example.org/en/widget.html"),
    ]
    assert res[0]["title"] == "A two-line lab guide title that continues here (lab guide)"
    assert res[1]["title"].endswith("next line (blog)")     # link-less "(blog)" line merged


def test_parsing_stops_at_sample_questions():
    beta = parse_domains(GUIDE)[1]
    assert [o["id"] for o in beta["objectives"]] == ["2.1"]


QUESTIONS = lines(
    "SAMPLE QUESTIONS 10",                            # TOC entry: not the section start
    "SAMPLE QUESTIONS",
    "1. Which placeholder is right?",
    "SELECT something;",
    "a. The first option",
    "b. The second option that",
    "wraps",
    "2. Second placeholder question?",
    "a. One", "a. Duplicate label", "b. Two",
    "Page 12",
    "Keys: 1) B",
    "2) A",
    "Some disclaimer text.",
)


def test_sample_questions():
    qs = parse_sample_questions(QUESTIONS)
    assert [q["number"] for q in qs] == [1, 2]
    assert qs[0]["stem_lines"] == ["Which placeholder is right?", "SELECT something;"]
    assert qs[0]["options"][1] == {"label": "b", "text": "The second option that wraps"}
    assert (qs[0]["key"], qs[1]["key"]) == ("b", "a")
    assert qs[0]["issues"] == []


def test_duplicate_labels_are_flagged():
    q2 = parse_sample_questions(QUESTIONS)[1]
    assert "option label 'a' appears 2 times" in q2["issues"]
    assert "answer key 'a' is ambiguous" in q2["issues"]


def test_missing_key_is_flagged():
    q = {"number": 9, "options": [{"label": "a", "text": "x"}], "key": None}
    assert question_issues(q) == ["no answer key found"]
