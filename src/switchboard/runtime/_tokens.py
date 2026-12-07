"""Shared deterministic token estimator used by ContextPacker and Strategy E feature extraction."""

from __future__ import annotations


def estimate_tokens(text: str) -> int:
    """Conservative deterministic token count estimator (zero external tokenizers)."""
    if not text:
        return 0
    utf8_bound = (len(text.encode("utf-8")) + 2) // 3
    symbol_dense_bound = (
        (len(text.encode("utf-8")) + 1) // 2
        if any(ch in "{}[]:,\"'0123456789" for ch in text)
        else utf8_bound
    )
    word_bound = len(text.split())
    return max(1, utf8_bound, symbol_dense_bound, word_bound)


__all__ = ["estimate_tokens"]
