"""Typed, deterministic W1/W2 validators separating schema, citation, and factual support."""

from __future__ import annotations

import re
from collections.abc import Callable
from decimal import Decimal
from enum import StrEnum
from typing import Any

from pydantic import Field, StrictBool, StrictInt, ValidationError, model_validator

from switchboard.contracts import StrictContractModel
from switchboard.executors.calculator import (
    CalculatorRequest,
    CalculatorResult,
    LiteralOperand,
    parse_strict_decimal,
    safe_calculate,
)
from switchboard.executors.retrieval import (
    RetrievalHit,
    RetrievalResult,
    compute_sha256_hex,
    tokenize_for_bm25,
)
from switchboard.planner.contracts import (
    StepInputPayload,
    StepKind,
    StepOutputPayload,
    WorkflowStepSpec,
)
from switchboard.runtime.state_machine import StepValidationResult
from switchboard.validators.context_packer import ContextPacker
from switchboard.validators.json_parser import StrictJsonError, parse_strict_json_object

_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_CITATION_ID_RE = re.compile(r"\b[a-z0-9][a-z0-9._-]{0,63}#[a-z0-9][a-z0-9._-]{0,63}\b")
_STANDALONE_NUMBER_RE = re.compile(
    r"(?<![A-Za-z0-9_#./:-])([+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)(?=%|\b)"
)

_STOPWORDS = frozenset(
    {
        "about",
        "after",
        "also",
        "from",
        "have",
        "into",
        "more",
        "must",
        "only",
        "such",
        "than",
        "that",
        "their",
        "there",
        "these",
        "this",
        "those",
        "through",
        "under",
        "when",
        "where",
        "which",
        "while",
        "with",
        "would",
    }
)


class ValidationOutcomeCategory(StrEnum):
    """Explicit classification of validation outcomes across W1 and W2."""

    VALID = "valid"
    SCHEMA_ERROR = "schema_error"
    CITATION_ERROR = "citation_error"
    HASH_MISMATCH = "hash_mismatch"
    FACTUAL_SUPPORT_ERROR = "factual_support_error"
    ARITHMETIC_MISMATCH = "arithmetic_mismatch"
    POLICY_DENIED = "policy_denied"
    EVIDENCE_MISSING = "evidence_missing"


class DetailedValidationReport(StrictContractModel):
    """Rich diagnostic report distinguishing schema, citation, heuristic, and exact checks."""

    step_id: str = Field(min_length=1, max_length=32)
    step_kind: StepKind
    category: ValidationOutcomeCategory
    valid: StrictBool
    schema_valid: StrictBool
    citation_valid: StrictBool | None = None
    factually_supported: StrictBool | None = None
    heuristic_lexical_overlap: StrictBool | None = None
    entailment_proven: StrictBool = False
    numerical_consistent: StrictBool | None = None
    evidence_missing: StrictBool = False
    policy_denied: StrictBool = False
    reason: str = Field(min_length=1, max_length=512)
    cited_ids: tuple[str, ...] = ()
    verified_evidence_hashes: dict[str, str] = Field(default_factory=dict)
    normalized_data: dict[str, Any] | None = None

    def to_step_validation_result(self) -> StepValidationResult:
        """Convert to runtime ``StepValidationResult`` preserving structured failure codes."""
        if self.valid:
            return StepValidationResult(
                valid=True,
                reason=self.reason,
                failure_category=None,
                evidence_missing=False,
                policy_denied=False,
                normalized_data=self.normalized_data,
            )
        prefixed_reason = (
            self.reason
            if (self.evidence_missing or self.policy_denied)
            else f"[{self.category.value}] {self.reason}"
        )[:512]
        return StepValidationResult(
            valid=False,
            reason=prefixed_reason,
            failure_category=self.category.value,
            evidence_missing=self.evidence_missing,
            policy_denied=self.policy_denied,
            normalized_data=None,
        )


def _normalize_decimal(val: Decimal) -> Decimal:
    normalized = val.normalize()
    return Decimal("0") if normalized == Decimal("-0") else normalized


def extract_normalized_decimals(text: str) -> set[Decimal]:
    """Extract normalized standalone decimal numbers while ignoring IDs/URIs/hashes."""
    cleaned = _CITATION_ID_RE.sub(" ", text)
    values: set[Decimal] = set()
    for match in _STANDALONE_NUMBER_RE.findall(cleaned):
        values.add(_normalize_decimal(Decimal(match.replace(",", ""))))
    return values


def _content_tokens(text: str) -> set[str]:
    cleaned = _CITATION_ID_RE.sub(" ", text)
    return {
        tok
        for tok in tokenize_for_bm25(cleaned)
        if len(tok) >= 4 and tok not in _STOPWORDS and not tok.isdigit()
    }


def _validate_evidence_hashes_map(value: dict[str, str] | None) -> dict[str, str] | None:
    if value is None:
        return None
    if len(value) > 16:
        raise ValueError("evidence_hashes exceeds maximum entry count (16)")
    normalized: dict[str, str] = {}
    for cid, digest in value.items():
        if not cid or len(cid) > 130:
            raise ValueError(f"invalid citation key in evidence_hashes: {cid!r}")
        low = digest.lower()
        if not _HEX64_RE.match(low):
            raise ValueError(f"invalid SHA-256 hash in evidence_hashes for '{cid}'")
        normalized[cid] = low
    return normalized


class W1ThresholdExtractionOutput(StrictContractModel):
    """Typed output contract for W1 ``extract_thresholds`` LLM step."""

    abstain: StrictBool = False
    policy_denied: StrictBool = False
    reason: str | None = Field(default=None, max_length=512)
    citations: tuple[str, ...] = Field(default=(), max_length=8)
    extracted_parameters: dict[str, str | StrictInt] = Field(default_factory=dict, max_length=16)
    evidence_hashes: dict[str, str] | None = None
    calculator_request: CalculatorRequest | None = None

    @model_validator(mode="after")
    def _validate_fields(self) -> W1ThresholdExtractionOutput:
        _validate_evidence_hashes_map(self.evidence_hashes)
        if self.policy_denied or self.abstain:
            if not self.reason or not self.reason.strip():
                raise ValueError("reason is required when abstain=True or policy_denied=True")
            return self
        if not self.citations:
            raise ValueError("citations must be non-empty when producing extracted thresholds")
        if not self.extracted_parameters:
            raise ValueError("extracted_parameters cannot be empty")
        for key, raw_val in self.extracted_parameters.items():
            if not key.strip() or len(key) > 64:
                raise ValueError(f"invalid extracted_parameters key: {key!r}")
            parse_strict_decimal(raw_val)
        return self


class W1DraftLetterOutput(StrictContractModel):
    """Typed output contract for W1 ``draft_letter`` LLM step."""

    abstain: StrictBool = False
    policy_denied: StrictBool = False
    reason: str | None = Field(default=None, max_length=512)
    citations: tuple[str, ...] = Field(default=(), max_length=8)
    final_amount: str | StrictInt | None = None
    letter_text: str = Field(default="", max_length=2000)
    evidence_hashes: dict[str, str] | None = None

    @model_validator(mode="after")
    def _validate_fields(self) -> W1DraftLetterOutput:
        _validate_evidence_hashes_map(self.evidence_hashes)
        if self.policy_denied or self.abstain:
            if not self.reason or not self.reason.strip():
                raise ValueError("reason is required when abstain=True or policy_denied=True")
            return self
        if not self.citations:
            raise ValueError("citations must be non-empty for drafted letter")
        if self.final_amount is None:
            raise ValueError("final_amount is required for drafted letter")
        parse_strict_decimal(self.final_amount)
        if not self.letter_text.strip():
            raise ValueError("letter_text cannot be empty")
        return self


class W2QAAnswerOutput(StrictContractModel):
    """Typed output contract for W2 ``answer_with_citations`` LLM step."""

    abstain: StrictBool = False
    policy_denied: StrictBool = False
    reason: str | None = Field(default=None, max_length=512)
    answer: str = Field(default="", max_length=1500)
    citations: tuple[str, ...] = Field(default=(), max_length=8)
    claimed_numbers: tuple[str | StrictInt, ...] = Field(default=(), max_length=16)
    evidence_hashes: dict[str, str] | None = None

    @model_validator(mode="after")
    def _validate_fields(self) -> W2QAAnswerOutput:
        _validate_evidence_hashes_map(self.evidence_hashes)
        if self.policy_denied or self.abstain:
            if not self.reason or not self.reason.strip():
                raise ValueError("reason is required when abstain=True or policy_denied=True")
            return self
        if not self.citations:
            raise ValueError("citations must be non-empty for grounded Q&A")
        if not self.answer.strip():
            raise ValueError("answer cannot be empty")
        for num in self.claimed_numbers:
            parse_strict_decimal(num)
        return self


class W2StructuredSummaryOutput(StrictContractModel):
    """Typed output contract for W2 ``structured_summary`` LLM step."""

    abstain: StrictBool = False
    policy_denied: StrictBool = False
    reason: str | None = Field(default=None, max_length=512)
    summary: str = Field(default="", max_length=1500)
    key_points: tuple[str, ...] = Field(default=(), max_length=8)
    citations: tuple[str, ...] = Field(default=(), max_length=8)
    evidence_hashes: dict[str, str] | None = None

    @model_validator(mode="after")
    def _validate_fields(self) -> W2StructuredSummaryOutput:
        _validate_evidence_hashes_map(self.evidence_hashes)
        if self.policy_denied or self.abstain:
            if not self.reason or not self.reason.strip():
                raise ValueError("reason is required when abstain=True or policy_denied=True")
            return self
        if not self.citations:
            raise ValueError("citations must be non-empty for structured summary")
        if not self.summary.strip():
            raise ValueError("summary cannot be empty")
        if not self.key_points or any(not kp.strip() for kp in self.key_points):
            raise ValueError("key_points must contain non-empty strings")
        return self


class _VerifiedEvidenceBundle:
    """Verified retrieval hits and hashes resolved from upstream outputs."""

    def __init__(
        self,
        *,
        corpus_hash: str | None,
        hits_by_citation: dict[str, RetrievalHit],
        evidence_hashes: dict[str, str],
    ) -> None:
        self.corpus_hash = corpus_hash
        self.hits_by_citation = hits_by_citation
        self.evidence_hashes = evidence_hashes


def _resolve_evidence_bundle(
    step_input: StepInputPayload,
) -> tuple[_VerifiedEvidenceBundle | None, str | None]:
    hits_by_citation: dict[str, RetrievalHit] = {}
    evidence_hashes: dict[str, str] = {}
    corpus_hash: str | None = None

    for payload in step_input.upstream_outputs.values():
        if not isinstance(payload, dict):
            continue
        if payload.get("step_kind") != StepKind.RETRIEVAL.value:
            continue
        raw_data = payload.get("data")
        if not isinstance(raw_data, dict):
            return None, "Upstream retrieval data must be a dictionary."
        try:
            retrieval = RetrievalResult.model_validate(raw_data)
        except ValidationError as exc:
            return None, f"Upstream retrieval payload failed verification: {exc}"
        corpus_hash = retrieval.corpus_hash
        for hit in retrieval.hits:
            expected_hash = compute_sha256_hex(hit.text)
            if hit.provenance.passage_hash != expected_hash:
                return None, (f"Evidence passage hash mismatch for '{hit.provenance.citation_id}'.")
            cid = hit.provenance.citation_id
            hits_by_citation[cid] = hit
            evidence_hashes[cid] = hit.provenance.passage_hash

    if hits_by_citation:
        return (
            _VerifiedEvidenceBundle(
                corpus_hash=corpus_hash,
                hits_by_citation=hits_by_citation,
                evidence_hashes=evidence_hashes,
            ),
            None,
        )

    # Downstream validate steps may receive propagated evidence maps from upstream LLM steps.
    propagated_hashes: dict[str, str] = {}
    propagated_hits: dict[str, RetrievalHit] = {}
    for payload in step_input.upstream_outputs.values():
        if not isinstance(payload, dict):
            continue
        data = payload.get("data")
        if not isinstance(data, dict):
            continue
        hashes = data.get("verified_evidence_hashes")
        if isinstance(hashes, dict):
            for cid, h in hashes.items():
                if not isinstance(cid, str) or not isinstance(h, str):
                    return None, "Invalid propagated evidence_hashes entry."
                if cid in propagated_hashes and propagated_hashes[cid] != h:
                    return None, f"Conflicting propagated hash for citation '{cid}'."
                propagated_hashes[cid] = h
        hits_snapshot = data.get("cited_hits")
        if isinstance(hits_snapshot, dict):
            for cid, raw_hit in hits_snapshot.items():
                try:
                    hit = RetrievalHit.model_validate(raw_hit)
                except ValidationError as exc:
                    return None, f"Invalid propagated hit '{cid}': {exc}"
                if compute_sha256_hex(hit.text) != hit.provenance.passage_hash:
                    return None, f"Propagated hit hash mismatch for '{cid}'."
                propagated_hits[cid] = hit

    if propagated_hashes or propagated_hits:
        return (
            _VerifiedEvidenceBundle(
                corpus_hash=None,
                hits_by_citation=propagated_hits,
                evidence_hashes=propagated_hashes,
            ),
            None,
        )
    return None, "No verified retrieval evidence bundle found in upstream step outputs."


_ROLE_ALIASES: dict[str, frozenset[str]] = {
    "base": frozenset({"base", "processing", "assessment"}),
    "processing": frozenset({"base", "processing", "assessment"}),
    "cap": frozenset({"cap", "capped", "maximum", "max", "exceed"}),
    "capped": frozenset({"cap", "capped", "maximum", "max", "exceed"}),
    "lab": frozenset(
        {"lab", "labs", "laboratory", "laboratories", "module", "session", "sessions"}
    ),
    "labs": frozenset(
        {"lab", "labs", "laboratory", "laboratories", "module", "session", "sessions"}
    ),
    "laboratory": frozenset(
        {"lab", "labs", "laboratory", "laboratories", "module", "session", "sessions"}
    ),
    "missed": frozenset({"missed", "absence", "absent", "supervised"}),
    "refund": frozenset({"refund", "refunds", "withdrawal"}),
    "percent": frozenset({"percent", "percentage", "rate"}),
    "percentage": frozenset({"percent", "percentage", "rate"}),
    "rate": frozenset({"percent", "percentage", "rate"}),
    "deduction": frozenset({"deduction", "deducting", "deduct", "administrative"}),
    "deduct": frozenset({"deduction", "deducting", "deduct", "administrative"}),
    "administrative": frozenset({"administrative", "registration", "deduction"}),
    "attendance": frozenset({"attendance", "lecture", "minimum", "threshold"}),
    "threshold": frozenset({"threshold", "minimum", "condonation", "percent"}),
    "week": frozenset({"week", "weeks"}),
    "weeks": frozenset({"week", "weeks"}),
    "penalty": frozenset({"penalty", "surcharge", "late"}),
    "fee": frozenset({"fee", "fees", "charge", "surcharge"}),
}


def _check_parameter_role_grounding(
    *,
    param_name: str,
    param_dec: Decimal,
    texts: tuple[str, ...],
) -> bool:
    """Verify named numeric parameters appear near matching role terms in text clauses."""
    key_tokens = tokenize_for_bm25(param_name)
    role_groups = [_ROLE_ALIASES[tok] for tok in key_tokens if tok in _ROLE_ALIASES]
    if not role_groups:
        return True

    all_corpus_tokens: set[str] = set()
    for txt in texts:
        all_corpus_tokens.update(tokenize_for_bm25(txt))

    # Only enforce local-window grounding for role groups actually represented in source text.
    active_groups = [grp for grp in role_groups if grp & all_corpus_tokens]
    if not active_groups:
        return True

    expected_role_words: set[str] = set()
    for grp in active_groups:
        expected_role_words.update(grp)

    for txt in texts:
        cleaned = _CITATION_ID_RE.sub(" ", txt)
        matches = list(_STANDALONE_NUMBER_RE.finditer(cleaned))
        for match in matches:
            cand_dec = _normalize_decimal(Decimal(match.group(1).replace(",", "")))
            if cand_dec != param_dec:
                continue
            before_tokens = tokenize_for_bm25(cleaned[: match.start()])[-6:]
            after_tokens = tokenize_for_bm25(cleaned[match.end() :])[:6]
            window = set(before_tokens) | set(after_tokens)
            if window & expected_role_words:
                return True
    return False


def _verify_citations_and_hashes(
    *,
    citations: tuple[str, ...],
    claimed_hashes: dict[str, str] | None,
    bundle: _VerifiedEvidenceBundle,
    allowed_citation_ids: set[str] | None = None,
) -> tuple[ValidationOutcomeCategory | None, str | None, dict[str, str], tuple[RetrievalHit, ...]]:
    cited_hits: list[RetrievalHit] = []
    verified_hashes: dict[str, str] = {}

    for cid in citations:
        if cid not in bundle.hits_by_citation:
            return (
                ValidationOutcomeCategory.CITATION_ERROR,
                f"Citation ID '{cid}' does not exist in retrieved evidence bundle.",
                {},
                (),
            )
        if allowed_citation_ids is not None and cid not in allowed_citation_ids:
            return (
                ValidationOutcomeCategory.CITATION_ERROR,
                f"Citation ID '{cid}' was not included in the bounded packed context.",
                {},
                (),
            )
        hit = bundle.hits_by_citation[cid]
        if compute_sha256_hex(hit.text) != hit.provenance.passage_hash:
            return (
                ValidationOutcomeCategory.HASH_MISMATCH,
                f"Passage hash mismatch on retrieved hit '{cid}'.",
                {},
                (),
            )
        cited_hits.append(hit)
        verified_hashes[cid] = hit.provenance.passage_hash

    if claimed_hashes is not None:
        if set(claimed_hashes) != set(citations):
            return (
                ValidationOutcomeCategory.HASH_MISMATCH,
                "evidence_hashes keys do not match cited citation IDs.",
                {},
                (),
            )
        for cid, digest in claimed_hashes.items():
            if verified_hashes[cid] != digest:
                return (
                    ValidationOutcomeCategory.HASH_MISMATCH,
                    f"Claimed passage hash for '{cid}' disagrees with retrieved evidence.",
                    {},
                    (),
                )

    return None, None, verified_hashes, tuple(cited_hits)


TrustedCalcDeriver = Callable[
    [StepInputPayload, dict[str, str], tuple[RetrievalHit, ...]],
    tuple[str, CalculatorRequest],
]


def _requests_equivalent(a: CalculatorRequest, b: CalculatorRequest) -> bool:
    """Return True if two CalculatorRequests use identical operations, operands, and rounding."""
    if len(a.steps) != len(b.steps):
        return False
    a_idx_map = {step.step_id: idx for idx, step in enumerate(a.steps)}
    b_idx_map = {step.step_id: idx for idx, step in enumerate(b.steps)}
    for sa, sb in zip(a.steps, b.steps, strict=True):
        if (
            sa.operation != sb.operation
            or sa.decimal_places != sb.decimal_places
            or sa.rounding != sb.rounding
            or len(sa.operands) != len(sb.operands)
        ):
            return False
        for oa, ob in zip(sa.operands, sb.operands, strict=True):
            if isinstance(oa, LiteralOperand) and isinstance(ob, LiteralOperand):
                if _normalize_decimal(oa.value) != _normalize_decimal(ob.value):
                    return False
            elif not isinstance(oa, LiteralOperand) and not isinstance(ob, LiteralOperand):
                if a_idx_map.get(oa.ref_step_id) != b_idx_map.get(ob.ref_step_id):
                    return False
            else:
                return False
    return True


class SwitchboardStepValidator:
    """Strict deterministic validator for W1 and W2 integrating into ``StepValidator``."""

    def __init__(
        self,
        *,
        context_packer: ContextPacker | None = None,
        trusted_calc_deriver: TrustedCalcDeriver | None = None,
        step_system_prompt_provider: Callable[[StepKind], str | None] | None = None,
    ) -> None:
        self._context_packer = context_packer or ContextPacker()
        self._trusted_calc_deriver = trusted_calc_deriver
        self._step_system_prompt_provider = step_system_prompt_provider

    def _packed_citation_scope(
        self,
        step: WorkflowStepSpec,
        step_input: StepInputPayload,
    ) -> set[str] | None:
        has_retrieval = any(
            isinstance(payload, dict) and payload.get("step_kind") == StepKind.RETRIEVAL.value
            for payload in step_input.upstream_outputs.values()
        )
        if not has_retrieval:
            return None
        sys_prompt = (
            self._step_system_prompt_provider(step.kind)
            if self._step_system_prompt_provider is not None
            else None
        )
        packed = self._context_packer.pack(step, step_input, system_prompt=sys_prompt)
        return set(packed.included_citation_ids)

    def validate(
        self,
        step: WorkflowStepSpec,
        step_input: StepInputPayload,
        output: StepOutputPayload,
    ) -> StepValidationResult:
        """Validate ``output`` and return ``StepValidationResult`` for the runtime."""
        return self.validate_detailed(step, step_input, output).to_step_validation_result()

    def validate_detailed(
        self,
        step: WorkflowStepSpec,
        step_input: StepInputPayload,
        output: StepOutputPayload,
    ) -> DetailedValidationReport:
        """Validate ``output`` while separating schema, citation, and factual support."""
        if output.step_id != step.step_id or output.step_kind != step.kind:
            return DetailedValidationReport(
                step_id=step.step_id,
                step_kind=step.kind,
                category=ValidationOutcomeCategory.SCHEMA_ERROR,
                valid=False,
                schema_valid=False,
                reason=(
                    f"Output metadata mismatch: expected {step.step_id}/{step.kind.value}, "
                    f"got {output.step_id}/{output.step_kind.value}."
                ),
            )

        if step.kind == StepKind.RETRIEVAL:
            return self._validate_retrieval(step, output)
        if step.kind == StepKind.LLM_EXTRACT:
            return self._validate_w1_extract(step, step_input, output)
        if step.kind == StepKind.CALCULATOR:
            return self._validate_w1_calculator(step, step_input, output)
        if step.kind == StepKind.LLM_DRAFT:
            return self._validate_w1_draft(step, step_input, output)
        if step.kind == StepKind.LLM_QA:
            return self._validate_w2_qa(step, step_input, output)
        if step.kind == StepKind.LLM_SUMMARY:
            return self._validate_w2_summary(step, step_input, output)
        if step.kind == StepKind.VALIDATE:
            return self._validate_final_step(step, step_input, output)

        return DetailedValidationReport(
            step_id=step.step_id,
            step_kind=step.kind,
            category=ValidationOutcomeCategory.SCHEMA_ERROR,
            valid=False,
            schema_valid=False,
            reason=f"Unsupported step kind: {step.kind.value}",
        )

    def _validate_retrieval(
        self,
        step: WorkflowStepSpec,
        output: StepOutputPayload,
    ) -> DetailedValidationReport:
        try:
            result = RetrievalResult.model_validate(output.data)
        except ValidationError as exc:
            return DetailedValidationReport(
                step_id=step.step_id,
                step_kind=step.kind,
                category=ValidationOutcomeCategory.SCHEMA_ERROR,
                valid=False,
                schema_valid=False,
                reason=f"Retrieval payload failed schema validation: {exc}",
            )

        if result.evidence_missing:
            return DetailedValidationReport(
                step_id=step.step_id,
                step_kind=step.kind,
                category=ValidationOutcomeCategory.EVIDENCE_MISSING,
                valid=False,
                schema_valid=True,
                citation_valid=True,
                factually_supported=False,
                evidence_missing=True,
                reason=result.reason,
            )

        hashes = {h.provenance.citation_id: h.provenance.passage_hash for h in result.hits}
        return DetailedValidationReport(
            step_id=step.step_id,
            step_kind=step.kind,
            category=ValidationOutcomeCategory.VALID,
            valid=True,
            schema_valid=True,
            citation_valid=True,
            factually_supported=True,
            numerical_consistent=True,
            reason=f"Retrieval verified ({len(result.hits)} hash-checked hit(s)).",
            cited_ids=tuple(hashes),
            verified_evidence_hashes=hashes,
            normalized_data=result.model_dump(mode="json"),
        )

    def _parse_llm_payload(
        self,
        step: WorkflowStepSpec,
        output: StepOutputPayload,
        model_cls: type[StrictContractModel],
    ) -> tuple[Any | None, DetailedValidationReport | None]:
        raw = output.raw_text if output.raw_text is not None else output.data.get("text")
        if not isinstance(raw, str):
            return None, DetailedValidationReport(
                step_id=step.step_id,
                step_kind=step.kind,
                category=ValidationOutcomeCategory.SCHEMA_ERROR,
                valid=False,
                schema_valid=False,
                reason="LLM step produced no JSON text output.",
            )
        try:
            parsed_obj = parse_strict_json_object(raw)
        except StrictJsonError as exc:
            return None, DetailedValidationReport(
                step_id=step.step_id,
                step_kind=step.kind,
                category=ValidationOutcomeCategory.SCHEMA_ERROR,
                valid=False,
                schema_valid=False,
                reason=f"Strict JSON parse failure ({exc.code}): {exc.message}",
            )

        try:
            validated = model_cls.model_validate(parsed_obj)
        except ValidationError as exc:
            return None, DetailedValidationReport(
                step_id=step.step_id,
                step_kind=step.kind,
                category=ValidationOutcomeCategory.SCHEMA_ERROR,
                valid=False,
                schema_valid=False,
                reason=f"Schema validation failed for {model_cls.__name__}: {exc}",
            )
        return validated, None

    def _validate_w1_extract(
        self,
        step: WorkflowStepSpec,
        step_input: StepInputPayload,
        output: StepOutputPayload,
    ) -> DetailedValidationReport:
        parsed_any, err_report = self._parse_llm_payload(step, output, W1ThresholdExtractionOutput)
        if err_report is not None:
            return err_report
        assert isinstance(parsed_any, W1ThresholdExtractionOutput)

        if parsed_any.policy_denied:
            return DetailedValidationReport(
                step_id=step.step_id,
                step_kind=step.kind,
                category=ValidationOutcomeCategory.POLICY_DENIED,
                valid=False,
                schema_valid=True,
                policy_denied=True,
                reason=parsed_any.reason or "Policy denial reported during extraction.",
            )
        if parsed_any.abstain:
            return DetailedValidationReport(
                step_id=step.step_id,
                step_kind=step.kind,
                category=ValidationOutcomeCategory.EVIDENCE_MISSING,
                valid=False,
                schema_valid=True,
                evidence_missing=True,
                reason=parsed_any.reason or "Abstained due to missing evidence.",
            )

        bundle, bundle_err = _resolve_evidence_bundle(step_input)
        if bundle is None:
            return DetailedValidationReport(
                step_id=step.step_id,
                step_kind=step.kind,
                category=ValidationOutcomeCategory.HASH_MISMATCH,
                valid=False,
                schema_valid=True,
                citation_valid=False,
                factually_supported=False,
                reason=bundle_err or "Missing upstream evidence bundle.",
            )

        cat, cit_err, verified_hashes, cited_hits = _verify_citations_and_hashes(
            citations=parsed_any.citations,
            claimed_hashes=parsed_any.evidence_hashes,
            bundle=bundle,
            allowed_citation_ids=self._packed_citation_scope(step, step_input),
        )
        if cat is not None:
            return DetailedValidationReport(
                step_id=step.step_id,
                step_kind=step.kind,
                category=cat,
                valid=False,
                schema_valid=True,
                citation_valid=cat != ValidationOutcomeCategory.CITATION_ERROR,
                factually_supported=False,
                reason=cit_err or "Citation or evidence hash check failed.",
            )

        cited_numbers: set[Decimal] = set()
        for hit in cited_hits:
            cited_numbers.update(extract_normalized_decimals(hit.text))
        query_numbers = extract_normalized_decimals(step_input.query)
        supported_numbers = cited_numbers | query_numbers
        role_texts = tuple(hit.text for hit in cited_hits) + (step_input.query,)

        normalized_params: dict[str, str] = {}
        extracted_param_decimals: set[Decimal] = set()
        for param_name, param_raw in parsed_any.extracted_parameters.items():
            param_dec = _normalize_decimal(parse_strict_decimal(param_raw))
            if param_dec not in supported_numbers:
                return DetailedValidationReport(
                    step_id=step.step_id,
                    step_kind=step.kind,
                    category=ValidationOutcomeCategory.FACTUAL_SUPPORT_ERROR,
                    valid=False,
                    schema_valid=True,
                    citation_valid=True,
                    factually_supported=False,
                    numerical_consistent=False,
                    reason=(
                        f"Extracted parameter '{param_name}={param_raw}' is not supported by "
                        "any cited evidence passage or query input."
                    ),
                    cited_ids=parsed_any.citations,
                )
            if not _check_parameter_role_grounding(
                param_name=param_name,
                param_dec=param_dec,
                texts=role_texts,
            ):
                return DetailedValidationReport(
                    step_id=step.step_id,
                    step_kind=step.kind,
                    category=ValidationOutcomeCategory.FACTUAL_SUPPORT_ERROR,
                    valid=False,
                    schema_valid=True,
                    citation_valid=True,
                    factually_supported=False,
                    numerical_consistent=False,
                    reason=(
                        f"Extracted parameter '{param_name}={param_raw}' violates clause-level "
                        "numerical role consistency."
                    ),
                    cited_ids=parsed_any.citations,
                )
            normalized_params[param_name] = str(param_raw)
            extracted_param_decimals.add(param_dec)

        trusted_rule_id: str | None = None
        calc_req = parsed_any.calculator_request
        if self._trusted_calc_deriver is not None:
            try:
                trusted_rule_id, derived_req = self._trusted_calc_deriver(
                    step_input,
                    normalized_params,
                    cited_hits,
                )
            except ValueError as exc:
                return DetailedValidationReport(
                    step_id=step.step_id,
                    step_kind=step.kind,
                    category=ValidationOutcomeCategory.ARITHMETIC_MISMATCH,
                    valid=False,
                    schema_valid=True,
                    citation_valid=True,
                    factually_supported=False,
                    numerical_consistent=False,
                    reason=f"Trusted W1 rule derivation failed: {exc}",
                    cited_ids=parsed_any.citations,
                )
            if calc_req is not None and not _requests_equivalent(calc_req, derived_req):
                return DetailedValidationReport(
                    step_id=step.step_id,
                    step_kind=step.kind,
                    category=ValidationOutcomeCategory.ARITHMETIC_MISMATCH,
                    valid=False,
                    schema_valid=True,
                    citation_valid=True,
                    factually_supported=False,
                    numerical_consistent=False,
                    reason=(
                        "Model-supplied calculator operations violate trusted workflow rule "
                        f"'{trusted_rule_id}'."
                    ),
                    cited_ids=parsed_any.citations,
                )
            calc_req = derived_req
        else:
            if calc_req is None:
                return DetailedValidationReport(
                    step_id=step.step_id,
                    step_kind=step.kind,
                    category=ValidationOutcomeCategory.SCHEMA_ERROR,
                    valid=False,
                    schema_valid=False,
                    citation_valid=True,
                    reason="W1 extraction must include a typed calculator_request.",
                    cited_ids=parsed_any.citations,
                )

            for calc_step in calc_req.steps:
                for operand in calc_step.operands:
                    if isinstance(operand, LiteralOperand):
                        op_dec = _normalize_decimal(parse_strict_decimal(operand.value))
                        if op_dec not in supported_numbers:
                            return DetailedValidationReport(
                                step_id=step.step_id,
                                step_kind=step.kind,
                                category=ValidationOutcomeCategory.ARITHMETIC_MISMATCH,
                                valid=False,
                                schema_valid=True,
                                citation_valid=True,
                                factually_supported=False,
                                numerical_consistent=False,
                                reason=(
                                    f"Calculator operand '{operand.value}' in step "
                                    f"'{calc_step.step_id}' is unsupported by cited evidence "
                                    "or query."
                                ),
                                cited_ids=parsed_any.citations,
                            )
                        if op_dec not in extracted_param_decimals:
                            return DetailedValidationReport(
                                step_id=step.step_id,
                                step_kind=step.kind,
                                category=ValidationOutcomeCategory.ARITHMETIC_MISMATCH,
                                valid=False,
                                schema_valid=True,
                                citation_valid=True,
                                factually_supported=False,
                                numerical_consistent=False,
                                reason=(
                                    f"Calculator operand '{operand.value}' in step "
                                    f"'{calc_step.step_id}' is inconsistent with "
                                    "extracted_parameters."
                                ),
                                cited_ids=parsed_any.citations,
                            )

        dry_run = safe_calculate(calc_req)
        if not dry_run.ok or dry_run.final_value is None:
            err_msg = dry_run.error.message if dry_run.error else "calculator validation failed"
            return DetailedValidationReport(
                step_id=step.step_id,
                step_kind=step.kind,
                category=ValidationOutcomeCategory.ARITHMETIC_MISMATCH,
                valid=False,
                schema_valid=True,
                citation_valid=True,
                factually_supported=False,
                numerical_consistent=False,
                reason=f"calculator_request failed deterministic check: {err_msg}",
                cited_ids=parsed_any.citations,
            )

        normalized_payload: dict[str, Any] = {
            "citations": list(parsed_any.citations),
            "extracted_parameters": normalized_params,
            "calculator_request": calc_req.model_dump(mode="json"),
            "verified_evidence_hashes": verified_hashes,
            "cited_hits": {h.provenance.citation_id: h.model_dump(mode="json") for h in cited_hits},
        }
        if trusted_rule_id is not None:
            normalized_payload["trusted_rule_id"] = trusted_rule_id
        return DetailedValidationReport(
            step_id=step.step_id,
            step_kind=step.kind,
            category=ValidationOutcomeCategory.VALID,
            valid=True,
            schema_valid=True,
            citation_valid=True,
            factually_supported=True,
            numerical_consistent=True,
            reason="Extracted thresholds, citations, hashes, and calculator arguments verified.",
            cited_ids=parsed_any.citations,
            verified_evidence_hashes=verified_hashes,
            normalized_data=normalized_payload,
        )

    def _validate_w1_calculator(
        self,
        step: WorkflowStepSpec,
        step_input: StepInputPayload,
        output: StepOutputPayload,
    ) -> DetailedValidationReport:
        try:
            calc_result = CalculatorResult.model_validate(output.data)
        except ValidationError as exc:
            return DetailedValidationReport(
                step_id=step.step_id,
                step_kind=step.kind,
                category=ValidationOutcomeCategory.SCHEMA_ERROR,
                valid=False,
                schema_valid=False,
                reason=f"Calculator output failed schema validation: {exc}",
            )

        if not calc_result.ok or calc_result.final_value is None:
            msg = (
                calc_result.error.message if calc_result.error else "Calculation returned ok=False"
            )
            return DetailedValidationReport(
                step_id=step.step_id,
                step_kind=step.kind,
                category=ValidationOutcomeCategory.ARITHMETIC_MISMATCH,
                valid=False,
                schema_valid=True,
                numerical_consistent=False,
                reason=msg,
            )

        extract_data = None
        for payload in step_input.upstream_outputs.values():
            if isinstance(payload, dict) and payload.get("step_kind") == StepKind.LLM_EXTRACT.value:
                extract_data = payload.get("data")
                break
        if not isinstance(extract_data, dict) or "calculator_request" not in extract_data:
            return DetailedValidationReport(
                step_id=step.step_id,
                step_kind=step.kind,
                category=ValidationOutcomeCategory.SCHEMA_ERROR,
                valid=False,
                schema_valid=False,
                reason="Missing upstream calculator_request from extract_thresholds.",
            )

        req = CalculatorRequest.model_validate(extract_data["calculator_request"])
        expected = safe_calculate(req)
        if not expected.ok or expected.final_value is None:
            return DetailedValidationReport(
                step_id=step.step_id,
                step_kind=step.kind,
                category=ValidationOutcomeCategory.ARITHMETIC_MISMATCH,
                valid=False,
                schema_valid=True,
                numerical_consistent=False,
                reason="Upstream calculator_request failed recomputation.",
            )

        if (
            _normalize_decimal(Decimal(calc_result.final_value))
            != _normalize_decimal(Decimal(expected.final_value))
            or len(calc_result.steps) != len(expected.steps)
            or any(
                a.value != b.value or a.rounding != b.rounding
                for a, b in zip(calc_result.steps, expected.steps, strict=True)
            )
        ):
            return DetailedValidationReport(
                step_id=step.step_id,
                step_kind=step.kind,
                category=ValidationOutcomeCategory.ARITHMETIC_MISMATCH,
                valid=False,
                schema_valid=True,
                numerical_consistent=False,
                reason=(
                    f"Calculator final_value ({calc_result.final_value}) contradicts "
                    f"deterministic recomputation ({expected.final_value})."
                ),
            )

        normalized_payload = calc_result.model_dump(mode="json")
        return DetailedValidationReport(
            step_id=step.step_id,
            step_kind=step.kind,
            category=ValidationOutcomeCategory.VALID,
            valid=True,
            schema_valid=True,
            entailment_proven=True,
            numerical_consistent=True,
            reason=f"Calculator output verified (final_value={calc_result.final_value}).",
            normalized_data=normalized_payload,
        )

    def _validate_w1_draft(
        self,
        step: WorkflowStepSpec,
        step_input: StepInputPayload,
        output: StepOutputPayload,
    ) -> DetailedValidationReport:
        parsed_any, err_report = self._parse_llm_payload(step, output, W1DraftLetterOutput)
        if err_report is not None:
            return err_report
        assert isinstance(parsed_any, W1DraftLetterOutput)

        if parsed_any.policy_denied:
            return DetailedValidationReport(
                step_id=step.step_id,
                step_kind=step.kind,
                category=ValidationOutcomeCategory.POLICY_DENIED,
                valid=False,
                schema_valid=True,
                policy_denied=True,
                reason=parsed_any.reason or "Policy denial reported during draft_letter.",
            )
        if parsed_any.abstain:
            return DetailedValidationReport(
                step_id=step.step_id,
                step_kind=step.kind,
                category=ValidationOutcomeCategory.EVIDENCE_MISSING,
                valid=False,
                schema_valid=True,
                evidence_missing=True,
                reason=parsed_any.reason or "Abstained during draft_letter.",
            )

        bundle, bundle_err = _resolve_evidence_bundle(step_input)
        if bundle is None:
            return DetailedValidationReport(
                step_id=step.step_id,
                step_kind=step.kind,
                category=ValidationOutcomeCategory.HASH_MISMATCH,
                valid=False,
                schema_valid=True,
                citation_valid=False,
                reason=bundle_err or "Missing evidence bundle for draft_letter.",
            )

        cat, cit_err, verified_hashes, cited_hits = _verify_citations_and_hashes(
            citations=parsed_any.citations,
            claimed_hashes=parsed_any.evidence_hashes,
            bundle=bundle,
            allowed_citation_ids=self._packed_citation_scope(step, step_input),
        )
        if cat is not None:
            return DetailedValidationReport(
                step_id=step.step_id,
                step_kind=step.kind,
                category=cat,
                valid=False,
                schema_valid=True,
                citation_valid=cat != ValidationOutcomeCategory.CITATION_ERROR,
                factually_supported=False,
                reason=cit_err or "Citation check failed in draft_letter.",
            )

        calc_data = None
        for payload in step_input.upstream_outputs.values():
            if isinstance(payload, dict) and payload.get("step_kind") == StepKind.CALCULATOR.value:
                calc_data = payload.get("data")
                break
        if not isinstance(calc_data, dict):
            return DetailedValidationReport(
                step_id=step.step_id,
                step_kind=step.kind,
                category=ValidationOutcomeCategory.SCHEMA_ERROR,
                valid=False,
                schema_valid=False,
                reason="Missing upstream calculator output for draft_letter.",
            )
        calc_res = CalculatorResult.model_validate(calc_data)
        if calc_res.final_value is None:
            return DetailedValidationReport(
                step_id=step.step_id,
                step_kind=step.kind,
                category=ValidationOutcomeCategory.ARITHMETIC_MISMATCH,
                valid=False,
                schema_valid=True,
                numerical_consistent=False,
                reason="Upstream calculator final_value is missing.",
            )

        expected_final = _normalize_decimal(Decimal(calc_res.final_value))
        assert parsed_any.final_amount is not None
        draft_final = _normalize_decimal(parse_strict_decimal(parsed_any.final_amount))
        if draft_final != expected_final:
            return DetailedValidationReport(
                step_id=step.step_id,
                step_kind=step.kind,
                category=ValidationOutcomeCategory.ARITHMETIC_MISMATCH,
                valid=False,
                schema_valid=True,
                citation_valid=True,
                factually_supported=False,
                numerical_consistent=False,
                reason=(
                    f"Draft final_amount ({parsed_any.final_amount}) contradicts calculator "
                    f"final_value ({calc_res.final_value})."
                ),
                cited_ids=parsed_any.citations,
            )

        calc_numbers = {expected_final}
        for step_out in calc_res.steps:
            calc_numbers.add(_normalize_decimal(Decimal(step_out.value)))

        supported_numbers = extract_normalized_decimals(step_input.query) | calc_numbers
        for hit in cited_hits:
            supported_numbers.update(extract_normalized_decimals(hit.text))

        letter_numbers = extract_normalized_decimals(parsed_any.letter_text)
        if expected_final not in letter_numbers:
            return DetailedValidationReport(
                step_id=step.step_id,
                step_kind=step.kind,
                category=ValidationOutcomeCategory.ARITHMETIC_MISMATCH,
                valid=False,
                schema_valid=True,
                citation_valid=True,
                factually_supported=False,
                numerical_consistent=False,
                reason=(
                    f"letter_text does not state computed final_amount ({calc_res.final_value})."
                ),
                cited_ids=parsed_any.citations,
            )

        unsupported_nums = sorted(str(n) for n in (letter_numbers - supported_numbers))
        if unsupported_nums:
            return DetailedValidationReport(
                step_id=step.step_id,
                step_kind=step.kind,
                category=ValidationOutcomeCategory.FACTUAL_SUPPORT_ERROR,
                valid=False,
                schema_valid=True,
                citation_valid=True,
                factually_supported=False,
                numerical_consistent=False,
                reason=f"letter_text contains unsupported numbers: {unsupported_nums}",
                cited_ids=parsed_any.citations,
            )

        normalized_payload = {
            "citations": list(parsed_any.citations),
            "final_amount": str(parsed_any.final_amount),
            "letter_text": parsed_any.letter_text,
            "verified_evidence_hashes": verified_hashes,
        }
        return DetailedValidationReport(
            step_id=step.step_id,
            step_kind=step.kind,
            category=ValidationOutcomeCategory.VALID,
            valid=True,
            schema_valid=True,
            citation_valid=True,
            factually_supported=True,
            numerical_consistent=True,
            reason="Draft letter schema, citations, and numerical consistency verified.",
            cited_ids=parsed_any.citations,
            verified_evidence_hashes=verified_hashes,
            normalized_data=normalized_payload,
        )

    def _check_lexical_support(
        self,
        *,
        text: str,
        cited_hits: tuple[RetrievalHit, ...],
        min_overlap: int = 2,
    ) -> bool:
        passage_tokens: set[str] = set()
        for hit in cited_hits:
            passage_tokens.update(_content_tokens(f"{hit.provenance.doc_title} {hit.text}"))
        text_tokens = _content_tokens(text)
        if not text_tokens:
            return True
        required = min(min_overlap, len(text_tokens))
        return len(text_tokens & passage_tokens) >= required

    def _validate_w2_qa(
        self,
        step: WorkflowStepSpec,
        step_input: StepInputPayload,
        output: StepOutputPayload,
    ) -> DetailedValidationReport:
        parsed_any, err_report = self._parse_llm_payload(step, output, W2QAAnswerOutput)
        if err_report is not None:
            return err_report
        assert isinstance(parsed_any, W2QAAnswerOutput)

        if parsed_any.policy_denied:
            return DetailedValidationReport(
                step_id=step.step_id,
                step_kind=step.kind,
                category=ValidationOutcomeCategory.POLICY_DENIED,
                valid=False,
                schema_valid=True,
                policy_denied=True,
                reason=parsed_any.reason or "Policy denial reported during answer_with_citations.",
            )
        if parsed_any.abstain:
            return DetailedValidationReport(
                step_id=step.step_id,
                step_kind=step.kind,
                category=ValidationOutcomeCategory.EVIDENCE_MISSING,
                valid=False,
                schema_valid=True,
                evidence_missing=True,
                reason=parsed_any.reason or "Abstained due to insufficient passage evidence.",
            )

        bundle, bundle_err = _resolve_evidence_bundle(step_input)
        if bundle is None:
            return DetailedValidationReport(
                step_id=step.step_id,
                step_kind=step.kind,
                category=ValidationOutcomeCategory.HASH_MISMATCH,
                valid=False,
                schema_valid=True,
                citation_valid=False,
                reason=bundle_err or "Missing evidence bundle for answer_with_citations.",
            )

        cat, cit_err, verified_hashes, cited_hits = _verify_citations_and_hashes(
            citations=parsed_any.citations,
            claimed_hashes=parsed_any.evidence_hashes,
            bundle=bundle,
            allowed_citation_ids=self._packed_citation_scope(step, step_input),
        )
        if cat is not None:
            return DetailedValidationReport(
                step_id=step.step_id,
                step_kind=step.kind,
                category=cat,
                valid=False,
                schema_valid=True,
                citation_valid=cat != ValidationOutcomeCategory.CITATION_ERROR,
                factually_supported=False,
                reason=cit_err or "Citation check failed in answer_with_citations.",
            )

        supported_numbers = extract_normalized_decimals(step_input.query)
        for hit in cited_hits:
            supported_numbers.update(extract_normalized_decimals(hit.text))

        answer_numbers = extract_normalized_decimals(parsed_any.answer) | {
            _normalize_decimal(parse_strict_decimal(n)) for n in parsed_any.claimed_numbers
        }
        unsupported_nums = sorted(str(n) for n in (answer_numbers - supported_numbers))
        if unsupported_nums:
            return DetailedValidationReport(
                step_id=step.step_id,
                step_kind=step.kind,
                category=ValidationOutcomeCategory.FACTUAL_SUPPORT_ERROR,
                valid=False,
                schema_valid=True,
                citation_valid=True,
                factually_supported=False,
                numerical_consistent=False,
                reason=f"Answer asserts unsupported number(s): {unsupported_nums}",
                cited_ids=parsed_any.citations,
            )

        if not self._check_lexical_support(text=parsed_any.answer, cited_hits=cited_hits):
            return DetailedValidationReport(
                step_id=step.step_id,
                step_kind=step.kind,
                category=ValidationOutcomeCategory.FACTUAL_SUPPORT_ERROR,
                valid=False,
                schema_valid=True,
                citation_valid=True,
                factually_supported=False,
                heuristic_lexical_overlap=False,
                entailment_proven=False,
                numerical_consistent=True,
                reason=(
                    "Answer cites valid evidence IDs but fails heuristic lexical overlap "
                    "with the cited passages."
                ),
                cited_ids=parsed_any.citations,
            )

        normalized_payload = {
            "answer": parsed_any.answer,
            "citations": list(parsed_any.citations),
            "claimed_numbers": [str(n) for n in parsed_any.claimed_numbers],
            "verified_evidence_hashes": verified_hashes,
            "cited_hits": {h.provenance.citation_id: h.model_dump(mode="json") for h in cited_hits},
        }
        return DetailedValidationReport(
            step_id=step.step_id,
            step_kind=step.kind,
            category=ValidationOutcomeCategory.VALID,
            valid=True,
            schema_valid=True,
            citation_valid=True,
            factually_supported=True,
            heuristic_lexical_overlap=True,
            entailment_proven=False,
            numerical_consistent=True,
            reason=(
                "Q&A schema, citations, hashes, and numbers verified "
                "(lexical overlap is a non-entailment heuristic)."
            ),
            cited_ids=parsed_any.citations,
            verified_evidence_hashes=verified_hashes,
            normalized_data=normalized_payload,
        )

    def _validate_w2_summary(
        self,
        step: WorkflowStepSpec,
        step_input: StepInputPayload,
        output: StepOutputPayload,
    ) -> DetailedValidationReport:
        parsed_any, err_report = self._parse_llm_payload(step, output, W2StructuredSummaryOutput)
        if err_report is not None:
            return err_report
        assert isinstance(parsed_any, W2StructuredSummaryOutput)

        if parsed_any.policy_denied:
            return DetailedValidationReport(
                step_id=step.step_id,
                step_kind=step.kind,
                category=ValidationOutcomeCategory.POLICY_DENIED,
                valid=False,
                schema_valid=True,
                policy_denied=True,
                reason=parsed_any.reason or "Policy denial reported during structured_summary.",
            )
        if parsed_any.abstain:
            return DetailedValidationReport(
                step_id=step.step_id,
                step_kind=step.kind,
                category=ValidationOutcomeCategory.EVIDENCE_MISSING,
                valid=False,
                schema_valid=True,
                evidence_missing=True,
                reason=parsed_any.reason or "Abstained during structured_summary.",
            )

        bundle, bundle_err = _resolve_evidence_bundle(step_input)
        if bundle is None:
            return DetailedValidationReport(
                step_id=step.step_id,
                step_kind=step.kind,
                category=ValidationOutcomeCategory.HASH_MISMATCH,
                valid=False,
                schema_valid=True,
                citation_valid=False,
                reason=bundle_err or "Missing evidence bundle for structured_summary.",
            )

        cat, cit_err, verified_hashes, cited_hits = _verify_citations_and_hashes(
            citations=parsed_any.citations,
            claimed_hashes=parsed_any.evidence_hashes,
            bundle=bundle,
            allowed_citation_ids=self._packed_citation_scope(step, step_input),
        )
        if cat is not None:
            return DetailedValidationReport(
                step_id=step.step_id,
                step_kind=step.kind,
                category=cat,
                valid=False,
                schema_valid=True,
                citation_valid=cat != ValidationOutcomeCategory.CITATION_ERROR,
                factually_supported=False,
                reason=cit_err or "Citation check failed in structured_summary.",
            )

        supported_numbers = extract_normalized_decimals(step_input.query)
        for hit in cited_hits:
            supported_numbers.update(extract_normalized_decimals(hit.text))

        summary_nums = extract_normalized_decimals(parsed_any.summary)
        for kp in parsed_any.key_points:
            summary_nums.update(extract_normalized_decimals(kp))

        unsupported_nums = sorted(str(n) for n in (summary_nums - supported_numbers))
        if unsupported_nums:
            return DetailedValidationReport(
                step_id=step.step_id,
                step_kind=step.kind,
                category=ValidationOutcomeCategory.FACTUAL_SUPPORT_ERROR,
                valid=False,
                schema_valid=True,
                citation_valid=True,
                factually_supported=False,
                numerical_consistent=False,
                reason=f"Summary asserts unsupported number(s): {unsupported_nums}",
                cited_ids=parsed_any.citations,
            )

        if not self._check_lexical_support(text=parsed_any.summary, cited_hits=cited_hits) or any(
            not self._check_lexical_support(text=kp, cited_hits=cited_hits, min_overlap=1)
            for kp in parsed_any.key_points
        ):
            return DetailedValidationReport(
                step_id=step.step_id,
                step_kind=step.kind,
                category=ValidationOutcomeCategory.FACTUAL_SUPPORT_ERROR,
                valid=False,
                schema_valid=True,
                citation_valid=True,
                factually_supported=False,
                heuristic_lexical_overlap=False,
                entailment_proven=False,
                numerical_consistent=True,
                reason="Summary or key_points fail heuristic lexical overlap with cited passages.",
                cited_ids=parsed_any.citations,
            )

        normalized_payload = {
            "summary": parsed_any.summary,
            "key_points": list(parsed_any.key_points),
            "citations": list(parsed_any.citations),
            "verified_evidence_hashes": verified_hashes,
            "cited_hits": {h.provenance.citation_id: h.model_dump(mode="json") for h in cited_hits},
        }
        return DetailedValidationReport(
            step_id=step.step_id,
            step_kind=step.kind,
            category=ValidationOutcomeCategory.VALID,
            valid=True,
            schema_valid=True,
            citation_valid=True,
            factually_supported=True,
            heuristic_lexical_overlap=True,
            entailment_proven=False,
            numerical_consistent=True,
            reason=(
                "Summary schema, citations, hashes, and numbers verified "
                "(lexical overlap is a non-entailment heuristic)."
            ),
            cited_ids=parsed_any.citations,
            verified_evidence_hashes=verified_hashes,
            normalized_data=normalized_payload,
        )

    def _validate_final_step(
        self,
        step: WorkflowStepSpec,
        step_input: StepInputPayload,
        output: StepOutputPayload,
    ) -> DetailedValidationReport:
        if not isinstance(output.data, dict):
            return DetailedValidationReport(
                step_id=step.step_id,
                step_kind=step.kind,
                category=ValidationOutcomeCategory.SCHEMA_ERROR,
                valid=False,
                schema_valid=False,
                reason="Final validation tool output must be a JSON object.",
            )

        bundle, bundle_err = _resolve_evidence_bundle(step_input)
        if bundle is None:
            return DetailedValidationReport(
                step_id=step.step_id,
                step_kind=step.kind,
                category=ValidationOutcomeCategory.HASH_MISMATCH,
                valid=False,
                schema_valid=True,
                citation_valid=False,
                reason=bundle_err or "Missing propagated evidence hashes in final validation step.",
            )

        all_cited: list[str] = []
        calc_final: Decimal | None = None
        draft_final: Decimal | None = None
        for payload in step_input.upstream_outputs.values():
            if not isinstance(payload, dict):
                continue
            skind = payload.get("step_kind")
            data = payload.get("data")
            if not isinstance(data, dict):
                continue
            if skind == StepKind.CALCULATOR.value and data.get("final_value") is not None:
                calc_final = _normalize_decimal(parse_strict_decimal(data["final_value"]))
            if skind == StepKind.LLM_DRAFT.value and data.get("final_amount") is not None:
                draft_final = _normalize_decimal(parse_strict_decimal(data["final_amount"]))
            cids = data.get("citations")
            if isinstance(cids, list):
                for cid in cids:
                    if not isinstance(cid, str) or cid not in bundle.evidence_hashes:
                        return DetailedValidationReport(
                            step_id=step.step_id,
                            step_kind=step.kind,
                            category=ValidationOutcomeCategory.CITATION_ERROR,
                            valid=False,
                            schema_valid=True,
                            citation_valid=False,
                            reason=f"Final validation found unverified citation '{cid}'.",
                        )
                    all_cited.append(cid)

        if calc_final is not None and draft_final is not None and calc_final != draft_final:
            return DetailedValidationReport(
                step_id=step.step_id,
                step_kind=step.kind,
                category=ValidationOutcomeCategory.ARITHMETIC_MISMATCH,
                valid=False,
                schema_valid=True,
                citation_valid=True,
                numerical_consistent=False,
                reason="Final cross-check detected draft vs calculator value mismatch.",
            )

        if not all_cited:
            return DetailedValidationReport(
                step_id=step.step_id,
                step_kind=step.kind,
                category=ValidationOutcomeCategory.CITATION_ERROR,
                valid=False,
                schema_valid=True,
                citation_valid=False,
                reason="Final validation requires at least one verified upstream citation.",
            )

        normalized_payload = dict(output.data)
        normalized_payload["verified_evidence_hashes"] = bundle.evidence_hashes
        normalized_payload["verified_citations"] = sorted(set(all_cited))
        return DetailedValidationReport(
            step_id=step.step_id,
            step_kind=step.kind,
            category=ValidationOutcomeCategory.VALID,
            valid=True,
            schema_valid=True,
            citation_valid=True,
            factually_supported=True,
            numerical_consistent=True,
            reason="Final end-to-end citation, hash, and numerical consistency check passed.",
            cited_ids=tuple(sorted(set(all_cited))),
            verified_evidence_hashes=bundle.evidence_hashes,
            normalized_data=normalized_payload,
        )


__all__ = [
    "DetailedValidationReport",
    "SwitchboardStepValidator",
    "ValidationOutcomeCategory",
    "W1DraftLetterOutput",
    "W1ThresholdExtractionOutput",
    "W2QAAnswerOutput",
    "W2StructuredSummaryOutput",
    "extract_normalized_decimals",
]
