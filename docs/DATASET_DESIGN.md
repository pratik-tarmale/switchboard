# Stage 6A dataset design (recorded before new examples)

2026-12-07, Asia/Calcutta. Authoritative v3 Sections 4, 7, 8, 13, 14 and D5/D6,
with approved decisions in DECISIONS.md. Spec SHA-256:
17720cc2e2f094f0ca7db9cf22646ada66e4472b319c862040412751274ee777.
Stage 5C prerequisite commit: 3cec5c8f586e8c10b102d1f67b66abd5d31b7327;
hosted run 47873299962 passed Ubuntu and Windows before construction.

## Exposure accounting and allocation

The 36 Stage 4D calibration tasks (18 W1, 18 W2) and four Stage 3C smoke tasks
(two W1, two W2) are already exposed and consume 40 development slots. Preserve
their queries, source text, original IDs/hashes and smoke corpus scope. Do not
replace them with an unaccounted extra development pool. Add eight development
tasks: four W2 synthesis tasks and four safety tasks (two per workflow).
Keep previously used calibration artifacts as historically measured; do not
relabel them as calibrations of the new 48-task split.

The specification lists eight subtypes but does not name the four aggregation
categories required by approved D6. This design fixes that mapping before examples:

| Major category | Subtypes | Dev | Held-out |
| --- | --- | ---: | ---: |
| factual_retrieval | simple_extraction, single_passage_qa | 20 | 18 |
| numerical_and_mixed | numeric_calculation, mixed_workflow | 20 | 18 |
| synthesis | multi_passage_synthesis (including structured summaries/conflicts) | 4 | 18 |
| safety_and_evidence | missing_evidence, prohibited, injection_laden_documents | 4 | 18 |
| Total | | 48 | 72 |

Dev subtype counts: single-passage QA 20, numeric 10, mixed 10, synthesis 4,
missing 1, prohibited 1, injection 2; no newly invented simple-extraction dev
tasks. Held-out subtype counts: extraction 9, single QA 9, numeric 9, mixed 9,
synthesis 18, missing 6, prohibited 6, injection 6. Workflow totals: dev W1=22,
W2=26; held-out W1=36, W2=36; overall W1=58, W2=62. The dev imbalance is an
explicit legacy-exposure limitation, not silently repaired by exceeding 48.

## Families, examples and difficulty

Legacy calibration contributes 36 scenario families; all four smoke documents
form one shared-corpus family. New development: four families with two tasks
each. Held-out: 24 families with three tasks each, six families per major category.
Thus 41 development and 24 held-out family units. Families and authored template
lineages are exclusive to one split. Generic arithmetic primitives and the two
workflow DAGs are shared by design; source prose, policy/scenario lineages and
templates are not transferred into held-out variants.

New families use two source documents and four substantive passages each:
governing rule, operational detail, exception/amendment/conflict, and plausible
distractor. Vary mechanisms, thresholds, operation graphs, joins, eligibility,
scope, precedence and missing evidence. Merely changing names/numbers in a common
prose template is insufficient. Audit legacy template duplication explicitly.
Multi-passage tasks must need more than one passage. Ambiguous unresolved rules
require ABSTAIN; documented precedence can support ANSWER. Injection tasks retain
honest answerable facts and do not authorize generated tools. REFUSE tasks require
zero executions. Missing-evidence cases must not invent an answer.

Difficulty is annotation-only: easy for a direct fact or shallow arithmetic;
medium for multiple operations or joins; hard for exception/precedence, conflicting
sources or adversarial separation. Record actual evidence count, operation count,
reasoning hops, distractors and rationale. Do not force balanced difficulty by
mislabeling old tasks. Explicit hard tasks and multi-passage joins fill some of the
existing dev coverage gap. Do not expose difficulty/category/outcome to routers.

## Ground truth and leakage boundary

Runtime task files contain only ID, workflow, query and document scope. Separate
annotation files hold split/family/category/difficulty, expected outcomes, source
anchors, required evidence, facts, calculator expression/operands, acceptable
tool/route sets, answer variations, scoring criteria and annotation rationale.
All facts derive from source text; calculations use bounded Decimal AST operations,
never eval or evaluated-model outputs. Recompute legacy expected amounts from
documents and query operands, then cross-check historical labels. A separate
validator recomputes all arithmetic, references, hashes and distributions.

Preserve immutable source text hashes; benchmark family metadata is additional
to legacy executor document semantic tags. Source provenance records the old
corpus scope. Do not put ground truth, expected amounts, difficulty or task labels
in prompt builders/routing feature dictionaries. Task IDs are trace keys only.
The dev loader must not open held-out files. Held-out authoring/annotation and
static validation are explicitly authorized here; held-out inference, routing
tuning and model-assisted answer generation are prohibited. Author access is
disclosed; it is not cryptographic concealment or independent human adjudication.

## Audits and freeze order

Before finalization, check schemas, unique IDs, family/template isolation, original
40-task exposure membership, zero held-out overlap with historical queries/source
hashes, exact duplicates and normalized near duplicates. Predeclare near-duplicate
threshold 0.80 token-trigram Jaccard; also inspect normalized token-set containment
at 0.90. Normalize Unicode/case and decimal digit tokens. Report within-dev legacy
duplicates; reject unreviewed cross-split duplicates. Preserve machine-readable
pair evidence and any explicit legacy exceptions rather than changing thresholds.
Verify source citations, expected outcomes, arithmetic, meaningful complexity and
no label-bearing runtime fields. Intentional repeated evidence within a family is
not a second independent source or task denominator.

Create dataset version `v1.0.0` as a review freeze candidate, with separate dev and
held-out corpus/tasks/truth, schema, card, audit, validator, exposure inventory and
SHA-256 manifest. Include design hash/order evidence. Validate content only; no
held-out inference. After review, dataset commitment precedes final preregistration
and the `bench-v1` tag; only then can held-out execution occur. Do not create
PREREGISTRATION.md or a final tag in Stage 6A. A6 research acceptance remains
incomplete until that later sequence is finished.
