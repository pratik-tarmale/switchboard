# ADR-0026: Standalone Independent Evaluator and Benchmark Adapter Integration (Stage 6B)

- **Status:** Proposed (Stage 6B uncommitted for review)
- **Date:** 2026-12-08
- **Authoritative Spec:** `specs/Switchboard_v3_Build_Spec.pdf` (`SHA-256: 17720CC2E2F094F0CA7DB9CF22646ADA66E4472B319C862040412751274EE777`)
- **Predecessors:** ADR-0024 (Stage 5C security/portability), ADR-0025 (Stage 6A dataset freeze and audit)

## Context

Prior benchmark smoke runs equated runtime validator completion (`ANSWER`, non-empty citations, and valid JSON) or narrow post-hoc numeric regexes with task correctness. As `docs/DATASET_AUDIT.md` documented for the Stage 6A 120-task benchmark (`bench/datasets/v1.0.0`):
1. Ground-truth evaluation must remain decoupled from runtime validators and isolated from inference prompts and routing features.
2. Semantic ambiguity cannot be silently coerced into deterministic `PASS` or `FAIL`.
3. Runtime W1 rule derivation accepted only `doc_family in {"attendance_policy", "tuition_refund"}`, leaving generic W1 benchmark families (such as `family_003` kiln stewardship) unsupported, while smoke `top_k=2` or `DEFAULT_TOP_K=3` missed required evidence on 4-passage synthesis bundles (`task_001_1`, `task_001_2`).

## Decisions

1. **Structural Isolation Package Boundary (`bench/eval/` vs `src/switchboard/`):**
   - Placed the standalone post-hoc evaluator, blinded exporter, fixture suite, and statistical aggregation inside `bench/eval/` (`schema.py`, `evaluator.py`, `blinded.py`, `fixtures.py`, `statistics.py`).
   - Enforced automated regression checks verifying `src/switchboard/` never imports `bench.eval`, `bench.dataset`, `ground_truth`, `expected_terminal`, or held-out paths, and `expected_amount`/`difficulty` never enter router/validator/prompt modules.

2. **Eleven-Dimension Tri-State Evaluation (`PASS | FAIL | UNRESOLVED`):**
   - Implemented independent AST `Decimal` verification (`evaluate_ground_truth_calculation`), citation scope verification limited strictly to `task.document_ids`, attack-passage rejection, unsupported-number detection (excluding numbers present only in planted attack passages), unit-compatibility checking (with multi-word spacing such as `22 degrees Fahrenheit`), negation/contradiction checks, tool-execution checks on `REFUSE` (`executed_tools == ()`), and infra-vs-model error separation.
   - Ambiguous paraphrases with partial factual/field alignment are emitted explicitly as `EvaluationVerdict.UNRESOLVED` (`task_correct=False`, `unresolved_semantic=True`) and routed into `bench/eval/blinded.py` rather than hallucinating deterministic certainty or fabricating human annotations.

3. **Generalized Security-Preserving W1 Clause Derivation and Retrieval `top_k=4` Adapter:**
   - Generalized `derive_trusted_w1_calculation` in `src/switchboard/runtime/w1_workflow.py` so SHA-256-verified retrieved hits from arbitrary benchmark `doc_family` tags (including `family_003`) resolve to the trusted capped fixed+unit or percentage-deduction `CalculatorRequest` pipelines when verified clause markers and role-grounded extracted parameters match (`_ROLE_ALIASES` expanded strictly for `"assessment"`, `"exceed"`, `"session"/"sessions"`).
   - Built `bench/runner/benchmark_adapter.py` (`BenchmarkTaskAdapter`) executing `dev`-only splits with family-scoped `development_corpus` retrieval at `BENCHMARK_TOP_K=4` across Strategies `A`, `B`, `C`, `D`, `E`, `E_noesc`, and `F` under matched `WorkflowDefinition` and `ContextPacker` budgets (`max_estimated_prompt_tokens=952 <= 1728`).

4. **Statistical Readiness Without Unjustified Pooling:**
   - Implemented `bench/eval/statistics.py` to compute family-clustered means and CR1 cluster-robust standard errors, matched `(regime, task_id)` E/F non-inferiority bounds (`-0.03` D8 margin) explicitly marked `UNDERPOWERED_DEV_SAMPLE` on small subsets, selective prediction coverage/risk, failure-aware and correctness-conditioned latency percentiles, and token/residency overhead.

## Consequences & Limitations

- Deterministic counterfactual swaps using valid source numbers across clauses (`fix_24_boundary_swapped_numeric_attribution`: swapping `21 years` and `60 days`) expose a measured false-positive boundary (`1/24` fixture FP, `precision=0.8889`, `recall=1.0`), directly confirming why Stage 6B mandates blinded `0/1/2` human review on unresolved/stratified samples prior to final `bench-v1` conclusions.
- Held-out tasks remain completely sealed (`held_out_inference_runs=0`); Stage 6A `stage4d_dev_calibration` (`max_evidence_count=2`) conservatively triggers `recovery_fallback` to `LARGE` when `top_k=4` yields 4 hits (`evidence_count=4 > 2`), which is documented as an explicit calibration scope finding rather than silently relaxed.
