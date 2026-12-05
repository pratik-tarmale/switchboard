# ADR-0001: Package Layout and Dependency Locking

**Status:** Accepted (Stage 1A)  
**Date:** 2026-12-04

## Context
Switchboard v3 requires a reproducible Python environment on Windows without disturbing the system-installed `Python 3.13.3` used by unrelated projects, while avoiding premature installation of heavy ML, vector-store, or dashboard libraries before core execution contracts are verified.

## Decision
1. Pin `Python 3.12` via `.python-version` (`3.12`) and `requires-python = ">=3.12,<3.13"` in `pyproject.toml`, managed inside an isolated `.venv` via `uv`.
2. Use a `src/` package layout (`src/switchboard/`) built with `hatchling` so tests run against the installed package rather than implicit CWD imports.
3. Lock minimal Stage 1A dependencies in `uv.lock`: `pydantic` (runtime contract validation) and `pytest`, `ruff`, `mypy` (dev quality gates), verified with `uv sync --locked`.

## Consequences
- Clean environment reconstruction via `uv sync --locked` on any clone without modifying system Python 3.13.
- Retrieval (`chromadb`, `sentence-transformers`), API (`fastapi`), and analysis (`pandas`, `numpy`, `matplotlib`) dependencies remain deferred until their respective stages.
