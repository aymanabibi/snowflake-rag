"""Stage `guide`: study guide PDF -> data/domains.json (+ sample questions).

Two layers, kept apart on purpose:
1. read_lines() is the only code that touches the PDF. It turns every page into
   Line objects (page, vertical position, text, links that sit on that line).
2. Everything else is pure parsing over Line objects, so tests can feed it
   synthetic lines without a PDF.

The regexes below were written after looking at what pdfplumber extracts from
the DEA-C01 guide (see data/interim/study_guide.txt), not from memory.
"""

import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone

from snowrag.config import Config


@dataclass
class Line:
    page: int                    # 0-based page index
    top: float                   # distance from the top of the page, in PDF points
    text: str
    uris: list[str] = field(default_factory=list)   # hyperlinks covering this line


# A trailing page number means a table-of-contents line, e.g. "1.0 Domain: Data Movement 5".
# The real section header has no number at the end, hence "(.*\D)$".
DOMAIN_HEADER = re.compile(r"^(\d+)\.0 Domain:\s*(.*\D)$")
OBJECTIVE = re.compile(r"^(\d+)\.(\d+)\s+(.+)$")              # "1.4 Design, build and ..."
BULLET = re.compile(r"^[●•▪◦]\s*(.+)$")                        # "● Snowpipe"
WEIGHT_ROW = re.compile(r"^(\d+)\.0\s+(.+?)\s+(\d+)\s*-\s*(\d+)%$")   # "1.0 Data Movement 25-30%"
STUDY_RESOURCES = re.compile(r"Study Resources\s*:\s*$")
PAGE_FOOTER = re.compile(r"^Page \d+$")
EXAM_CODE = re.compile(r"\b([A-Z]{3}-C\d{2})\b")              # "DEA-C01"
LAST_UPDATED = re.compile(r"Last Updated:\s*(.+)$")
QUESTION_START = re.compile(r"^(\d+)\.\s+(.+)$")              # "1. Running the below ..."
OPTION = re.compile(r"^([a-e])\.\s+(.+)$")                     # "a. An error: ..."
ANSWER_KEY = re.compile(r"(\d+)\)\s*([A-E])\b")                # "1) B"


def clean(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def is_sample_questions_header(text: str) -> bool:
    return "SAMPLE QUESTIONS" in text and not text[-1:].isdigit()


# ---------- 1. PDF -> Line objects ----------

def read_lines(pdf_path) -> list[Line]:
    """Extract text lines and attach each hyperlink to the line(s) it covers."""
    import pdfplumber  # imported here so the pure parsers below don't need it

    lines: list[Line] = []
    with pdfplumber.open(pdf_path) as pdf:
        for page_no, page in enumerate(pdf.pages):
            links = page.hyperlinks
            for raw in page.extract_text_lines():
                # A link box usually starts ~2pt above the text it covers.
                uris = [h["uri"] for h in links if h["top"] - 2 <= raw["top"] <= h["bottom"]]
                lines.append(Line(page_no, round(raw["top"], 1), clean(raw["text"]), uris))
    return lines


def lines_as_text(lines: list[Line]) -> str:
    """Human-readable dump of what the parser sees (written to data/interim/)."""
    out, page = [], None
    for ln in lines:
        if ln.page != page:
            page = ln.page
            out.append(f"\n=== page {page} ===")
        links = "".join(f"\n        -> {u}" for u in ln.uris)
        out.append(f"[{ln.top:6.1f}] {ln.text}{links}")
    return "\n".join(out).lstrip() + "\n"


# ---------- 2. pure parsers ----------

def parse_header_info(lines: list[Line]) -> dict:
    """Exam code and 'Last Updated' date from the cover page."""
    info = {"exam_code": None, "last_updated": None}
    for ln in lines:
        if ln.page > 0:
            break
        if (m := EXAM_CODE.search(ln.text)) and not info["exam_code"]:
            info["exam_code"] = m.group(1)
        if (m := LAST_UPDATED.search(ln.text)) and not info["last_updated"]:
            info["last_updated"] = m.group(1)
    return info


def parse_weights(lines: list[Line]) -> dict[str, tuple[int, int]]:
    """The 'Estimated Percentage Range' table: {'1.0': (25, 30), ...}."""
    weights = {}
    for ln in lines:
        if m := WEIGHT_ROW.match(ln.text):
            weights[f"{m.group(1)}.0"] = (int(m.group(3)), int(m.group(4)))
    return weights


def parse_domains(lines: list[Line]) -> list[dict]:
    """Walk the lines once, switching between two modes per domain.

    objectives mode: "N.M text" starts an objective, "●" starts a bullet,
                     any other line continues the previous bullet/objective.
    resources mode:  starts at "<Domain> Study Resources:". Lines with links are
                     resources; a link-less line is either a category header
                     ("Lab Guides") or the wrapped tail of a title ("(blog)").
    """
    domains: list[dict] = []
    current = None
    mode = None
    category = None
    for ln in lines:
        text = ln.text
        if not text or PAGE_FOOTER.match(text):
            continue
        if is_sample_questions_header(text):
            break
        if m := DOMAIN_HEADER.match(text):
            current = {"id": f"{m.group(1)}.0", "name": m.group(2).strip(),
                       "objectives": [], "resources": []}
            domains.append(current)
            mode, category = "objectives", None
            continue
        if current is None:
            continue
        if STUDY_RESOURCES.search(text):
            mode = "resources"
            continue
        if mode == "objectives":
            _add_objective_line(current, text)
        else:
            category = _add_resource_line(current, ln, category)
    return domains


def _add_objective_line(domain: dict, text: str) -> None:
    m = OBJECTIVE.match(text)
    if m and f"{m.group(1)}.0" == domain["id"] and m.group(2) != "0":
        domain["objectives"].append({"id": f"{m.group(1)}.{m.group(2)}",
                                     "text": m.group(3).strip(), "bullets": []})
        return
    if not domain["objectives"]:
        return
    objective = domain["objectives"][-1]
    if m := BULLET.match(text):
        objective["bullets"].append(m.group(1).strip())
    elif objective["bullets"]:                       # wrapped bullet
        objective["bullets"][-1] += " " + text
    else:                                            # wrapped objective text
        objective["text"] += " " + text


def _add_resource_line(domain: dict, ln: Line, category: str | None) -> str | None:
    """Handle one line in resources mode; returns the (possibly new) category."""
    resources = domain["resources"]
    if ln.uris:
        for uri in dict.fromkeys(ln.uris):           # de-dup, keep order
            if resources and resources[-1]["url"] == uri:    # same link, next line
                resources[-1]["title"] += " " + ln.text
            else:
                resources.append({"category": category, "title": ln.text, "url": uri})
        return category
    if ln.text.endswith(")") and resources:          # e.g. "(blog)" wrapped onto its own line
        resources[-1]["title"] += " " + ln.text
        return category
    return ln.text                                   # e.g. "Snowflake Documentation"


def parse_sample_questions(lines: list[Line]) -> list[dict]:
    """Official sample questions + the printed answer key, copied verbatim."""
    questions: list[dict] = []
    keys: dict[int, str] = {}
    in_section = in_keys = False
    for ln in lines:
        text = ln.text
        if not text or PAGE_FOOTER.match(text):
            continue
        if is_sample_questions_header(text):
            in_section = True
            continue
        if not in_section:
            continue
        if text.startswith("Keys:"):
            in_keys = True
        if in_keys:
            keys.update({int(n): letter.lower() for n, letter in ANSWER_KEY.findall(text)})
            continue
        _add_question_line(questions, text)
    for q in questions:
        q["key"] = keys.get(q["number"])
        q["issues"] = question_issues(q)
    return questions


def _add_question_line(questions: list[dict], text: str) -> None:
    m = QUESTION_START.match(text)
    if m and int(m.group(1)) == len(questions) + 1:   # numbering must be sequential
        questions.append({"number": int(m.group(1)), "stem_lines": [m.group(2)], "options": []})
        return
    if not questions:
        return
    q = questions[-1]
    if m := OPTION.match(text):
        q["options"].append({"label": m.group(1), "text": m.group(2)})
    elif q["options"]:
        q["options"][-1]["text"] += " " + text        # wrapped option
    else:
        q["stem_lines"].append(text)                  # stem, incl. code / JSON lines


def question_issues(q: dict) -> list[str]:
    """Flag problems in the printed question (we copy, we don't fix)."""
    labels = [o["label"] for o in q["options"]]
    issues = [f"option label '{lb}' appears {labels.count(lb)} times"
              for lb in sorted(set(labels)) if labels.count(lb) > 1]
    if q.get("key") is None:
        issues.append("no answer key found")
    elif labels.count(q["key"]) > 1:
        issues.append(f"answer key '{q['key']}' is ambiguous")
    return issues


# ---------- stage entry point ----------

def build_domains_doc(lines: list[Line], pdf_name: str) -> dict:
    info = parse_header_info(lines)
    weights = parse_weights(lines)
    domains = parse_domains(lines)
    for d in domains:
        low, high = weights.get(d["id"], (None, None))
        d["weight_min"], d["weight_max"] = low, high
    return {"source_pdf": pdf_name, **info,
            "parsed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "domains": domains}


def run(cfg: Config, args) -> int:
    pdf = cfg.paths.study_guide_pdf
    lines = read_lines(pdf)

    cfg.paths.interim_dir.mkdir(parents=True, exist_ok=True)
    (cfg.paths.interim_dir / "study_guide.txt").write_text(lines_as_text(lines), encoding="utf-8")

    doc = build_domains_doc(lines, pdf.name)
    cfg.paths.domains_json.write_text(json.dumps(doc, indent=2, ensure_ascii=False), encoding="utf-8")

    questions = parse_sample_questions(lines)
    for q in questions:
        q["stem"] = "\n".join(q.pop("stem_lines"))
    sample = {"source_pdf": pdf.name,
              "note": "Official sample questions. Answer key copied as printed, NOT verified against the docs.",
              "questions": questions}
    cfg.paths.sample_questions_json.write_text(json.dumps(sample, indent=2, ensure_ascii=False),
                                               encoding="utf-8")

    print(f"Exam {doc['exam_code']}, guide last updated {doc['last_updated']}")
    for d in doc["domains"]:
        n_bullets = sum(len(o["bullets"]) for o in d["objectives"])
        docs_links = sum("docs.snowflake.com" in r["url"] for r in d["resources"])
        print(f"  {d['id']} {d['name']:<28} {d['weight_min']}-{d['weight_max']}%  "
              f"{len(d['objectives'])} objectives, {n_bullets} bullets, "
              f"{len(d['resources'])} resources ({docs_links} docs links)")
    print(f"{len(questions)} sample questions; issues: "
          f"{sum(bool(q['issues']) for q in questions)} flagged")
    for q in questions:
        for issue in q["issues"]:
            print(f"  Q{q['number']}: {issue}")
    print(f"Wrote {cfg.paths.domains_json.name}, {cfg.paths.sample_questions_json.name}, "
          f"interim/study_guide.txt")
    return 0
