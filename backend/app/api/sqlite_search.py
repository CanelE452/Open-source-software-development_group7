"""수집 결과와 검색 HTTP 계약을 SQLite 스냅샷에 연결한다."""

import sqlite3
from contextlib import nullcontext
from dataclasses import asdict
from pathlib import Path
from threading import Lock

from backend.app.api.backends import BackendUnavailable, SearchBackendError, SnapshotNotFound
from backend.app.core.config import REPO_ROOT
from backend.app.schemas.collection import (
    CollectedIssue,
    CollectionMetadata,
    CollectionScope,
)
from backend.app.schemas.search import (
    SearchMethod,
    SearchRequest,
    SearchResponse,
    SearchResultItem,
)
from backend.app.search import SearchEngine
from backend.app.search.embeddings import E5_MODEL_ID, E5_MODEL_REVISION, SentenceTransformerEmbedder
from backend.app.search.fusion import combine, metadata_for, run_path
from backend.app.storage import Comment, Issue, SQLiteRepository, normalize_repository


class SQLiteSearchBackend:
    available = True

    def __init__(self, db_path: Path, model: str = "minilm", passage_score: str = "max",
                 *, rank_fusion: bool = False, c6_models: Path | None = None) -> None:
        if rank_fusion and (model != "minilm" or passage_score != "blend"):
            raise ValueError("Rank fusion requires minilm and blend for the fallback path")
        if passage_score not in {"max", "blend"}:
            raise ValueError("ISSUE_FINDER_PASSAGE_SCORE must be max or blend")
        if passage_score == "blend" and model != "minilm":
            raise ValueError("ISSUE_FINDER_PASSAGE_SCORE=blend requires minilm")
        self._blend = passage_score == "blend"
        self._db_path = db_path
        cache = REPO_ROOT / "data" / "models"
        if model == "e5":
            self._embedder = SentenceTransformerEmbedder(E5_MODEL_ID, E5_MODEL_REVISION, cache_folder=cache)
        elif model == "minilm":
            self._embedder = SentenceTransformerEmbedder(cache_folder=cache)
        else:
            self._embedder = None
        self._secondary = SentenceTransformerEmbedder(
            E5_MODEL_ID, E5_MODEL_REVISION, cache_folder=cache, local_files_only=True
        ) if rank_fusion else None
        self._fusion_indices = (None, None)
        self._embedding_lock = Lock()
        self._embedding_states = {}
        self._last_index = None
        self.advanced = None
        self.strict_b2 = False
        self._snapshot_indices = {}
        if c6_models is not None:
            if not rank_fusion:
                raise ValueError("C6 requires MiniLM/E5 rank fusion")
            from backend.app.search.advanced import LocalModels
            for encoder in (self._embedder, self._secondary):
                encoder.cache_folder = str(c6_models / "embeddings")
                encoder.local_files_only = True
            self.advanced = ("C6", LocalModels(c6_models, "KE50", "bge"))
            self.strict_b2 = True

    def _fused(self, db, snapshot, request, fallback):
        issues = db.list_issues(snapshot.snapshot_id)
        full = False
        mini = SearchEngine(db, self._embedder, blend=not full)
        e5 = SearchEngine(db, self._secondary)
        mini.semantic_index, e5.semantic_index = self._fusion_indices
        args = (snapshot, issues, request.problem, request.error or "", request.environment or "")
        cache_key = (snapshot.repository, snapshot.snapshot_id, snapshot.content_hash)
        if self.strict_b2:
            mini.semantic_index, e5.semantic_index = self._snapshot_indices.get(cache_key, (None, None))
        reason = None
        if self.advanced:
            from time import monotonic
            from backend.app.search.advanced import retrieve
            mode, models = self.advanced
            try:
                start = monotonic()
                response, _ = retrieve((mini, e5), models, *args, request.top_k, mode)
                if monotonic() - start > 120:
                    raise TimeoutError("Local inference took over two minutes")
                self._snapshot_indices[cache_key] = (mini.semantic_index, e5.semantic_index)
                return response
            except Exception as exc:
                reason = type(exc).__name__
        first = run_path(mini, *args, "minilm")
        try:
            second = run_path(e5, *args, "e5")
        except (ImportError, OSError, RuntimeError, ValueError, TypeError):
            if self.strict_b2:
                raise BackendUnavailable("search", "B2 검색에 필요한 E5를 실행할 수 없습니다.")
            result = fallback.search(
                snapshot.repository, request.problem, error=request.error or "",
                environment=request.environment or "", method="semantic",
                top_k=request.top_k, snapshot_id=snapshot.snapshot_id,
            )
            result.model["fallback"] = "e5_unavailable"
            return result
        self._fusion_indices = (mini.semantic_index, e5.semantic_index)
        metadata = metadata_for(self._embedder, self._secondary, full)
        if self.strict_b2:
            self._snapshot_indices[cache_key] = self._fusion_indices
            metadata["strategy"] = "B2"
            if reason:
                metadata["fallback"] = reason
        result, _ = combine(snapshot, issues, [first, second], request.top_k, metadata, full=full)
        return result

    def embedding_state(self, snapshot_id: str) -> str:
        return self._embedding_states.get(snapshot_id, "not_ready")

    def index(
        self,
        repository: str,
        issues: list[CollectedIssue],
        metadata: CollectionMetadata,
    ) -> str:
        with SQLiteRepository(self._db_path) as db:
            snapshot = db.save_snapshot(
                repository,
                (
                    Issue(
                        number=issue.number,
                        title=issue.title,
                        body=issue.body or "",
                        url=issue.html_url,
                        state=issue.state,
                        updated_at=issue.updated_at,
                        comments=tuple(
                            Comment(c.id, c.body or "", c.html_url, c.author, c.created_at)
                            for c in issue.comments
                        ),
                    )
                    for issue in issues
                ),
                collected_at=metadata.collected_at,
                collection_scope=metadata.scope.model_dump(),
                partial_collection=metadata.partial_collection,
            )
        return snapshot.snapshot_id

    def search(self, request: SearchRequest) -> SearchResponse:
        try:
            with SQLiteRepository(self._db_path) as db:
                return self._search(db, request)
        except (OSError, ValueError, sqlite3.DatabaseError) as exc:
            raise SearchBackendError from exc

    def _search(self, db: SQLiteRepository, request: SearchRequest) -> SearchResponse:
        if request.snapshot_id is None:
            snapshot = db.latest_snapshot(request.repository)
            if snapshot is None:
                return SearchResponse(repository=request.repository, method=request.method)
        else:
            try:
                snapshot = db.get_snapshot(request.snapshot_id)
            except KeyError:
                snapshot = None
            if snapshot is None or snapshot.repository != normalize_repository(request.repository):
                raise SnapshotNotFound("이 저장소에 요청한 스냅샷이 없습니다.")

        sid = snapshot.snapshot_id
        use_model = request.method != SearchMethod.bm25 and snapshot.issue_count > 0
        engine = SearchEngine(db, embedder=self._embedder if use_model else None, blend=self._blend)
        with (self._embedding_lock if use_model else nullcontext()):
            if use_model:
                if self._embedder is None:
                    self._embedding_states[sid] = "failed"
                    raise BackendUnavailable("search", "ISSUE_FINDER_EMBEDDING_MODEL은 minilm 또는 e5여야 합니다.")
                engine.semantic_index = self._last_index
                if self.embedding_state(sid) != "ready":
                    self._embedding_states[sid] = "preparing"
            try:
                if use_model and request.method == SearchMethod.semantic and self._secondary is not None:
                    result = self._fused(db, snapshot, request, engine)
                else:
                    result = engine.search(
                        request.repository,
                        request.problem,
                        error=request.error or "",
                        environment=request.environment or "",
                        method=request.method.value,
                        top_k=request.top_k,
                        snapshot_id=sid,
                    )
            except (ImportError, OSError, RuntimeError, ValueError, TypeError) as exc:
                if use_model:
                    self._embedding_states[sid] = "failed"
                    raise BackendUnavailable(
                        "search", "임베딩 모델을 불러오거나 벡터를 계산할 수 없습니다. 설치와 모델 파일을 확인하세요."
                    ) from exc
                raise
            if use_model:
                self._last_index = engine.semantic_index
                self._embedding_states[sid] = "ready"

        items = [
            SearchResultItem(
                number=hit.number, title=hit.title, html_url=hit.url, state=hit.state,
                score=hit.score, score_type=request.method.value, score_kind=hit.score_type,
                evidence=asdict(hit.evidence) if hit.evidence is not None else None,
            )
            for hit in result.results
        ]
        scope = None
        required = {"state", "per_page", "max_issues", "pages_fetched", "issue_count", "pull_requests_excluded"}
        if required <= snapshot.collection_scope.keys():
            scope = CollectionScope(**{
                k: v for k, v in snapshot.collection_scope.items() if k in CollectionScope.model_fields
            })

        return SearchResponse(
            repository=request.repository,
            method=request.method,
            results=items,
            snapshot_id=sid,
            collected_at=snapshot.collected_at,
            partial_collection=snapshot.partial_collection,
            scope=scope,
            embedding_state=self.embedding_state(sid),
            model=result.model,
        )
