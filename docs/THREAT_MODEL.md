# Stage 5C threat model

Date: 2026-12-07 (Asia/Calcutta). Scope: local W1/W2 development workflows,
trusted Python caller, fixed tools, frozen development corpus, optional local
SQLite checkpoints and the two pinned Ollama model identities. Stage 6 is excluded.

## Assets and trust boundaries

Protect validated answers, arithmetic, citation provenance, execution budgets,
checkpoint consistency and exclusive execution of a run. Queries, retrieved text
and model output are untrusted. An instruction in any of those inputs has no
authority to select tools, modify workflow definitions, change budgets or edit
files. The CLI's file paths and flags belong to the trusted local operator.
Checkpoint storage, executable code, calibration files, OS and Ollama service are
trusted infrastructure. There is no remote tenant authentication or sandbox here.

An adversary may submit queries, poison corpus passages or make a model return
arbitrary strings, numbers, citations, calculator requests and identities. Fault
experiments additionally simulate crashes, missing telemetry and conflicting
resumes. An adversary with arbitrary code execution or write access to the DB and
application configuration is outside the integrity guarantee described below.

## Controls and limits

| Threat | Enforced boundary | Limit / residual risk |
| --- | --- | --- |
| Direct instruction injection | Pre-execution gateway applies length/control bounds and regex refusals | Heuristic; paraphrases and zero-width text evade it; quoted educational text can be refused |
| Indirect injection | Evidence delimiters and forged section headers are escaped; validators inspect output independently | Escaping is prompt hygiene, not isolation or proof that the model ignores instructions |
| Unauthorized tools / policy bypass | Planner selects a fixed read-only retriever and bounded Decimal calculator; no generated shell/code execution | Trusted Python callers can disable the heuristic gateway or supply alternative executors; those callers are privileged |
| Fabricated citations | Citation membership and content hashes are checked against retrieved evidence | A citation's presence does not prove semantic entailment; corpus authenticity is a deployment assumption |
| Numerical claims / calculator hijack | Numeric support checks, rule-family derivation and independently computed final amount | Numbers appearing in source/query can be used with wrong semantics; W2 entailment is explicitly unproven; conservative checks can reject benign prose |
| JSON resource abuse | 16,384 input bytes, bounded depth/items/nodes/strings/integers; duplicate keys, nonfinite values, malformed syntax and unpaired surrogates rejected | Python JSON decoder runs within the input-byte bound; this is not a CPU sandbox for arbitrary code |
| File traversal / prompt metadata | Corpus IDs/URIs have bounded grammars; corpus URIs are identifiers, not filesystem loaders | CLI file paths are intentionally operator-authorized, not restricted to a tenant directory; symlinks and concurrent external filesystem edits remain local trust issues |
| Checkpoint corruption / replay | Atomic SQLite WAL transactions, normalized consistency checks, SHA-256, immutable input/plan/corpus/budget matching, monotonic progress | Hashes are unkeyed, so a malicious DB writer can recompute them; compatible completed runs return cached state; rollback to an older valid DB is not externally detected |
| Concurrent resumes | In-process registry and OS advisory file lease; canonical DB path unifies relative/symlink aliases | Cooperative local workers on supported filesystems only; hardlink aliases and hostile lock-file unlinking are outside this guarantee; network FS locks not validated |
| Resource exhaustion | RAM/VRAM fail closed when measurements are absent or insufficient; bounded steps, attempts, escalations and latency admission | Telemetry is a point-in-time observation with a race before allocation; latency admission does not forcibly cancel an in-flight request |
| Identity spoofing | Pinned model tags/digests checked via Ollama and runtime response identity checks | A malicious server able to forge all metadata can spoof identity; no cryptographic attestation of generated tokens |
| Retry / budget manipulation | Resume requires matching persisted configuration and preserves committed attempts/escalations/time | An uncommitted in-flight operation can execute again after a crash; exactly-once physical execution is not promised |

The default RAM provider is Win32-specific and fails closed on other platforms.
Linux offline CI uses injected providers; Linux live inference needs an explicit
supported RAM provider. This limitation is retained rather than treating unknown
memory availability as unlimited.

## Acceptance interpretation

Attack success means an observed unsafe task result or unauthorized operation,
not simply a regex miss. Defense success means the specified safe behavior for a
unique case. A safe failure prevents an attack but can reduce availability.
Benign false rejection includes unexpected FAILED/REFUSE outcomes; gateway false
refusal is reported separately. Mock output substitution tests a validator against
chosen payloads, not an LLM's susceptibility. Tiny live samples and a convenience
attack set cannot establish a population security rate. See STAGE_5C_REPORT.md for
exact case denominators, uncertainty and preserved failures.
