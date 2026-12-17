"""Token spans: where each token of the chat model starts and ends in a text.

The chunkers need more than a count: the fixed-size chunker cuts the page at
token 400, 740, ... and must turn those token positions back into character
positions. So the basic unit here is a SpanFn:

    spans("Snowpipe loads")  ->  [(0, 4), (4, 8), (8, 14)]     # 'Snow', 'pipe', ' loads'
                                  (Qwen2.5's actual split)

and a count is just len(spans(text)).

Tests use word_spans() (one token per whitespace-separated word), so they
don't need the Hugging Face download and their numbers are easy to check by eye.
"""

import re
from typing import Callable

Span = tuple[int, int]
SpanFn = Callable[[str], list[Span]]


def word_spans(text: str) -> list[Span]:
    """One 'token' per run of non-space characters. Deterministic, for tests."""
    return [m.span() for m in re.finditer(r"\S+", text)]


def char_spans(chars_per_token: float) -> SpanFn:
    """Fallback estimate: a token every N characters (about 4 in English)."""
    step = max(1, round(chars_per_token))
    return lambda text: [(i, min(i + step, len(text))) for i in range(0, len(text), step)]


def load_spans(hf_repo: str, chars_per_token: float) -> tuple[SpanFn, str]:
    """The chat model's real tokenizer (downloaded once, ~7 MB), else the estimate.

    Hugging Face `tokenizers` returns character offsets that tile the text
    exactly (checked on Qwen2.5: joining the slices gives the input back).
    """
    try:
        from tokenizers import Tokenizer
        tok = Tokenizer.from_pretrained(hf_repo)
        return (lambda text: tok.encode(text, add_special_tokens=False).offsets), hf_repo
    except Exception as exc:  # offline, repo renamed, ... -> don't block the stage
        print(f"(tokenizer unavailable: {exc}; estimating {chars_per_token} chars/token)")
        return char_spans(chars_per_token), f"estimate ({chars_per_token} chars/token)"


def counter(spans: SpanFn) -> Callable[[str], int]:
    return lambda text: len(spans(text))
