# ADR-0014: Unified Stage 2 Workflow Runner, CLI, and Uniform Structured JSON Generation

**Status:** Proposed (Stage 2F)  
**Date:** 2026-12-06

## Context
Stages 2D (`W1`) and 2E (`W2`) initially lived as two largely parallel orchestration wrappers (`W1WorkflowRunner`/`build_w1_prompt_builder`/`summarize_w1_run` and `W2WorkflowRunner`/`build_w2_prompt_builder`/`summarize_w2_run`), creating unnecessary duplication. Simultaneously, live runs without Ollama's native `format: "json"` parameter (`stage2d_w1_summary_20261206T080946Z.json` and `stage2e_w2_summary_20261206T083015Z.json`) showed `qwen2.5:1.5b-instruct-q4_K_M` (`SMALL`) failing `2/2` W1 extraction runs and `2/2` W2 Q&A runs with `[schema_error] MALFORMED_JSON_OBJECT` purely because it wrapped JSON objects inside Markdown ```` ```json ```` code fences, before downstream numeric calculation or validation could even be evaluated.

## Decision
1. **Unified Stage 2 Pipeline & Minimal CLI (`src/switchboard/runtime/pipeline.py`, `src/switchboard/cli.py`):**
   - Consolidate W1 and W2 execution into a declarative `WorkflowProfile` registry (`WORKFLOW_PROFILES`) and unified entry points `SwitchboardWorkflowRunner`, `execute_workflow`, `build_workflow_prompt_builder`, and `summarize_workflow_run`.
   - Keep `W1WorkflowRunner`, `W2WorkflowRunner`, `build_w1_prompt_builder`, `build_w2_prompt_builder`, `summarize_w1_run`, and `summarize_w2_run` as thin delegation shims so domain rules (`W1ToolRunner`, `W2ToolRunner`, `derive_trusted_w1_calculation`) remain cleanly separated with zero duplicated state-machine or budget plumbing.
   - Provide a minimal CLI (`python -m switchboard run --workflow W1|W2 ...`) exposing `--tier`, `--regime P1-A|P1-B`, `--format json|none`, `--mock`, `--deny-policy`, `--max-steps`, `--max-attempts`, and `--output-json`, backed by `OllamaExecutor` (with integrated `ResourceGuard` defaults) or `MockExecutor`.

2. **Uniform Adoption of Ollama Native `format="json"` (`InferenceConfig.response_format="json"`):**
   - Extend `InferenceConfig` (`src/switchboard/contracts.py`) with `response_format: Literal["json"] | dict[str, Any] | None` (up to `4096`-byte no-NaN JSON schema) and forward it as Ollama `/api/generate` payload `"format"` in `build_generate_payload`.
   - Evaluate `response_format="json"` on 12 matched W1/W2 development runs (`stage2f_structured_json_summary_20261206T091713Z.json`) across both approved models without altering strict validators (`parse_strict_json_object` remains strict against fences/prose/duplicate keys):
     - Eliminated `100%` of Markdown code-fence failures (`SMALL` progressed through `extract_thresholds` + deterministic `calculate_amount` on `3/3` W1 tasks, yielding `1/3` W1 `ANSWER`, `1/1` W1 `ABSTAIN`, and surfacing genuine downstream `SMALL` reasoning/type errors on the remaining tasks).
     - Preserved `100%` of `LARGE` accuracy (`5/5` execution tasks `ANSWER`, `1/1` `ABSTAIN`, `0` failures).
   - Default `response_format="json"` uniformly across all W1/W2 runners, the CLI, and future Stage 3 strategies (`A–F`) without silent post-processing repairs.

## Consequences
- Zero duplicated W1/W2 pipeline boilerplate; budgets (`num_ctx=2048`, `256` generation reserve, `64` template reserve, `num_predict=192`) and telemetry (`collect_step_telemetry`) are uniform across workflows.
- `response_format="json"` removes superficial Markdown formatting noise while preserving strict Pydantic validation and factual/numeric failure signals needed for Stage 3 routing experiments (`Strategies A–F`).
- Pre-JSON failures in `stage2d_*` and `stage2e_*` remain untouched and preserved alongside `stage2f_*`.
