# ADR-0025: Source-grounded dataset, exposure accounting and ordered freeze

Status: Stage 6A review candidate, uncommitted. Date: 2026-12-07.

## Context

Approved D5/D6 require 120 tasks, 48 development and 72 held-out, separated by
document/scenario family and template variant. Section 7 lists eight subtypes;
D6 requires at least 15 held-out cases per major aggregation category without
naming those categories. Existing work already exposed 36 calibration and four
smoke tasks. Their query text, source hashes and original scope cannot be erased
from the development budget or relabeled as new held-out material.

## Decision

Record DATASET_DESIGN.md before authoring. Include all 40 exposed tasks in the
48-task development split and add eight targeted development examples. Fix four
major categories: factual retrieval, numerical/mixed workflows, synthesis, and
safety/evidence. Held-out has 18 cases per category. Development remains uneven
because historical exposure is real. Preserve the four-document smoke corpus
scope, including its previously planted compute-lab instruction.

Version a source corpus and input-only task manifests separately from ground
truth. Annotate independent source anchors, structured facts, arithmetic operand
origins and a bounded expression tree, expected outcome, permitted tools/routes,
answer variations, criteria, rationale and difficulty. Author-side Decimal
arithmetic is checked through a separate existing typed-calculator implementation.
No evaluated-model output supplies a ground-truth answer. No optimal tier label is
invented: approved generation tier combinations are eligible conditional on
correct output; tool authorization remains fixed outside models.

Keep family and template lineage metadata offline. The loader reads no truth or
held-out files by default, strips annotation provenance from runtime documents,
and exposes only query/workflow as request features. Development corpus activation
checks exact membership in the declared dev manifest. It preserves the existing
dev_synthetic corpus kind; benchmark/held-out activation is deferred. There is no
new inference entry point or modification of routing policies.

Use strict schemas, raw-byte SHA-256 manifests and a deterministic static validator.
Validate task IDs, family/template/document isolation, exact original exposure,
citations, facts, arithmetic, label distribution and complexity counts. Quarantine
1,913 normalized historical source/diagnostic literal fingerprints from 171 files
at pinned Stage 5C commit 3cec5c8; these are not extra calibration examples.
Detect exact duplicates and predeclared 0.80 trigram/0.90 containment near duplicates.
Keep inherited within-dev duplicates visible. Reject cross-split matches rather
than adjusting thresholds to pass. A first-candidate overlap caused an entire
held-out policy family to be redesigned before freezing; no model result informed
that revision. Mutation tests recompute hashes to ensure hashes alone cannot mask
structural or label errors.

## Freeze and consequences

`bench/datasets/v1.0.0` is a content-frozen review candidate. The compiler refuses
an existing output directory; CLI integrity-manifest creation refuses to replace
an existing manifest. Raw-byte Git attributes prevent checkout line-ending drift.
The dataset commit must precede final preregistration and bench-v1; only afterward
may held-out inference start. Stage 6A creates neither preregistration nor a tag.

Static validation and author review are authorized creation activities, not blind
model evaluation. Authoring code includes held-out blueprints and is public to
reviewers; this is conventional separation, not cryptographic secrecy. The evaluated
Qwen models have not run these examples. Subsequent routing tuning must use only
the 48 declared development tasks. Difficulty/category/outcome are not features.

The historical dev set is heavily duplicated and weak in synthesis/security.
Independent human semantic adjudication and a later blinded 0/1/2 prose rubric
remain necessary before strong quality claims. Static anchors do not prove full
entailment. New policy mechanisms exceed the current two-rule W1 runtime adapter;
generic runtime/scorer integration, including consistent multi-passage retrieval,
must be developed on dev only and reviewed before preregistration. Dataset labels
are not altered to fit current runtime limitations. This stage reports dataset
validation, not workflow success, routing accuracy or held-out performance.
