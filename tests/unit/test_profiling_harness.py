"""Unit tests for pure telemetry and aggregation helpers in scripts/profile_hardware.py."""

from __future__ import annotations

from typing import Any

import pytest
from scripts import profile_hardware as ph


def test_nanosecond_conversion_and_edge_cases() -> None:
    assert ph.ns_to_ms(0) == 0.0
    assert ph.ns_to_ms(4_498_450_000) == 4498.45
    assert ph.ns_to_ms(None) is None
    assert ph.ns_to_ms(-5) is None


def test_token_throughput_and_zero_edge_cases() -> None:
    assert ph.compute_tok_per_s(160, 1_000_000_000) == 160.0
    assert ph.compute_tok_per_s(0, 500_000_000) == 0.0
    assert ph.compute_tok_per_s(10, 0) is None
    assert ph.compute_tok_per_s(0, 0) is None
    assert ph.compute_tok_per_s(None, 100_000_000) is None
    assert ph.compute_tok_per_s(10, None) is None
    assert ph.compute_tok_per_s(-1, 100_000_000) is None


def test_residency_classification_from_ps_state() -> None:
    assert ph.classify_residency("qwen2.5:1.5b-instruct-q4_K_M", None) == (None, "unknown")
    assert ph.classify_residency("qwen2.5:1.5b-instruct-q4_K_M", []) == (False, "cold")
    assert ph.classify_residency(
        "qwen2.5:1.5b-instruct-q4_K_M", [{"name": "qwen2.5:7b-instruct-q4_K_M"}]
    ) == (False, "cold")
    assert ph.classify_residency(
        "qwen2.5:1.5b-instruct-q4_K_M", [{"name": "qwen2.5:1.5b-instruct-q4_K_M"}]
    ) == (True, "warm")


def test_extract_telemetry_preserves_missing_and_malformed_as_none() -> None:
    partial = ph.extract_ollama_telemetry(
        {
            "total_duration": 2_000_000_000,
            "load_duration": None,
            "prompt_eval_duration": "bad-int",
            "eval_duration": -100,
            "prompt_eval_count": True,
            "eval_count": 20,
        }
    )
    assert partial["total_duration_ns"] == 2_000_000_000
    assert partial["total_duration_ms"] == 2000.0
    assert partial["load_duration_ns"] is None
    assert partial["load_duration_ms"] is None
    assert partial["prompt_eval_duration_ns"] is None
    assert partial["prompt_eval_count"] is None
    assert partial["prefill_tok_per_s"] is None
    assert partial["eval_count"] == 20
    assert partial["eval_duration_ns"] is None
    assert partial["decode_tok_per_s"] is None
    assert partial["telemetry_incomplete"] is True
    assert partial["short_generation_warning"] is True

    empty = ph.extract_ollama_telemetry({})
    assert empty["telemetry_incomplete"] is True
    assert empty["short_generation_warning"] is None


def test_parse_ps_handles_malformed_items() -> None:
    parsed = ph.parse_ps(
        {
            "models": [
                "unexpected-string",
                {"name": "qwen2.5:1.5b-instruct-q4_K_M", "size": 1000, "size_vram": 1000},
                {"name": "broken", "size": "bad", "size_vram": None},
            ]
        }
    )
    assert len(parsed) == 2
    assert parsed[0]["gpu_offload_ratio"] == 1.0
    assert parsed[1]["size_bytes"] is None
    assert parsed[1]["gpu_offload_ratio"] is None


def test_median_and_summarize_records_excludes_failed_and_warmup_rows() -> None:
    assert ph.median_or_none([None, 30, 10, 20]) == 20.0
    assert ph.median_or_none([None]) is None

    cfg = ph.ProfileConfig(
        small_model="small",
        large_model="large",
        num_ctx=2048,
        num_predict=160,
        temperature=0.0,
        seed=42,
        keep_alive="5m",
        timeout_s=120.0,
        max_total_s=900.0,
    )
    records: list[dict[str, Any]] = [
        {
            "phase": "R1_cold",
            "model": "small",
            "is_warmup": False,
            "ok": True,
            "wall_time_ms": 3000.0,
            "load_duration_ms": 2000.0,
            "decode_tok_per_s": 180.0,
            "resident_after": [{"name": "small", "size_vram_bytes": 1_000_000}],
        },
        {
            "phase": "R1_cold",
            "model": "small",
            "is_warmup": False,
            "ok": False,
            "error": "timeout",
            "resident_after": None,
        },
        {
            "phase": "R2_warmup",
            "model": "small",
            "is_warmup": True,
            "ok": True,
            "wall_time_ms": 9999.0,
            "load_duration_ms": 9999.0,
            "decode_tok_per_s": 10.0,
        },
        {
            "phase": "R2_warm_128",
            "model": "small",
            "is_warmup": False,
            "ok": True,
            "target_input_tokens": 128,
            "prompt_eval_count": 128,
            "eval_count": 100,
            "wall_time_ms": 800.0,
            "load_duration_ms": 15.0,
            "prefill_tok_per_s": 9000.0,
            "decode_tok_per_s": 190.0,
            "short_generation_warning": False,
        },
        {
            "phase": "R2_warm_128",
            "model": "small",
            "is_warmup": False,
            "ok": True,
            "target_input_tokens": 128,
            "prompt_eval_count": 128,
            "eval_count": 10,
            "wall_time_ms": 200.0,
            "load_duration_ms": 15.0,
            "prefill_tok_per_s": 9000.0,
            "decode_tok_per_s": 50.0,
            "short_generation_warning": True,
        },
        {
            "phase": "R3_switch_s2l",
            "model": "large",
            "is_warmup": False,
            "ok": True,
            "wall_time_ms": 6800.0,
            "load_duration_ms": 4700.0,
            "unload_http_ms": 25.0,
            "settle_delay_ms": 750.0,
        },
    ]

    summary = ph.summarize_records(records, cfg)
    assert summary["failure_count"] == 1
    assert summary["models"]["small"]["r1_cold_n"] == 1
    assert summary["models"]["small"]["r1_median_wall_ms"] == 3000.0
    assert summary["models"]["small"]["r2_warm_n"] == 2
    assert summary["models"]["small"]["r2_representative_n"] == 1
    assert summary["models"]["small"]["r2_median_decode_tok_per_s"] == 190.0
    assert summary["r3_switching"]["small_to_large_median_load_ms"] == 4700.0
    assert summary["r3_switching"]["small_to_large_median_unload_http_ms"] == 25.0
    assert summary["r3_switching"]["small_to_large_median_settle_delay_ms"] == 750.0


def test_unload_model_separates_http_unload_from_settle_delay(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    slept: list[float] = []
    ps_calls = iter(
        [
            {"models": [{"name": "small", "size": 1000, "size_vram": 1000}]},
            {"models": []},
        ]
    )

    monkeypatch.setattr(ph, "api_get", lambda path, timeout_s=10.0: next(ps_calls))
    monkeypatch.setattr(
        ph,
        "api_post",
        lambda path, payload, timeout_s=30.0: ({"done": True}, 0.0315),
    )
    monkeypatch.setattr(ph.time, "sleep", lambda sec: slept.append(sec))

    res = ph.unload_model("small", settle_delay_s=0.75)
    assert slept == [0.75]
    assert res["was_resident"] is True
    assert res["unload_http_ms"] == 31.5
    assert res["settle_delay_ms"] == 750.0
    assert res["resident_after"] == []
