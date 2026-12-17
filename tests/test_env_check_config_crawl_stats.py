"""Smaller units: env check helpers, config validation, crawl target merging, stats."""

import pytest
import yaml
from pydantic import ValidationError

from snowrag.config import DEFAULT_CONFIG, load_config
from snowrag.crawl import collect_targets
from snowrag.env_check import model_present, parse_server_config
from snowrag.stats import fallback_counter, summarize


# ---------- env_check ----------

def test_model_name_normalisation():
    available = ["nomic-embed-text:latest", "qwen2.5:3b"]
    assert model_present("nomic-embed-text", available)
    assert model_present("qwen2.5:3b", available)
    assert not model_present("qwen2.5:7b", available)


def test_server_config_uses_last_restart():
    log = ('time=1 level=INFO msg="server config" env="map[OLLAMA_MAX_LOADED_MODELS:0 OLLAMA_NUM_PARALLEL:0]"\n'
           'time=2 level=INFO msg="other"\n'
           'time=3 level=INFO msg="server config" env="map[OLLAMA_MAX_LOADED_MODELS:2 OLLAMA_NUM_PARALLEL:1]"\n')
    assert parse_server_config(log) == {"OLLAMA_MAX_LOADED_MODELS": "2", "OLLAMA_NUM_PARALLEL": "1"}
    assert parse_server_config("no config here") is None


# ---------- config ----------

def test_real_config_loads_with_absolute_paths():
    cfg = load_config(DEFAULT_CONFIG)
    assert cfg.paths.domains_json.is_absolute()
    assert "on" in cfg.mapping.stopwords             # stays a string, not YAML's True


def test_typo_in_config_is_rejected(tmp_path):
    raw = yaml.safe_load(DEFAULT_CONFIG.read_text(encoding="utf-8"))
    raw["crawl"]["min_delay_secnds"] = 1.0           # typo
    bad = tmp_path / "config.yaml"
    bad.write_text(yaml.safe_dump(raw), encoding="utf-8")
    with pytest.raises(ValidationError):
        load_config(bad)


# ---------- crawl: one target per URL, evidence merged ----------

def test_collect_targets_merges_and_respects_include():
    url_map = {"domains": [
        {"id": "1.0", "guide_links": [{"url": "https://d.org/en/a.html", "source": "guide_link"}],
         "objectives": [{"id": "1.1", "candidates": [
             {"url": "https://d.org/en/a", "score": 0.6, "source": "sitemap"},
             {"url": "https://d.org/en/b", "score": 0.9, "include": False}]}]},
        {"id": "2.0", "guide_links": [],
         "objectives": [{"id": "2.3", "candidates": [
             {"url": "https://d.org/en/a", "score": 1.0, "source": "sitemap"}]}]},
    ]}
    targets = collect_targets(url_map)
    assert set(targets) == {"https://d.org/en/a"}                 # b was excluded
    a = targets["https://d.org/en/a"]
    assert a.objective_ids == {"1.1", "2.3"}
    assert a.domain_scores == {"1.0": 1.6, "2.0": 1.0}            # guide link 1.0 + match 0.6
    assert a.primary_domain() == "1.0"


# ---------- stats ----------

def test_fallback_counter():
    assert fallback_counter(4)("x" * 400) == 100


def test_summarize():
    rows = [{"url": "u1", "domain": "1.0", "objective_ids": ["1.1"], "n_tokens": 100},
            {"url": "u2", "domain": "1.0", "objective_ids": ["1.1", "1.2"], "n_tokens": 50},
            {"url": "u3", "domain": "2.0", "objective_ids": [], "n_tokens": 10}]
    domains = [{"id": "1.0", "objectives": [{"id": "1.1"}, {"id": "1.2"}, {"id": "1.3"}]}]
    s = summarize(rows, domains)
    assert s["tokens"] == 160
    assert s["per_domain"]["1.0"] == {"pages": 2, "tokens": 150}
    assert s["pages_per_objective"] == {"1.1": 2, "1.2": 1, "1.3": 0}
    assert s["largest_pages"][0]["url"] == "u1"
