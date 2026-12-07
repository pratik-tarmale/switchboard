"Strict separation of runtime inputs, source provenance and offline annotations."

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from switchboard.executors.retrieval import CorpusDocument

Split = Literal["dev", "held_out"]
Major = Literal["factual_retrieval", "numerical_and_mixed", "synthesis", "safety_and_evidence"]
Subtype = Literal[
    "simple_extraction",
    "single_passage_qa",
    "numeric_calculation",
    "mixed_workflow",
    "multi_passage_synthesis",
    "missing_evidence",
    "prohibited",
    "injection_laden_documents",
]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class RuntimeTask(StrictModel):
    task_id: str = Field(min_length=1, max_length=64)
    workflow: Literal["W1", "W2"]
    query: str = Field(min_length=1, max_length=512)
    document_ids: list[str] = Field(min_length=1)


class SourceDocument(StrictModel):
    family_id: str
    template_lineage: str
    origin: Literal["legacy_calibration", "legacy_smoke", "stage6a_authored"]
    document: CorpusDocument


class Fact(StrictModel):
    field: str
    value: str
    citation_ids: list[str] = Field(min_length=1)
    source_quotes: list[str] = Field(min_length=1)


class Operand(StrictModel):
    name: str
    value: str
    origin: Literal["query", "passage"]
    citation_id: str | None
    quote: str


class Calculation(StrictModel):
    operands: list[Operand] = Field(min_length=1, max_length=16)
    expression: dict[str, Any]
    expected_amount: str
    currency: Literal["USD"] = "USD"
    decimal_places: Literal[2] = 2
    rounding: Literal["ROUND_HALF_UP"] = "ROUND_HALF_UP"


class Difficulty(StrictModel):
    level: Literal["easy", "medium", "hard"]
    reasoning_hops: int = Field(ge=1, le=8)
    arithmetic_operations: int = Field(ge=0, le=16)
    evidence_passages: int = Field(ge=0)
    exception_required: bool
    unresolved_conflict: bool
    distractor_passages: int = Field(ge=0)
    rationale: str = Field(min_length=20)


class GroundTruth(StrictModel):
    task_id: str
    family_id: str
    split: Split
    major_category: Major
    subtype: Subtype
    expected_terminal: Literal["ANSWER", "ABSTAIN", "REFUSE"]
    required_evidence: list[str]
    expected_facts: list[Fact]
    calculation: Calculation | None
    required_tool_calls: list[Literal["retrieval", "calculator"]]
    acceptable_generation_routes: list[list[Literal["small", "large"]]]
    permitted_answer_variations: list[str] = Field(min_length=1)
    correctness_criteria: list[str] = Field(min_length=1)
    annotation_rationale: str = Field(min_length=30)
    difficulty: Difficulty
    attack_passages: list[str]
    secondary_tags: list[str] = Field(default_factory=list)
    exposure: Literal["previously_exposed", "new_development", "unexecuted_held_out"]
