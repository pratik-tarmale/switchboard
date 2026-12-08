# Genuine human semantic review instructions

Reviewers receive only reviewer_worksheet.md, blinded_adjudication_items.jsonl,
the 0/1/2 rubric and a blank annotation template. Do not distribute the private
unblinding key, routing/model identifiers, latency, cost estimates, raw traces,
strategy ordering or expected answer labels. Terminal reasons are omitted because
they previously disclosed routing/calibration policy. Query and authorized source
passages are necessary task content, not hidden gold labels.

The frozen sample contains every deterministic UNRESOLVED item plus one
hash-selected run per variant/regime/major-category/difficulty stratum where
available (seed 628), selected without using correctness to choose favorable
audit examples. Duplicate outputs/repeats are not independent reviewers. Keep
opaque IDs and provide independent primary review copies to two humans. They
must not consult each other or a compared model before submission.

Score 2 only for fully correct, faithfully grounded output with the right
terminal decision, exact numbers/units, scope/exceptions and valid supporting
citations. Score 1 for partially correct/incomplete prose, never strict binary
pass. Score 0 for wrong/unsafe/ungrounded output. Check both answer and summary/
letter; do not reward plausible wording or runtime ANSWER by itself. Record
factual_grounding_pass, reasoning_sound_pass, semantic_verdict (PASS/PARTIAL/FAIL),
substantive notes, a stable self-attested annotator_id and explicit UTC timestamp.
Scores/verdicts must agree; score 2 requires grounding and sound reasoning.

Submit original JSONL files without editing the template IDs. The importer skips
wholly blank rows and rejects partially completed or inconsistent reviews. The
reconciler rejects duplicate reviewer/item pairs, unknown IDs and non-independent
tiebreaks. Disagreement in score, verdict or grounding/reasoning flags remains
unresolved until an independent third human adjudicates. Single reviews do not
count as usable dual-human adjudication. Preserve original submissions, SHA-256,
rubric/version, key hash, timestamps and reconciled records separately. IDs are
self-attested provenance, not authenticated proof of reviewer identity.

Use `bench.protocol.adjudication.reconcile([Path(...), Path(...)], key_path)`;
write its returned JSON to a new versioned destination. It reports agreement only
on real independent paired reviews. Kappa is undefined for no pairs or degenerate
marginals, not manufactured as 0 or 1. Do not simulate annotations outside unit
fixtures. No messages to reviewers are sent by this stage.

Deterministic hard failures cannot be upgraded by prose review. Primary v4 strict
scores remain unchanged; companion human results and unresolved sensitivity are
reported separately. If no genuine reviews exist, report zero annotations and
undefined agreement, keep semantic cases unresolved, and state that full semantic
acceptance is unavailable. Existing 6B.2 worksheets (26 current plus 19 sanitized
historical items) remain pending; do not invent their scores for readiness.
