# ADR-0011: Typed W1/W2 Validators, Strict JSON Parsing, and Context Packing

**Status:** Proposed (Stage 2C)  
**Date:** 2026-12-06

## Context
Stage 2A defined `SequentialWorkflowRuntime` and `StepValidator`, while Stage 2B introduced read-only BM25 retrieval (`RetrievalResult`) with `passage_hash` and `citation_id` provenance. Before executing live workflows or multi-strategy routing comparisons (`A–F`), Switchboard requires strict deterministic validators that parse untrusted LLM JSON safely, separate schema validity from citation validity and factual/numerical support, prevent model-generated tool/workflow overrides, and pack retrieved passages strictly inside `num_ctx = 2048`.

## Decision
1. **Strict Bounded JSON Parsing (`src/switchboard/validators/json_parser.py`):**
   - `parse_strict_json_object` restricts input to standalone JSON objects `<= 16,384` bytes, nesting depth `<= 8`, `<= 64` collection items, rejects duplicate object keys (`object_pairs_hook`), and rejects `NaN`, `Infinity`, and `-Infinity` (`parse_constant`).
2. **Typed Workflow Schemas & Separated Verification (`src/switchboard/validators/workflow_validators.py`):**
   - Define `StrictContractModel` output contracts (`W1ThresholdExtractionOutput`, `W1DraftLetterOutput`, `W2QAAnswerOutput`, `W2StructuredSummaryOutput`) with `extra="forbid"`, preventing model outputs from injecting unauthorized tool/workflow fields.
   - `SwitchboardStepValidator` checks citation existence against retrieved hits, verifies SHA-256 `passage_hash` values against passage text, checks `extracted_parameters` / `calculator_request` operands against numbers supported by cited evidence + query, recomputes `safe_calculate(...)` independently on `calculate_amount`, verifies W1 `draft_letter` `final_amount` and prose numbers against calculator results, and requires both numerical consistency and lexical content overlap on W2 `answer_with_citations` and `structured_summary`.
   - `DetailedValidationReport` preserves explicit distinction between `schema_valid`, `citation_valid`, `factually_supported`, `numerical_consistent`, `EVIDENCE_MISSING` (`ABSTAIN`), and `POLICY_DENIED` (`REFUSE`).
3. **Deterministic Context Packing for `num_ctx = 2048` (`src/switchboard/validators/context_packer.py`):**
   - `ContextPacker` reserves `256` generation tokens (`prompt_token_budget = 1792`), wraps retrieved hits as `[UNTRUSTED_EVIDENCE ...]` data blocks with escaped closing delimiters, packs hits greedily in deterministic BM25 rank order without slicing passage integrity, and fails safely if base query/upstream content exceeds budget.

## Consequences
- Every W1 and W2 step is validated deterministically offline without LLM-as-judge or external dependencies, and valid citations alone cannot pass unsupported numerical or off-topic factual claims.
- Adaptive routing strategies, live Ollama workflow execution, SQLite checkpointing, and the final frozen benchmark dataset remain out of scope for Stage 2C.
