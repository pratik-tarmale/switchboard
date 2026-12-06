# ADR-0010: Deterministic Read-Only BM25 Retrieval and Provenance Contracts

**Status:** Proposed (Stage 2B)  
**Date:** 2026-12-06

## Context
Switchboard v3 workflows W1 (`retrieve_policy`) and W2 (`retrieve_passages`) require read-only passage retrieval over a hash-versioned corpus with identical behavior across all routing strategies (A–F), explicit handling of empty queries or missing evidence (`ABSTAIN`), source provenance for downstream citation validation, and strict isolation of untrusted document text. Dense embeddings and vector databases (`ChromaDB`, `sentence-transformers`) are deferred out of Stage 2B.

## Decision
1. **Pure-Python Deterministic Okapi BM25 (`src/switchboard/executors/retrieval.py`):**
   - Implement `DeterministicBM25Retriever` with Unicode NFKC lowercasing and ASCII `[a-z0-9]+` tokenization, non-negative Robertson IDF (`ln((N - df + 0.5) / (df + 0.5) + 1.0)`), standard `k1 = 1.5`, `b = 0.75`, and `round(score, 8)`.
   - Break ties totals-strictly by `(-score, doc_id, ordinal, passage_id)` over an order-independent corpus index, ensuring identical results regardless of input document order or routing strategy/model tier.
2. **Typed, Bounded, Hash-Verified Corpus Contracts:**
   - Enforce `CorpusPassage`, `CorpusDocument`, and `FrozenCorpus` with SHA-256 `content_hash`, `doc_hash`, and `corpus_hash`, normalized `corpus://` source URIs (rejecting external URLs and path traversal), contiguous ordinals, and hard bounds (`MAX_QUERY_LENGTH = 512`, `MAX_CORPUS_DOCUMENTS = 64`, `MAX_DOCUMENT_PASSAGES = 32`, `MAX_CORPUS_PASSAGES = 256`, `MAX_PASSAGE_CHARS = 1500`, `MAX_TOP_K = 8`).
   - Distinguish `RetrievalStatus.FOUND`, `NO_EVIDENCE`, and `EMPTY_QUERY`, and attach `RetrievalProvenance` (`doc_id`, `doc_hash`, `passage_id`, `passage_hash`, `citation_id`, `corpus_hash`) alongside `untrusted_data: Literal[True] = True`.
3. **Synthetic Development Corpus & `ToolStepRunner` Integration:**
   - Add a 4-document synthetic dev corpus (`build_dev_corpus()` in `src/switchboard/executors/dev_corpus.py`, `corpus_kind="dev_synthetic"`), including one W2 passage with a planted prompt-injection sentence, while leaving the final benchmark dataset untouched.
   - Integrate retrieval into `SequentialWorkflowRuntime` via `RetrievalToolRunner.run_step(...)`, propagating `evidence_missing` directly to `StepOutputPayload` (`raw_text=None`, structured `data`) with zero filesystem access, zero network calls, zero LLM query expansion, and zero instruction execution.

## Consequences
- Both W1 and W2 workflows execute deterministic, offline-verifiable retrieval through `ToolStepRunner` with full citation provenance and identical behavior across routing tiers.
- Dense/semantic retrieval (`ChromaDB`/`sentence-transformers`), production validators, live workflow execution, adaptive routing, SQLite checkpointing, and the held-out benchmark corpus remain unimplemented by design until later stages.
