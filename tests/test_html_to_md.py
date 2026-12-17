"""Converter tests on a small page that mimics the docs site's structure,
with neutral placeholder content."""

from snowrag.html_to_md import html_to_markdown, split_front_matter, with_front_matter

PAGE = """
<html><body>
<nav id="masthead">Site navigation</nav>
<main><aside>Sidebar table of contents</aside>
<article data-testid="article-content">
 <section>
  <h1 id="example">Example page<a class="headerlink" href="#example">¶</a></h1>
  <p>Intro with <code>SOME_FUNCTION_NAME</code> and a <a href="/en/other">link text</a>.</p>
  <section>
   <h2 id="first">First section<a class="headerlink" href="#first">¶</a></h2>
   <div class="codeblock-wrapper">
    <div class="codeblock-actions-bar"><button>Copy code<span class="sr-only">Copy code</span></button><svg></svg></div>
    <div class="highlight-sql notranslate"><div class="highlight"><pre><span>SELECT</span> 1;
-- a comment line</pre></div></div>
   </div>
   <div class="admonition important"><p class="admonition-title">Important</p><p>Placeholder warning.</p></div>
   <section>
    <h3 id="sub">Sub section<a class="headerlink" href="#sub">¶</a></h3>
    <table class="docutils"><thead><tr><th>Col A</th><th>Col B</th></tr></thead>
     <tbody><tr><td>a1</td><td>b1</td></tr></tbody></table>
    <div class="scrollable-table-toggle-fab"><button>Expand<span class="sr-only">Expand</span></button></div>
   </section>
  </section>
 </section>
</article></main>
<footer>Footer text</footer>
</body></html>
"""


def convert():
    return html_to_markdown(PAGE)


def test_title_and_heading_hierarchy():
    title, md = convert()
    assert title == "Example page"
    assert "# Example page\n" in md
    assert "## First section\n" in md
    assert "### Sub section\n" in md


def test_code_block_is_fenced_with_language():
    _, md = convert()
    assert "```sql\nSELECT 1;\n-- a comment line\n```" in md


def test_page_chrome_and_ui_controls_are_removed():
    _, md = convert()
    for noise in ["Site navigation", "Sidebar", "Footer text", "¶", "Copy code", "Expand"]:
        assert noise not in md


def test_identifiers_are_not_escaped_and_links_become_text():
    _, md = convert()
    assert "`SOME_FUNCTION_NAME`" in md          # not SOME\_FUNCTION\_NAME
    assert "link text" in md and "/en/other" not in md


def test_admonition_becomes_quote_with_bold_title():
    _, md = convert()
    assert "> **Important**" in md
    assert "> Placeholder warning." in md


def test_table_survives():
    _, md = convert()
    assert "| Col A | Col B |" in md
    assert "| a1 | b1 |" in md


def test_page_without_article_returns_none():
    assert html_to_markdown("<html><body><p>no article here</p></body></html>") is None


def test_front_matter_round_trip():
    meta = {"title": "T", "url": "https://docs.example.org/en/x", "domain": "1.0",
            "objective_ids": ["1.1", "1.4"]}
    text = with_front_matter(meta, "# T\n\nbody\n")
    assert text.startswith("---\n")
    assert split_front_matter(text) == (meta, "# T\n\nbody\n")
