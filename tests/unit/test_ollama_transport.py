"""Unit tests for Ollama HTTP transport and strict response parsing."""

from __future__ import annotations

import json

import httpx
import pytest

from switchboard.config import VERIFIED_LARGE_MODEL, VERIFIED_SMALL_MODEL
from switchboard.contracts import (
    ExecutionErrorKind,
    InferenceConfig,
    InferenceRequest,
    ResidencyStatus,
    TelemetrySource,
)
from switchboard.executors.ollama_transport import (
    OllamaHttpTransport,
    OllamaTransportConfig,
    extract_generate_telemetry,
    parse_generate_payload,
    parse_ps_payload,
    parse_tags_payload,
    parse_version_payload,
    ps_result_to_residency_observation,
    validate_local_ollama_url,
)


def _sample_request(
    *, prompt: str = "Summarize policy.", timeout_s: float = 10.0
) -> InferenceRequest:
    return InferenceRequest(
        request_id="req-t1",
        step_id="step-t1",
        model=VERIFIED_SMALL_MODEL,
        prompt=prompt,
        config=InferenceConfig(num_ctx=2048, num_predict=128, timeout_s=timeout_s),
    )


def test_url_restriction_and_client_security_defaults() -> None:
    assert validate_local_ollama_url("http://127.0.0.1:11434/") == "http://127.0.0.1:11434"
    assert validate_local_ollama_url("http://localhost:11434") == "http://localhost:11434"

    for bad_url in (
        "",
        "https://127.0.0.1:11434",
        "http://example.com:11434",
        "http://192.168.1.10:11434",
        "http://user:pass@127.0.0.1:11434",
        "http://127.0.0.1:8080",
        "http://127.0.0.1:11434/api",
        "http://127.0.0.1:11434?x=1",
    ):
        with pytest.raises(ValueError):
            OllamaTransportConfig(base_url=bad_url)

    mock = httpx.MockTransport(lambda req: httpx.Response(200, json={"version": "0.40.19"}))
    # MockTransport cannot claim MEASURED telemetry
    with pytest.raises(ValueError, match="MEASURED"):
        OllamaHttpTransport(transport=mock, telemetry_source=TelemetrySource.MEASURED)

    with OllamaHttpTransport(transport=mock, telemetry_source=TelemetrySource.SIMULATED) as tr:
        assert tr._client.trust_env is False
        assert tr._client.follow_redirects is False


def test_successful_parsing_across_all_ollama_endpoints() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/version":
            return httpx.Response(200, json={"version": "0.40.19"})
        if request.url.path == "/api/tags":
            return httpx.Response(
                200,
                json={
                    "models": [
                        {
                            "name": VERIFIED_SMALL_MODEL.tag,
                            "model": VERIFIED_SMALL_MODEL.tag,
                            "size": 986_061_892,
                            "digest": VERIFIED_SMALL_MODEL.digest,
                            "details": {
                                "format": "gguf",
                                "family": "qwen2",
                                "parameter_size": "1.5B",
                                "quantization_level": "Q4_K_M",
                                "context_length": 32768,
                            },
                        }
                    ]
                },
            )
        if request.url.path == "/api/ps":
            return httpx.Response(
                200,
                json={
                    "models": [
                        {
                            "name": VERIFIED_SMALL_MODEL.tag,
                            "model": VERIFIED_SMALL_MODEL.tag,
                            "size": 1_108_565_032,
                            "size_vram": 1_108_565_032,
                            "digest": VERIFIED_SMALL_MODEL.digest,
                            "context_length": 2048,
                            "runner": "llamacpp",
                        }
                    ]
                },
            )
        if request.url.path == "/api/generate":
            body = json.loads(request.content.decode("utf-8"))
            assert body["stream"] is False
            return httpx.Response(
                200,
                json={
                    "model": VERIFIED_SMALL_MODEL.tag,
                    "response": '{"threshold": 75}',
                    "done": True,
                    "done_reason": "stop",
                    "total_duration": 973_830_000,
                    "load_duration": 17_130_000,
                    "prompt_eval_count": 171,
                    "prompt_eval_duration": 18_080_000,
                    "eval_count": 160,
                    "eval_duration": 857_200_000,
                },
            )
        return httpx.Response(404)

    with OllamaHttpTransport(
        transport=httpx.MockTransport(handler),
        telemetry_source=TelemetrySource.SIMULATED,
    ) as tr:
        ver = tr.get_version()
        assert ver.ok and ver.data is not None and ver.data.version == "0.40.19"

        tags = tr.get_tags()
        assert tags.ok and tags.data is not None
        assert tags.data.models[0].digest == VERIFIED_SMALL_MODEL.digest

        ps = tr.get_ps()
        assert ps.ok and ps.data is not None
        obs = ps_result_to_residency_observation(VERIFIED_SMALL_MODEL.tag, ps)
        assert obs.status == ResidencyStatus.RESIDENT
        assert obs.resident_models[0].gpu_offload_ratio == 1.0

        gen = tr.post_generate(_sample_request())
        assert gen.ok and gen.data is not None
        tel = extract_generate_telemetry(
            gen.data, client_wall_ns=gen.client_wall_ns, source=tr.telemetry_source
        )
        assert tel.source == TelemetrySource.SIMULATED
        assert tel.load_duration_ns == 17_130_000
        assert tel.eval_count == 160


def test_empty_residency_list_vs_unknown_residency() -> None:
    def empty_ps(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"models": []})

    def failing_ps(_: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"error": "unavailable"})

    with OllamaHttpTransport(
        transport=httpx.MockTransport(empty_ps),
        telemetry_source=TelemetrySource.SIMULATED,
    ) as tr_empty:
        ps_empty = tr_empty.get_ps()
        assert ps_empty.ok is True
        obs_absent = ps_result_to_residency_observation(VERIFIED_SMALL_MODEL.tag, ps_empty)
        assert obs_absent.status == ResidencyStatus.NOT_RESIDENT
        assert obs_absent.is_cold_start is True

    with OllamaHttpTransport(
        transport=httpx.MockTransport(failing_ps),
        telemetry_source=TelemetrySource.SIMULATED,
    ) as tr_fail:
        ps_fail = tr_fail.get_ps()
        assert ps_fail.ok is False
        obs_unknown = ps_result_to_residency_observation(VERIFIED_SMALL_MODEL.tag, ps_fail)
        assert obs_unknown.status == ResidencyStatus.UNKNOWN
        assert obs_unknown.is_cold_start is None


def test_missing_telemetry_preserved_as_none_never_zero() -> None:
    partial = parse_generate_payload(
        {
            "model": VERIFIED_SMALL_MODEL.tag,
            "response": "ok",
            "done": True,
            "total_duration": 100_000_000,
        }
    )
    tel_partial = extract_generate_telemetry(
        partial, client_wall_ns=120_000_000, source=TelemetrySource.SIMULATED
    )
    assert tel_partial.source == TelemetrySource.SIMULATED
    assert tel_partial.total_duration_ns == 100_000_000
    assert tel_partial.load_duration_ns is None
    assert tel_partial.prompt_eval_duration_ns is None
    assert tel_partial.eval_duration_ns is None
    assert tel_partial.eval_count is None

    no_tel_payload = parse_generate_payload(
        {"model": VERIFIED_SMALL_MODEL.tag, "response": "ok", "done": True}
    )
    tel_none = extract_generate_telemetry(
        no_tel_payload, client_wall_ns=120_000_000, source=TelemetrySource.SIMULATED
    )
    assert tel_none.source == TelemetrySource.UNAVAILABLE
    assert tel_none.total_duration_ns is None


@pytest.mark.parametrize(
    "bad_payload",
    [
        [],
        {"response": "ok", "done": True},  # missing model
        {"model": VERIFIED_SMALL_MODEL.tag, "response": "ok", "done": False},  # streaming false
        {"model": VERIFIED_SMALL_MODEL.tag, "response": "ok", "done": True, "total_duration": -1},
        {"model": VERIFIED_SMALL_MODEL.tag, "response": "ok", "done": True, "eval_count": "10"},
        {"model": VERIFIED_SMALL_MODEL.tag, "response": "ok", "done": True, "eval_count": True},
        {
            "model": VERIFIED_SMALL_MODEL.tag,
            "response": "ok",
            "done": True,
            "eval_count": 5,
            "eval_duration": 0,
        },
        {
            "model": VERIFIED_SMALL_MODEL.tag,
            "response": "ok",
            "done": True,
            "total_duration": 100,
            "load_duration": 200,
        },
    ],
)
def test_generate_parser_rejects_invalid_telemetry_and_schemas(bad_payload: object) -> None:
    with pytest.raises(ValueError):
        parse_generate_payload(bad_payload)


def test_parsers_reject_wrong_types_missing_fields_and_inconsistent_metadata() -> None:
    with pytest.raises(ValueError):
        parse_version_payload(["0.40.19"])

    with pytest.raises(ValueError):
        parse_tags_payload({})  # missing required "models"

    with pytest.raises(ValueError):
        parse_ps_payload({})  # missing required "models"

    # Inconsistent model metadata: size_vram > size
    with pytest.raises(ValueError):
        parse_ps_payload(
            {
                "models": [
                    {
                        "name": VERIFIED_SMALL_MODEL.tag,
                        "size": 1000,
                        "size_vram": 2000,
                    }
                ]
            }
        )

    # Inconsistent model metadata: model != name
    with pytest.raises(ValueError):
        parse_tags_payload(
            {
                "models": [
                    {
                        "name": VERIFIED_SMALL_MODEL.tag,
                        "model": VERIFIED_LARGE_MODEL.tag,
                        "size": 1000,
                        "digest": VERIFIED_SMALL_MODEL.digest,
                    }
                ]
            }
        )

    # Unexpected model returned in /api/generate
    def wrong_model_handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"model": VERIFIED_LARGE_MODEL.tag, "response": "hi", "done": True},
        )

    with OllamaHttpTransport(
        transport=httpx.MockTransport(wrong_model_handler),
        telemetry_source=TelemetrySource.SIMULATED,
    ) as tr:
        res = tr.post_generate(_sample_request())
        assert res.ok is False
        assert res.error is not None
        assert res.error.kind == ExecutionErrorKind.MALFORMED_API_RESPONSE


def test_transport_errors_invalid_json_timeouts_http_status_and_no_retries() -> None:
    call_count = 0

    def bad_json(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"{corrupted")

    with OllamaHttpTransport(
        transport=httpx.MockTransport(bad_json),
        telemetry_source=TelemetrySource.SIMULATED,
    ) as tr:
        r_bad = tr.get_version()
        assert r_bad.ok is False
        assert r_bad.error is not None
        assert r_bad.error.kind == ExecutionErrorKind.MALFORMED_API_RESPONSE

    def timeout_handler(req: httpx.Request) -> httpx.Response:
        nonlocal call_count
        call_count += 1
        raise httpx.ReadTimeout("timed out", request=req)

    with OllamaHttpTransport(
        transport=httpx.MockTransport(timeout_handler),
        telemetry_source=TelemetrySource.SIMULATED,
    ) as tr:
        r_to = tr.post_generate(_sample_request(prompt="SENSITIVE_PROMPT_SECRET"))
        assert call_count == 1  # zero implicit retries
        assert r_to.ok is False
        assert r_to.error is not None
        assert r_to.error.kind == ExecutionErrorKind.TIMEOUT
        assert r_to.error.retryable is True
        assert "SENSITIVE_PROMPT_SECRET" not in r_to.error.message
        assert "SENSITIVE_PROMPT_SECRET" not in (r_to.error.raw_detail or "")

    def connect_err(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=req)

    with OllamaHttpTransport(
        transport=httpx.MockTransport(connect_err),
        telemetry_source=TelemetrySource.SIMULATED,
    ) as tr:
        r_conn = tr.get_ps()
        assert r_conn.ok is False
        assert r_conn.error is not None
        assert r_conn.error.kind == ExecutionErrorKind.TRANSPORT_ERROR
        # Failure followed by ps conversion must not cause a second unhandled exception
        obs = ps_result_to_residency_observation(VERIFIED_SMALL_MODEL.tag, r_conn)
        assert obs.status == ResidencyStatus.UNKNOWN

    def not_found(_: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"error": "model not found"})

    def redirect_302(_: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "http://evil.example/"})

    with OllamaHttpTransport(
        transport=httpx.MockTransport(not_found),
        telemetry_source=TelemetrySource.SIMULATED,
    ) as tr:
        r_404 = tr.post_generate(_sample_request())
        assert r_404.ok is False
        assert r_404.error is not None
        assert r_404.error.kind == ExecutionErrorKind.MODEL_UNAVAILABLE
        assert r_404.error.retryable is False
        assert r_404.http_status == 404

    with OllamaHttpTransport(
        transport=httpx.MockTransport(redirect_302),
        telemetry_source=TelemetrySource.SIMULATED,
    ) as tr:
        r_redir = tr.get_version()
        assert r_redir.ok is False
        assert r_redir.http_status == 302
        assert r_redir.error is not None
        assert r_redir.error.kind == ExecutionErrorKind.TRANSPORT_ERROR


def test_request_and_response_size_bounds_and_deadline() -> None:
    seen_calls = 0

    def ok_handler(_: httpx.Request) -> httpx.Response:
        nonlocal seen_calls
        seen_calls += 1
        return httpx.Response(200, content=b'{"version": "' + b"x" * 2048 + b'"}')

    cfg = OllamaTransportConfig(
        max_request_bytes=1024,
        max_response_bytes=1024,
        connect_timeout_s=1.0,
        read_timeout_s=1.0,
        total_deadline_s=1.0,
    )
    with OllamaHttpTransport(
        cfg,
        transport=httpx.MockTransport(ok_handler),
        telemetry_source=TelemetrySource.SIMULATED,
    ) as tr:
        big_req = _sample_request(prompt="A" * 2048)
        r_big_req = tr.post_generate(big_req)
        assert seen_calls == 0  # rejected before hitting transport
        assert r_big_req.ok is False
        assert r_big_req.error is not None
        assert r_big_req.error.kind == ExecutionErrorKind.TRANSPORT_ERROR

        r_big_resp = tr.get_version()
        assert r_big_resp.ok is False
        assert r_big_resp.error is not None
        assert r_big_resp.error.kind == ExecutionErrorKind.TRANSPORT_ERROR
        assert "max_response_bytes" in r_big_resp.error.message

    # Streamed chunked response without Content-Length exceeding max_response_bytes
    class ChunkedStream(httpx.SyncByteStream):
        def __iter__(self):
            yield b'{"version": "'
            yield b"x" * 2048
            yield b'"}'

    with OllamaHttpTransport(
        cfg,
        transport=httpx.MockTransport(lambda _: httpx.Response(200, stream=ChunkedStream())),
        telemetry_source=TelemetrySource.SIMULATED,
    ) as tr_chunked:
        r_chunked = tr_chunked.get_version()
        assert r_chunked.ok is False
        assert r_chunked.error is not None
        assert r_chunked.error.kind == ExecutionErrorKind.TRANSPORT_ERROR
        assert "max_response_bytes" in r_chunked.error.message


def test_wall_clock_deadline_aborts_without_sleeping(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeClock:
        def __init__(self, times_ns: list[int]) -> None:
            self._times = times_ns
            self._idx = 0

        def __call__(self) -> int:
            val = self._times[min(self._idx, len(self._times) - 1)]
            self._idx += 1
            return val

    # 1. Per-request socket timeouts clamped to remaining budget & request.config.timeout_s
    seen_timeouts: list[dict[str, float]] = []

    def inspect_timeout(req: httpx.Request) -> httpx.Response:
        seen_timeouts.append(dict(req.extensions["timeout"]))
        return httpx.Response(200, json={"version": "0.40.19"})

    monkeypatch.setattr(
        "switchboard.executors.ollama_transport.time.perf_counter_ns",
        FakeClock([1_000_000_000, 3_000_000_000, 3_100_000_000]),
    )
    cfg = OllamaTransportConfig(
        connect_timeout_s=5.0,
        read_timeout_s=120.0,
        write_timeout_s=10.0,
        pool_timeout_s=5.0,
        total_deadline_s=5.0,
    )
    with OllamaHttpTransport(
        cfg,
        transport=httpx.MockTransport(inspect_timeout),
        telemetry_source=TelemetrySource.SIMULATED,
    ) as tr:
        res_ok = tr.get_version()
        assert res_ok.ok is True
        assert seen_timeouts == [{"connect": 3.0, "read": 3.0, "write": 3.0, "pool": 3.0}]

    # Also verify post_generate clamps socket timeout to request.config.timeout_s=2.0
    seen_gen_timeouts: list[dict[str, float]] = []

    def inspect_gen_timeout(req: httpx.Request) -> httpx.Response:
        seen_gen_timeouts.append(dict(req.extensions["timeout"]))
        return httpx.Response(
            200,
            json={"model": VERIFIED_SMALL_MODEL.tag, "response": "ok", "done": True},
        )

    monkeypatch.setattr(
        "switchboard.executors.ollama_transport.time.perf_counter_ns",
        FakeClock([1_000_000_000, 1_000_000_000]),
    )
    with OllamaHttpTransport(
        OllamaTransportConfig(connect_timeout_s=5.0, read_timeout_s=120.0, total_deadline_s=120.0),
        transport=httpx.MockTransport(inspect_gen_timeout),
        telemetry_source=TelemetrySource.SIMULATED,
    ) as tr_gen:
        res_gen = tr_gen.post_generate(_sample_request(timeout_s=2.0))
        assert res_gen.ok is True
        assert seen_gen_timeouts == [{"connect": 2.0, "read": 2.0, "write": 2.0, "pool": 2.0}]

    # 2. Expired before opening stream (transport never called)
    pre_calls = 0

    def count_calls(_: httpx.Request) -> httpx.Response:
        nonlocal pre_calls
        pre_calls += 1
        return httpx.Response(200, json={"version": "0.40.19"})

    monkeypatch.setattr(
        "switchboard.executors.ollama_transport.time.perf_counter_ns",
        FakeClock([1_000_000_000, 6_000_000_000]),
    )
    with OllamaHttpTransport(
        OllamaTransportConfig(total_deadline_s=5.0, connect_timeout_s=1.0),
        transport=httpx.MockTransport(count_calls),
        telemetry_source=TelemetrySource.SIMULATED,
    ) as tr_pre:
        res_pre = tr_pre.get_version()
        assert pre_calls == 0
        assert res_pre.ok is False
        assert res_pre.error is not None
        assert res_pre.error.kind == ExecutionErrorKind.TIMEOUT

    # 3. Expired at Checkpoint 1 (after headers, before body reads)
    monkeypatch.setattr(
        "switchboard.executors.ollama_transport.time.perf_counter_ns",
        FakeClock([1_000_000_000, 2_000_000_000, 7_000_000_000]),
    )
    with OllamaHttpTransport(
        OllamaTransportConfig(total_deadline_s=5.0, connect_timeout_s=1.0),
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json={"version": "0.40.19"})),
        telemetry_source=TelemetrySource.SIMULATED,
    ) as tr_hdr:
        res_hdr = tr_hdr.get_version()
        assert res_hdr.ok is False
        assert res_hdr.error is not None
        assert res_hdr.error.kind == ExecutionErrorKind.TIMEOUT

    # 4. Expired at Checkpoint 2 (during chunked body read)
    monkeypatch.setattr(
        "switchboard.executors.ollama_transport.time.perf_counter_ns",
        FakeClock([1_000_000_000, 2_000_000_000, 2_000_000_000, 7_000_000_000]),
    )
    with OllamaHttpTransport(
        OllamaTransportConfig(total_deadline_s=5.0, connect_timeout_s=1.0),
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json={"version": "0.40.19"})),
        telemetry_source=TelemetrySource.SIMULATED,
    ) as tr_body:
        res_body = tr_body.get_version()
        assert res_body.ok is False
        assert res_body.error is not None
        assert res_body.error.kind == ExecutionErrorKind.TIMEOUT

    # 5. Expired at Checkpoint 3 (after empty 0-chunk body completion)
    class EmptyStream(httpx.SyncByteStream):
        def __iter__(self):
            return iter(())

    monkeypatch.setattr(
        "switchboard.executors.ollama_transport.time.perf_counter_ns",
        FakeClock([1_000_000_000, 2_000_000_000, 2_000_000_000, 7_000_000_000]),
    )
    with OllamaHttpTransport(
        OllamaTransportConfig(total_deadline_s=5.0, connect_timeout_s=1.0),
        transport=httpx.MockTransport(lambda _: httpx.Response(200, stream=EmptyStream())),
        telemetry_source=TelemetrySource.SIMULATED,
    ) as tr_empty_body:
        res_empty = tr_empty_body.get_version()
        assert res_empty.ok is False
        assert res_empty.error is not None
        assert res_empty.error.kind == ExecutionErrorKind.TIMEOUT

    # 6. Expired at Checkpoint 4 (after JSON parsing: never return ok=True once expired)
    monkeypatch.setattr(
        "switchboard.executors.ollama_transport.time.perf_counter_ns",
        FakeClock(
            [
                1_000_000_000,  # t0
                2_000_000_000,  # pre-stream
                2_000_000_000,  # after headers
                2_000_000_000,  # chunk 1
                2_000_000_000,  # after body
                7_000_000_000,  # after JSON parsing -> expired!
            ]
        ),
    )
    with OllamaHttpTransport(
        OllamaTransportConfig(total_deadline_s=5.0, connect_timeout_s=1.0),
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json={"version": "0.40.19"})),
        telemetry_source=TelemetrySource.SIMULATED,
    ) as tr_post_parse:
        res_post = tr_post_parse.get_version()
        assert res_post.ok is False
        assert res_post.data is None
        assert res_post.error is not None
        assert res_post.error.kind == ExecutionErrorKind.TIMEOUT
        assert "wall-clock deadline" in res_post.error.message
