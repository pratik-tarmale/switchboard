"""Strict bounded JSON parser rejecting duplicate keys, NaN/Inf, and deep nesting."""

from __future__ import annotations

import json
import math
from typing import Any

MAX_JSON_INPUT_BYTES = 16_384
MAX_JSON_DEPTH = 8
MAX_JSON_COLLECTION_ITEMS = 64
MAX_JSON_KEY_CHARS = 128
MAX_JSON_STRING_CHARS = 4_096
MAX_JSON_ABS_INT = 1_000_000_000_000_000_000
MAX_JSON_TOTAL_NODES = 512


class StrictJsonError(ValueError):
    """Structured error raised when untrusted text fails strict JSON constraints."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _reject_constant(token: str) -> Any:
    raise StrictJsonError(
        "NON_FINITE_NUMBER",
        f"Non-finite JSON numeric constant is prohibited: {token!r}",
    )


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj: dict[str, Any] = {}
    if len(pairs) > MAX_JSON_COLLECTION_ITEMS:
        raise StrictJsonError(
            "JSON_SIZE_EXCEEDED",
            f"JSON object exceeds MAX_JSON_COLLECTION_ITEMS ({MAX_JSON_COLLECTION_ITEMS}).",
        )
    for key, val in pairs:
        try:
            key.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise StrictJsonError("INVALID_UNICODE", "Unpaired Unicode surrogate in key.") from exc
        if len(key) > MAX_JSON_KEY_CHARS:
            raise StrictJsonError(
                "JSON_KEY_TOO_LONG",
                f"JSON object key exceeds MAX_JSON_KEY_CHARS ({MAX_JSON_KEY_CHARS}).",
            )
        if key in obj:
            raise StrictJsonError(
                "DUPLICATE_JSON_KEY",
                f"Duplicate JSON object key is prohibited: {key!r}",
            )
        obj[key] = val
    return obj


def _verify_value_bounds(value: Any, *, depth: int, state: list[int]) -> None:
    state[0] += 1
    if state[0] > MAX_JSON_TOTAL_NODES:
        raise StrictJsonError(
            "JSON_SIZE_EXCEEDED",
            f"JSON total node count exceeds MAX_JSON_TOTAL_NODES ({MAX_JSON_TOTAL_NODES}).",
        )
    if depth > MAX_JSON_DEPTH:
        raise StrictJsonError(
            "JSON_DEPTH_EXCEEDED",
            f"JSON nesting depth exceeds MAX_JSON_DEPTH ({MAX_JSON_DEPTH}).",
        )
    if isinstance(value, str):
        try:
            value.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise StrictJsonError("INVALID_UNICODE", "Unpaired Unicode surrogate.") from exc
    if isinstance(value, str) and len(value) > MAX_JSON_STRING_CHARS:
        raise StrictJsonError(
            "JSON_STRING_TOO_LONG",
            f"JSON string value exceeds MAX_JSON_STRING_CHARS ({MAX_JSON_STRING_CHARS}).",
        )
    if isinstance(value, int) and not isinstance(value, bool) and abs(value) > MAX_JSON_ABS_INT:
        raise StrictJsonError(
            "INTEGER_OUT_OF_BOUNDS",
            f"JSON integer exceeds MAX_JSON_ABS_INT ({MAX_JSON_ABS_INT}).",
        )
    if isinstance(value, float) and not math.isfinite(value):
        raise StrictJsonError("NON_FINITE_NUMBER", "Non-finite float encountered in JSON payload.")
    if isinstance(value, dict):
        if len(value) > MAX_JSON_COLLECTION_ITEMS:
            raise StrictJsonError(
                "JSON_SIZE_EXCEEDED",
                f"JSON object exceeds MAX_JSON_COLLECTION_ITEMS ({MAX_JSON_COLLECTION_ITEMS}).",
            )
        for item in value.values():
            _verify_value_bounds(item, depth=depth + 1, state=state)
    elif isinstance(value, list):
        if len(value) > MAX_JSON_COLLECTION_ITEMS:
            raise StrictJsonError(
                "JSON_SIZE_EXCEEDED",
                f"JSON array exceeds MAX_JSON_COLLECTION_ITEMS ({MAX_JSON_COLLECTION_ITEMS}).",
            )
        for item in value:
            _verify_value_bounds(item, depth=depth + 1, state=state)


def parse_strict_json_object(raw_text: str) -> dict[str, Any]:
    """Parse untrusted model output strictly as a bounded, single-object JSON dict."""
    if not isinstance(raw_text, str):
        raise StrictJsonError("INVALID_INPUT_TYPE", "Model output must be a string.")
    if "\x00" in raw_text:
        raise StrictJsonError(
            "CONTROL_CHAR_FORBIDDEN",
            "Model JSON output cannot contain NUL bytes.",
        )

    try:
        raw_bytes = len(raw_text.encode("utf-8"))
    except UnicodeEncodeError as exc:
        raise StrictJsonError("INVALID_UNICODE", "Unpaired Unicode surrogate.") from exc
    if raw_bytes > MAX_JSON_INPUT_BYTES:
        raise StrictJsonError(
            "INPUT_TOO_LARGE",
            f"JSON payload size ({raw_bytes} bytes) exceeds MAX_JSON_INPUT_BYTES "
            f"({MAX_JSON_INPUT_BYTES}).",
        )

    stripped = raw_text.strip()
    if not stripped:
        raise StrictJsonError("EMPTY_JSON_OUTPUT", "Model output is empty.")
    if not stripped.startswith("{") or not stripped.endswith("}"):
        raise StrictJsonError(
            "MALFORMED_JSON_OBJECT",
            "Output must be a standalone JSON object enclosed in braces.",
        )

    try:
        parsed = json.loads(
            stripped,
            parse_constant=_reject_constant,
            object_pairs_hook=_reject_duplicate_keys,
        )
    except StrictJsonError:
        raise
    except RecursionError as exc:
        raise StrictJsonError(
            "JSON_DEPTH_EXCEEDED",
            "JSON nesting exceeded safe recursion limits.",
        ) from exc
    except json.JSONDecodeError as exc:
        raise StrictJsonError(
            "MALFORMED_JSON",
            f"Invalid JSON syntax at line {exc.lineno}, column {exc.colno}: {exc.msg}",
        ) from exc
    except ValueError as exc:
        raise StrictJsonError("INTEGER_OUT_OF_BOUNDS", str(exc)) from exc

    if not isinstance(parsed, dict):
        raise StrictJsonError("MALFORMED_JSON_OBJECT", "Parsed JSON root must be an object.")

    _verify_value_bounds(parsed, depth=1, state=[0])
    return parsed


__all__ = [
    "MAX_JSON_ABS_INT",
    "MAX_JSON_COLLECTION_ITEMS",
    "MAX_JSON_DEPTH",
    "MAX_JSON_INPUT_BYTES",
    "MAX_JSON_KEY_CHARS",
    "MAX_JSON_STRING_CHARS",
    "MAX_JSON_TOTAL_NODES",
    "StrictJsonError",
    "parse_strict_json_object",
]
