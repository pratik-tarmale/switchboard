"""Live-capable OllamaExecutor built atop typed contracts and OllamaHttpTransport."""

from __future__ import annotations

import time
from datetime import UTC, datetime

from switchboard.config import SwitchboardConfig, build_p1a_single_residency_config
from switchboard.contracts import (
    ExecutionError,
    ExecutionErrorKind,
    ExecutionOverheadNs,
    ExecutionStatus,
    InferenceRequest,
    InferenceResult,
    ModelIdentity,
    ModelTier,
    ResidencyObservation,
    ResidencyStatus,
    TelemetrySource,
    TimingAndTokenTelemetry,
)
from switchboard.executors.ollama_transport import (
    OllamaHttpTransport,
    OllamaTransportConfig,
    extract_generate_telemetry,
    ps_result_to_residency_observation,
)
from switchboard.resource_guard import ResourceGuard


class OllamaExecutor:
    """Synchronous Ollama InferenceExecutor with digest verification and residency control.

    Enforces hardware-validated context bounds, approved ``keep_alive`` settings,
    ``/api/tags`` digest verification, pre/post ``/api/ps`` residency observation,
    and regime-specific residency management (``P1-A`` single-slot eviction vs
    ``P1-B`` simultaneous residency) without touching unrelated models or global
    Ollama server settings.
    """

    def __init__(
        self,
        config: SwitchboardConfig | None = None,
        *,
        transport: OllamaHttpTransport | None = None,
        resource_guard: ResourceGuard | None = None,
        eviction_verify_timeout_s: float = 2.0,
        eviction_poll_interval_s: float = 0.05,
    ) -> None:
        self.config = config or build_p1a_single_residency_config()
        self._transport = (
            transport
            if transport is not None
            else OllamaHttpTransport(OllamaTransportConfig(base_url=self.config.ollama_base_url))
        )
        self._resource_guard = (
            resource_guard
            if resource_guard is not None
            else (None if self.is_simulated else ResourceGuard.create_default())
        )
        self.eviction_verify_timeout_s = max(0.0, eviction_verify_timeout_s)
        self.eviction_poll_interval_s = max(0.0, eviction_poll_interval_s)

    @property
    def is_simulated(self) -> bool:
        """Whether the injected transport produces simulated rather than measured telemetry."""
        return self._transport.telemetry_source == TelemetrySource.SIMULATED

    def __enter__(self) -> OllamaExecutor:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        """Close underlying HTTP transport resources."""
        self._transport.close()

    def observe_residency(self, model: ModelIdentity) -> ResidencyObservation:
        """Observe current ``/api/ps`` residency for ``model`` without modifying state."""
        ps_res = self._transport.get_ps()
        return ps_result_to_residency_observation(
            model.tag,
            ps_res,
            observed_at_utc=datetime.now(UTC),
        )

    def execute(self, request: InferenceRequest) -> InferenceResult:
        """Validate, verify digest & residency, execute non-streaming inference, and observe."""
        exec_t0_ns = time.perf_counter_ns()
        exec_budget_s = min(self._transport.config.total_deadline_s, request.config.timeout_s)
        exec_deadline_ns = exec_t0_ns + int(exec_budget_s * 1_000_000_000)
        tags_check_ns: int | None = None
        residency_before_ns: int | None = None
        resource_guard_ns: int | None = None
        eviction_ns: int | None = None
        eviction_verify_ns: int | None = None
        inference_http_ns: int | None = None
        residency_after_ns: int | None = None
        evicted_tags: tuple[str, ...] = ()

        def remaining_budget_s() -> float:
            rem_ns = exec_deadline_ns - time.perf_counter_ns()
            return rem_ns / 1_000_000_000

        unknown_residency = ResidencyObservation(
            target_model_tag=request.model.tag,
            status=ResidencyStatus.UNKNOWN,
        )

        def fail_result(
            *,
            error: ExecutionError,
            residency_before: ResidencyObservation = unknown_residency,
            residency_after: ResidencyObservation = unknown_residency,
            observed_digest: str | None = None,
        ) -> InferenceResult:
            total_ns = max(0, time.perf_counter_ns() - exec_t0_ns)
            return InferenceResult(
                request_id=request.request_id,
                step_id=request.step_id,
                model_tag=request.model.tag,
                expected_digest=request.model.digest,
                observed_digest=observed_digest,
                status=ExecutionStatus.FAILED,
                output_text=None,
                done_reason=None,
                is_simulated=self.is_simulated,
                residency_before=residency_before,
                residency_after=residency_after,
                telemetry=TimingAndTokenTelemetry(
                    source=TelemetrySource.UNAVAILABLE,
                    client_wall_ns=inference_http_ns,
                ),
                overhead=ExecutionOverheadNs(
                    executor_total_wall_ns=total_ns,
                    tags_check_ns=tags_check_ns,
                    residency_before_ns=residency_before_ns,
                    resource_guard_ns=resource_guard_ns,
                    eviction_ns=eviction_ns,
                    eviction_verify_ns=eviction_verify_ns,
                    inference_http_ns=inference_http_ns,
                    residency_after_ns=residency_after_ns,
                    evicted_model_tags=evicted_tags,
                ),
                error=error,
            )

        # 1. Enforce profile model identity, hardware-validated num_ctx, and approved keep_alive.
        try:
            self.config.validate_request_for_profile(request)
        except ValueError as exc:
            return fail_result(
                error=ExecutionError(
                    kind=ExecutionErrorKind.RESOURCE_GUARD_ABORT,
                    message=str(exc),
                    retryable=False,
                )
            )

        # 2. Verify approved model tag is installed with the expected pinned digest via /api/tags.
        rem_s = remaining_budget_s()
        if rem_s <= 0:
            return fail_result(
                error=ExecutionError(
                    kind=ExecutionErrorKind.TIMEOUT,
                    message=(
                        f"Cumulative executor budget ({exec_budget_s}s) exhausted before /api/tags"
                    ),
                    retryable=True,
                )
            )
        tags_res = self._transport.get_tags(deadline_s=rem_s)
        tags_check_ns = tags_res.client_wall_ns
        if not tags_res.ok or tags_res.data is None:
            return fail_result(
                error=tags_res.error
                or ExecutionError(
                    kind=ExecutionErrorKind.TRANSPORT_ERROR,
                    message="Failed to query /api/tags for digest verification",
                    retryable=True,
                )
            )

        installed_model = next(
            (m for m in tags_res.data.models if m.name == request.model.tag),
            None,
        )
        if installed_model is None:
            return fail_result(
                error=ExecutionError(
                    kind=ExecutionErrorKind.MODEL_UNAVAILABLE,
                    message=f"Approved model '{request.model.tag}' is not installed in Ollama",
                    retryable=False,
                    http_status=404,
                )
            )
        if installed_model.digest != request.model.digest:
            return fail_result(
                observed_digest=installed_model.digest,
                error=ExecutionError(
                    kind=ExecutionErrorKind.MODEL_UNAVAILABLE,
                    message=(
                        f"Installed digest mismatch for '{request.model.tag}': "
                        f"expected {request.model.digest}, found {installed_model.digest}"
                    ),
                    retryable=False,
                ),
            )

        # 3. Observe pre-inference residency; abort safely if residency cannot be verified.
        rem_s = remaining_budget_s()
        if rem_s <= 0:
            return fail_result(
                observed_digest=installed_model.digest,
                error=ExecutionError(
                    kind=ExecutionErrorKind.TIMEOUT,
                    message=(
                        f"Cumulative executor budget ({exec_budget_s}s) exhausted before /api/ps"
                    ),
                    retryable=True,
                ),
            )
        ps_before_res = self._transport.get_ps(deadline_s=rem_s)
        residency_before_ns = ps_before_res.client_wall_ns
        residency_before = ps_result_to_residency_observation(
            request.model.tag,
            ps_before_res,
            observed_at_utc=datetime.now(UTC),
        )
        if residency_before.status == ResidencyStatus.UNKNOWN:
            return fail_result(
                observed_digest=installed_model.digest,
                residency_before=residency_before,
                residency_after=unknown_residency,
                error=ps_before_res.error
                or ExecutionError(
                    kind=ExecutionErrorKind.TRANSPORT_ERROR,
                    message="Pre-inference residency is unverifiable (/api/ps unavailable)",
                    retryable=True,
                ),
            )

        other_approved_tag = (
            self.config.large_model.tag
            if request.model.tier == ModelTier.SMALL
            else self.config.small_model.tag
        )

        # 3b. ResourceGuard pre-inference check (before eviction or direct load/reuse).
        if self._resource_guard is not None:
            rg_t0 = time.perf_counter_ns()
            rg_pre = self._resource_guard.check_before_inference(
                request,
                residency_before,
                regime=self.config.residency_regime,
                other_approved_tag=other_approved_tag,
            )
            resource_guard_ns = (resource_guard_ns or 0) + max(0, time.perf_counter_ns() - rg_t0)
            if not rg_pre.allowed:
                return fail_result(
                    observed_digest=installed_model.digest,
                    residency_before=residency_before,
                    residency_after=residency_before,
                    error=ExecutionError(
                        kind=ExecutionErrorKind.RESOURCE_GUARD_ABORT,
                        message=f"[{rg_pre.reason.value}] {rg_pre.message}",
                        retryable=False,
                    ),
                )

        # 4. P1-A single-slot residency: evict ONLY the other approved Switchboard model if loaded,
        #    and verify its absence before loading target. Never unload unrelated models.
        if self.config.evict_other_models_before_load:
            other_is_resident = any(
                m.name == other_approved_tag for m in residency_before.resident_models
            )
            if other_is_resident:
                rem_s = remaining_budget_s()
                if rem_s <= 0:
                    return fail_result(
                        observed_digest=installed_model.digest,
                        residency_before=residency_before,
                        residency_after=residency_before,
                        error=ExecutionError(
                            kind=ExecutionErrorKind.TIMEOUT,
                            message=(
                                f"Cumulative executor budget ({exec_budget_s}s) exhausted "
                                "before eviction"
                            ),
                            retryable=True,
                        ),
                    )
                unload_res = self._transport.post_unload(other_approved_tag, deadline_s=rem_s)
                eviction_ns = unload_res.client_wall_ns
                if not unload_res.ok:
                    return fail_result(
                        observed_digest=installed_model.digest,
                        residency_before=residency_before,
                        residency_after=residency_before,
                        error=unload_res.error
                        or ExecutionError(
                            kind=ExecutionErrorKind.RESOURCE_GUARD_ABORT,
                            message=f"Failed to evict prior approved model '{other_approved_tag}'",
                            retryable=True,
                        ),
                    )

                verify_start_ns = time.perf_counter_ns()
                verify_deadline_ns = verify_start_ns + int(
                    min(self.eviction_verify_timeout_s, max(0.0, remaining_budget_s()))
                    * 1_000_000_000
                )
                verified_obs = unknown_residency
                while True:
                    rem_s = remaining_budget_s()
                    if rem_s <= 0:
                        eviction_verify_ns = max(0, time.perf_counter_ns() - verify_start_ns)
                        return fail_result(
                            observed_digest=installed_model.digest,
                            residency_before=residency_before,
                            residency_after=unknown_residency,
                            error=ExecutionError(
                                kind=ExecutionErrorKind.TIMEOUT,
                                message=(
                                    f"Cumulative executor budget ({exec_budget_s}s) exhausted "
                                    "during eviction verification"
                                ),
                                retryable=True,
                            ),
                        )
                    ps_verify_res = self._transport.get_ps(deadline_s=rem_s)
                    verified_obs = ps_result_to_residency_observation(
                        request.model.tag,
                        ps_verify_res,
                        observed_at_utc=datetime.now(UTC),
                    )
                    if verified_obs.status == ResidencyStatus.UNKNOWN:
                        eviction_verify_ns = max(0, time.perf_counter_ns() - verify_start_ns)
                        return fail_result(
                            observed_digest=installed_model.digest,
                            residency_before=residency_before,
                            residency_after=unknown_residency,
                            error=ps_verify_res.error
                            or ExecutionError(
                                kind=ExecutionErrorKind.RESOURCE_GUARD_ABORT,
                                message=(
                                    f"Unable to verify eviction of '{other_approved_tag}' "
                                    "(/api/ps unavailable)"
                                ),
                                retryable=True,
                            ),
                        )
                    still_resident = any(
                        m.name == other_approved_tag for m in verified_obs.resident_models
                    )
                    if not still_resident:
                        break
                    if time.perf_counter_ns() >= verify_deadline_ns:
                        eviction_verify_ns = max(0, time.perf_counter_ns() - verify_start_ns)
                        return fail_result(
                            observed_digest=installed_model.digest,
                            residency_before=residency_before,
                            residency_after=verified_obs,
                            error=ExecutionError(
                                kind=ExecutionErrorKind.RESOURCE_GUARD_ABORT,
                                message=(
                                    f"Eviction failed: approved model '{other_approved_tag}' "
                                    "remained resident after keep_alive=0"
                                ),
                                retryable=True,
                            ),
                        )
                    if self.eviction_poll_interval_s > 0:
                        time.sleep(self.eviction_poll_interval_s)

                eviction_verify_ns = max(0, time.perf_counter_ns() - verify_start_ns)
                residency_before = verified_obs
                evicted_tags = (other_approved_tag,)

                # 4b. ResourceGuard post-eviction check after prior model VRAM has been freed.
                if self._resource_guard is not None:
                    rg_t1 = time.perf_counter_ns()
                    rg_post = self._resource_guard.check_post_eviction(
                        request,
                        residency_before,
                        evicted_model_tag=other_approved_tag,
                    )
                    resource_guard_ns = (resource_guard_ns or 0) + max(
                        0, time.perf_counter_ns() - rg_t1
                    )
                    if not rg_post.allowed:
                        return fail_result(
                            observed_digest=installed_model.digest,
                            residency_before=residency_before,
                            residency_after=residency_before,
                            error=ExecutionError(
                                kind=ExecutionErrorKind.RESOURCE_GUARD_ABORT,
                                message=f"[{rg_post.reason.value}] {rg_post.message}",
                                retryable=False,
                            ),
                        )

        # 5. Execute bounded non-streaming inference (no hidden retries or escalation).
        rem_s = remaining_budget_s()
        if rem_s <= 0:
            return fail_result(
                observed_digest=installed_model.digest,
                residency_before=residency_before,
                residency_after=residency_before,
                error=ExecutionError(
                    kind=ExecutionErrorKind.TIMEOUT,
                    message=(
                        f"Cumulative executor budget ({exec_budget_s}s) exhausted before "
                        "POST /api/generate"
                    ),
                    retryable=True,
                ),
            )
        gen_res = self._transport.post_generate(request, deadline_s=rem_s)
        inference_http_ns = gen_res.client_wall_ns

        # 6. Observe post-inference residency (non-raising; UNKNOWN if /api/ps fails post-call).
        ps_after_res = self._transport.get_ps(
            deadline_s=min(5.0, self._transport.config.total_deadline_s)
        )
        residency_after_ns = ps_after_res.client_wall_ns
        residency_after = ps_result_to_residency_observation(
            request.model.tag,
            ps_after_res,
            observed_at_utc=datetime.now(UTC),
        )

        if not gen_res.ok or gen_res.data is None:
            return fail_result(
                observed_digest=installed_model.digest,
                residency_before=residency_before,
                residency_after=residency_after,
                error=gen_res.error
                or ExecutionError(
                    kind=ExecutionErrorKind.TRANSPORT_ERROR,
                    message="Inference failed without structured transport error",
                    retryable=True,
                ),
            )

        for resident in residency_after.resident_models:
            if (
                resident.name == request.model.tag
                and resident.digest is not None
                and resident.digest != request.model.digest
            ):
                return fail_result(
                    observed_digest=resident.digest,
                    residency_before=residency_before,
                    residency_after=unknown_residency,
                    error=ExecutionError(
                        kind=ExecutionErrorKind.MODEL_UNAVAILABLE,
                        message=(
                            f"Post-inference resident digest mismatch for '{request.model.tag}': "
                            f"expected {request.model.digest}, found {resident.digest}"
                        ),
                        retryable=False,
                    ),
                )

        telemetry = extract_generate_telemetry(
            gen_res.data,
            client_wall_ns=gen_res.client_wall_ns,
            source=self._transport.telemetry_source,
        )
        total_ns = max(0, time.perf_counter_ns() - exec_t0_ns)
        return InferenceResult(
            request_id=request.request_id,
            step_id=request.step_id,
            model_tag=request.model.tag,
            expected_digest=request.model.digest,
            observed_digest=installed_model.digest,
            status=ExecutionStatus.SUCCEEDED,
            output_text=gen_res.data.response,
            done_reason=gen_res.data.done_reason,
            is_simulated=self.is_simulated,
            residency_before=residency_before,
            residency_after=residency_after,
            telemetry=telemetry,
            overhead=ExecutionOverheadNs(
                executor_total_wall_ns=total_ns,
                tags_check_ns=tags_check_ns,
                residency_before_ns=residency_before_ns,
                resource_guard_ns=resource_guard_ns,
                eviction_ns=eviction_ns,
                eviction_verify_ns=eviction_verify_ns,
                inference_http_ns=inference_http_ns,
                residency_after_ns=residency_after_ns,
                evicted_model_tags=evicted_tags,
            ),
            error=None,
        )
