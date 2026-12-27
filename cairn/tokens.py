"""Conservative token estimator with optional pluggable tokenizer hook."""

from __future__ import annotations

import math
import re
from typing import Callable

Tokenizer = Callable[[str], int]

_HOOK: Tokenizer | None = None
_WORD_RE = re.compile(r"\S+")

SAFETY_MARGIN = 0.15
AGENTS_MD_TOKEN_CAP = 500
DECISIONS_TOKEN_CAP = 500
ROLE_MD_TOKEN_CAP = 800
ROLE_MD_LINE_CAP = 80


def set_tokenizer_hook(hook: Tokenizer | None) -> None:
    global _HOOK
    _HOOK = hook


def estimate_tokens(text: str, hook: Tokenizer | None = None) -> int:
    """Return a conservative token count.

    Default estimator: max(chars/3.2, words*1.35) plus a 15% safety margin.
    """
    tokenizer = hook if hook is not None else _HOOK
    if tokenizer is not None:
        raw = int(tokenizer(text))
    else:
        chars = len(text)
        words = len(_WORD_RE.findall(text))
        raw = max(chars / 3.2, words * 1.35)
    return int(math.ceil(raw * (1.0 + SAFETY_MARGIN)))


def within_budget(text: str, budget: int, hook: Tokenizer | None = None) -> bool:
    return estimate_tokens(text, hook=hook) <= budget
