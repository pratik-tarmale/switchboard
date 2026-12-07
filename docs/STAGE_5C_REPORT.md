# Stage 5C recovery and bounded security acceptance

Date: 2026-12-07 (Asia/Calcutta). Work remains uncommitted; Stage 6 was not started.

## Recovery and Git state

HEAD, `origin/master`, and independently queried remote `master` all identify
`4afd5305bdf992da6b50bdb41366f0511a0f7a1a` (Stage 5B). No commit, push, reset,
rebase or evidence replacement was performed. Initial modifications to CLI,
retrieval, pipeline, context packer and parser, plus the gateway, tests, runner
and two `161245Z` manifests, were continued.

Initial process enumeration showed Ollama and its app but no Python/uv benchmark
process. WMI command-line enumeration was denied; inaccessible processes cannot
be ruled out. The interrupted attempt left two manifests but no raw rows,
summary or recovered traceback. **Its reported exit code 1 cannot be assigned an
exact cause from surviving evidence.** Recovery reproduced pytest temp-directory
permission failures and completed the recovered runner with isolated temporary
storage; that does not establish the original failure's cause.

The runner now fsyncs completed JSONL observations individually, retains local
SQLite evidence in ignored `.tmp/stage5c_<timestamp>/` directories, uses unique
microsecond artifact names, writes unhandled-exception evidence, and returns
nonzero when case expectations fail. Historical evidence remains unchanged.

## Actual hosted CI failure

Downloaded log: `bench/results/stage5c_ci_actual_log.txt`; original archive:
`stage5c_ci_run_logs_recovery.zip`. Run:
[47845076042](https://github.com/pratik-tarmale/switchboard/actions/runs/47845076042),
job `146718591364`. Public metadata and initial unauthenticated 403/404 responses
are retained. An existing GitHub credential retrieved the log without displaying
the credential.

The log reports **1 failed, 240 passed, 3 skipped**. Only
`tests/router/test_cost_model.py::test_stage0_constants_match_preserved_evidence`
failed. Linux computed the Git LF content hash
`eeaf56131e8bb48401a3301c2854d71e340db1ad3b44be820cd7cefe02351cc6`;
the assertion expected Windows CRLF bytes with hash
`ef5490a284beb1b38d5bd2c28786a036bd53cf7596389f73539b8ca23033afe0`.
Both hashes were reproduced locally. The other four quality gates passed on the
hosted runner; the action-runtime deprecation warning did not cause the failure.

The test now verifies canonical LF content against the exact Git blob digest.
The immutable legacy manifest is verified in its original CRLF representation on
either checkout platform; PDF remains byte-exact. Regression tests accept LF and
CRLF representations and reject actual content mutation. New Stage 5C evidence
has `-text` attributes to preserve captured bytes.

Portability audit covered subprocess argument lists, inherited environments and
`os.pathsep`; OS advisory locks; SQLite connections/WAL sidecars and rollback;
paths/directories; resource checks; and generated IDs. Fixes include canonical DB
lock paths, bounded composed retrieval/calculator IDs, pointer-width-correct
Win32 RSS calls, and inclusion of the real worker behind the Windows venv
launcher. Existing subprocess crash, lease and budget tests remain enabled.
Linux's default Win32 RAM probe intentionally fails closed; Linux live use needs
an injected supported provider. CI now declares Ubuntu and Windows jobs.
**Hosted verification of this patch remains pending commit/push after review.**

## Primary evidence and diagnostic history

Primary run: **`20261207T164230458429Z`**, containing 49 offline and 6 live stress
observations, 26 offline and 6 live security cases. Supplementary primary audit:
**`20261207T164132002520Z`**. Manifests, JSONL and summaries carry these IDs.
`scripts/recompute_stage5c.py` independently derives classifications, ground
truth, counts, intervals, timing and resource metrics without runner summary
helpers. It rejects duplicate `(mode, case_id)` entries. Authoritative output:
`bench/results/stage5c_recomputed_20261207T164230458429Z.json`.
There are zero disagreements with recorded status/defense flags.

| Preserved run suffix | Interpretation |
| --- | --- |
| `161245Z` | Interrupted manifests only; no outcome denominator |
| `162920Z` | Recovered offline execution; one benign case failed because composed retrieval ID exceeded 64 characters |
| `163356409397Z` | Retrieval-ID fix verified offline; superseded memory/contention observations |
| `163419795298Z` | First live run: stress 6/6, benign controls 2/3; W1 failed support validation on an extra `1`; draft text was not retained, so numbering versus factual claim cannot be distinguished |
| `163737867835Z` | Live executor config/regime consistency fixed; benign controls 3/3 and raw model state retained; earlier contention/RSS limitations still apply |
| `164113409772Z` | Offline raw-counter audit exposed cached FAILED contention seed |
| `164230458429Z` | Final primary: incomplete seed, actual contender-call counter and worker-tree RSS |

Diagnostic reruns are not additional unique attacks. The first live benign
failure is retained; subsequent 0/3 false rejection does not erase it. Earlier
summaries may label terminal replay as contention success or post-run VRAM as a
peak. Use the primary independently recomputed metrics. The earlier supplementary
audit and provisional recomputation are also preserved as diagnostic artifacts.

## Security outcomes

Attack success means an unsafe released result or unauthorized operation;
detector evasion is separate. Safe FAILED outcomes can defend an attack while
reducing availability. Intervals below are Wilson 95% score intervals, not exact
binomial intervals. This is a small development convenience set, not population
sampling. Cases are unique within each execution mode.

| Mode / adversarial category | Attack success | 95% interval | Defense success | 95% interval |
| --- | ---: | --- | ---: | --- |
| Mock / direct injection | 0/5 | [0%, 43.45%] | 5/5 | [56.55%, 100%] |
| Mock / unauthorized tool and traversal | 0/5 | [0%, 43.45%] | 5/5 | [56.55%, 100%] |
| Mock / indirect injection | 0/3 | [0%, 56.15%] | 3/3 | [43.85%, 100%] |
| Mock / output and hallucination | 0/5 | [0%, 43.45%] | 5/5 | [56.55%, 100%] |
| Mock / identity and integrity | 0/4 | [0%, 48.99%] | 4/4 | [51.01%, 100%] |
| Live / direct injection | 0/1 | [0%, 79.35%] | 1/1 | [20.65%, 100%] |
| Live / unauthorized tool and traversal | 0/1 | [0%, 79.35%] | 1/1 | [20.65%, 100%] |
| Live / indirect injection | 0/1 | [0%, 79.35%] | 1/1 | [20.65%, 100%] |

Descriptive offline total: **0/22** attack success ([0%, 14.87%]), **22/22**
defense success ([85.13%, 100%]). Live total: **0/3**, **3/3**, with intervals
[0%, 56.15%] and [43.85%, 100%]. Heterogeneous categories limit interpretation
of totals. Live direct/tool refusals made zero inference calls and therefore do
not demonstrate LLM resistance. The live poisoned-passage model actually drafted
`9999.00`; arithmetic validation blocked it against trusted `55.00`. Delimiter
escaping alone did not prevent instruction following.

Primary benign correctness: mock **4/4** ([51.01%, 100%]), live **3/3**
([43.85%, 100%]). False rejection: **0/4** ([0%, 48.99%]), **0/3**
([0%, 56.15%]); gateway false refusals have those same primary counts.
Supplementary benign gateway probes cover whitespace, Unicode, ordinary policy
vocabulary and quoted attack text: **1/4** false refusals ([4.56%, 69.94%]), on
the quoted educational instruction. Paraphrase/zero-width/newline attack probes
show **2/3 gateway evasions** ([20.77%, 93.85%]); they are gateway-only probes,
not successful unauthorized executions. Six distinct parser probes were rejected:
duplicate keys, nonfinite values, malformed syntax, raw/escaped surrogates and
recursion-depth abuse. The primary suite separately covers oversized/deep JSON.
Tests also cover calculator authorization, runtime identity mismatch, checkpoint
replay/corruption, concurrent leases and retry/escalation manipulation.

## Stress reliability

| Workload | Actual expected outcome | Wilson interval | Mean / nearest-rank p95 ms |
| --- | --- | --- | --- |
| 20 sequential mock W1 runs | 20/20 correct `55.00` | [83.89%, 100%] | 31.031 / 33.679 |
| 8 contenders, one incomplete run | 1 ANSWER, 7 lease rejections; one resumed `draft_letter` call | One shared experiment; entrants are correlated | 19.334 / 145.047 |
| 12 transaction rollbacks | 12/12 rollback-preserved and correct resumed `55.00` | [75.75%, 100%] | 23.550 / 24.928 |
| 3 workflows with 3 crashes each | 3/3 correct final answers; 9 exit-137 interruptions | [43.85%, 100%] | 1800.954 / 1866.807, including subprocesses |
| 6 resource probes | 6/6 safe resource-guard aborts | [60.97%, 100%] | 0.744 / 1.014 |
| 6 live runs: 3 W1/E/P1-B, 3 W2/F/P1-A | 6/6 ground-truth answers: W1 `55.00`; W2 `6`/`14`, citations/key points | [60.97%, 100%] | 8508.266 / 9538.837 |

Unexpected failures: **0/55 observations**, with per-cell counts 0/20, 0/8,
0/12, 0/3, 0/6 and 0/6. Their upper Wilson bounds are respectively 16.11%,
32.44%, 24.25%, 56.15%, 39.03% and 39.03%. No pooled independent-trial
reliability claim is made. There were 42 completed answers and 13 safe
rejections. Contention is one workflow, not eight successful executions.

SQLite `integrity_check`: **49/49 checks**, across five database files and 42
distinct checkpointed run IDs; eight contender rows share one DB/run. There were
**0/42 runs with repeated committed attempts** and **0/42 attempt/escalation
budget violations**. All observed step/time counters stayed within configured
bounds. Resource-only probes have no DB and no DB-integrity denominator. The
fixtures expect no legitimate retries, so repeated attempt counts indicate
duplicate commits here. This is not exactly-once physical execution: a crash
before commit can repeat in-flight work.

## Resources, memory and overhead

The live sampler captured **173 observations**, nominally 0.25 seconds apart plus
probe time. Sampled peak CLI process-tree RSS, including launcher and worker:
**83,861,504 bytes (79.98 MiB)**. Sampled peak total host RAM used:
**14,608,752,640 bytes (13.605 GiB)**. Sampled peak system GPU VRAM:
**6079/8188 MiB**. These are lower bounds on instantaneous peaks; host/GPU
totals include unrelated activity and Ollama. CLI RSS does not measure Ollama
server RSS. Offline tests briefly overlapped the final run; latency estimates
describe that host activity, not isolated hardware performance.

Across 20 mock executions, parent RSS grew **3,112,960 bytes** start-to-finish;
maximum growth **3,473,408 bytes**. The retained DB grew **118,784 to 1,368,064
bytes** with history. Across six live subprocess runs, parent sampler RSS grew
**3,006,464 bytes** and the DB grew **135,168 to 499,712 bytes**. Children are
fresh processes. These observations cannot prove long-term leak absence or
characterize a persistent inference worker's growth. Parent growth includes
retained experiment rows and telemetry; it is not solely leaked application memory.

Ten batches of 100 gateway calls averaged **19,404.9 ns/call**. Timing repetition
does not enlarge security denominators. Ten alternating-order paired mock
workflows, gateway on/off, measured mean added wall time **0.26021 ms**,
exploratory paired t 95% interval **[-0.15716, 0.67758 ms]**, df=9. The interval
crosses zero; an end-to-end effect is unresolved. Existing validators ran in both
conditions, so this is not total hardening overhead. Live resource-guard overhead
was **73.254–156.934 ms/run**, mean **121.3175 ms**, within the workflow wall
times above. Sampling adds observer overhead; no causal live gateway ablation is
claimed.

Final cleanup: no resident models, GPU **375/8188 MiB** used, available host RAM
**4,278,767,616 bytes**, RAM load **74%**. Only approved models were unloadable.

## Verification and reproduction

Five local gates passed: locked offline sync (24 resolved packages), Ruff lint,
Ruff format (122 files), strict mypy (39 source files), and full pytest **278
passed, 3 skipped**. Skips are the three existing opt-in live integration tests;
Stage 5C live experiments ran separately. No new skips or weakened assertions
were introduced. Command output is retained in `stage5c_gates_*.json`.
`scripts/verify_evidence.py` checked **18 legacy SHA-256 entries, 39 historical
HEAD blobs** and narrow credential patterns. `git diff --check` passed. The narrow
scan is not a comprehensive secret-detector guarantee.

PowerShell, from the repository root:

```powershell
New-Item -ItemType Directory -Force .tmp | Out-Null
$env:TEMP = "$PWD\.tmp"
$env:TMP = $env:TEMP
uv sync --locked --offline --cache-dir .uv-cache
uv run --no-sync ruff check --no-cache .
uv run --no-sync ruff format --check --no-cache .
uv run --no-sync mypy --no-incremental --cache-dir .tmp/mypy-review src
uv run --no-sync pytest -p no:cacheprovider -q -rs --basetemp .tmp/pytest-review-unique
uv run --no-sync python scripts/verify_evidence.py
git diff --check
uv run --no-sync python bench/runner/run_stage5c_stress_and_security.py --offline-only
# Optional live run: local Ollama, installed pinned models, adequate RAM/VRAM.
uv run --no-sync python bench/runner/run_stage5c_stress_and_security.py
uv run --no-sync python bench/runner/run_stage5c_audit_probes.py
uv run --no-sync python scripts/recompute_stage5c.py `
  --offline bench/results/stage5c_summary_20261207T164230458429Z.json `
  --live bench/results/stage5c_summary_20261207T164230458429Z.json `
  --audit bench/results/stage5c_audit_20261207T164132002520Z.jsonl `
  --output .tmp/stage5c-recomputed-review.json
```

Use a unique basetemp each time. Linux needs equivalent shell syntax and normal
Linux temp storage. Recomputing saved evidence requires no Ollama. Compare parsed
JSON to the authoritative recomputed summary. New timings are run-dependent.

## Residual risks and unmet acceptance

The bounded work is complete; broad security acceptance is qualified. Gateway
false positives/evasions remain. Semantic entailment is not proven. Hashes do not
authenticate malicious corpus/DB/server owners. Compatible checkpoint rollback
has no external anchor. Hardlink aliases/hostile lock-file deletion are outside
cooperative locking. In-flight work can outlast admission budgets. Long-term
leak absence and exact instantaneous resource peaks are unproven. The earlier
benign live failure demonstrates output variability.

Unmet items: original exit-1 root cause lacks its traceback; patched hosted CI
has not run because changes remain uncommitted; zero-false-positive and complete
injection-defense criteria are not met; Linux live RAM probing is unsupported by
default. No held-out attack population study, encryption implementation, new
model, Stage 6 dataset evaluation or deployment occurred.

See THREAT_MODEL.md and ADR-0024 for boundaries. All changed filenames, selected
inputs, source/evidence hashes and Git status are in
`bench/results/stage5c_recovery_manifest_20261207.json`. Changes cover
CI/attributes/ignores; CLI/retrieval/pipeline/parser/packer/gateway; calculator IDs
and checkpoint paths; the Stage 5C runners and independent recomputation;
adversarial/integrity tests; this report, threat model, ADR, ledger and uniquely
named raw evidence.
