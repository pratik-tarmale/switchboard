# Reproduction and tag-review checklist

From repository root on the pinned Python environment:

```
uv sync --locked --offline
uv run ruff check --no-cache .
uv run ruff format --check --no-cache .
uv run mypy --strict --explicit-package-bases src bench
uv run pytest -p no:cacheprovider -q -rs
uv run python scripts/validate_dataset.py
uv run python scripts/recompute_stage6b.py
uv run python scripts/recompute_stage6b1.py
uv run python scripts/recompute_stage6b2.py
uv run python scripts/verify_evidence.py
uv run python scripts/verify_stage6c.py
git diff --check
```

Use workspace-local UV_CACHE_DIR and fresh pytest temp directories if global
locations are inaccessible. Preserve command stdout/stderr and exit codes.
Historical files have known LF/CRLF capture debt; reproduce their recorded
representation in temporary snapshots if a checkout converts it. Never rewrite
historical evidence. The new calibration snapshot and frozen artifacts use
`-text`; Python source hashes canonicalize LF for cross-platform checking.

Default entry point verifies the plan without inference:

```
uv run python -m bench.runner.run_benchmark_v1
uv run python -m bench.runner.run_benchmark_v1 --mock-dev --output .tmp/bv1-dry-run
uv run python scripts/recompute_benchmark_v1.py --output .tmp/bv1-dry-run --write .tmp/bv1-dry-analysis.json --export-review .tmp/bv1-review
```

These mock results are explicitly simulated, never benchmark measurements. Running
the controller again on the same directory skips all completed cells. A new
configuration must use a new directory. Export/analysis outputs use exclusive
creation, preserving previous attempts and annotations.

Review PREREGISTRATION.md, STATISTICAL_ANALYSIS_PLAN.md, BENCHMARK_PROTOCOL.md,
human instructions, frozen configuration/manifest, source hashes, power limits,
remaining blockers and Stage 6C report. Only after explicit author acceptance:
commit Stage 6C separately, rerun gates, verify a clean frozen tree, and prepare an
annotated `bench-v1` tag pointing to that reviewed commit. The intended tag
contents/preconditions are in `tag_candidate.json`. **Do not create the tag as
part of Stage 6C.** No push/tag command is run by the candidate-preparation tool.

The following are future execution instructions, not authorization now:

```
uv run python -m bench.runner.run_benchmark_v1 --execute-held-out --base-only --output bench/results/bench_v1
uv run python -m bench.runner.run_benchmark_v1 --execute-held-out --recover-interrupted --output bench/results/bench_v1
uv run python scripts/recompute_benchmark_v1.py --held-out --output bench/results/bench_v1 --write bench/results/bench_v1/analysis_v1.json --export-review bench/results/bench_v1/review_v1
```

The gate rejects absent/lightweight/wrong-HEAD tags, changed frozen inputs and
model/hardware/software mismatches. A finished result is never replaced by a
rescue run. Finalize missing cells only with a documented stop reason, using the
explicit statistical-plan option; do not hide missing runs by shortening the
manifest. Any after-tag method change requires a new versioned reviewed study.

## Pre-execution audit clarification (Stage 6D.0)

The freeze also pins uv.lock, pyproject.toml, .python-version and the complete
repository Python import inventory. Runtime dependency versions must match the
lock; extra importable source is rejected. Actual generation requests are checked
against the frozen configuration before execution. No routing/generation values
were changed. Interrupted development provenance is explicit, not inferred from
the split. Secondary comparisons cannot set the confirmatory-primary result.

Use `--batch-size N` to pause only between completed cells; pending cells keep
their original order and identities. The next invocation skips completed/sealed
cells. This is a safe prefix boundary, not permission to select or replace cells.
The held-out tag gate still applies before any execution.

For a separately authorized development preflight only, the actual frozen engine
can be invoked with `--live-dev --dev-plan PATH --batch-size N --output PATH`.
Independent scoring uses `scripts/recompute_benchmark_v1.py --dev-plan PATH`.
Neither option grants held-out access; omit `--held-out` for development scoring.


## Stage 6D.2 schedule

The immutable base has 2592 cells; the full four-panel plan has 6480. New E/F
references are contemporaneous secondary controls, not extra primary observations.
The independent audit and finite odd-panel proof must pass before tag publication.
Use scripts/run_stage6d.py for base supervision. Controls remain future-only:
--execute-held-out --controls-after-review --output <new-control-output>.
Recompute those with --held-out --controls-only, preserving panel grouping.
Full schedules regenerate deterministically from frozen identifiers/seeds without
OR-Tools; historical 132-cell simulated artifacts remain historical evidence.
