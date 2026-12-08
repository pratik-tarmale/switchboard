# ADR-0028: Explicit prompt-support fallback and reproducible scoring recovery

Status: Implemented for development review; Stage 6B.2 uncommitted.
Date: 2026-12-08 (Asia/Calcutta).

Stage 6B.1 is pushed at a2c8bfe94206798ef593b2b5ea6fdd1e2e42b3b3.
Its original E/E_noesc prompt-support failures and F's 10/12 abstentions per
regime remain negative findings. F must decide before downstream output exists;
its feature estimates cannot equal E's later observed prompts. Equal support
rules and uncertainty assumptions do not imply identical routing decisions.

The interrupted implementation was preserved as a patch and untracked-test
snapshot under bench/results/stage6b2/recovery before corrective edits.
No Stage 6B or 6B.1 raw evidence is rewritten.

Keep original policies as the default. The new
`allow_within_ctx_prompt_fallback=True` is an explicit experimental extension
of LARGE fallback shared by E, E_noesc and F. Only prompt length may exceed
the observed sample maximum; LARGE calibration must still cover step kind,
complexity, evidence count, output cap and schema size. RoutingFeatures enforces
the 2048 context envelope. Beyond prompt support, empirical probabilities remain
unknown ([0,1], n=0), never borrowed or extrapolated. Choosing LARGE is a policy
action without a quality guarantee. Strict abstaining modes never use this path.
Execution PolicyGate, ResourceGuard, context packing, numerical/citation/schema
validators, retry limits and latency budgets remain active. Statistical quality
uncertainty is distinct from those execution protections.

F previews future step-specific prompts with completed dependencies only, plus
an output-cap approximation for missing upstream generations. This is causal,
but clipping to the context envelope does not prove an upper bound. Later actual
prompts remain packed and checked. No future output, labels, task identifiers or
expected answers are routing features. Latency prediction errors must be reported.

Historical evaluators v1 and v2 are selectable explicitly. A v3 scoring path
requires exact named W1 parameter-slot binding and rejects absent or conflicting
slots even if the expected numbers occur elsewhere in prose. Frozen truth is
unchanged. Runtime percentage values retain the 0..100 convention: 0.90 cannot
silently substitute for source 90%. General count/rate aliases and comma parsing
are supported, with conflicting aliases rejected and missing parameters never
invented. Human imports reject partial/inconsistent labels and duplicate reviewers;
new blinded exports omit terminal reasons that could disclose routing policies.

Before the sole final panel, the runner writes immutable acceptance criteria and
source hashes. Reuse the same 12 development tasks, five strategies and two
residency regimes, with one repeat (120 cells). Start every cell with approved
models unloaded, include cold loads in request latency, and rotate strategy order.
This removes inherited warmth across strategies but changes the timing protocol
from 6B.1; absolute before/after latency is not a controlled treatment effect.
No retry to improve results, no held-out inference, no paid APIs or freeze tag.
Report correctness, selective risk, matched-correct latency, usage, prediction
errors and family dependence. Superiority is not an acceptance criterion.
Human semantic review, three timing repeats and confirmatory power remain unmet.

## Observed consequences

The sole 120-cell panel produced 70 PASS, 38 FAIL and 12 UNRESOLVED, with zero
infrastructure failures. E scores 5/12 per regime, F 7/12 and B 9/12; this is a
preserved negative adaptive result. E/E_noesc retain two structural-calibration
abstentions per regime and F three. Shared support rules therefore remove silent
prompt extrapolation without claiming complete development coverage. No model
calls were repeated to improve this finding. All 18 answered W1 records also
match every named passage/query operand in a separate independent audit.

Historical v1/v2 reproduction passes at original commits; v3 changes zero old
verdicts/failure-mode sets. Local final gates pass (312 tests, 3 opt-in skips).
Twenty-six new worksheet items and sanitized copies of the original nineteen
remain unannotated. Calibration coverage, genuine human review and confirmatory
timing/statistics are still unmet; no preregistration or held-out run is authorized
by this development result.
