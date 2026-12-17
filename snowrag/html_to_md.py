"""Docs page HTML -> clean markdown that keeps the title, heading hierarchy and code.

Steps (each a small function below):
  1. find_article     keep only <article data-testid="article-content">; this drops
                      the site header, left nav, "on this page" sidebar and footer
  2. remove_noise     delete UI controls inside the article (copy/expand buttons,
                      icons, screen-reader labels, the ¶ anchor next to headings)
  3. mark_admonitions turn "Important"/"Note" boxes into "> **Important**" quotes
  4. markdownify      convert, with code blocks fenced and tagged with their language

The selectors were chosen by inspecting a real page (data-load-snowpipe-intro).
If the site's layout changes, find_article() returns None and the crawl reports it.
"""

import re

import yaml
from bs4 import BeautifulSoup, Tag
from markdownify import MarkdownConverter

# UI elements inside the article that are not content.
NOISE_SELECTORS = [
    "a.headerlink",                      # the ¶ permalink after each heading
    "button", "svg", "img", "script", "style",
    "span.sr-only",                      # screen-reader labels: "Copy code", "Expand", ...
    "div.codeblock-actions-bar",
    "div.scrollable-table-toggle-fab", "div.scrollable-table-show-more-fab",
    "div.scrollable-table-bottom-fade",
]


def find_article(soup: BeautifulSoup) -> Tag | None:
    return soup.find("article", attrs={"data-testid": "article-content"})


def remove_noise(article: Tag) -> None:
    for selector in NOISE_SELECTORS:
        for el in article.select(selector):
            el.decompose()


def mark_admonitions(article: Tag) -> None:
    """<div class="admonition important"><p class="admonition-title">Important</p>...
    -> a blockquote starting with a bold title, so the warning survives as text."""
    for box in article.select("div.admonition"):
        title = box.find("p", class_="admonition-title")
        if title:
            strong = BeautifulSoup("", "html.parser").new_tag("strong")
            strong.string = title.get_text(strip=True)
            title.clear()
            title.append(strong)
        box.name = "blockquote"


def code_language(pre: Tag) -> str:
    """Language of a code block, from a wrapper like <div class="highlight-sql ...">."""
    for parent in pre.parents:
        for cls in parent.get("class", []) or []:
            if cls.startswith("highlight-") and cls != "highlight-default":
                return cls[len("highlight-"):]
    return ""


def page_title(article: Tag) -> str:
    h1 = article.find("h1")
    return h1.get_text(" ", strip=True) if h1 else ""


def tidy(markdown: str) -> str:
    """Strip trailing spaces and collapse runs of blank lines."""
    lines = [ln.rstrip() for ln in markdown.splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip() + "\n"


def html_to_markdown(html: str) -> tuple[str, str] | None:
    """Returns (title, markdown) or None if the page has no docs article."""
    soup = BeautifulSoup(html, "html.parser")
    article = find_article(soup)
    if article is None:
        return None
    remove_noise(article)
    mark_admonitions(article)
    converter = MarkdownConverter(
        heading_style="ATX",             # "## Heading", which Step 2's chunker splits on
        bullets="-",
        strip=["a"],                     # keep link text, drop the URL (noise for retrieval)
        code_language_callback=code_language,
        # Don't escape _ and *: we want COPY_HISTORY, not COPY\_HISTORY, so that
        # keyword search (BM25, Step 3) still matches exact identifiers.
        escape_underscores=False, escape_asterisks=False, escape_misc=False,
    )
    return page_title(article), tidy(converter.convert_soup(article))


# ---------- front matter: metadata block at the top of each .md file ----------

def with_front_matter(meta: dict, body: str) -> str:
    header = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True).strip()
    return f"---\n{header}\n---\n\n{body}"


def split_front_matter(text: str) -> tuple[dict, str]:
    """Inverse of with_front_matter: (metadata dict, markdown body)."""
    if not text.startswith("---\n"):
        return {}, text
    end = text.find("\n---\n", 4)
    if end == -1:
        return {}, text
    return yaml.safe_load(text[4:end]) or {}, text[end + len("\n---\n"):].lstrip("\n")
