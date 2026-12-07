# ADR-0017: Shared adaptive routing features and cost estimates

**Status:** Proposed for review (Stage 4A, uncommitted)
**Date:** 2026-12-07 (IST)
**Base:** `aadcda46a65510325a28d33efa6d7874cd8756a5` (Stage 3C)

## Context

Specification Sections 3 and 5 require E to select the cheapest model meeting a
predicted quality threshold and F to use the same features at request level.
Stage 3C's four development tasks establish smoke feasibility, not reliable
general-purpose success probabilities. Their scores must not become task-specific
routing rules. Stage 0 provides GPU timings for the pinned Q4_K_M pair at 2048
context; CPU-only P2 remains unmeasured.

## Decision

Implement pure shared primitives in `router/features.py` and `router/cost_model.py`.
They perform no inference, resource probes, file reads, benchmark access or runtime
state mutation. No E/F strategy ID, CLI flag or execution adapter is introduced.
Existing A-D, validators and ResourceGuard remain intact.

### Features and parity

`extract_routing_features` accepts the existing trusted RoutingContext plus bounded
metadata: prompt token estimate, output cap, evidence count, schema field count,
residency regime/observed tiers, escalation permission, and remaining attempt,
escalation and latency budgets (including reserves for later work). Run and step
IDs are discarded. Labels, expected answers, document text and task families have
no input fields. Extra fields, bool-as-int, numeric strings, NaN/Inf, tools,
inconsistent single-slot observations and overflowing context are rejected.

Prompt + output + 64 template tokens must fit the measured 2048 context; output is
bounded to the existing 256-token reserve. Missing prompt size uses the full
remaining context. Unknown residency is `None`, distinct from observed empty.
Complexity is structural: draft/summary, multiple evidence passages or more than
four schema fields imply complex; otherwise simple. This is an explicit untrained
heuristic, not fitted to the four development tasks. Its value is included in
quality-cell matching, not presented as a measured predictor.

E can use the step estimator/selector. F's future adapter can extract the same
features per planned step and use `estimate_request` for each fixed-tier candidate.
That primitive propagates guaranteed residency, sums step costs, reserves possible
fallback paths, and uses a union bound for request quality without assuming
independent step outcomes. It does not choose/execute a request strategy. Features
must share an initial budget and residency. Unknown residency after a possible
single-slot fallback charges a subsequent switch conservatively. The request sum
is conditional on executing the full plan, not expected time to early termination.

### Latency and residency

For each tier:

```
initial_ms = loading_ms + 1000*prompt_tokens/prefill_rate
           + 1000*output_cap/decode_rate + switching_ms + resource_check_ms
expected_ms = initial_ms + P(eligible SMALL failure)*fallback_ms
budget_ms = initial_ms + fallback_ms   # if fallback is enabled
```

`stage0_p1_timings()` explicitly opts into P1, pinned model digests, with these
measured inputs from `bench/results/stage0_summary.json`:

| Component | SMALL | LARGE |
| --- | ---: | ---: |
| R2 median prefill tokens/s | 10767.00 | 2708.29 |
| R2 median decode tokens/s | 186.65 | 52.94 |
| R1 median cold load ms | 1956.02 | 4498.45 |
| R2 median warm load ms | 17.13 | 19.56 |
| R3 median incoming switch load ms | 2719.88 | 4707.97 |

Summary SHA-256:
`ef5490a284beb1b38d5bd2c28786a036bd53cf7596389f73539b8ca23033afe0`.
The Stage 0 report's observed maximum HTTP unload, 42.9 ms, is a conservative
shared unload estimate. Switching **replaces** cold loading with R3 incoming load;
unload is charged separately. No R3 total wall time or artificial 750 ms settle
sleep is added. Warm reuse retains measured warm load overhead. P1-B does not
charge eviction and retains previously observed co-resident tiers. Unknown P1-A
residency charges switch/load; unknown P1-B residency charges cold load.

Stage 0 did not measure ResourceGuard. The default **assumption** is 100 ms per
check, charged twice for a pre/post-eviction transition. Stage 1D single checks
were 39.12-65.87 ms; its dual checks were 88.66-116.30 ms total. This policy value
is neither a Stage 0 measurement nor a hard upper bound. Setting it to `None`
makes latency unavailable and prevents selection. Missing timing cells also
remain unavailable; digest mismatch/duplicate cells/invalid rates are errors.
The supported throughput range is 0.01-1,000,000 tokens/s to avoid unstable
division by subnormal values. Each estimate includes its assumptions and source.

Decode uses the cap, not a fitted output prediction; no cache speedup is assumed.
Transport, validation, routing, deterministic tool and checkpoint costs remain
unmodelled. These predictions are not calibrated end-to-end wall-time benchmarks.
Median timing estimates and full fallback scenarios do not guarantee deadlines.
Extrapolation within 2048 context beyond Stage 0's observed 169-1760 input and
96-160 generated token range is an explicit limitation. Desktop/GPU drift, model
changes, longer generation and repeated-prompt caching require later calibration.

### Quality and uncertainty

No production success cells are populated in Stage 4A. Callers may supply bounded
counts from independent development tasks by step kind, structural complexity and
tier, with explicit maximum context/output/evidence/schema coverage and provenance.
Repeated timings for one task must not be counted as independent quality samples.
Only trusted development calibration may be supplied; these primitives cannot
verify caller provenance or independence. Held-out results must never be used.
Counts distinguish successes, eligible validation failures and other outcomes.

Use the empirical fraction and a Wilson 95% marginal interval. Missing or out-of-
scope cells produce `mean=None, lower=0, upper=1`, with no automatic LARGE success
assumption. Selection requires the success lower bound to meet the configurable
threshold (default 0.8, a provisional policy choice, not a preregistered result),
and sufficient budget; then minimizes expected latency with deterministic SMALL
tie-breaking. If no tier qualifies, return `selected_tier=None` with both estimates.
The future runtime must map that result to an appropriate outcome; it must not
silently lower the quality threshold.

For SMALL fallback quality:

```
P(success) = P(initial success)
           + P(eligible failure)*P(LARGE success | eligible SMALL failure)
```

Conditional LARGE calibration is separate from ordinary LARGE accuracy to avoid
selection bias. Missing conditional evidence gets no extra lower-bound quality
credit. Missing eligible-failure probability charges the entire fallback latency.
Composition uses monotone interval arithmetic; these are uncertainty indicators,
not simultaneous 95% confidence guarantees or a non-inferiority test.

Fallback is enabled only for SMALL with explicit policy permission, at least two
unreserved attempts and an escalation remaining. Only the approved validator
failure categories may contribute to the eligible-failure count; refusal,
abstention, integrity and infrastructure failures belong to other outcomes.
The runtime's existing category checks remain authoritative. Budget checks reserve
the whole fallback path. Predictions never authorize skipping a live resource
guard or overriding a timeout, refusal or abstention.

## Validation and limits

Deterministic offline regressions compare timing constants with preserved Stage 0
evidence and exercise component accounting, warm/cold/switch/coexistence, unknowns,
conditional fallback, quality thresholds, uncertainty, budget reserves, input
validation, label rejection, serialization, determinism and shared request costs.
Synthetic unit-test calibration counts are explicitly not measured data.

Stage 4A adds no dependencies. Full E/F strategies, live adaptive calibration,
held-out benchmarking, break-even experiments, checkpointing and CI hosting remain
future work. No improvement in benchmark quality or latency is claimed.
