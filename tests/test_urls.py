from snowrag.urls import cache_name, is_allowed_host, normalize_doc_url, page_slug


def test_normalize_strips_html_fragment_query_and_slash():
    assert normalize_doc_url("http://Docs.Example.org/en/a/b.html?x=1#part") == \
        "https://docs.example.org/en/a/b"
    assert normalize_doc_url("https://docs.example.org/en/a/") == "https://docs.example.org/en/a"


def test_normalize_is_idempotent():
    url = "https://docs.example.org/en/user-guide/widget-intro"
    assert normalize_doc_url(normalize_doc_url(url)) == url


def test_allowed_host():
    assert is_allowed_host("https://docs.example.org/en/x", ["docs.example.org"])
    assert not is_allowed_host("https://blog.example.org/x", ["docs.example.org"])


def test_page_slug():
    assert page_slug("https://docs.example.org/en/user-guide/widget-intro") == "user-guide__widget-intro"
    assert page_slug("https://docs.example.org/en/functions/sys_fn") == "functions__sys_fn"


def test_cache_name_is_stable_and_distinct():
    a = cache_name("https://docs.example.org/en/a")
    assert a == cache_name("https://docs.example.org/en/a")
    assert a != cache_name("https://docs.example.org/en/b")
