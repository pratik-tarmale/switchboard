"""Pinned configuration and Stage 0.1 verified model identities for Switchboard v3."""

from __future__ import annotations

from pydantic import Field, StrictBool, StrictInt, model_validator

from switchboard.contracts import (
    InferenceConfig,
    InferenceRequest,
    ModelIdentity,
    ModelTier,
    ResidencyRegime,
    StrictContractModel,
)

# Verified Stage 0.1 model identities (see docs/HARDWARE.md & docs/LEDGER.md).
VERIFIED_SMALL_MODEL = ModelIdentity(
    tier=ModelTier.SMALL,
    tag="qwen2.5:1.5b-instruct-q4_K_M",
    digest="65ec06548149b04c096a120e4a6da9d4017ea809c91734ea5631e89f96ddc57b",
    quantization="Q4_K_M",
    parameter_size="1.5B",
    max_context_length=32768,
    disk_size_bytes=986_061_892,
)

VERIFIED_LARGE_MODEL = ModelIdentity(
    tier=ModelTier.LARGE,
    tag="qwen2.5:7b-instruct-q4_K_M",
    digest="845dbda0ea48ed749caafd9e6037047aa19acfcfd82e704d7ca97d631a0b697e",
    quantization="Q4_K_M",
    parameter_size="7.6B",
    max_context_length=32768,
    disk_size_bytes=4_683_087_332,
)

# Stage 0.1 hardware-validated GPU context window on RTX 4060 Laptop GPU (8188 MiB VRAM).
HARDWARE_VALIDATED_MAX_CTX = 2048


class SwitchboardConfig(StrictContractModel):
    """Top-level immutable runtime configuration for Switchboard v3."""

    small_model: ModelIdentity = Field(default=VERIFIED_SMALL_MODEL)
    large_model: ModelIdentity = Field(default=VERIFIED_LARGE_MODEL)
    residency_regime: ResidencyRegime = Field(default=ResidencyRegime.SINGLE_MODEL)
    max_resident_models: StrictInt = Field(default=1, ge=1, le=4)
    evict_other_models_before_load: StrictBool = Field(default=True)
    hardware_validated_max_ctx: StrictInt = Field(
        default=HARDWARE_VALIDATED_MAX_CTX, ge=256, le=32768
    )
    approved_keep_alives: tuple[str | StrictInt, ...] = Field(default=("5m",), min_length=1)
    default_inference: InferenceConfig = Field(default_factory=InferenceConfig)
    ollama_base_url: str = Field(default="http://127.0.0.1:11434", min_length=1)

    @model_validator(mode="after")
    def _validate_configuration(self) -> SwitchboardConfig:
        if self.small_model.tier != ModelTier.SMALL:
            raise ValueError("small_model.tier must be ModelTier.SMALL")
        if self.large_model.tier != ModelTier.LARGE:
            raise ValueError("large_model.tier must be ModelTier.LARGE")
        if self.small_model.tag == self.large_model.tag:
            raise ValueError("small_model and large_model must use distinct tags")
        if self.small_model.digest == self.large_model.digest:
            raise ValueError("small_model and large_model must use distinct digests")

        min_model_ctx = min(
            self.small_model.max_context_length,
            self.large_model.max_context_length,
        )
        if self.hardware_validated_max_ctx > min_model_ctx:
            raise ValueError(
                f"hardware_validated_max_ctx ({self.hardware_validated_max_ctx}) exceeds "
                f"minimum model max_context_length ({min_model_ctx})"
            )
        if self.default_inference.num_ctx > self.hardware_validated_max_ctx:
            raise ValueError(
                f"default_inference.num_ctx ({self.default_inference.num_ctx}) exceeds "
                f"hardware_validated_max_ctx ({self.hardware_validated_max_ctx})"
            )
        if not self._is_approved_keep_alive(self.default_inference.keep_alive):
            raise ValueError(
                f"default_inference.keep_alive ({self.default_inference.keep_alive!r}) is not in "
                f"approved_keep_alives ({self.approved_keep_alives!r})"
            )

        if self.residency_regime == ResidencyRegime.SINGLE_MODEL:
            if self.max_resident_models != 1 or not self.evict_other_models_before_load:
                raise ValueError(
                    "P1-A (SINGLE_MODEL) requires max_resident_models == 1 and "
                    "evict_other_models_before_load == True"
                )
        elif self.max_resident_models < 2 or self.evict_other_models_before_load:
            raise ValueError(
                "P1-B (SIMULTANEOUS) requires max_resident_models >= 2 and "
                "evict_other_models_before_load == False"
            )

        return self

    def _is_approved_keep_alive(self, value: str | int) -> bool:
        return any(
            type(value) is type(allowed) and value == allowed
            for allowed in self.approved_keep_alives
        )

    def model_for_tier(self, tier: ModelTier) -> ModelIdentity:
        return self.small_model if tier == ModelTier.SMALL else self.large_model

    def validate_request_for_profile(self, request: InferenceRequest) -> None:
        """Verify request context bounds, keep_alive, and pinned identity match this profile."""
        expected = self.model_for_tier(request.model.tier)
        if request.model.tag != expected.tag or request.model.digest != expected.digest:
            raise ValueError(
                f"request model ({request.model.tag}@{request.model.digest}) does not match "
                f"configured {request.model.tier.value} model ({expected.tag}@{expected.digest})"
            )
        if request.config.num_ctx > self.hardware_validated_max_ctx:
            raise ValueError(
                f"request num_ctx ({request.config.num_ctx}) exceeds hardware-validated limit "
                f"({self.hardware_validated_max_ctx})"
            )
        if not self._is_approved_keep_alive(request.config.keep_alive):
            raise ValueError(
                f"request keep_alive ({request.config.keep_alive!r}) is not in "
                f"approved_keep_alives ({self.approved_keep_alives!r})"
            )


def build_p1a_single_residency_config() -> SwitchboardConfig:
    """Experimental configuration P1-A: single-slot GPU residency.

    Consecutive requests to the same model reuse residency via ``keep_alive="5m"``.
    When switching to a different model, the previously resident model must be
    explicitly evicted and its absence verified before loading the target model
    (enforced in live execution by the later residency controller).
    """
    return SwitchboardConfig(
        residency_regime=ResidencyRegime.SINGLE_MODEL,
        max_resident_models=1,
        evict_other_models_before_load=True,
        hardware_validated_max_ctx=HARDWARE_VALIDATED_MAX_CTX,
        default_inference=InferenceConfig(
            num_ctx=HARDWARE_VALIDATED_MAX_CTX,
            num_predict=160,
            temperature=0.0,
            seed=42,
            keep_alive="5m",
            timeout_s=120.0,
        ),
    )


def build_p1b_simultaneous_residency_config() -> SwitchboardConfig:
    """Experimental configuration P1-B: simultaneous residency on GPU (5m keep_alive)."""
    return SwitchboardConfig(
        residency_regime=ResidencyRegime.SIMULTANEOUS,
        max_resident_models=2,
        evict_other_models_before_load=False,
        hardware_validated_max_ctx=HARDWARE_VALIDATED_MAX_CTX,
        default_inference=InferenceConfig(
            num_ctx=HARDWARE_VALIDATED_MAX_CTX,
            num_predict=160,
            temperature=0.0,
            seed=42,
            keep_alive="5m",
            timeout_s=120.0,
        ),
    )
