"""Minimal synchronous, injectable HTTP transport and strict parsers for local Ollama.

Restricts connections to the approved local Ollama endpoint (default
``http://127.0.0.1:11434``), disables proxy inheritance and HTTP redirects,
enforces explicit socket timeouts alongside an absolute wall-clock deadline,
bounds request/response byte sizes, disables implicit retries, and returns
structured ``ExecutionError`` objects without raising unhandled transport
exceptions.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import urlparse

import httpx
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictFloat,
    StrictInt,
    ValidationError,
    field_validator,
    model_validator,
)

from switchboard.contracts import (
    ExecutionError,
    ExecutionErrorKind,
    InferenceRequest,
    ResidencyObservation,
    ResidencyStatus,
    ResidentModelInfo,
    StrictContractModel,
    TelemetrySource,
    TimingAndTokenTelemetry,
)

DEFAULT_OLLAMA_BASE_URL = "http://127.0.0.1:11434"
_APPROVED_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost"})
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")


def validate_local_ollama_url(url: str) -> str:
    """Validate that ``url`` points solely to the approved local HTTP Ollama server."""
    stripped = url.strip()
    if not stripped:
        raise ValueError("Ollama base URL cannot be empty")
    parsed = urlparse(stripped)
    if parsed.scheme != "http":
        raise ValueError("Only plain HTTP local Ollama URLs are permitted in Stage 1B.1")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("Credentials in Ollama URL are forbidden")
    if parsed.hostname not in _APPROVED_LOCAL_HOSTS:
        raise ValueError(
            f"Ollama host '{parsed.hostname}' is outside approved local hosts "
            f"{sorted(_APPROVED_LOCAL_HOSTS)}"
        )
    if parsed.port not in (None, 11434):
        raise ValueError("Only standard local Ollama port 11434 is permitted")
    if parsed.path not in ("", "/") or parsed.query or parsed.fragment or parsed.params:
        raise ValueError("Ollama base URL must not contain path, query, or fragment components")
    port = parsed.port or 11434
    return f"http://{parsed.hostname}:{port}"


class OllamaWireModel(BaseModel):
    """Strict scalar validation for Ollama wire payloads, ignoring benign extra keys."""

    model_config = ConfigDict(
        frozen=True,
        extra="ignore",
        str_strip_whitespace=True,
        allow_inf_nan=False,
    )


class OllamaTransportConfig(StrictContractModel):
    """Bounded configuration for synchronous Ollama HTTP transport.

    ``connect_timeout_s`` and ``read_timeout_s`` bound individual socket
    operations in HTTPX, whereas ``total_deadline_s`` enforces a best-effort
    absolute wall-clock deadline across the entire request/response exchange.
    Because synchronous Python socket calls cannot preemptively interrupt a
    blocking kernel recv/connect mid-call, per-request socket timeouts are
    clamped to the remaining budget and the wall-clock deadline is re-checked
    before streaming, after headers, during body reads, after body completion,
    and after JSON parsing (never guaranteeing mid-syscall cancellation).
    """

    base_url: str = Field(default=DEFAULT_OLLAMA_BASE_URL)
    connect_timeout_s: StrictFloat = Field(default=5.0, gt=0.0, le=30.0)
    read_timeout_s: StrictFloat = Field(default=120.0, gt=0.0, le=300.0)
    write_timeout_s: StrictFloat = Field(default=10.0, gt=0.0, le=60.0)
    pool_timeout_s: StrictFloat = Field(default=5.0, gt=0.0, le=30.0)
    total_deadline_s: StrictFloat = Field(default=120.0, gt=0.0, le=300.0)
    max_request_bytes: StrictInt = Field(default=262_144, ge=1024, le=4_194_304)
    max_response_bytes: StrictInt = Field(default=1_048_576, ge=1024, le=16_777_216)

    @field_validator("base_url")
    @classmethod
    def _validate_base_url(cls, value: str) -> str:
        return validate_local_ollama_url(value)

    @model_validator(mode="after")
    def _validate_deadline_consistency(self) -> OllamaTransportConfig:
        if self.total_deadline_s < self.connect_timeout_s:
            raise ValueError("total_deadline_s must be >= connect_timeout_s")
        return self


class OllamaVersionResponse(OllamaWireModel):
    """Typed schema for ``GET /api/version``."""

    version: str = Field(min_length=1)


class OllamaModelDetails(OllamaWireModel):
    """Typed ``details`` block returned by ``/api/tags`` and ``/api/ps``."""

    parent_model: str | None = None
    format: str | None = None
    family: str | None = None
    families: tuple[str, ...] | None = None
    parameter_size: str | None = None
    quantization_level: str | None = None
    context_length: StrictInt | None = Field(default=None, gt=0)
    embedding_length: StrictInt | None = Field(default=None, gt=0)
    runner: str | None = None


class OllamaTagModel(OllamaWireModel):
    """Single installed model entry from ``GET /api/tags``."""

    name: str = Field(min_length=1)
    model: str | None = None
    modified_at: datetime | None = None
    size: StrictInt = Field(ge=0)
    digest: str
    details: OllamaModelDetails | None = None

    @field_validator("digest")
    @classmethod
    def _validate_digest(cls, value: str) -> str:
        normalized = value.removeprefix("sha256:").lower()
        if not _HEX64_RE.match(normalized):
            raise ValueError("digest must be a 64-character lowercase SHA-256 hex string")
        return normalized

    @model_validator(mode="after")
    def _validate_consistent_name(self) -> OllamaTagModel:
        if self.model is not None and self.model != self.name:
            raise ValueError(
                f"inconsistent tag metadata: model='{self.model}' != name='{self.name}'"
            )
        return self


class OllamaTagsResponse(OllamaWireModel):
    """Typed schema for ``GET /api/tags``."""

    models: tuple[OllamaTagModel, ...]


class OllamaPsModel(OllamaWireModel):
    """Single resident model entry from ``GET /api/ps``."""

    name: str = Field(min_length=1)
    model: str | None = None
    size: StrictInt = Field(ge=0)
    size_vram: StrictInt = Field(ge=0)
    digest: str | None = None
    details: OllamaModelDetails | None = None
    expires_at: datetime | None = None
    context_length: StrictInt | None = Field(default=None, gt=0)
    runner: str | None = None

    @field_validator("digest")
    @classmethod
    def _validate_optional_digest(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.removeprefix("sha256:").lower()
        if not _HEX64_RE.match(normalized):
            raise ValueError("digest must be a 64-character lowercase SHA-256 hex string")
        return normalized

    @model_validator(mode="after")
    def _validate_ps_consistency(self) -> OllamaPsModel:
        if self.size_vram > self.size:
            raise ValueError(f"size_vram ({self.size_vram}) exceeds total size ({self.size})")
        if self.model is not None and self.model != self.name:
            raise ValueError(
                f"inconsistent ps metadata: model='{self.model}' != name='{self.name}'"
            )
        return self

    def to_resident_model_info(self) -> ResidentModelInfo:
        ratio = round(self.size_vram / self.size, 4) if self.size > 0 else None
        return ResidentModelInfo(
            name=self.name,
            digest=self.digest,
            size_bytes=self.size,
            size_vram_bytes=self.size_vram,
            context_length=self.context_length,
            gpu_offload_ratio=ratio,
            expires_at=self.expires_at,
            runner=self.runner,
        )


class OllamaPsResponse(OllamaWireModel):
    """Typed schema for ``GET /api/ps``."""

    models: tuple[OllamaPsModel, ...]


class OllamaGenerateResponse(OllamaWireModel):
    """Typed schema for non-streaming ``POST /api/generate`` responses."""

    model: str = Field(min_length=1)
    created_at: datetime | None = None
    response: str
    done: StrictBool
    done_reason: str | None = None
    total_duration: StrictInt | None = Field(default=None, ge=0)
    load_duration: StrictInt | None = Field(default=None, ge=0)
    prompt_eval_count: StrictInt | None = Field(default=None, ge=0)
    prompt_eval_duration: StrictInt | None = Field(default=None, ge=0)
    eval_count: StrictInt | None = Field(default=None, ge=0)
    eval_duration: StrictInt | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _validate_generate_response(self) -> OllamaGenerateResponse:
        if not self.done:
            raise ValueError("non-streaming /api/generate response must have done=True")
        if (
            self.eval_count is not None
            and self.eval_count > 0
            and self.eval_duration is not None
            and self.eval_duration == 0
        ):
            raise ValueError("eval_duration cannot be 0 when eval_count > 0")
        if (
            self.prompt_eval_count is not None
            and self.prompt_eval_count > 0
            and self.prompt_eval_duration is not None
            and self.prompt_eval_duration == 0
        ):
            raise ValueError("prompt_eval_duration cannot be 0 when prompt_eval_count > 0")
        if self.total_duration is not None:
            for name, val in (
                ("load_duration", self.load_duration),
                ("prompt_eval_duration", self.prompt_eval_duration),
                ("eval_duration", self.eval_duration),
            ):
                if val is not None and val > self.total_duration:
                    raise ValueError(f"{name} ({val}) cannot exceed total_duration")
        return self


@dataclass(frozen=True)
class TransportResult[T: BaseModel]:
    """Structured outcome returned by transport operations without raising on failure."""

    ok: bool
    data: T | None
    error: ExecutionError | None
    client_wall_ns: int
    http_status: int | None = None


def parse_version_payload(payload: object) -> OllamaVersionResponse:
    """Validate and parse a ``GET /api/version`` JSON object."""
    if not isinstance(payload, dict):
        raise ValueError("Ollama /api/version response must be a JSON object")
    return OllamaVersionResponse.model_validate(payload)


def parse_tags_payload(payload: object) -> OllamaTagsResponse:
    """Validate and parse a ``GET /api/tags`` JSON object."""
    if not isinstance(payload, dict):
        raise ValueError("Ollama /api/tags response must be a JSON object")
    return OllamaTagsResponse.model_validate(payload)


def parse_ps_payload(payload: object) -> OllamaPsResponse:
    """Validate and parse a ``GET /api/ps`` JSON object."""
    if not isinstance(payload, dict):
        raise ValueError("Ollama /api/ps response must be a JSON object")
    return OllamaPsResponse.model_validate(payload)


def parse_generate_payload(
    payload: object, *, expected_model: str | None = None
) -> OllamaGenerateResponse:
    """Validate and parse a non-streaming ``POST /api/generate`` JSON object."""
    if not isinstance(payload, dict):
        raise ValueError("Ollama /api/generate response must be a JSON object")
    parsed = OllamaGenerateResponse.model_validate(payload)
    if expected_model is not None and parsed.model != expected_model:
        raise ValueError(
            f"unexpected model in /api/generate response: expected '{expected_model}', "
            f"got '{parsed.model}'"
        )
    return parsed


def extract_generate_telemetry(
    parsed: OllamaGenerateResponse,
    *,
    client_wall_ns: int | None,
    source: TelemetrySource = TelemetrySource.MEASURED,
) -> TimingAndTokenTelemetry:
    """Convert ``OllamaGenerateResponse`` timing/tokens into ``TimingAndTokenTelemetry``.

    Missing server metrics remain ``None`` (never coerced to ``0``). If all
    server fields are ``None``, ``TelemetrySource.UNAVAILABLE`` is used.
    """
    server_values = (
        parsed.total_duration,
        parsed.load_duration,
        parsed.prompt_eval_duration,
        parsed.eval_duration,
        parsed.prompt_eval_count,
        parsed.eval_count,
    )
    if all(v is None for v in server_values):
        return TimingAndTokenTelemetry(
            source=TelemetrySource.UNAVAILABLE,
            client_wall_ns=client_wall_ns,
        )
    effective_source = TelemetrySource.SIMULATED if source == TelemetrySource.SIMULATED else source
    return TimingAndTokenTelemetry(
        source=effective_source,
        client_wall_ns=client_wall_ns,
        total_duration_ns=parsed.total_duration,
        load_duration_ns=parsed.load_duration,
        prompt_eval_duration_ns=parsed.prompt_eval_duration,
        eval_duration_ns=parsed.eval_duration,
        prompt_eval_count=parsed.prompt_eval_count,
        eval_count=parsed.eval_count,
    )


def ps_result_to_residency_observation(
    target_model_tag: str,
    ps_result: TransportResult[OllamaPsResponse],
    *,
    observed_at_utc: datetime | None = None,
) -> ResidencyObservation:
    """Convert a ``GET /api/ps`` transport outcome into a ``ResidencyObservation``.

    Distinguishes a failed/unavailable ``/api/ps`` call (``UNKNOWN``) from a
    valid empty residency list (``NOT_RESIDENT``) and a matching entry (``RESIDENT``).
    """
    if not ps_result.ok or ps_result.data is None:
        return ResidencyObservation(
            target_model_tag=target_model_tag,
            status=ResidencyStatus.UNKNOWN,
            observed_at_utc=observed_at_utc,
            resident_models=(),
        )

    resident_models = tuple(m.to_resident_model_info() for m in ps_result.data.models)
    is_present = any(m.name == target_model_tag for m in resident_models)
    return ResidencyObservation(
        target_model_tag=target_model_tag,
        status=ResidencyStatus.RESIDENT if is_present else ResidencyStatus.NOT_RESIDENT,
        observed_at_utc=observed_at_utc,
        resident_models=resident_models,
    )


def build_generate_payload(request: InferenceRequest) -> dict[str, object]:
    """Build a bounded, non-streaming ``POST /api/generate`` JSON payload."""
    options: dict[str, object] = {
        "num_ctx": request.config.num_ctx,
        "num_predict": request.config.num_predict,
        "temperature": request.config.temperature,
    }
    if request.config.seed is not None:
        options["seed"] = request.config.seed
    if request.config.num_gpu is not None:
        options["num_gpu"] = request.config.num_gpu

    payload: dict[str, object] = {
        "model": request.model.tag,
        "prompt": request.prompt,
        "stream": False,
        "keep_alive": request.config.keep_alive,
        "options": options,
    }
    if request.system_prompt is not None:
        payload["system"] = request.system_prompt
    if request.config.response_format is not None:
        payload["format"] = request.config.response_format
    return payload


class OllamaHttpTransport:
    """Minimal synchronous, injectable HTTP transport for local Ollama API calls."""

    def __init__(
        self,
        config: OllamaTransportConfig | None = None,
        *,
        transport: httpx.BaseTransport | None = None,
        telemetry_source: TelemetrySource = TelemetrySource.MEASURED,
    ) -> None:
        self.config = config or OllamaTransportConfig()
        if isinstance(transport, httpx.MockTransport) and (
            telemetry_source == TelemetrySource.MEASURED
        ):
            raise ValueError("MockTransport cannot emit TelemetrySource.MEASURED")
        if telemetry_source == TelemetrySource.UNAVAILABLE:
            raise ValueError("Transport telemetry_source must be MEASURED or SIMULATED")

        self.telemetry_source = telemetry_source
        effective_transport = transport if transport is not None else httpx.HTTPTransport(retries=0)
        timeout = httpx.Timeout(
            connect=self.config.connect_timeout_s,
            read=self.config.read_timeout_s,
            write=self.config.write_timeout_s,
            pool=self.config.pool_timeout_s,
        )
        self._client = httpx.Client(
            base_url=self.config.base_url,
            transport=effective_transport,
            timeout=timeout,
            trust_env=False,
            follow_redirects=False,
        )

    def __enter__(self) -> OllamaHttpTransport:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        """Close underlying HTTP connection pool."""
        self._client.close()

    def get_version(
        self, *, deadline_s: float | None = None
    ) -> TransportResult[OllamaVersionResponse]:
        """Fetch and validate ``GET /api/version``."""
        return self._request_json(
            "GET",
            "/api/version",
            deadline_s=deadline_s,
            parser=parse_version_payload,
        )

    def get_tags(self, *, deadline_s: float | None = None) -> TransportResult[OllamaTagsResponse]:
        """Fetch and validate ``GET /api/tags``."""
        return self._request_json(
            "GET",
            "/api/tags",
            deadline_s=deadline_s,
            parser=parse_tags_payload,
        )

    def get_ps(self, *, deadline_s: float | None = None) -> TransportResult[OllamaPsResponse]:
        """Fetch and validate ``GET /api/ps``."""
        return self._request_json(
            "GET",
            "/api/ps",
            deadline_s=deadline_s,
            parser=parse_ps_payload,
        )

    def post_generate(
        self,
        request: InferenceRequest,
        *,
        deadline_s: float | None = None,
    ) -> TransportResult[OllamaGenerateResponse]:
        """Send non-streaming ``POST /api/generate`` and parse response."""
        payload = build_generate_payload(request)
        effective_deadline = (
            min(self.config.total_deadline_s, request.config.timeout_s)
            if deadline_s is None
            else min(self.config.total_deadline_s, request.config.timeout_s, deadline_s)
        )
        return self._request_json(
            "POST",
            "/api/generate",
            json_payload=payload,
            deadline_s=effective_deadline,
            parser=lambda raw: parse_generate_payload(raw, expected_model=request.model.tag),
        )

    def post_unload(
        self,
        model_tag: str,
        *,
        deadline_s: float | None = None,
    ) -> TransportResult[OllamaGenerateResponse]:
        """Explicitly request Ollama to unload ``model_tag`` via ``keep_alive=0``."""
        payload: dict[str, object] = {
            "model": model_tag,
            "keep_alive": 0,
            "stream": False,
        }
        return self._request_json(
            "POST",
            "/api/generate",
            json_payload=payload,
            deadline_s=deadline_s,
            parser=lambda raw: parse_generate_payload(raw, expected_model=model_tag),
        )

    def _deadline_exceeded_result[T: BaseModel](
        self,
        *,
        method: str,
        path: str,
        effective_deadline: float,
        t0_ns: int,
        http_status: int | None = None,
    ) -> TransportResult[T]:
        return TransportResult(
            ok=False,
            data=None,
            error=ExecutionError(
                kind=ExecutionErrorKind.TIMEOUT,
                message=(
                    f"Ollama {method} {path} exceeded wall-clock deadline ({effective_deadline}s)"
                ),
                retryable=True,
                http_status=http_status,
            ),
            client_wall_ns=max(0, time.perf_counter_ns() - t0_ns),
            http_status=http_status,
        )

    def _clamped_timeout(self, remaining_ns: int) -> httpx.Timeout:
        remaining_s = remaining_ns / 1_000_000_000
        return httpx.Timeout(
            connect=min(self.config.connect_timeout_s, remaining_s),
            read=min(self.config.read_timeout_s, remaining_s),
            write=min(self.config.write_timeout_s, remaining_s),
            pool=min(self.config.pool_timeout_s, remaining_s),
        )

    def _request_json[T: BaseModel](
        self,
        method: str,
        path: str,
        *,
        parser: Callable[[object], T],
        json_payload: dict[str, object] | None = None,
        deadline_s: float | None = None,
    ) -> TransportResult[T]:
        t0_ns = time.perf_counter_ns()
        effective_deadline = self.config.total_deadline_s if deadline_s is None else deadline_s
        deadline_ns = t0_ns + int(effective_deadline * 1_000_000_000)

        body_bytes: bytes | None = None
        headers: dict[str, str] = {"Accept": "application/json"}
        if json_payload is not None:
            try:
                body_bytes = json.dumps(json_payload, ensure_ascii=False).encode("utf-8")
            except (TypeError, ValueError) as exc:
                return TransportResult(
                    ok=False,
                    data=None,
                    error=ExecutionError(
                        kind=ExecutionErrorKind.TRANSPORT_ERROR,
                        message="Failed to serialize Ollama request payload",
                        retryable=False,
                        raw_detail=str(exc)[:200],
                    ),
                    client_wall_ns=max(0, time.perf_counter_ns() - t0_ns),
                )
            if len(body_bytes) > self.config.max_request_bytes:
                return TransportResult(
                    ok=False,
                    data=None,
                    error=ExecutionError(
                        kind=ExecutionErrorKind.TRANSPORT_ERROR,
                        message=(
                            f"Request body ({len(body_bytes)} B) exceeds max_request_bytes "
                            f"({self.config.max_request_bytes} B)"
                        ),
                        retryable=False,
                    ),
                    client_wall_ns=max(0, time.perf_counter_ns() - t0_ns),
                )
            headers["Content-Type"] = "application/json"

        remaining_ns = deadline_ns - time.perf_counter_ns()
        if remaining_ns <= 0:
            return self._deadline_exceeded_result(
                method=method,
                path=path,
                effective_deadline=effective_deadline,
                t0_ns=t0_ns,
            )

        try:
            with self._client.stream(
                method,
                path,
                content=body_bytes,
                headers=headers,
                timeout=self._clamped_timeout(remaining_ns),
            ) as response:
                status_code = response.status_code

                # Checkpoint 1: immediately after response headers arrive.
                if time.perf_counter_ns() > deadline_ns:
                    return self._deadline_exceeded_result(
                        method=method,
                        path=path,
                        effective_deadline=effective_deadline,
                        t0_ns=t0_ns,
                        http_status=status_code,
                    )

                # Reject oversized declared Content-Length before reading body.
                content_len_hdr = response.headers.get("content-length")
                if content_len_hdr is not None:
                    try:
                        declared_len = int(content_len_hdr)
                    except ValueError:
                        declared_len = -1
                    if declared_len > self.config.max_response_bytes:
                        return TransportResult(
                            ok=False,
                            data=None,
                            error=ExecutionError(
                                kind=ExecutionErrorKind.TRANSPORT_ERROR,
                                message=(
                                    f"Response Content-Length ({declared_len} B) exceeds "
                                    f"max_response_bytes ({self.config.max_response_bytes} B)"
                                ),
                                retryable=False,
                                http_status=status_code,
                            ),
                            client_wall_ns=max(0, time.perf_counter_ns() - t0_ns),
                            http_status=status_code,
                        )

                chunks = bytearray()
                # Checkpoint 2: during chunked body reads.
                for chunk in response.iter_bytes():
                    if time.perf_counter_ns() > deadline_ns:
                        return self._deadline_exceeded_result(
                            method=method,
                            path=path,
                            effective_deadline=effective_deadline,
                            t0_ns=t0_ns,
                            http_status=status_code,
                        )
                    chunks.extend(chunk)
                    if len(chunks) > self.config.max_response_bytes:
                        return TransportResult(
                            ok=False,
                            data=None,
                            error=ExecutionError(
                                kind=ExecutionErrorKind.TRANSPORT_ERROR,
                                message=(
                                    f"Response body exceeded max_response_bytes "
                                    f"({self.config.max_response_bytes} B)"
                                ),
                                retryable=False,
                                http_status=status_code,
                            ),
                            client_wall_ns=max(0, time.perf_counter_ns() - t0_ns),
                            http_status=status_code,
                        )

                # Checkpoint 3: immediately after body completion (catches 0-chunk/EOF delays).
                if time.perf_counter_ns() > deadline_ns:
                    return self._deadline_exceeded_result(
                        method=method,
                        path=path,
                        effective_deadline=effective_deadline,
                        t0_ns=t0_ns,
                        http_status=status_code,
                    )

                if status_code < 200 or status_code >= 300:
                    kind = (
                        ExecutionErrorKind.MODEL_UNAVAILABLE
                        if status_code == 404 and path == "/api/generate"
                        else ExecutionErrorKind.TRANSPORT_ERROR
                    )
                    retryable = status_code >= 500 or status_code == 429
                    return TransportResult(
                        ok=False,
                        data=None,
                        error=ExecutionError(
                            kind=kind,
                            message=f"Ollama {method} {path} returned HTTP {status_code}",
                            retryable=retryable,
                            http_status=status_code,
                        ),
                        client_wall_ns=max(0, time.perf_counter_ns() - t0_ns),
                        http_status=status_code,
                    )

                try:
                    decoded = chunks.decode("utf-8")
                    raw_json = json.loads(decoded)
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    return TransportResult(
                        ok=False,
                        data=None,
                        error=ExecutionError(
                            kind=ExecutionErrorKind.MALFORMED_API_RESPONSE,
                            message=f"Invalid JSON from Ollama {method} {path}",
                            retryable=True,
                            http_status=status_code,
                            raw_detail=str(exc)[:200],
                        ),
                        client_wall_ns=max(0, time.perf_counter_ns() - t0_ns),
                        http_status=status_code,
                    )

                try:
                    parsed_obj = parser(raw_json)
                except (ValidationError, ValueError, TypeError) as exc:
                    return TransportResult(
                        ok=False,
                        data=None,
                        error=ExecutionError(
                            kind=ExecutionErrorKind.MALFORMED_API_RESPONSE,
                            message=f"Malformed Ollama schema from {method} {path}",
                            retryable=True,
                            http_status=status_code,
                            raw_detail=str(exc)[:200],
                        ),
                        client_wall_ns=max(0, time.perf_counter_ns() - t0_ns),
                        http_status=status_code,
                    )

                # Checkpoint 4: after JSON parsing; never report an expired request as succeeded.
                if time.perf_counter_ns() > deadline_ns:
                    return self._deadline_exceeded_result(
                        method=method,
                        path=path,
                        effective_deadline=effective_deadline,
                        t0_ns=t0_ns,
                        http_status=status_code,
                    )

                return TransportResult(
                    ok=True,
                    data=parsed_obj,
                    error=None,
                    client_wall_ns=max(0, time.perf_counter_ns() - t0_ns),
                    http_status=status_code,
                )
        except httpx.TimeoutException as exc:
            return TransportResult(
                ok=False,
                data=None,
                error=ExecutionError(
                    kind=ExecutionErrorKind.TIMEOUT,
                    message=f"Ollama transport timeout on {method} {path}",
                    retryable=True,
                    raw_detail=type(exc).__name__,
                ),
                client_wall_ns=max(0, time.perf_counter_ns() - t0_ns),
            )
        except httpx.HTTPError as exc:
            return TransportResult(
                ok=False,
                data=None,
                error=ExecutionError(
                    kind=ExecutionErrorKind.TRANSPORT_ERROR,
                    message=f"Ollama transport error on {method} {path}",
                    retryable=True,
                    raw_detail=type(exc).__name__,
                ),
                client_wall_ns=max(0, time.perf_counter_ns() - t0_ns),
            )
        except Exception as exc:
            return TransportResult(
                ok=False,
                data=None,
                error=ExecutionError(
                    kind=ExecutionErrorKind.TRANSPORT_ERROR,
                    message=f"Unexpected transport failure on {method} {path}",
                    retryable=False,
                    raw_detail=type(exc).__name__,
                ),
                client_wall_ns=max(0, time.perf_counter_ns() - t0_ns),
            )
