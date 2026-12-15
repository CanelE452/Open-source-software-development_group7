"""분석 작업(수집·인덱싱) 상태 관리.

작업 상태는 메모리에 두고 수집한 Issue는 검색 백엔드에 넘긴다.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from threading import Lock

from backend.app.api.backends import BackendUnavailable, SearchBackend
from backend.app.api.errors import error_detail_for
from backend.app.collection.issues import collect_issues, utc_now_iso
from backend.app.collection.repository import parse_repository
from backend.app.core.config import Settings, get_settings
from backend.app.integrations.github import GitHubClient
from backend.app.schemas.analysis import JobProgress, JobState, JobStatus

# 매 호출마다 새 GitHub 클라이언트를 만드는 팩토리. 테스트는 가짜 전송을 주입한다.
GitHubClientFactory = Callable[[], GitHubClient]


class JobStore:
    """작업 ID로 상태를 보관·조회한다(스레드 안전)."""

    def __init__(self) -> None:
        self._jobs: dict[str, JobStatus] = {}
        self._lock = Lock()
        self._cancelled: set[str] = set()

    def create(self, repository: str) -> JobStatus:
        job_id = uuid.uuid4().hex
        now = utc_now_iso()
        job = JobStatus(
            job_id=job_id,
            repository=repository,
            state=JobState.queued,
            progress=JobProgress(),
            created_at=now,
            updated_at=now,
        )
        with self._lock:
            self._jobs[job_id] = job
        return job

    def get(self, job_id: str) -> JobStatus | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return job.model_copy(deep=True) if job else None

    def cancel(self, job_id: str) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job or job.state not in (JobState.queued, JobState.collecting):
                return False
            self._cancelled.add(job_id)
            return True

    def cancelled(self, job_id: str) -> bool:
        with self._lock:
            return job_id in self._cancelled

    def save(self, job: JobStatus) -> None:
        job.updated_at = utc_now_iso()
        with self._lock:
            self._jobs[job.job_id] = job.model_copy(deep=True)


def run_analysis(
    *,
    job_store: JobStore,
    job_id: str,
    client_factory: GitHubClientFactory,
    search_backend: SearchBackend,
    max_issues: int | None = None,
    settings: Settings | None = None,
) -> None:
    """수집하고 색인한 뒤 작업 상태를 갱신한다.

    백그라운드에서 실행된다. 예외는 작업을 `failed`로 기록하고 삼킨다(요청은 이미 응답됨).
    """

    settings = settings or get_settings()
    job = job_store.get(job_id)
    if job is None:
        return

    client: GitHubClient | None = None
    try:
        owner, repo = parse_repository(job.repository)
        job.repository = f"{owner}/{repo}"
        job.state = JobState.collecting
        job_store.save(job)

        client = client_factory()
        client.cancelled = lambda: job_store.cancelled(job_id)
        try:
            result = collect_issues(
                client, owner, repo, settings=settings, max_issues=max_issues
            )
        finally:
            job.progress.issue_requests = client.issue_requests
            job.progress.comment_requests = client.comment_requests
            job.progress.pages_fetched = client.pages_fetched
            job.progress.raw_count = client.raw_count
            job.progress.pull_requests_excluded = client.pr_count
        job.collection = result.metadata
        job.progress.collected_issues = len(result.issues)
        job.progress.collected_comments = result.metadata.scope.comment_count

        if not search_backend.available:
            raise BackendUnavailable("search", "검색 백엔드가 연결되어 있지 않습니다.")

        job.state = JobState.indexing
        job_store.save(job)
        snapshot_id = search_backend.index(job.repository, result.issues, result.metadata)
        if snapshot_id is not None:
            result.metadata.snapshot_id = snapshot_id
        job.progress.indexed = True

        job.state = (
            JobState.partial if result.metadata.partial_collection else JobState.completed
        )
        job_store.save(job)
    except Exception as exc:  # noqa: BLE001 - 상태로 기록하고 요청과 분리한다.
        job.state = JobState.failed
        job.error = error_detail_for(exc)
        job_store.save(job)
    finally:
        if client is not None:
            client.close()
