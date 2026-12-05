"""Deterministic offline unit tests for OllamaExecutor using MockTransport."""

from __future__ import annotations

import json
from dataclasses import dataclass, field

import httpx
import pytest

from switchboard.config import (
    VERIFIED_LARGE_MODEL,
    VERIFIED_SMALL_MODEL,
    build_p1a_single_residency_config,
    build_p1b_simultaneous_residency_config,
)
from switchboard.contracts import (
    ExecutionErrorKind,
    ExecutionStatus,
    InferenceConfig,
    InferenceRequest,
    ModelIdentity,
    ResidencyStatus,
    TelemetrySource,
)
from switchboard.executors import InferenceExecutor, OllamaExecutor
from switchboard.executors.ollama_transport import OllamaHttpTransport, OllamaTransportConfig

_BAFFLE_TAG = "qwen3:4b-instruct-2507-q4_K_M"
_BAFFLE_DIGEST = "0edcdef34593eac1aa2be9c7d06c432dcf81945adca5eca2f27662c18f168ba0"


@dataclass
class FakeOllamaServer:
    """In-memory state machine simulating local Ollama endpoints over MockTransport."""

    installed_digests: dict[str, str] = field(
        default_factory=lambda: {
            VERIFIED_SMALL_MODEL.tag: VERIFIED_SMALL_MODEL.digest,
            VERIFIED_LARGE_MODEL.tag: VERIFIED_LARGE_MODEL.digest,
            _BAFFLE_TAG: _BAFFLE_DIGEST,
        }
    )
    resident: dict[str, dict[str, object]] = field(default_factory=dict)
    calls: list[tuple[str, str, dict[str, object] | None]] = field(default_factory=list)
    unload_calls: list[str] = field(default_factory=list)
    generate_calls: list[str] = field(default_factory=list)
    fail_tags: httpx.Response | None = None
    ps_override_queue: list[httpx.Response] = field(default_factory=list)
    generate_override: httpx.Response | Exception | None = None
    unload_override: httpx.Response | None = None
    refuse_evict_tags: set[str] = field(default_factory=set)
    omit_telemetry: bool = False
    generate_response_text: str = '{"ok": true}'

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        payload = json.loads(request.content.decode("utf-8")) if request.content else None
        self.calls.append((request.method, path, payload))

        if path == "/api/tags":
            if self.fail_tags is not None:
                return self.fail_tags
            return httpx.Response(
                200,
                json={
                    "models": [
                        {
                            "name": tag,
                            "model": tag,
                            "size": 1_000_000_000,
                            "digest": digest,
                        }
                        for tag, digest in self.installed_digests.items()
                    ]
                },
            )

        if path == "/api/ps":
            if self.ps_override_queue:
                return self.ps_override_queue.pop(0)
            return httpx.Response(200, json={"models": list(self.resident.values())})

        if path == "/api/generate" and payload is not None:
            model = str(payload["model"])
            if payload.get("keep_alive") == 0:
                self.unload_calls.append(model)
                if self.unload_override is not None:
                    return self.unload_override
                if model not in self.refuse_evict_tags:
                    self.resident.pop(model, None)
                return httpx.Response(
                    200,
                    json={"model": model, "response": "", "done": True, "done_reason": "unload"},
                )

            self.generate_calls.append(model)
            if isinstance(self.generate_override, Exception):
                raise self.generate_override
            if self.generate_override is not None:
                return self.generate_override

            self.resident[model] = {
                "name": model,
                "model": model,
                "size": 1_000_000_000,
                "size_vram": 1_000_000_000,
                "digest": self.installed_digests.get(model),
                "context_length": payload.get("options", {}).get("num_ctx", 2048),
                "runner": "llamacpp",
            }
            body: dict[str, object] = {
                "model": model,
                "response": self.generate_response_text,
                "done": True,
                "done_reason": "stop",
            }
            if not self.omit_telemetry:
                body.update(
                    {
                        "total_duration": 900_000_000,
                        "load_duration": 20_000_000,
                        "prompt_eval_count": 120,
                        "prompt_eval_duration": 30_000_000,
                        "eval_count": 64,
                        "eval_duration": 400_000_000,
                    }
                )
            return httpx.Response(200, json=body)

        return httpx.Response(404)


def _req(
    *,
    model: ModelIdentity = VERIFIED_SMALL_MODEL,
    num_ctx: int = 2048,
    num_predict: int = 160,
    keep_alive: str | int = "5m",
    step_id: str = "step-1",
) -> InferenceRequest:
    return InferenceRequest(
        request_id="req-1",
        step_id=step_id,
        model=model,
        prompt="Summarize attendance rule.",
        config=InferenceConfig(
            num_ctx=num_ctx,
            num_predict=num_predict,
            keep_alive=keep_alive,
            timeout_s=30.0,
        ),
    )


def _make_executor(
    server: FakeOllamaServer,
    *,
    p1b: bool = False,
    eviction_verify_timeout_s: float = 0.0,
) -> OllamaExecutor:
    cfg = build_p1b_simultaneous_residency_config() if p1b else build_p1a_single_residency_config()
    transport = OllamaHttpTransport(
        OllamaTransportConfig(base_url=cfg.ollama_base_url),
        transport=httpx.MockTransport(server.handler),
        telemetry_source=TelemetrySource.SIMULATED,
    )
    return OllamaExecutor(
        cfg,
        transport=transport,
        eviction_verify_timeout_s=eviction_verify_timeout_s,
        eviction_poll_interval_s=0.0,
    )


def test_executor_protocol_cleanup_success_and_simulated_provenance() -> None:
    server = FakeOllamaServer()
    with _make_executor(server) as executor:
        assert isinstance(executor, InferenceExecutor)
        assert executor.is_simulated is True

        res = executor.execute(_req(model=VERIFIED_SMALL_MODEL))
        assert res.status == ExecutionStatus.SUCCEEDED
        assert res.is_simulated is True
        assert res.task_validated is False
        assert res.observed_digest == VERIFIED_SMALL_MODEL.digest
        assert res.residency_before.status == ResidencyStatus.NOT_RESIDENT
        assert res.residency_after.status == ResidencyStatus.RESIDENT
        assert res.telemetry.source == TelemetrySource.SIMULATED
        assert res.telemetry.eval_count == 64
        assert res.overhead is not None
        assert res.overhead.tags_check_ns is not None
        assert res.overhead.residency_before_ns is not None
        assert res.overhead.eviction_ns is None
        assert res.overhead.eviction_verify_ns is None
        assert res.overhead.inference_http_ns == res.telemetry.client_wall_ns
        assert res.overhead.residency_after_ns is not None
        assert res.overhead.executor_total_wall_ns >= 0
    assert executor._transport._client.is_closed is True


def test_executor_rejects_context_limits_keep_alive_and_identity_mismatches() -> None:
    server = FakeOllamaServer()
    with _make_executor(server) as executor:
        # Exceeding 2048 hardware-validated context limit rejected before any HTTP call
        r_ctx = executor.execute(_req(num_ctx=4096))
        assert r_ctx.status == ExecutionStatus.FAILED
        assert r_ctx.error is not None
        assert r_ctx.error.kind == ExecutionErrorKind.RESOURCE_GUARD_ABORT
        assert server.calls == []

        # Unapproved keep_alive rejected before any HTTP call
        r_ka = executor.execute(_req(keep_alive=0))
        assert r_ka.status == ExecutionStatus.FAILED
        assert r_ka.error is not None
        assert r_ka.error.kind == ExecutionErrorKind.RESOURCE_GUARD_ABORT
        assert server.calls == []

        # Request digest mismatch against config rejected before HTTP call
        tampered = VERIFIED_SMALL_MODEL.model_copy(update={"digest": "a" * 64})
        r_cfg_digest = executor.execute(_req(model=tampered))
        assert r_cfg_digest.status == ExecutionStatus.FAILED
        assert r_cfg_digest.error is not None
        assert r_cfg_digest.error.kind == ExecutionErrorKind.RESOURCE_GUARD_ABORT
        assert server.calls == []

        # Installed digest mismatch in /api/tags aborts without calling /api/generate
        server.installed_digests[VERIFIED_SMALL_MODEL.tag] = "b" * 64
        r_tag_digest = executor.execute(_req())
        assert r_tag_digest.status == ExecutionStatus.FAILED
        assert r_tag_digest.observed_digest == "b" * 64
        assert r_tag_digest.error is not None
        assert r_tag_digest.error.kind == ExecutionErrorKind.MODEL_UNAVAILABLE
        assert server.generate_calls == []

        # Missing installed model tag in /api/tags aborts cleanly
        server.installed_digests.pop(VERIFIED_SMALL_MODEL.tag)
        r_missing = executor.execute(_req())
        assert r_missing.status == ExecutionStatus.FAILED
        assert r_missing.error is not None
        assert r_missing.error.kind == ExecutionErrorKind.MODEL_UNAVAILABLE
        assert r_missing.error.http_status == 404
        assert server.generate_calls == []


def test_executor_p1a_same_model_reuse_switching_and_unrelated_model_protection() -> None:
    server = FakeOllamaServer()
    # Pre-load unrelated BAFFLE model; it must NEVER be evicted during P1-A switching.
    server.resident[_BAFFLE_TAG] = {
        "name": _BAFFLE_TAG,
        "model": _BAFFLE_TAG,
        "size": 2_500_000_000,
        "size_vram": 2_500_000_000,
        "digest": _BAFFLE_DIGEST,
        "context_length": 2048,
    }

    with _make_executor(server, p1b=False) as executor:
        # 1. Load small model cold; BAFFLE remains untouched
        r1 = executor.execute(_req(model=VERIFIED_SMALL_MODEL, step_id="s1"))
        assert r1.status == ExecutionStatus.SUCCEEDED
        assert r1.residency_before.status == ResidencyStatus.NOT_RESIDENT
        assert server.unload_calls == []
        assert _BAFFLE_TAG in server.resident

        # 2. Same-model reuse: zero eviction, stays warm
        r2 = executor.execute(_req(model=VERIFIED_SMALL_MODEL, step_id="s2"))
        assert r2.status == ExecutionStatus.SUCCEEDED
        assert r2.residency_before.status == ResidencyStatus.RESIDENT
        assert r2.residency_before.is_cold_start is False
        assert server.unload_calls == []
        assert r2.overhead is not None and r2.overhead.eviction_ns is None

        # 3. Switch to large under P1-A: unloads ONLY small, verifies absence, loads large,
        #    keeps large resident afterward, and leaves BAFFLE untouched.
        r3 = executor.execute(_req(model=VERIFIED_LARGE_MODEL, step_id="s3"))
        assert r3.status == ExecutionStatus.SUCCEEDED
        assert server.unload_calls == [VERIFIED_SMALL_MODEL.tag]
        assert _BAFFLE_TAG not in server.unload_calls
        assert _BAFFLE_TAG in server.resident
        assert VERIFIED_SMALL_MODEL.tag not in server.resident
        assert VERIFIED_LARGE_MODEL.tag in server.resident
        assert r3.residency_before.status == ResidencyStatus.NOT_RESIDENT
        assert r3.residency_after.status == ResidencyStatus.RESIDENT
        assert r3.overhead is not None
        assert r3.overhead.eviction_ns is not None
        assert r3.overhead.eviction_verify_ns is not None
        assert r3.overhead.evicted_model_tags == (VERIFIED_SMALL_MODEL.tag,)


def test_executor_p1b_coexistence_retains_both_approved_models() -> None:
    server = FakeOllamaServer()
    with _make_executor(server, p1b=True) as executor:
        r_small = executor.execute(_req(model=VERIFIED_SMALL_MODEL, step_id="s1"))
        r_large = executor.execute(_req(model=VERIFIED_LARGE_MODEL, step_id="s2"))
        assert r_small.status == ExecutionStatus.SUCCEEDED
        assert r_large.status == ExecutionStatus.SUCCEEDED
        assert server.unload_calls == []
        assert VERIFIED_SMALL_MODEL.tag in server.resident
        assert VERIFIED_LARGE_MODEL.tag in server.resident
        assert len(r_large.residency_after.resident_models) == 2


def test_executor_failed_eviction_and_unknown_residency_fail_safely() -> None:
    # 1. Pre-inference /api/ps failure -> fails safely before calling /api/generate
    server_unknown = FakeOllamaServer(
        ps_override_queue=[httpx.Response(503, json={"error": "ps unavailable"})]
    )
    with _make_executor(server_unknown) as ex_unk:
        obs = ex_unk.observe_residency(VERIFIED_SMALL_MODEL)
        assert obs.status == ResidencyStatus.UNKNOWN
        assert obs.is_cold_start is None

    server_unknown2 = FakeOllamaServer(
        ps_override_queue=[httpx.Response(503, json={"error": "ps unavailable"})]
    )
    with _make_executor(server_unknown2) as ex_unk2:
        r_unk = ex_unk2.execute(_req(model=VERIFIED_SMALL_MODEL))
        assert r_unk.status == ExecutionStatus.FAILED
        assert r_unk.residency_before.status == ResidencyStatus.UNKNOWN
        assert r_unk.residency_after.status == ResidencyStatus.UNKNOWN
        assert server_unknown2.generate_calls == []

    # 2. Failed eviction: model remains resident after keep_alive=0 -> abort before loading target
    server_stuck = FakeOllamaServer(refuse_evict_tags={VERIFIED_SMALL_MODEL.tag})
    server_stuck.resident[VERIFIED_SMALL_MODEL.tag] = {
        "name": VERIFIED_SMALL_MODEL.tag,
        "model": VERIFIED_SMALL_MODEL.tag,
        "size": 1_000_000_000,
        "size_vram": 1_000_000_000,
        "digest": VERIFIED_SMALL_MODEL.digest,
    }
    with _make_executor(server_stuck, p1b=False) as ex_stuck:
        r_stuck = ex_stuck.execute(_req(model=VERIFIED_LARGE_MODEL))
        assert r_stuck.status == ExecutionStatus.FAILED
        assert r_stuck.error is not None
        assert r_stuck.error.kind == ExecutionErrorKind.RESOURCE_GUARD_ABORT
        assert "remained resident" in r_stuck.error.message
        assert server_stuck.generate_calls == []

    # 3. Unload HTTP failure -> abort before loading target
    server_unload_err = FakeOllamaServer(unload_override=httpx.Response(500))
    server_unload_err.resident[VERIFIED_SMALL_MODEL.tag] = {
        "name": VERIFIED_SMALL_MODEL.tag,
        "model": VERIFIED_SMALL_MODEL.tag,
        "size": 1_000_000_000,
        "size_vram": 1_000_000_000,
        "digest": VERIFIED_SMALL_MODEL.digest,
    }
    with _make_executor(server_unload_err, p1b=False) as ex_uerr:
        r_uerr = ex_uerr.execute(_req(model=VERIFIED_LARGE_MODEL))
        assert r_uerr.status == ExecutionStatus.FAILED
        assert r_uerr.error is not None
        assert r_uerr.error.kind == ExecutionErrorKind.TRANSPORT_ERROR
        assert server_unload_err.generate_calls == []

    # 4. Post-inference /api/ps failure -> succeeds with residency_after=UNKNOWN (no crash)
    server_post_unk = FakeOllamaServer(
        ps_override_queue=[
            httpx.Response(200, json={"models": []}),
            httpx.Response(503, json={"error": "ps unavailable"}),
        ]
    )
    with _make_executor(server_post_unk) as ex_post:
        r_post = ex_post.execute(_req(model=VERIFIED_SMALL_MODEL))
        assert r_post.status == ExecutionStatus.SUCCEEDED
        assert r_post.residency_before.status == ResidencyStatus.NOT_RESIDENT
        assert r_post.residency_after.status == ResidencyStatus.UNKNOWN


def test_executor_timeouts_malformed_responses_and_missing_telemetry() -> None:
    # 1. Timeout on /api/generate -> FAILED (TIMEOUT, retryable=True, zero retries)
    req_sample = _req()
    server_to = FakeOllamaServer(
        generate_override=httpx.ReadTimeout("timeout", request=httpx.Request("POST", "http://x"))
    )
    with _make_executor(server_to) as ex_to:
        r_to = ex_to.execute(req_sample)
        assert r_to.status == ExecutionStatus.FAILED
        assert r_to.error is not None
        assert r_to.error.kind == ExecutionErrorKind.TIMEOUT
        assert r_to.error.retryable is True
        assert len(server_to.generate_calls) == 1

    # 2. Malformed API JSON -> FAILED (MALFORMED_API_RESPONSE)
    server_bad_api = FakeOllamaServer(generate_override=httpx.Response(200, content=b"{bad"))
    with _make_executor(server_bad_api) as ex_bad_api:
        r_bad_api = ex_bad_api.execute(req_sample)
        assert r_bad_api.status == ExecutionStatus.FAILED
        assert r_bad_api.error is not None
        assert r_bad_api.error.kind == ExecutionErrorKind.MALFORMED_API_RESPONSE

    # 3. Malformed generated model text -> SUCCEEDED (task_validated=False)
    server_bad_text = FakeOllamaServer(generate_response_text="{not valid json:::")
    with _make_executor(server_bad_text) as ex_bad_text:
        r_bad_text = ex_bad_text.execute(req_sample)
        assert r_bad_text.status == ExecutionStatus.SUCCEEDED
        assert r_bad_text.task_validated is False
        assert r_bad_text.output_text == "{not valid json:::"

    # 4. Missing server telemetry -> SUCCEEDED with TelemetrySource.UNAVAILABLE and None fields
    server_no_tel = FakeOllamaServer(omit_telemetry=True)
    with _make_executor(server_no_tel) as ex_no_tel:
        r_no_tel = ex_no_tel.execute(req_sample)
        assert r_no_tel.status == ExecutionStatus.SUCCEEDED
        assert r_no_tel.is_simulated is True
        assert r_no_tel.telemetry.source == TelemetrySource.UNAVAILABLE
        assert r_no_tel.telemetry.total_duration_ns is None
        assert r_no_tel.telemetry.eval_count is None


def test_executor_cumulative_timeout_accounting(monkeypatch: pytest.MonkeyPatch) -> None:
    server = FakeOllamaServer()
    server.resident[VERIFIED_SMALL_MODEL.tag] = {
        "name": VERIFIED_SMALL_MODEL.tag,
        "model": VERIFIED_SMALL_MODEL.tag,
        "size": 1_000_000_000,
        "size_vram": 1_000_000_000,
        "digest": VERIFIED_SMALL_MODEL.digest,
    }

    # Test 1: Cumulative wall time >= sum of recorded HTTP stage durations on success
    with _make_executor(server) as ex_ok:
        r_ok = ex_ok.execute(_req(model=VERIFIED_SMALL_MODEL))
        assert r_ok.status == ExecutionStatus.SUCCEEDED
        assert r_ok.overhead is not None
        http_parts = [
            r_ok.overhead.tags_check_ns,
            r_ok.overhead.residency_before_ns,
            r_ok.overhead.eviction_ns,
            r_ok.overhead.eviction_verify_ns,
            r_ok.overhead.inference_http_ns,
            r_ok.overhead.residency_after_ns,
        ]
        http_sum = sum(v for v in http_parts if v is not None)
        assert r_ok.overhead.executor_total_wall_ns >= http_sum

    # Test 2: Budget consumed during tags/ps/eviction clamps POST /api/generate to remaining (0.75s)
    now_ns = 1_000_000_000

    def advancing_clock() -> int:
        nonlocal now_ns
        now_ns += 250_000_000
        return now_ns

    monkeypatch.setattr("switchboard.executors.ollama.time.perf_counter_ns", advancing_clock)
    req_short = InferenceRequest(
        request_id="req-cum",
        step_id="step-cum",
        model=VERIFIED_LARGE_MODEL,
        prompt="Test cumulative timeout.",
        config=InferenceConfig(num_ctx=2048, num_predict=64, keep_alive="5m", timeout_s=5.0),
    )
    with _make_executor(server, p1b=False) as ex_cum:
        r_cum = ex_cum.execute(req_short)
        assert r_cum.status == ExecutionStatus.FAILED
        assert r_cum.error is not None
        assert r_cum.error.kind == ExecutionErrorKind.TIMEOUT
        assert "(0.75s)" in r_cum.error.message

    # Test 3: Budget fully exhausted before POST /api/generate prevents inference call entirely
    server.generate_calls.clear()
    now_ns_2 = 1_000_000_000

    def faster_clock() -> int:
        nonlocal now_ns_2
        now_ns_2 += 300_000_000
        return now_ns_2

    monkeypatch.setattr("switchboard.executors.ollama.time.perf_counter_ns", faster_clock)
    with _make_executor(server, p1b=False) as ex_exhaust:
        r_exh = ex_exhaust.execute(req_short)
        assert r_exh.status == ExecutionStatus.FAILED
        assert r_exh.error is not None
        assert r_exh.error.kind == ExecutionErrorKind.TIMEOUT
        assert "Cumulative executor budget" in r_exh.error.message
        assert server.generate_calls == []


def test_executor_async_eviction_verification_polls_until_absent() -> None:
    small_entry: dict[str, object] = {
        "name": VERIFIED_SMALL_MODEL.tag,
        "model": VERIFIED_SMALL_MODEL.tag,
        "size": 1_000_000_000,
        "size_vram": 1_000_000_000,
        "digest": VERIFIED_SMALL_MODEL.digest,
    }
    server = FakeOllamaServer(
        ps_override_queue=[
            httpx.Response(200, json={"models": [small_entry]}),  # pre-inference: small resident
            httpx.Response(200, json={"models": [small_entry]}),  # poll 1: still tearing down
            httpx.Response(200, json={"models": []}),  # poll 2: teardown complete
        ]
    )
    with _make_executor(server, p1b=False, eviction_verify_timeout_s=1.0) as ex:
        res = ex.execute(_req(model=VERIFIED_LARGE_MODEL))
        assert res.status == ExecutionStatus.SUCCEEDED
        assert res.overhead is not None
        assert res.overhead.evicted_model_tags == (VERIFIED_SMALL_MODEL.tag,)


def test_executor_propagates_shrinking_cumulative_deadline_across_calls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen_timeouts: list[tuple[str, float]] = []
    server = FakeOllamaServer()
    server.resident[VERIFIED_SMALL_MODEL.tag] = {
        "name": VERIFIED_SMALL_MODEL.tag,
        "model": VERIFIED_SMALL_MODEL.tag,
        "size": 1_000_000_000,
        "size_vram": 1_000_000_000,
        "digest": VERIFIED_SMALL_MODEL.digest,
    }

    def tracking_handler(request: httpx.Request) -> httpx.Response:
        seen_timeouts.append((request.url.path, float(request.extensions["timeout"]["read"])))
        return server.handler(request)

    now_ns = 1_000_000_000

    def step_clock() -> int:
        nonlocal now_ns
        now_ns += 100_000_000  # +0.1s per perf_counter_ns() call
        return now_ns

    monkeypatch.setattr("switchboard.executors.ollama.time.perf_counter_ns", step_clock)
    cfg = build_p1a_single_residency_config()
    transport = OllamaHttpTransport(
        OllamaTransportConfig(base_url=cfg.ollama_base_url, total_deadline_s=20.0),
        transport=httpx.MockTransport(tracking_handler),
        telemetry_source=TelemetrySource.SIMULATED,
    )
    req = InferenceRequest(
        request_id="req-prop",
        step_id="step-prop",
        model=VERIFIED_LARGE_MODEL,
        prompt="Verify shrinking cumulative deadline propagation.",
        config=InferenceConfig(num_ctx=2048, num_predict=64, keep_alive="5m", timeout_s=10.0),
    )
    with OllamaExecutor(
        cfg,
        transport=transport,
        eviction_verify_timeout_s=0.0,
        eviction_poll_interval_s=0.0,
    ) as ex:
        res = ex.execute(req)
        assert res.status == ExecutionStatus.SUCCEEDED

    # First 5 calls share the cumulative 10.0s budget: tags -> ps -> unload -> verify -> gen
    budgeted_calls = [t for _, t in seen_timeouts[:5]]
    assert len(budgeted_calls) == 5
    assert all(
        earlier > later for earlier, later in zip(budgeted_calls, budgeted_calls[1:], strict=False)
    )
    # Final post-inference /api/ps check uses bounded 5.0s check
    assert seen_timeouts[5][0] == "/api/ps"
    assert seen_timeouts[5][1] <= 5.0
