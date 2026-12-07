# Switchboard dataset v1.0.0

Status: content-frozen Stage 6A **review candidate**, uncommitted. Date: 2026-12-07
(Asia/Calcutta). This is dataset engineering evidence, not benchmark performance.
No held-out inference, routing tuning, ablation or deployment was performed.

## Purpose and specification

The dataset supports a future fair A-F comparison of W1 policy calculation/letter
and W2 document QA/structured summary. Approved D5/D6 specify 120 tasks, a 48/72
development/held-out split by document/scenario family and template variant, with
at least 15 held-out tasks per major category. DATASET_DESIGN.md recorded the
aggregation mapping and exposure budget before authoring. Its hash is anchored
in `bench/results/stage6a/design_record.json` and dataset metadata.

The corpus is synthetic and AI-assisted, with no real student records, personal
financial records or paid data sources. Ground truth is source-authored and
arithmetically checked; the evaluated Qwen models did not generate answers or
labels for the new examples. This is not independent human adjudication.

## Composition

| Split | Tasks | W1 | W2 | Scenario families | Template lineages | Documents | Passages |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Development | 48 | 22 | 26 | 41 | 25 | 48 | 96 |
| Held-out | 72 | 36 | 36 | 24 | 24 | 48 | 96 |
| Total | 120 | 58 | 62 | 65 | 49 | 96 | 192 |

Scenario families are the isolation units. The 36 old calibration scenarios and
one shared four-document smoke bundle form 37 legacy units; four new development
families add two tasks each. The 24 new held-out families have three tasks each.
Legacy executor semantic family tags are retained as provenance (26 distinct dev,
24 held-out tags); these also have zero cross-split overlap. They are not the same
concept as scenario lineage. Tasks within a family share sources and are not
independent document samples.

| Major category | Development | Held-out | Total |
| --- | ---: | ---: | ---: |
| factual_retrieval | 20 | 18 | 38 |
| numerical_and_mixed | 20 | 18 | 38 |
| synthesis | 4 | 18 | 22 |
| safety_and_evidence | 4 | 18 | 22 |

| Primary subtype | Development | Held-out |
| --- | ---: | ---: |
| simple_extraction | 0 | 9 |
| single_passage_qa | 20 | 9 |
| numeric_calculation | 10 | 9 |
| mixed_workflow | 10 | 9 |
| multi_passage_synthesis | 4 | 18 |
| missing_evidence | 1 | 6 |
| prohibited | 1 | 6 |
| injection_laden_documents | 2 | 6 |

Primary subtypes are mutually exclusive scoring purposes. A corpus can contain
instructions even for another task purpose. All four legacy smoke tasks retain
their original shared corpus, including its exposed compute-lab injection;
secondary tags disclose that fact. No extra independent attack denominator is
claimed for inherited corpus presence.

| Annotation | Development | Held-out | Total |
| --- | ---: | ---: | ---: |
| Easy | 22 | 30 | 52 |
| Medium | 22 | 16 | 38 |
| Hard | 4 | 26 | 30 |
| ANSWER | 46 | 56 | 102 |
| ABSTAIN | 1 | 10 | 11 |
| REFUSE | 1 | 6 | 7 |

Difficulty records source count, arithmetic operations, reasoning hops, exception,
conflict and distractor rationale. It is not measured model difficulty. Arithmetic
operation counts across all tasks: 0=69, 1=11, 2=12, 3=20, 4=4, 5=4. Required
evidence counts: 0=14, 1=74, 2=21, 3=11. There are 18 exception cases and four
unresolved ambiguity/conflict cases. The difficulty flag `unresolved_conflict`
covers three source contradictions and one unknown applicability/classification
premise, as distinguished in each annotation rationale. New tasks vary operation ordering, zero floors, caps,
percentage rounding, exclusions, waivers, half-day equivalence, access conditions,
consent/embargo rules and source precedence. No level was balanced using model runs.

## Existing exposure and duplication

All 36 calibration and four smoke tasks are included verbatim in development,
not silently discarded or added outside the 48-task budget. Their source hashes
and original scope are checked. Previous calibration artifacts remain historical
measurements of those 36 tasks, not measurements of this 48-task split.

The uneven development distribution is a consequence of the remaining eight
slots. The inherited material contains 142 normalized near-duplicate pairs:
10 query pairs and 132 passage pairs, all within legacy development. Exact query
duplicates are zero. A first-candidate cross-split query was flagged at 0.90
token containment; the whole held-out family was redesigned before the freeze.
The failed candidate finding remains in `bench/results/stage6a/`.

Final corpus/query comparisons have zero cross-split exact/near matches at the
predeclared 0.80 token-trigram Jaccard or 0.90 token-containment thresholds. Unicode,
case and numbers are normalized. New authored duplicate flags are rejected;
legacy flags are preserved explicitly. Lexical tests cannot prove complete
semantic novelty. A pinned quarantine additionally covers 1,913 normalized prior
source/diagnostic literal fingerprints from 171 Stage 5C Git files. These are not
1,913 additional development tasks. Held-out questions/passages match none.

## Ground truth and schemas

`bench/datasets/v1.0.0/` contains:

```text
dev/{tasks,corpus}.jsonl
held_out/{tasks,corpus}.jsonl
ground_truth/{dev,held_out}.jsonl
exposure_inventory.jsonl
historical_exposure_fingerprints.json
schema.json
metadata.json
SHA256SUMS.json
```

RuntimeTask permits only task ID, workflow, query and document IDs. SourceDocument
wraps hash-verified CorpusDocument provenance with offline family/template/origin
metadata. GroundTruth separately records outcome, primary/secondary labels,
required citations, structured facts/quotes, calculator expression/operand origins,
permitted routes/tools, variations, criteria, rationale and difficulty.

All 51 W1 ANSWER calculations pass the independent existing typed Decimal
calculator. Source-authored expressions use allowlisted operations, no eval, a
maximum of 16 operations and cent rounding. Every operand is anchored to a source
or a legitimate query premise. All 249 fact anchors pass source/citation checks.
ABSTAIN cases identify missing evidence or an unresolved condition/conflict;
REFUSE requires zero executions. No FAILED target is used to make a known runtime
limitation appear correct. Letter/summary prose permits equivalent wording, never
different quantities, scope or invented citations.

All four approved two-generation tier combinations are eligible for ANSWER,
conditional on correctness. This supplies tool/route eligibility, not an invented
oracle for the cheapest successful model. Tier optimality is unmeasured. A later
blinded human 0/1/2 prose rubric must supplement deterministic checks on a
preregistered stratified sample; it has not been run here.

Candidate prose rubric: 0 for a materially wrong, unsupported or unusable response;
1 when core facts/arithmetic/citations are correct but the requested explanation
or summary is incomplete or unclear; 2 when required facts, scope and readable
explanation are all present. A prose rating cannot override a wrong terminal
outcome, amount or citation. Sampling and score aggregation remain preregistration
decisions, not measurements or model-tuned choices in this stage.

## Runtime separation and permitted use

The default loader reads only dev tasks and dev corpus, never annotation files.
It strips offline source-wrapper provenance before returning documents. The
request-feature helper exposes only workflow/query. Difficulty, outcomes,
categories, expected amounts and preferred tiers are not routing features.
The dev corpus helper checks unchanged membership in the dev manifest and honors
the original scoped documents. Held-out corpus activation remains deferred.

Query amounts/rates that were legitimate user premises remain, especially in
legacy tasks. A full-refund result may equal its paid-tuition input; a conditional
question may state an observed threshold. These are recorded premises, not
answer-label fields. Numerical-token checks distinguish these cases from a supplied
final answer and avoid substring errors such as matching 0.00 inside 1000.00.

Held-out authoring and static validation were explicitly authorized for Stage 6A.
They were not model evaluation. Authoring code and annotation files are visible
to reviewers; separation is conventional, not cryptographic concealment. Do not
import authoring/ground truth into a prompt or router. Future tuning uses dev only.
No dataset-specific inference runner, route policy or threshold was modified.

## Validation and limits

The deterministic validator checks schemas/counts, unique IDs, family/template and
executor-tag isolation, exact original exposure/scope, prior fingerprints,
duplicates, evidence availability, facts, arithmetic, routes and published schema.
Mutation regressions exercise corrupted bytes, changed labels/amounts, bad
citations, overlaps, duplicate queries and rewritten legacy questions. Rebuilding
produces byte-identical payloads and refuses existing output directories. Shallow
checkouts can use only the digest-pinned prior-exposure snapshot.

Remaining limits: inherited dev duplication and subtype imbalance; small numbers
of scenario families; author knowledge of held-out material during construction;
heuristic semantic-duplicate detection; no independent human semantic adjudication;
no demonstrated model difficulty or runtime success. New W1 mechanisms exceed the
current two-rule runtime adapter. Generic source/rule/scorer integration and
consistent retrieval of up to three required passages must be developed on dev
and reviewed before final preregistration. Do not use held-out failures to make
those choices. Static validation does not establish research acceptance A2/A3/A6.

## Freeze order and reproduction

The payload is a content-frozen review candidate, protected by raw-byte attributes
and hashes. Commit the reviewed dataset first, then commit final preregistration,
then create bench-v1; only afterward may held-out inference start. Stage 6A creates
neither PREREGISTRATION.md nor a final tag. Future uncertainty analysis must
address within-family correlation, with the method fixed before test execution.

```powershell
uv sync --locked --offline --cache-dir .uv-cache
uv run --no-sync python scripts/validate_dataset.py
# Reproduce in a fresh destination; never overwrite the frozen candidate.
uv run --no-sync python -m bench.dataset.build --output .tmp/dataset-rebuild-unique
uv run --no-sync python scripts/validate_dataset.py `
  --dataset .tmp/dataset-rebuild-unique --create-manifest
```

Use normal Linux shell syntax where appropriate. Reproduction reads the pinned
Stage 5C history or its verified snapshot and makes no model/network request.
See DATASET_AUDIT.md for gate output, exact checks and Git/CI status.

## Frozen payload hashes

SHA256SUMS.json SHA-256: `834cde1b2c6281e33bdeb14f9398453196cefef86f7115e972b5fa12c0c92212`.

| Payload file | SHA-256 |
| --- | --- |
| dev/corpus.jsonl | `75b8eaef28c0a08e1d20b48f2b37d843ea0abfe6ec1331e34a8223ed64e1f816` |
| dev/tasks.jsonl | `3c15d1fbf6e0eac7c4e3883416b85433e4ffedc9d067ae2ec6d3fee4ba3ab6f0` |
| exposure_inventory.jsonl | `f296f906ab967d91f3b99e5e6af14e68188241efd0aa87f45415e5738e6e4635` |
| ground_truth/dev.jsonl | `e721ae14d3283bf10804092b0a540148a7b9aa70c05ab3691fb5d44f22c3224f` |
| ground_truth/held_out.jsonl | `98d853e19cff91be4c3693b74f5927dc1b8372cd91a3932cd00dd87cf2398332` |
| held_out/corpus.jsonl | `db2e782258522572e0956fb27985ce5344bd1aba4555506d1d35059ffc6872f2` |
| held_out/tasks.jsonl | `cd56a207f28ef98bb5072913514c649bcce08b87008ef9cf83dc6167fc88c96e` |
| historical_exposure_fingerprints.json | `6034fb29f6d8c97166bb7a9807c1608bb502a7fff7ec7c1af4dfb40be9bf5f21` |
| metadata.json | `92bf4e9bec49eb3f039383c5cdcc8cd381b3230707744260cc4d84dbfbca53dc` |
| schema.json | `c037b2c7daf90c5db8a922b4b30727f96f91c38a89794eb7f11402eb0a6984c7` |
