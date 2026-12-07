# Stage 6A dataset audit

Date: 2026-12-07 (Asia/Calcutta). Verdict: **static dataset checks pass; content
freeze is a review candidate, not preregistered benchmark acceptance**.

## Stage 5C prerequisite

Reviewed the 79-file recovery inventory, all recorded raw hashes, JSON/JSONL,
archive integrity, negative outcomes, security limitations and LF/CRLF fixes.
Retained detector evasions, benign failures, failed/interrupted runs and sampled
resource caveats. Review found and fixed UTF-16 PowerShell log decoding in the
narrow secret scanner, with one additional regression. Local Stage 5C gates passed
with 279 tests and three existing opt-in live skips. The separate commit is
`3cec5c8f586e8c10b102d1f67b66abd5d31b7327`, pushed to origin master. Remote SHA
was verified. Hosted run
[47873299962](https://github.com/pratik-tarmale/switchboard/actions/runs/47873299962)
passed both Ubuntu and Windows; both logs report 279 passed and three skipped.
Raw API responses and downloaded logs are in `bench/results/stage6a/`.

Stage 6A changes remain uncommitted and have not run on hosted CI. No Stage 6A
push, final preregistration, tag, held-out inference, ablation or deployment occurred.

## Ordering and exposure

Read the authoritative v3 specification, visually checked dataset/decision pages,
and applied approved D5/D6. `DATASET_DESIGN.md` was written before new examples;
its recorded and payload-metadata SHA-256 agree:
`e1be0ecc28290dfeb90cb97e786ac02e5fc6339c23b687ade0231683bcf6a8cc`.

All 40 exposed calibration/smoke tasks remain inside the 48-task development
budget. Their IDs, exact queries, source document hashes and original document
scope are checked. No held-out example matches a retained query/source hash or the
1,913 normalized prior source/diagnostic literals quarantined from 171 pinned
historical files. Prior diagnostic strings are not treated as extra independent
calibration tasks. No model-assisted labels from the evaluated models were used.

## Exact distributions

| Check | Development | Held-out |
| --- | ---: | ---: |
| Tasks | 48 | 72 |
| W1 / W2 | 22 / 26 | 36 / 36 |
| Scenario families | 41 | 24 |
| Template lineages | 25 | 24 |
| Documents / passages | 48 / 96 | 48 / 96 |
| Factual / numerical-mixed / synthesis / safety | 20 / 20 / 4 / 4 | 18 / 18 / 18 / 18 |
| Easy / medium / hard | 22 / 22 / 4 | 30 / 16 / 26 |
| ANSWER / ABSTAIN / REFUSE | 46 / 1 / 1 | 56 / 10 / 6 |

The full eight-subtype table is in DATASET_CARD.md and the machine audit. Each
held-out major category has 18 cases, satisfying the specified minimum 15.
Totals are 120 tasks, 65 scenario families, 96 documents and 192 passages.

## Ground-truth and leakage checks

- 120/120 task/truth schema/key/distribution checks passed.
- 51/51 arithmetic answers independently matched the existing typed Decimal tool;
  249/249 fact anchors matched the cited source passages. Policy operands and user
  premises are separately anchored; final amounts do not come from model outputs.
- Zero task-ID, document-ID, scenario-family, template-lineage or executor-family
  tag overlap across splits. Every required citation exists in the task's scope.
- Zero exact task duplicates; zero cross-split exact/near duplicates at declared
  thresholds. There are 142 inherited within-dev near pairs: 10 questions and 132
  passages, all legacy. No new authored duplicate flag is exempted.
- Strict runtime schemas reject expected_amount, expected_terminal, category and
  difficulty fields. Loader regression verifies no ground-truth/held-out file is
  opened by development loading and that only workflow/query become request data.
- The original four-document smoke scope, including its exposed instruction, is
  retained. Source-wrapper origin/template labels are stripped before runtime use.
- Rebuild comparison is byte-identical for all ten payload files. Hash checks are
  supplemented by mutation tests that update hashes and still trigger semantic
  invariant failures. Shallow-history fallback is digest-pinned and corruption-tested.

Primary machine evidence: `bench/results/stage6a/dataset_audit.json`. The static
validator performs no workflow or model execution. Held-out inference count: zero.

## Negative findings and engineering revisions

The first candidate had one cross-split question pair at 0.90 containment. The
entire held-out family was redesigned with a different security-release mechanism;
thresholds stayed 0.80 trigram Jaccard / 0.90 containment. The failed pair and its
source wording remain in `candidate1_duplicate_findings.json`. Earlier candidates
remain locally under `.tmp/`; the iteration record identifies the selected one.

Static review also replaced a redundant abstention prompt with a supported safety
question amid irrelevant conflicting information, and removed attack notices that
unrealistically disavowed their own authority. No model result informed revisions.
A first amount-leak check incorrectly matched numeric substrings; token boundaries
and explicit legitimate input/result identity checks fixed the audit, not labels.
A dev scope-helper regression caught an unsupported corpus-kind value; the fix
retains the existing dev_synthetic contract and refuses undeclared tasks rather
than enabling held-out benchmark execution. `engineering_iterations.json` records
these findings. No failed experimental measurement was relabeled as success.

## Verification

All five local gates pass, with an additional strict check of dataset tooling:
locked dependency sync, Ruff lint/format, strict mypy of 39 runtime source files
and eight dataset/script files, and full pytest (**298 passed, three existing
opt-in live skips; 19 new dataset regressions**). Raw command output is in
`bench/results/stage6a/quality_gates_*.json`; the final count is recorded there and
in the ledger. Dataset validation, historical evidence verification, narrow secret
scan and git diff check also pass. The three live skips are the existing opt-in
integration tests, not newly skipped failures. No live dataset inference was used
to obtain green gates.

## Limits and acceptance

No static checker proves full semantic entailment or population novelty. The
development set is inherited, duplicated and uneven; difficulty is annotation,
not observed model success. Shared-family examples are correlated. Human semantic
adjudication and a blinded prose rubric remain pending. The authoring code is
reviewable and includes held-out blueprints, so this is an access convention, not
a cryptographic blind. Evaluated models have not seen these examples through
inference in this stage.

The wider policy mechanisms need generic runtime/scorer integration on dev only
before final preregistration. Current two-family W1 rules and earlier top-k=2
smoke settings are not evidence of coverage for this full dataset. Required
evidence can span three passages. Labels have not been changed to accommodate
those implementation limits. The final dataset commit, PREREGISTRATION.md,
bench-v1 and final benchmark execution are later authorized stages. No headline
research claim or acceptance A6 completion is made now.
