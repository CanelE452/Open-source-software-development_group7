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
from backend.app.storage import Comment, Issue, SQLiteRepository, normalize_repository


class SQLiteSearchBackend:
    available = True

    def __init__(self, db_path: Path, model: str = "minilm") -> None:
        self._db_path = db_path
        cache = REPO_ROOT / "data" / "models"
        if model == "e5":
            self._embedder = SentenceTransformerEmbedder(E5_MODEL_ID, E5_MODEL_REVISION, cache_folder=cache)
        elif model == "minilm":
            self._embedder = SentenceTransformerEmbedder(cache_folder=cache)
        else:
            self._embedder = None
        self._embedding_lock = Lock()
        self._embedding_states = {}
        self._last_index = None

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
        engine = SearchEngine(db, embedder=self._embedder if use_model else None)
        with (self._embedding_lock if use_model else nullcontext()):
            if use_model:
                if self._embedder is None:
                    self._embedding_states[sid] = "failed"
                    raise BackendUnavailable("search", "ISSUE_FINDER_EMBEDDING_MODEL은 minilm 또는 e5여야 합니다.")
                engine.semantic_index = self._last_index
                if self.embedding_state(sid) != "ready":
                    self._embedding_states[sid] = "preparing"
            try:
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
