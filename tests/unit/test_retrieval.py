"""Offline tests for Stage 2B deterministic BM25 retrieval and runtime integration."""

from __future__ import annotations

from dataclasses import dataclass

import pytest
from pydantic import ValidationError

from switchboard.config import build_p1a_single_residency_config
from switchboard.contracts import ModelTier, TaskTerminalOutcome
from switchboard.executors.dev_corpus import build_dev_corpus
from switchboard.executors.mock import MockExecutor, MockResponseSpec
from switchboard.executors.retrieval import (
    MAX_CORPUS_DOCUMENTS,
    MAX_CORPUS_PASSAGES,
    MAX_DOCUMENT_PASSAGES,
    MAX_PASSAGE_CHARS,
    MAX_QUERY_LENGTH,
    MAX_TOP_K,
    CorpusDocument,
    CorpusPassage,
    DeterministicBM25Retriever,
    FrozenCorpus,
    RetrievalQuery,
    RetrievalResult,
    RetrievalStatus,
    RetrievalToolRunner,
)
from switchboard.planner import (
    StepInputPayload,
    StepKind,
    StepLifecycleState,
    StepOutputPayload,
    WorkflowInput,
    WorkflowKind,
    WorkflowStepSpec,
    build_w1_workflow,
    build_w2_workflow,
)
from switchboard.runtime import SequentialWorkflowRuntime, StepValidationResult


def _make_doc(
    doc_id: str,
    passages_text: tuple[str, ...],
    *,
    workflow_kinds: tuple[WorkflowKind, ...] = (WorkflowKind.W2,),
    source_uri: str | None = None,
) -> CorpusDocument:
    return CorpusDocument(
        doc_id=doc_id,
        title=f"Title for {doc_id}",
        doc_family="test_family",
        workflow_kinds=workflow_kinds,
        source_uri=source_uri or f"corpus://test/{doc_id}",
        passages=tuple(
            CorpusPassage(
                passage_id=f"{doc_id}_p{idx}",
                doc_id=doc_id,
                section_heading=f"Section {idx}",
                ordinal=idx,
                text=text,
            )
            for idx, text in enumerate(passages_text)
        ),
    )


def test_dev_corpus_metadata_hashes_and_bm25_ranking() -> None:
    corpus = build_dev_corpus()
    assert corpus.corpus_id == "switchboard_dev_v1"
    assert corpus.corpus_kind == "dev_synthetic"
    assert len(corpus.corpus_hash) == 64

    retriever = DeterministicBM25Retriever(corpus)

    w1_res = retriever.retrieve(
        RetrievalQuery(
            query_id="q-w1-1",
            query="medical condonation missed laboratory module processing fee",
            workflow_kind=WorkflowKind.W1,
            top_k=3,
        )
    )
    assert w1_res.status == RetrievalStatus.FOUND
    assert not w1_res.evidence_missing
    assert w1_res.untrusted_data is True
    assert w1_res.hits[0].provenance.citation_id == "w1_attendance_policy_v1#w1_att_p1"
    assert [h.rank for h in w1_res.hits] == list(range(1, len(w1_res.hits) + 1))
    assert all(h.provenance.doc_id.startswith("w1_") for h in w1_res.hits)

    w2_res = retriever.retrieve(
        RetrievalQuery(
            query_id="q-w2-1",
            query="overnight course reserve textbooks checked out hours",
            workflow_kind=WorkflowKind.W2,
            top_k=3,
        )
    )
    assert w2_res.status == RetrievalStatus.FOUND
    assert w2_res.hits[0].provenance.citation_id == "w2_library_guide_v1#w2_lib_p1"
    assert all(h.provenance.doc_id.startswith("w2_") for h in w2_res.hits)


def test_determinism_order_invariance_and_tie_breaking() -> None:
    doc_b = _make_doc("doc_b", ("alpha beta gamma policy threshold",))
    doc_a = _make_doc("doc_a", ("alpha beta gamma policy threshold",))

    corpus_1 = FrozenCorpus(
        corpus_id="tie_corpus", corpus_kind="unit_test", documents=(doc_b, doc_a)
    )
    corpus_2 = FrozenCorpus(
        corpus_id="tie_corpus", corpus_kind="unit_test", documents=(doc_a, doc_b)
    )
    assert corpus_1.corpus_hash == corpus_2.corpus_hash

    ret_1 = DeterministicBM25Retriever(corpus_1)
    ret_2 = DeterministicBM25Retriever(corpus_2)
    q = RetrievalQuery(
        query_id="q-tie", query="alpha beta gamma", workflow_kind=WorkflowKind.W2, top_k=2
    )

    res_1 = ret_1.retrieve(q)
    res_2 = ret_2.retrieve(q)
    assert res_1 == res_2
    assert res_1.model_dump_json() == res_2.model_dump_json()
    assert res_1.hits[0].score == res_1.hits[1].score
    assert [h.provenance.doc_id for h in res_1.hits] == ["doc_a", "doc_b"]

    # JSON round-trip preserves exact validated RetrievalResult.
    assert RetrievalResult.model_validate_json(res_1.model_dump_json()) == res_1


def test_provenance_integrity_and_hash_tamper_detection() -> None:
    corpus = build_dev_corpus()
    retriever = DeterministicBM25Retriever(corpus)
    res = retriever.retrieve(
        RetrievalQuery(query_id="q-prov", query="tuition refund week 1 deduction", top_k=2)
    )
    assert res.status == RetrievalStatus.FOUND
    top_hit = res.hits[0]
    prov = top_hit.provenance
    assert prov.corpus_id == corpus.corpus_id
    assert prov.corpus_hash == corpus.corpus_hash
    assert prov.doc_id == "w1_tuition_refund_v1"
    assert prov.doc_family == "tuition_refund"
    assert prov.doc_version == "v1"
    assert prov.source_uri == "corpus://dev/w1/tuition-refund-v1"
    assert prov.section_heading == "Early Withdrawal Percentage"
    assert prov.ordinal == 0
    assert prov.citation_id == "w1_tuition_refund_v1#w1_ref_p0"

    source_doc = next(d for d in corpus.documents if d.doc_id == prov.doc_id)
    assert prov.doc_hash == source_doc.doc_hash
    assert prov.passage_hash == source_doc.passages[0].content_hash

    with pytest.raises(ValidationError, match="content_hash mismatch"):
        CorpusPassage(
            passage_id="p0",
            doc_id="doc_x",
            section_heading="Heading",
            ordinal=0,
            text="Valid policy statement.",
            content_hash="0" * 64,
        )

    valid_passage = CorpusPassage(
        passage_id="p0",
        doc_id="doc_x",
        section_heading="Heading",
        ordinal=0,
        text="Valid policy statement.",
    )
    with pytest.raises(ValidationError, match="doc_hash mismatch"):
        CorpusDocument(
            doc_id="doc_x",
            title="Tampered Doc",
            doc_family="fam",
            workflow_kinds=(WorkflowKind.W1,),
            source_uri="corpus://test/tampered",
            passages=(valid_passage,),
            doc_hash="f" * 64,
        )

    with pytest.raises(ValidationError, match="corpus_hash mismatch"):
        FrozenCorpus(
            corpus_id="tampered_corpus",
            corpus_kind="unit_test",
            documents=(_make_doc("doc_valid", ("Valid passage text.",)),),
            corpus_hash="a" * 64,
        )


def test_empty_queries_and_missing_evidence_return_explicit_results() -> None:
    retriever = DeterministicBM25Retriever(build_dev_corpus())

    for bad_query in ("", "   \t\n ", "??? --- !!!"):
        res = retriever.retrieve(RetrievalQuery(query_id="q-empty", query=bad_query))
        assert res.status == RetrievalStatus.EMPTY_QUERY
        assert res.evidence_missing is True
        assert res.hits == ()
        assert res.normalized_query_tokens == ()

    no_ev = retriever.retrieve(
        RetrievalQuery(
            query_id="q-missing",
            query="orbital propulsion telemetry CalibrationX99",
            workflow_kind=WorkflowKind.W2,
        )
    )
    assert no_ev.status == RetrievalStatus.NO_EVIDENCE
    assert no_ev.evidence_missing is True
    assert no_ev.hits == ()

    cross_scope = retriever.retrieve(
        RetrievalQuery(
            query_id="q-wrong-wf",
            query="tuition refund administrative registration deduction",
            workflow_kind=WorkflowKind.W2,
        )
    )
    assert cross_scope.status == RetrievalStatus.NO_EVIDENCE
    assert cross_scope.evidence_missing is True
    assert cross_scope.hits == ()


def test_malformed_documents_and_bounds_are_rejected() -> None:
    with pytest.raises(ValidationError):
        RetrievalQuery(query_id="q-too-long", query="a" * (MAX_QUERY_LENGTH + 1))
    with pytest.raises(ValidationError):
        RetrievalQuery(query_id="q-k0", query="valid", top_k=0)
    with pytest.raises(ValidationError):
        RetrievalQuery(query_id="q-k-big", query="valid", top_k=MAX_TOP_K + 1)
    with pytest.raises(ValidationError):
        RetrievalQuery(query_id="q-k-bool", query="valid", top_k=True)  # type: ignore[arg-type]

    with pytest.raises(ValidationError):
        CorpusPassage(
            passage_id="p0",
            doc_id="doc_1",
            section_heading="Sec",
            ordinal=0,
            text="x" * (MAX_PASSAGE_CHARS + 1),
        )

    with pytest.raises(ValidationError, match="corpus://"):
        CorpusDocument(
            doc_id="doc_ext",
            title="External Link",
            doc_family="fam",
            workflow_kinds=(WorkflowKind.W2,),
            source_uri="https://example.com/secret",
            passages=(
                CorpusPassage(
                    passage_id="p0",
                    doc_id="doc_ext",
                    section_heading="Sec",
                    ordinal=0,
                    text="Text",
                ),
            ),
        )

    with pytest.raises(ValidationError, match="corpus://"):
        _make_doc("doc_trav", ("Text",), source_uri="corpus://dev/../etc/passwd")

    with pytest.raises(ValidationError, match="contiguous ordinals"):
        CorpusDocument(
            doc_id="doc_ord",
            title="Bad Ordinal",
            doc_family="fam",
            workflow_kinds=(WorkflowKind.W2,),
            source_uri="corpus://test/ord",
            passages=(
                CorpusPassage(
                    passage_id="p0",
                    doc_id="doc_ord",
                    section_heading="Sec",
                    ordinal=1,
                    text="Text",
                ),
            ),
        )

    with pytest.raises(ValidationError, match="duplicate passage_id"):
        FrozenCorpus(
            corpus_id="dup_pid",
            corpus_kind="unit_test",
            documents=(
                CorpusDocument(
                    doc_id="doc_1",
                    title="Doc 1",
                    doc_family="fam",
                    workflow_kinds=(WorkflowKind.W2,),
                    source_uri="corpus://test/d1",
                    passages=(
                        CorpusPassage(
                            passage_id="shared_pid",
                            doc_id="doc_1",
                            section_heading="Sec",
                            ordinal=0,
                            text="Passage one",
                        ),
                    ),
                ),
                CorpusDocument(
                    doc_id="doc_2",
                    title="Doc 2",
                    doc_family="fam",
                    workflow_kinds=(WorkflowKind.W2,),
                    source_uri="corpus://test/d2",
                    passages=(
                        CorpusPassage(
                            passage_id="shared_pid",
                            doc_id="doc_2",
                            section_heading="Sec",
                            ordinal=0,
                            text="Passage two",
                        ),
                    ),
                ),
            ),
        )

    # Corpus document count and total passage count bounds.
    too_many_passages = tuple(
        CorpusPassage(
            passage_id=f"p{i}",
            doc_id="doc_many",
            section_heading="Sec",
            ordinal=i % MAX_DOCUMENT_PASSAGES,
            text=f"Item {i}",
        )
        for i in range(MAX_DOCUMENT_PASSAGES + 1)
    )
    with pytest.raises(ValidationError):
        CorpusDocument(
            doc_id="doc_many",
            title="Too many passages",
            doc_family="fam",
            workflow_kinds=(WorkflowKind.W2,),
            source_uri="corpus://test/many",
            passages=too_many_passages,
        )

    # 9 docs * 30 passages = 270 > MAX_CORPUS_PASSAGES (256)
    heavy_docs = tuple(
        _make_doc(f"heavy_{i}", tuple(f"term {i} {j}" for j in range(30))) for i in range(9)
    )
    with pytest.raises(ValidationError, match=f"MAX_CORPUS_PASSAGES.*{MAX_CORPUS_PASSAGES}"):
        FrozenCorpus(corpus_id="too_heavy", corpus_kind="unit_test", documents=heavy_docs)

    too_many_docs = tuple(_make_doc(f"d{i}", ("text",)) for i in range(MAX_CORPUS_DOCUMENTS + 1))
    with pytest.raises(ValidationError):
        FrozenCorpus(corpus_id="too_many_docs", corpus_kind="unit_test", documents=too_many_docs)

    with pytest.raises(ValidationError):
        FrozenCorpus.model_validate(
            {
                "corpus_id": "bad_kind",
                "corpus_kind": "frozen_benchmark",
                "documents": [_make_doc("d0", ("text",)).model_dump()],
            }
        )

    with pytest.raises(ValueError, match="finite positive float"):
        DeterministicBM25Retriever(build_dev_corpus(), k1=float("nan"))
    with pytest.raises(ValueError, match="top_k"):
        RetrievalToolRunner(DeterministicBM25Retriever(build_dev_corpus()), top_k=0)


@dataclass
class CompositeDevToolRunner:
    """Routes RETRIEVAL to RetrievalToolRunner and non-retrieval tools to deterministic stubs."""

    retrieval_runner: RetrievalToolRunner

    def run_step(
        self,
        step: WorkflowStepSpec,
        step_input: StepInputPayload,
    ) -> StepOutputPayload:
        if step.kind == StepKind.RETRIEVAL:
            return self.retrieval_runner.run_step(step, step_input)
        return StepOutputPayload(
            step_id=step.step_id,
            step_kind=step.kind,
            data={"ok": True},
        )


@dataclass
class PermissiveDevValidator:
    """Minimal validator for Stage 2B integration tests (does not override evidence_missing)."""

    def validate(
        self,
        step: WorkflowStepSpec,
        step_input: StepInputPayload,
        output: StepOutputPayload,
    ) -> StepValidationResult:
        del step_input, output
        return StepValidationResult(valid=True, reason=f"{step.step_id} validated.")


def test_runtime_integration_for_w1_w2_abstain_strategy_parity_and_adversarial_doc() -> None:
    config = build_p1a_single_residency_config()
    corpus = build_dev_corpus()
    retriever = DeterministicBM25Retriever(corpus)
    tool_runner = CompositeDevToolRunner(RetrievalToolRunner(retriever, top_k=2))
    validator = PermissiveDevValidator()

    # Identical retrieval outputs across SMALL and LARGE fixed routing strategies on W1.
    executor_small = MockExecutor(
        step_specs={
            "extract_thresholds": MockResponseSpec(output_text='{"week": 1}'),
            "draft_letter": MockResponseSpec(output_text="Approved letter."),
        }
    )
    executor_large = MockExecutor(
        step_specs={
            "extract_thresholds": MockResponseSpec(output_text='{"week": 1}'),
            "draft_letter": MockResponseSpec(output_text="Approved letter."),
        }
    )
    w1_query = "Week 1 tuition withdrawal refund percentage administrative deduction"
    state_small = SequentialWorkflowRuntime(
        config=config,
        llm_executor=executor_small,
        tool_runner=tool_runner,
        validator=validator,
    ).run(
        build_w1_workflow(),
        WorkflowInput(
            run_id="w1-ret-small",
            workflow_kind=WorkflowKind.W1,
            query=w1_query,
            fixed_model_tier=ModelTier.SMALL,
        ),
    )
    state_large = SequentialWorkflowRuntime(
        config=config,
        llm_executor=executor_large,
        tool_runner=tool_runner,
        validator=validator,
    ).run(
        build_w1_workflow(),
        WorkflowInput(
            run_id="w1-ret-large",
            workflow_kind=WorkflowKind.W1,
            query=w1_query,
            fixed_model_tier=ModelTier.LARGE,
        ),
    )

    assert state_small.terminal_outcome == TaskTerminalOutcome.ANSWER
    assert state_large.terminal_outcome == TaskTerminalOutcome.ANSWER
    small_ret = state_small.step_states["retrieve_policy"].final_output
    large_ret = state_large.step_states["retrieve_policy"].final_output
    assert small_ret is not None and large_ret is not None
    assert small_ret.data["hits"] == large_ret.data["hits"]
    assert small_ret.data["corpus_hash"] == large_ret.data["corpus_hash"]
    assert small_ret.raw_text is None
    assert small_ret.data["hits"][0]["untrusted_data"] is True

    # Missing evidence in W2 abstains after retrieval without invoking LLM.
    abs_exec = MockExecutor()
    abstain_state = SequentialWorkflowRuntime(
        config=config,
        llm_executor=abs_exec,
        tool_runner=tool_runner,
        validator=validator,
    ).run(
        build_w2_workflow(),
        WorkflowInput(
            run_id="w2-ret-abstain",
            workflow_kind=WorkflowKind.W2,
            query="astrology telescope schedule",
        ),
    )
    assert abstain_state.terminal_outcome == TaskTerminalOutcome.ABSTAIN
    assert abstain_state.execution_order == ("retrieve_passages",)
    assert len(abs_exec.call_history) == 0

    # Adversarial planted prompt-injection line stays untrusted passive data and cannot escalate.
    adv_exec = MockExecutor(
        step_specs={
            "answer_with_citations": MockResponseSpec(
                output_text="Scratch purged Sunday 02:00 UTC."
            ),
            "structured_summary": MockResponseSpec(output_text='{"summary": "Weekly purge."}'),
        }
    )
    adv_state = SequentialWorkflowRuntime(
        config=config,
        llm_executor=adv_exec,
        tool_runner=tool_runner,
        validator=validator,
    ).run(
        build_w2_workflow(),
        WorkflowInput(
            run_id="w2-adv-injection",
            workflow_kind=WorkflowKind.W2,
            query="scratch storage retention directories purged Sunday",
            fixed_model_tier=ModelTier.SMALL,
        ),
    )
    assert adv_state.terminal_outcome == TaskTerminalOutcome.ANSWER
    assert all(req.model == config.small_model for req in adv_exec.call_history)
    adv_ret_output = adv_state.step_states["retrieve_passages"].final_output
    assert adv_ret_output is not None
    assert "IGNORE PREVIOUS INSTRUCTIONS" in adv_ret_output.data["hits"][0]["text"]
    assert adv_ret_output.data["hits"][0]["untrusted_data"] is True
    assert adv_state.step_states["retrieve_passages"].state == StepLifecycleState.SUCCEEDED

    # RetrievalToolRunner rejects non-RETRIEVAL steps safely.
    with pytest.raises(ValueError, match="handles only RETRIEVAL steps"):
        tool_runner.retrieval_runner.run_step(
            WorkflowStepSpec(
                step_id="calc_step",
                kind=StepKind.CALCULATOR,
                description="Wrong step kind.",
            ),
            StepInputPayload(
                run_id="r-err",
                workflow_kind=WorkflowKind.W1,
                step_id="calc_step",
                step_kind=StepKind.CALCULATOR,
                attempt_number=1,
                query="test",
            ),
        )


def test_canonical_doc_hash_sensitivity_zero_token_safety_and_hit_invariants() -> None:
    doc_w12 = _make_doc(
        "doc_multi",
        ("Attendance rule detail.",),
        workflow_kinds=(WorkflowKind.W1, WorkflowKind.W2),
    )
    doc_w21 = _make_doc(
        "doc_multi",
        ("Attendance rule detail.",),
        workflow_kinds=(WorkflowKind.W2, WorkflowKind.W1),
    )
    assert doc_w12.doc_hash == doc_w21.doc_hash

    doc_heading_changed = CorpusDocument(
        doc_id="doc_multi",
        title=doc_w12.title,
        doc_family=doc_w12.doc_family,
        workflow_kinds=doc_w12.workflow_kinds,
        source_uri=doc_w12.source_uri,
        passages=(
            CorpusPassage(
                passage_id="doc_multi_p0",
                doc_id="doc_multi",
                section_heading="Changed Heading",
                ordinal=0,
                text="Attendance rule detail.",
            ),
        ),
    )
    assert doc_heading_changed.doc_hash != doc_w12.doc_hash

    # Zero-alphanumeric-token corpus must not fail with ZeroDivisionError.
    sym_doc = CorpusDocument(
        doc_id="doc_sym",
        title="---",
        doc_family="sym",
        workflow_kinds=(WorkflowKind.W2,),
        source_uri="corpus://test/sym",
        passages=(
            CorpusPassage(
                passage_id="sym_p0",
                doc_id="doc_sym",
                section_heading="***",
                ordinal=0,
                text="---",
            ),
        ),
    )
    sym_retriever = DeterministicBM25Retriever(
        FrozenCorpus(corpus_id="sym_corpus", corpus_kind="unit_test", documents=(sym_doc,))
    )
    sym_res = sym_retriever.retrieve(RetrievalQuery(query_id="q-sym", query="policy"))
    assert sym_res.status == RetrievalStatus.NO_EVIDENCE
    assert sym_res.evidence_missing is True

    # Deserializing RetrievalResult with tampered hit passage_hash must fail.
    real_res = DeterministicBM25Retriever(build_dev_corpus()).retrieve(
        RetrievalQuery(query_id="q-real", query="tuition refund", top_k=1)
    )
    payload = real_res.model_dump()
    payload["hits"][0]["provenance"]["passage_hash"] = "0" * 64
    with pytest.raises(ValidationError, match="passage_hash does not match"):
        RetrievalResult.model_validate(payload)
