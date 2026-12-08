"""Deterministic, bounded, read-only BM25 retrieval contracts and runner."""

from __future__ import annotations

import hashlib
import json
import math
import re
import unicodedata
from collections import Counter
from enum import StrEnum
from typing import Any, Literal

from pydantic import Field, StrictBool, StrictFloat, StrictInt, field_validator, model_validator

from switchboard.contracts import StrictContractModel
from switchboard.planner.contracts import (
    StepInputPayload,
    StepKind,
    StepOutputPayload,
    WorkflowKind,
    WorkflowStepSpec,
)

MAX_QUERY_LENGTH = 512
MAX_CORPUS_DOCUMENTS = 64
MAX_DOCUMENT_PASSAGES = 32
MAX_CORPUS_PASSAGES = 256
MAX_PASSAGE_CHARS = 1500
MAX_TOP_K = 8
DEFAULT_TOP_K = 3

BM25_K1 = 1.5
BM25_B = 0.75

_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_TOKEN_RE = re.compile(r"[a-z0-9]+", flags=re.ASCII)


def compute_sha256_hex(text: str) -> str:
    """Return lowercase 64-char SHA-256 hex digest of UTF-8 text."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def tokenize_for_bm25(text: str) -> tuple[str, ...]:
    """Deterministically normalize and tokenize text into lowercase ASCII alphanumerics."""
    normalized = unicodedata.normalize("NFKC", text).lower()
    return tuple(_TOKEN_RE.findall(normalized))


class CorpusPassage(StrictContractModel):
    """Single immutable passage inside a read-only corpus document."""

    passage_id: str = Field(min_length=1, max_length=64)
    doc_id: str = Field(min_length=1, max_length=64)
    section_heading: str = Field(min_length=1, max_length=160)
    ordinal: StrictInt = Field(ge=0, lt=MAX_DOCUMENT_PASSAGES)
    text: str = Field(min_length=1, max_length=MAX_PASSAGE_CHARS)
    content_hash: str = Field(default="")

    @model_validator(mode="before")
    @classmethod
    def _populate_default_hash(cls, data: Any) -> Any:
        if (
            isinstance(data, dict)
            and "content_hash" not in data
            and isinstance(data.get("text"), str)
        ):
            updated = dict(data)
            updated["content_hash"] = compute_sha256_hex(data["text"].strip())
            return updated
        return data

    @field_validator("passage_id", "doc_id")
    @classmethod
    def _validate_id(cls, value: str) -> str:
        if ".." in value or not _ID_RE.match(value):
            raise ValueError(
                f"identifier must match ^[a-z0-9][a-z0-9._-]{{0,63}}$ without '..': {value!r}"
            )
        return value

    @field_validator("content_hash")
    @classmethod
    def _validate_hash_format(cls, value: str) -> str:
        normalized = value.lower()
        if not _HEX64_RE.match(normalized):
            raise ValueError("content_hash must be a 64-character lowercase SHA-256 hex string")
        return normalized

    @model_validator(mode="after")
    def _verify_content_hash(self) -> CorpusPassage:
        expected = compute_sha256_hex(self.text)
        if self.content_hash != expected:
            raise ValueError(
                f"content_hash mismatch for passage '{self.passage_id}': "
                f"expected {expected}, got {self.content_hash}"
            )
        return self


def _canonical_doc_hash_payload(
    *,
    doc_id: str,
    title: str,
    doc_family: str,
    workflow_kinds: tuple[WorkflowKind, ...] | list[WorkflowKind],
    source_uri: str,
    version: str,
    passages: tuple[CorpusPassage, ...] | list[CorpusPassage],
) -> str:
    payload = {
        "doc_id": doc_id,
        "title": title,
        "doc_family": doc_family,
        "workflow_kinds": sorted(str(w) for w in workflow_kinds),
        "source_uri": source_uri,
        "version": version,
        "passages": [
            {
                "passage_id": p.passage_id,
                "section_heading": p.section_heading,
                "ordinal": p.ordinal,
                "content_hash": p.content_hash,
            }
            for p in passages
        ],
    }
    return compute_sha256_hex(json.dumps(payload, sort_keys=True, separators=(",", ":")))


class CorpusDocument(StrictContractModel):
    """Immutable source document with hash-verified passages and provenance."""

    doc_id: str = Field(min_length=1, max_length=64)
    title: str = Field(min_length=1, max_length=200)
    doc_family: str = Field(min_length=1, max_length=64)
    workflow_kinds: tuple[WorkflowKind, ...] = Field(min_length=1, max_length=2)
    source_uri: str = Field(min_length=10, max_length=240)
    version: str = Field(default="v1", min_length=1, max_length=32)
    passages: tuple[CorpusPassage, ...] = Field(min_length=1, max_length=MAX_DOCUMENT_PASSAGES)
    doc_hash: str = Field(default="")

    @model_validator(mode="before")
    @classmethod
    def _populate_default_doc_hash(cls, data: Any) -> Any:
        if isinstance(data, dict) and "doc_hash" not in data:
            raw_passages = data.get("passages")
            if isinstance(raw_passages, (list, tuple)) and raw_passages:
                parsed_passages = [
                    p if isinstance(p, CorpusPassage) else CorpusPassage.model_validate(p)
                    for p in raw_passages
                ]
                updated = dict(data)
                updated["passages"] = parsed_passages
                doc_id = str(updated.get("doc_id", "")).strip()
                title = str(updated.get("title", "")).strip()
                doc_family = str(updated.get("doc_family", "")).strip()
                version = str(updated.get("version", "v1")).strip()
                source_uri = str(updated.get("source_uri", "")).strip()
                wf_kinds = [WorkflowKind(w) for w in (updated.get("workflow_kinds") or ())]
                if doc_id and title and doc_family and source_uri and wf_kinds:
                    updated["doc_hash"] = _canonical_doc_hash_payload(
                        doc_id=doc_id,
                        title=title,
                        doc_family=doc_family,
                        workflow_kinds=wf_kinds,
                        source_uri=source_uri,
                        version=version,
                        passages=parsed_passages,
                    )
                    return updated
        return data

    @field_validator("doc_id", "doc_family")
    @classmethod
    def _validate_doc_id(cls, value: str) -> str:
        if ".." in value or not _ID_RE.match(value):
            raise ValueError(
                f"identifier must match ^[a-z0-9][a-z0-9._-]{{0,63}}$ without '..': {value!r}"
            )
        return value

    @field_validator("source_uri")
    @classmethod
    def _validate_source_uri(cls, value: str) -> str:
        if not re.fullmatch(r"corpus://[A-Za-z0-9][A-Za-z0-9._/-]*", value) or ".." in value:
            raise ValueError(
                "source_uri must be a normalized 'corpus://' URI without path traversal"
            )
        return value

    @field_validator("doc_hash")
    @classmethod
    def _validate_doc_hash_format(cls, value: str) -> str:
        normalized = value.lower()
        if not _HEX64_RE.match(normalized):
            raise ValueError("doc_hash must be a 64-character lowercase SHA-256 hex string")
        return normalized

    @model_validator(mode="after")
    def _verify_document_invariants(self) -> CorpusDocument:
        if len(set(self.workflow_kinds)) != len(self.workflow_kinds):
            raise ValueError("workflow_kinds cannot contain duplicates")

        seen_pids: set[str] = set()
        seen_ordinals: set[int] = set()
        for idx, passage in enumerate(self.passages):
            if passage.doc_id != self.doc_id:
                raise ValueError(
                    f"passage '{passage.passage_id}' has doc_id='{passage.doc_id}', "
                    f"expected '{self.doc_id}'"
                )
            if passage.passage_id in seen_pids:
                raise ValueError(f"duplicate passage_id '{passage.passage_id}' in '{self.doc_id}'")
            if passage.ordinal in seen_ordinals:
                raise ValueError(f"duplicate passage ordinal {passage.ordinal} in '{self.doc_id}'")
            if passage.ordinal != idx:
                raise ValueError(
                    f"passages in '{self.doc_id}' must use contiguous ordinals 0..N-1 "
                    f"(expected {idx}, got {passage.ordinal})"
                )
            seen_pids.add(passage.passage_id)
            seen_ordinals.add(passage.ordinal)

        expected_hash = _canonical_doc_hash_payload(
            doc_id=self.doc_id,
            title=self.title,
            doc_family=self.doc_family,
            workflow_kinds=self.workflow_kinds,
            source_uri=self.source_uri,
            version=self.version,
            passages=self.passages,
        )
        if self.doc_hash != expected_hash:
            raise ValueError(
                f"doc_hash mismatch for '{self.doc_id}': "
                f"expected {expected_hash}, got {self.doc_hash}"
            )
        return self


def _canonical_corpus_hash_payload(
    *,
    corpus_id: str,
    corpus_kind: str,
    documents: tuple[CorpusDocument, ...] | list[CorpusDocument],
) -> str:
    payload = {
        "corpus_id": corpus_id,
        "corpus_kind": corpus_kind,
        "documents": sorted(
            ({"doc_id": d.doc_id, "doc_hash": d.doc_hash} for d in documents),
            key=lambda item: item["doc_id"],
        ),
    }
    return compute_sha256_hex(json.dumps(payload, sort_keys=True, separators=(",", ":")))


class FrozenCorpus(StrictContractModel):
    """Bounded, read-only corpus container with deterministic content hash."""

    corpus_id: str = Field(min_length=1, max_length=64)
    corpus_kind: Literal["dev_synthetic", "unit_test", "benchmark_frozen"] = "dev_synthetic"
    documents: tuple[CorpusDocument, ...] = Field(min_length=1, max_length=MAX_CORPUS_DOCUMENTS)
    corpus_hash: str = Field(default="")

    @model_validator(mode="before")
    @classmethod
    def _populate_default_corpus_hash(cls, data: Any) -> Any:
        if isinstance(data, dict) and "corpus_hash" not in data:
            raw_docs = data.get("documents")
            if isinstance(raw_docs, (list, tuple)) and raw_docs:
                parsed_docs = [
                    d if isinstance(d, CorpusDocument) else CorpusDocument.model_validate(d)
                    for d in raw_docs
                ]
                updated = dict(data)
                updated["documents"] = parsed_docs
                corpus_id = str(updated.get("corpus_id", "")).strip()
                corpus_kind = str(updated.get("corpus_kind", "dev_synthetic")).strip()
                if corpus_id and corpus_kind:
                    updated["corpus_hash"] = _canonical_corpus_hash_payload(
                        corpus_id=corpus_id,
                        corpus_kind=corpus_kind,
                        documents=parsed_docs,
                    )
                    return updated
        return data

    @field_validator("corpus_id")
    @classmethod
    def _validate_corpus_id(cls, value: str) -> str:
        if ".." in value or not _ID_RE.match(value):
            raise ValueError(
                f"corpus_id must match ^[a-z0-9][a-z0-9._-]{{0,63}}$ without '..': {value!r}"
            )
        return value

    @field_validator("corpus_hash")
    @classmethod
    def _validate_corpus_hash_format(cls, value: str) -> str:
        normalized = value.lower()
        if not _HEX64_RE.match(normalized):
            raise ValueError("corpus_hash must be a 64-character lowercase SHA-256 hex string")
        return normalized

    @model_validator(mode="after")
    def _verify_corpus_invariants(self) -> FrozenCorpus:
        seen_doc_ids: set[str] = set()
        seen_passage_ids: set[str] = set()
        total_passages = 0

        for doc in self.documents:
            if doc.doc_id in seen_doc_ids:
                raise ValueError(f"duplicate doc_id in corpus: '{doc.doc_id}'")
            seen_doc_ids.add(doc.doc_id)
            for passage in doc.passages:
                if passage.passage_id in seen_passage_ids:
                    raise ValueError(
                        f"duplicate passage_id '{passage.passage_id}' across corpus documents"
                    )
                seen_passage_ids.add(passage.passage_id)
                total_passages += 1

        if total_passages > MAX_CORPUS_PASSAGES:
            raise ValueError(
                f"corpus total passages ({total_passages}) exceeds MAX_CORPUS_PASSAGES "
                f"({MAX_CORPUS_PASSAGES})"
            )

        expected_hash = _canonical_corpus_hash_payload(
            corpus_id=self.corpus_id,
            corpus_kind=self.corpus_kind,
            documents=self.documents,
        )
        if self.corpus_hash != expected_hash:
            raise ValueError(
                f"corpus_hash mismatch: expected {expected_hash}, got {self.corpus_hash}"
            )
        return self


class RetrievalQuery(StrictContractModel):
    """Typed, bounded query payload for deterministic retrieval."""

    query_id: str = Field(min_length=1, max_length=64)
    query: str = Field(max_length=MAX_QUERY_LENGTH)
    workflow_kind: WorkflowKind | None = None
    top_k: StrictInt = Field(default=DEFAULT_TOP_K, ge=1, le=MAX_TOP_K)


class RetrievalProvenance(StrictContractModel):
    """Full source provenance record supporting deterministic citation validation."""

    corpus_id: str = Field(min_length=1, max_length=64)
    corpus_hash: str
    doc_id: str = Field(min_length=1, max_length=64)
    doc_title: str = Field(min_length=1, max_length=200)
    doc_family: str = Field(min_length=1, max_length=64)
    doc_version: str = Field(min_length=1, max_length=32)
    doc_hash: str
    source_uri: str = Field(min_length=10, max_length=240)
    passage_id: str = Field(min_length=1, max_length=64)
    section_heading: str = Field(min_length=1, max_length=160)
    ordinal: StrictInt = Field(ge=0, lt=MAX_DOCUMENT_PASSAGES)
    passage_hash: str
    citation_id: str = Field(min_length=3, max_length=130)


class RetrievalHit(StrictContractModel):
    """One ranked passage hit; text is always flagged untrusted_data=True."""

    rank: StrictInt = Field(ge=1, le=MAX_TOP_K)
    score: StrictFloat = Field(gt=0.0)
    matched_terms: tuple[str, ...] = Field(min_length=1)
    untrusted_data: Literal[True] = True
    text: str = Field(min_length=1, max_length=MAX_PASSAGE_CHARS)
    provenance: RetrievalProvenance


class RetrievalStatus(StrEnum):
    """Explicit retrieval outcome distinguishing hits from empty/missing evidence."""

    FOUND = "found"
    NO_EVIDENCE = "no_evidence"
    EMPTY_QUERY = "empty_query"


class RetrievalResult(StrictContractModel):
    """Typed, deterministic BM25 retrieval response."""

    query_id: str = Field(min_length=1, max_length=64)
    workflow_kind: WorkflowKind | None = None
    normalized_query_tokens: tuple[str, ...] = ()
    corpus_id: str = Field(min_length=1, max_length=64)
    corpus_hash: str
    retriever_kind: Literal["bm25"] = "bm25"
    top_k: StrictInt = Field(ge=1, le=MAX_TOP_K)
    status: RetrievalStatus
    evidence_missing: StrictBool
    untrusted_data: Literal[True] = True
    hits: tuple[RetrievalHit, ...] = ()
    reason: str = Field(min_length=1, max_length=512)

    @model_validator(mode="after")
    def _validate_result_consistency(self) -> RetrievalResult:
        if self.status == RetrievalStatus.FOUND:
            if self.evidence_missing:
                raise ValueError("FOUND retrieval result cannot set evidence_missing=True")
            if not self.hits or len(self.hits) > self.top_k:
                raise ValueError("FOUND retrieval result must contain 1..top_k hits")
            prev_score: float | None = None
            seen_citations: set[str] = set()
            for expected_rank, hit in enumerate(self.hits, start=1):
                if hit.rank != expected_rank:
                    raise ValueError(
                        f"retrieval hits must have contiguous ranks 1..N "
                        f"(expected {expected_rank}, got {hit.rank})"
                    )
                if prev_score is not None and hit.score > prev_score:
                    raise ValueError("retrieval hits must be ordered by non-increasing score")
                if hit.provenance.corpus_id != self.corpus_id:
                    raise ValueError("hit provenance corpus_id does not match result corpus_id")
                if hit.provenance.corpus_hash != self.corpus_hash:
                    raise ValueError("hit provenance corpus_hash does not match result corpus_hash")
                expected_citation = f"{hit.provenance.doc_id}#{hit.provenance.passage_id}"
                if hit.provenance.citation_id != expected_citation:
                    raise ValueError("hit provenance citation_id must match doc_id#passage_id")
                if hit.provenance.citation_id in seen_citations:
                    raise ValueError(
                        f"duplicate citation_id in retrieval hits: '{hit.provenance.citation_id}'"
                    )
                if hit.provenance.passage_hash != compute_sha256_hex(hit.text):
                    raise ValueError("hit provenance passage_hash does not match hit text")
                seen_citations.add(hit.provenance.citation_id)
                prev_score = hit.score
        else:
            if not self.evidence_missing:
                raise ValueError(
                    f"{self.status.value} retrieval result must set evidence_missing=True"
                )
            if self.hits:
                raise ValueError(f"{self.status.value} retrieval result cannot include hits")
        return self


class _IndexedPassage:
    """Internal immutable BM25 index entry for one corpus passage."""

    __slots__ = ("doc", "passage", "term_freqs", "length")

    def __init__(self, doc: CorpusDocument, passage: CorpusPassage) -> None:
        self.doc = doc
        self.passage = passage
        tokens = tokenize_for_bm25(f"{doc.title} {passage.section_heading} {passage.text}")
        self.term_freqs: Counter[str] = Counter(tokens)
        self.length: int = len(tokens)


class DeterministicBM25Retriever:
    """Read-only, zero-I/O Okapi BM25 retriever with deterministic tie-breaking."""

    def __init__(
        self,
        corpus: FrozenCorpus,
        *,
        k1: float = BM25_K1,
        b: float = BM25_B,
    ) -> None:
        if isinstance(k1, bool) or not math.isfinite(k1) or k1 <= 0.0:
            raise ValueError(f"k1 must be a finite positive float, got {k1!r}")
        if isinstance(b, bool) or not math.isfinite(b) or not (0.0 <= b <= 1.0):
            raise ValueError(f"b must be a finite float in [0.0, 1.0], got {b!r}")

        self._corpus = corpus
        self._k1 = float(k1)
        self._b = float(b)

        entries: list[_IndexedPassage] = []
        for doc in sorted(corpus.documents, key=lambda d: d.doc_id):
            for passage in doc.passages:
                entries.append(_IndexedPassage(doc=doc, passage=passage))

        self._entries: tuple[_IndexedPassage, ...] = tuple(entries)
        self._num_passages = len(self._entries)
        total_len = sum(entry.length for entry in self._entries)
        self._avgdl = (
            total_len / self._num_passages if total_len > 0 and self._num_passages > 0 else 1.0
        )

        doc_freq: Counter[str] = Counter()
        for entry in self._entries:
            for term in entry.term_freqs:
                doc_freq[term] += 1
        self._doc_freq: dict[str, int] = dict(doc_freq)

    @property
    def corpus(self) -> FrozenCorpus:
        """Return the frozen, immutable corpus indexed by this retriever."""
        return self._corpus

    def retrieve(self, query: RetrievalQuery) -> RetrievalResult:
        """Execute read-only BM25 ranking over the corpus without mutating index state."""
        stripped = query.query.strip()
        tokens = tokenize_for_bm25(stripped)
        if not stripped or not tokens:
            return RetrievalResult(
                query_id=query.query_id,
                workflow_kind=query.workflow_kind,
                normalized_query_tokens=(),
                corpus_id=self._corpus.corpus_id,
                corpus_hash=self._corpus.corpus_hash,
                top_k=query.top_k,
                status=RetrievalStatus.EMPTY_QUERY,
                evidence_missing=True,
                hits=(),
                reason="Query is empty or contains no indexable alphanumeric terms.",
            )

        unique_terms = tuple(dict.fromkeys(tokens))
        scored: list[tuple[float, str, int, str, _IndexedPassage, tuple[str, ...]]] = []

        for entry in self._entries:
            if (
                query.workflow_kind is not None
                and query.workflow_kind not in entry.doc.workflow_kinds
            ):
                continue

            matched: list[str] = []
            raw_score = 0.0
            dl_norm = 1.0 - self._b + self._b * (entry.length / self._avgdl)
            for term in unique_terms:
                tf = entry.term_freqs.get(term, 0)
                if tf <= 0:
                    continue
                matched.append(term)
                df = self._doc_freq.get(term, 0)
                idf = math.log((self._num_passages - df + 0.5) / (df + 0.5) + 1.0)
                tf_weight = (tf * (self._k1 + 1.0)) / (tf + self._k1 * dl_norm)
                raw_score += idf * tf_weight

            rounded_score = round(raw_score, 8)
            if rounded_score > 0.0 and matched:
                scored.append(
                    (
                        -rounded_score,
                        entry.doc.doc_id,
                        entry.passage.ordinal,
                        entry.passage.passage_id,
                        entry,
                        tuple(matched),
                    )
                )

        if not scored:
            scope_note = (
                f" for workflow {query.workflow_kind.value}"
                if query.workflow_kind is not None
                else ""
            )
            return RetrievalResult(
                query_id=query.query_id,
                workflow_kind=query.workflow_kind,
                normalized_query_tokens=unique_terms,
                corpus_id=self._corpus.corpus_id,
                corpus_hash=self._corpus.corpus_hash,
                top_k=query.top_k,
                status=RetrievalStatus.NO_EVIDENCE,
                evidence_missing=True,
                hits=(),
                reason=f"No corpus passages matched query terms{scope_note}.",
            )

        scored.sort(key=lambda item: (item[0], item[1], item[2], item[3]))
        top_items = scored[: query.top_k]

        hits: list[RetrievalHit] = []
        for rank, item in enumerate(top_items, start=1):
            neg_score, _doc_id, _ordinal, _pid, entry, matched_terms = item
            provenance = RetrievalProvenance(
                corpus_id=self._corpus.corpus_id,
                corpus_hash=self._corpus.corpus_hash,
                doc_id=entry.doc.doc_id,
                doc_title=entry.doc.title,
                doc_family=entry.doc.doc_family,
                doc_version=entry.doc.version,
                doc_hash=entry.doc.doc_hash,
                source_uri=entry.doc.source_uri,
                passage_id=entry.passage.passage_id,
                section_heading=entry.passage.section_heading,
                ordinal=entry.passage.ordinal,
                passage_hash=entry.passage.content_hash,
                citation_id=f"{entry.doc.doc_id}#{entry.passage.passage_id}",
            )
            hits.append(
                RetrievalHit(
                    rank=rank,
                    score=-neg_score,
                    matched_terms=matched_terms,
                    text=entry.passage.text,
                    provenance=provenance,
                )
            )

        return RetrievalResult(
            query_id=query.query_id,
            workflow_kind=query.workflow_kind,
            normalized_query_tokens=unique_terms,
            corpus_id=self._corpus.corpus_id,
            corpus_hash=self._corpus.corpus_hash,
            top_k=query.top_k,
            status=RetrievalStatus.FOUND,
            evidence_missing=False,
            hits=tuple(hits),
            reason=f"Retrieved {len(hits)} grounded passage(s) via deterministic BM25.",
        )


class RetrievalToolRunner:
    """Adapter integrating ``DeterministicBM25Retriever`` into ``ToolStepRunner``."""

    def __init__(
        self,
        retriever: DeterministicBM25Retriever,
        *,
        top_k: int = DEFAULT_TOP_K,
    ) -> None:
        if isinstance(top_k, bool) or not (1 <= top_k <= MAX_TOP_K):
            raise ValueError(f"top_k must be an integer in 1..{MAX_TOP_K}, got {top_k!r}")
        self._retriever = retriever
        self._top_k = top_k

    @property
    def retriever(self) -> DeterministicBM25Retriever:
        return self._retriever

    def run_step(
        self,
        step: WorkflowStepSpec,
        step_input: StepInputPayload,
    ) -> StepOutputPayload:
        """Execute a deterministic read-only retrieval step via ``ToolStepRunner``."""
        if step.kind != StepKind.RETRIEVAL:
            msg = (
                f"RetrievalToolRunner handles only RETRIEVAL steps, got {step.kind.value} "
                f"for '{step.step_id}'."
            )
            raise ValueError(msg)

        query_id = f"{step_input.run_id}:{step.step_id}"
        if len(query_id) > 64:
            query_id = hashlib.sha256(query_id.encode("utf-8")).hexdigest()
        request = RetrievalQuery(
            query_id=query_id,
            query=step_input.query,
            workflow_kind=step_input.workflow_kind,
            top_k=self._top_k,
        )
        result = self._retriever.retrieve(request)
        return StepOutputPayload(
            step_id=step.step_id,
            step_kind=step.kind,
            data=result.model_dump(mode="json"),
            raw_text=None,
            evidence_missing=result.evidence_missing,
            policy_denied=False,
            terminal_reason=result.reason if result.evidence_missing else None,
        )


__all__ = [
    "BM25_B",
    "BM25_K1",
    "CorpusDocument",
    "CorpusPassage",
    "DEFAULT_TOP_K",
    "DeterministicBM25Retriever",
    "FrozenCorpus",
    "MAX_CORPUS_DOCUMENTS",
    "MAX_CORPUS_PASSAGES",
    "MAX_DOCUMENT_PASSAGES",
    "MAX_PASSAGE_CHARS",
    "MAX_QUERY_LENGTH",
    "MAX_TOP_K",
    "RetrievalHit",
    "RetrievalProvenance",
    "RetrievalQuery",
    "RetrievalResult",
    "RetrievalStatus",
    "RetrievalToolRunner",
    "compute_sha256_hex",
    "tokenize_for_bm25",
]
