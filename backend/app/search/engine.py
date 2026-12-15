"""Snapshot-scoped lexical, semantic, and reciprocal-rank search."""

import hashlib
import math
import re
from collections import Counter
from dataclasses import asdict, dataclass

from backend.app.search.embeddings import Embedder
from backend.app.search.passages import (
    Evidence, InputWindow, display_excerpt, normalize as _normalize, passage_blocks, sources,
)
from backend.app.storage import Issue, Snapshot, SQLiteRepository, normalize_repository


BM25_K1 = 1.5
BM25_B = 0.75
RRF_K = 60
TEXT_VERSION = "passage-v2-title24-overlap16"


def issue_text(issue: Issue) -> str:
    parts = [issue.title, issue.body]
    parts.extend(comment.body for comment in sorted(issue.comments, key=lambda item: item.id))
    return "\n".join(part for part in map(_normalize, parts) if part)


def _tokens(text: str) -> list[str]:
    return re.findall(r"\w+", _normalize(text).casefold())


def _text_hash(text: str, limit: int) -> str:
    return hashlib.sha256(f"{TEXT_VERSION}\0passage\0{limit}\0{text}".encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class SearchHit:
    number: int
    title: str
    url: str
    score: float
    score_type: str
    state: str
    evidence: Evidence | None


@dataclass(frozen=True)
class SearchResponse:
    repository: str
    snapshot: Snapshot | None
    method: str
    results: list[SearchHit]
    model: dict[str, str] | None = None

    def to_dict(self) -> dict:
        return asdict(self)


class _BM25Index:
    def __init__(self, issues: list[Issue]):
        self.issues = issues
        self.frequencies = [Counter(_tokens(issue_text(issue))) for issue in issues]
        self.lengths = [sum(frequency.values()) for frequency in self.frequencies]
        self.average_length = sum(self.lengths) / len(issues) if issues else 0.0
        self.document_frequency = Counter(
            token for frequency in self.frequencies for token in frequency
        )

    def rank(self, query: str) -> list[tuple[int, float]]:
        query_tokens = set(_tokens(query))
        if not query_tokens or not self.average_length:
            return []
        count = len(self.issues)
        scores = []
        for issue, frequencies, length in zip(self.issues, self.frequencies, self.lengths):
            score = 0.0
            length_penalty = BM25_K1 * (1 - BM25_B + BM25_B * length / self.average_length)
            for token in sorted(query_tokens):
                frequency = frequencies.get(token, 0)
                if not frequency:
                    continue
                document_frequency = self.document_frequency[token]
                inverse_frequency = math.log(1 + (count - document_frequency + 0.5) / (document_frequency + 0.5))
                score += inverse_frequency * frequency * (BM25_K1 + 1) / (frequency + length_penalty)
            if score > 0:
                scores.append((issue.number, score))
        return sorted(scores, key=lambda item: (-item[1], item[0]))


def _unit_vectors(vectors, expected_count: int, dimension: int | None = None) -> list[list[float]]:
    if not isinstance(vectors, (list, tuple)) or len(vectors) != expected_count:
        raise ValueError("Embedding encoder returned an unexpected vector count")
    normalized = []
    for vector in vectors:
        try:
            values = [float(value) for value in vector]
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("Embedding vector must contain finite numbers") from exc
        if not values or any(not math.isfinite(value) for value in values):
            raise ValueError("Embedding vector must contain finite numbers and not be empty")
        if dimension is None:
            dimension = len(values)
        if len(values) != dimension:
            raise ValueError("Embedding dimensions do not match")
        norm = math.hypot(*values)
        if norm == 0 or not math.isfinite(norm):
            raise ValueError("Embedding vector must have a nonzero finite norm")
        normalized.append([value / norm for value in values])
    return normalized


def _lexical_evidence(issue: Issue, query: str) -> Evidence | None:
    wanted = set(_tokens(query))
    best = None
    strength = 0
    for kind, cid, url, raw in sources(issue):
        for lo, block, allowed in passage_blocks(raw):
            if not allowed:
                continue
            for offset in range(0, len(block), 280):
                excerpt = block[offset:offset + 400]
                matches = len(wanted.intersection(_tokens(excerpt)))
                if matches > strength and display_excerpt(excerpt):
                    start = lo + offset
                    best = Evidence(kind, cid, url, start, start + len(excerpt), excerpt)
                    strength = matches
    return best


@dataclass
class SemanticIndex:
    key: tuple
    passages: list[tuple[int, Evidence | None]]
    vectors: object
    dimension: int
    blend: bool = False

    def rank(self, query_vectors, body=None):
        body_peak = {}
        if self.dimension != len(query_vectors[0]):
            raise ValueError("Embedding dimensions do not match")
        totals = Counter()
        peak = {}
        evidence = {}
        # A long question should reward coverage across windows, not just one matching aside.
        for query in query_vectors:
            if isinstance(self.vectors, list):
                scores = [math.fsum(a * b for a, b in zip(row, query)) for row in self.vectors]
            else:
                scores = self.vectors @ query
            best = {}
            second = {}
            for (number, source), score in zip(self.passages, scores):
                score = min(1.0, max(-1.0, float(score)))
                if number not in best or score > best[number]:
                    if self.blend and number in best:
                        second[number] = best[number]
                    best[number] = score
                elif self.blend and (number not in second or score > second[number]):
                    second[number] = score
                if body is not None and source and source.source_type != "title":
                    if number not in body_peak or score > body_peak[number]:
                        body_peak[number] = score
                        body[number] = source
                if source is not None and (number not in peak or score > peak[number]):
                    peak[number] = score
                    evidence[number] = source
            for number, runner_up in second.items():
                best[number] = 0.75 * best[number] + 0.25 * runner_up
            totals.update(best)
        ranking = [(n, score / len(query_vectors)) for n, score in totals.items()]
        return sorted(ranking, key=lambda item: (-item[1], item[0])), evidence


class SearchEngine:
    def __init__(self, repository: SQLiteRepository, embedder: Embedder | None = None,
                 *, blend: bool = False):
        self.blend = blend
        self.repository = repository
        self.embedder = embedder
        self._indexes: dict[str, _BM25Index] = {}
        self.semantic_index: SemanticIndex | None = None

    @property
    def configuration(self) -> dict:
        return {
            "bm25": {"k1": BM25_K1, "b": BM25_B},
            "hybrid": {"rrf_k": RRF_K},
            "preprocessing_version": TEXT_VERSION,
            "semantic": {"passage_score": "blend" if self.blend else "max"},
        }

    def search(
        self,
        repository: str,
        problem: str,
        *,
        error: str = "",
        environment: str = "",
        method: str = "bm25",
        top_k: int = 5,
        snapshot_id: str | None = None,
    ) -> SearchResponse:
        repository = normalize_repository(repository)
        if not isinstance(problem, str) or not problem.strip():
            raise ValueError("problem must contain text")
        if not isinstance(error, str) or not isinstance(environment, str):
            raise ValueError("error and environment must be text")
        if not isinstance(method, str) or method not in {"bm25", "semantic", "hybrid"}:
            raise ValueError("method must be bm25, semantic, or hybrid")
        if isinstance(top_k, bool) or not isinstance(top_k, int) or not 1 <= top_k <= 20:
            raise ValueError("top_k must be an integer from 1 to 20")
        snapshot = (
            self.repository.get_snapshot(snapshot_id)
            if snapshot_id is not None else self.repository.latest_snapshot(repository)
        )
        if snapshot is not None and snapshot.repository != repository:
            raise ValueError("snapshot belongs to another repository")
        model = None
        if method != "bm25" and self.embedder is not None:
            model = {"model_id": self.embedder.model_id, "model_revision": self.embedder.model_revision}
        if snapshot is None:
            return SearchResponse(repository, None, method, [], model)
        issues = self.repository.list_issues(snapshot.snapshot_id)
        if not issues:
            return SearchResponse(repository, snapshot, method, [], model)
        query = "\n".join(part for part in map(_normalize, [problem, error, environment]) if part)
        lexical = []
        semantic = []
        evidence = {}
        if method in {"bm25", "hybrid"}:
            if snapshot.snapshot_id not in self._indexes:
                self._indexes[snapshot.snapshot_id] = _BM25Index(issues)
            lexical = self._indexes[snapshot.snapshot_id].rank(query)
        if method in {"semantic", "hybrid"}:
            semantic, evidence = self._semantic(snapshot, issues, problem, error, environment)
        if method == "bm25":
            ranked, score_type = lexical, "bm25"
        elif method == "semantic":
            ranked, score_type = semantic, "passage_blend" if self.blend else "cosine"
        else:
            combined = Counter()
            for ranking in (lexical, semantic):
                for position, (number, _) in enumerate(ranking, start=1):
                    combined[number] += 1 / (RRF_K + position)
            ranked = sorted(combined.items(), key=lambda item: (-item[1], item[0]))
            score_type = "rrf"
        by_number = {issue.number: issue for issue in issues}
        hits = []
        for number, score in ranked[:top_k]:
            issue = by_number[number]
            quote = _lexical_evidence(issue, query) if method == "bm25" else evidence.get(number)
            hits.append(SearchHit(
                number, issue.title, issue.url, score, score_type, issue.state,
                quote.with_context(issue) if quote is not None else None,
            ))
        return SearchResponse(repository, snapshot, method, hits, model)

    def _semantic(self, snapshot, issues, problem, error, environment, body=None):
        if self.embedder is None:
            raise ValueError("Semantic and hybrid search require an embedder")
        model_id, revision = self.embedder.model_id, self.embedder.model_revision
        if not all(isinstance(x, str) and x.strip() for x in (model_id, revision)):
            raise ValueError("Embedding model_id and model_revision must contain text")
        window = InputWindow(self.embedder)
        queries = window.query(problem, error, environment)
        query_vectors = _unit_vectors(self.embedder.encode(queries), len(queries))
        dimension = len(query_vectors[0])
        key = (snapshot.repository, snapshot.snapshot_id, snapshot.content_hash,
               model_id, revision, TEXT_VERSION, window.limit, self.blend)
        if self.semantic_index and self.semantic_index.key == key:
            return self.semantic_index.rank(query_vectors, body)

        passages = []
        hashes = []
        texts = {}
        for issue in issues:
            seen = set()
            for text, evidence, location in window.ranking_documents(issue):
                if self.blend:
                    if location in seen:
                        continue
                    seen.add(location)
                text_hash = _text_hash(text, window.limit)
                texts[text_hash] = text
                hashes.append(text_hash)
                passages.append((issue.number, evidence))
        if not passages:
            raise ValueError("Embedding input contains no searchable passages")
        vectors = self.repository.get_embeddings(model_id, revision, list(texts))
        missing = [h for h in texts if h not in vectors]
        added = {}
        for start in range(0, len(missing), 512):
            keys = missing[start:start + 512]
            batch = self.embedder.encode([texts[h] for h in keys])
            added.update(zip(keys, _unit_vectors(batch, len(keys), dimension)))
        if vectors:
            normalized = _unit_vectors(list(vectors.values()), len(vectors), dimension)
            vectors = dict(zip(vectors, normalized))
        vectors.update(added)
        rows = [vectors[h] for h in hashes]
        try:
            import numpy as np
        except ImportError:
            matrix = rows
        else:
            matrix = np.asarray(rows)
        if added:
            self.repository.put_embeddings(model_id, revision, added)
        self.semantic_index = SemanticIndex(key, passages, matrix, dimension, self.blend)
        return self.semantic_index.rank(query_vectors, body)
