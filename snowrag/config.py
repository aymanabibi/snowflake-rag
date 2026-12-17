"""Load config.yaml into typed, validated objects.

Every section is a pydantic model with extra="forbid": a misspelled key in
config.yaml raises an error at startup instead of silently using a default.
"""

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = PROJECT_ROOT / "config.yaml"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PathsConfig(_Strict):
    study_guide_pdf: Path
    interim_dir: Path
    cache_dir: Path
    processed_dir: Path
    domains_json: Path
    sample_questions_json: Path
    url_map_json: Path
    manifest_jsonl: Path
    chunks_dir: Path
    index_dir: Path


class OllamaConfig(_Strict):
    host: str
    num_ctx: int
    timeout_seconds: float
    expected_max_loaded_models: int
    expected_num_parallel: int
    server_log: Path | None = None


class ModelsConfig(_Strict):
    chat: str
    chat_fallback: str
    embed: str
    reranker: str


class CrawlConfig(_Strict):
    allowed_hosts: list[str]
    robots_url: str
    sitemap_url: str
    user_agent: str
    min_delay_seconds: float
    timeout_seconds: float
    max_retries: int
    backoff_seconds: float


class MappingConfig(_Strict):
    candidates_per_query: int
    min_score: float
    exclude_path_prefixes: list[str]
    stopwords: list[str]


class TokenizerConfig(_Strict):
    hf_repo: str
    fallback_chars_per_token: float


class ChunkingConfig(_Strict):
    max_tokens: int
    fixed_overlap_tokens: int
    min_section_tokens: int
    split_heading_levels: int


class EmbeddingConfig(_Strict):
    batch_size: int
    document_prefix: str
    query_prefix: str


class RetrievalConfig(_Strict):
    chunker: Literal["heading", "fixed"]
    top_k: int


class GenerationConfig(_Strict):
    temperature: float
    context_budget_tokens: int
    max_answer_tokens: int
    mcq_retries: int


class Config(_Strict):
    paths: PathsConfig
    ollama: OllamaConfig
    models: ModelsConfig
    crawl: CrawlConfig
    mapping: MappingConfig
    tokenizer: TokenizerConfig
    chunking: ChunkingConfig
    embedding: EmbeddingConfig
    retrieval: RetrievalConfig
    generation: GenerationConfig


def load_config(path: Path = DEFAULT_CONFIG) -> Config:
    """Read and validate config.yaml; make every path absolute (relative to the file)."""
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    cfg = Config.model_validate(raw)
    root = Path(path).resolve().parent
    absolute = {name: (root / value).resolve() for name, value in cfg.paths}
    return cfg.model_copy(update={"paths": PathsConfig(**absolute)})
